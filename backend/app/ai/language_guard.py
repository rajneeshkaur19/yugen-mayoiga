"""Language fidelity guard for AI-generated narrative and choice outputs.

Ensures that when a non-English language (Japanese, Hindi, or French) is
requested, the model's output actually matches that language rather than
silently returning English or another unrelated script.
"""

from __future__ import annotations

import re
from typing import Tuple

_JAPANESE_SCRIPT_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff\u4e00-\u9fff]")
_DEVANAGARI_SCRIPT_RE = re.compile(r"[\u0900-\u097f]")
# Permit ASCII, Latin accents/macrons (e.g. Yūgen, café), general punctuation, and €
_NON_ENGLISH_SCRIPT_RE = re.compile(
    r"[^\x00-\x7f\u00a0-\u024f\u1e00-\u1eff\u2000-\u206f\u20ac]"
)

# Markers distinctive of French prose: French diacritics, French elisions
# (l', d', c', qu', j', s', n' before a vowel/h), and common French words
# that do not overlap with everyday English words (avoiding e.g. son/ton/plus).
_FRENCH_MARKERS_RE = re.compile(
    r"[àâäæçéèêëîïôœùûüÿ]|"
    r"(?:^|[\s\"'(\[])(?:[lcdjsn]|qu)[’'][a-zàâäæçéèêëîïôœùûüÿh]|"
    r"\b(le|la|les|un|une|des|et|ou|dans|sur|sous|vers|chez|sans|avec|pour|"
    r"est|sont|suis|sommes|êtes|vous|nous|je|tu|il|elle|ils|elles|"
    r"ce|cet|cette|ces|qui|que|quoi|dont|mais|où|pas|aux|du|au|"
    r"mon|ma|ta|sa|mes|tes|ses|nos|vos|leur|leurs|ici|rien|tout)\b",
    re.IGNORECASE,
)

# Characters permitted in French text (printable ASCII, whitespace, Latin-1 accents,
# œ/Œ/Ÿ, Unicode general punctuation like curly quotes/em-dash/ellipsis, and €).
# Any character outside this set (e.g. Japanese, Devanagari, Cyrillic, Arabic) is non-French.
_NON_FRENCH_SCRIPT_RE = re.compile(
    r"[^\x20-\x7e\r\n\t\u00a0-\u00ff\u0152\u0153\u0178\u2000-\u206f\u20ac]"
)

# Conservative detection of purely ASCII English text used when checking short
# French outputs (< 25 chars) that contain no French diacritics or markers.
# Carefully excludes French homographs such as "a", "or", "but", "on", "an", "as".
_ENGLISH_ONLY_WORDS_RE = re.compile(
    r"\b(the|of|in|at|to|for|and|with|from|that|this|these|those|"
    r"is|are|was|were|has|have|had|not|be|been|by|if|then|than|"
    r"will|would|could|should|may|might|must|its|his|her|their|our|your|my|"
    r"we|they|you|he|she|it|what|where|when|how|why|who|"
    r"into|onto|upon|out|up|down|away|about|through|over|under|again|"
    r"look|open|close|walk|step|run|ask|tell|speak|wait|follow|"
    r"examine|inspect|search|check|please|clarify|specify|choose|select|"
    r"enter|unknown|stay|eerie|gloomy|bleak|ominous|dark|cold|old|"
    r"mist|fog|shrine|door|path|light|wind|night)\b",
    re.IGNORECASE,
)
_NON_ASCII_RE = re.compile(r"[^\x00-\x7f]")
# Characters permitted in English text (printable ASCII, whitespace, Latin-1/Latin
# Extended-A loanwords/names like "Yūgen" or "café", and general Unicode punctuation).
_NON_ENGLISH_SCRIPT_RE = re.compile(
    r"[^\x20-\x7e\r\n\t\u00a0-\u017f\u2000-\u206f\u20ac]"
)


