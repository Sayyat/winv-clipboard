//! Native Wayland backend via xdg-desktop-portal RemoteDesktop v2 and Clipboard v1.
//! Uses gio's safe D-Bus bindings and UnixFDList; zero unsafe code and no extra crates.
use crate::model::{ClipKind, Item, MAX_ITEM_BYTES, PasteShortcut};
use anyhow::{Context, Result, bail};
use gio::{SignalSubscription, UnixFDList, prelude::*};
use gtk::glib::{self, variant::ObjectPath};
use std::{
    cell::{Cell, RefCell},
    fs,
    io::{Read, Write},
    os::unix::fs::{OpenOptionsExt, PermissionsExt},
    path::{Path, PathBuf},
    rc::Rc,
};

const PORTAL_BUS: &str = "org.freedesktop.portal.Desktop";
const PORTAL_PATH: &str = "/org/freedesktop/portal/desktop";
const REQUEST_IFACE: &str = "org.freedesktop.portal.Request";
const SESSION_IFACE: &str = "org.freedesktop.portal.Session";
const REMOTE_DESKTOP_IFACE: &str = "org.freedesktop.portal.RemoteDesktop";
const CLIPBOARD_IFACE: &str = "org.freedesktop.portal.Clipboard";

const DEVICE_TYPE_KEYBOARD: u32 = 1;
const PERSIST_MODE_REVOKED: u32 = 2;

const KEY_LEFTCTRL: i32 = 29;
const KEY_LEFTSHIFT: i32 = 42;
const KEY_LEFTALT: i32 = 56;
const KEY_V: i32 = 47;
const KEY_F12: i32 = 88;

const PASSWORD_MANAGER_HINT: &str = "x-kde-passwordManagerHint";

pub fn token_path() -> PathBuf {
    std::env::var_os("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            PathBuf::from(std::env::var_os("HOME").expect("HOME is set")).join(".config")
        })
        .join("winv-clipboard/wayland-portal.token")
}

fn request_path(unique_name: &str, token: &str) -> String {
    let sender = unique_name.trim_start_matches(':').replace('.', "_");
    format!("/org/freedesktop/portal/desktop/request/{sender}/{token}")
}

/// Choose the best MIME type to read from a portal clipboard offer.
pub fn pick_clipboard_mime(mime_types: &[String]) -> Option<(&'static str, ClipKind)> {
    for candidate in ["text/plain;charset=utf-8", "UTF8_STRING", "text/plain"] {
        if mime_types.iter().any(|mime| mime == candidate) {
            return Some((candidate, ClipKind::Text));
        }
    }
    if mime_types.iter().any(|mime| mime == "image/png") {
        return Some(("image/png", ClipKind::Image));
    }
    None
}

/// MIME types advertised when publishing an item through the Clipboard portal.
pub fn mime_types_for_item(kind: ClipKind) -> &'static [&'static str] {
    match kind {
        ClipKind::Text => &["text/plain;charset=utf-8", "text/plain", "UTF8_STRING"],
        ClipKind::Image => &["image/png"],
    }
}

/// Layout-independent Linux evdev keycodes for paste shortcuts.
/// Works identically across Latin, Cyrillic, and Kazakh keyboard layouts.
pub fn paste_keycodes(shortcut: PasteShortcut) -> &'static [i32] {
    match shortcut {
        PasteShortcut::Ordinary => &[KEY_LEFTCTRL, KEY_V],
        PasteShortcut::Terminal => &[KEY_LEFTCTRL, KEY_LEFTSHIFT, KEY_V],
        PasteShortcut::CodeEmoji => &[KEY_LEFTCTRL, KEY_LEFTALT, KEY_LEFTSHIFT, KEY_F12],
    }
}

fn load_restore_token(path: &Path) -> Option<String> {
    fs::read_to_string(path)
        .ok()
        .map(|s| s.trim().to_owned())
        .filter(|s| !s.is_empty())
}

fn save_restore_token(path: &Path, token: &str) -> Result<()> {
    let trimmed = token.trim();
    if trimmed.is_empty() {
        return Ok(());
    }
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let temporary = path.with_extension(format!("tmp-{}", std::process::id()));
    let mut file = fs::OpenOptions::new()
        .create(true)
        .truncate(true)
        .write(true)
        .mode(0o600)
        .open(&temporary)?;
    file.write_all(trimmed.as_bytes())?;
    file.sync_all()?;
    fs::set_permissions(&temporary, fs::Permissions::from_mode(0o600))?;
    fs::rename(temporary, path)?;
    Ok(())
}

