//! Optional D-Bus client for the companion GNOME Shell extension on Wayland.
//! When enabled, the WinV panel stays visible and pinned above the target window
//! during paste (no close/reopen flicker), tracks active window class for terminal
//! and VS Code paste rules, and restores its dragged position.
use gio::prelude::*;
use gtk::glib;

const BUS_NAME: &str = "org.sayat.WinVClipboard.Shell";
const OBJECT_PATH: &str = "/org/sayat/WinVClipboard/Shell";
const IFACE: &str = "org.sayat.WinVClipboard.Shell";
const TIMEOUT_MS: i32 = 300;

pub struct ShellBridge {
    connection: gio::DBusConnection,
}

impl ShellBridge {
    pub fn connect() -> Option<Self> {
        let connection =
            gio::bus_get_sync(gio::BusType::Session, None::<&gio::Cancellable>).ok()?;
        Some(Self { connection })
    }

    pub fn active_window(&self) -> Option<(u32, String)> {
        let reply = self
            .connection
            .call_sync(
                Some(BUS_NAME),
                OBJECT_PATH,
                IFACE,
                "ActiveWindow",
                None,
                Some(glib::VariantTy::new("(us)").unwrap()),
                gio::DBusCallFlags::NO_AUTO_START,
                TIMEOUT_MS,
                None::<&gio::Cancellable>,
            )
            .ok()?;
        let id = reply.child_value(0).get::<u32>()?;
        let wm_class = reply.child_value(1).get::<String>().unwrap_or_default();
        Some((id, wm_class))
    }

    pub fn activate_window(&self, id: u32) -> bool {
        if id == 0 {
            return false;
        }
        self.connection
            .call_sync(
                Some(BUS_NAME),
                OBJECT_PATH,
                IFACE,
                "ActivateWindow",
                Some(&(id,).to_variant()),
                Some(glib::VariantTy::new("(b)").unwrap()),
                gio::DBusCallFlags::NO_AUTO_START,
                TIMEOUT_MS,
                None::<&gio::Cancellable>,
            )
            .ok()
            .and_then(|reply| reply.child_value(0).get::<bool>())
            .unwrap_or(false)
    }

    pub fn setup_panel(
        &self,
        app_id: &str,
        title: &str,
        preferred: Option<(i32, i32)>,
    ) -> Option<u32> {
        let (has_pos, x, y) = match preferred {
            Some((x, y)) => (true, x, y),
            None => (false, 0, 0),
        };
        let reply = self
            .connection
            .call_sync(
                Some(BUS_NAME),
                OBJECT_PATH,
                IFACE,
                "SetupPanel",
                Some(&(app_id, title, has_pos, x, y).to_variant()),
                Some(glib::VariantTy::new("(ub)").unwrap()),
                gio::DBusCallFlags::NO_AUTO_START,
                TIMEOUT_MS,
                None::<&gio::Cancellable>,
            )
            .ok()?;
        let ok = reply.child_value(1).get::<bool>().unwrap_or(false);
        ok.then(|| reply.child_value(0).get::<u32>())
            .flatten()
            .filter(|id| *id != 0)
    }

    pub fn panel_position(&self, id: u32) -> Option<(i32, i32)> {
        if id == 0 {
            return None;
        }
        let reply = self
            .connection
            .call_sync(
                Some(BUS_NAME),
                OBJECT_PATH,
                IFACE,
                "PanelPosition",
                Some(&(id,).to_variant()),
                Some(glib::VariantTy::new("(bii)").unwrap()),
                gio::DBusCallFlags::NO_AUTO_START,
                TIMEOUT_MS,
                None::<&gio::Cancellable>,
            )
            .ok()?;
        let ok = reply.child_value(0).get::<bool>().unwrap_or(false);
        if !ok {
            return None;
        }
        let x = reply.child_value(1).get::<i32>()?;
        let y = reply.child_value(2).get::<i32>()?;
        Some((x, y))
    }

    pub fn focus_is_within(&self, id: u32) -> bool {
        if id == 0 {
            return false;
        }
        self.connection
            .call_sync(
                Some(BUS_NAME),
                OBJECT_PATH,
                IFACE,
                "FocusIsWithin",
                Some(&(id,).to_variant()),
                Some(glib::VariantTy::new("(b)").unwrap()),
                gio::DBusCallFlags::NO_AUTO_START,
                TIMEOUT_MS,
                None::<&gio::Cancellable>,
            )
            .ok()
            .and_then(|reply| reply.child_value(0).get::<bool>())
            .unwrap_or(false)
    }

    pub fn is_available(&self) -> bool {
        self.active_window().is_some()
    }
}
