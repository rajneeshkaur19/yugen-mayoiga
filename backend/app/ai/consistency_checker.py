"""AI Consistency Checker for Yūgen Mayoiga (AI Phase 3).

Evaluates a generated narrative passage against the structured StoryAIContext
and returns a detailed :class:`ConsistencyReport`.

Architecture — two layers:

**Layer 1 — Deterministic checks**
    Fast, rule-based validation derived purely from structured data.
    Conservative: only flags clear, grounded contradictions.

**Layer 2 — AI semantic evaluation**
    Uses the existing LLM provider to reason about subtle inconsistencies
    that cannot be caught by simple keyword/value rules.
    Optional: if the provider is unavailable, deterministic results are
    preserved and the report notes which categories were unchecked.

Guarantees:
- Strictly read-only. No database access. No state mutations.
- Never mutates the narrative passage.
- Never automatically retries narrative generation.
- Never raises unhandled exceptions into the caller — always returns a report.
- If AI validation is unavailable, the report explicitly marks affected
  categories as unavailable instead of claiming full verification.
"""

from __future__ import annotations

import json
import re
from typing import Optional

from pydantic import ValidationError

from backend.app.ai.exceptions import (
    AIConfigurationError,
    AINarrativeError,
    AIProviderError,
    AIResponseValidationError,
)
from backend.app.ai.narrative_director import check_action_fidelity
from backend.app.ai.narrative_generator import _character_name_present
from backend.app.ai.prompts.consistency_prompt import (
    CONSISTENCY_SYSTEM_INSTRUCTION,
    build_consistency_user_prompt,
)
from backend.app.ai.providers import BaseLLMProvider, get_default_provider
from backend.app.ai.schemas import (
    CheckStatus,
    ConsistencyIssue,
    ConsistencyReport,
    IssueCategory,
    IssueSeverity,
    NarrativeGenerationResult,
    StoryAIContext,
)

# ---------------------------------------------------------------------------
# Severity ordering for sorting and threshold logic
# ---------------------------------------------------------------------------

_SEVERITY_ORDER = {
    IssueSeverity.CRITICAL: 4,
    IssueSeverity.HIGH: 3,
    IssueSeverity.MEDIUM: 2,
    IssueSeverity.LOW: 1,
}

# Categories evaluated by the AI semantic layer
_AI_CATEGORIES = [
    IssueCategory.CHARACTER_BEHAVIOR_CONTRADICTION,
    IssueCategory.UNAUTHORIZED_ACTION,
    IssueCategory.LOCATION_CONTINUITY,
    IssueCategory.MEMORY_CONTRADICTION,
    IssueCategory.SCENE_CONTINUITY,
    IssueCategory.FACTUAL_CONTRADICTION,
]

# Categories evaluated by deterministic layer
_DETERMINISTIC_CATEGORIES = [
    IssueCategory.WORLD_STATE_CONTRADICTION,
    IssueCategory.CHARACTER_BEHAVIOR_CONTRADICTION,
    IssueCategory.SCENE_CONTINUITY,
]


def _narrative_lower(narrative: NarrativeGenerationResult) -> str:
    """Return full narrative text lowercased for keyword scanning."""
    return narrative.narrative_text.lower()


# ---------------------------------------------------------------------------
# Layer 1 — Deterministic Checks
# ---------------------------------------------------------------------------


