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
    """Parse JSON with fallback substring extraction for small local LLMs."""
    clean = _strip_markdown_code_fence(text)
    try:
        data = json.loads(clean)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass

    first_brace = clean.find("{")
    last_brace = clean.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        data = json.loads(clean[first_brace : last_brace + 1])
        if isinstance(data, dict):
            return data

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
        system_inst = system_instruction_override or SYSTEM_INSTRUCTION
        user_prompt = build_narrative_user_prompt(context)

        # 2. Invoke provider with bounded token limit and latency telemetry
        provider = self.provider
        is_local = isinstance(provider, OllamaProvider)
        narrative_max_tokens = 256 if is_local else 280
        with pipeline_timer("Narrative Generation") as timer_info:
            raw_text, tokens = self._provider_generate(
                provider,
                user_prompt,
                system_inst,
                narrative_max_tokens,
            )
            timer_info["model"] = provider.model_name
            timer_info["tokens"] = tokens

        result = _parse_narrative_result(raw_text, tokens, provider.model_name)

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

        return result
