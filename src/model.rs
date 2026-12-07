//! Shared data types. This module does not know about GTK, SQLite or X11.
use anyhow::{Result, bail};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

pub const MAX_ITEM_BYTES: usize = 8 * 1024 * 1024;
pub const MAX_ITEMS: usize = 100;
pub const MAX_TOTAL_BYTES: usize = 48 * 1024 * 1024;
pub const MAX_RECENT: usize = 60;
pub const PAGE_SIZE: usize = 96;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ClipKind {
    Text,
    Image,
}

impl ClipKind {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Text => "text",
            Self::Image => "image",
        }
    }
    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "text" => Some(Self::Text),
            "image" => Some(Self::Image),
            _ => None,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Item {
    pub id: String,
    pub kind: ClipKind,
    pub data: Vec<u8>,
}

impl Item {
    pub fn new(kind: ClipKind, data: Vec<u8>) -> Result<Self> {
        if data.is_empty() || data.len() > MAX_ITEM_BYTES {
            bail!("Invalid clipboard item size");
        }
        if kind == ClipKind::Text {
            std::str::from_utf8(&data)?;
        }
        // Same byte format as Python's Item.create, so existing IDs stay valid.
        let mut hash = Sha256::new();
        hash.update(kind.as_str().as_bytes());
        hash.update([0]);
        hash.update(&data);
        Ok(Self {
            id: format!("{:x}", hash.finalize()),
            kind,
            data,
        })
    }
    pub fn text(value: &str) -> Result<Self> {
        Self::new(ClipKind::Text, value.as_bytes().to_vec())
    }
    pub fn as_text(&self) -> Option<&str> {
        (self.kind == ClipKind::Text)
            .then(|| std::str::from_utf8(&self.data).ok())
            .flatten()
    }
    pub fn matches(&self, query: &str) -> bool {
        self.as_text()
            .unwrap_or("Image сурет")
            .to_lowercase()
            .contains(&query.to_lowercase())
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ChoiceKind {
    Emoji,
    Kaomoji,
    Symbol,
}

impl ChoiceKind {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Emoji => "emoji",
            Self::Kaomoji => "kaomoji",
            Self::Symbol => "symbol",
        }
    }
    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "emoji" => Some(Self::Emoji),
            "kaomoji" => Some(Self::Kaomoji),
            "symbol" => Some(Self::Symbol),
            _ => None,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct Choice {
    pub kind: ChoiceKind,
    pub text: String,
    pub category: String,
    pub name: String,
    pub keywords: String,
}

impl Choice {
    pub fn matches(&self, query: &str) -> bool {
        let haystack = format!(
            "{} {} {} {}",
            self.text, self.name, self.category, self.keywords
        )
        .to_lowercase();
        query
            .to_lowercase()
            .split_whitespace()
            .all(|word| haystack.contains(word))
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Tab {
    Recent,
    Emoji,
    Kaomoji,
    Symbol,
    Clipboard,
}

impl Tab {
    pub fn parse(value: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|tab| tab.key() == value)
    }
    pub const ALL: [Self; 5] = [
        Self::Recent,
        Self::Emoji,
        Self::Kaomoji,
        Self::Symbol,
        Self::Clipboard,
    ];
    pub fn key(self) -> &'static str {
        match self {
            Self::Recent => "recent",
            Self::Emoji => "emoji",
            Self::Kaomoji => "kaomoji",
            Self::Symbol => "symbol",
            Self::Clipboard => "clipboard",
        }
    }
    pub fn label(self) -> &'static str {
        match self {
            Self::Recent => "Recent",
            Self::Emoji => "Emoji",
            Self::Kaomoji => "Kaomoji",
            Self::Symbol => "Symbols",
            Self::Clipboard => "Clipboard",
        }
    }
    pub fn icon(self) -> &'static str {
        match self {
            Self::Recent => "document-open-recent-symbolic",
            Self::Emoji => "face-smile-symbolic",
            Self::Kaomoji => "(ツ)",
            Self::Symbol => "Ω",
            Self::Clipboard => "edit-paste-symbolic",
        }
    }
    pub fn kind(self) -> Option<ChoiceKind> {
        match self {
            Self::Emoji => Some(ChoiceKind::Emoji),
            Self::Kaomoji => Some(ChoiceKind::Kaomoji),
            Self::Symbol => Some(ChoiceKind::Symbol),
            _ => None,
        }
    }
    pub fn next(self, backwards: bool) -> Self {
        let index = Self::ALL.iter().position(|tab| *tab == self).unwrap_or(0);
        Self::ALL[(index + if backwards { 4 } else { 1 }) % 5]
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PasteShortcut {
    Ordinary,
    Terminal,
    CodeEmoji,
}

pub fn is_terminal(class: &str) -> bool {
    let class = class.to_lowercase();
    class.split([' ', '.', '_', '-']).any(|word| {
        matches!(
            word,
            "terminal"
                | "kgx"
                | "konsole"
                | "kitty"
                | "alacritty"
                | "wezterm"
                | "tilix"
                | "terminator"
                | "xterm"
                | "uxterm"
                | "rxvt"
                | "urxvt"
                | "foot"
                | "ghostty"
                | "guake"
                | "tilda"
                | "terminology"
                | "sakura"
        )
    })
}

pub fn paste_plan(
    item: &Item,
    emoji: bool,
    class: &str,
    code_ready: bool,
) -> Result<(Item, PasteShortcut)> {
    if is_terminal(class) {
        let mut data = item.data.clone();
        if emoji && item.kind == ClipKind::Text {
            data.push(b' ');
        }
        return Ok((Item::new(item.kind, data)?, PasteShortcut::Terminal));
    }
    let code = class
        .to_lowercase()
        .split([' ', '.', '_', '-'])
        .any(|word| word == "code");
    Ok((
        item.clone(),
        if emoji && code && code_ready {
            PasteShortcut::CodeEmoji
        } else {
            PasteShortcut::Ordinary
        },
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn unicode_and_ids_are_stable() {
        assert_eq!(Item::text("👩‍💻").unwrap().as_text(), Some("👩‍💻"));
        assert_eq!(
            Item::text("30").unwrap().id,
            "cafc604b8b9b2409aa0b13eb49b8d98d9beb97b83960000c64d3287d30fb4f0b"
        );
    }
    #[test]
    fn emoji_gap_is_terminal_only() {
        let item = Item::text("🫠").unwrap();
        assert_eq!(
            paste_plan(&item, true, "Gnome-terminal", true)
                .unwrap()
                .0
                .as_text(),
            Some("🫠 ")
        );
        assert_eq!(
            paste_plan(&item, false, "Gnome-terminal", true)
                .unwrap()
                .0
                .as_text(),
            Some("🫠")
        );
        assert_eq!(
            paste_plan(&item, true, "code_code Code", true).unwrap().1,
            PasteShortcut::CodeEmoji
        );
        assert_eq!(
            paste_plan(&item, true, "code_code Code", false).unwrap().1,
            PasteShortcut::Ordinary
        );
        assert_eq!(
            paste_plan(&item, true, "google-chrome", true)
                .unwrap()
                .0
                .as_text(),
            Some("🫠")
        );
    }
}