def _is_clearly_english(text: str) -> bool:
    """Return True when an ASCII-only string unambiguously looks like English."""
    if _NON_ASCII_RE.search(text):
        return False
    words = text.strip().split()
    if not words:
        return False
    if _ENGLISH_ONLY_WORDS_RE.search(text):
        return True
    # 4+ ASCII-only words with zero French markers almost certainly aren't French
    if len(words) >= 4:
        return True
    return False


def validate_output_language(text: str, story_language: str) -> Tuple[bool, str | None]:
    """Check whether ``text`` plausibly matches ``story_language``.

    Returns ``(True, None)`` when valid, or ``(False, reason)`` when the output
    clearly fails to match the requested language.
    """
    lang = (story_language or "English").strip()
    clean = (text or "").strip()
    if not clean:
        return False, f"Empty output received for requested language '{lang}'."

    if lang == "Japanese":
        if not _JAPANESE_SCRIPT_RE.search(clean):
            return (
                False,
                "Model output did not contain Japanese script (Hiragana/Katakana/Kanji) "
                "even though Japanese was requested.",
            )
        if len(_ENGLISH_ONLY_WORDS_RE.findall(clean)) >= 4:
            return (
                False,
                "Model output for Japanese contained substantial English prose instead of pure Japanese.",
            )
        return True, None

    if lang == "Hindi":
        if not _DEVANAGARI_SCRIPT_RE.search(clean):
            return (
                False,
                "Model output did not contain Devanagari script "
                "even though Hindi was requested.",
            )
        if len(_ENGLISH_ONLY_WORDS_RE.findall(clean)) >= 4:
            return (
                False,
                "Model output for Hindi contained substantial English prose instead of pure Hindi.",
            )
        return True, None

    if lang == "French":
        if _NON_FRENCH_SCRIPT_RE.search(clean):
            return (
                False,
                "Model output contained non-French script characters even though French was requested.",
            )

        if _FRENCH_MARKERS_RE.search(clean):
            return True, None

        if len(clean) >= 25:
            return (
                False,
                "Model output did not appear to be in French even though French was requested.",
            )

        # Short text (< 25 chars) without French markers: reject clearly English
        # strings, while conservatively allowing short proper nouns (e.g. "Mayoiga")
        # and unaccented 1-3 word French phrases (e.g. "Attendre ici", "Sanctuaire").
        if _is_clearly_english(clean):
            return (
                False,
                "Short output appears to be English rather than French even though French was requested.",
            )
        return True, None

    if lang == "English":
        if _JAPANESE_SCRIPT_RE.search(clean) or _DEVANAGARI_SCRIPT_RE.search(clean) or _NON_ENGLISH_SCRIPT_RE.search(clean):
            return (
                False,
                "Model output contained non-English script characters even though English was requested.",
            )
        if len(clean) >= 25 and _FRENCH_MARKERS_RE.search(clean) and not _ENGLISH_ONLY_WORDS_RE.search(clean):
            return (
                False,
                "Model output appears to be in French rather than English even though English was requested.",
            )
        return True, None

    return True, None


def language_script_directive(story_language: str) -> str:
    """Return an explicit, unambiguous language & script directive for prompts."""
    lang = (story_language or "English").strip()
    if lang == "Japanese":
        return (
            "CRITICAL LANGUAGE REQUIREMENT: Write ALL player-facing prose, titles, moods, "
            "summaries, dialogue, and choice text in natural Japanese (日本語 — Kanji, Hiragana, "
            "and Katakana). Do NOT write English prose."
        )
    if lang == "Hindi":
        return (
            "CRITICAL LANGUAGE REQUIREMENT: Write ALL player-facing prose, titles, moods, "
            "summaries, dialogue, and choice text in natural Hindi using Devanagari script "
            "(हिन्दी — देवनागरी लिपि). Do NOT write English or Romanized Hindi."
        )
    if lang == "French":
        return (
            "CRITICAL LANGUAGE REQUIREMENT: Write ALL player-facing prose, titles, moods, "
            "summaries, dialogue, and choice text in natural French (Français). "
            "Do NOT write English prose."
        )
    return (
        "LANGUAGE REQUIREMENT: Write ALL player-facing prose, titles, moods, "
        "summaries, dialogue, and choice text in natural English."
    )


