"""Narrative Generator for Yūgen Mayoiga (AI Phase 2).

This service receives a verified :class:`StoryAIContext`, constructs atmospheric
prompts adhering to the game's aesthetic, invokes the active LLM provider,
and parses/validates the response into a structured :class:`NarrativeGenerationResult`.

Guarantees:
- Strictly decoupled from database persistence (read/write DB operations belong elsewhere).
- Never returns hardcoded fake prose when the LLM fails; raises structured exceptions.
- Validates model output through Pydantic schemas.
"""

from __future__ import annotations

import json
import re
from typing import Optional

from pydantic import ValidationError

from backend.app.core.timing import pipeline_timer
from backend.app.ai.exceptions import (
    AIConfigurationError,
    AIEmptyResponseError,
    AINarrativeError,
    AIProviderError,
    AIRateLimitError,
    AIResponseValidationError,
    AITimeoutError,
    AITranslationError,
)
from backend.app.ai.language_guard import language_script_directive, validate_output_language
from backend.app.ai.narrative_director import check_action_fidelity
from backend.app.ai.prompts.narrative_prompt import (
    SYSTEM_INSTRUCTION,
    build_narrative_user_prompt,
)
from backend.app.ai.providers import BaseLLMProvider, OllamaProvider, get_default_provider
from backend.app.ai.schemas import (
    NarrativePersonalizationReview,
    NarrativeGenerationResult,
    StoryAIContext,
)
from backend.app.ai.translator import TranslationService


