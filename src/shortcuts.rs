//! GNOME bindings and a checked, event-driven X11 fallback. No polling timer.
use crate::{
    model::Tab,
    preferences::{MODIFIERS, Preferences, Shortcut},
};
use anyhow::{Context, Result, bail};
use gio::prelude::*;
use glib::translate::IntoGlib;
use gtk::gdk::prelude::*;
use gtk::{gdk, glib};
use serde::{Deserialize, Serialize};
use std::{
    cell::RefCell,
    os::fd::AsRawFd,
    path::{Path, PathBuf},
    rc::Rc,
};
use x11rb::{
    connection::Connection,
    protocol::{Event, xproto::*},
    rust_connection::RustConnection,
};

pub const PANEL_PATH: &str =
    "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/winv-clipboard/";
pub const EMOJI_PATH: &str =
    "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/winv-clipboard-emoji/";
const MEDIA: &str = "org.gnome.settings-daemon.plugins.media-keys";
const CUSTOM: &str = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding";

pub fn launcher_path() -> PathBuf {
    std::env::var_os("WINV_BIN_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            PathBuf::from(std::env::var_os("HOME").expect("HOME is set")).join(".local/bin")
        })
        .join("winv-clipboard")
}
pub fn gnome_settings() -> Option<(gio::Settings, gio::Settings)> {
    let source = gio::SettingsSchemaSource::default()?;
    if !std::env::var("XDG_CURRENT_DESKTOP")
        .unwrap_or_default()
        .to_lowercase()
        .contains("gnome")
    {
        return None;
    }
    let media = source.lookup(MEDIA, true)?;
    let custom = source.lookup(CUSTOM, true)?;
    Some((
        gio::Settings::new_full(&media, None::<&gio::SettingsBackend>, None),
        gio::Settings::new_full(&custom, None::<&gio::SettingsBackend>, Some(PANEL_PATH)),
    ))
}
fn custom(path: &str) -> Result<gio::Settings> {
    let source = gio::SettingsSchemaSource::default().context("GSettings is unavailable")?;
    let schema = source
        .lookup(CUSTOM, true)
        .context("GNOME shortcuts are unavailable")?;
    Ok(gio::Settings::new_full(
        &schema,
        None::<&gio::SettingsBackend>,
        Some(path),
    ))
}
fn same_accelerator(raw: &str, wanted: Shortcut) -> bool {
    Shortcut::parse(raw).ok().flatten() == Some(wanted)
}
/// Read-only conflict scan. Unrelated system and custom bindings are untouched.
fn check_gnome(preferences: &Preferences) -> Result<()> {
    let source = gio::SettingsSchemaSource::default().context("GSettings is unavailable")?;
    let wanted = preferences.bindings();
    for id in source.list_schemas(true).0 {
        if !(id.ends_with(".keybindings")
            || id.as_str() == MEDIA
            || id.starts_with("org.freedesktop.ibus"))
        {
            continue;
        }
        let Some(schema) = source.lookup(&id, true) else {
            continue;
        };
        let settings = gio::Settings::new_full(&schema, None::<&gio::SettingsBackend>, None);
        for key in schema.list_keys() {
            if key == "custom-keybindings" {
                continue;
            }
            let value = settings.value(&key);
            let values = value
                .get::<Vec<String>>()
                .or_else(|| value.get::<String>().map(|s| vec![s]))
                .unwrap_or_default();
            for (shortcut, _) in &wanted {
                if values.iter().any(|raw| same_accelerator(raw, *shortcut)) {
                    let summary = if id.starts_with("org.freedesktop.ibus") {
                        if id.ends_with(".emoji") && key == "hotkey" {
                            "IBus Emoji".into()
                        } else {
                            "IBus input shortcuts".into()
                        }
                    } else {
                        schema
                            .key(&key)
                            .summary()
                            .map(|s| s.to_string())
                            .unwrap_or_else(|| key.to_string())
                    };
                    bail!("{} is already used by {summary}", shortcut.label());
                }
            }
        }
    }
    if let Some((media, _)) = gnome_settings() {
        for path in media.strv("custom-keybindings") {
            if path == PANEL_PATH || path == EMOJI_PATH {
                continue;
            }
            let binding = custom(&path)?;
            for (shortcut, _) in &wanted {
                if same_accelerator(&binding.string("binding"), *shortcut) {
                    bail!(
                        "{} is already used by {}",
                        shortcut.label(),
                        binding.string("name")
                    );
                }
            }
        }
    }
    // Settings schemas cannot describe every application's global grabs.
    // Probe new keys on the X server, excluding the bindings already owned by
    // this application's two managed GNOME entries.
    let own = [PANEL_PATH, EMOJI_PATH]
        .into_iter()
        .filter_map(|path| custom(path).ok())
        .filter_map(|binding| Shortcut::parse(&binding.string("binding")).ok().flatten())
        .collect::<Vec<_>>();
    let mut probe = preferences.clone();
    if Shortcut::parse(&probe.panel_shortcut)?.is_some_and(|s| own.contains(&s)) {
        probe.panel_shortcut.clear();
    }
    if Shortcut::parse(&probe.emoji_shortcut)?.is_some_and(|s| own.contains(&s)) {
        probe.emoji_shortcut.clear();
    }
    let native = Native::connect()?;
    let plan = native.plan(&probe)?;
    native.grab(&plan)?;
    native.release(&plan);
    Ok(())
}
#[derive(Clone, Serialize, Deserialize)]
pub(crate) struct GnomeSnapshot {
    paths: Vec<String>,
    values: Vec<(String, String, String, String)>,
}
impl GnomeSnapshot {
    pub(crate) fn read() -> Result<Self> {
        let (media, _) = gnome_settings().context("GNOME shortcuts are unavailable")?;
        let values = [PANEL_PATH, EMOJI_PATH]
            .into_iter()
            .map(|path| {
                let s = custom(path)?;
                Ok((
                    path.into(),
                    s.string("name").to_string(),
                    s.string("command").to_string(),
                    s.string("binding").to_string(),
                ))
            })
            .collect::<Result<Vec<_>>>()?;
        Ok(Self {
            paths: media
                .strv("custom-keybindings")
                .iter()
                .map(ToString::to_string)
                .collect(),
            values,
        })
    }
    pub(crate) fn restore(&self) -> Result<()> {
        for (path, name, command, binding) in &self.values {
            let s = custom(path)?;
            s.set_string("name", name)?;
            s.set_string("command", command)?;
            s.set_string("binding", binding)?;
        }
        let (media, _) = gnome_settings().context("GNOME shortcuts are unavailable")?;
        let current: Vec<String> = media
            .strv("custom-keybindings")
            .iter()
            .map(ToString::to_string)
            .collect();
        // Preserve unrelated shortcuts added after the snapshot.
        let mut paths = self
            .paths
            .iter()
            .filter(|path| {
                path.as_str() == PANEL_PATH || path.as_str() == EMOJI_PATH || current.contains(path)
            })
            .cloned()
            .collect::<Vec<_>>();
        for path in current {
            if path != PANEL_PATH && path != EMOJI_PATH && !paths.contains(&path) {
                paths.push(path);
            }
        }
        media.set_strv("custom-keybindings", paths.as_slice())?;
        gio::Settings::sync();
        Ok(())
    }
}
pub fn install_gnome(preferences: &Preferences, executable: &Path) -> Result<bool> {
    if gnome_settings().is_none() {
        return Ok(false);
    }
    check_gnome(preferences)?;
    let backup = GnomeSnapshot::read()?;
    let result = (|| -> Result<()> {
        let (media, _) = gnome_settings().context("GNOME shortcuts are unavailable")?;
        let mut paths: Vec<String> = media
            .strv("custom-keybindings")
            .iter()
            .map(ToString::to_string)
            .collect();
        paths.retain(|path| path != PANEL_PATH && path != EMOJI_PATH);
        for (path, name, key, args) in [
            (
                PANEL_PATH,
                "WinV Clipboard",
                preferences.panel_shortcut.as_str(),
                "--toggle",
            ),
            (
                EMOJI_PATH,
                "WinV Emoji",
                if preferences.is_visible(Tab::Emoji) {
                    preferences.emoji_shortcut.as_str()
                } else {
                    ""
                },
                "--emoji",
            ),
        ] {
            let binding = custom(path)?;
            for property in ["name", "command", "binding"] {
                if !binding.is_writable(property) {
                    bail!("The desktop has locked shortcut settings");
                }
            }
            binding.set_string("name", name)?;
            binding.set_string(
                "command",
                &format!(
                    "'{}' {args}",
                    executable.to_string_lossy().replace('\'', "'\\''")
                ),
            )?;
            binding.set_string("binding", key)?;
            if !key.is_empty() {
                paths.push(path.into());
            }
        }
        media.set_strv("custom-keybindings", paths.as_slice())?;
        gio::Settings::sync();
        Ok(())
    })();
    if result.is_err() {
        let _ = backup.restore();
    }
    result.map(|_| true)
}