def _check_world_state(
    context: StoryAIContext,
    narrative: NarrativeGenerationResult,
) -> list[ConsistencyIssue]:
    """Check world-state variables against narrative text conservatively."""
    issues: list[ConsistencyIssue] = []
    text_lower = _narrative_lower(narrative)
    world = context.runtime.world_state
    hidden = context.runtime.hidden_variables

    # Merge both dicts — only check boolean/string "flag" values
    all_vars = {**world, **hidden}

    # Fog contradiction
    fog_level = (
        str(all_vars.get("fog_level", "")).lower()
        or str(all_vars.get("fog", "")).lower()
        or str(all_vars.get("fog_density", "")).lower()
    )
    if fog_level in ("heavy", "oppressive", "dense", "thick"):
        # Only flag very explicit sunny/clear descriptions
        clear_markers = [
            "clear sky",
            "bright sunshine",
            "blazing sun",
            "cloudless",
            "sunny day",
            "ciel dégagé",
            "ciel sans nuages",
            "plein soleil",
        ]
        for marker in clear_markers:
            if marker in text_lower:
                issues.append(
                    ConsistencyIssue(
                        issue_type=IssueCategory.WORLD_STATE_CONTRADICTION,
                        severity=IssueSeverity.MEDIUM,
                        description=(
                            f"World state establishes '{fog_level}' fog, but narrative "
                            f"describes '{marker}' without an explained transition."
                        ),
                        evidence=f"World variable fog_level='{fog_level}'; narrative contains '{marker}'.",
                        confidence=70,
                    )
                )
                break

    # Unlit beacon/lantern contradiction
    for lit_key in ("beacon_lit", "lantern_lit"):
        if all_vars.get(lit_key) is False:
            lit_markers = [
                "beacon is lit",
                "lantern is lit",
                "le phare est allumé",
                "la lanterne est allumée",
                "le fanal est allumé",
            ]
            for marker in lit_markers:
                if marker in text_lower:
                    issues.append(
                        ConsistencyIssue(
                            issue_type=IssueCategory.WORLD_STATE_CONTRADICTION,
                            severity=IssueSeverity.HIGH,
                            description=(
                                f"World state establishes {lit_key}=False, but narrative "
                                f"states '{marker}'."
                            ),
                            evidence=f"World variable {lit_key}=False; narrative contains '{marker}'.",
                            confidence=85,
                        )
                    )
                    break

    # Scene mood contradiction (only flag direct antonyms)
    if context.current_scene:
        scene_mood = context.current_scene.mood.lower()
        mood_antonyms = {
            "foreboding": ["cheerful", "joyful", "festive", "merry", "serene peace"],
            "terror": ["peaceful", "pleasant", "comfortable"],
            "eerie": ["bright and sunny", "warm and welcoming"],
        }
        for mood_key, antonyms in mood_antonyms.items():
            if mood_key in scene_mood:
                for antonym in antonyms:
                    if antonym in text_lower:
                        issues.append(
                            ConsistencyIssue(
                                issue_type=IssueCategory.WORLD_STATE_CONTRADICTION,
                                severity=IssueSeverity.LOW,
                                description=(
                                    f"Scene mood is '{context.current_scene.mood}', "
                                    f"but narrative atmosphere describes '{antonym}'."
                                ),
                                evidence=f"Scene mood: '{context.current_scene.mood}'; narrative: '{antonym}'.",
                                confidence=50,
                            )
                        )
                        break

    return issues


def _check_scene_continuity(
    context: StoryAIContext,
    narrative: NarrativeGenerationResult,
) -> list[ConsistencyIssue]:
    """Check whether the narrative erroneously declares an ending or resets the scene."""
    issues: list[ConsistencyIssue] = []
    text_lower = _narrative_lower(narrative)

    if context.current_scene and not context.current_scene.is_ending:
        # Only flag very explicit ending declarations without engine authorization
        ending_phrases = [
            "the story ends",
            "your journey is over",
            "the game is over",
            "you have reached the end",
            "credits roll",
        ]
        for phrase in ending_phrases:
            if phrase in text_lower:
                issues.append(
                    ConsistencyIssue(
                        issue_type=IssueCategory.SCENE_CONTINUITY,
                        severity=IssueSeverity.CRITICAL,
                        description=(
                            "Narrative declares a story ending, but the current scene "
                            "is not marked as an ending scene by the game engine."
                        ),
                        evidence=f"Narrative contains '{phrase}'; current scene is_ending=False.",
                        confidence=90,
                    )
                )
                break

    return issues


