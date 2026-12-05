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

_WORD_RE = re.compile(r"[a-zA-ZÀ-ÿ]{3,}")


def _extract_keywords(text: str) -> set[str]:
    """Extract normalized content keywords (>=3 chars, excluding stopwords)."""
    words = {w.lower() for w in _WORD_RE.findall(text or "")}
    return {w for w in words if w not in _STOPWORDS}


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
    if direction["world_constraints"]:
        lines.append(
            "Active World Constraints (must remain consistent): "
            + ", ".join(direction["world_constraints"])
        )
    return "\n".join(lines)


def check_action_fidelity(
    context: StoryAIContext,
    narrative_text: str,
) -> tuple[bool, Optional[str]]:
    """Verify that generated prose honors the player's exact action and setting.

    Conservative check: only flags clear action-ignoring disconnects or
    unrequested generic template leaks.
    """
    if not narrative_text or not narrative_text.strip():
        return False, "Generated narrative is empty."

    prose_lower = narrative_text.lower()

    # 1. Check against unrequested Mayoiga/shrine template leak when story has explicit unrelated setting
    brief = context.story_generation_brief
    if brief and brief.setting_name:
        setting_lower = brief.setting_name.lower()
        if "mayoiga" not in setting_lower and "mayoiga" not in context.story_title.lower():
            if "mayoiga" in prose_lower:
                return (
                    False,
                    f"Narrative leaked generic 'Mayoiga' template instead of honoring setting '{brief.setting_name}'.",
                )

    # 2. Action-to-narrative keyword fidelity for Latin-script actions
    pi = context.player_input
    if pi is None:
        return True, None

    action_raw = (pi.free_text or pi.choice_text or "").strip()
    if not action_raw:
        return True, None

    # Only run Latin keyword overlap when both action and narrative are Latin-script
    if context.story_language not in ("English", "French"):
        return True, None

    action_kw = _extract_keywords(action_raw)
    if len(action_kw) < 2:
        return True, None

    prose_kw = _extract_keywords(narrative_text)
    # Check exact keyword or 4-char stem prefix overlap (e.g. apologize/apology, locked/lock)
    prose_stems = {w[:4] for w in prose_kw}
    action_stems = {w[:4] for w in action_kw}

    if not (action_kw & prose_kw) and not (action_stems & prose_stems):
        return (
            False,
            f"Generated narrative appears disconnected from player action '{action_raw[:80]}'.",
        )

    return True, None
