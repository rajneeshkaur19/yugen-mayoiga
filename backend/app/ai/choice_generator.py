"""Dynamic AI Choice Generator for Yūgen Mayoiga.

Generates contextual, atmospheric, and actionable player choices using configured
LLM providers. Ensures choices are distinct, deduplicated, and marked as AI-generated
options that require deterministic validation.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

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
from backend.app.ai.language_guard import validate_output_language
from backend.app.ai.prompts.choice_prompt import (
    CHOICE_SYSTEM_INSTRUCTION,
    build_choice_user_prompt,
)
from backend.app.ai.providers import BaseLLMProvider, OllamaProvider, get_default_provider
from backend.app.ai.schemas import (
    ChoiceGenerationStatus,
    ChoiceRiskLevel,
    DynamicChoice,
    DynamicChoiceSet,
    StoryAIContext,
)
from backend.app.ai.translator import TranslationService

CHOICE_PROVIDER_TIMEOUT_SECONDS = 4.0
CHOICE_TRANSLATION_TIMEOUT_SECONDS = 3.0


def _strip_markdown_code_fences(text: str) -> str:
    """Strip leading/trailing markdown code fences (```json ... ```) from provider output."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def _parse_json_robust(text: str) -> Any:
    """Parse JSON with fallback extraction for local models like Phi-3."""
    cleaned = _strip_markdown_code_fences(text)
    candidates = [cleaned]
    trailing_fixed = re.sub(r",\s*([}\]])", r"\1", cleaned)
    if trailing_fixed != cleaned:
        candidates.append(trailing_fixed)

    decoder = json.JSONDecoder()
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            pass

        for open_char in ("{", "["):
            idx = candidate.find(open_char)
            while idx != -1:
                try:
                    data, _ = decoder.raw_decode(candidate, idx)
                    return data
                except json.JSONDecodeError:
                    pass
                idx = candidate.find(open_char, idx + 1)

    return json.loads(cleaned)


