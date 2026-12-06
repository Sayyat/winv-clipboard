"""Small, lazy, offline text catalogs; no GUI or platform dependencies."""
from dataclasses import dataclass
import json
from pathlib import Path
import unicodedata

EMOJI_GROUPS = {
    'Smileys & Emotion': 'Жүздер мен сезімдер', 'People & Body': 'Адамдар мен қимылдар',
    'Animals & Nature': 'Жануарлар мен табиғат', 'Food & Drink': 'Тағамдар мен сусындар',
    'Travel & Places': 'Саяхат пен орындар', 'Activities': 'Белсенділік пен мерекелер',
    'Objects': 'Заттар', 'Symbols': 'Белгілер', 'Flags': 'Жалаулар',
}


@dataclass(frozen=True)
class Choice:
    kind: str
    text: str
    category: str
    name: str
    keywords: str = ''

    def matches(self, query):
        haystack = f'{self.text} {self.name} {self.category} {self.keywords}'.casefold()
        return all(word in haystack for word in query.casefold().split())


KAOMOJI = (
    ('Қуаныш', 'happy joy smile радость улыбка күлу қуаныш', (
        '(＾▽＾)', '(≧▽≦)', 'ヽ(・∀・)ﾉ', '(o^▽^o)', '(⌒▽⌒)☆', '(*^‿^*)',
        '(´｡• ω •｡`)', '(✯◡✯)', '(´• ω •`)', '(⌒‿⌒)', '(◕‿◕)', '(｡◕‿◕｡)',
        '(ᵔ◡ᵔ)', '(￣▽￣)', '(´∀｀)', '(*≧ω≦*)', '٩(◕‿◕｡)۶', '(ﾉ´ヮ`)ﾉ*: ･ﾟ',
        '(´｡• ᵕ •｡`)', 'ヽ(*・ω・)ﾉ', '(⌒ω⌒)', '(o･ω･o)', '(๑˃ᴗ˂)ﻭ', '(❁´◡`❁)',
    )),
    ('Махаббат', 'love heart hug kiss любовь сердце обнять махаббат жүрек', (
        '(♡˙︶˙♡)', '(´｡• ᵕ •｡`) ♡', '(｡♥‿♥｡)', '(♡°▽°♡)', '♡(｡- ω -)',
        '(´ ω `♡)', '(♡μ_μ)', '(づ｡◕‿‿◕｡)づ', '(つ≧▽≦)つ', '⊂(・▽・⊂)',
        '(っ˘з(˘⌣˘ )', '( ˘ ³˘)♥', 'ლ(´ڡ`ლ)', '(｡･ω･｡)ﾉ♡', '(๑♡⌓♡๑)',
    )),
    ('Мұң', 'sad cry sorry tears sadness грусть слезы жылау мұң кешір', (
        '(╥﹏╥)', '(T_T)', '(ಥ﹏ಥ)', '(；ω；)', '(｡•́︿•̀｡)', '(っ˘̩╭╮˘̩)っ',
        '(｡╯︵╰｡)', '(´；д；`)', '(ノ_<。)', '(μ_μ)', '(｡•́‿•̀｡)', '(つω`｡)',
        '(︶︹︺)', '(｡T ω T｡)', '(ノωヽ)', '(>_<)', '(｡•́︵•̀｡)',
    )),
    ('Ашу', 'angry rage table flip злость гнев ашу үстел', (
        '(╬ಠ益ಠ)', '(＃`Д´)', '(눈_눈)', '(ಠ_ಠ)', '(¬_¬)', '(；￣Д￣)',
        '(ノ°益°)ノ', '(╯°□°）╯︵ ┻━┻', '┬─┬ノ( º _ ºノ)', r'┻━┻︵ \(°□°)/ ︵ ┻━┻',
        'ヽ( `д´*)ノ', '(҂ `з´ )', '٩(ఠ益ఠ)۶', '(ง •̀_•́)ง', '(ノಠ益ಠ)ノ彡┻━┻',
    )),
    ('Таңғалу', 'surprise confused shock doubt удивление шок таңғалу', (
        '(⊙_⊙)', '(°ロ°)', '(O_O)', '(⊙ω⊙)', '(・_・;)', '(・・ ) ?',
        '(・・;)ゞ', '(・・?)', '(°Д°)', '(ﾟヮﾟ)', '(⊙_☉)', 'Σ(°△°|||)',
        r'¯\_(ツ)_/¯', '┐(￣ヘ￣)┌', '╮(￣_￣)╭', '(￢_￢)',
    )),
    ('Қимылдар', 'action hello goodbye dance wink sleep yes no привет пока танец ұйқы сәлем', (
        '(・ω・)ノ', '(￣▽￣)ノ', 'ヾ(・ω・*)', '(｡•̀ᴗ-)✧', '(^_~)', '(－ω－) zzZ',
        '(￣o￣) . z Z', '(∪｡∪)｡｡｡zzZ', '♪ヽ(⌒o⌒)人(⌒-⌒)ﾉ♪', '♪┏(・o･)┛♪',
        '(•̀ᴗ•́)و', '(ง •̀ω•́)ง', '(￣^￣)ゞ', '(｀･ω･´)ゞ', '(^-^)ゝ',
        '(⌐■_■)', '( •_•)>⌐■-■', '(☞ﾟヮﾟ)☞', '☜(ﾟヮﾟ☜)', '(☞ﾟ∀ﾟ)☞',
        '(づ￣ ³￣)づ', '( -_・)', '(・_・)b', '(＾-＾)旦', '(o_ _)ﾉ彡☆',
    )),
    ('Жануарлар', 'animal cat dog bear rabbit животные кот собака мысық ит аю қоян', (
        '(=^･ω･^=)', '(=^･ｪ･^=)', '(=｀ω´=)', '(=；ェ；=)', 'ʕ•ᴥ•ʔ', 'ʕっ•ᴥ•ʔっ',
        'ʕ •̀ ω •́ ʔ', 'ฅ^•ﻌ•^ฅ', 'U・ᴥ・U', 'U＾ェ＾U', '／(･ × ･)＼',
        '／(^ × ^)＼', 'ᘛ⁐̤ᕐᐷ', '(•ө•)', '(◉Θ◉)', '(･Θ･)',
    )),
)