struct Native {
    connection: RustConnection,
    root: Window,
    grabs: Vec<(u8, u16, Option<Tab>)>,
    lock_masks: Vec<u16>,
}
impl Native {
    fn connect() -> Result<Self> {
        let (connection, screen) = RustConnection::connect(None)?;
        let root = connection.setup().roots[screen].root;
        let mut native = Self {
            connection,
            root,
            grabs: Vec::new(),
            lock_masks: vec![0, 2],
        };
        let setup = native.connection.setup();
        let mapping = native
            .connection
            .get_keyboard_mapping(setup.min_keycode, setup.max_keycode - setup.min_keycode + 1)?
            .reply()?;
        let modifiers = native.connection.get_modifier_mapping()?.reply()?;
        let per = modifiers.keycodes.len() / 8;
        for (modifier, codes) in modifiers.keycodes.chunks(per.max(1)).enumerate() {
            let lock = codes.iter().any(|code| {
                if *code < setup.min_keycode {
                    return false;
                }
                let offset = usize::from(*code - setup.min_keycode)
                    * usize::from(mapping.keysyms_per_keycode);
                mapping
                    .keysyms
                    .get(offset..offset + usize::from(mapping.keysyms_per_keycode))
                    .is_some_and(|symbols| symbols.iter().any(|s| *s == 0xff7f || *s == 0xff14))
            });
            if lock {
                let mask = 1u16 << modifier;
                let extra: Vec<_> = native.lock_masks.iter().map(|m| *m | mask).collect();
                native.lock_masks.extend(extra);
            }
        }
        native.lock_masks.sort();
        native.lock_masks.dedup();
        Ok(native)
    }
    fn plan(&self, p: &Preferences) -> Result<Vec<(u8, u16, Option<Tab>)>> {
        let setup = self.connection.setup();
        let mapping = self
            .connection
            .get_keyboard_mapping(setup.min_keycode, setup.max_keycode - setup.min_keycode + 1)?
            .reply()?;
        let mut grabs = Vec::new();
        for (shortcut, tab) in p.bindings() {
            let index = mapping
                .keysyms
                .chunks(usize::from(mapping.keysyms_per_keycode))
                .position(|symbols| symbols.contains(&shortcut.key.into_glib()))
                .context("That key is not available in the current keyboard layout")?;
            let code = setup.min_keycode + index as u8;
            if grabs
                .iter()
                .any(|(key, mods, _)| *key == code && (*mods & MODIFIERS) == shortcut.modifiers)
            {
                bail!("Those shortcuts use the same physical key in the current keyboard layout");
            }
            for locks in &self.lock_masks {
                grabs.push((code, shortcut.modifiers | locks, tab));
            }
        }
        Ok(grabs)
    }
    fn release(&self, grabs: &[(u8, u16, Option<Tab>)]) {
        for (key, mods, _) in grabs {
            if let Ok(cookie) = self
                .connection
                .ungrab_key(*key, self.root, ModMask::from(*mods))
            {
                let _ = cookie.check();
            }
        }
        let _ = self.connection.flush();
    }
    fn grab(&self, grabs: &[(u8, u16, Option<Tab>)]) -> Result<()> {
        let mut done = Vec::new();
        for (key, mods, tab) in grabs {
            let result = self
                .connection
                .grab_key(
                    false,
                    self.root,
                    ModMask::from(*mods),
                    *key,
                    GrabMode::ASYNC,
                    GrabMode::ASYNC,
                )?
                .check();
            if result.is_err() {
                self.release(&done);
                bail!(
                    "The {} shortcut is already in use by another application",
                    if tab.is_some() { "Emoji" } else { "panel" }
                );
            }
            done.push((*key, *mods, *tab));
        }
        self.connection.flush()?;
        Ok(())
    }
    fn apply(&mut self, p: &Preferences) -> Result<()> {
        let plan = self.plan(p)?;
        self.release(&self.grabs);
        if let Err(error) = self.grab(&plan) {
            let _ = self.grab(&self.grabs);
            return Err(error);
        }
        self.grabs = plan;
        Ok(())
    }
}

