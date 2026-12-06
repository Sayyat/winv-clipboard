//! Checked X11 protocol requests through x11rb; no hand-written FFI or unsafe.
use crate::model::PasteShortcut;
use anyhow::{Context, Result, bail};
use std::collections::HashMap;
use x11rb::{
    connection::Connection,
    protocol::{xproto::*, xtest::ConnectionExt as _},
    rust_connection::RustConnection,
};

pub struct Backend {
    connection: RustConnection,
    root: Window,
    atoms: HashMap<&'static str, Atom>,
    keys: HashMap<u32, u8>,
}

const CONTROL: u32 = 0xffe3;
const SHIFT: u32 = 0xffe1;
const ALT: u32 = 0xffe9;
const V: u32 = 0x76;
const F12: u32 = 0xffc9;

impl Backend {
    pub fn connect() -> Result<Self> {
        let (connection, screen) =
            RustConnection::connect(None).context("Cannot connect to X11")?;
        let root = connection.setup().roots[screen].root;
        let mut atoms = HashMap::new();
        for name in [
            "_NET_ACTIVE_WINDOW",
            "_NET_WORKAREA",
            "_NET_WM_STATE",
            "_NET_WM_STATE_ABOVE",
            "_NET_WM_STATE_SKIP_TASKBAR",
            "_NET_WM_STATE_SKIP_PAGER",
            "_NET_MOVERESIZE_WINDOW",
            "CLIPBOARD",
        ] {
            atoms.insert(
                name,
                connection
                    .intern_atom(false, name.as_bytes())?
                    .reply()?
                    .atom,
            );
        }
        let setup = connection.setup();
        let first = setup.min_keycode;
        let mapping = connection
            .get_keyboard_mapping(first, setup.max_keycode - first + 1)?
            .reply()?;
        let mut keys = HashMap::new();
        for (index, symbols) in mapping
            .keysyms
            .chunks(mapping.keysyms_per_keycode as usize)
            .enumerate()
        {
            for symbol in symbols {
                keys.entry(*symbol).or_insert(first + index as u8);
            }
        }
        Ok(Self {
            connection,
            root,
            atoms,
            keys,
        })
    }
    fn atom(&self, name: &'static str) -> Atom {
        self.atoms[name]
    }
    pub fn active(&self) -> Result<Window> {
        let reply = self
            .connection
            .get_property(
                false,
                self.root,
                self.atom("_NET_ACTIVE_WINDOW"),
                AtomEnum::WINDOW,
                0,
                1,
            )?
            .reply()?;
        Ok(reply
            .value32()
            .and_then(|mut values| values.next())
            .unwrap_or(0))
    }
    pub fn class(&self, window: Window) -> Result<String> {
        if window == 0 {
            return Ok(String::new());
        }
        let data = self
            .connection
            .get_property(false, window, AtomEnum::WM_CLASS, AtomEnum::STRING, 0, 1024)?
            .reply()?
            .value;
        Ok(String::from_utf8_lossy(&data).replace('\0', " "))
    }
    pub fn focus_is_within(&self, window: Window) -> Result<bool> {
        let mut current = self.connection.get_input_focus()?.reply()?.focus;
        for _ in 0..32 {
            if current == window {
                return Ok(true);
            }
            if current <= 1 || current == self.root {
                return Ok(false);
            }
            let tree = self.connection.query_tree(current)?.reply()?;
            if tree.parent == current {
                return Ok(false);
            }
            current = tree.parent;
        }
        Ok(false)
    }
    pub fn activate(&self, window: Window) -> Result<()> {
        let event = ClientMessageEvent::new(
            32,
            window,
            self.atom("_NET_ACTIVE_WINDOW"),
            [2, 0, self.active()?, 0, 0],
        );
        self.connection
            .send_event(
                false,
                self.root,
                EventMask::SUBSTRUCTURE_REDIRECT | EventMask::SUBSTRUCTURE_NOTIFY,
                event,
            )?
            .check()?;
        self.connection.flush()?;
        Ok(())
    }
    pub fn modifiers_held(&self) -> Result<bool> {
        let held = self.connection.query_keymap()?.reply()?.keys;
        Ok(
            [CONTROL, SHIFT, ALT, 0xffe4, 0xffe2, 0xffea, 0xffeb, 0xffec]
                .iter()
                .any(|symbol| {
                    self.keys
                        .get(symbol)
                        .is_some_and(|code| held[usize::from(*code) / 8] & (1 << (*code % 8)) != 0)
                }),
        )
    }
    pub fn paste(&self, shortcut: PasteShortcut) -> Result<()> {
        let symbols: &[u32] = match shortcut {
            PasteShortcut::Ordinary => &[CONTROL, V],
            PasteShortcut::Terminal => &[CONTROL, SHIFT, V],
            PasteShortcut::CodeEmoji => &[CONTROL, ALT, SHIFT, F12],
        };
        let mut codes = Vec::new();
        for symbol in symbols {
            let Some(code) = self.keys.get(symbol).copied() else {
                bail!("Required paste key is not mapped");
            };
            codes.push(code);
        }
        let mut pressed = Vec::new();
        let result = (|| -> Result<()> {
            for code in codes {
                self.connection
                    .xtest_fake_input(KEY_PRESS_EVENT, code, 0, self.root, 0, 0, 0)?
                    .check()?;
                pressed.push(code);
            }
            Ok(())
        })();
        // Release every successfully pressed modifier even after an X11 error.
        for code in pressed.into_iter().rev() {
            let _ = self
                .connection
                .xtest_fake_input(KEY_RELEASE_EVENT, code, 0, self.root, 0, 0, 0)?
                .check();
        }
        self.connection.flush()?;
        result
    }
    pub fn popup_hints(&self, window: Window) -> Result<()> {
        // This surface is already mapped. EWMH requires a client message;
        // replacing the property only changes the advertised state, not the
        // WM's stacking layer. That made the target cover the panel per paste.
        for states in [
            [self.atom("_NET_WM_STATE_ABOVE"), 0],
            [
                self.atom("_NET_WM_STATE_SKIP_TASKBAR"),
                self.atom("_NET_WM_STATE_SKIP_PAGER"),
            ],
        ] {
            let event = ClientMessageEvent::new(
                32,
                window,
                self.atom("_NET_WM_STATE"),
                [1, states[0], states[1], 1, 0],
            );
            self.connection
                .send_event(
                    false,
                    self.root,
                    EventMask::SUBSTRUCTURE_REDIRECT | EventMask::SUBSTRUCTURE_NOTIFY,
                    event,
                )?
                .check()?;
        }
        self.connection.flush()?;
        Ok(())
    }
    pub fn window_position(&self, window: Window) -> Result<(i32, i32)> {
        let position = self
            .connection
            .translate_coordinates(window, self.root, 0, 0)?
            .reply()?;
        Ok((i32::from(position.dst_x), i32::from(position.dst_y)))
    }
    pub fn position_popup(
        &self,
        window: Window,
        logical_width: i32,
        logical_height: i32,
        scale: i32,
        preferred: Option<(i32, i32)>,
    ) -> Result<()> {
        let pointer = self.connection.query_pointer(self.root)?.reply()?;
        let geometry = self.connection.get_geometry(self.root)?.reply()?;
        let mut area = [0, 0, i32::from(geometry.width), i32::from(geometry.height)];
        let workarea = self
            .connection
            .get_property(
                false,
                self.root,
                self.atom("_NET_WORKAREA"),
                AtomEnum::CARDINAL,
                0,
                4,
            )?
            .reply()?;
        if let Some(values) = workarea.value32() {
            let values: Vec<_> = values.collect();
            if values.len() == 4 && values[2] > 0 && values[3] > 0 {
                for (i, value) in values.into_iter().enumerate() {
                    area[i] = value as i32;
                }
            }
        }
        let (preferred_x, preferred_y) = preferred.unwrap_or_else(|| {
            // Stay to one side of the pointer, rather than clamp the panel
            // over it when there is not enough space below or to the right.
            let gap = 12 * scale;
            let x = i32::from(pointer.root_x);
            let y = i32::from(pointer.root_y);
            (
                if x + gap + logical_width * scale <= area[0] + area[2] {
                    x + gap
                } else {
                    x - gap - logical_width * scale
                },
                if y + gap + logical_height * scale <= area[1] + area[3] {
                    y + gap
                } else {
                    y - gap - logical_height * scale
                },
            )
        });
        let x = preferred_x.clamp(
            area[0],
            (area[0] + area[2] - logical_width * scale).max(area[0]),
        );
        let y = preferred_y.clamp(
            area[1],
            (area[1] + area[3] - logical_height * scale).max(area[1]),
        );
        self.connection
            .configure_window(window, &ConfigureWindowAux::new().x(x).y(y))?
            .check()?;
        let event = ClientMessageEvent::new(
            32,
            window,
            self.atom("_NET_MOVERESIZE_WINDOW"),
            [
                1 | (1 << 8) | (1 << 9) | (2 << 12),
                x as u32,
                y as u32,
                0,
                0,
            ],
        );
        self.connection
            .send_event(
                false,
                self.root,
                EventMask::SUBSTRUCTURE_REDIRECT | EventMask::SUBSTRUCTURE_NOTIFY,
                event,
            )?
            .check()?;
        self.connection.flush()?;
        Ok(())
    }
}
