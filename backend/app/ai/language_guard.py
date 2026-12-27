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
        return True, None

    if lang == "Hindi":
        if not _DEVANAGARI_SCRIPT_RE.search(clean):
            return (
                False,
                "Model output did not contain Devanagari script "
                "even though Hindi was requested.",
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