def _strip_markdown_code_fence(text: str) -> str:
    """Strip markdown codeblock wrappers (e.g. ```json ... ```) if present."""
    clean = text.strip()
    pattern = r"^```(?:json)?\s*\n?(.*?)\n?```$"
    match = re.match(pattern, clean, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return clean


def _parse_narrative_json_robust(text: str) -> dict:
    """Parse JSON with fallback extraction for small local LLMs."""
    clean = _strip_markdown_code_fence(text)
    candidates = [clean]
    trailing_comma_fixed = re.sub(r",\s*([}\]])", r"\1", clean)
    if trailing_comma_fixed != clean:
        candidates.append(trailing_comma_fixed)

    for candidate in candidates:
        try:
            data = json.loads(candidate)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass

        decoder = json.JSONDecoder()
        idx = candidate.find("{")
        while idx != -1:
            try:
                data, _ = decoder.raw_decode(candidate, idx)
                if isinstance(data, dict):
                    return data
            except json.JSONDecodeError:
                pass
            idx = candidate.find("{", idx + 1)

    raise json.JSONDecodeError("Could not locate valid JSON object in output", clean, 0)


def _parse_narrative_result(
    raw_text: str,
    tokens: Optional[int],
    model_name: str,
) -> NarrativeGenerationResult:
    """Normalize provider JSON and validate it against the narrative output schema."""
    if not raw_text or not raw_text.strip():
        raise AIEmptyResponseError("Provider returned an empty narrative response.")

    try:
        data = _parse_narrative_json_robust(raw_text)
    except json.JSONDecodeError as exc:
        raise AIResponseValidationError(
            f"Failed to parse LLM response as JSON: {exc}. Response snippet: {raw_text[:200]!r}",
            details={"raw_response": raw_text},
        ) from exc

    if "title" in data and not data.get("scene_title"):
        data["scene_title"] = data.pop("title")
    else:
        data.pop("title", None)

    raw_dialogue = data.get("dialogue", [])
    clean_dialogue = []
    if isinstance(raw_dialogue, list):
        for item in raw_dialogue:
            if isinstance(item, dict) and "character_name" in item and "dialogue" in item:
                clean_dialogue.append({
                    "character_name": str(item["character_name"]).strip(),
                    "dialogue": str(item["dialogue"]).strip(),
                })
            elif isinstance(item, str) and ":" in item:
                character_name, dialogue = item.split(":", 1)
                clean_dialogue.append({
                    "character_name": character_name.strip(),
                    "dialogue": dialogue.strip(),
                })
    data["dialogue"] = clean_dialogue
    if not data.get("model_name"):
        data["model_name"] = model_name
    if data.get("tokens_used") is None and tokens is not None:
        data["tokens_used"] = tokens

    valid_keys = set(NarrativeGenerationResult.model_fields)
    unknown_keys = set(data) - valid_keys
    if unknown_keys:
        raise AIResponseValidationError(
            "LLM response contained unexpected fields that could indicate "
            f"game-state injection: {sorted(unknown_keys)!r}. "
            f"Response snippet: {raw_text[:200]!r}",
            details={"unknown_keys": sorted(unknown_keys), "raw_response": raw_text},
        )

    try:
        return NarrativeGenerationResult.model_validate(data)
    except ValidationError as exc:
        raise AIResponseValidationError(
            f"Generated narrative failed schema validation: {exc}",
            details={"errors": exc.errors(), "raw_response": raw_text},
        ) from exc


def _compute_narrative_max_tokens(provider: BaseLLMProvider, story_language: str) -> tuple[int, bool]:
    """Return (max_tokens, is_local_like) tailored to provider and language script density."""
    is_local = isinstance(provider, OllamaProvider)
    if not is_local and hasattr(provider, "providers"):
        is_local = any(isinstance(p, OllamaProvider) for p in getattr(provider, "providers", []))
    is_hindi = (story_language or "").strip().lower() == "hindi"
    if is_local:
        # Bounded local budgets avoid 60-second timeouts and truncated JSON while
        # 2-3 short paragraphs remain sufficient for scene continuity.
        return (220 if is_hindi else 220), True
    return (448 if is_hindi else 360), False


_CHARACTER_NAME_ALIASES: dict[str, tuple[str, ...]] = {
    "chiyo": ("chiyo", "चियो", "चिओ"),
    "aiko": ("aiko", "ऐको", "आइको"),
    "eleanor": ("eleanor", "एलेनोर"),
    "lucie": ("lucie", "ल्यूसी"),
}


def _preferred_hindi_name(name: str) -> str:
    """Return the preferred Devanagari form for a character name if known."""
    aliases = _CHARACTER_NAME_ALIASES.get(name.strip().casefold(), ())
    for alias in aliases:
        if any("\u0900" <= ch <= "\u097f" for ch in alias):
            return alias
    return name.strip()


def _hindi_display_name(name: str) -> str:
    """Return 'Name (देवनागरी)' when a Devanagari alias is known, else Name."""
    clean = name.strip()
    preferred = _preferred_hindi_name(clean)
    if preferred != clean:
        return f"{clean} ({preferred})"
    return clean


def _character_names_absent_in_scene(context: StoryAIContext) -> list[str]:
    """Return characters explicitly marked absent in this scene."""
    absent: list[str] = []
    for character in context.characters:
        name = (character.name or "").strip()
        if name and getattr(character, "scene_presence", "may_be_present") == "absent":
            absent.append(name)
    return absent


_INANIMATE_SPEAKER_PREFIXES = ("the ", "a ", "an ", "this ", "that ")
_INANIMATE_SPEAKER_NOUNS = re.compile(
    r"\b(ledger|key|bell|lantern|door|gate|table|lectern|book|journal|diary|"
    r"mirror|clock|wind|fog|mist|shadow|voice|echo|wall|stairs|shrine|room|"
    r"house|stone|candle|lamp|letter|note|scroll|narrator|system|story|game|"
    r"unknown|none|null)\b|"
    r"(घंटी|लालटेन|चाबी|दरवाज़ा|दरवाजा|किताब|डायरी|धुंध|धुँध|हवा|पत्थर|सीढ़ियाँ|"
    r"鍵|鐘|灯籠|扉|霧|風|日記|"
    r"lanterne|clé|cloche|porte|brouillard|vent)",
    re.IGNORECASE,
)


def _is_inanimate_or_system_speaker(speaker: str) -> bool:
    """Return True when a dialogue speaker label refers to an object or meta-entity."""
    low = speaker.strip().casefold()
    if any(low.startswith(prefix) for prefix in _INANIMATE_SPEAKER_PREFIXES):
        return True
    return bool(_INANIMATE_SPEAKER_NOUNS.search(low))


def _find_unauthorized_dialogue_speakers(
    context: StoryAIContext,
    result: NarrativeGenerationResult,
) -> list[str]:
    """Return dialogue speakers that are explicitly absent or inanimate/meta-entities."""
    if not result.dialogue:
        return []
    absent_names = [
        char.name.strip()
        for char in context.characters
        if char.name and char.name.strip()
        and getattr(char, "scene_presence", "may_be_present") == "absent"
    ]
    allowed_names = [
        char.name.strip()
        for char in context.characters
        if char.name and char.name.strip()
        and getattr(char, "scene_presence", "may_be_present") != "absent"
    ]
    unauthorized: list[str] = []
    for snippet in result.dialogue:
        speaker = (snippet.character_name or "").strip()
        if not speaker:
            continue
        if any(_character_name_present(absent, speaker) for absent in absent_names):
            unauthorized.append(speaker)
            continue
        if any(_character_name_present(allowed, speaker) for allowed in allowed_names):
            continue
        if _is_inanimate_or_system_speaker(speaker):
            unauthorized.append(speaker)
    return unauthorized


def _character_name_present(name: str, text: str) -> bool:
    """Return True when character name (or its localized script form) appears in text."""
    low = text.casefold()
    key = name.strip().casefold()
    if key in low:
        return True
    return any(alias in low for alias in _CHARACTER_NAME_ALIASES.get(key, ()))


def _character_names_required_in_scene(context: StoryAIContext) -> list[str]:
    """Return only characters marked required/present; absent and uncertain are excluded."""
    required: list[str] = []
    for character in context.characters:
        name = (character.name or "").strip()
        if not name:
            continue
        if getattr(character, "scene_presence", "may_be_present") in (
            "required",
            "present",
        ):
            required.append(name)
    return required


def _build_compact_hindi_prompt(context: StoryAIContext) -> str:
    """Build a bounded Hindi continuation prompt while preserving continuity canon."""
    runtime = context.runtime
    scene = context.current_scene
    brief = context.story_generation_brief

    parts = [
        "हिंदी कथा निरंतरता:",
        f"शीर्षक: {context.story_title}",
        f"शैली: {context.story_genre}",
        f"माहौल: {context.story_tone}",
        f"सीज़न: {context.story_season}",
    ]
    if brief and brief.premise:
        parts.append(f"मूल कथानक: {brief.premise}")
    if brief and brief.setting_name:
        parts.append(f"स्थान: {brief.setting_name}")
    generated_scene_ids = set(context.generated_scene_ids)
    allow_untracked_scene_content = context.story_generation_brief is None and not generated_scene_ids
    if scene:
        parts.append(f"वर्तमान दृश्य: {scene.location} | भाव: {scene.mood}")
        if scene.content and (scene.id in generated_scene_ids or allow_untracked_scene_content):
            parts.append(f"पिछली स्थापित दृश्य सामग्री: {scene.content[-700:]}")
    if context.previous_scene and context.previous_scene.content and (
        context.previous_scene.id in generated_scene_ids or allow_untracked_scene_content
    ):
        parts.append(
            f"पूर्व दृश्य: {context.previous_scene.location} | "
            f"{context.previous_scene.content[-700:]}"
        )
    for beat in context.established_narrative[-4:]:
        parts.append(
            f"बना हुआ तथ्य: Turn {beat.turn_number}, "
            f"{beat.location}: {beat.summary}"
        )
    present_chars = [
        character for character in context.characters
        if getattr(character, "scene_presence", "may_be_present") not in ("absent", "may_be_present")
    ][:3]
    for character in present_chars:
        parts.append(
            f"पात्र: {_hindi_display_name(character.name)} | भूमिका: {character.role} "
            f"| पृष्ठभूमि: {character.background or 'अज्ञात'} "
            f"| विश्वास: {character.emotions.trust}/100"
        )
    if context.relevant_memories:
        parts.append(
            "स्थापित स्मृतियां: "
            + " | ".join(memory.event for memory in context.relevant_memories[:3])
        )
    if runtime.world_state:
        parts.append(
            "विश्व स्थिति: "
            + json.dumps(runtime.world_state, ensure_ascii=False)
        )
    if context.player_input:
        player_action = (
            context.player_input.choice_text
            or context.player_input.free_text
            or context.player_input.parsed_action
        )
        if player_action:
            parts.append(f"खिलाड़ी की क्रिया: {player_action}")

    required_names = _character_names_required_in_scene(context)
    if required_names:
        hindi_names = [_hindi_display_name(name) for name in required_names]
        parts.append(
            "अनिवार्य उपस्थित पात्र (कथा के पहले या दूसरे वाक्य में नाम अवश्य लिखें): "
            + " | ".join(hindi_names)
        )
    absent_names = _character_names_absent_in_scene(context)
    if absent_names:
        parts.append(
            "अनुपस्थित पात्र (कथा में इन्हें शामिल न करें): "
            + " | ".join(absent_names)
        )

    parts.append(
        "कार्य: केवल देवनागरी हिंदी में 1-2 छोटे, भावपूर्ण वाक्य लिखें। "
        "स्थापित दृश्य विवरण, वस्तुओं के स्थान, पात्रों की उपस्थिति और विश्व स्थिति का सख्ती से पालन करें; "
        "कोई विरोधाभासी स्थान या नई वस्तु न गढ़ें और किसी निर्जीव वस्तु या अनुपस्थित पात्र को संवाद न दें। "
        "सिर्फ JSON लौटाएं: "
        '{"narrative_text":"...","scene_title":"...","scene_mood":"..."}'
    )
    return "\n".join(parts)


def _build_compact_localized_prompt(context: StoryAIContext) -> str:
    """Build a short continuity-preserving prompt for local EN/JA/FR generation."""
    scene = context.current_scene
    brief = context.story_generation_brief
    language = context.story_language
    parts = [
        f"Story: {context.story_title}",
        f"Genre: {context.story_genre}",
        f"Tone: {context.story_tone}",
        f"Season: {context.story_season}",
        f"Language: {language}",
    ]
    if brief and brief.premise:
        parts.append(f"Premise: {brief.premise}")
    if brief and brief.setting_name:
        parts.append(f"Setting: {brief.setting_name}")
    generated_scene_ids = set(context.generated_scene_ids)
    allow_untracked_scene_content = context.story_generation_brief is None and not generated_scene_ids
    if scene:
        parts.append(f"Current scene: {scene.location} | Mood: {scene.mood}")
        if scene.content and (scene.id in generated_scene_ids or allow_untracked_scene_content):
            parts.append(f"Established scene: {scene.content[-700:]}")
    if context.previous_scene and context.previous_scene.content and (
        context.previous_scene.id in generated_scene_ids or allow_untracked_scene_content
    ):
        parts.append(
            f"Previous scene: {context.previous_scene.location} | "
            f"{context.previous_scene.content[-700:]}"
        )
    for beat in context.established_narrative[-4:]:
        parts.append(
            f"Established fact: Turn {beat.turn_number}, "
            f"{beat.location}: {beat.summary}"
        )
    present_chars = [
        character for character in context.characters
        if getattr(character, "scene_presence", "may_be_present") not in ("absent", "may_be_present")
    ][:3]
    for character in present_chars:
        parts.append(
            f"Character: {character.name} | Role: {character.role} "
            f"| Background: {character.background or 'Unknown'} "
            f"| Trust: {character.emotions.trust}/100"
        )
    if context.relevant_memories:
        parts.append(
            "Established memories: "
            + " | ".join(memory.event for memory in context.relevant_memories[:3])
        )
    if context.runtime.world_state:
        parts.append(
            "World state: "
            + json.dumps(context.runtime.world_state, ensure_ascii=False)
        )
    if context.player_input:
        player_action = (
            context.player_input.choice_text
            or context.player_input.free_text
            or context.player_input.parsed_action
        )
        if player_action:
            parts.append(f"Player action: {player_action}")
    required_names = _character_names_required_in_scene(context)
    if required_names:
        parts.append(
            "Established characters present in this scene: "
            + " | ".join(required_names)
        )
        parts.append(
            "You MUST include each required present character naturally in the passage and preserve their exact name. "
            "Do not introduce characters marked absent or invent knowledge they do not have."
        )
    absent_names = _character_names_absent_in_scene(context)
    if absent_names:
        parts.append(
            "Absent characters (DO NOT introduce or attribute dialogue to them): "
            + " | ".join(absent_names)
        )
    parts.append(language_script_directive(language))
    parts.append(
        "Write 1-2 short atmospheric sentences in the requested language. "
        "Strictly preserve established scene details, object locations, and world state; "
        "do not contradict where objects are placed or attribute dialogue to inanimate objects or non-characters. "
        'Leave "dialogue": [] unless an established present character actually speaks. '
        'Return only: {"narrative_text":"...","scene_title":"...","scene_mood":"...","dialogue":[]}'
    )
    return "\n".join(parts)


class NarrativeGenerator:
    """AI Narrative Generator orchestrating prompt construction and LLM generation."""

    def __init__(
        self,
        provider: Optional[BaseLLMProvider] = None,
        max_retries: int = 2,
        translator: Optional[TranslationService] = None,
    ) -> None:
        """Initialize the narrative generator with optional provider and translator overrides."""
        self._provider = provider
        self.max_retries = max_retries
        self._translator = translator

    @property
    def provider(self) -> BaseLLMProvider:
        """Lazily resolve the provider if not injected at initialization."""
        if self._provider is None:
            try:
                self._provider = get_default_provider(task_type="narrative")
            except TypeError:
                self._provider = get_default_provider()
        return self._provider

    @property
    def translator(self) -> TranslationService:
        """Lazily resolve the translation service if not injected at initialization."""
        if self._translator is None:
            self._translator = TranslationService()
        return self._translator

    @staticmethod
    def _provider_generate(
        provider: BaseLLMProvider,
        prompt: str,
        system_instruction: str,
        max_tokens: int,
    ) -> tuple[str, Optional[int]]:
        try:
            return provider.generate(
                prompt=prompt,
                system_instruction=system_instruction,
                max_tokens=max_tokens,
            )
        except TypeError:
            return provider.generate(
                prompt=prompt,
                system_instruction=system_instruction,
            )

    def _review_opening_personalization(
        self,
        context: StoryAIContext,
        narrative: NarrativeGenerationResult,
        provider: BaseLLMProvider,
        system_instruction: str,
        max_tokens: int,
    ) -> NarrativeGenerationResult:
        """Semantically review a new story opening and allow one corrective generation."""
        brief = context.story_generation_brief
        if brief is None:
            return narrative

        requirements = ["genre", "setting", "atmosphere", "language"]
        if brief.premise:
            requirements.append("premise")
        if brief.image_description:
            requirements.append("image_description")

        review_system = (
            "You are a strict narrative personalization reviewer. Judge causal story content, "
            "not keyword mentions. Return only JSON with keys adequate, missing_dimensions, feedback."
        )

        def review(candidate: NarrativeGenerationResult) -> NarrativePersonalizationReview:
            review_prompt = (
                "Assess whether this opening actually turns the selected requirements into its "
                "conflict, events, and atmosphere. A title or place-name mention alone does not count. "
                "A requirement is satisfied only when it materially shapes what happens. "
                f"Required dimensions: {json.dumps(requirements)}\n"
                f"Selected story brief: {brief.model_dump_json(exclude_none=True)}\n"
                f"Genre: {context.story_genre}\nTone: {context.story_tone}\n"
                f"Language: {context.story_language}\n"
                f"Opening: {candidate.narrative_text}\n"
                "Set adequate=false and list each unmet required dimension. "
                "Keep feedback concise and actionable."
            )
            raw_review, _ = self._provider_generate(
                provider,
                review_prompt,
                review_system,
                192,
            )
            try:
                parsed_review = _parse_narrative_json_robust(raw_review)
                result = NarrativePersonalizationReview.model_validate(parsed_review)
            except (json.JSONDecodeError, ValidationError) as exc:
                raise AIResponseValidationError(
                    f"Personalization review returned an invalid response: {exc}",
                    details={"raw_response": raw_review},
                ) from exc
            return result

        first_review = review(narrative)
        if first_review.adequate and not first_review.missing_dimensions:
            return narrative

        correction_prompt = (
            f"{build_narrative_user_prompt(context)}\n\n"
            "CORRECTION REQUIRED: Your previous opening did not satisfy the semantic "
            "personalization review. Rewrite it so the unmet requirements shape the events, "
            "conflict, and atmosphere rather than merely being named.\n"
            f"Unmet requirements: {', '.join(first_review.missing_dimensions) or 'overall story direction'}\n"
            f"Reviewer guidance: {first_review.feedback}\n"
            "Preserve the selected story language and return only the required narrative JSON."
        )
        retry_raw, retry_tokens = self._provider_generate(
            provider,
            correction_prompt,
            system_instruction,
            max_tokens,
        )
        corrected = _parse_narrative_result(
            retry_raw,
            retry_tokens,
            provider.model_name,
        )
        language_valid, language_error = validate_output_language(
            corrected.narrative_text,
            context.story_language,
        )
        if not language_valid:
            raise AIResponseValidationError(
                "Corrected opening did not respect the selected story language.",
                details={
                    "requested_language": context.story_language,
                    "language_error": language_error,
                },
            )

        final_review = review(corrected)
        if not final_review.adequate or final_review.missing_dimensions:
            raise AIResponseValidationError(
                "Corrected opening still did not satisfy the selected story brief.",
                details={
                    "missing_dimensions": final_review.missing_dimensions,
                    "reviewer_feedback": final_review.feedback,
                },
            )
        return corrected

    def generate_narrative(
        self,
        context: StoryAIContext,
        system_instruction_override: Optional[str] = None,
    ) -> NarrativeGenerationResult:
        """Generate an atmospheric narrative continuation based on story context.

        Parameters
        ----------
        context:
            Structured, validated StoryAIContext produced by StoryContextBuilder.
        system_instruction_override:
            Optional override for system prompt instructions.

        Returns
        -------
        NarrativeGenerationResult
            Parsed, validated narrative passage with metadata.

        Raises
        ------
        AIConfigurationError
            If no provider or API key is available.
        AITimeoutError
            If provider call times out.
        AIRateLimitError
            If provider rate limit (429) is encountered.
        AIProviderError
            If provider encounters an HTTP or network error.
        AIEmptyResponseError
            If provider returns a blank or empty narrative.
        AIResponseValidationError
            If provider response is not valid JSON or fails schema validation.
        """
        if not isinstance(context, StoryAIContext):
            raise TypeError(
                f"Expected context to be an instance of StoryAIContext, got {type(context).__name__}"
            )

        # 1. Assemble prompt
        provider = self.provider
        narrative_max_tokens, is_local = _compute_narrative_max_tokens(
            provider,
            context.story_language,
        )
        system_inst = system_instruction_override or SYSTEM_INSTRUCTION
        if is_local and not system_instruction_override:
            if (context.story_language or "").strip().lower() == "hindi":
                system_inst = (
                    "आप हिंदी कथा के लिए संक्षिप्त संरचित लेखक हैं। "
                    "देवनागरी हिंदी में 1-2 छोटे वाक्य लिखें; यदि कोई आवश्यक पात्र नाम दिया हो (जैसे चियो), तो उसे कथा में अवश्य सम्मिलित करें। "
                    "किसी निर्जीव वस्तु या अनुपस्थित पात्र को संवाद न दें। "
                    "सिर्फ यह JSON लौटाएं: "
                    '{"narrative_text":"...","scene_title":"...","scene_mood":"..."} '
                    "कोई Markdown, अतिरिक्त पाठ, या अधूरा JSON नहीं।"
                )
            else:
                system_inst = (
                    f"{system_inst}\n\n"
                    "CONCISE STRUCTURED OUTPUT: Keep narrative_text to 1-2 short sentences, "
                    "keep scene_title/scene_location/scene_mood brief, and close the JSON completely."
                )
        story_language = (context.story_language or "").strip().lower()
        is_hindi_local = is_local and story_language == "hindi"
        if is_local and story_language == "hindi":
            user_prompt = _build_compact_hindi_prompt(context)
        elif is_local:
            user_prompt = _build_compact_localized_prompt(context)
        else:
            user_prompt = build_narrative_user_prompt(context)
        if is_local and not is_hindi_local:
            user_prompt = f"{user_prompt}\n\n{language_script_directive(context.story_language)}"

        # 2. Invoke provider with bounded token limit and latency telemetry
        with pipeline_timer("Narrative Generation") as timer_info:
            raw_text, tokens = self._provider_generate(
                provider,
                user_prompt,
                system_inst,
                narrative_max_tokens,
            )
            timer_info["model"] = provider.model_name
            timer_info["tokens"] = tokens

        try:
            result = _parse_narrative_result(raw_text, tokens, provider.model_name)
        except AIResponseValidationError:
            metadata = getattr(provider, "last_response_metadata", {}) or {}
            done_reason = metadata.get("done_reason")
            eval_count = metadata.get("eval_count")
            was_output_limited = (
                done_reason == "length"
                or (isinstance(eval_count, int) and eval_count >= narrative_max_tokens)
            )
            if not was_output_limited:
                raise

            if is_hindi_local:
                recovery_prompt = (
                    _build_compact_hindi_prompt(context)
                    + "\n\nअत्यंत संक्षिप्त सुधार: केवल एक पूर्ण हिंदी वाक्य और "
                    "छोटे title/mood के साथ पूरा वैध JSON लौटाएं।"
                )
            elif is_local:
                recovery_prompt = (
                    _build_compact_localized_prompt(context)
                    + f"\n\nCOMPACT RECOVERY: Return 1 complete sentence in {context.story_language} "
                    "with brief scene_title/scene_mood as a complete valid JSON object."
                )
            else:
                recovery_prompt = (
                    user_prompt
                    + f"\n\nCOMPACT RECOVERY: Return 1-2 concise sentences in {context.story_language} "
                    "with brief scene_title/scene_mood as a complete valid JSON object."
                )
            recovery_raw, recovery_tokens = self._provider_generate(
                provider,
                recovery_prompt,
                system_inst,
                160 if is_local else min(narrative_max_tokens, 280),
            )
            try:
                result = _parse_narrative_result(
                    recovery_raw,
                    recovery_tokens,
                    provider.model_name,
                )
            except AIResponseValidationError as recovery_error:
                lang_label = "Hindi" if is_hindi_local else context.story_language
                raise AIResponseValidationError(
                    f"{lang_label} narrative JSON remained truncated after one bounded compact recovery attempt.",
                    details={
                        "initial_done_reason": done_reason,
                        "initial_eval_count": eval_count,
                        "initial_response": raw_text[:500],
                        "recovery_error": str(recovery_error),
                        "raw_recovery_response": recovery_raw[:500],
                    },
                ) from recovery_error

        if is_local:
            present_names = _character_names_required_in_scene(context)
            missing_name = next(
                (
                    name for name in present_names
                    if not _character_name_present(
                        name,
                        result.narrative_text
                        + " "
                        + " ".join(item.character_name for item in result.dialogue),
                    )
                ),
                None,
            )
            if missing_name:
                if is_hindi_local:
                    preferred_hi = _preferred_hindi_name(missing_name)
                    display_hi = _hindi_display_name(missing_name)
                    continuity_prompt = (
                        user_prompt
                        + f"\nअनिवार्य सुधार: पिछले उत्तर में '{display_hi}' का नाम छूट गया था। "
                        f"अब कथा के पहले ही वाक्य में '{preferred_hi}' का नाम अवश्य लिखें, "
                        "स्थापित विश्व-स्थिति तथा दृश्य तथ्य बनाए रखें, और पूरा वैध JSON लौटाएं।"
                    )
                else:
                    continuity_prompt = (
                        user_prompt
                        + f"\nCONTINUITY CORRECTION: Name the established character "
                        f"'{missing_name}' naturally in the passage. Preserve their role, "
                        "current knowledge, and all established world-state facts."
                    )
                continuity_budget = 220 if is_hindi_local else 160
                try:
                    corrected_raw, corrected_tokens = self._provider_generate(
                        provider,
                        continuity_prompt,
                        system_inst,
                        continuity_budget,
                    )
                    try:
                        corrected_result = _parse_narrative_result(
                            corrected_raw,
                            corrected_tokens,
                            provider.model_name,
                        )
                    except AIResponseValidationError:
                        c_meta = getattr(provider, "last_response_metadata", {}) or {}
                        c_limited = (
                            c_meta.get("done_reason") == "length"
                            or (
                                isinstance(c_meta.get("eval_count"), int)
                                and c_meta.get("eval_count") >= continuity_budget
                            )
                        )
                        if not c_limited:
                            raise
                        compact_cont_prompt = (
                            continuity_prompt
                            + (
                                f"\nअत्यंत संक्षिप्त सुधार: केवल 1 छोटा हिंदी वाक्य लिखें जिसमें '{_preferred_hindi_name(missing_name)}' का नाम हो, और पूरा JSON बंद करें।"
                                if is_hindi_local
                                else f"\nCOMPACT CORRECTION: Return 1 short sentence naming '{missing_name}' in complete valid JSON."
                            )
                        )
                        corrected_raw, corrected_tokens = self._provider_generate(
                            provider,
                            compact_cont_prompt,
                            system_inst,
                            160,
                        )
                        corrected_result = _parse_narrative_result(
                            corrected_raw,
                            corrected_tokens,
                            provider.model_name,
                        )

                    corrected_text = corrected_result.narrative_text
                    corrected_dialogue = " ".join(
                        item.character_name for item in corrected_result.dialogue
                    )
                    if _character_name_present(
                        missing_name,
                        corrected_text + " " + corrected_dialogue,
                    ):
                        result = corrected_result
                    else:
                        raise AIResponseValidationError(
                            "Narrative continuity correction did not preserve the established character.",
                            details={
                                "missing_character": missing_name,
                                "raw_response": corrected_raw[:500],
                            },
                        )
                except (
                    AIEmptyResponseError,
                    AIResponseValidationError,
                    AIProviderError,
                    AITimeoutError,
                ) as continuity_error:
                    raise AIResponseValidationError(
                        "Narrative continuity correction failed to preserve established character.",
                        details={
                            "missing_character": missing_name,
                            "continuity_error": str(continuity_error),
                        },
                    ) from continuity_error

        is_lang_valid, lang_err = validate_output_language(
            result.narrative_text,
            context.story_language,
        )
        if not is_lang_valid:
            # Retry once with an explicit corrective instruction before failing explicitly
            retry_prompt = (
                f"{user_prompt}\n\nCORRECTION: Your previous response failed language validation: "
                f"{lang_err} {language_script_directive(context.story_language)}"
            )
            retry_raw, retry_tokens = self._provider_generate(
                provider,
                retry_prompt,
                system_inst,
                narrative_max_tokens,
            )
            retry_result = None
            if retry_raw and retry_raw.strip():
                try:
                    retry_result = _parse_narrative_result(
                        retry_raw,
                        retry_tokens,
                        provider.model_name,
                    )
                except (AIEmptyResponseError, AIResponseValidationError):
                    retry_result = None

            if retry_result is not None:
                retry_valid, _ = validate_output_language(
                    retry_result.narrative_text,
                    context.story_language,
                )
                if retry_valid:
                    result = retry_result
                    is_lang_valid = True

            if not is_lang_valid:
                # Translate only after the controlled language retry fails.
                preserve_terms = [c.name for c in context.characters if c.name]
                try:
                    result = self.translator.translate_narrative_result(
                        result,
                        target_language=context.story_language,
                        preserve_terms=preserve_terms,
                    )
                except AITranslationError as exc:
                    raise AIResponseValidationError(
                        f"Generated narrative did not match requested language '{context.story_language}' "
                        f"and translation fallback failed: {exc}",
                        details={
                            "requested_language": context.story_language,
                            "raw_response": raw_text,
                            "translation_error": str(exc),
                        },
                    ) from exc

        is_opening_brief = (
            context.story_generation_brief is not None
            and context.runtime.turn_number == 0
            and not context.generated_scene_ids
        )
        if not is_opening_brief and context.player_input is not None:
            is_faithful, fidelity_err = check_action_fidelity(context, result.narrative_text)
            if not is_faithful:
                fidelity_prompt = (
                    f"{user_prompt}\n\nCORRECTION REQUIRED: {fidelity_err} "
                    "Rewrite the continuation so it directly depicts the player's exact action, "
                    "respects the selected setting, and shows plausible consequences. "
                    f"{language_script_directive(context.story_language)}"
                )
                try:
                    f_raw, f_tokens = self._provider_generate(
                        provider,
                        fidelity_prompt,
                        system_inst,
                        narrative_max_tokens,
                    )
                    f_result = _parse_narrative_result(f_raw, f_tokens, provider.model_name)
                    f_lang_ok, _ = validate_output_language(f_result.narrative_text, context.story_language)
                    if f_lang_ok:
                        result = f_result
                except (AIEmptyResponseError, AIResponseValidationError, AINarrativeError):
                    pass

        if (
            context.story_generation_brief is not None
            and context.runtime.turn_number == 0
            and not context.generated_scene_ids
        ):
            result = self._review_opening_personalization(
                context,
                result,
                provider,
                system_inst,
                narrative_max_tokens,
            )

        unauthorized_speakers = _find_unauthorized_dialogue_speakers(context, result)
        if unauthorized_speakers:
            allowed_list = ", ".join(
                c.name for c in context.characters
                if c.name and getattr(c, "scene_presence", "may_be_present") != "absent"
            )
            speaker_prompt = (
                f"{user_prompt}\n\nCORRECTION REQUIRED: Dialogue was attributed to unauthorized or "
                f"non-character speaker(s): {', '.join(unauthorized_speakers)}. "
                f"Only attribute dialogue to established present characters ({allowed_list or 'none'}), "
                "or return dialogue as []. Never attribute dialogue to inanimate objects or absent characters. "
                f"{language_script_directive(context.story_language)}"
            )
            try:
                sp_raw, sp_tokens = self._provider_generate(
                    provider,
                    speaker_prompt,
                    system_inst,
                    narrative_max_tokens,
                )
                sp_result = _parse_narrative_result(sp_raw, sp_tokens, provider.model_name)
                sp_lang_ok, _ = validate_output_language(sp_result.narrative_text, context.story_language)
                if sp_lang_ok and not _find_unauthorized_dialogue_speakers(context, sp_result):
                    result = sp_result
                else:
                    raise AIResponseValidationError(
                        "Narrative attributed dialogue to unauthorized or non-character speakers.",
                        details={"unauthorized_speakers": unauthorized_speakers},
                    )
            except (AIEmptyResponseError, AIProviderError, AITimeoutError) as exc:
                raise AIResponseValidationError(
                    "Narrative attributed dialogue to unauthorized or non-character speakers.",
                    details={"unauthorized_speakers": unauthorized_speakers, "error": str(exc)},
                ) from exc

        return result
