"""Adaptive Narrative Director & Action Fidelity Guard for Yūgen Mayoiga.

Purely deterministic, read-only context analyzer that:
1. Synthesizes adaptive pacing, emotional intensity, and consequence directives
   from StoryAIContext without mutating any state or overriding genre/premise.
2. Validates that generated narrative prose honors the player's exact action
   and avoids leaking unrelated generic templates.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from backend.app.ai.language_guard import validate_output_language
from backend.app.ai.schemas import StoryAIContext

_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "into", "onto",
    "your", "you", "are", "was", "were", "have", "has", "had", "will",
    "would", "could", "should", "about", "around", "toward", "towards",
    "through", "under", "over", "then", "than", "when", "where", "what",
    "which", "while", "there", "their", "them", "they", "she", "him", "his",
    "her", "its", "not", "but", "can", "did", "does", "just", "very",
    "les", "des", "une", "dans", "pour", "avec", "sur", "sous", "vers",
    "chez", "sans", "mais", "qui", "que", "est", "sont", "vous", "nous",
})

_HINDI_STOPWORDS = frozenset({
    "करना", "करें", "करते", "करके", "लिया", "दिया", "होता", "नहीं",
    "अपने", "अपनी", "उसने", "उसके", "उसकी", "साथ", "लिए", "कुछ",
    "यहाँ", "वहाँ", "कहाँ", "धीरे", "ध्यान", "देखें",
})

_JAPANESE_STOPWORDS = frozenset({
    "する", "した", "して", "から", "まで", "こと", "もの", "いる",
    "ある", "なる", "れる", "られる", "ない", "たい", "よう", "それ", "これ",
})

_WORD_RE = re.compile(r"[a-zA-ZÀ-ÿ]{3,}")
_DEVANAGARI_WORD_RE = re.compile(r"[\u0900-\u097f]{3,}")
_JAPANESE_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]+|[\u30a0-\u30ff]{2,}|[\u3040-\u309f]{2,}")


def _extract_keywords(text: str) -> set[str]:
    """Extract normalized Latin content keywords (>=3 chars, excluding stopwords)."""
    words = {w.lower() for w in _WORD_RE.findall(text or "")}
    return {w for w in words if w not in _STOPWORDS}


def _extract_hindi_tokens(text: str) -> set[str]:
    return {w for w in _DEVANAGARI_WORD_RE.findall(text or "") if w not in _HINDI_STOPWORDS}


def _extract_japanese_tokens(text: str) -> set[str]:
    return {t for t in _JAPANESE_TOKEN_RE.findall(text or "") if t not in _JAPANESE_STOPWORDS}


def build_adaptive_direction(context: StoryAIContext) -> dict[str, Any]:
    """Derive deterministic adaptive direction signals from StoryAIContext."""
    runtime = context.runtime
    brief = context.story_generation_brief
    suspense = brief.suspense_level if brief else "medium"
    yugen = runtime.yugen_meter

    # 1. Pacing & tension
    if yugen >= 75 or suspense == "high":
        pacing = (
            "Heightened tension: keep prose taut, foreground immediate stakes, "
            "and let uncertainty press on the player's next decision."
        )
    elif yugen <= 30 or suspense == "low":
        pacing = (
            "Measured clarity: let revelations land cleanly and emphasize "
            "quiet atmosphere and deliberate discovery."
        )
    else:
        pacing = (
            "Balanced escalation: weave subtle clues with evolving character "
            "reactions while advancing the central conflict."
        )

    # 2. Character psychology & relationship dynamics
    char_directives: list[str] = []
    for ch in context.characters[:3]:
        emo = ch.emotions
        if emo.trust <= 25:
            char_directives.append(
                f"{ch.name} has low trust ({emo.trust}/100): keep reactions guarded, skeptical, or hesitant."
            )
        elif emo.trust >= 70:
            char_directives.append(
                f"{ch.name} trusts the player ({emo.trust}/100): show openness or willingness to confide."
            )
        if emo.fear >= 65 or emo.anxiety >= 70:
            char_directives.append(
                f"{ch.name} is under high fear/anxiety (fear={emo.fear}, anxiety={emo.anxiety}): reflect physical or vocal tension."
            )
        if emo.anger >= 65:
            char_directives.append(
                f"{ch.name} is angry ({emo.anger}/100): reflect sharpness or resistance."
            )

    # 3. Decision pattern & repetition check
    pattern_note = "Advance the story naturally from the player's current action."
    if context.recent_history and context.player_input:
        last_hist = context.recent_history[-1]
        prev_act = (last_hist.free_text or last_hist.choice_text or "").strip().lower()
        curr_act = (context.player_input.free_text or context.player_input.choice_text or "").strip().lower()
        if prev_act and curr_act and prev_act == curr_act:
            pattern_note = (
                "The player is repeating a similar action: do NOT reset or repeat the same outcome; "
                "show escalation, new resistance, or a shifted consequence."
            )

    # 4. World-state constraints
    world_notes: list[str] = []
    for k, v in sorted(runtime.world_state.items()):
        if k.startswith("_"):
            continue
        world_notes.append(f"{k}={v}")

    return {
        "pacing": pacing,
        "character_directives": char_directives,
        "pattern_note": pattern_note,
        "world_constraints": world_notes[:8],
    }


def format_adaptive_direction_block(context: StoryAIContext) -> str:
    """Format adaptive narrative direction into a compact prompt section."""
    direction = build_adaptive_direction(context)
    lines = [
        "=== ADAPTIVE NARRATIVE DIRECTOR ===",
        f"Pacing Direction: {direction['pacing']}",
        f"Progression Rule: {direction['pattern_note']}",
    ]
    if direction["character_directives"]:
        lines.append("Character Behavioral Constraints:")
        for d in direction["character_directives"]:
            lines.append(f"- {d}")
    return "\n".join(lines)


def check_action_fidelity(
    context: StoryAIContext,
    narrative_text: str,
) -> tuple[bool, Optional[str]]:
    """Verify that generated prose honors the player's exact action and setting across all 4 languages."""
    if not narrative_text or not narrative_text.strip():
        return False, "Generated narrative is empty."

    lang = (context.story_language or "English").strip()
    lang_ok, lang_err = validate_output_language(narrative_text, lang)
    if not lang_ok:
        return False, lang_err or f"Narrative did not match target language '{lang}'."

    prose_lower = narrative_text.lower()

    # 1. Check against unrequested Mayoiga template leak when story has explicit unrelated setting
    brief = context.story_generation_brief
    if brief and brief.setting_name:
        setting_lower = brief.setting_name.lower()
        if "mayoiga" not in setting_lower and "mayoiga" not in context.story_title.lower():
            if "mayoiga" in prose_lower:
                return (
                    False,
                    f"Narrative leaked generic 'Mayoiga' template instead of honoring setting '{brief.setting_name}'.",
                )

    pi = context.player_input
    if pi is None:
        return True, None

    action_raw = (pi.free_text or pi.choice_text or "").strip()
    if not action_raw:
        return True, None

    char_match = any(
        (
            c.name.strip().lower() in action_raw.lower()
            or (
                lang == "Hindi"
                and any(ord(ch) >= 0x0900 and ord(ch) <= 0x097F for ch in action_raw)
            )
        )
        and (
            c.name.strip().lower() in prose_lower
            or (
                c.name.strip().casefold() == "chiyo"
                and ("चियो" in narrative_text or "चिओ" in narrative_text)
            )
        )
        for c in context.characters
        if c.name and c.name.strip()
    )

    # 2. Hindi & Japanese action relevance check
    if lang == "Hindi":
        action_hi = _extract_hindi_tokens(action_raw)
        if action_hi:
            prose_hi = _extract_hindi_tokens(narrative_text)
            prose_stems = {w[:3] for w in prose_hi}
            action_stems = {w[:3] for w in action_hi}
            if not (action_hi & prose_hi) and not (action_stems & prose_stems) and not char_match:
                return (
                    False,
                    f"Generated Hindi narrative appears disconnected from player action '{action_raw[:80]}'.",
                )
        return True, None

    if lang == "Japanese":
        action_ja = _extract_japanese_tokens(action_raw)
        if action_ja:
            prose_ja = _extract_japanese_tokens(narrative_text)
            action_kanji = set(re.findall(r"[\u4e00-\u9fff]", action_raw))
            prose_kanji = set(re.findall(r"[\u4e00-\u9fff]", narrative_text))
            has_token = bool(action_ja & prose_ja)
            has_kanji = len(action_kanji & prose_kanji) >= 1 and len(action_kanji) >= 1
            if not has_token and not has_kanji and not char_match:
                return (
                    False,
                    f"Generated Japanese narrative appears disconnected from player action '{action_raw[:80]}'.",
                )
        return True, None

    # 3. English & French action relevance check (require >= 2 signals for multi-word actions)
    action_kw = _extract_keywords(action_raw)
    if pi.parsed_action:
        action_kw |= _extract_keywords(pi.parsed_action)
    if len(action_kw) < 2:
        return True, None

    prose_kw = _extract_keywords(narrative_text)
    prose_stems = {w[:4] for w in prose_kw}
    matched_count = sum(1 for w in action_kw if w in prose_kw or w[:4] in prose_stems)

    required_matches = 2 if len(action_kw) >= 3 and not char_match else 1
    if matched_count < required_matches:
        return (
            False,
            f"Generated narrative appears disconnected from player action '{action_raw[:80]}'.",
        )

    return True, None