_LANG_CODE_MAP = {
    "english": "en",
    "en": "en",
    "hindi": "hi",
    "hi": "hi",
    "japanese": "ja",
    "ja": "ja",
    "french": "fr",
    "fr": "fr",
}

_GENRE_LOCALIZED: dict[str, dict[str, str]] = {
    "mystery": {"en": "Mystery", "hi": "रहस्य", "ja": "ミステリー", "fr": "Mystère"},
    "psychological thriller": {
        "en": "Psychological Thriller",
        "hi": "मनोवैज्ञानिक थ्रिलर",
        "ja": "サイコスリラー",
        "fr": "Thriller psychologique",
    },
    "dark fantasy": {
        "en": "Dark Fantasy",
        "hi": "डार्क फ़ैंटेसी",
        "ja": "ダークファンタジー",
        "fr": "Dark Fantasy",
    },
    "horror": {"en": "Horror", "hi": "हॉरर", "ja": "ホラー", "fr": "Horreur"},
    "romance": {"en": "Romance", "hi": "रोमांस", "ja": "ロマンス", "fr": "Romance"},
    "adventure": {"en": "Adventure", "hi": "साहसिक कथा", "ja": "冒険", "fr": "Aventure"},
}

_SEASON_LOCALIZED: dict[str, dict[str, str]] = {
    "spring": {"en": "Spring", "hi": "वसंत", "ja": "春", "fr": "printemps"},
    "summer": {"en": "Summer", "hi": "ग्रीष्म", "ja": "夏", "fr": "été"},
    "autumn": {"en": "Autumn", "hi": "शरद", "ja": "秋", "fr": "automne"},
    "winter": {"en": "Winter", "hi": "शीत", "ja": "冬", "fr": "hiver"},
}

_MOOD_LOCALIZED: dict[str, dict[str, str]] = {
    "tense": {"en": "Tense", "hi": "तनावपूर्ण", "ja": "緊迫", "fr": "Tendu"},
    "eerie": {"en": "Eerie", "hi": "रहस्यमय", "ja": "不気味", "fr": "Inquiétant"},
    "melancholic": {"en": "Melancholic", "hi": "उदास", "ja": "哀愁", "fr": "Mélancolique"},
    "suspenseful": {"en": "Suspenseful", "hi": "सस्पेंस से भरा", "ja": "緊迫感", "fr": "Plein de suspense"},
    "quiet": {"en": "Quiet", "hi": "शांत", "ja": "静穏", "fr": "Calme"},
    "unsettling": {"en": "Unsettling", "hi": "बेचैन करने वाला", "ja": "不穏", "fr": "Troublant"},
    "dreamlike": {"en": "Dreamlike", "hi": "स्वप्निल", "ja": "幻想的", "fr": "Onirique"},
    "atmospheric": {"en": "Atmospheric", "hi": "भावपूर्ण", "ja": "幽玄", "fr": "Atmosphérique"},
    "uneasy": {"en": "Uneasy", "hi": "असहज", "ja": "胸騒ぎ", "fr": "Malaisant"},
    "reflective": {"en": "Reflective", "hi": "चिंतनशील", "ja": "静思", "fr": "Réfléchi"},
    "misty": {"en": "Misty", "hi": "धुंध भरा", "ja": "霧深い", "fr": "Brumeux"},
    "submerged": {"en": "Submerged", "hi": "गहरे रहस्य में डूबा", "ja": "沈潜", "fr": "Submergé"},
    "revealed": {"en": "Revealed", "hi": "उद्घाटित", "ja": "開示", "fr": "Révélé"},
    "eternal": {"en": "Eternal", "hi": "शाश्वत", "ja": "永遠", "fr": "Éternel"},
    "twilight": {"en": "Twilight", "hi": "गोधूलि", "ja": "黄昏", "fr": "Crépusculaire"},
    "resolved": {"en": "Resolved", "hi": "सुलझा हुआ", "ja": "解決", "fr": "Résolu"},
    "bittersweet": {"en": "Bittersweet", "hi": "खट्टा-मीठा", "ja": "ほろ苦い", "fr": "Doux-amer"},
}

