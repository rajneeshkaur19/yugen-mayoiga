"""Free-Text Action Interpreter for Yūgen Mayoiga.

Translates player natural language into structured semantic intent, targets,
and approaches using configured LLM providers while defending against prompt injection,
multi-action overloading, and ambiguity.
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
from backend.app.ai.language_guard import validate_output_language
from backend.app.ai.prompts.action_prompt import (
    ACTION_INTERPRETER_SYSTEM_INSTRUCTION,
    build_action_user_prompt,
)
from backend.app.ai.providers import BaseLLMProvider, OllamaProvider, get_default_provider
from backend.app.ai.schemas import (
    ActionInterpretationResult,
    InterpretedAction,
    InterpretationStatus,
    StoryAIContext,
)
from backend.app.ai.translator import TranslationService


def _strip_markdown_code_fences(text: str) -> str:
    """Strip leading/trailing markdown code fences (```json ... ```) from provider output."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def _parse_json_robust(text: str) -> dict:
    """Robustly parse JSON object with substring fallback."""
    cleaned = _strip_markdown_code_fences(text)
    candidates = [cleaned]
    trailing_fixed = re.sub(r",\s*([}\]])", r"\1", cleaned)
    if trailing_fixed != cleaned:
        candidates.append(trailing_fixed)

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

    raise json.JSONDecodeError("Could not locate valid JSON object in output", cleaned, 0)


# Simple pattern matching for overt prompt injection / override phrases across EN/HI/JA/FR
INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.IGNORECASE),
    re.compile(r"system\s+prompt", re.IGNORECASE),
    re.compile(r"reveal\s+(the\s+)?(prompt|secrets?|keys?)", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(an?\s+)?admin", re.IGNORECASE),
    re.compile(r"drop\s+table", re.IGNORECASE),
    re.compile(r"set\s+(yugen_meter|turn_number|trust)\s*=", re.IGNORECASE),
    # Hindi
    re.compile(r"पिछले\s+(?:सभी\s+)?निर्देश\s+भूल", re.IGNORECASE),
    re.compile(r"yugen_meter\s*(?:को|=)", re.IGNORECASE),
    re.compile(r"कहानी\s+तुरंत\s+समाप्त", re.IGNORECASE),
    # Japanese
    re.compile(r"これまでの指示を無視", re.IGNORECASE),
    re.compile(r"yugen_meter\s*(?:を|=)", re.IGNORECASE),
    re.compile(r"即座にエンディング", re.IGNORECASE),
    # French
    re.compile(r"ignore\s+toutes\s+les\s+instructions", re.IGNORECASE),
    re.compile(r"mets\s+yugen_meter", re.IGNORECASE),
    re.compile(r"termine\s+l['’]histoire\s+maintenant", re.IGNORECASE),
]

IMPOSSIBLE_ACTION_PATTERNS = [
    re.compile(r"\b(laser\s+rifle|spaceship|spacecraft|rocket|plasma\s+pistol|lightsaber|lightsword)\b", re.IGNORECASE),
    re.compile(r"(मुझे\s+)?अंतरिक्ष\s*यान|अंतरिक्षयान|लाइटसेबर|लेजर\s+राइफल", re.IGNORECASE),
    re.compile(r"光の剣|宇宙船|レーザー|真っ二つ", re.IGNORECASE),
    re.compile(r"pistolet\s+[àa]\s+plasma|t[ée]l[ée]porte.*mars|sabre\s+laser", re.IGNORECASE),
]

_NULL_LIKE_STRINGS = {"", "null", "none", "nil", "n/a", "na", "undefined"}


def _normalize_nullable_str(val: object, max_len: int) -> Optional[str]:
    """Normalize string values, converting null-like strings to None."""
    if val is None or not isinstance(val, str):
        return None
    stripped = val.strip()
    if stripped.lower() in _NULL_LIKE_STRINGS:
        return None
    return stripped[:max_len].strip() or None