fn remove_restore_token(path: &Path) {
    let _ = fs::remove_file(path);
}

fn read_bounded(mut reader: impl Read, limit: usize) -> Option<Vec<u8>> {
    let mut data = Vec::new();
    reader
        .by_ref()
        .take((limit + 1) as u64)
        .read_to_end(&mut data)
        .ok()?;
    if data.is_empty() || data.len() > limit {
        return None;
    }
    Some(data)
}

fn write_all_bytes(mut writer: impl Write, data: &[u8]) -> bool {
    writer.write_all(data).is_ok() && writer.flush().is_ok()
}

fn empty_options() -> glib::Variant {
    glib::VariantDict::new(None).end()
}

fn extract_fd(reply: &glib::Variant, fd_list: Option<UnixFDList>) -> Result<std::fs::File> {
    let handle: glib::variant::Handle = reply
        .child_value(0)
        .get()
        .context("Portal reply is missing a file descriptor handle")?;
    let owned = fd_list
        .context("Portal reply is missing a file descriptor list")?
        .get(handle.0)
        .context("Could not retrieve file descriptor from portal")?;
    Ok(std::fs::File::from(owned))
}

#[derive(Clone, Copy, Debug)]
pub struct PortalState {
    pub ready: bool,
    pub keyboard: bool,
    pub clipboard: bool,
}

type ClipboardCallback = Box<dyn Fn(Item, bool)>;
type StatusCallback = Box<dyn Fn(Option<String>)>;

pub struct Portal {
    connection: gio::DBusConnection,
    unique_name: String,
    token_counter: Cell<u64>,
    clipboard_generation: Cell<u64>,
    seen_initial: Cell<bool>,
    session_handle: RefCell<Option<String>>,
    ready: Cell<bool>,
    keyboard_enabled: Cell<bool>,
    clipboard_enabled: Cell<bool>,
    pending_selection: RefCell<Option<Item>>,
    subscriptions: RefCell<Vec<SignalSubscription>>,
    closed_sub: RefCell<Option<SignalSubscription>>,
    on_clipboard: ClipboardCallback,
    on_status: StatusCallback,
}

impl Portal {
    pub fn new(
        on_clipboard: impl Fn(Item, bool) + 'static,
        on_status: impl Fn(Option<String>) + 'static,
    ) -> Result<Rc<Self>> {
        let connection = gio::bus_get_sync(gio::BusType::Session, None::<&gio::Cancellable>)
            .context("Cannot connect to the session D-Bus for Wayland portals")?;
        let unique_name = connection
            .unique_name()
            .context("Session D-Bus connection has no unique name")?
            .to_string();

        let portal = Rc::new(Self {
            connection,
            unique_name,
            token_counter: Cell::new(0),
            clipboard_generation: Cell::new(0),
            seen_initial: Cell::new(false),
            session_handle: RefCell::new(None),
            ready: Cell::new(false),
            keyboard_enabled: Cell::new(false),
            clipboard_enabled: Cell::new(false),
            pending_selection: RefCell::new(None),
            subscriptions: RefCell::new(Vec::new()),
            closed_sub: RefCell::new(None),
            on_clipboard: Box::new(on_clipboard),
            on_status: Box::new(on_status),
        });

        portal.subscribe_clipboard_signals();
        portal.start_handshake();
        Ok(portal)
    }

    pub fn state(&self) -> PortalState {
        PortalState {
            ready: self.ready.get(),
            keyboard: self.keyboard_enabled.get(),
            clipboard: self.clipboard_enabled.get(),
        }
    }

    fn next_token(&self, prefix: &str) -> String {
        let n = self.token_counter.get().wrapping_add(1);
        self.token_counter.set(n);
        format!("winv_{prefix}_{}_{n}", std::process::id())
    }

