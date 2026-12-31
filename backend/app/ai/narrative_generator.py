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
import time
import unicodedata
from typing import Optional

from pydantic import ValidationError

from backend.app.core.timing import logger, pipeline_timer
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
from backend.app.ai.language_guard import (
    deduplicate_narrative_text,
    extract_continuity_anchor,
    is_untranslated_english_prose,
    language_script_directive,
    localize_character_name,
    localize_genre,
    localize_location_name,
    localize_mood,
    localize_season,
    localize_setting_description,
    validate_output_language,
)
from backend.app.ai.narrative_director import check_action_fidelity
from backend.app.ai.prompts.narrative_prompt import (
    SYSTEM_INSTRUCTION,
    build_narrative_user_prompt,
    resolve_ending_outcome,
)
from backend.app.ai.providers import BaseLLMProvider, OllamaProvider, get_default_provider
from backend.app.ai.schemas import (
    CharacterDialogueSnippet,
    NarrativeGenerationResult,
    NarrativePersonalizationReview,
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


def _compute_narrative_max_tokens(provider: BaseLLMProvider, story_language: str) -> tuple[int, bool]:
    """Return (max_tokens, is_local_like) tailored to provider and language script density."""
    is_local = isinstance(provider, OllamaProvider)
    if not is_local and hasattr(provider, "providers"):
        is_local = any(isinstance(p, OllamaProvider) for p in getattr(provider, "providers", []))
    is_hi_ja = (story_language or "").strip().lower() in ("hindi", "japanese")
    if is_local:
        return (480 if is_hi_ja else 384), True
    return (768 if is_hi_ja else 450), False


_CHARACTER_NAME_ALIASES: dict[str, tuple[str, ...]] = {
    "chiyo": ("chiyo", "चियो", "चिओ", "チヨ"),
    "aiko": ("aiko", "ऐको", "आइको", "アイコ"),
    "eleanor": ("eleanor", "एलेनोर", "エレノア"),
    "lucie": ("lucie", "ल्यूसी"),
    "takeo": ("takeo", "ताको", "タケオ"),
    "shiori": ("shiori", "शिओरी", "シオリ"),
    "kaito": ("kaito", "काइतो", "カイト"),
    "minato": ("minato", "मिनातो", "ミナト"),
    "sachi": ("sachi", "साची", "サチ"),
    "jin": ("jin", "जिन", "ジン"),
    "ren": ("ren", "रेन", "レン"),
    "aoi": ("aoi", "आओई", "アオイ"),
    "the stationmaster": ("the stationmaster", "स्टेशनमास्टर", "駅長"),
}


def _preferred_hindi_name(name: str) -> str:
    """Return the preferred Devanagari form for a character name if known."""
    clean = name.strip()
    localized = localize_character_name(clean, "Hindi")
    if localized and localized != clean and any("\u0900" <= ch <= "\u097f" for ch in localized):
        return localized
    aliases = _CHARACTER_NAME_ALIASES.get(clean.casefold(), ())
    for alias in aliases:
        if any("\u0900" <= ch <= "\u097f" for ch in alias):
            return alias
    return clean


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
    for lang in ("Hindi", "Japanese", "French"):
        localized = localize_character_name(clean_name, lang)
        if localized and localized != clean_name:
            if localized not in candidates:
                candidates.append(localized)
            for part in re.split(r"[\s・]+", localized):
                if len(part) >= 2 and part not in candidates:
                    candidates.append(part)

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
            f'{{"narrative_text":"{hindi_alias} ...","scene_title":"...","scene_mood":"...","dialogue":[],"present_character_ids":[]}}'
        )
    if lang == "japanese":
        aliases = _CHARACTER_NAME_ALIASES.get(missing_name.casefold(), ())
        ja_alias = next(
            (a for a in aliases if any("\u3040" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff" for ch in a)),
            missing_name,
        )
        ja_display = f"{missing_name}（{ja_alias}）" if ja_alias != missing_name else missing_name
        ja_draft = (
            f"\n\n前回の草稿（出来事・世界状態・プレイヤーの行動を保持し、「{ja_alias}」を自然に含めてください）:\n{draft_excerpt}"
            if draft_excerpt
            else ""
        )
        if compact:
            return (
                f"{ja_draft.strip() or user_prompt}\n\n"
                f"簡潔な修正（必須）: 日本語で1〜2文だけ書き、最初の文に「{ja_alias}」の名前を必ず含め、"
                f'完全で有効なJSONのみを返してください: {{"narrative_text":"{ja_alias}...","scene_title":"...","scene_mood":"...","dialogue":[],"present_character_ids":[]}}'
            )
        return (
            f"{user_prompt}{ja_draft}\n\n"
            f"継続性修正（必須）: 前回の応答で登場人物「{ja_display}」が抜けていました。"
            f"narrative_textの最初の文に「{ja_alias}」の名前を必ず明記し（翻訳・置換しないこと）、"
            f"草稿の出来事と確立された世界状態を保ったまま、日本語で有効なJSONのみを返してください: "
            f'{{"narrative_text":"{ja_alias}...","scene_title":"...","scene_mood":"...","dialogue":[],"present_character_ids":[]}}'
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


_TITLE_STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "of", "in", "on", "at", "to", "for",
    "from", "with", "by", "is", "was", "were", "are", "be", "been", "never",
    "always", "that", "this", "it", "my", "our", "your", "his", "her", "their",
    "story", "tale", "chronicle",
}


def _extract_title_concept_tokens(title: str) -> list[str]:
    """Return meaningful lowercase content tokens from an arbitrary story title."""
    tokens = re.findall(r"[a-zA-Z0-9\u0900-\u097f\u3040-\u30ff\u4e00-\u9fff\u00c0-\u024f]+", (title or "").lower())
    return [t for t in tokens if len(t) >= 3 and t not in _TITLE_STOPWORDS]


def _is_narrative_substantive(result: NarrativeGenerationResult) -> bool:
    """Reject ultra-short or fragmentary 1-2 word stubs before accepting them."""
    text = (result.narrative_text or "").strip()
    if len(text) < 12:
        return False
    # Japanese/CJK text does not use ASCII spaces between words
    if any("\u3040" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff" for ch in text):
        return len(text) >= 12
    words = [w for w in text.split() if w]
    return len(words) >= 3 and len(text) >= 16


def _is_narrative_title_relevant(context: StoryAIContext, result: NarrativeGenerationResult) -> bool:
    """Return True when generated narrative engages with the title/premise concept.

    Avoids false rejections on non-Latin-script translations of English titles by
    checking English/French outputs directly for concept token/stem overlap while
    relying on the semantic reviewer for cross-script openings.
    """
    lang = (context.story_language or "English").strip()
    if lang in ("Hindi", "Japanese"):
        return True
    tokens = _extract_title_concept_tokens(context.story_title)
    if not tokens:
        return True
    haystack = f"{result.narrative_text or ''} {result.passage_summary or ''}".lower()
    for tok in tokens:
        if tok in haystack:
            return True
        if len(tok) >= 5 and tok[:5] in haystack:
            return True
    return False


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
        "कार्य: केवल प्राकृतिक देवनागरी हिंदी में 2-4 स्पष्ट, रोचक वाक्य लिखें जो शीर्षक की मुख्य घटना और पात्रों के इरादों को आगे बढ़ाएँ। "
        "स्थापित दृश्य विवरण, वस्तुओं के स्थान, पात्रों की उपस्थिति और विश्व स्थिति का सख्ती से पालन करें; "
        "अस्पष्ट काव्यात्मक भराव या अंग्रेज़ी शब्दों से बचें, और अनुपस्थित पात्र या निर्जीव वस्तु को संवाद न दें। "
        "सिर्फ JSON लौटाएं: "
        '{"narrative_text":"...","scene_title":"...","scene_mood":"...","dialogue":[]}'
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
        is_local: bool = False,
    ) -> NarrativeGenerationResult:
        """Semantically review a new story opening and allow one corrective generation."""
        brief = context.story_generation_brief
        if brief is None:
            return narrative

        requirements = ["title", "genre", "setting", "atmosphere", "language"]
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
                "Assess whether this opening actually turns the selected title and requirements into its "
                "conflict, events, and atmosphere. A title or place-name mention alone does not count. "
                "A requirement is satisfied only when it materially shapes what happens. "
                f"Required dimensions: {json.dumps(requirements)}\n"
                f"Title (central story concept): {context.story_title}\n"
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
                128 if is_local else 192,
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

        try:
            first_review = review(narrative)
        except (AIEmptyResponseError, AIResponseValidationError, AIProviderError, AITimeoutError) as exc:
            logger.warning(
                "Opening personalization review skipped due to reviewer error: %s",
                exc,
            )
            return narrative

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
        try:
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
        except (AIEmptyResponseError, AIResponseValidationError, AIProviderError, AITimeoutError) as exc:
            logger.warning(
                "Opening personalization correction failed (%s); keeping initial AI narrative.",
                exc,
            )
            return narrative

        if is_local:
            return corrected

        try:
            final_review = review(corrected)
        except (AIEmptyResponseError, AIResponseValidationError, AIProviderError, AITimeoutError) as exc:
            logger.warning(
                "Final opening personalization review skipped due to reviewer error: %s",
                exc,
            )
            return corrected

        if not final_review.adequate or final_review.missing_dimensions:
            logger.warning(
                "Corrected opening still flagged by personalization review (missing=%s); keeping AI narrative.",
                final_review.missing_dimensions,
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

        # 1. Assemble prompt and resolve provider/budget
        gen_start = time.perf_counter()
        provider = self.provider
        narrative_max_tokens, is_local = _compute_narrative_max_tokens(
            provider,
            context.story_language,
        )
        system_inst = system_instruction_override or SYSTEM_INSTRUCTION
        if is_local and not system_instruction_override:
            system_inst = (
                "You are the interactive narrator for Yūgen Mayoiga. Write engaging, emotionally resonant prose "
                "that builds the central plot, character motives, and conflict directly from the entered story title, "
                "premise, narrative plan, genre, setting, language, world-state constraints, and player agency. "
                "Include natural character dialogue and reactions when present characters interact—never repeat prior "
                "sentences or write vague filler. In ending scenes, resolve the conflict and reveal any central mystery.\n\n"
                "Respond ONLY with a valid JSON object:\n"
                '{"narrative_text":"engaging, story-advancing prose matching the requested length","scene_title":"brief title or null","scene_location":"short place name or null","scene_mood":"mood tag or null","passage_summary":"1 concise sentence synopsis or null","dialogue":[{"character_name":"...","dialogue":"..."}],"present_character_ids":[]}\n'
                "Use ONLY exact integer character IDs from Characters in present_character_ids (never sequential 1, 2), or [].\n"
                "Return ONLY the JSON. No markdown, no extra text."
            )
        user_prompt = build_narrative_user_prompt(context)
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
                required_names_hint = [_hindi_display_name(ch.name.strip()) for ch in required_present_chars]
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
                ja_names = []
                for ch in required_present_chars:
                    cname = ch.name.strip()
                    aliases = _CHARACTER_NAME_ALIASES.get(cname.casefold(), ())
                    ja_alias = next(
                        (a for a in aliases if any("\u3040" <= c <= "\u30ff" or "\u4e00" <= c <= "\u9fff" for c in a)),
                        None,
                    )
                    ja_names.append(f"{cname} ({ja_alias})" if ja_alias else cname)
                user_prompt = (
                    f"{user_prompt}\n\n"
                    f"必須キャラクター継続: narrative_textの最初の文に {', '.join(ja_names)} の名前を明記してください。"
                )
            else:
                en_names = ", ".join(ch.name.strip() for ch in required_present_chars)
                user_prompt = (
                    f"{user_prompt}\n\n"
                    f"REQUIRED CHARACTER CONTINUITY: Explicitly name {en_names} in narrative_text."
                )
        if is_local:
            length_key = (context.story_length or "medium").strip().lower()
            is_end = bool(context.current_scene and context.current_scene.is_ending)
            if is_end:
                scope_hint = "4-5 clear sentences delivering a complete, conclusive resolution, mystery explanation if applicable, and character fates"
            elif length_key == "long":
                scope_hint = "3-5 clear, engaging sentences developing discoveries, character motives, and stakes"
            elif length_key == "short":
                scope_hint = "2-4 focused, plot-advancing sentences"
            else:
                scope_hint = "3-4 clear, engaging, plot-advancing sentences"
            user_prompt = (
                f"{user_prompt}\n\n"
                f"LOCAL QUALITY BUDGET: Write {scope_hint} in narrative_text, "
                "1 concise sentence for passage_summary, and include 1 natural line of "
                "dialogue when an established present character speaks. Avoid vague filler and keep the JSON valid. "
                "Explicitly name every character whose Scene Presence is 'required' or 'present' "
                "in narrative_text or dialogue."
            )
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
            eval_count = p_meta.get("eval_count")
            return (
                p_meta.get("done_reason") == "length"
                or (isinstance(eval_count, int) and eval_count >= narrative_max_tokens)
                or (stripped.startswith("{") and not stripped.endswith("}"))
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
                        f"Title (central plot): {context.story_title}\n"
                        + (
                            f"Premise: {context.story_generation_brief.premise}\n"
                            if context.story_generation_brief and context.story_generation_brief.premise
                            else ""
                        )
                        + f"Location: {loc}\n"
                        + f"Player action: {act or 'Observe the scene'}\n"
                        + (f"Required characters: {req_names}\n" if req_names else "")
                        + "CRITICAL: Previous JSON response was truncated. Write 2 clear sentences advancing "
                        "the title's central plot, set scene_title=null, scene_location=null, scene_mood=null, "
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
                    c_stripped = (corrected_raw or "").strip()
                    c_limited = (
                        c_meta.get("done_reason") == "length"
                        or (c_stripped.startswith("{") and not c_stripped.endswith("}"))
                    )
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
            and not (is_local and (time.perf_counter() - gen_start) > 45.0)
        ):
            result = self._review_opening_personalization(
                context,
                result,
                provider,
                system_inst,
                narrative_max_tokens,
                is_local=is_local,
            )

        if not _is_narrative_substantive(result):
            if remaining_retries > 0:
                remaining_retries -= 1
                quality_prompt = (
                    f"{user_prompt}\n\n"
                    "QUALITY CORRECTION: Your previous narrative_text was too brief or fragmentary. "
                    "Write 2-4 clear, engaging sentences showing concrete events, character reactions, "
                    f"and cause-and-effect progression for '{context.story_title}'. "
                    f"{language_script_directive(context.story_language)}"
                )
                try:
                    q_raw, q_tokens = self._provider_generate(
                        provider,
                        quality_prompt,
                        system_inst,
                        narrative_max_tokens,
                    )
                    q_result = _parse_narrative_result(q_raw, q_tokens, provider.model_name)
                    if _is_narrative_substantive(q_result):
                        result = q_result
                except (AIEmptyResponseError, AIProviderError, AITimeoutError, AIResponseValidationError, AINarrativeError):
                    pass
            if not _is_narrative_substantive(result):
                raise AIResponseValidationError(
                    "Generated narrative was too brief or fragmentary to be readable.",
                    details={"narrative_text": result.narrative_text},
                )

        if (
            context.story_generation_brief is not None
            and not _is_narrative_title_relevant(context, result)
            and remaining_retries > 0
            and not (is_local and (time.perf_counter() - gen_start) > 45.0)
        ):
            remaining_retries -= 1
            title_retry_prompt = (
                f"{user_prompt}\n\n"
                f"CORRECTION REQUIRED: Your previous passage drifted away from the story's entered title "
                f"'{context.story_title}'. Rewrite narrative_text so the concrete events, discoveries, and "
                f"character actions directly advance the central conflict/mystery of '{context.story_title}' "
                f"rather than a generic setting description. {language_script_directive(context.story_language)}"
            )
            try:
                tr_raw, tr_tokens = self._provider_generate(
                    provider,
                    title_retry_prompt,
                    system_inst,
                    narrative_max_tokens,
                )
                tr_result = _parse_narrative_result(tr_raw, tr_tokens, provider.model_name)
                tr_lang_ok, _ = validate_output_language(tr_result.narrative_text, context.story_language)
                tr_chars_ok = all(
                    _character_represented_in_narrative(c, tr_result, context)
                    for c in required_chars
                )
                if tr_lang_ok and tr_chars_ok and _is_narrative_title_relevant(context, tr_result):
                    result = tr_result
            except (AIEmptyResponseError, AIProviderError, AITimeoutError, AIResponseValidationError, AINarrativeError):
                pass

        try:
            _validate_present_character_ids(context, result)
        except AIResponseValidationError:
            if not is_local or remaining_retries <= 0:
                raise
            remaining_retries -= 1
            valid_char_list = ", ".join(
                f"{c.id} ({c.name})" for c in context.characters
            ) or "none (use [])"
            id_prompt = (
                f"{user_prompt}\n\nCORRECTION REQUIRED: present_character_ids contained invalid or "
                f"non-existent character ID(s) {result.present_character_ids}. "
                f"Set present_character_ids ONLY to integer IDs from [{valid_char_list}], or [] if none. "
                "Do NOT invent sequential IDs like 1 or 2. "
                f"{language_script_directive(context.story_language)}"
            )
            id_raw, id_tokens = self._provider_generate(
                provider,
                id_prompt,
                system_inst,
                narrative_max_tokens,
            )
            id_result = _parse_narrative_result(id_raw, id_tokens, provider.model_name)
            id_lang_ok, _ = validate_output_language(id_result.narrative_text, context.story_language)
            if not id_lang_ok:
                raise AIResponseValidationError(
                    "Corrected narrative for character IDs did not match requested language.",
                    details={"requested_language": context.story_language},
                )
            _validate_present_character_ids(context, id_result)
            result = id_result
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
        prior_texts = [
            t
            for t in (
                context.current_scene.content if context.current_scene else None,
                context.previous_scene.content if context.previous_scene else None,
            )
            if t
        ]
        deduped = deduplicate_narrative_text(result.narrative_text, prior_texts)
        if deduped != result.narrative_text:
            result = result.model_copy(update={"narrative_text": deduped})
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
    scene_loc = (scene.location or "").strip() if scene else ""
    if scene_loc and (is_generated or scene_loc != "The Secluded Sanctuary"):
        location = scene_loc
    else:
        location = (brief.setting_name if brief and brief.setting_name else None) or scene_loc or "Sanctuary"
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
        return localize_character_name(name, lang)

    def _join_names(names: list[str]) -> str:
        if not names:
            return ""
        if len(names) == 1:
            return names[0]
        if lang == "Hindi":
            return " और ".join([", ".join(names[:-1]), names[-1]]) if len(names) > 2 else f"{names[0]} और {names[1]}"
        if lang == "Japanese":
            return "と".join(names)
        if lang == "French":
            return f"{', '.join(names[:-1])} et {names[-1]}" if len(names) > 2 else f"{names[0]} et {names[1]}"
        return f"{', '.join(names[:-1])}, and {names[-1]}" if len(names) > 2 else f"{names[0]} and {names[1]}"

    location = localize_location_name(location, lang)
    localized_names = [_localized_char_name(c.name.strip()) for c in present_chars]
    char_names_str = _join_names(localized_names)
    is_plural_chars = len(localized_names) > 1
    pi = context.player_input
    action_text = ""
    if pi is not None:
        action_text = (pi.free_text or pi.choice_text or pi.parsed_action or "").strip()

    title = (context.story_title or "").strip()
    genre = localize_genre(context.story_genre or "", lang)
    season = localize_season(context.story_season or "", lang)
    mood = localize_mood(mood, lang)
    raw_premise = (
        (brief.premise if brief and brief.premise else None)
        or (context.story_theme or "")
    ).strip()
    setting_desc = localize_setting_description(
        brief.setting_name if brief else location,
        brief.setting_description if brief else "",
        lang,
    )
    if lang != "English" and is_untranslated_english_prose(raw_premise):
        raw_premise = ""
    context_clause = raw_premise or setting_desc
    prev_scene = context.previous_scene
    is_transition = prev_scene is not None and (scene is None or prev_scene.id != scene.id)
    is_opening = context.runtime.turn_number == 0 and not is_transition
    prev_loc = localize_location_name(prev_scene.location, lang) if is_transition and prev_scene else ""

    raw_prior_text = ""
    if not is_opening:
        if is_transition and prev_scene and prev_scene.content:
            raw_prior_text = prev_scene.content
        elif scene and scene.content:
            raw_prior_text = scene.content
        elif context.established_narrative:
            raw_prior_text = context.established_narrative[-1].summary
    prior_anchor = extract_continuity_anchor(raw_prior_text) if raw_prior_text else ""
    if lang != "English" and is_untranslated_english_prose(prior_anchor):
        prior_anchor = ""

    is_ending_scene = bool(scene and scene.is_ending)
    has_unresolved_question = bool(prior_anchor and "?" in prior_anchor)
    scene_scaffold = ""
    if scene and scene.content and not is_generated:
        candidate = scene.content.strip()
        if (
            len(candidate) >= 50
            and (lang == "English" or not is_untranslated_english_prose(candidate))
        ):
            scene_scaffold = candidate

    plan = brief.narrative_plan if brief else None
    ending_outcome = resolve_ending_outcome(context) if is_ending_scene else "discover"
    ending_detail = ""
    if is_ending_scene and scene and scene.content:
        candidate_detail = extract_continuity_anchor(scene.content, max_chars=260)
        if (
            len(candidate_detail) >= 25
            and (lang == "English" or not is_untranslated_english_prose(candidate_detail))
        ):
            ending_detail = candidate_detail
    if is_ending_scene and plan is not None:
        if ending_outcome == "hide":
            fates = plan.character_fates if (lang == "English" or not is_untranslated_english_prose(plan.character_fates or "")) else ""
            if lang == "Hindi":
                hidden_line = f"आपने '{title}' का सत्य सदा के लिए सुरक्षित और गुप्त रखने का निर्णय लिया; साक्ष्य बंद कर दिए जाते हैं।"
            elif lang == "Japanese":
                hidden_line = f"あなたは『{title}』の真相を公にせず、証拠を封印して守る道を選んだ。"
            elif lang == "French":
                hidden_line = f"Vous choisissez de sceller les preuves et de garder le secret de « {title} » enfoui."
            else:
                hidden_line = f"You seal the remaining evidence so the truth behind '{title}' stays hidden—protecting those involved at the cost of silence."
            ending_detail = f"{hidden_line} {fates}".strip()
        elif ending_outcome == "unfinished":
            q = (
                plan.mystery_truth.central_question
                if plan.mystery_truth and (lang == "English" or not is_untranslated_english_prose(plan.mystery_truth.central_question))
                else ""
            )
            if lang == "Hindi":
                open_line = f"आप अधूरे सुरागों के साथ {location} से निकलते हैं; यह प्रश्न बना रहता है: {q}" if q else f"आप अधूरे सुरागों के साथ {location} से लौट जाते हैं, और पूरा उत्तर अनसुलझा रह जाता है।"
            elif lang == "Japanese":
                open_line = f"あなたは未解決の手がかりを残したまま{location}を後にする。問いは今も残る——{q}" if q else f"あなたは答えをすべて掴みきれないまま{location}を後にし、余韻と謎が残された。"
            elif lang == "French":
                open_line = f"Vous quittez {location} avec des réponses incomplètes ; une question demeure : {q}" if q else f"Vous quittez {location} sans lever tout le voile, laissant l'énigme ouverte."
            else:
                open_line = (
                    f"You walk away from {location} before the full answer is uncovered, leaving an unresolved question hanging in the air: {q}"
                    if q
                    else f"You depart {location} with only partial answers, leaving the final thread deliberately unresolved."
                )
            ending_detail = open_line.strip()
        elif plan.mystery_truth is not None:
            mt_rev = f"{plan.mystery_truth.final_revelation} {plan.mystery_truth.resolution_consequences}".strip()
            if (lang == "English" or not is_untranslated_english_prose(mt_rev)) and plan.mystery_truth.final_revelation not in ending_detail:
                ending_detail = mt_rev
        elif not ending_detail:
            plan_rev = f"{plan.resolution_goal} {plan.character_fates}".strip()
            if lang == "English" or not is_untranslated_english_prose(plan_rev):
                ending_detail = plan_rev

    dialogue_snippets: list[CharacterDialogueSnippet] = []
    if present_chars and not is_ending_scene:
        speaker_char = present_chars[0]
        speaker_goal = ""
        if getattr(speaker_char, "goals", None) and lang == "English":
            speaker_goal = str(speaker_char.goals[0]).strip()
        if lang == "Hindi":
            line = (
                f"'{title}' से जुड़ा यह संकेत साफ़ बताता है कि यहाँ कुछ छिपाया गया है—हमें सावधानी से सच तक पहुँचना होगा।"
                if title
                else "हमें इस सुराग की सावधानी से जाँच करनी होगी।"
            )
        elif lang == "Japanese":
            line = (
                f"『{title}』の手がかりがここにある。慎重に先を確かめよう。"
                if title
                else "この手がかりの意味を慎重に確かめなければならない。"
            )
        elif lang == "French":
            line = (
                f"Cet indice lié à « {title} » change la donne ; avançons prudemment."
                if title
                else "Nous devons examiner cet indice avec prudence."
            )
        else:
            if speaker_goal:
                line = (
                    f"Look closely—this ties into {title}. I still have to {speaker_goal.lower()}, "
                    "so let's see what this reveals before anyone else hides it."
                    if title
                    else f"Wait—we need to follow this lead carefully if I am going to {speaker_goal.lower()}."
                )
            else:
                line = (
                    f"Look closely—this clue ties directly into {title}. We need to see where it leads."
                    if title
                    else "Look closely at what we just uncovered—we need to follow this lead."
                )
        dialogue_snippets.append(
            CharacterDialogueSnippet(
                character_name=speaker_char.name.strip(),
                dialogue=line,
            )
        )

    if lang == "Hindi":
        if is_ending_scene:
            p1 = f"{location} में '{title}' की कहानी अपने निर्णायक अंत तक पहुँचती है।" if title else f"{location} में कहानी अपने निर्णायक अंत तक पहुँचती है।"
            p2 = (
                ending_detail
                or (
                    f"आपके अंतिम निर्णय ('{action_text}') ने इस स्थिति की दिशा सदा के लिए तय कर दी।"
                    if action_text and not is_untranslated_english_prose(action_text)
                    else "आपके अंतिम निर्णय का परिणाम स्पष्ट रूप से सामने आ चुका है।"
                )
            )
            p3 = f"{char_names_str} इस समापन के साक्षी बने रहते हैं।" if char_names_str else ""
            summary = f"{location}: कहानी का समापन ({action_text or 'अंतिम निर्णय'})।"
        elif scene_scaffold and (is_opening or is_transition):
            if is_opening and title and title not in scene_scaffold:
                title_prefix = f"'{title}' ({genre}, {season}) की शुरुआत {location} से होती है।" if genre and season else f"{location} से '{title}' की कथा आरंभ होती है।"
                premise_part = f" {raw_premise}" if raw_premise and raw_premise not in scene_scaffold else ""
                p1 = f"{title_prefix}{premise_part} {scene_scaffold}".strip()
            elif is_transition and prev_loc and prev_loc not in scene_scaffold:
                p1 = f"{prev_loc} से निकलकर आप {location} पहुँचते हैं। {scene_scaffold}"
            else:
                p1 = scene_scaffold
            p2 = (
                f"आपने '{action_text}' के अनुसार तुरंत अगले सुराग की जाँच शुरू की।"
                if action_text and not is_untranslated_english_prose(action_text)
                else ""
            )
            p3 = ""
            summary = f"{location}: {action_text or title or 'कथा आगे बढ़ी'}।"
        else:
            hi_beats = [
                b for b in (
                    *(plan.major_developments if plan and plan.major_developments else []),
                    *(plan.important_discoveries if plan and plan.important_discoveries else []),
                )
                if b and not is_untranslated_english_prose(b)
            ]
            hi_beat = hi_beats[(context.runtime.turn_number + (scene.scene_number if scene else 0)) % len(hi_beats)] if hi_beats else ""
            if is_opening:
                title_prefix = f"'{title}' ({genre}, {season}) की शुरुआत {location} से होती है।" if title and genre and season else f"{location} से कथा आरंभ होती है।"
                hi_conflict = plan.main_conflict if plan and plan.main_conflict and not is_untranslated_english_prose(plan.main_conflict) else ""
                p1 = f"{title_prefix} {context_clause} {hi_conflict}".strip()
            elif is_transition:
                p1 = (
                    f"{prev_loc} से निकलकर आप {location} पहुँचते हैं। {hi_beat}".strip()
                    if hi_beat
                    else (
                        f"{prev_loc} से निकलकर आप {location} पहुँचते हैं, जहाँ '{title}' का अगला सुराग आपका इंतजार कर रहा है।"
                        if title
                        else f"{prev_loc} से आगे बढ़कर आप {location} में प्रवेश करते हैं।"
                    )
                )
            elif has_unresolved_question:
                p1 = (
                    f"{location} में '{title}' से जुड़े अनुत्तरित प्रश्न का उत्तर खोजने के लिए आप आगे बढ़ते हैं।"
                    if title
                    else f"{location} में पिछले अनुत्तरित प्रश्न का उत्तर खोजने के लिए आप आगे बढ़ते हैं।"
                )
            else:
                p1 = (
                    hi_beat
                    or (
                        f"{location} में '{title}' का एक नया और निर्णायक पहलू सामने आता है।"
                        if title
                        else f"{location} में जांच एक निर्णायक मोड़ पर पहुँचती है।"
                    )
                )
            p2 = (
                f"आपने '{action_text}' का रास्ता चुनकर स्थिति को परखा।"
                if action_text and not is_untranslated_english_prose(action_text)
                else "आप आसपास के संकेतों को मिलाकर अगले कदम की तैयारी करते हैं।"
            )
            p3 = (
                f"{char_names_str} पास ही रहकर अगले कदम पर ध्यान केंद्रित करते हैं।"
                if char_names_str
                else ""
            )
            summary = f"{location}: {action_text or 'स्थिति का अवलोकन'} के साथ कथा आगे बढ़ी।"
    elif lang == "Japanese":
        if is_ending_scene:
            p1 = f"{location}にて『{title}』の物語は明確な結末を迎えた。" if title else f"{location}にて物語は明確な結末を迎えた。"
            p2 = (
                ending_detail
                or (
                    f"あなたの最後の選択（「{action_text}」）が、この出来事の行方を決定づけた。"
                    if action_text and not is_untranslated_english_prose(action_text)
                    else "これまでの選択の積み重ねが、静かな幕引きをもたらした。"
                )
            )
            p3 = f"{char_names_str}もその結末を見届けている。" if char_names_str else ""
            summary = f"{location}で物語が完結した。"
        elif scene_scaffold and (is_opening or is_transition):
            if is_opening and title and title not in scene_scaffold:
                title_prefix = f"『{title}』（{genre}・{season}）は{location}から始まる。" if genre and season else f"{location}から『{title}』の物語が始まる。"
                premise_part = f" {raw_premise}" if raw_premise and raw_premise not in scene_scaffold else ""
                p1 = f"{title_prefix}{premise_part} {scene_scaffold}".strip()
            elif is_transition and prev_loc and prev_loc not in scene_scaffold:
                p1 = f"{prev_loc}を離れ、{location}へ進んだ。{scene_scaffold}"
            else:
                p1 = scene_scaffold
            p2 = (
                f"あなたは「{action_text}」を選び、次の手がかりを確かめた。"
                if action_text and not is_untranslated_english_prose(action_text)
                else ""
            )
            p3 = ""
            summary = f"{location}で{action_text or title or '物語が進展'}。"
        else:
            ja_beats = [
                b for b in (
                    *(plan.major_developments if plan and plan.major_developments else []),
                    *(plan.important_discoveries if plan and plan.important_discoveries else []),
                )
                if b and not is_untranslated_english_prose(b)
            ]
            ja_beat = ja_beats[(context.runtime.turn_number + (scene.scene_number if scene else 0)) % len(ja_beats)] if ja_beats else ""
            if is_opening:
                title_prefix = f"『{title}』（{genre}・{season}）は{location}から始まる。" if title and genre and season else f"{location}から物語が始まる。"
                ja_conflict = plan.main_conflict if plan and plan.main_conflict and not is_untranslated_english_prose(plan.main_conflict) else ""
                p1 = f"{title_prefix} {context_clause} {ja_conflict}".strip()
            elif is_transition:
                p1 = (
                    f"{prev_loc}を離れ、{location}へ進んだ。{ja_beat}".strip()
                    if ja_beat
                    else (f"{prev_loc}を離れ、あなたは{location}で『{title}』の新たな手がかりに向き合う。" if title else f"{prev_loc}を離れ、あなたは{location}へ足を踏み入れた。")
                )
            elif has_unresolved_question:
                p1 = f"{location}では先の問いかけに応える新たな事実が浮かび上がる。"
            else:
                p1 = ja_beat or f"{location}の調査が進み、隠されていた事情が少しずつ形を取り始める。"
            p2 = (
                f"あなたは「{action_text}」という行動を選び、周囲の変化を確かめた。"
                if action_text and not is_untranslated_english_prose(action_text)
                else "あなたは周囲の痕跡を丁寧に調べ、次の一手を見極めた。"
            )
            p3 = f"{char_names_str}もすぐそばで状況を見守っている。" if char_names_str else ""
            summary = f"{location}で{action_text or '周囲の確認'}が行われた。"
    elif lang == "French":
        if is_ending_scene:
            p1 = f"À {location}, le récit de « {title} » atteint sa conclusion." if title else f"À {location}, le récit atteint sa conclusion."
            p2 = (
                ending_detail
                or (
                    f"Votre décision finale ({action_text}) scelle le sort de cette histoire."
                    if action_text and not is_untranslated_english_prose(action_text)
                    else "L'ensemble de vos choix trouve ici son dénouement définitif."
                )
            )
            p3 = f"{char_names_str} assiste à cet aboutissement." if char_names_str else ""
            summary = f"{location} : dénouement du récit."
        elif scene_scaffold and (is_opening or is_transition):
            if is_opening and title and title not in scene_scaffold:
                title_prefix = f"Dans « {title} » ({genre}, {season}), l'action s'ouvre à {location}." if genre and season else f"L'action de « {title} » s'ouvre à {location}."
                premise_part = f" {raw_premise}" if raw_premise and raw_premise not in scene_scaffold else ""
                p1 = f"{title_prefix}{premise_part} {scene_scaffold}".strip()
            elif is_transition and prev_loc and prev_loc not in scene_scaffold:
                p1 = f"Quittant {prev_loc}, vous atteignez {location}. {scene_scaffold}"
            else:
                p1 = scene_scaffold
            p2 = (
                f"Votre décision ({action_text}) oriente aussitôt l'enquête."
                if action_text and not is_untranslated_english_prose(action_text)
                else ""
            )
            p3 = ""
            summary = f"{location} : {action_text or title or 'progression'}."
        else:
            fr_beats = [
                b for b in (
                    *(plan.major_developments if plan and plan.major_developments else []),
                    *(plan.important_discoveries if plan and plan.important_discoveries else []),
                )
                if b and not is_untranslated_english_prose(b)
            ]
            fr_beat = fr_beats[(context.runtime.turn_number + (scene.scene_number if scene else 0)) % len(fr_beats)] if fr_beats else ""
            if is_opening:
                title_prefix = f"Dans « {title} » ({genre}, {season}), l'action s'ouvre à {location}." if title and genre and season else f"L'action s'ouvre à {location}."
                fr_conflict = plan.main_conflict if plan and plan.main_conflict and not is_untranslated_english_prose(plan.main_conflict) else ""
                p1 = f"{title_prefix} {context_clause} {fr_conflict}".strip()
            elif is_transition:
                p1 = (
                    f"Quittant {prev_loc}, vous atteignez {location}. {fr_beat}".strip()
                    if fr_beat
                    else (f"Quittant {prev_loc}, vous atteignez {location} où l'énigme de « {title} » prend une tournure décisive." if title else f"Quittant {prev_loc}, vous entrez dans {location}.")
                )
            elif has_unresolved_question:
                p1 = f"À {location}, la question restée en suspens trouve un premier élément de réponse."
            else:
                p1 = fr_beat or f"À {location}, l'enquête progresse vers un nouvel élément concret."
            p2 = (
                f"Vous agissez avec précision : {action_text}."
                if action_text and not is_untranslated_english_prose(action_text)
                else "Vous examinez attentivement les indices présents sur place."
            )
            p3 = f"{char_names_str} suit chaque découverte avec attention." if char_names_str else ""
            summary = f"{location} : {action_text or 'observation de la scène'}."
    else:
        verb_watch = "watch" if is_plural_chars else "watches"
        verb_wait = "witness" if is_plural_chars else "witnesses"
        if is_ending_scene:
            p1 = f"At {location}, {title} reaches its conclusion." if title else f"At {location}, the story reaches its conclusion."
            p2 = (
                ending_detail
                or (
                    f"Your final decision ({action_text}) settles the conflict and seals the outcome."
                    if action_text
                    else "The consequences of your choices settle into a clear and final outcome."
                )
            )
            p3 = (
                f"{char_names_str} {verb_wait} how the story closes."
                if char_names_str
                else ""
            )
            summary = f"{location}: {action_text or 'final resolution'}."
        elif scene_scaffold and (is_opening or is_transition):
            if is_opening and title and title not in scene_scaffold:
                title_prefix = f"In {title} ({genre}, {season}), the mystery begins at {location}." if genre and season else f"At {location}, {title} begins."
                premise_part = f" {raw_premise}" if raw_premise and raw_premise not in scene_scaffold else ""
                p1 = f"{title_prefix}{premise_part} {scene_scaffold}".strip()
            elif is_transition and prev_loc and prev_loc not in scene_scaffold:
                p1 = f"Leaving {prev_loc} behind, you arrive at {location}. {scene_scaffold}"
            else:
                p1 = scene_scaffold
            p2 = (
                f"Acting on your choice ({action_text}), you press deeper into the investigation."
                if action_text
                else ""
            )
            p3 = ""
            summary = f"{location}: {action_text or title or 'scene progression'}."
        else:
            if is_opening:
                title_prefix = f"In {title} ({genre}, {season}), the story begins at {location}." if title and genre and season else f"At {location}, the story begins."
                conflict_hook = f" {plan.main_conflict}" if plan and plan.main_conflict and plan.main_conflict not in (context_clause or "") else ""
                p1 = f"{title_prefix} {context_clause}{conflict_hook}".strip()
            elif is_transition:
                plan_beats = [
                    *(plan.major_developments if plan and plan.major_developments else []),
                    *(plan.important_discoveries if plan and plan.important_discoveries else []),
                ]
                beat_idx = (context.runtime.turn_number + (scene.scene_number if scene else 0)) % len(plan_beats) if plan_beats else 0
                beat_line = f" {plan_beats[beat_idx]}" if plan_beats else ""
                p1 = (
                    f"Leaving {prev_loc} behind, you arrive at {location} in '{title}'.{beat_line}"
                    if title
                    else f"Leaving {prev_loc} behind, you arrive at {location}.{beat_line}"
                )
            elif has_unresolved_question:
                clue_rev = (
                    plan.mystery_truth.clue_revelations[context.runtime.turn_number % len(plan.mystery_truth.clue_revelations)]
                    if plan and plan.mystery_truth and plan.mystery_truth.clue_revelations
                    else ""
                )
                p1 = (
                    clue_rev
                    or (
                        f"Inside {location}, the unanswered question behind '{title}' drives your next discovery."
                        if title
                        else f"Inside {location}, the unanswered question drives your next discovery."
                    )
                )
            else:
                plan_beats = [
                    *(plan.important_discoveries if plan and plan.important_discoveries else []),
                    *(plan.major_developments if plan and plan.major_developments else []),
                ]
                beat_idx = context.runtime.turn_number % len(plan_beats) if plan_beats else 0
                p1 = (
                    plan_beats[beat_idx]
                    if plan_beats
                    else (
                        f"Inside {location}, '{title}' takes a concrete turn as new evidence comes into view."
                        if title
                        else f"Inside {location}, new evidence shifts the investigation forward."
                    )
                )
            p2 = (
                f"Following your action ({action_text}), you uncover a fresh detail that reshapes what you know."
                if action_text
                else "You examine the clues before you, piecing together what happened here."
            )
            p3 = (
                f"{char_names_str} {verb_watch} closely as the truth begins to surface."
                if char_names_str
                else ""
            )
            summary = f"{location}: {action_text or 'active investigation'}."

    prior_texts = [
        t
        for t in (
            prev_scene.content if prev_scene else None,
        )
        if t
    ]
    joined = " ".join(part for part in (p1, p2, p3) if part).strip()
    narrative_text = deduplicate_narrative_text(joined, prior_texts)
    return NarrativeGenerationResult(
        narrative_text=narrative_text,
        scene_title=None,
        scene_location=location[:100] if location else None,
        scene_mood=mood,
        passage_summary=summary[:300],
        dialogue=dialogue_snippets,
        present_character_ids=present_ids,
        model_name="deterministic-engine",
        tokens_used=0,
    )