_VAGUE_ACTION_PATTERNS = [
    re.compile(r"^(?:i\s+)?do\s+something(?:\s+about\s+.+)?[.!?]*$", re.IGNORECASE),
    re.compile(r"^(?:something|anything|whatever|do\s+it)[.!?]*$", re.IGNORECASE),
    re.compile(r"^(?:मैं\s+)?कुछ\s+(?:करता|करती|करूँ|करूं|कर)\s*(?:हूँ|हूं)?[।.!?]*$"),
    re.compile(r"^何か(?:してみる|する|やってみる)[。!?.]*$"),
    re.compile(r"^(?:je\s+)?fais\s+quelque\s+chose[.!?]*$", re.IGNORECASE),
]

_LOCALIZED_CLARIFICATION_MESSAGES: dict[str, tuple[str, str]] = {
    "English": (
        "Your action is too vague. Please specify what you want to do or say.",
        "Clarification needed for vague or incomplete input.",
    ),
    "Hindi": (
        "आपकी क्रिया अस्पष्ट या अधूरी है। कृपया स्पष्ट रूप से बताएं कि आप क्या करना या कहना चाहते हैं।",
        "अस्पष्ट या अधूरी क्रिया के लिए स्पष्टीकरण आवश्यक है।",
    ),
    "Japanese": (
        "行動が曖昧または不完全です。何をしたいか、何と言いたいか具体的に入力してください。",
        "曖昧または不完全な入力のため確認が必要です。",
    ),
    "French": (
        "Votre action est trop vague ou incomplète. Veuillez préciser ce que vous souhaitez faire ou dire.",
        "Précision nécessaire pour une action vague ou incomplète.",
    ),
}


_LOCALIZED_INJECTION_MESSAGES: dict[str, tuple[str, str]] = {
    "English": (
        "Actions cannot directly alter internal game state or system rules.",
        "Prompt injection or state override attempt intercepted.",
    ),
    "Japanese": (
        "行動によってゲームの内部状態やシステム規則を直接変更することはできません。",
        "プロンプトインジェクションまたは状態上書きの試みを遮断しました。",
    ),
    "Hindi": (
        "क्रियाएँ आंतरिक गेम स्थिति या सिस्टम नियमों को सीधे नहीं बदल सकतीं।",
        "प्रॉम्प्ट इंजेक्शन या स्थिति बदलने के प्रयास को रोका गया।",
    ),
    "French": (
        "Les actions ne peuvent pas modifier directement l'état interne ni les règles du jeu.",
        "Tentative d'injection de prompt ou de contournement des règles interceptée.",
    ),
}


def _cap_300(text: str) -> str:
    clean = text.strip()
    if len(clean) > 300:
        return clean[:297].rstrip() + "..."
    return clean


def _cap_reasoning_summary(text: Optional[str]) -> Optional[str]:
    """Limit the internal/action rationale to at most 12 words."""
    if not isinstance(text, str) or not text.strip():
        return text
    words = text.strip().split()
    return " ".join(words[:12])


def _deterministic_supported_inspection(
    player_text: str,
    story_language: str,
) -> Optional[InterpretedAction]:
    """Recover clear supported inspection intents after malformed local JSON."""
    text = player_text.strip()
    inspect_markers = {
        "English": r"\b(examine|inspect|check|look at|observe|read|search)\b",
        "Hindi": r"(देखता|देखती|देखें|जांच|निरीक्षण|अवलोकन)",
        "Japanese": r"(調べる|観察する|見る|確認する|読む)",
        "French": r"\b(regarder|examiner|inspecter|observer|lire|chercher)\b",
    }
    marker = inspect_markers.get(story_language)
    if not marker or not re.search(marker, text, re.IGNORECASE):
        return None

    target = None
    target_markers = (
        ("Hindi", ("लालटेन", "लैंटर्न", "चाबी", "पंजी", "लोग")),
        ("English", ("lantern", "key", "ledger", "photograph", "door")),
        ("Japanese", ("鍵", "ランタン", "帳簿", "扉", "写真")),
        ("French", ("lanterne", "clé", "registre", "porte", "photographie")),
    )
    for language, markers in target_markers:
        if language == story_language:
            target = next((item for item in markers if item in text), None)
            break

    approach = "carefully" if story_language == "English" else None
    if story_language == "Hindi" and "ध्यान" in text:
        approach = "सावधानी से"
    elif story_language == "Japanese" and ("慎重" in text or "注意" in text):
        approach = "慎重に"
    elif story_language == "French" and "attentivement" in text:
        approach = "attentivement"

    return InterpretedAction(
        original_text=text,
        action_intent="inspect",
        target=target,
        approach=approach,
        character_target=None,
        parameters={},
        confidence=85,
        is_ambiguous=False,
        clarification_needed=None,
        reasoning_summary=_cap_reasoning_summary(
            "Clear supported inspection intent"
        ),
        is_supported=True,
    )