_CURATED_SETTING_DESC: list[tuple[tuple[str, ...], dict[str, str]]] = [
    (
        ("bamboo grove", "whispering path", "bamboo stalks"),
        {
            "hi": "आधी रात की हवा में आपस में टकराते ऊँचे हरे बाँस के झुरमुटों के बीच प्राचीन पत्थर की वेदियाँ और फीके चढ़ावे छिपे हैं।",
            "ja": "真夜中の風に揺れて鳴り合う高い竹林の奥に、苔むした石壇と色褪せた供物がひっそりと隠されている。",
            "fr": "De hauts bambous claquent dans le vent de minuit, dissimulant des autels de pierre et des offrandes fanées.",
        },
    ),
    (
        ("rain-soaked shrine", "mountain shrine", "torii"),
        {
            "hi": "बारिश से भीगे देवदार के पेड़ों के बीच काई से ढँका तोरी द्वार और मद्धिम पत्थर के दीये अतीत की गूँज संजोए हुए हैं।",
            "ja": "雨に濡れた杉木立の合間、苔むした鳥居と石灯籠が忘れられた祈りの気配を静かに宿している。",
            "fr": "Sous la pluie battante, un portique torii couvert de mousse et des lanternes de pierre veillent parmi les cèdres.",
        },
    ),
    (
        ("silent station", "railway", "platform"),
        {
            "hi": "घने कोहरे में डूबे सुनसान रेलवे प्लेटफ़ॉर्म पर घड़ी की सुइयाँ रुकी हैं और पुरानी लालटेन पटरियों पर धुंधली रोशनी डालती है।",
            "ja": "深い霧に閉ざされた無人駅のホームで時計は止まり、古びた灯りが線路の闇をかすかに照らしている。",
            "fr": "Sur le quai désert noyé de brume, l'horloge est figée et une lanterne éclaire faiblement les rails abandonnés.",
        },
    ),
    (
        ("forgotten village", "midnight village", "cobblestone"),
        {
            "hi": "मध्यरात्रि की धुंध में सोए हुए गाँव की पथरीली गलियों और बंद लकड़ी के दरवाज़ों के पीछे अनकही स्मृतियाँ साँस लेती हैं।",
            "ja": "深夜の霧に沈む石畳の村では、固く閉ざされた格子戸の向こうに古い記憶が息づいている。",
            "fr": "Dans le village endormi sous la brume de minuit, des souvenirs oubliés veillent derrière les portes closes.",
        },
    ),
    (
        ("mayoiga", "mountain manor", "cedar eaves", "moonlit corridor"),
        {
            "hi": "पहाड़ी धुंध के बीच खड़ी प्राचीन हवेली के देवदार के बरामदों और शांत गलियारों में भूले हुए वादों की परछाइयाँ तैरती हैं।",
            "ja": "山霧に包まれた古い屋敷の縁側と静かな廊下には、忘れられた約束の影が静かに漂っている。",
            "fr": "Dans le manoir enveloppé de brume montagnarde, les galeries de cèdre gardent l'écho de promesses oubliées.",
        },
    ),
    (
        ("midnight pagoda", "pagoda"),
        {
            "hi": "चाँदनी में नहाए पाँच-मंज़िला पैगोडा की ऊँची छतों से हवा के साथ पीतल की घंटियों की मंद ध्वनि उतरती है।",
            "ja": "月光に浮かぶ五重塔の軒先から、夜風に乗ってかすかな鈴の音が響き渡る。",
            "fr": "Sous la lune, les toits de la pagode à cinq étages murmurent au gré des clochettes de bronze.",
        },
    ),
]


def _normalize_lang_code(story_language: str) -> str:
    return _LANG_CODE_MAP.get((story_language or "English").strip().lower(), "en")