pub struct Shortcuts {
    native: Option<RefCell<Native>>,
    source: RefCell<Option<glib::SourceId>>,
}
pub(crate) enum Checkpoint {
    Gnome(GnomeSnapshot),
    Native(Vec<(u8, u16, Option<Tab>)>),
}
impl Shortcuts {
    pub(crate) fn checkpoint(&self) -> Result<Checkpoint> {
        if let Some(native) = &self.native {
            Ok(Checkpoint::Native(native.borrow().grabs.clone()))
        } else {
            GnomeSnapshot::read().map(Checkpoint::Gnome)
        }
    }
    pub(crate) fn restore(&self, checkpoint: Checkpoint) -> Result<()> {
        match checkpoint {
            Checkpoint::Gnome(snapshot) => snapshot.restore(),
            Checkpoint::Native(grabs) => {
                let mut native = self
                    .native
                    .as_ref()
                    .context("Shortcut backend changed")?
                    .borrow_mut();
                native.release(&native.grabs);
                native.grab(&grabs)?;
                native.grabs = grabs;
                Ok(())
            }
        }
    }
    pub fn new() -> Result<Rc<Self>> {
        Ok(Rc::new(Self {
            native: if gnome_settings().is_some() {
                None
            } else {
                Some(RefCell::new(Native::connect()?))
            },
            source: RefCell::new(None),
        }))
    }
    pub fn backend(&self) -> &'static str {
        if self.native.is_none() {
            "gnome"
        } else {
            "x11"
        }
    }
    pub fn apply(&self, p: &Preferences) -> Result<()> {
        let mut p = p.clone();
        p.normalize()?;
        if let Some(native) = &self.native {
            native.borrow_mut().apply(&p)
        } else {
            let launcher = launcher_path();
            let executable = if launcher.exists() {
                launcher
            } else {
                std::env::current_exe()?
            };
            install_gnome(&p, &executable).map(|_| ())
        }
    }
    pub fn watch(self: &Rc<Self>, on_action: impl Fn(Option<Tab>) + 'static) {
        let Some(native) = &self.native else {
            return;
        };
        let fd = native.borrow().connection.stream().as_raw_fd();
        let weak = Rc::downgrade(self);
        let source = glib_unix::unix_fd_add_local(
            fd,
            glib::IOCondition::IN | glib::IOCondition::HUP | glib::IOCondition::ERR,
            move |_, condition| {
                let Some(s) = weak.upgrade() else {
                    return glib::ControlFlow::Break;
                };
                if condition.intersects(glib::IOCondition::HUP | glib::IOCondition::ERR) {
                    s.source.borrow_mut().take();
                    return glib::ControlFlow::Break;
                }
                let mut actions = Vec::new();
                if let Some(native) = &s.native {
                    let native = native.borrow();
                    while let Ok(Some(event)) = native.connection.poll_for_event() {
                        if let Event::KeyPress(event) = event
                            && let Some((_, _, tab)) = native.grabs.iter().find(|(key, mods, _)| {
                                *key == event.detail
                                    && (*mods & MODIFIERS) == (u16::from(event.state) & MODIFIERS)
                            })
                        {
                            actions.push(*tab);
                        }
                    }
                }
                for tab in actions {
                    on_action(tab);
                }
                glib::ControlFlow::Continue
            },
        );
        *self.source.borrow_mut() = Some(source);
    }
}
impl Drop for Shortcuts {
    fn drop(&mut self) {
        if let Some(source) = self.source.get_mut().take() {
            source.remove();
        }
    }
}

