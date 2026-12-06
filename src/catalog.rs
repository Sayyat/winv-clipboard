//! Catalogs are embedded in the binary and decoded on first use, not at startup.
use crate::model::{Choice, ChoiceKind};
use serde::Deserialize;
use std::cell::OnceCell;

#[derive(Default)]
pub struct Catalog {
    emoji: OnceCell<Vec<Choice>>,
    kaomoji: OnceCell<Vec<Choice>>,
    symbol: OnceCell<Vec<Choice>>,
}

#[derive(Deserialize)]
struct EmojiFile {
    entries: Vec<(String, String, String, String)>,
}

// Keep Kazakh category searches available while displaying English labels.
fn group_alias(group: &str) -> &str {
    match group {
        "Smileys & Emotion" => "Жүздер мен сезімдер",
        "People & Body" => "Адамдар мен қимылдар",
        "Animals & Nature" => "Жануарлар мен табиғат",
        "Food & Drink" => "Тағамдар мен сусындар",
        "Travel & Places" => "Саяхат пен орындар",
        "Activities" => "Белсенділік пен мерекелер",
        "Objects" => "Заттар",
        "Symbols" => "Белгілер",
        "Flags" => "Жалаулар",
        _ => group,
    }
}

impl Catalog {
    pub fn loaded(&self) -> bool {
        self.emoji.get().is_some() || self.kaomoji.get().is_some() || self.symbol.get().is_some()
    }
    pub fn entries(&self, kind: ChoiceKind) -> &[Choice] {
        match kind {
            ChoiceKind::Emoji => self.emoji.get_or_init(|| {
                let file: EmojiFile = serde_json::from_str(include_str!("../data/emoji.json"))
                    .expect("valid embedded emoji data");
                file.entries
                    .into_iter()
                    .map(|(text, group, name, keywords)| Choice {
                        kind,
                        text,
                        category: group.clone(),
                        name,
                        keywords: format!("{keywords} {}", group_alias(&group)),
                    })
                    .collect()
            }),
            ChoiceKind::Kaomoji => self.kaomoji.get_or_init(|| {
                serde_json::from_str(include_str!("../data/kaomoji.json"))
                    .expect("valid embedded kaomoji data")
            }),
            ChoiceKind::Symbol => self.symbol.get_or_init(|| {
                serde_json::from_str(include_str!("../data/symbol.json"))
                    .expect("valid embedded symbol data")
            }),
        }
    }
    pub fn categories(&self, kind: ChoiceKind) -> Vec<String> {
        let mut result = Vec::new();
        for choice in self.entries(kind) {
            if !result.contains(&choice.category) {
                result.push(choice.category.clone());
            }
        }
        result
    }
    pub fn find(&self, kind: ChoiceKind, text: &str) -> Option<Choice> {
        self.entries(kind).iter().find(|c| c.text == text).cloned()
    }
    pub fn is_emoji(&self, text: &str) -> bool {
        text.len() <= 128 && self.find(ChoiceKind::Emoji, text).is_some()
    }
    pub fn search(&self, kind: ChoiceKind, query: &str, category: &str) -> Vec<Choice> {
        self.entries(kind)
            .iter()
            .filter(|c| (category.is_empty() || c.category == category) && c.matches(query))
            .cloned()
            .collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn offline_data_and_multilingual_search() {
        let c = Catalog::default();
        assert!(!c.loaded());
        assert_eq!(c.entries(ChoiceKind::Emoji).len(), 3944);
        assert_eq!(c.entries(ChoiceKind::Kaomoji).len(), 128);
        assert_eq!(c.entries(ChoiceKind::Symbol).len(), 793);
        assert_eq!(c.entries(ChoiceKind::Emoji)[0].name, "grinning face");
        assert_eq!(c.categories(ChoiceKind::Emoji)[0], "Smileys & Emotion");
        assert_eq!(c.categories(ChoiceKind::Kaomoji)[0], "Happy");
        assert_eq!(c.categories(ChoiceKind::Symbol)[0], "Punctuation");
        for text in ["👩‍💻", "👍🏽", "🇰🇿", "❤️", "🫠"] {
            assert!(c.is_emoji(text));
        }
        for query in ["cat", "мысық", "кошка"] {
            assert!(!c.search(ChoiceKind::Emoji, query, "").is_empty());
        }
        assert!(c.find(ChoiceKind::Symbol, "₸").is_some());
    }
}