def is_untranslated_english_prose(text: str) -> bool:
    """Return True when text appears to be untranslated English prose."""
    clean = (text or "").strip()
    if not clean:
        return False
    if _DEVANAGARI_SCRIPT_RE.search(clean) or _JAPANESE_SCRIPT_RE.search(clean):
        return False
    if _NON_ASCII_RE.search(clean) and _FRENCH_MARKERS_RE.search(clean):
        return False
    if len(_ENGLISH_ONLY_WORDS_RE.findall(clean)) >= 2:
        return True
    return len(clean.split()) >= 5 and not _NON_ASCII_RE.search(clean)


def localize_genre(genre: str, story_language: str) -> str:
    code = _normalize_lang_code(story_language)
    clean = (genre or "").strip()
    entry = _GENRE_LOCALIZED.get(clean.lower())
    if entry:
        return entry.get(code, clean)
    return clean


def localize_season(season: str, story_language: str) -> str:
    code = _normalize_lang_code(story_language)
    clean = (season or "").strip()
    entry = _SEASON_LOCALIZED.get(clean.lower())
    if entry:
        return entry.get(code, clean)
    return clean


def localize_mood(mood: str, story_language: str) -> str:
    code = _normalize_lang_code(story_language)
    clean = (mood or "").strip()
    if not clean or code == "en":
        return clean
    low = clean.lower()
    if low in _MOOD_LOCALIZED:
        return _MOOD_LOCALIZED[low].get(code, clean)
    # Handle composite moods such as "Eerie and atmospheric" or "Climactic Melancholic"
    for key, mapping in _MOOD_LOCALIZED.items():
        if key in low:
            return mapping.get(code, clean)
    return _MOOD_LOCALIZED["atmospheric"].get(code, clean)


def localize_setting_description(
    setting_name: str,
    setting_description: str,
    story_language: str,
) -> str:
    """Return a localized setting description without leaking raw English prose."""
    code = _normalize_lang_code(story_language)
    desc = (setting_description or "").strip()
    if code == "en":
        return desc
    if desc and not is_untranslated_english_prose(desc):
        return desc
    haystack = f"{setting_name or ''} {desc}".lower()
    for keywords, translations in _CURATED_SETTING_DESC:
        if any(kw in haystack for kw in keywords):
            return translations.get(code, "")
    return ""


_CHARACTER_DISPLAY_NAMES: dict[str, dict[str, str]] = {
    "takeo": {"hi": "ताको", "ja": "タケオ"},
    "shiori": {"hi": "शिओरी", "ja": "シオリ"},
    "chiyo": {"hi": "चियो", "ja": "チヨ"},
    "kaito": {"hi": "काइतो", "ja": "カイト"},
    "minato": {"hi": "मिनातो", "ja": "ミナト"},
    "sachi": {"hi": "साची", "ja": "サチ"},
    "jin": {"hi": "जिन", "ja": "ジン"},
    "ren": {"hi": "रेन", "ja": "レン"},
    "aoi": {"hi": "आओई", "ja": "アオイ"},
    "eleanor": {"hi": "एलेनोर", "ja": "エレノア"},
    "aiko": {"hi": "ऐको", "ja": "アイコ"},
    "lucie": {"hi": "ल्यूसी"},
    "the stationmaster": {"hi": "स्टेशनमास्टर", "ja": "駅長", "fr": "Le Chef de gare"},
    "haruka sato": {"hi": "हारुका सातो", "ja": "佐藤ハルカ"},
    "dr. kenji mori": {"hi": "डॉ. केंजी मोरी", "ja": "森健二医師"},
    "clara vance": {"hi": "क्लारा वैंस", "ja": "クララ・ヴァンス"},
    "tetsuo hayashi": {"hi": "तेत्सुओ हयाशी", "ja": "林哲夫"},
    "nadia kurosawa": {"hi": "नादिया कुरोसावा", "ja": "黒沢ナディア"},
    "sora takahashi": {"hi": "सोरा ताकाहाशी", "ja": "高橋ソラ"},
    "julian mercer": {"hi": "जूलियन मर्सर", "ja": "ジュリアン・マーサー"},
    "airi fujimoto": {"hi": "आइरी फुजिमोतो", "ja": "藤本アイリ"},
    "daichi kuroda": {"hi": "दाइची कुरोदा", "ja": "黒田大地"},
    "mina ashida": {"hi": "मीना आशिदा", "ja": "芦田ミナ"},
    "tamaki": {"hi": "तामाकी", "ja": "タマキ"},
    "ryo": {"hi": "र्यो", "ja": "リョウ"},
    "mei lin": {"hi": "मेई लिन", "ja": "メイ・リン"},
    "julian reed": {"hi": "जूलियन रीड", "ja": "ジュリアン・リード"},
    "taro hayashi": {"hi": "तारो हयाशी", "ja": "林太郎"},
    "elena rostova": {"hi": "एलेना रोस्तोवा", "ja": "エレナ・ロストワ"},
}