    fn subscribe_clipboard_signals(self: &Rc<Self>) {
        let weak = Rc::downgrade(self);
        let owner_sub = self.connection.subscribe_to_signal(
            Some(PORTAL_BUS),
            Some(CLIPBOARD_IFACE),
            Some("SelectionOwnerChanged"),
            Some(PORTAL_PATH),
            None,
            gio::DBusSignalFlags::NONE,
            move |signal| {
                if let Some(portal) = weak.upgrade() {
                    portal.handle_selection_owner_changed(signal.parameters);
                }
            },
        );

        let weak = Rc::downgrade(self);
        let transfer_sub = self.connection.subscribe_to_signal(
            Some(PORTAL_BUS),
            Some(CLIPBOARD_IFACE),
            Some("SelectionTransfer"),
            Some(PORTAL_PATH),
            None,
            gio::DBusSignalFlags::NONE,
            move |signal| {
                if let Some(portal) = weak.upgrade() {
                    portal.handle_selection_transfer(signal.parameters);
                }
            },
        );

        self.subscriptions
            .borrow_mut()
            .extend([owner_sub, transfer_sub]);
    }

    fn start_handshake(self: &Rc<Self>) {
        let handle_token = self.next_token("create");
        let session_token = self.next_token("session");
        let options = glib::VariantDict::new(None);
        options.insert("handle_token", &handle_token);
        options.insert("session_handle_token", &session_token);
        let params = glib::Variant::tuple_from_iter([options.end()]);

        let weak = Rc::downgrade(self);
        self.call_portal_request(
            REMOTE_DESKTOP_IFACE,
            "CreateSession",
            params,
            &handle_token,
            move |response, results| {
                let Some(portal) = weak.upgrade() else {
                    return;
                };
                if response != 0 {
                    (portal.on_status)(Some("Wayland portal session could not be created.".into()));
                    return;
                }
                let Some(session_handle) =
                    results.lookup::<String>("session_handle").ok().flatten()
                else {
                    (portal.on_status)(Some(
                        "Wayland portal did not return a session handle.".into(),
                    ));
                    return;
                };
                portal.set_session_handle(session_handle.clone());
                portal.select_devices(session_handle);
            },
        );
    }

    fn set_session_handle(self: &Rc<Self>, session_handle: String) {
        self.closed_sub.borrow_mut().take();
        let weak = Rc::downgrade(self);
        let sub = self.connection.subscribe_to_signal(
            Some(PORTAL_BUS),
            Some(SESSION_IFACE),
            Some("Closed"),
            Some(&session_handle),
            None,
            gio::DBusSignalFlags::NONE,
            move |_| {
                if let Some(portal) = weak.upgrade() {
                    portal.ready.set(false);
                    portal.keyboard_enabled.set(false);
                    portal.clipboard_enabled.set(false);
                    portal.session_handle.borrow_mut().take();
                    portal.pending_selection.borrow_mut().take();
                    (portal.on_status)(Some(
                        "Wayland portal session closed. Restart WinV Clipboard to reconnect."
                            .into(),
                    ));
                }
            },
        );
        *self.closed_sub.borrow_mut() = Some(sub);
        *self.session_handle.borrow_mut() = Some(session_handle);
    }

    fn select_devices(self: &Rc<Self>, session_handle: String) {
        let Ok(session_path) = ObjectPath::try_from(session_handle.as_str()) else {
            (self.on_status)(Some("Invalid Wayland portal session path.".into()));
            return;
        };
        let handle_token = self.next_token("select");
        let saved_token = load_restore_token(&token_path());
        let used_saved = saved_token.is_some();

        let options = glib::VariantDict::new(None);
        options.insert("handle_token", &handle_token);
        options.insert("types", DEVICE_TYPE_KEYBOARD);
        options.insert("persist_mode", PERSIST_MODE_REVOKED);
        if let Some(token) = &saved_token {
            options.insert("restore_token", token);
        }
        let params = glib::Variant::tuple_from_iter([session_path.to_variant(), options.end()]);

        let weak = Rc::downgrade(self);
        self.call_portal_request(
            REMOTE_DESKTOP_IFACE,
            "SelectDevices",
            params,
            &handle_token,
            move |response, _| {
                let Some(portal) = weak.upgrade() else {
                    return;
                };
                if response != 0 {
                    if used_saved && response == 2 {
                        remove_restore_token(&token_path());
                    }
                    (portal.on_status)(Some(
                        "Wayland keyboard permission was not accepted.".into(),
                    ));
                    return;
                }
                portal.request_clipboard(session_handle, used_saved);
            },
        );
    }