def _check_unknown_dialogue_characters(
    context: StoryAIContext,
    narrative: NarrativeGenerationResult,
) -> list[ConsistencyIssue]:
    """Flag dialogue attributed to characters absent from the story context."""
    from backend.app.ai.narrative_generator import _character_name_present

    issues: list[ConsistencyIssue] = []
    present_names = [
        char.name.strip()
        for char in context.characters
        if char.name and char.name.strip()
        and getattr(char, "scene_presence", "may_be_present") != "absent"
    ]
    for snippet in narrative.dialogue:
        name = (snippet.character_name or "").strip()
        if name and not any(_character_name_present(present, name) for present in present_names):
            issues.append(
                ConsistencyIssue(
                    issue_type=IssueCategory.CHARACTER_BEHAVIOR_CONTRADICTION,
                    severity=IssueSeverity.HIGH,
                    description=(
                        f"Dialogue is attributed to '{name}', who is not present "
                        "in the structured character context."
                    ),
                    evidence=f"Unknown dialogue speaker: '{name}'.",
                    confidence=95,
                )
            )
    return issues


def _check_character_trust_extremes(
    context: StoryAIContext,
    narrative: NarrativeGenerationResult,
) -> list[ConsistencyIssue]:
    """Flag abrupt trust reversals for characters with extreme distrust (≤15)."""
    issues: list[ConsistencyIssue] = []
    text_lower = _narrative_lower(narrative)

    for char in context.characters:
        if char.emotions.trust <= 15:
            # Only flag very explicit unconditional trust/love declarations
            unconditional_phrases = [
                f"{char.name.lower()} trusts you completely",
                f"{char.name.lower()} loves you",
                f"{char.name.lower()} fully trusts",
                f"{char.name.lower()} embraces you warmly",
            ]
            for phrase in unconditional_phrases:
                if phrase in text_lower:
                    issues.append(
                        ConsistencyIssue(
                            issue_type=IssueCategory.CHARACTER_BEHAVIOR_CONTRADICTION,
                            severity=IssueSeverity.HIGH,
                            description=(
                                f"{char.name} has trust={char.emotions.trust}/100 (extreme distrust), "
                                f"but narrative asserts unconditional trust without transition."
                            ),
                            evidence=f"Character trust={char.emotions.trust}/100; narrative contains '{phrase}'.",
                            affected_character_id=char.id,
                            confidence=80,
                        )
                    )
                    break

    return issues


def _match_context_character(speaker: str, context: StoryAIContext):
    """Return the matching CharacterContext for a speaker name, or None if ungrounded."""
    clean_speaker = (speaker or "").strip()
    if not clean_speaker:
        return None
    for char in context.characters:
        char_name = (char.name or "").strip()
        if not char_name:
            continue
        if _character_name_present(char_name, clean_speaker) or _character_name_present(
            clean_speaker, char_name
        ):
            return char
    return None