/// An active keyboard grab lets the recorder capture even desktop shortcuts.
/// Its own X11 connection is released on close, cancellation or any error.
pub struct KeyboardCapture {
    connection: RustConnection,
    source: RefCell<Option<glib::SourceId>>,
}
impl KeyboardCapture {
    pub fn start(
        window: u32,
        on_key: impl Fn(gdk::Key, u16) + 'static,
    ) -> Result<Option<Rc<Self>>> {
        let (connection, _) = RustConnection::connect(None)?;
        let reply = connection
            .grab_keyboard(
                false,
                window,
                x11rb::CURRENT_TIME,
                GrabMode::ASYNC,
                GrabMode::ASYNC,
            )?
            .reply()?;
        if matches!(
            reply.status,
            GrabStatus::NOT_VIEWABLE | GrabStatus::ALREADY_GRABBED | GrabStatus::FROZEN
        ) {
            return Ok(None);
        }
        if reply.status != GrabStatus::SUCCESS {
            bail!(
                "Could not capture the keyboard. Close any other shortcut recorder and try again."
            );
        }
        let capture = Rc::new(Self {
            connection,
            source: RefCell::new(None),
        });
        let weak = Rc::downgrade(&capture);
        let fd = capture.connection.stream().as_raw_fd();
        let source = glib_unix::unix_fd_add_local(fd, glib::IOCondition::IN, move |_, _| {
            let Some(capture) = weak.upgrade() else {
                return glib::ControlFlow::Break;
            };
            while let Ok(Some(event)) = capture.connection.poll_for_event() {
                if let Event::KeyPress(event) = event
                    && let Some(display) = gdk::Display::default()
                {
                    let state = u16::from(event.state);
                    let mods = Shortcut {
                        key: gdk::Key::a,
                        modifiers: state & MODIFIERS,
                    }
                    .gdk_modifiers();
                    if let Some((key, _, _, _)) = display.translate_key(
                        u32::from(event.detail),
                        mods,
                        i32::from((state >> 13) & 3),
                    ) {
                        on_key(key, state & MODIFIERS);
                    }
                }
            }
            glib::ControlFlow::Continue
        });
        *capture.source.borrow_mut() = Some(source);
        Ok(Some(capture))
    }
    pub fn has_focus(&self, window: u32) -> bool {
        let result = (|| -> Result<bool> {
            let mut current = self.connection.get_input_focus()?.reply()?.focus;
            for _ in 0..32 {
                if current == window {
                    return Ok(true);
                }
                if current <= 1 {
                    return Ok(false);
                }
                let parent = self.connection.query_tree(current)?.reply()?.parent;
                if parent == current {
                    return Ok(false);
                }
                current = parent;
            }
            Ok(false)
        })();
        result.unwrap_or(false)
    }
}
impl Drop for KeyboardCapture {
    fn drop(&mut self) {
        if let Some(source) = self.source.get_mut().take() {
            source.remove();
        }
        let _ = self.connection.ungrab_keyboard(x11rb::CURRENT_TIME);
        let _ = self.connection.flush();
    }
}