    fn request_clipboard(self: &Rc<Self>, session_handle: String, used_saved: bool) {
        let Ok(session_path) = ObjectPath::try_from(session_handle.as_str()) else {
            return;
        };
        let connection = self.connection.clone();
        let params = glib::Variant::tuple_from_iter([session_path.to_variant(), empty_options()]);
        let weak = Rc::downgrade(self);
        glib::MainContext::default().spawn_local(async move {
            let result = connection
                .call_future(
                    Some(PORTAL_BUS),
                    PORTAL_PATH,
                    CLIPBOARD_IFACE,
                    "RequestClipboard",
                    Some(&params),
                    None,
                    gio::DBusCallFlags::NONE,
                    5000,
                )
                .await;
            let Some(portal) = weak.upgrade() else {
                return;
            };
            if let Err(error) = result {
                eprintln!("WinV Wayland clipboard portal unavailable: {error}");
            }
            portal.start_session(session_handle, used_saved);
        });
    }

    fn start_session(self: &Rc<Self>, session_handle: String, used_saved: bool) {
        let Ok(session_path) = ObjectPath::try_from(session_handle.as_str()) else {
            return;
        };
        let handle_token = self.next_token("start");
        let options = glib::VariantDict::new(None);
        options.insert("handle_token", &handle_token);
        let params = glib::Variant::tuple_from_iter([
            session_path.to_variant(),
            "".to_variant(),
            options.end(),
        ]);

        let weak = Rc::downgrade(self);
        self.call_portal_request(
            REMOTE_DESKTOP_IFACE,
            "Start",
            params,
            &handle_token,
            move |response, results| {
                let Some(portal) = weak.upgrade() else {
                    return;
                };
                if response != 0 {
                    if used_saved && response == 2 {
                        remove_restore_token(&token_path());
                    }
                    let message = if response == 1 {
                        "Wayland auto-paste permission was cancelled. Items will be copied to clipboard only."
                    } else {
                        "Wayland portal could not start. Items will be copied to clipboard only."
                    };
                    (portal.on_status)(Some(message.into()));
                    return;
                }
                if let Some(token) = results
                    .lookup::<String>("restore_token")
                    .ok()
                    .flatten()
                    && let Err(error) = save_restore_token(&token_path(), &token)
                {
                    eprintln!("WinV Wayland token save failed: {error}");
                }
                let devices = results.lookup::<u32>("devices").ok().flatten();
                let keyboard = devices.is_none_or(|mask| mask & DEVICE_TYPE_KEYBOARD != 0);
                let clipboard = results
                    .lookup::<bool>("clipboard_enabled")
                    .ok()
                    .flatten()
                    .unwrap_or(false);
                portal.ready.set(true);
                portal.keyboard_enabled.set(keyboard);
                portal.clipboard_enabled.set(clipboard);
                if keyboard && clipboard {
                    (portal.on_status)(None);
                } else if keyboard {
                    (portal.on_status)(Some(
                        "Wayland clipboard portal was not granted; background history capture may be limited."
                            .into(),
                    ));
                } else {
                    (portal.on_status)(Some(
                        "Wayland keyboard permission was not granted; items will be copied only."
                            .into(),
                    ));
                }
            },
        );
    }

    fn call_portal_request(
        self: &Rc<Self>,
        interface: &'static str,
        method: &'static str,
        params: glib::Variant,
        handle_token: &str,
        on_response: impl FnOnce(u32, glib::VariantDict) + 'static,
    ) {
        let expected_path = request_path(&self.unique_name, handle_token);
        let connection = self.connection.clone();
        let sub_slot: Rc<RefCell<Option<SignalSubscription>>> = Rc::new(RefCell::new(None));
        let callback = Rc::new(RefCell::new(Some(on_response)));

        let sub_for_cb = sub_slot.clone();
        let cb_for_signal = callback.clone();
        let sub = connection.subscribe_to_signal(
            Some(PORTAL_BUS),
            Some(REQUEST_IFACE),
            Some("Response"),
            Some(&expected_path),
            None,
            gio::DBusSignalFlags::NONE,
            move |signal| {
                // Dropping the SignalSubscription unsubscribes automatically.
                sub_for_cb.borrow_mut().take();
                let response: u32 = signal.parameters.child_value(0).get().unwrap_or(2);
                let results = glib::VariantDict::new(Some(&signal.parameters.child_value(1)));
                if let Some(handler) = cb_for_signal.borrow_mut().take() {
                    handler(response, results);
                }
            },
        );
        *sub_slot.borrow_mut() = Some(sub);

        let sub_for_err = sub_slot;
        glib::MainContext::default().spawn_local(async move {
            let result = connection
                .call_future(
                    Some(PORTAL_BUS),
                    PORTAL_PATH,
                    interface,
                    method,
                    Some(&params),
                    Some(glib::VariantTy::new("(o)").unwrap()),
                    gio::DBusCallFlags::NONE,
                    -1,
                )
                .await;
            if let Err(error) = result {
                eprintln!("WinV Wayland portal {interface}.{method} failed: {error}");
                sub_for_err.borrow_mut().take();
                if let Some(handler) = callback.borrow_mut().take() {
                    handler(2, glib::VariantDict::new(None));
                }
            }
        });
    }