class DynamicChoiceGenerator:
    """Dedicated service for generating context-aware narrative choices via LLM."""

    def __init__(
        self,
        provider: Optional[BaseLLMProvider] = None,
        translator: Optional[TranslationService] = None,
    ) -> None:
        self._provider = provider
        self._translator = translator

    def _resolve_translator(self) -> TranslationService:
        if self._translator is None:
            self._translator = TranslationService(
                timeout=CHOICE_TRANSLATION_TIMEOUT_SECONDS,
                max_retries=0,
            )
        return self._translator

    def _resolve_provider(self) -> Optional[BaseLLMProvider]:
        if self._provider is not None:
            return self._provider
        try:
            try:
                return get_default_provider(task_type="choices")
            except TypeError:
                return get_default_provider()
        except AIConfigurationError:
            return None

    @staticmethod
    def _bound_default_provider(provider: BaseLLMProvider) -> None:
        """Bound each configured provider attempt for interactive choice latency."""
        candidates = getattr(provider, "providers", [provider])
        for candidate in candidates:
            timeout = getattr(candidate, "timeout", None)
            if isinstance(timeout, (int, float)):
                candidate.timeout = min(timeout, CHOICE_PROVIDER_TIMEOUT_SECONDS)
            if hasattr(candidate, "max_retries"):
                candidate.max_retries = 0

    def generate_choices(
        self,
        context: StoryAIContext,
        existing_choices: Optional[list[str]] = None,
        max_choices: int = 3,
    ) -> DynamicChoiceSet:
        """Generate a set of contextual, deduplicated dynamic AI choices.

        Parameters
        ----------
        context : StoryAIContext
            The read-only structured snapshot of the current story state.
        existing_choices : list[str], optional
            Texts of existing deterministic choices for this scene to prevent duplication.
        max_choices : int, default 3
            Maximum number of dynamic choices to return (bounded between 1 and 5).

        Returns
        -------
        DynamicChoiceSet
            Structured choice set with status, telemetry, and validated choices.
        """
        if not isinstance(context, StoryAIContext):
            raise TypeError(
                f"Expected context to be an instance of StoryAIContext, got {type(context).__name__}"
            )

        max_choices = max(1, min(5, max_choices))
        if context.current_scene and context.current_scene.is_ending:
            return DynamicChoiceSet(
                choices=[],
                generation_status=ChoiceGenerationStatus.SUCCESS,
                generation_metadata={"is_ending": True, "generated_count": 0},
            )
        existing_choice_texts = [ec.strip().lower() for ec in (existing_choices or []) if ec]

        provider = self._resolve_provider()
        if provider is None:
            return DynamicChoiceSet(
                choices=[],
                generation_status=ChoiceGenerationStatus.UNAVAILABLE,
                generation_metadata={"error": "No AI provider configured (missing API keys)."},
            )
        if self._provider is None:
            self._bound_default_provider(provider)

        is_hindi = (context.story_language or "").strip().lower() == "hindi"
        prompt = build_choice_user_prompt(
            context=context,
            existing_choices=existing_choices,
            max_choices=max_choices,
        )

        choice_max_tokens = (
            280
            if is_hindi
            else (200 if context.story_language in ("Japanese", "French") else 160)
        )
        try:
            choice_max_tokens = 384 if isinstance(provider, OllamaProvider) else 280
            with pipeline_timer("Dynamic Choice Generation", {"max_choices": max_choices}) as timer_info:
                try:
                    raw_output, tokens_used = provider.generate(
                        prompt=prompt,
                        system_instruction=CHOICE_SYSTEM_INSTRUCTION,
                        max_tokens=choice_max_tokens,
                    )
                except TypeError:
                    raw_output, tokens_used = provider.generate(
                        prompt=prompt,
                        system_instruction=CHOICE_SYSTEM_INSTRUCTION,
                    )
                timer_info["model"] = provider.model_name
                timer_info["tokens"] = tokens_used

            if not raw_output or not raw_output.strip():
                return DynamicChoiceSet(
                    choices=[],
                    generation_status=ChoiceGenerationStatus.FAILED,
                    generation_metadata={"error": "Provider returned empty response."},
                )

            try:
                parsed_json = _parse_json_robust(raw_output)
            except json.JSONDecodeError as exc:
                metadata = getattr(provider, "last_response_metadata", {})
                compact_prompt = (
                    f"{prompt}\n\nCOMPACT RETRY: Return only 1-2 distinct choices as single-line JSON. "
                    "Use a short choice_text value under 40 characters. "
                    "No extra fields, and close every string and bracket."
                )
                try:
                    retry_raw, retry_tokens = provider.generate(
                        prompt=compact_prompt,
                        system_instruction=CHOICE_SYSTEM_INSTRUCTION,
                        max_tokens=128 if is_hindi else 96,
                    )
                    if retry_raw and retry_raw.strip():
                        parsed_json = _parse_json_robust(retry_raw)
                        tokens_used = retry_tokens
                    else:
                        raise json.JSONDecodeError(
                            "Compact retry returned empty response",
                            "",
                            0,
                        )
                except (TypeError, json.JSONDecodeError, AIProviderError, AITimeoutError) as retry_exc:
                    return DynamicChoiceSet(
                        choices=[],
                        generation_status=ChoiceGenerationStatus.FAILED,
                        generation_metadata={
                            "error": f"Invalid JSON from provider: {exc}",
                            "compact_retry_error": str(retry_exc),
                            "ollama_done_reason": metadata.get("done_reason"),
                            "ollama_eval_count": metadata.get("eval_count"),
                            "fallback": False,
                        },
                    )

            # Extract list of choice dicts
            raw_choices: list[dict] = []
            if isinstance(parsed_json, dict) and "choices" in parsed_json:
                raw_choices = parsed_json["choices"]
                if not isinstance(raw_choices, list):
                    return DynamicChoiceSet(
                        choices=[],
                        generation_status=ChoiceGenerationStatus.FAILED,
                        generation_metadata={"error": "Unexpected 'choices' field type; expected list."},
                    )
            elif isinstance(parsed_json, list):
                raw_choices = parsed_json
            else:
                return DynamicChoiceSet(
                    choices=[],
                    generation_status=ChoiceGenerationStatus.FAILED,
                    generation_metadata={"error": "Unexpected JSON structure; expected 'choices' list."},
                )

            if not raw_choices:
                return DynamicChoiceSet(
                    choices=[],
                    generation_status=ChoiceGenerationStatus.FAILED,
                    generation_metadata={"error": "Provider returned empty choices list for non-ending scene."},
                )

            validated_choices: list[DynamicChoice] = []
            seen_texts: set[str] = set()

            for idx, item in enumerate(raw_choices, start=1):
                if not isinstance(item, dict):
                    continue

                # Ensure transient ID and scene binding
                cid = str(item.get("choice_id") or f"dynamic_ai_{idx}").strip()
                raw_text_val = item.get("choice_text")
                text = raw_text_val.strip() if isinstance(raw_text_val, str) else ""
                intent = str(item.get("action_intent") or "").strip().lower()
                target = item.get("target")
                approach = item.get("approach")
                risk = item.get("risk_level")

                if not cid or not text:
                    continue

                if isinstance(target, str) and target.strip().lower() in ("", "null", "none", "nil", "n/a"):
                    target = None
                if isinstance(approach, str) and approach.strip().lower() in ("", "null", "none", "nil", "n/a"):
                    approach = None

                allowed_choice_intents = {
                    "inspect", "examine", "check", "observe", "read", "scrutinize", "look",
                    "speak", "talk", "ask", "tell", "whisper", "question", "comfort",
                    "search", "investigate", "explore", "feel",
                    "use", "open", "unlock", "light", "ignite", "ring", "drink", "apply",
                    "move", "walk", "step", "approach", "enter", "retreat", "flee",
                    "take", "grab", "pick up", "pocket", "retrieve",
                    "wait", "listen", "pause", "hesitate", "hide", "touch", "wipe",
                }
                if intent not in allowed_choice_intents:
                    continue

                # Ensure compatibility with strict schema bounds (Phi-3 descriptive outputs)
                if len(text) > 200:
                    text = text[:197].rsplit(" ", 1)[0] + "..."
                if len(intent) > 50:
                    intent = intent[:50]
                if isinstance(target, str) and len(target) > 100:
                    target = target[:100]
                if isinstance(approach, str) and len(approach) > 100:
                    approach = approach[:100]

                norm_text = text.lower()
                generic_fillers = {
                    "look around",
                    "look around.",
                    "wait",
                    "wait.",
                    "wait and see",
                    "wait and see.",
                    "talk",
                    "talk.",
                    "do nothing",
                    "do nothing.",
                }
                if norm_text in generic_fillers and len(raw_choices) > 1:
                    continue

                # Deduplication against existing choices and other generated choices
                if norm_text in seen_texts or norm_text in existing_choice_texts:
                    continue

                # Parse risk level safely
                risk_enum = ChoiceRiskLevel.LOW
                if isinstance(risk, str):
                    risk_lower = risk.strip().lower()
                    if risk_lower in ("low", "medium", "high"):
                        risk_enum = ChoiceRiskLevel(risk_lower)

                try:
                    choice_obj = DynamicChoice(
                        choice_id=cid,
                        choice_text=text,
                        action_intent=intent,
                        target=target if isinstance(target, str) else None,
                        approach=approach if isinstance(approach, str) else None,
                        risk_level=risk_enum,
                        choice_type="dynamic_ai",
                        requires_validation=True,
                        scene_id=context.current_scene.id if context.current_scene else None,
                    )
                    validated_choices.append(choice_obj)
                    seen_texts.add(norm_text)
                except ValidationError:
                    continue

                if len(validated_choices) >= max_choices:
                    break

            if not validated_choices:
                localized_fallbacks = {
                    "Japanese": (
                        "周囲の様子を注意深く観察する。",
                        "これまでの出来事を静かに振り返る。",
                    ),
                    "Hindi": (
                        "आसपास के वातावरण का ध्यानपूर्वक निरीक्षण करें।",
                        "अब तक जो हुआ है उस पर विचार करें।",
                    ),
                    "French": (
                        "Observer attentivement les environs.",
                        "Réfléchir à ce qui s'est passé jusqu'ici.",
                    ),
                }
                fb1, fb2 = localized_fallbacks.get(
                    context.story_language,
                    (
                        "Observe the surroundings carefully.",
                        "Reflect on what has happened so far.",
                    ),
                )
                fallback_choices = [
                    DynamicChoice(
                        choice_id="fallback_1",
                        choice_text=fb1,
                        action_intent="inspect",
                        target="surroundings",
                        approach="cautiously",
                        risk_level=ChoiceRiskLevel.LOW,
                        choice_type="emergent_fallback",
                        requires_validation=True,
                        scene_id=context.current_scene.id if context.current_scene else None,
                    ),
                    DynamicChoice(
                        choice_id="fallback_2",
                        choice_text=fb2,
                        action_intent="wait",
                        target=None,
                        approach="thoughtfully",
                        risk_level=ChoiceRiskLevel.LOW,
                        choice_type="emergent_fallback",
                        requires_validation=True,
                        scene_id=context.current_scene.id if context.current_scene else None,
                    ),
                ]
                return DynamicChoiceSet(
                    choices=fallback_choices,
                    generation_status=ChoiceGenerationStatus.SUCCESS,
                    generation_metadata={
                        "model_name": getattr(provider, "model_name", "unknown"),
                        "tokens_used": tokens_used,
                        "generated_count": 0,
                        "fallback": True,
                    },
                )

            combined_choice_text = " ".join(c.choice_text for c in validated_choices)
            is_lang_valid, lang_err = validate_output_language(
                combined_choice_text,
                context.story_language,
            )
            if not is_lang_valid:
                # Controlled fallback: translate choices via Ollama (translategemma:4b).
                # Only attempt translation for non-English stories.
                if context.story_language != "English":
                    try:
                        preserve_terms = [c.name for c in context.characters if c.name]
                        translator = self._resolve_translator()
                        translated_choices = translator.translate_dynamic_choices(
                            validated_choices,
                            target_language=context.story_language,
                            preserve_terms=preserve_terms,
                        )
                        validated_choices = translated_choices
                    except (AITranslationError, Exception) as exc:
                        return DynamicChoiceSet(
                            choices=[],
                            generation_status=ChoiceGenerationStatus.FAILED,
                            generation_metadata={
                                "error": (
                                    f"Generated choices did not match requested language "
                                    f"'{context.story_language}' and translation failed: {exc}"
                                ),
                                "requested_language": context.story_language,
                            },
                        )
                else:
                    return DynamicChoiceSet(
                        choices=[],
                        generation_status=ChoiceGenerationStatus.FAILED,
                        generation_metadata={
                            "error": f"Generated choices did not match requested language '{context.story_language}': {lang_err}",
                            "requested_language": context.story_language,
                        },
                    )

            status = (
                ChoiceGenerationStatus.SUCCESS
                if validated_choices
                else ChoiceGenerationStatus.FAILED
            )

            metadata = {
                "model_name": getattr(provider, "model_name", "unknown"),
                "tokens_used": tokens_used,
                "generated_count": len(validated_choices),
            }

            return DynamicChoiceSet(
                choices=validated_choices,
                generation_status=status,
                generation_metadata=metadata,
            )

        except (
            AITimeoutError,
            AIRateLimitError,
            AIEmptyResponseError,
            AIResponseValidationError,
            AIProviderError,
            AINarrativeError,
        ) as exc:
            return DynamicChoiceSet(
                choices=[],
                generation_status=ChoiceGenerationStatus.FAILED,
                generation_metadata={"error": str(exc)},
            )
        except Exception as exc:
            return DynamicChoiceSet(
                choices=[],
                generation_status=ChoiceGenerationStatus.FAILED,
                generation_metadata={"error": f"Unexpected error during choice generation: {exc}"},
            )
