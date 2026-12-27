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
import unicodedata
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

    if "mood" in data and not data.get("scene_mood"):
        data["scene_mood"] = data.pop("mood")
    else:
        data.pop("mood", None)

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

    raw_present_ids = data.get("present_character_ids")
    if raw_present_ids is None:
        data["present_character_ids"] = []
    elif isinstance(raw_present_ids, list):
        clean_present_ids: list[int] = []
        for raw_id in raw_present_ids:
            if isinstance(raw_id, bool) or not isinstance(raw_id, int):
                raise AIResponseValidationError(
                    "present_character_ids must contain only integer character IDs.",
                    details={"raw_response": raw_text},
                )
            if raw_id not in clean_present_ids:
                clean_present_ids.append(raw_id)
        data["present_character_ids"] = clean_present_ids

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


_CHARACTER_NAME_ALIASES: dict[str, tuple[str, ...]] = {
    "chiyo": ("chiyo", "चियो", "चिओ", "チヨ"),
    "aiko": ("aiko", "ऐको", "आइको", "アイコ"),
    "eleanor": ("eleanor", "एलेनोर", "エレノア"),
    "lucie": ("lucie", "ल्यूसी"),
}


def _character_names_required_in_scene(context: StoryAIContext) -> list[str]:
    """Return character names marked required or present in the current scene."""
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


_THIRD_PERSON_PRONOUN_RE = re.compile(
    r"(?:\b(?:he|she|they|him|her|his|their|il|elle|ils|elles|lui)\b|वह|उसने|उन्होंने|彼|彼女)",
    re.IGNORECASE,
)


def _fold_accents(text: str) -> str:
    """Return text with Unicode combining diacritics removed for fallback Latin matching."""
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)
    )


_DEVANAGARI_LEN_NORM = str.maketrans(
    {
        "\u0940": "\u093f",  # ी -> ि
        "\u0942": "\u0941",  # ू -> ु
        "\u0908": "\u0907",  # ई -> इ
        "\u090a": "\u0909",  # ऊ -> उ
        "\u0901": "",        # ँ
        "\u0902": "",        # ं
        "\u0903": "",        # ः
    }
)


def _normalize_devanagari(text: str) -> str:
    """Normalize Devanagari vowel-length and nasalization variants for transliteration matching."""
    return text.translate(_DEVANAGARI_LEN_NORM)


def _character_name_present(name: str, text: str) -> bool:
    """Return True when character name (token, accent-folded, or script alias) appears in text."""
    clean_name = (name or "").strip()
    if not clean_name or not text:
        return False

    candidates: list[str] = [clean_name]
    for part in clean_name.split():
        if len(part) >= 3 and part not in candidates:
            candidates.append(part)
    for alias in _CHARACTER_NAME_ALIASES.get(clean_name.casefold(), ()):
        if alias not in candidates:
            candidates.append(alias)

    low = text.casefold()
    low_folded = _fold_accents(low)
    low_dev = _normalize_devanagari(low)

    for candidate in candidates:
        cand_cf = candidate.casefold()
        if cand_cf.isascii():
            if re.search(rf"\b{re.escape(cand_cf)}\b", low):
                return True
        else:
            if cand_cf in low:
                return True
            if any("\u0900" <= ch <= "\u097f" for ch in cand_cf):
                if _normalize_devanagari(cand_cf) in low_dev:
                    return True
            cand_folded = _fold_accents(cand_cf)
            if cand_folded.isascii() and re.search(rf"\b{re.escape(cand_folded)}\b", low_folded):
                return True
    return False


def _character_represented_in_narrative(
    character,
    result: NarrativeGenerationResult,
    context: StoryAIContext,
) -> bool:
    """Return True when a required/present character is represented in prose, dialogue, or unambiguous pronoun+ID."""
    corpus = (
        result.narrative_text
        + " "
        + " ".join(f"{item.character_name} {item.dialogue}" for item in result.dialogue)
    )
    if _character_name_present(character.name, corpus):
        return True

    if getattr(character, "scene_presence", "may_be_present") != "required":
        present_chars = [
            c
            for c in context.characters
            if getattr(c, "scene_presence", "may_be_present") in ("required", "present")
        ]
        if (
            len(present_chars) == 1
            and character.id in result.present_character_ids
            and _THIRD_PERSON_PRONOUN_RE.search(result.narrative_text)
        ):
            return True
    return False