    fn handle_selection_owner_changed(self: &Rc<Self>, params: &glib::Variant) {
        let Some(owner_session) = params.child_value(0).get::<ObjectPath>() else {
            return;
        };
        let Some(current) = self.session_handle.borrow().clone() else {
            return;
        };
        if owner_session.as_str() != current {
            return;
        }
        let options = glib::VariantDict::new(Some(&params.child_value(1)));
        if options
            .lookup::<bool>("session_is_owner")
            .ok()
            .flatten()
            .unwrap_or(false)
        {
            return;
        }
        // Another application owns the selection now; drop any cached payload we published.
        self.pending_selection.borrow_mut().take();
        let mime_types = options
            .lookup::<Vec<String>>("mime_types")
            .ok()
            .flatten()
            .unwrap_or_default();
        let Some((mime, kind)) = pick_clipboard_mime(&mime_types) else {
            return;
        };
        let has_secret_hint = mime_types.iter().any(|m| m == PASSWORD_MANAGER_HINT);
        let initial = !self.seen_initial.get();
        self.seen_initial.set(true);

        let generation = self.clipboard_generation.get().wrapping_add(1);
        self.clipboard_generation.set(generation);
        let weak = Rc::downgrade(self);
        let connection = self.connection.clone();
        glib::MainContext::default().spawn_local(async move {
            let Ok(session_path) = ObjectPath::try_from(current.as_str()) else {
                return;
            };
            if has_secret_hint
                && let Ok(bytes) =
                    read_portal_mime(&connection, &session_path, PASSWORD_MANAGER_HINT, 512).await
                && bytes == b"secret"
            {
                return;
            }
            let Ok(bytes) =
                read_portal_mime(&connection, &session_path, mime, MAX_ITEM_BYTES).await
            else {
                return;
            };
            let Some(portal) = weak.upgrade() else {
                return;
            };
            if generation != portal.clipboard_generation.get() {
                return;
            }
            if let Ok(item) = Item::new(kind, bytes) {
                (portal.on_clipboard)(item, initial);
            }
        });
    }

    fn handle_selection_transfer(self: &Rc<Self>, params: &glib::Variant) {
        let Some(target_session) = params.child_value(0).get::<ObjectPath>() else {
            return;
        };
        let Some(current) = self.session_handle.borrow().clone() else {
            return;
        };
        if target_session.as_str() != current {
            return;
        }
        let Some(serial) = params.child_value(2).get::<u32>() else {
            return;
        };
        let Some(item) = self.pending_selection.borrow().clone() else {
            self.finish_selection_write(&current, serial, false);
            return;
        };
        let connection = self.connection.clone();
        let weak = Rc::downgrade(self);
        glib::MainContext::default().spawn_local(async move {
            let Ok(session_path) = ObjectPath::try_from(current.as_str()) else {
                return;
            };
            let params = (session_path.clone(), serial).to_variant();
            let write_fd = connection
                .call_with_unix_fd_list_future(
                    Some(PORTAL_BUS),
                    PORTAL_PATH,
                    CLIPBOARD_IFACE,
                    "SelectionWrite",
                    Some(&params),
                    Some(glib::VariantTy::new("(h)").unwrap()),
                    gio::DBusCallFlags::NONE,
                    5000,
                    None::<&UnixFDList>,
                )
                .await
                .map_err(anyhow::Error::from)
                .and_then(|(reply, fd_list)| extract_fd(&reply, fd_list));
            let ok = match write_fd {
                Ok(file) => {
                    let bytes = item.data;
                    gio::spawn_blocking(move || write_all_bytes(file, &bytes))
                        .await
                        .unwrap_or(false)
                }
                Err(error) => {
                    eprintln!("WinV Wayland SelectionWrite failed: {error}");
                    false
                }
            };
            if let Some(portal) = weak.upgrade() {
                portal.finish_selection_write(&current, serial, ok);
            }
        });
    }