def _check_character_grounding(
    context: StoryAIContext,
    narrative: NarrativeGenerationResult,
) -> list[ConsistencyIssue]:
    """Flag invented or absent characters speaking in dialogue or listed in present_character_ids."""
    issues: list[ConsistencyIssue] = []
    seen_speakers: set[str] = set()

    for item in narrative.dialogue:
        speaker = (item.character_name or "").strip()
        if not speaker:
            continue
        speaker_key = speaker.casefold()
        if speaker_key in seen_speakers:
            continue
        seen_speakers.add(speaker_key)

        matched = _match_context_character(speaker, context)
        if matched is None:
            issues.append(
                ConsistencyIssue(
                    issue_type=IssueCategory.FACTUAL_CONTRADICTION,
                    severity=IssueSeverity.HIGH,
                    description=(
                        f"Dialogue attributed to ungrounded character '{speaker}' "
                        "who is not present in the story context."
                    ),
                    evidence=f"Dialogue speaker '{speaker}' not found in context.characters.",
                    confidence=90,
                )
            )
        elif getattr(matched, "scene_presence", "may_be_present") == "absent":
            issues.append(
                ConsistencyIssue(
                    issue_type=IssueCategory.SCENE_CONTINUITY,
                    severity=IssueSeverity.HIGH,
                    description=(
                        f"Dialogue attributed to absent character '{speaker}' "
                        "(scene_presence='absent')."
                    ),
                    evidence=f"Character '{matched.name}' has scene_presence='absent'.",
                    affected_character_id=matched.id,
                    confidence=90,
                )
            )

    chars_by_id = {c.id: c for c in context.characters}
    for cid in narrative.present_character_ids:
        char = chars_by_id.get(cid)
        if char is None:
            issues.append(
                ConsistencyIssue(
                    issue_type=IssueCategory.FACTUAL_CONTRADICTION,
                    severity=IssueSeverity.HIGH,
                    description=f"present_character_ids references unknown character ID {cid}.",
                    evidence=f"Character ID {cid} not in context.characters.",
                    confidence=95,
                )
            )
        elif getattr(char, "scene_presence", "may_be_present") == "absent":
            issues.append(
                ConsistencyIssue(
                    issue_type=IssueCategory.SCENE_CONTINUITY,
                    severity=IssueSeverity.HIGH,
                    description=(
                        f"present_character_ids includes absent character '{char.name}' "
                        f"(id={cid}, scene_presence='absent')."
                    ),
                    evidence=f"Character '{char.name}' has scene_presence='absent'.",
                    affected_character_id=cid,
                    confidence=95,
                )
            )

    return issues


def run_deterministic_checks(
    context: StoryAIContext,
    narrative: NarrativeGenerationResult,
) -> tuple[list[ConsistencyIssue], list[IssueCategory]]:
    """Run all deterministic checks and return (issues, checked_categories)."""
    all_issues: list[ConsistencyIssue] = []
    checked: set[IssueCategory] = set()

    world_issues = _check_world_state(context, narrative)
    all_issues.extend(world_issues)
    checked.add(IssueCategory.WORLD_STATE_CONTRADICTION)

    scene_issues = _check_scene_continuity(context, narrative)
    all_issues.extend(scene_issues)
    checked.add(IssueCategory.SCENE_CONTINUITY)

    grounding_issues = _check_character_grounding(context, narrative)
    all_issues.extend(grounding_issues)
    checked.add(IssueCategory.FACTUAL_CONTRADICTION)

    if context.characters:
        char_issues = _check_character_trust_extremes(context, narrative)
        all_issues.extend(char_issues)
        unknown_speaker_issues = _check_unknown_dialogue_characters(context, narrative)
        all_issues.extend(unknown_speaker_issues)
        checked.add(IssueCategory.CHARACTER_BEHAVIOR_CONTRADICTION)

    if context.player_input is not None:
        faithful, reason = check_action_fidelity(context, narrative.narrative_text)
        if not faithful and reason:
            all_issues.append(
                ConsistencyIssue(
                    issue_type=IssueCategory.SCENE_CONTINUITY,
                    severity=IssueSeverity.MEDIUM,
                    description=reason,
                    evidence="Player action fidelity check detected disconnect between action and prose.",
                    confidence=75,
                )
            )

    return all_issues, list(checked)


# ---------------------------------------------------------------------------
# Layer 2 — AI Semantic Evaluation helpers
# ---------------------------------------------------------------------------