def _build_continuity_correction_prompt(
    user_prompt: str,
    missing_name: str,
    story_language: str,
    *,
    compact: bool = False,
    previous_narrative: Optional[str] = None,
) -> str:
    """Build a localized continuity-correction prompt preserving character identity and draft events."""
    lang = (story_language or "English").strip().lower()
    excerpt_limit = 280 if lang in ("hindi", "french") else 450
    draft_excerpt = (previous_narrative or "").strip()[:excerpt_limit]
    draft_block = (
        f"\n\nPREVIOUS DRAFT TO REVISE (preserve its events, world state, and player action; "
        f"only weave in '{missing_name}' naturally):\n{draft_excerpt}"
        if draft_excerpt
        else ""
    )
    if lang == "french":
        fr_draft = (
            f"\n\nBROUILLON PRÉCÉDENT À RÉVISER (préservez ses événements, l'état du monde et "
            f"l'action du joueur ; intégrez simplement '{missing_name}' naturellement) :\n{draft_excerpt}"
            if draft_excerpt
            else ""
        )
        if compact:
            return (
                f"{user_prompt}{fr_draft}\n\n"
                f"CORRECTION COMPACTE OBLIGATOIRE : Rédigez 1 à 2 phrases courtes en français "
                f"nommant explicitement '{missing_name}' dès la première phrase, sans traduire ni "
                f"remplacer son nom, en respectant l'état du monde, et retournez un objet JSON "
                f'valide et complet : {{"narrative_text":"...","scene_title":"...","scene_mood":"...","dialogue":[],"present_character_ids":[]}}'
            )
        return (
            f"{user_prompt}{fr_draft}\n\n"
            f"CORRECTION DE CONTINUITÉ (OBLIGATOIRE) : La réponse précédente a omis '{missing_name}'. "
            f"Commencez la première phrase de narrative_text par '{missing_name}' sans traduire ni "
            f"remplacer ce nom. Préservez son rôle, les événements du brouillon et l'état du monde. "
            f"Rédigez entièrement en français et retournez UNIQUEMENT ce JSON valide : "
            f'{{"narrative_text":"{missing_name} ...","scene_title":"...","scene_mood":"...","dialogue":[],"present_character_ids":[]}}'
        )
    if lang == "hindi":
        aliases = _CHARACTER_NAME_ALIASES.get(missing_name.casefold(), ())
        hindi_alias = next(
            (a for a in aliases if any("\u0900" <= ch <= "\u097f" for ch in a)),
            missing_name,
        )
        hi_draft = (
            f"\n\nपिछला ड्राफ्ट (इसकी घटनाएँ, विश्व-स्थिति और खिलाड़ी की क्रिया बनाए रखें; "
            f"केवल '{hindi_alias}' को स्वाभाविक रूप से शामिल करें):\n{draft_excerpt}"
            if draft_excerpt
            else ""
        )
        if compact:
            return (
                f"{hi_draft.strip() or user_prompt}\n\n"
                f"अत्यंत संक्षिप्त सुधार: केवल 1-2 छोटे हिंदी वाक्य लिखें जिसमें पहले ही वाक्य में "
                f"'{hindi_alias}' का नाम हो, और केवल यह पूरा वैध JSON लौटाएं: "
                f'{{"narrative_text":"...","scene_title":"...","scene_mood":"...","dialogue":[],"present_character_ids":[]}}'
            )
        return (
            f"{user_prompt}{hi_draft}\n\n"
            f"अनिवार्य सुधार: पिछले उत्तर में '{missing_name}' ({hindi_alias}) का नाम छूट गया था। "
            f"अब कथा के पहले ही वाक्य में '{hindi_alias}' का नाम अवश्य लिखें, "
            f"पिछले ड्राफ्ट की घटनाएँ, विश्व-स्थिति तथा दृश्य तथ्य बनाए रखें, और केवल यह पूरा वैध JSON लौटाएं: "
            f'{{"narrative_text":"...","scene_title":"...","scene_mood":"...","dialogue":[],"present_character_ids":[]}}'
        )
    if compact:
        return (
            f"{user_prompt}{draft_block}\n\n"
            f"COMPACT CONTINUITY CORRECTION: Return 1-2 concise sentences in {story_language} "
            f"explicitly naming '{missing_name}' in the first sentence without altering their name, "
            f"preserving draft events and world state, as a complete valid JSON object. "
            f"{language_script_directive(story_language)}"
        )
    return (
        f"{user_prompt}{draft_block}\n\n"
        f"CONTINUITY CORRECTION: The previous response omitted the established character "
        f"'{missing_name}'. Name '{missing_name}' explicitly in the first sentence of "
        f"narrative_text without translating or replacing their name. Preserve their role, "
        f"the draft's established events, current knowledge, all established world-state facts, and the requested language. "
        f"{language_script_directive(story_language)} "
        f'Return ONLY a complete valid JSON object: {{"narrative_text":"...","scene_title":"...","scene_mood":"...","dialogue":[],"present_character_ids":[]}}'
    )