SYMBOL_GROUPS = (
    ('Тыныс белгілері', 'punctuation copyright trademark кавычки тире тыныс тырнақша',
     '—–―…·•‣«»‹›„“”‘’‚‛№§¶†‡‰‱¿¡©®™℠℗′″‴※⁂⁎⁑'),
    ('Валюталар', 'currency money теңге tenge ruble dollar euro валюта деньги рубль',
     '$¢£¤¥€₸₽₴₹₩₪₫₺₼₾฿₿' + ''.join(map(chr, range(0x20A0, 0x20C1)))),
    ('Математика', 'math mathematics plus minus тең қосу алу математика плюс минус',
     '±×÷−=≠≈≡≤≥∞√∑∏∫∂∆∇∈∉∅∩∪⊂⊃⊆⊇∀∃∧∨¬⊕⊗∝∠⊥∴∵'
     + ''.join(map(chr, range(0x2200, 0x2300)))),
    ('Көрсеткілер', 'arrow direction left right up down стрелка сол оң жоғары төмен',
     ''.join(map(chr, range(0x2190, 0x2200))) + ''.join(map(chr, range(0x27F0, 0x2800)))),
    ('Геометрия', 'shape circle square triangle check geometry круг квадрат белгі шеңбер',
     '✓✔✕✖✗✘★☆♥♡♠♣♦♤♧♢' + ''.join(map(chr, range(0x25A0, 0x2600)))),
    ('Өлшемдер', 'unit degree temperature number fraction superscript градус дробь өлшем сан',
     '°℃℉Kℓ℮ΩÅµℏℎℕℤℚℝℂℙℵ¹²³⁰⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎'
     '¼½¾⅓⅔⅕⅖⅗⅘⅙⅚⅛⅜⅝⅞' + ''.join(map(chr, range(0x2460, 0x2474)))),
    ('Грек әріптері', 'greek letter alphabet alpha beta gamma omega греческий әріп',
     'ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩαβγδεζηθικλμνξοπρσςτυφχψω'),
    ('Латын әріптері', 'latin letter accented диакритика латинский әріп',
     ''.join(map(chr, range(0xC0, 0x100))) + 'ŒœŠšŽžŸƒŁłĐđĞğİıŞşƏə'),
)


class Catalog:
    def __init__(self):
        self._collections = {}
        self._lookup = {}

    def entries(self, kind):
        if kind in self._collections:
            return self._collections[kind]
        if kind == 'emoji':
            data = json.loads((Path(__file__).parent / 'data/emoji.json').read_text())
            choices = [Choice(kind, text, EMOJI_GROUPS.get(group, group), name, keywords + ' ' + group)
                       for text, group, name, keywords in data['entries']]
        elif kind == 'kaomoji':
            choices = [Choice(kind, text, category, category, keywords)
                       for category, keywords, faces in KAOMOJI for text in faces]
        elif kind == 'symbol':
            choices = [Choice(kind, text, category, unicodedata.name(text, text), keywords)
                       for category, keywords, characters in SYMBOL_GROUPS for text in characters
                       if unicodedata.category(text) not in ('Cn', 'Cc', 'Cs')]
        else:
            raise ValueError('Unknown catalog: ' + kind)
        # Categories may overlap, but a character has one tile and one recent entry.
        unique = {}
        for choice in choices:
            unique.setdefault(choice.text, choice)
        result = tuple(unique.values())
        self._collections[kind] = result
        self._lookup.update(((kind, choice.text), choice) for choice in result)
        return result

    def categories(self, kind):
        return tuple(dict.fromkeys(choice.category for choice in self.entries(kind)))

    def find(self, kind, text):
        self.entries(kind)
        return self._lookup.get((kind, text))

    def search(self, kind, query='', category=''):
        return [choice for choice in self.entries(kind)
                if (not category or choice.category == category) and choice.matches(query)]