_LOCATION_DISPLAY_NAMES: dict[str, dict[str, str]] = {
    "the bamboo grove": {"hi": "बाँस का जंगल", "ja": "竹林", "fr": "La Bambouseraie"},
    "bamboo grove": {"hi": "बाँस का जंगल", "ja": "竹林", "fr": "La Bambouseraie"},
    "the whispering path": {"hi": "फुसफुसाता रास्ता", "ja": "囁きの小道", "fr": "Le Sentier des Murmures"},
    "moonlit bamboo clearing": {"hi": "चाँदनी बाँस प्रांगण", "ja": "月明かりの竹林広場", "fr": "Clairière de bambous au clair de lune"},
    "hermit's carving hut": {"hi": "तपस्वी की कुटिया", "ja": "隠者の彫り小屋", "fr": "Cabane du sculpteur"},
    "boundary stone path": {"hi": "सीमा-पत्थर मार्ग", "ja": "境界石の小道", "fr": "Sentier des bornes de pierre"},
    "whispering ravine": {"hi": "फुसफुसाती घाटी", "ja": "囁きの渓谷", "fr": "Ravin des murmures"},
    "sunken lantern hollow": {"hi": "धँसा लालटेन कुंड", "ja": "沈む灯籠の窪地", "fr": "Creux des lanternes enfouies"},
    "forest mist altar": {"hi": "वन-धुंध वेदी", "ja": "森霧の祭壇", "fr": "Autel de la brume sylvestre"},
    "rain-soaked shrine Courtyard".lower(): {"hi": "वर्षा-भीगा मंदिर प्रांगण", "ja": "雨に濡れた神社境内", "fr": "Parvis du sanctuaire sous la pluie"},
    "rain-soaked shrine": {"hi": "वर्षा-भीगा मंदिर", "ja": "雨に濡れた神社", "fr": "Sanctuaire sous la pluie"},
    "mossy torii path": {"hi": "काई-ढँका तोरी मार्ग", "ja": "苔むした鳥居の参道", "fr": "Sentier du torii moussu"},
    "cedar bell tower": {"hi": "देवदार घंटाघर", "ja": "杉の鐘楼", "fr": "Clocher de cèdre"},
    "weathered offering hall": {"hi": "जीर्ण-शीर्ण अर्पण कक्ष", "ja": "古びた拝殿", "fr": "Salle des offrandes"},
    "underground purification spring": {"hi": "भूमिगत शुद्धि झरना", "ja": "地下の禊の泉", "fr": "Source souterraine de purification"},
    "inner shrine sanctum": {"hi": "भीतरी मंदिर गर्भगृह", "ja": "本殿の奥宮", "fr": "Sanctuaire intérieur"},
    "silent station": {"hi": "शांत स्टेशन", "ja": "静かな駅", "fr": "La Gare Silencieuse"},
    "silent station platform": {"hi": "शांत स्टेशन प्लेटफ़ॉर्म", "ja": "静かな駅のホーム", "fr": "Quai de la gare silencieuse"},
    "abandoned ticket office": {"hi": "सूना टिकट घर", "ja": "無人駅の切符売り場", "fr": "Guichet abandonné"},
    "old signal box": {"hi": "पुराना सिग्नल कक्ष", "ja": "古い信号所", "fr": "Ancien poste d'aiguillage"},
    "fogbound footbridge": {"hi": "कोहरे में डूबा पैदल पुल", "ja": "霧に包まれた跨線橋", "fr": "Passerelle noyée de brume"},
    "subterranean track tunnel": {"hi": "भूमिगत रेल सुरंग", "ja": "地下線路のトンネル", "fr": "Tunnel ferroviaire souterrain"},
    "midnight terminal car": {"hi": "मध्यरात्रि अंतिम डिब्बा", "ja": "深夜の終着車両", "fr": "Voiture du terminus de minuit"},
    "midnight village": {"hi": "मध्यरात्रि ग्राम", "ja": "真夜中の村", "fr": "Le Village de Minuit"},
    "midnight village square": {"hi": "मध्यरात्रि ग्राम चौक", "ja": "真夜中の村の広場", "fr": "Place du village de minuit"},
    "weaver's machiya": {"hi": "बुनकर का काष्ठ-गृह", "ja": "織り手の町家", "fr": "Maison du tisserand"},
    "watchman's alley": {"hi": "पहरेदार की गली", "ja": "夜警の小路", "fr": "Ruelle du veilleur"},
    "stone well courtyard": {"hi": "पत्थर के कुएँ का आँगन", "ja": "石井戸の中庭", "fr": "Cour du puits de pierre"},
    "sealed rice granary": {"hi": "बंद अन्न भंडार", "ja": "封印された米蔵", "fr": "Grenier scellé"},
    "village elder's hall": {"hi": "ग्राम प्रमुख का कक्ष", "ja": "長老の間", "fr": "Salle de l'ancien"},
    "mountain manor": {"hi": "पर्वतीय हवेली", "ja": "山荘", "fr": "Le Manoir de Montagne"},
    "mountain manor gate": {"hi": "पर्वतीय हवेली द्वार", "ja": "山荘の門", "fr": "Portail du manoir"},
    "western cedar corridor": {"hi": "पश्चिमी देवदार गलियारा", "ja": "西の杉廊下", "fr": "Couloir ouest en cèdre"},
    "irori hearth room": {"hi": "इरोरी अँगीठी कक्ष", "ja": "囲炉裏の間", "fr": "Salle du foyer irori"},
    "perimeter stone garden": {"hi": "बाहरी पत्थर उद्यान", "ja": "外周の石庭", "fr": "Jardin de pierres périphérique"},
    "cellar scroll archive": {"hi": "तहखाना पांडुलिपि कक्ष", "ja": "地下の古文書庫", "fr": "Archives du cellier"},
    "inner estate sanctum": {"hi": "हवेली का भीतरी गर्भगृह", "ja": "屋敷の奥殿", "fr": "Sanctuaire du domaine"},
    "moonlit engawa veranda": {"hi": "चाँदनी एंगावा बरामदा", "ja": "月光の縁側", "fr": "Véranda engawa au clair de lune"},
    "shoji gallery": {"hi": "शोजी दीर्घा", "ja": "障子廊下", "fr": "Galerie aux shoji"},
    "lantern tea room": {"hi": "लालटेन चाय कक्ष", "ja": "灯籠の茶室", "fr": "Salon de thé aux lanternes"},
    "reflection pond deck": {"hi": "प्रतिबिंब ताल चबूतरा", "ja": "鏡池の桟橋", "fr": "Terrasse de l'étang"},
    "hidden attic stair": {"hi": "गुप्त अटारी सीढ़ी", "ja": "隠された屋根裏階段", "fr": "Escalier caché du grenier"},
    "moonlight pavilion": {"hi": "चंद्र-मंडप", "ja": "月影の離れ", "fr": "Pavillon du clair de lune"},
    "the secluded sanctuary": {"hi": "एकांत आश्रय", "ja": "人里離れた聖域", "fr": "Le Sanctuaire Isolé"},
    "north switchyard": {"hi": "उत्तरी स्विचयार्ड", "ja": "北側操車場", "fr": "Triage Nord"},
    "valley overlook": {"hi": "घाटी दृश्य-बिंदु", "ja": "渓谷の見晴らし台", "fr": "Belvédère de la Vallée"},
    "river ferry landing": {"hi": "नदी नौका घाट", "ja": "川渡しの桟橋", "fr": "Embarcadère du Bac"},
    "clocktower square": {"hi": "घंटाघर चौक", "ja": "時計台広場", "fr": "Place de l'Horloge"},
    "cliffside ruin": {"hi": "चट्टानी खंडहर", "ja": "崖沿いの遺跡", "fr": "Ruines de la Falaise"},
}