def _validate_present_character_ids(
    context: StoryAIContext,
    result: NarrativeGenerationResult,
) -> None:
    """Ensure every ID in present_character_ids belongs to context.characters."""
    if not result.present_character_ids:
        return
    valid_ids = {char.id for char in context.characters}
    invalid_ids = [cid for cid in result.present_character_ids if cid not in valid_ids]
    if invalid_ids:
        raise AIResponseValidationError(
            f"Generated narrative referenced invalid or cross-story character ID(s): {invalid_ids}.",
            details={
                "invalid_character_ids": invalid_ids,
                "valid_character_ids": sorted(valid_ids),
            },
        )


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
        story_lang = (context.story_language or "").strip()
        is_hi_ja = story_lang in ("Hindi", "Japanese")
        required_present_chars = [
            ch
            for ch in context.characters
            if (ch.name or "").strip()
            and getattr(ch, "scene_presence", "may_be_present") in ("required", "present")
        ]
        if required_present_chars:
            if story_lang == "Hindi":
                required_names_hint = []
                for ch in required_present_chars:
                    aliases = _CHARACTER_NAME_ALIASES.get(ch.name.strip().casefold(), ())
                    hi_name = next((a for a in aliases if any("\u0900" <= c <= "\u097f" for c in a)), None)
                    required_names_hint.append(f"{ch.name.strip()} ({hi_name})" if hi_name else ch.name.strip())
                user_prompt = (
                    f"{user_prompt}\n\n"
                    f"अनिवार्य पात्र निरंतरता: कथा में {', '.join(required_names_hint)} का नाम स्पष्ट रूप से शामिल करें।"
                )
            elif story_lang == "French":
                fr_names = ", ".join(ch.name.strip() for ch in required_present_chars)
                user_prompt = (
                    f"{user_prompt}\n\n"
                    f"CONTINUITÉ PERSONNAGE OBLIGATOIRE : Nommez explicitement {fr_names} dans narrative_text sans traduire ce nom."
                )
            elif story_lang == "Japanese":
                ja_names = ", ".join(ch.name.strip() for ch in required_present_chars)
                user_prompt = (
                    f"{user_prompt}\n\n"
                    f"必須キャラクター継続: narrative_text内に {ja_names} の名前を明記してください。"
                )
            else:
                en_names = ", ".join(ch.name.strip() for ch in required_present_chars)
                user_prompt = (
                    f"{user_prompt}\n\n"
                    f"REQUIRED CHARACTER CONTINUITY: Explicitly name {en_names} in narrative_text."
                )
        if is_local and is_hi_ja:
            user_prompt = (
                f"{user_prompt}\n\n"
                "LOCAL LATENCY BUDGET: Keep narrative_text to 2-3 concise sentences (under 60 words), "
                "passage_summary to 1 short sentence, and dialogue=[] unless essential so "
                "the full JSON completes well within the token and latency budget. "
                "Explicitly name every character whose Scene Presence is 'required' or 'present' "
                "in narrative_text or dialogue."
            )
        narrative_max_tokens = (480 if is_hi_ja else 384) if is_local else (768 if is_hi_ja else 450)
        remaining_retries = max(0, self.max_retries)
        with pipeline_timer("Narrative Generation") as timer_info:
            raw_text, tokens = self._provider_generate(
                provider,
                user_prompt,
                system_inst,
                narrative_max_tokens,
            )
            timer_info["model"] = provider.model_name
            timer_info["tokens"] = tokens

        def _is_incomplete_json(raw: str, p_meta: dict) -> bool:
            stripped = (raw or "").strip()
            return p_meta.get("done_reason") == "length" or (
                stripped.startswith("{") and not stripped.endswith("}")
            )

        while True:
            try:
                result = _parse_narrative_result(raw_text, tokens, provider.model_name)
                break
            except AIResponseValidationError:
                meta = getattr(provider, "last_response_metadata", {}) or {}
                if not _is_incomplete_json(raw_text, meta) or remaining_retries <= 0:
                    raise
                remaining_retries -= 1
                if is_local:
                    loc = context.current_scene.location if context.current_scene else "the scene"
                    act = (
                        (context.player_input.free_text or context.player_input.choice_text or "")
                        if context.player_input
                        else ""
                    )
                    req_names = ", ".join(ch.name.strip() for ch in required_present_chars)
                    compact_retry_prompt = (
                        f"Location: {loc}\n"
                        f"Player action: {act or 'Observe the scene'}\n"
                        + (f"Required characters: {req_names}\n" if req_names else "")
                        + "CRITICAL: Previous JSON response was truncated. Write ONLY 1-2 short sentences "
                        "for narrative_text, set scene_title=null, scene_location=null, scene_mood=null, "
                        "passage_summary=null, dialogue=[], present_character_ids=[], and return a complete valid JSON object. "
                        f"{language_script_directive(context.story_language)}"
                    )
                    retry_max_tokens = 384
                else:
                    retry_max_tokens = max(narrative_max_tokens, 896)
                    compact_retry_prompt = (
                        f"{user_prompt}\n\n"
                        "CRITICAL: Your previous response was truncated before completing the JSON object. "
                        "Write 1 short paragraph (2-3 sentences) for narrative_text, a brief 1-sentence "
                        "passage_summary, and dialogue=[] unless essential, returning a complete valid JSON object. "
                        f"{language_script_directive(context.story_language)}"
                    )
                raw_text, tokens = self._provider_generate(
                    provider,
                    compact_retry_prompt,
                    system_inst,
                    retry_max_tokens,
                )

        is_lang_valid, lang_err = validate_output_language(
            result.narrative_text,
            context.story_language,
        )
        if not is_lang_valid:
            if remaining_retries > 0:
                remaining_retries -= 1
                # Retry once with an explicit corrective instruction before translation fallback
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

        required_chars = [
            c
            for c in context.characters
            if (c.name or "").strip()
            and getattr(c, "scene_presence", "may_be_present") in ("required", "present")
        ]
        missing_char = next(
            (
                c
                for c in required_chars
                if not _character_represented_in_narrative(c, result, context)
            ),
            None,
        )
        missing_name = missing_char.name.strip() if missing_char else None
        if missing_name:
            if remaining_retries <= 0:
                raise AIResponseValidationError(
                    "Narrative continuity correction failed to preserve established character.",
                    details={
                        "missing_character": missing_name,
                        "continuity_error": "Retry budget exhausted before continuity correction.",
                    },
                )
            continuity_budget = narrative_max_tokens
            continuity_prompt = _build_continuity_correction_prompt(
                user_prompt,
                missing_name,
                context.story_language,
                compact=False,
                previous_narrative=result.narrative_text,
            )
            try:
                remaining_retries -= 1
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
                    c_limited = c_meta.get("done_reason") == "length"
                    if not c_limited or remaining_retries <= 0:
                        raise
                    remaining_retries -= 1
                    compact_prompt = _build_continuity_correction_prompt(
                        user_prompt,
                        missing_name,
                        context.story_language,
                        compact=True,
                        previous_narrative=result.narrative_text,
                    )
                    compact_budget = (
                        640
                        if is_local and getattr(provider, "num_ctx", 0) >= 1536
                        else continuity_budget
                    )
                    corrected_raw, corrected_tokens = self._provider_generate(
                        provider,
                        compact_prompt,
                        system_inst,
                        compact_budget,
                    )
                    corrected_result = _parse_narrative_result(
                        corrected_raw,
                        corrected_tokens,
                        provider.model_name,
                    )

                corrected_lang_ok, corrected_lang_err = validate_output_language(
                    corrected_result.narrative_text,
                    context.story_language,
                )
                if not corrected_lang_ok:
                    raise AIResponseValidationError(
                        "Narrative continuity correction did not match requested language.",
                        details={
                            "missing_character": missing_name,
                            "requested_language": context.story_language,
                            "language_error": corrected_lang_err,
                        },
                    )

                if _character_represented_in_narrative(missing_char, corrected_result, context):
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
                    f"Narrative continuity correction failed to preserve established character: {continuity_error}",
                    details={
                        "missing_character": missing_name,
                        "continuity_error": str(continuity_error),
                    },
                ) from continuity_error

        is_opening_brief = (
            context.story_generation_brief is not None
            and context.runtime.turn_number == 0
            and not context.generated_scene_ids
        )
        if not is_opening_brief and context.player_input is not None and remaining_retries > 0:
            is_faithful, fidelity_err = check_action_fidelity(context, result.narrative_text)
            if not is_faithful:
                remaining_retries -= 1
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
                    f_chars_ok = all(
                        _character_represented_in_narrative(c, f_result, context)
                        for c in required_chars
                    )
                    if f_lang_ok and f_chars_ok:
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

        _validate_present_character_ids(context, result)
        return result