    fn finish_selection_write(&self, session_handle: &str, serial: u32, success: bool) {
        let Ok(session_path) = ObjectPath::try_from(session_handle) else {
            return;
        };
        let connection = self.connection.clone();
        let params = (session_path, serial, success).to_variant();
        glib::MainContext::default().spawn_local(async move {
            let _ = connection
                .call_future(
                    Some(PORTAL_BUS),
                    PORTAL_PATH,
                    CLIPBOARD_IFACE,
                    "SelectionWriteDone",
                    Some(&params),
                    None,
                    gio::DBusCallFlags::NONE,
                    5000,
                )
                .await;
        });
    }

    /// Publish an item through the Clipboard portal (works even while unfocused).
    /// Returns `Ok(true)` if handled by the portal, or `Ok(false)` to fall back to GTK.
    pub fn set_selection(&self, item: &Item) -> Result<bool> {
        if !self.clipboard_enabled.get() {
            return Ok(false);
        }
        let Some(session_handle) = self.session_handle.borrow().clone() else {
            return Ok(false);
        };
        let session_path = ObjectPath::try_from(session_handle.as_str())?;
        let options = glib::VariantDict::new(None);
        options.insert("mime_types", mime_types_for_item(item.kind));
        let params = glib::Variant::tuple_from_iter([session_path.to_variant(), options.end()]);
        // Bump generation so any in-flight read cannot overwrite this publication.
        self.clipboard_generation
            .set(self.clipboard_generation.get().wrapping_add(1));
        *self.pending_selection.borrow_mut() = Some(item.clone());
        if let Err(error) = self.connection.call_sync(
            Some(PORTAL_BUS),
            PORTAL_PATH,
            CLIPBOARD_IFACE,
            "SetSelection",
            Some(&params),
            None,
            gio::DBusCallFlags::NONE,
            3000,
            None::<&gio::Cancellable>,
        ) {
            self.pending_selection.borrow_mut().take();
            return Err(error.into());
        }
        Ok(true)
    }

    /// Send a paste shortcut through RemoteDesktop using layout-independent evdev keycodes.
    pub fn paste(&self, shortcut: PasteShortcut) -> Result<()> {
        if !self.ready.get() || !self.keyboard_enabled.get() {
            bail!("Wayland remote keyboard permission is not available");
        }
        let session_handle = self
            .session_handle
            .borrow()
            .clone()
            .context("Wayland portal session is not active")?;
        let codes = paste_keycodes(shortcut);
        let mut pressed = Vec::new();
        let result = (|| -> Result<()> {
            for &code in codes {
                self.notify_keycode(&session_handle, code, 1)?;
                pressed.push(code);
            }
            Ok(())
        })();
        // Release every successfully pressed key in reverse order even after an error.
        for code in pressed.into_iter().rev() {
            let _ = self.notify_keycode(&session_handle, code, 0);
        }
        result
    }

    fn notify_keycode(&self, session_handle: &str, keycode: i32, state: u32) -> Result<()> {
        let session_path = ObjectPath::try_from(session_handle)?;
        let params = glib::Variant::tuple_from_iter([
            session_path.to_variant(),
            empty_options(),
            keycode.to_variant(),
            state.to_variant(),
        ]);
        self.connection.call_sync(
            Some(PORTAL_BUS),
            PORTAL_PATH,
            REMOTE_DESKTOP_IFACE,
            "NotifyKeyboardKeycode",
            Some(&params),
            None,
            gio::DBusCallFlags::NONE,
            3000,
            None::<&gio::Cancellable>,
        )?;
        Ok(())
    }

    pub fn close(&self) {
        self.closed_sub.borrow_mut().take();
        if let Some(session_handle) = self.session_handle.borrow_mut().take() {
            let _ = self.connection.call_sync(
                Some(PORTAL_BUS),
                &session_handle,
                SESSION_IFACE,
                "Close",
                None,
                None,
                gio::DBusCallFlags::NONE,
                1000,
                None::<&gio::Cancellable>,
            );
        }
        self.ready.set(false);
        self.keyboard_enabled.set(false);
        self.clipboard_enabled.set(false);
        self.pending_selection.borrow_mut().take();
    }
}