_SUBLOCATION_SUFFIX_MAP: dict[str, dict[str, str]] = {
    "outer threshold": {"hi": "बाहरी देहली", "ja": "外縁の閾", "fr": "Seuil extérieur"},
    "quiet hearth": {"hi": "शांत अँगीठी कक्ष", "ja": "静かな炉辺", "fr": "Foyer paisible"},
    "perimeter grounds": {"hi": "बाहरी प्रांगण", "ja": "外周の敷地", "fr": "Abords extérieurs"},
    "hidden archive": {"hi": "गुप्त अभिलेखागार", "ja": "隠された書庫", "fr": "Archives cachées"},
    "inner heart": {"hi": "भीतरी केंद्र", "ja": "奥の中心", "fr": "Cœur intérieur"},
}


def localize_character_name(name: str, story_language: str) -> str:
    """Return consistent localized display name for an established character."""
    clean = (name or "").strip()
    if not clean:
        return clean
    code = _normalize_lang_code(story_language)
    if code == "en":
        return clean
    entry = _CHARACTER_DISPLAY_NAMES.get(clean.casefold())
    if entry and code in entry:
        return entry[code]
    return clean


def localize_location_name(location: str, story_language: str) -> str:
    """Return consistent localized display name for a scene or setting location."""
    clean = (location or "").strip()
    if not clean:
        return clean
    code = _normalize_lang_code(story_language)
    if code == "en":
        return clean
    entry = _LOCATION_DISPLAY_NAMES.get(clean.casefold())
    if entry and code in entry:
        return entry[code]
    if " — " in clean:
        base, suffix = clean.split(" — ", 1)
        loc_base = localize_location_name(base, story_language)
        suffix_entry = _SUBLOCATION_SUFFIX_MAP.get(suffix.strip().casefold())
        loc_suffix = suffix_entry.get(code, suffix.strip()) if suffix_entry else suffix.strip()
        return f"{loc_base} — {loc_suffix}"
    return clean