def build_deterministic_fallback_narrative(
    context: StoryAIContext,
    reason: Optional[str] = None,
) -> NarrativeGenerationResult:
    """Build a context-aware, localized deterministic narrative when all AI providers fail.

    Preserves character presence, world-state constraints, and player action continuity
    without fabricating AI generation metadata.
    """
    lang = (context.story_language or "English").strip()
    brief = context.story_generation_brief
    scene = context.current_scene
    is_generated = scene is not None and scene.id in set(context.generated_scene_ids)
    location = (
        (scene.location if (scene and is_generated) else None)
        or (brief.setting_name if brief and brief.setting_name else None)
        or (scene.location if scene else None)
        or "Sanctuary"
    )
    mood = (
        (scene.mood if scene and scene.mood else None)
        or (brief.atmosphere if brief and brief.atmosphere else None)
        or context.story_tone
        or "Tense"
    )

    present_chars = [
        c
        for c in context.characters
        if (c.name or "").strip()
        and getattr(c, "scene_presence", "may_be_present") in ("required", "present")
    ]
    present_ids = [c.id for c in present_chars]

    def _localized_char_name(name: str) -> str:
        if lang == "Hindi":
            aliases = _CHARACTER_NAME_ALIASES.get(name.strip().casefold(), ())
            return next((a for a in aliases if any("\u0900" <= ch <= "\u097f" for ch in a)), name)
        if lang == "Japanese":
            aliases = _CHARACTER_NAME_ALIASES.get(name.strip().casefold(), ())
            return next((a for a in aliases if any("\u3040" <= ch <= "\u30ff" for ch in a)), name)
        return name

    char_names_str = ", ".join(_localized_char_name(c.name.strip()) for c in present_chars)
    pi = context.player_input
    action_text = ""
    if pi is not None:
        action_text = (pi.free_text or pi.choice_text or pi.parsed_action or "").strip()

    if lang == "Hindi":
        p1 = f"{location} का वातावरण अभी भी {mood} बना हुआ है।"
        p2 = (
            f"आपने अपनी पिछली कार्रवाई ('{action_text}') के अनुसार सावधानी से आगे कदम बढ़ाया।"
            if action_text
            else "आपने रुककर आसपास की खामोशी और हर संकेत को ध्यान से परखा।"
        )
        p3 = (
            f"{char_names_str} पास ही सतर्क दृष्टि से स्थिति पर नज़र रखे हुए हैं।"
            if char_names_str
            else "आसपास की निस्तब्धता में केवल आपकी अपनी साँसों की हल्की गूँज सुनाई देती है।"
        )
        summary = f"{location} में {action_text or 'स्थिति का अवलोकन'} के साथ कथा आगे बढ़ी।"
    elif lang == "Japanese":
        p1 = f"{location}の空気は依然として{mood}な気配を帯びている。"
        p2 = (
            f"あなたは「{action_text}」という行動を選び、周囲の反応を慎重に見極めた。"
            if action_text
            else "あなたは立ち止まり、静寂の中に潜む微かな変化を注意深く観察した。"
        )
        p3 = (
            f"{char_names_str}はすぐそばで状況を静かに見守っている。"
            if char_names_str
            else "張り詰めた静けさの中で、次の選択の重みだけが確かめられていく。"
        )
        summary = f"{location}で{action_text or '周囲の確認'}が行われた。"
    elif lang == "French":
        p1 = f"À {location}, l'atmosphère demeure empreinte d'une tension {mood.lower()}."
        p2 = (
            f"Vous agissez avec prudence : {action_text}."
            if action_text
            else "Vous prenez un instant pour observer attentivement les lieux."
        )
        p3 = (
            f"{char_names_str} reste à proximité, attentif au moindre changement dans la scène."
            if char_names_str
            else "Le silence alentour laisse chaque détail peser sur la suite des événements."
        )
        summary = f"À {location}, l'action se poursuit : {action_text or 'observation de la scène'}."
    else:
        p1 = f"At {location}, the atmosphere remains {mood.lower()}."
        p2 = (
            f"Following your action ({action_text}), you take stock of the immediate surroundings."
            if action_text
            else "You pause to take in the immediate surroundings and weigh your next move."
        )
        p3 = (
            f"{char_names_str} remains present nearby, watching how the moment unfolds."
            if char_names_str
            else "The stillness holds steady, leaving the next decision firmly in your hands."
        )
        summary = f"At {location}, the scene advances: {action_text or 'careful observation'}."

    narrative_text = f"{p1} {p2} {p3}"
    return NarrativeGenerationResult(
        narrative_text=narrative_text,
        scene_title=None,
        scene_location=location[:100] if location else None,
        scene_mood=mood,
        passage_summary=summary[:300],
        dialogue=[],
        present_character_ids=present_ids,
        model_name="deterministic-engine",
        tokens_used=0,
    )
