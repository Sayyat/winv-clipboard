//! Preferences are independent of clipboard history and saved atomically.
use crate::model::Tab;
use anyhow::{Context, Result, bail};
use gtk::{gdk, glib::translate::IntoGlib};
use serde::{Deserialize, Serialize};
use std::{
    fs,
    io::Write,
    os::unix::fs::{OpenOptionsExt, PermissionsExt},
    path::{Path, PathBuf},
};

pub const SHIFT: u16 = 1;
pub const CONTROL: u16 = 4;
pub const ALT: u16 = 8;
pub const SUPER: u16 = 64;
pub const MODIFIERS: u16 = SHIFT | CONTROL | ALT | SUPER;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct TabPreference {
    pub tab: Tab,
    pub visible: bool,
}
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct Preferences {
    pub tabs: Vec<TabPreference>,
    pub default_tab: Tab,
    pub panel_shortcut: String,
    pub emoji_shortcut: String,
}
impl Default for Preferences {
    fn default() -> Self {
        Self {
            tabs: Tab::ALL
                .map(|tab| TabPreference { tab, visible: true })
                .to_vec(),
            default_tab: Tab::Clipboard,
            panel_shortcut: "<Super>v".into(),
            emoji_shortcut: "<Super>period".into(),
        }
    }
}
impl Preferences {
    pub fn directory() -> PathBuf {
        std::env::var_os("XDG_CONFIG_HOME")
            .map(PathBuf::from)
            .unwrap_or_else(|| {
                PathBuf::from(std::env::var_os("HOME").expect("HOME is set")).join(".config")
            })
            .join("winv-clipboard")
    }
    pub fn path() -> PathBuf {
        Self::directory().join("settings.json")
    }
    pub fn load(path: &Path) -> Result<Self> {
        match fs::read(path) {
            Ok(bytes) => {
                let mut value: Self =
                    serde_json::from_slice(&bytes).context("Could not read saved settings")?;
                value.normalize()?;
                Ok(value)
            }
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Self::default()),
            Err(e) => Err(e.into()),
        }
    }
    pub fn save(&self, path: &Path) -> Result<()> {
        let mut checked = self.clone();
        checked.normalize()?;
        let directory = path.parent().context("Settings have no parent directory")?;
        fs::create_dir_all(directory)?;
        fs::set_permissions(directory, fs::Permissions::from_mode(0o700))?;
        let temporary = path.with_extension(format!("tmp-{}", std::process::id()));
        let result = (|| -> Result<()> {
            let mut file = fs::OpenOptions::new()
                .create_new(true)
                .write(true)
                .mode(0o600)
                .open(&temporary)?;
            file.write_all(&serde_json::to_vec_pretty(&checked)?)?;
            file.write_all(b"\n")?;
            file.sync_all()?;
            fs::rename(&temporary, path)?;
            Ok(())
        })();
        if result.is_err() {
            let _ = fs::remove_file(temporary);
        }
        result
    }
    pub fn visible(&self) -> Vec<Tab> {
        self.tabs
            .iter()
            .filter(|t| t.visible)
            .map(|t| t.tab)
            .collect()
    }
    pub fn is_visible(&self, tab: Tab) -> bool {
        self.tabs.iter().any(|t| t.tab == tab && t.visible)
    }
    pub fn cycle(&self, current: Tab, backwards: bool) -> Tab {
        let tabs = self.visible();
        let index = tabs.iter().position(|tab| *tab == current).unwrap_or(0);
        tabs[(index + if backwards { tabs.len() - 1 } else { 1 }) % tabs.len()]
    }
    pub fn reorder(&mut self, source: Tab, target: Tab, after: bool) {
        if source == target {
            return;
        }
        let Some(index) = self.tabs.iter().position(|t| t.tab == source) else {
            return;
        };
        let entry = self.tabs.remove(index);
        let index = self.tabs.iter().position(|t| t.tab == target).unwrap_or(0);
        self.tabs.insert(index + usize::from(after), entry);
    }
    pub fn normalize(&mut self) -> Result<()> {
        if self.tabs.len() != Tab::ALL.len()
            || Tab::ALL
                .iter()
                .any(|tab| self.tabs.iter().filter(|t| t.tab == *tab).count() != 1)
        {
            bail!("Each tab must appear exactly once in the tab order");
        }
        if self.visible().is_empty() {
            bail!("Keep at least one tab visible");
        }
        if !self.is_visible(self.default_tab) {
            bail!("The default tab must be visible");
        }
        for value in [&mut self.panel_shortcut, &mut self.emoji_shortcut] {
            *value = Shortcut::parse(value)?
                .map(|s| s.accelerator())
                .unwrap_or_default();
        }
        if !self.panel_shortcut.is_empty() && self.panel_shortcut == self.emoji_shortcut {
            bail!("Choose different shortcuts for the panel and Emoji");
        }
        Ok(())
    }
    pub fn bindings(&self) -> Vec<(Shortcut, Option<Tab>)> {
        [
            (self.panel_shortcut.as_str(), None),
            (
                if self.is_visible(Tab::Emoji) {
                    self.emoji_shortcut.as_str()
                } else {
                    ""
                },
                Some(Tab::Emoji),
            ),
        ]
        .into_iter()
        .filter_map(|(value, tab)| Shortcut::parse(value).ok().flatten().map(|s| (s, tab)))
        .collect()
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Shortcut {
    pub key: gdk::Key,
    pub modifiers: u16,
}
impl Shortcut {
    pub fn parse(text: &str) -> Result<Option<Self>> {
        let mut value = text.trim();
        if value.is_empty() {
            return Ok(None);
        }
        let mut modifiers = 0;
        while value.starts_with('<') {
            let end = value.find('>').context("Invalid shortcut")?;
            modifiers |= match value[1..end].to_lowercase().as_str() {
                "control" | "ctrl" | "primary" => CONTROL,
                "alt" | "mod1" => ALT,
                "shift" => SHIFT,
                "super" | "mod4" => SUPER,
                _ => bail!("Use Ctrl, Alt, Shift or Super as shortcut modifiers"),
            };
            value = &value[end + 1..];
        }
        let value = match value {
            "." => "period",
            "," => "comma",
            "/" => "slash",
            "-" => "minus",
            "=" => "equal",
            "+" => "plus",
            other => other,
        };
        let key = gdk::Key::from_name(value)
            .context("Unknown shortcut key")?
            .to_lower();
        Self::new(key, modifiers).map(Some)
    }
    pub fn new(key: gdk::Key, modifiers: u16) -> Result<Self> {
        let key = key.to_lower();
        let modifiers = modifiers & MODIFIERS;
        if Self::is_modifier(key) || key == gdk::Key::VoidSymbol {
            bail!("Press a key together with the modifiers");
        }
        let raw = key.into_glib();
        if modifiers & (CONTROL | ALT | SUPER) == 0 && !(0xffbe..=0xffe0).contains(&raw) {
            bail!("Use Ctrl, Alt or Super with the key, or choose a function key");
        }
        if (key == gdk::Key::v && (modifiers == CONTROL || modifiers == CONTROL | SHIFT))
            || (key == gdk::Key::F12 && modifiers == CONTROL | ALT | SHIFT)
        {
            bail!("That shortcut is used for pasting; choose another combination");
        }
        Ok(Self { key, modifiers })
    }
    pub fn is_modifier(key: gdk::Key) -> bool {
        matches!(
            key,
            gdk::Key::Shift_L
                | gdk::Key::Shift_R
                | gdk::Key::Control_L
                | gdk::Key::Control_R
                | gdk::Key::Alt_L
                | gdk::Key::Alt_R
                | gdk::Key::Super_L
                | gdk::Key::Super_R
                | gdk::Key::Meta_L
                | gdk::Key::Meta_R
                | gdk::Key::Hyper_L
                | gdk::Key::Hyper_R
                | gdk::Key::ISO_Level3_Shift
                | gdk::Key::Caps_Lock
                | gdk::Key::Num_Lock
        )
    }
    pub fn accelerator(self) -> String {
        let mut result = String::new();
        for (mask, name) in [
            (CONTROL, "Control"),
            (ALT, "Alt"),
            (SHIFT, "Shift"),
            (SUPER, "Super"),
        ] {
            if self.modifiers & mask != 0 {
                result.push_str(&format!("<{name}>"));
            }
        }
        result.push_str(self.key.name().as_deref().unwrap_or("VoidSymbol"));
        result
    }
    pub fn gdk_modifiers(self) -> gdk::ModifierType {
        let mut result = gdk::ModifierType::empty();
        for (mask, flag) in [
            (CONTROL, gdk::ModifierType::CONTROL_MASK),
            (ALT, gdk::ModifierType::ALT_MASK),
            (SHIFT, gdk::ModifierType::SHIFT_MASK),
            (SUPER, gdk::ModifierType::SUPER_MASK),
        ] {
            if self.modifiers & mask != 0 {
                result |= flag;
            }
        }
        result
    }
    pub fn label(self) -> String {
        let mut parts = Vec::new();
        for (mask, name) in [
            (CONTROL, "Ctrl"),
            (ALT, "Alt"),
            (SHIFT, "Shift"),
            (SUPER, "Super"),
        ] {
            if self.modifiers & mask != 0 {
                parts.push(name.to_string());
            }
        }
        parts.push(match self.key.name().as_deref().unwrap_or("") {
            "period" => ".".into(),
            "comma" => ",".into(),
            name if name.len() == 1 => name.to_uppercase(),
            name => name.into(),
        });
        parts.join("+")
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn reorder_visibility_default_and_round_trip() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let path = temp.path().join("preferences/settings.json");
        let mut p = Preferences::default();
        p.reorder(Tab::Clipboard, Tab::Recent, false);
        p.tabs
            .iter_mut()
            .find(|t| t.tab == Tab::Symbol)
            .unwrap()
            .visible = false;
        p.default_tab = Tab::Emoji;
        p.panel_shortcut = "<Control><Alt>q".into();
        p.save(&path)?;
        assert_eq!(Preferences::load(&path)?, p);
        assert_eq!(p.visible()[0], Tab::Clipboard);
        assert_eq!(p.cycle(Tab::Kaomoji, false), Tab::Clipboard);
        assert_eq!(fs::metadata(&path)?.permissions().mode() & 0o777, 0o600);
        assert_eq!(
            fs::metadata(path.parent().unwrap())?.permissions().mode() & 0o777,
            0o700
        );
        Ok(())
    }
    #[test]
    fn invalid_preferences_never_overwrite_working_file() -> Result<()> {
        let t = tempfile::tempdir()?;
        let path = t.path().join("settings.json");
        let mut p = Preferences::default();
        p.save(&path)?;
        let before = fs::read(&path)?;
        p.tabs[0].tab = Tab::Emoji;
        assert!(p.save(&path).is_err());
        assert_eq!(fs::read(&path)?, before);
        let mut p = Preferences::default();
        for tab in &mut p.tabs {
            tab.visible = false;
        }
        assert!(p.normalize().is_err());
        let mut p = Preferences::default();
        p.tabs[4].visible = false;
        assert!(p.normalize().is_err());
        let mut p = Preferences {
            emoji_shortcut: "<Mod4>V".into(),
            ..Preferences::default()
        };
        assert!(p.normalize().is_err());
        Ok(())
    }
    #[test]
    fn shortcuts_normalize_and_protect_paste_keys() -> Result<()> {
        assert_eq!(
            Shortcut::parse("<Mod4>V")?.unwrap().accelerator(),
            "<Super>v"
        );
        assert_eq!(
            Shortcut::parse("<Super>.")?.unwrap().accelerator(),
            "<Super>period"
        );
        for invalid in [
            "x",
            "<Shift>a",
            "<Super>",
            "<Ctrl>v",
            "<Control><Shift>v",
            "<Control><Alt><Shift>F12",
        ] {
            assert!(Shortcut::parse(invalid).is_err(), "{invalid}");
        }
        let mut p = Preferences::default();
        p.tabs[1].visible = false;
        assert_eq!(p.bindings().len(), 1);
        Ok(())
    }
}