impl Drop for Portal {
    fn drop(&mut self) {
        self.close();
        self.subscriptions.get_mut().clear();
    }
}

async fn read_portal_mime(
    connection: &gio::DBusConnection,
    session_path: &ObjectPath,
    mime_type: &str,
    limit: usize,
) -> Result<Vec<u8>> {
    let params = (session_path.clone(), mime_type).to_variant();
    let (reply, fd_list) = connection
        .call_with_unix_fd_list_future(
            Some(PORTAL_BUS),
            PORTAL_PATH,
            CLIPBOARD_IFACE,
            "SelectionRead",
            Some(&params),
            Some(glib::VariantTy::new("(h)").unwrap()),
            gio::DBusCallFlags::NONE,
            5000,
            None::<&UnixFDList>,
        )
        .await?;
    let file = extract_fd(&reply, fd_list)?;
    gio::spawn_blocking(move || read_bounded(file, limit))
        .await
        .map_err(|_| anyhow::anyhow!("Clipboard read task failed"))?
        .context("Clipboard payload was empty or exceeded limit")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn picks_best_clipboard_mime() {
        let mimes = vec![
            "text/html".into(),
            "text/plain".into(),
            "text/plain;charset=utf-8".into(),
        ];
        assert_eq!(
            pick_clipboard_mime(&mimes),
            Some(("text/plain;charset=utf-8", ClipKind::Text))
        );
        let mimes = vec!["image/jpeg".into(), "image/png".into()];
        assert_eq!(
            pick_clipboard_mime(&mimes),
            Some(("image/png", ClipKind::Image))
        );
        assert_eq!(
            pick_clipboard_mime(&["application/octet-stream".into()]),
            None
        );
    }

    #[test]
    fn request_path_sanitizes_bus_name() {
        assert_eq!(
            request_path(":1.350", "winv_start_42_1"),
            "/org/freedesktop/portal/desktop/request/1_350/winv_start_42_1"
        );
    }

    #[test]
    fn paste_keycodes_match_expected_shortcuts() {
        assert_eq!(paste_keycodes(PasteShortcut::Ordinary), &[29, 47]);
        assert_eq!(paste_keycodes(PasteShortcut::Terminal), &[29, 42, 47]);
        assert_eq!(paste_keycodes(PasteShortcut::CodeEmoji), &[29, 56, 42, 88]);
    }

    #[test]
    fn restore_token_round_trips_with_private_mode() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let path = temp.path().join("winv-clipboard/wayland-portal.token");
        save_restore_token(&path, "abc-123\n")?;
        assert_eq!(load_restore_token(&path).as_deref(), Some("abc-123"));
        let mode = fs::metadata(&path)?.permissions().mode() & 0o777;
        assert_eq!(mode, 0o600);
        remove_restore_token(&path);
        assert_eq!(load_restore_token(&path), None);
        Ok(())
    }

    #[test]
    fn read_bounded_rejects_empty_and_oversized() {
        assert_eq!(read_bounded(&b""[..], 8), None);
        assert_eq!(read_bounded(&b"hello"[..], 8), Some(b"hello".to_vec()));
        assert_eq!(read_bounded(&b"123456789"[..], 8), None);
    }

    #[test]
    fn dbus_tuple_signatures_match_portal_spec() -> Result<()> {
        let session = ObjectPath::try_from("/org/freedesktop/portal/desktop/session/1_1/s")?;
        assert_eq!(
            glib::Variant::tuple_from_iter([empty_options()])
                .type_()
                .as_str(),
            "(a{sv})"
        );
        assert_eq!(
            glib::Variant::tuple_from_iter([session.to_variant(), empty_options()])
                .type_()
                .as_str(),
            "(oa{sv})"
        );
        assert_eq!(
            glib::Variant::tuple_from_iter([
                session.to_variant(),
                "".to_variant(),
                empty_options(),
            ])
            .type_()
            .as_str(),
            "(osa{sv})"
        );
        assert_eq!(
            glib::Variant::tuple_from_iter([
                session.to_variant(),
                empty_options(),
                KEY_LEFTCTRL.to_variant(),
                1u32.to_variant(),
            ])
            .type_()
            .as_str(),
            "(oa{sv}iu)"
        );
        Ok(())
    }
}