def _strip_fence(text: str) -> str:
    """Strip markdown code fences from AI output."""
    clean = text.strip()
    match = re.match(r"^```(?:json)?\s*\n?(.*?)\n?```$", clean, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return clean


_LIT_STATE_MARKERS_RE = re.compile(
    r"\b(lit|lighted|alight|burning|glowing|glows|shining|shines|illuminated|"
    r"flickering\s+flame|warm\s+light|allum[ée]e?s?|brille|lueur|flamme)\b|"
    r"(जली|जलता|जलती|जल\s*रही|जल\s*रहा|रोशनी|प्रकाश|चमक|दीप्त|प्रज्वलित|"
    r"灯|とも|燃|光|輝)",
    re.IGNORECASE,
)
_OPEN_STATE_MARKERS_RE = re.compile(
    r"\b(opened|swung\s+open|wide\s+open|unlocked|ajar|ouvert[es]?|d[ée]verrouill[ée]e?s?)\b|"
    r"(खुल\s*गया|खुल\s*गई|खुला\s*है|खुली\s*है|अनलॉक|開いた|開いて)",
    re.IGNORECASE,
)


def _filter_false_positive_ai_issues(
    context: StoryAIContext,
    narrative: NarrativeGenerationResult,
    ai_issues: list[ConsistencyIssue],
) -> list[ConsistencyIssue]:
    """Filter Layer-2 AI false positives that violate Rule 8 on unlit/locked objects."""
    if not ai_issues:
        return ai_issues
    all_vars = {**context.runtime.world_state, **context.runtime.hidden_variables}
    has_unlit_flag = any(
        all_vars.get(k) is False for k in ("lantern_lit", "beacon_lit", "lamp_lit", "torch_lit")
    )
    has_locked_flag = any(
        all_vars.get(k) is False for k in ("door_open", "gate_open", "belltower_unlocked")
    )
    text = narrative.narrative_text or ""
    filtered: list[ConsistencyIssue] = []
    for issue in ai_issues:
        desc_low = (issue.description or "").lower()
        if (
            issue.issue_type == IssueCategory.WORLD_STATE_CONTRADICTION
            and has_unlit_flag
            and any(tok in desc_low for tok in ("lantern", "beacon", "lamp", "torch", "lantern_lit", "beacon_lit"))
            and any(tok in desc_low for tok in ("lit", "burning", "glowing", "light"))
            and not _LIT_STATE_MARKERS_RE.search(text)
        ):
            continue
        if (
            issue.issue_type == IssueCategory.WORLD_STATE_CONTRADICTION
            and has_locked_flag
            and any(tok in desc_low for tok in ("door", "gate", "belltower", "door_open", "belltower_unlocked"))
            and any(tok in desc_low for tok in ("open", "unlocked"))
            and not _OPEN_STATE_MARKERS_RE.search(text)
        ):
            continue
        filtered.append(issue)
    return filtered


def _parse_ai_issues(
    raw_text: str,
) -> tuple[list[ConsistencyIssue], int, str, bool]:
    """Parse and validate AI evaluator JSON response.

    Returns (issues, overall_confidence, summary, success).
    """
    clean = _strip_fence(raw_text)
    data = None
    candidates = [clean]
    trailing_fixed = re.sub(r",\s*([}\]])", r"\1", clean)
    if trailing_fixed != clean:
        candidates.append(trailing_fixed)
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                data = parsed
                break
        except json.JSONDecodeError:
            pass
        decoder = json.JSONDecoder()
        idx = candidate.find("{")
        while idx != -1:
            try:
                parsed, _ = decoder.raw_decode(candidate, idx)
                if isinstance(parsed, dict):
                    data = parsed
                    break
            except json.JSONDecodeError:
                pass
            idx = candidate.find("{", idx + 1)
        if data is not None:
            break

    if data is None:
        return [], 0, "AI evaluator returned malformed JSON.", False

    raw_issues = data.get("issues", [])
    overall_confidence = data.get("overall_confidence", 50)
    summary = data.get("summary", "AI evaluation completed.")

    if not isinstance(overall_confidence, int):
        try:
            overall_confidence = int(overall_confidence)
        except (TypeError, ValueError):
            overall_confidence = 50
    overall_confidence = max(0, min(100, overall_confidence))

    parsed_issues: list[ConsistencyIssue] = []
    if isinstance(raw_issues, list):
        for raw in raw_issues:
            if not isinstance(raw, dict):
                continue
            # Remap confidence
            conf = raw.get("confidence", 50)
            try:
                conf = int(conf)
            except (TypeError, ValueError):
                conf = 50
            conf = max(0, min(100, conf))

            try:
                issue = ConsistencyIssue(
                    issue_type=raw.get("issue_type", IssueCategory.OTHER),
                    severity=raw.get("severity", IssueSeverity.LOW),
                    description=raw.get("description", "Unspecified issue."),
                    evidence=raw.get("evidence", "No evidence provided."),
                    affected_character_id=raw.get("affected_character_id"),
                    affected_location=raw.get("affected_location"),
                    confidence=conf,
                )
                parsed_issues.append(issue)
            except (ValidationError, Exception):
                # Skip malformed individual issue entries
                continue

    return parsed_issues, overall_confidence, summary, True


# ---------------------------------------------------------------------------
# Public ConsistencyChecker class
# ---------------------------------------------------------------------------


class ConsistencyChecker:
    """Evaluates narrative consistency against structured story context.

    Uses two layers:
    - Layer 1: Fast deterministic rule-based checks.
    - Layer 2: AI semantic evaluation (requires a configured provider).

    Returns a :class:`ConsistencyReport` in all cases — never raises
    into the caller even if the AI layer fails.
    """

    def __init__(
        self,
        provider: Optional[BaseLLMProvider] = None,
        skip_ai_check: bool = False,
    ) -> None:
        """
        Parameters
        ----------
        provider:
            Pre-configured LLM provider. If None, resolved lazily from env.
        skip_ai_check:
            If True, only deterministic checks are run (useful for testing
            or when AI is not configured).
        """
        self._provider = provider
        self.skip_ai_check = skip_ai_check

    @property
    def provider(self) -> Optional[BaseLLMProvider]:
        """Return the provider, or None if configuration is missing."""
        if self.skip_ai_check:
            return None
        if self._provider is not None:
            return self._provider
        try:
            try:
                self._provider = get_default_provider(task_type="consistency")
            except TypeError:
                self._provider = get_default_provider()
            return self._provider
        except AIConfigurationError:
            return None

    def check(
        self,
        context: StoryAIContext,
        narrative: NarrativeGenerationResult,
    ) -> ConsistencyReport:
        """Run the full consistency check and return a :class:`ConsistencyReport`.

        Never raises into the caller. All failures are captured in the report.

        Parameters
        ----------
        context:
            The StoryAIContext assembled by StoryContextBuilder (Phase 1).
        narrative:
            The NarrativeGenerationResult from NarrativeGenerator (Phase 2).

        Returns
        -------
        ConsistencyReport
            Fully populated report regardless of provider availability.
        """
        # Validate inputs
        if not isinstance(context, StoryAIContext):
            return self._make_error_report(
                "Invalid context type passed to ConsistencyChecker.",
                checked=[],
                unavailable=list(IssueCategory),
            )
        if not isinstance(narrative, NarrativeGenerationResult):
            return self._make_error_report(
                "Invalid narrative type passed to ConsistencyChecker.",
                checked=[],
                unavailable=list(IssueCategory),
            )

        # ── Layer 1: Deterministic checks ────────────────────────────────────
        deterministic_issues, deterministic_checked = run_deterministic_checks(context, narrative)

        # ── Layer 2: AI semantic evaluation ──────────────────────────────────
        ai_issues: list[ConsistencyIssue] = []
        ai_checked: list[IssueCategory] = []
        ai_unavailable: list[IssueCategory] = []
        ai_confidence: Optional[int] = None
        ai_summary: Optional[str] = None
        ai_provider = self.provider

        if ai_provider is None:
            # Provider not configured — mark all AI categories as unavailable
            ai_unavailable = [c for c in _AI_CATEGORIES if c not in deterministic_checked]
        else:
            try:
                prompt = build_consistency_user_prompt(context, narrative)
                raw_text, _ = ai_provider.generate(
                    prompt=prompt,
                    system_instruction=CONSISTENCY_SYSTEM_INSTRUCTION,
                )
                ai_issues_parsed, ai_confidence, ai_summary, success = _parse_ai_issues(raw_text)
                if success:
                    ai_issues = _filter_false_positive_ai_issues(
                        context, narrative, ai_issues_parsed
                    )
                    ai_checked = [c for c in _AI_CATEGORIES if c not in deterministic_checked]
                else:
                    ai_unavailable = [c for c in _AI_CATEGORIES if c not in deterministic_checked]
            except (AIProviderError, AINarrativeError, Exception):
                # Catch all provider failures — preserve deterministic results
                ai_unavailable = [c for c in _AI_CATEGORIES if c not in deterministic_checked]

        # ── Assemble final report ─────────────────────────────────────────────
        all_issues = deterministic_issues + ai_issues

        # Sort by severity descending
        all_issues.sort(key=lambda i: _SEVERITY_ORDER.get(i.severity, 0), reverse=True)

        # Determine is_consistent: no medium/high/critical issues
        significant_severities = {IssueSeverity.MEDIUM, IssueSeverity.HIGH, IssueSeverity.CRITICAL}
        is_consistent = not any(i.severity in significant_severities for i in all_issues)

        # Checked and unavailable categories (deduplicated)
        all_checked = list(dict.fromkeys(deterministic_checked + ai_checked))
        all_unavailable = [c for c in ai_unavailable if c not in all_checked]

        # Overall confidence
        if ai_confidence is not None:
            # Average deterministic confidence (~90) with AI confidence
            overall_confidence = (90 + ai_confidence) // 2
        elif ai_unavailable:
            # AI unavailable — lower confidence
            overall_confidence = 60
        else:
            overall_confidence = 85

        # Determine status
        if all_unavailable:
            if all_issues:
                status = CheckStatus.ISSUES_FOUND
            else:
                status = CheckStatus.PARTIAL
        elif all_issues:
            status = CheckStatus.ISSUES_FOUND
        else:
            status = CheckStatus.PASSED

        # Summary
        if all_issues:
            if ai_summary and ai_issues:
                summary = ai_summary
            else:
                critical_count = sum(1 for i in all_issues if i.severity == IssueSeverity.CRITICAL)
                high_count = sum(1 for i in all_issues if i.severity == IssueSeverity.HIGH)
                summary = (
                    f"Found {len(all_issues)} consistency issue(s): "
                    f"{critical_count} critical, {high_count} high severity."
                )
        elif ai_summary:
            summary = ai_summary
        elif all_unavailable:
            summary = (
                f"Deterministic checks passed; {len(all_unavailable)} "
                "category/categories could not be AI-evaluated."
            )
        else:
            summary = "No consistency issues detected in the narrative passage."

        return ConsistencyReport(
            is_consistent=is_consistent,
            issues=all_issues,
            overall_confidence=overall_confidence,
            check_status=status,
            checked_categories=all_checked,
            unavailable_categories=all_unavailable,
            summary=summary,
        )

    @staticmethod
    def _make_error_report(
        reason: str,
        checked: list[IssueCategory],
        unavailable: list[IssueCategory],
    ) -> ConsistencyReport:
        """Return a minimal report describing a checker configuration error."""
        return ConsistencyReport(
            is_consistent=False,
            issues=[
                ConsistencyIssue(
                    issue_type=IssueCategory.OTHER,
                    severity=IssueSeverity.HIGH,
                    description=reason,
                    evidence="Internal checker error — no narrative evaluation was performed.",
                    confidence=100,
                )
            ],
            overall_confidence=0,
            check_status=CheckStatus.UNAVAILABLE,
            checked_categories=checked,
            unavailable_categories=unavailable,
            summary=f"Consistency check failed: {reason}",
        )