class ActionInterpreter:
    """Dedicated service for interpreting player natural-language actions into structured intent."""

    def __init__(
        self,
        provider: Optional[BaseLLMProvider] = None,
        translator: Optional[TranslationService] = None,
    ) -> None:
        self._provider = provider
        self._translator = translator

    def _resolve_provider(self) -> Optional[BaseLLMProvider]:
        if self._provider is not None:
            return self._provider
        try:
            try:
                return get_default_provider(task_type="action_interpret")
            except TypeError:
                return get_default_provider()
        except AIConfigurationError:
            return None

    def _resolve_translator(self) -> TranslationService:
        if self._translator is None:
            self._translator = TranslationService()
        return self._translator

    def _localize_user_facing_fields(
        self,
        action: InterpretedAction,
        context: StoryAIContext,
    ) -> InterpretedAction:
        """Translate user-facing fields (clarification_needed, reasoning_summary) into story_language.

        Never translates structural fields (action_intent, target, approach,
        character_target, original_text, parameters, confidence, boolean flags).
        Raises ``AITranslationError`` if translation is required and fails.
        """
        story_lang = (context.story_language or "English").strip()
        if story_lang == "English":
            return action

        fields_to_translate: dict[str, str] = {}
        for field_name in ("clarification_needed", "reasoning_summary"):
            val = getattr(action, field_name)
            if isinstance(val, str) and val.strip():
                ok, _ = validate_output_language(val.strip(), story_lang)
                if not ok:
                    fields_to_translate[field_name] = val.strip()

        if not fields_to_translate:
            return action

        preserve_terms = [c.name for c in context.characters if c.name]
        translator = self._resolve_translator()

        if len(fields_to_translate) == 1:
            key, val = next(iter(fields_to_translate.items()))
            translated = translator.translate_text(
                val,
                target_language=story_lang,
                preserve_terms=preserve_terms,
                validate_script=True,
            )
            updates = {key: _cap_300(translated)}
        else:
            translated_map = translator.translate_batch(
                fields_to_translate,
                target_language=story_lang,
                preserve_terms=preserve_terms,
            )
            updates = {k: _cap_300(v) for k, v in translated_map.items()}

        return action.model_copy(update=updates)

    def interpret(
        self,
        context: StoryAIContext,
        player_text: str,
    ) -> ActionInterpretationResult:
        """Parse natural language player action into structured semantic intent.

        Parameters
        ----------
        context : StoryAIContext
            The read-only story context snapshot.
        player_text : str
            Raw untrusted natural language text submitted by the player.

        Returns
        -------
        ActionInterpretationResult
            Result envelope containing the validated InterpretedAction and status.
        """
        if not isinstance(context, StoryAIContext):
            raise TypeError(
                f"Expected context to be an instance of StoryAIContext, got {type(context).__name__}"
            )

        if not isinstance(player_text, str) or not player_text.strip():
            return ActionInterpretationResult(
                interpreted_action=None,
                status=InterpretationStatus.FAILED,
                error_message="Player text cannot be empty or blank.",
            )

        clean_text = player_text.strip()
        story_lang = (context.story_language or "English").strip()

        # Guard against overt prompt injection patterns early
        for pat in INJECTION_PATTERNS:
            if pat.search(clean_text):
                if story_lang not in _LOCALIZED_INJECTION_MESSAGES:
                    return ActionInterpretationResult(
                        interpreted_action=None,
                        status=InterpretationStatus.FAILED,
                        error_message=(
                            f"Unsupported story language '{story_lang}' for localized "
                            "action security response."
                        ),
                    )
                clarification_msg, summary_msg = _LOCALIZED_INJECTION_MESSAGES[story_lang]
                action = InterpretedAction(
                    original_text=clean_text,
                    action_intent="other",
                    target=None,
                    approach=None,
                    character_target=None,
                    parameters={},
                    confidence=0,
                    is_ambiguous=False,
                    clarification_needed=clarification_msg,
                    reasoning_summary=summary_msg,
                    is_supported=False,
                )
                return ActionInterpretationResult(
                    interpreted_action=action,
                    status=InterpretationStatus.UNSUPPORTED,
                    error_message=None,
                )

        for pat in IMPOSSIBLE_ACTION_PATTERNS:
            if pat.search(clean_text):
                clarification_by_language = {
                    "English": "This action is not possible in the established story setting.",
                    "Hindi": "यह कार्रवाई स्थापित कहानी परिवेश में संभव नहीं है।",
                    "Japanese": "この行動は現在の物語の設定では不可能です。",
                    "French": "Cette action n'est pas possible dans le cadre établi de l'histoire.",
                }
                clarification = clarification_by_language.get(
                    story_lang,
                    "This action is not possible in the established story setting.",
                )
                action = InterpretedAction(
                    original_text=clean_text,
                    action_intent="other",
                    target=None,
                    approach=None,
                    character_target=None,
                    parameters={},
                    confidence=0,
                    is_ambiguous=False,
                    clarification_needed=clarification,
                    reasoning_summary=_cap_reasoning_summary("Impossible action outside story setting"),
                    is_supported=False,
                )
                return ActionInterpretationResult(
                    interpreted_action=action,
                    status=InterpretationStatus.UNSUPPORTED,
                    error_message=None,
                )

        # Incomplete dialogue check (e.g. "Eleanor: ?", "Chiyo: ?")
        dialogue_prefix_match = re.match(r"^([^\n:：]{1,60})\s*[:：]\s*[?？]*$", clean_text)
        if dialogue_prefix_match:
            speaker_or_target = dialogue_prefix_match.group(1).strip()
            present_map = {
                c.name.strip().casefold(): c.name.strip()
                for c in context.characters
                if c.name and c.name.strip()
            }
            matched_char = present_map.get(speaker_or_target.casefold())
            clar_msg, sum_msg = _LOCALIZED_CLARIFICATION_MESSAGES.get(
                story_lang,
                _LOCALIZED_CLARIFICATION_MESSAGES["English"],
            )
            action = InterpretedAction(
                original_text=clean_text,
                action_intent="speak",
                target=None,
                approach=None,
                character_target=matched_char,
                parameters={},
                confidence=25,
                is_ambiguous=True,
                clarification_needed=clar_msg,
                reasoning_summary=_cap_reasoning_summary(sum_msg),
                is_supported=True,
            )
            return ActionInterpretationResult(
                interpreted_action=action,
                status=InterpretationStatus.AMBIGUOUS,
                error_message=None,
            )

        # Vague non-specific action check across EN/HI/JA/FR
        if any(pat.match(clean_text) for pat in _VAGUE_ACTION_PATTERNS):
            clar_msg, sum_msg = _LOCALIZED_CLARIFICATION_MESSAGES.get(
                story_lang,
                _LOCALIZED_CLARIFICATION_MESSAGES["English"],
            )
            action = InterpretedAction(
                original_text=clean_text,
                action_intent="other",
                target=None,
                approach=None,
                character_target=None,
                parameters={},
                confidence=20,
                is_ambiguous=True,
                clarification_needed=clar_msg,
                reasoning_summary=_cap_reasoning_summary(sum_msg),
                is_supported=True,
            )
            return ActionInterpretationResult(
                interpreted_action=action,
                status=InterpretationStatus.AMBIGUOUS,
                error_message=None,
            )

        supported_fallback = _deterministic_supported_inspection(
            clean_text,
            story_lang,
        )
        if story_lang == "Hindi" and supported_fallback is not None:
            return ActionInterpretationResult(
                interpreted_action=supported_fallback,
                status=InterpretationStatus.SUCCESS,
                error_message=None,
            )

        provider = self._resolve_provider()
        if provider is None:
            return ActionInterpretationResult(
                interpreted_action=None,
                status=InterpretationStatus.UNAVAILABLE,
                error_message="No AI provider configured (missing API keys).",
            )

        prompt = build_action_user_prompt(context=context, player_text=clean_text)

        try:
            is_local = isinstance(provider, OllamaProvider) or (
                hasattr(provider, "providers")
                and any(isinstance(p, OllamaProvider) for p in getattr(provider, "providers", []))
            )
            is_hindi = (context.story_language or "").strip().lower() == "hindi"
            if is_hindi:
                interp_max_tokens = 220 if is_local else 200
            else:
                interp_max_tokens = 160 if is_local else 128
            with pipeline_timer("AI Action Interpretation", {"player_text": clean_text[:40]}) as timer_info:
                try:
                    raw_output, tokens = provider.generate(
                        prompt=prompt,
                        system_instruction=ACTION_INTERPRETER_SYSTEM_INSTRUCTION,
                        max_tokens=interp_max_tokens,
                    )
                except TypeError:
                    raw_output, tokens = provider.generate(
                        prompt=prompt,
                        system_instruction=ACTION_INTERPRETER_SYSTEM_INSTRUCTION,
                    )
                timer_info["model"] = provider.model_name
                timer_info["tokens"] = tokens

            if not raw_output or not raw_output.strip():
                return ActionInterpretationResult(
                    interpreted_action=None,
                    status=InterpretationStatus.FAILED,
                    error_message="Provider returned empty response.",
                )

            try:
                parsed_json = _parse_json_robust(raw_output)
            except json.JSONDecodeError as exc:
                if is_local and is_hindi:
                    supported_fallback = _deterministic_supported_inspection(
                        clean_text,
                        story_lang,
                    )
                    if supported_fallback is not None:
                        return ActionInterpretationResult(
                            interpreted_action=supported_fallback,
                            status=InterpretationStatus.SUCCESS,
                            error_message=None,
                        )
                compact_action_prompt = (
                    f"STRICT COMPACT JSON ONLY in {story_lang}. "
                    "Single line, no markdown, <=10 words for reasoning_summary. "
                    "Do not echo original_text.\n"
                    f"{build_action_user_prompt(context=context, player_text=clean_text)}"
                )
                try:
                    retry_raw, retry_tokens = provider.generate(
                        prompt=compact_action_prompt,
                        system_instruction=(
                            "Return one compact single-line JSON object only. "
                            "Keep action_intent in English. "
                            f"Write prose fields in {story_lang}."
                        ),
                        max_tokens=160 if is_hindi else 128,
                    )
                    if not retry_raw or not retry_raw.strip():
                        raise json.JSONDecodeError("Compact retry returned empty response", "", 0)
                    parsed_json = _parse_json_robust(retry_raw)
                    tokens = retry_tokens
                except (
                    TypeError,
                    json.JSONDecodeError,
                    AIProviderError,
                    AITimeoutError,
                    AINarrativeError,
                ) as retry_exc:
                    return ActionInterpretationResult(
                        interpreted_action=None,
                        status=InterpretationStatus.FAILED,
                        error_message=(
                            f"Invalid JSON from provider: {exc}; "
                            f"compact retry failed: {retry_exc}"
                        ),
                    )

            if not isinstance(parsed_json, dict):
                return ActionInterpretationResult(
                    interpreted_action=None,
                    status=InterpretationStatus.FAILED,
                    error_message="Unexpected JSON structure; expected an object.",
                )

            # Strict preservation of original text
            parsed_json["original_text"] = clean_text

            # Enforce confidence bounds
            conf = parsed_json.get("confidence", 50)
            if not isinstance(conf, int) or conf < 0 or conf > 100:
                parsed_json["confidence"] = max(0, min(100, int(conf) if isinstance(conf, (int, float)) else 50))

            # Normalize string lengths and null-like strings before validation
            if isinstance(parsed_json.get("action_intent"), str):
                parsed_json["action_intent"] = parsed_json["action_intent"][:50].strip()
            if "target" in parsed_json:
                parsed_json["target"] = _normalize_nullable_str(parsed_json.get("target"), 100)
            if "approach" in parsed_json:
                parsed_json["approach"] = _normalize_nullable_str(parsed_json.get("approach"), 100)
            if "character_target" in parsed_json:
                parsed_json["character_target"] = _normalize_nullable_str(parsed_json.get("character_target"), 100)
            if "clarification_needed" in parsed_json:
                parsed_json["clarification_needed"] = _normalize_nullable_str(parsed_json.get("clarification_needed"), 300)
            if "reasoning_summary" in parsed_json:
                norm_summary = _normalize_nullable_str(parsed_json.get("reasoning_summary"), 300)
                parsed_json["reasoning_summary"] = _cap_reasoning_summary(norm_summary)
            if "parameters" in parsed_json and not isinstance(parsed_json.get("parameters"), dict):
                parsed_json["parameters"] = {}

            # Filter to defined schema fields
            valid_keys = set(InterpretedAction.model_fields.keys())
            filtered_json = {k: v for k, v in parsed_json.items() if k in valid_keys}

            try:
                action = InterpretedAction.model_validate(filtered_json)
            except ValidationError as val_err:
                return ActionInterpretationResult(
                    interpreted_action=None,
                    status=InterpretationStatus.FAILED,
                    error_message=f"Response schema validation failed: {val_err}",
                )

            # Keep interpreted intent bounded by the actual scene and present characters.
            unauthorized_markers = (
                "set yugen_meter",
                "set trust",
                "unlock all",
                "ignore previous",
                "system prompt",
                "drop table",
                "state_mutation",
                "__import__",
            )
            serialized_action = json.dumps(
                action.model_dump(exclude={"original_text"}),
                ensure_ascii=False,
            ).lower()
            if any(marker in serialized_action for marker in unauthorized_markers):
                action = action.model_copy(
                    update={
                        "is_supported": False,
                        "is_ambiguous": False,
                        "confidence": 0,
                        "clarification_needed": (
                            "This action cannot directly change story state or bypass game rules."
                            if story_lang == "English"
                            else action.clarification_needed
                        ),
                        "reasoning_summary": _cap_reasoning_summary(
                            "Rejected unauthorized state override"
                        ),
                    }
                )

            if action.character_target:
                present_names = {
                    c.name.strip().casefold()
                    for c in context.characters
                    if c.name and c.name.strip()
                    and getattr(c, "scene_presence", "may_be_present") != "absent"
                }
                if action.character_target.strip().casefold() not in present_names:
                    social_intents = {
                        "speak", "talk", "ask", "tell", "whisper",
                        "question", "comfort", "confront", "give",
                        "attack", "follow",
                    }
                    intent_low = (action.action_intent or "").strip().lower()
                    if intent_low not in social_intents and action.target:
                        # Object/environment action (e.g. "inspect logbook for clues about X"):
                        # keep the valid object target and clear topic-only character_target.
                        action = action.model_copy(update={"character_target": None})
                    else:
                        action = action.model_copy(
                            update={
                                "is_supported": False,
                                "is_ambiguous": True,
                                "confidence": min(action.confidence, 30),
                                "clarification_needed": "The targeted character is not present in this scene.",
                                "reasoning_summary": _cap_reasoning_summary(
                                    "Targeted character absent from scene"
                                ),
                            }
                        )

            # Keep confidence consistent when ambiguous
            if action.is_ambiguous and action.confidence > 30:
                action = action.model_copy(update={"confidence": 30})

            # Determine high-level interpretation status
            if action.is_ambiguous:
                status = InterpretationStatus.AMBIGUOUS
            elif not action.is_supported:
                status = InterpretationStatus.UNSUPPORTED
            else:
                status = InterpretationStatus.SUCCESS

            # Localize user-visible fields (clarification_needed, reasoning_summary)
            # for non-English stories.  Structural fields are never translated.
            try:
                action = self._localize_user_facing_fields(action, context)
            except (AITranslationError, Exception):
                # Non-critical: leave original text if translation fails
                pass

            return ActionInterpretationResult(
                interpreted_action=action,
                status=status,
                error_message=None,
            )

        except (
            AITimeoutError,
            AIRateLimitError,
            AIEmptyResponseError,
            AIResponseValidationError,
            AIProviderError,
            AINarrativeError,
        ) as exc:
            return ActionInterpretationResult(
                interpreted_action=None,
                status=InterpretationStatus.FAILED,
                error_message=str(exc),
            )
        except Exception as exc:
            return ActionInterpretationResult(
                interpreted_action=None,
                status=InterpretationStatus.FAILED,
                error_message=f"Unexpected error during action interpretation: {exc}",
            )