def extract_continuity_anchor(text: str, max_chars: int = 180) -> str:
    """Return the final meaningful sentence or unresolved question from prior prose."""
    clean = (text or "").strip()
    if not clean:
        return ""
    # Split on sentence boundaries (Devanagari danda, Japanese 。, ASCII . ! ?)
    parts = [
        p.strip()
        for p in re.split(r"(?<=[।.!?。！？])\s+|\n+", clean)
        if p and p.strip()
    ]
    if not parts:
        return clean[-max_chars:].strip()
    anchor = parts[-1]
    if len(anchor) > max_chars:
        anchor = anchor[-max_chars:].lstrip()
    return anchor


def deduplicate_narrative_text(
    new_text: str,
    prior_texts: list[str] | None = None,
) -> str:
    """Remove duplicate sentences within ``new_text`` and sentences echoed verbatim from ``prior_texts``."""
    clean = (new_text or "").strip()
    if not clean:
        return clean

    def _norm(sentence: str) -> str:
        return re.sub(r"\s+", " ", sentence).strip().casefold()

    seen: set[str] = set()
    for prior in (prior_texts or []):
        if not prior:
            continue
        for sent in re.split(r"(?<=[।.!?。！？])\s+|\n+", prior.strip()):
            n = _norm(sent)
            if len(n) >= 12:
                seen.add(n)

    raw_sentences = [
        s.strip()
        for s in re.split(r"(?<=[।.!?。！？])\s+|\n+", clean)
        if s and s.strip()
    ]
    if not raw_sentences:
        return clean

    kept: list[str] = []
    for sent in raw_sentences:
        n = _norm(sent)
        if n in seen:
            continue
        seen.add(n)
        kept.append(sent)

    if not kept:
        return raw_sentences[-1]
    return " ".join(kept)
