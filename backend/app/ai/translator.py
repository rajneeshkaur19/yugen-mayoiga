"""Translation Service for Yūgen Mayoiga using Ollama (translategemma:4b).

Provides controlled, atmospheric literary translation for player-facing
story content (scene titles, narration, dialogue, choices, endings) into
supported languages (English, Hindi, Japanese, French) while preserving
proper nouns, world terminology, formatting, and all internal identifiers.

Guarantees:
- Never silently returns English when translation fails; raises AITranslationError.
- Never translates internal IDs, scene IDs, action intents, or database keys.
- Handles connection drops, timeouts, HTTP errors, and malformed/empty responses.
"""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import os
import re
import threading
import time
from typing import Any, Optional

import httpx

from backend.app.ai.exceptions import AITranslationError
from backend.app.ai.language_guard import validate_output_language
from backend.app.ai.schemas import DynamicChoice, NarrativeGenerationResult
from backend.app.core.timing import logger, pipeline_timer

_TRANSLATION_CACHE_LOCK = threading.Lock()
_TRANSLATION_CACHE: OrderedDict[tuple, tuple[float, str]] = OrderedDict()
_TRANSLATION_CACHE_MAX = 512
_TRANSLATION_CACHE_TTL = 3600.0

SUPPORTED_LANGUAGES = frozenset({"English", "Hindi", "Japanese", "French"})

_LANGUAGE_INSTRUCTIONS: dict[str, str] = {
    "English": "natural, atmospheric literary English",
    "Hindi": "natural, atmospheric literary Hindi written strictly in Devanagari script (हिन्दी — देवनागरी लिपि). Do NOT use Romanized Hindi or English prose",
    "Japanese": "natural, atmospheric literary Japanese (日本語 — Kanji, Hiragana, and Katakana). Do NOT leave English prose untranslated",
    "French": "natural, atmospheric literary French (Français) with proper accents and literary register. Do NOT leave English prose untranslated",
}


def _strip_code_fences(text: str) -> str:
    clean = text.strip()
    if clean.startswith("```"):
        clean = re.sub(r"^```(?:json)?\s*", "", clean, flags=re.IGNORECASE)
        clean = re.sub(r"\s*```$", "", clean)
    return clean.strip()


class TranslationService:
    """Dedicated literary translation service backed by Ollama /api/chat."""

    DEFAULT_MODEL = "translategemma:4b"
    DEFAULT_BASE_URL = "http://localhost:11434"
    DEFAULT_TIMEOUT = 45.0
    DEFAULT_MAX_RETRIES = 1

    def __init__(
        self,
        model_name: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
    ) -> None:
        self.model_name = (
            model_name
            or os.getenv("TRANSLATION_MODEL")
            or self.DEFAULT_MODEL
        )
        raw_base = (
            base_url
            or os.getenv("TRANSLATION_API_BASE")
            or os.getenv("OLLAMA_API_BASE")
            or self.DEFAULT_BASE_URL
        ).rstrip("/")
        if base_url is None and "host.docker.internal" in raw_base:
            from backend.app.ai.providers import _resolve_reachable_ollama_base

            raw_base = _resolve_reachable_ollama_base(raw_base) or raw_base
        self.base_url = raw_base.rstrip("/")
        self.timeout = (
            timeout
            if timeout is not None
            else float(os.getenv("TRANSLATION_TIMEOUT", str(self.DEFAULT_TIMEOUT)))
        )
        self.max_retries = (
            max_retries
            if max_retries is not None
            else int(os.getenv("TRANSLATION_MAX_RETRIES", str(self.DEFAULT_MAX_RETRIES)))
        )

    @property
    def chat_endpoint(self) -> str:
        return f"{self.base_url}/api/chat"

    def _validate_target_language(self, target_language: str) -> str:
        lang = (target_language or "").strip()
        if lang not in SUPPORTED_LANGUAGES:
            raise AITranslationError(
                f"Unsupported target language '{target_language}'. "
                f"Supported languages: {', '.join(sorted(SUPPORTED_LANGUAGES))}."
            )
        return lang

    def _call_chat(self, system_prompt: str, user_prompt: str) -> str:
        """Invoke Ollama /api/chat and return the assistant message content."""
        payload: dict[str, Any] = {
            "model": self.model_name,
            "stream": False,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "options": {
                "temperature": 0.1,
                "top_p": 0.9,
            },
        }

        last_error: Optional[AITranslationError] = None
        for attempt in range(self.max_retries + 1):
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    response = client.post(self.chat_endpoint, json=payload)

                if response.status_code != 200:
                    raise AITranslationError(
                        f"Ollama translation server returned HTTP {response.status_code}: "
                        f"{response.text[:200]}",
                        details={"status_code": response.status_code},
                    )

                try:
                    data = response.json()
                except ValueError as exc:
                    raise AITranslationError(
                        f"Malformed JSON from Ollama translation endpoint: {exc}"
                    ) from exc

                if not isinstance(data, dict):
                    raise AITranslationError(
                        "Unexpected non-object response from Ollama translation endpoint."
                    )

                message = data.get("message")
                if not isinstance(message, dict):
                    raise AITranslationError(
                        "Ollama /api/chat response missing 'message' object."
                    )

                content = message.get("content")
                if not isinstance(content, str) or not content.strip():
                    raise AITranslationError(
                        "Ollama translation model returned an empty response."
                    )

                return content.strip()

            except httpx.TimeoutException as exc:
                last_error = AITranslationError(
                    f"Ollama translation request timed out after {self.timeout}s: {exc}",
                    details={"cause": "timeout"},
                )
            except httpx.RequestError as exc:
                last_error = AITranslationError(
                    f"Could not connect to Ollama translation server at {self.chat_endpoint}: {exc}",
                    details={"cause": "connection_error"},
                )
            except AITranslationError as exc:
                last_error = exc

            if attempt < self.max_retries:
                logger.warning(
                    f"[Translation] Attempt {attempt + 1} failed ({last_error}); retrying..."
                )

        assert last_error is not None
        raise last_error

    def translate_text(
        self,
        text: str,
        target_language: str,
        source_language: str = "English",
        preserve_terms: Optional[list[str]] = None,
        is_haiku: bool = False,
        validate_script: bool = True,
    ) -> str:
        """Translate a single user-facing text into ``target_language``.

        Raises ``AITranslationError`` if translation fails or produces invalid
        output for the target language. Never silently returns English.
        """
        lang = self._validate_target_language(target_language)
        clean = (text or "").strip()
        if not clean:
            return ""

        if lang == source_language:
            return clean

        lang_desc = _LANGUAGE_INSTRUCTIONS[lang]
        terms_to_keep = ["Yūgen", "Mayoiga", "Yūgen Mayoiga"]
        if preserve_terms:
            for t in preserve_terms:
                if t and t not in terms_to_keep:
                    terms_to_keep.append(t)

        text_hash = hashlib.sha256(clean.encode("utf-8")).hexdigest()
        cache_key = (
            self.model_name,
            source_language,
            lang,
            text_hash,
            bool(is_haiku),
            tuple(sorted(terms_to_keep)),
        )
        if validate_script:
            now = time.monotonic()
            with _TRANSLATION_CACHE_LOCK:
                cached_entry = _TRANSLATION_CACHE.get(cache_key)
                if cached_entry is not None:
                    ts, cached_val = cached_entry
                    if (now - ts) < _TRANSLATION_CACHE_TTL:
                        _TRANSLATION_CACHE.move_to_end(cache_key)
                        return cached_val
                    _TRANSLATION_CACHE.pop(cache_key, None)

        haiku_note = (
            " This text is a 3-line poetic haiku; preserve the 3-line verse structure."
            if is_haiku
            else ""
        )

        system_prompt = (
            "You are a literary translator for the interactive mystery visual novel 'Yūgen Mayoiga'. "
            f"Translate the user's text from {source_language} into {lang_desc}. "
            "Preserve the evocative atmosphere, emotional tone, paragraph breaks, and formatting. "
            f"Preserve character names and proper nouns/world terms ({', '.join(terms_to_keep)}) "
            "accurately (transliterating into the target script only when natural for the language, "
            "never changing the character's identity). "
            f"{haiku_note}"
            "Return ONLY the translated text. Do not add explanations, quotes, notes, or markdown."
        )

        with pipeline_timer("Ollama Translation", {"target_language": lang, "model": self.model_name}):
            translated = self._call_chat(system_prompt=system_prompt, user_prompt=clean)

        translated = _strip_code_fences(translated)

        if validate_script:
            is_valid, reason = validate_output_language(translated, lang)
            if not is_valid:
                raise AITranslationError(
                    f"Translated text failed '{lang}' language validation: {reason}",
                    details={"target_language": lang, "translated_snippet": translated[:120]},
                )
            with _TRANSLATION_CACHE_LOCK:
                _TRANSLATION_CACHE[cache_key] = (time.monotonic(), translated)
                _TRANSLATION_CACHE.move_to_end(cache_key)
                while len(_TRANSLATION_CACHE) > _TRANSLATION_CACHE_MAX:
                    _TRANSLATION_CACHE.popitem(last=False)

        return translated

    def translate_batch(
        self,
        items: dict[str, str],
        target_language: str,
        source_language: str = "English",
        preserve_terms: Optional[list[str]] = None,
    ) -> dict[str, str]:
        """Translate a dictionary of ``{key: text}`` values while preserving keys.

        Translates via structured JSON in a single call when small, or falls back
        to individual ``translate_text`` calls if JSON parsing fails. Never alters
        dictionary keys or silently falls back to English.
        """
        lang = self._validate_target_language(target_language)
        if not items or lang == source_language:
            return dict(items)

        non_empty = {k: v for k, v in items.items() if isinstance(v, str) and v.strip()}
        if not non_empty:
            return dict(items)

        lang_desc = _LANGUAGE_INSTRUCTIONS[lang]
        terms_to_keep = ["Yūgen", "Mayoiga", "Yūgen Mayoiga"]
        if preserve_terms:
            for t in preserve_terms:
                if t and t not in terms_to_keep:
                    terms_to_keep.append(t)

        system_prompt = (
            "You are a literary translator for 'Yūgen Mayoiga'. "
            f"Translate ONLY the string VALUES of the provided JSON object from {source_language} "
            f"into {lang_desc}. "
            "Keep every JSON key EXACTLY identical. Preserve line breaks inside strings, "
            f"and preserve character names and world terms ({', '.join(terms_to_keep)}). "
            "Return ONLY a valid JSON object with the exact same keys. No markdown, no commentary."
        )
        user_prompt = json.dumps(non_empty, ensure_ascii=False)

        try:
            raw = self._call_chat(system_prompt=system_prompt, user_prompt=user_prompt)
            cleaned = _strip_code_fences(raw)
            first_brace = cleaned.find("{")
            last_brace = cleaned.rfind("}")
            if first_brace != -1 and last_brace > first_brace:
                cleaned = cleaned[first_brace : last_brace + 1]
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict) and set(parsed.keys()) == set(non_empty.keys()):
                result = dict(items)
                all_valid = True
                for k, orig in non_empty.items():
                    val = parsed.get(k)
                    if not isinstance(val, str) or not val.strip():
                        all_valid = False
                        break
                    # Validate every translated value against the target language
                    # (script check for Hindi/Japanese and conservative check for French).
                    ok, _ = validate_output_language(val, lang)
                    if not ok:
                        all_valid = False
                        break
                    result[k] = val.strip()
                if all_valid:
                    return result
        except AITranslationError:
            raise
        except (ValueError, json.JSONDecodeError):
            # Fall back to per-item translation if batch JSON wasn't clean
            pass

        result = dict(items)
        for k, orig in non_empty.items():
            is_haiku = "haiku" in k.lower()
            result[k] = self.translate_text(
                orig,
                target_language=lang,
                source_language=source_language,
                preserve_terms=preserve_terms,
                is_haiku=is_haiku,
                validate_script=True,
            )
        return result

    def translate_narrative_result(
        self,
        result: NarrativeGenerationResult,
        target_language: str,
        preserve_terms: Optional[list[str]] = None,
    ) -> NarrativeGenerationResult:
        """Translate user-facing fields of a ``NarrativeGenerationResult``.

        Preserves ``model_name``, ``tokens_used``, and ``dialogue[].character_name``.

        Independent metadata fields (``scene_title``, ``scene_mood``, ``passage_summary``)
        are batched into a single ``translate_batch`` call when two or more fields require
        translation, reducing Ollama round-trips while preserving exact field order.
        """
        lang = self._validate_target_language(target_language)
        if lang == "English":
            return result

        char_names = [d.character_name for d in result.dialogue if d.character_name]
        terms = list(preserve_terms or []) + char_names

        # Check if already valid in target language to avoid double translation
        already_valid, _ = validate_output_language(result.narrative_text, lang)
        if already_valid:
            return result

        # 1. Translate primary narrative (always needed at this point)
        translated_narrative = self.translate_text(
            result.narrative_text,
            target_language=lang,
            preserve_terms=terms,
        )

        # 2. Batch-translate scene_title, scene_mood, passage_summary together in one call.
        #    Only include fields that exist and are not already valid in the target language.
        batch_input: dict[str, str] = {}
        if result.scene_title:
            title_ok, _ = validate_output_language(result.scene_title, lang)
            if not title_ok:
                batch_input["scene_title"] = result.scene_title
        if result.scene_mood:
            mood_ok, _ = validate_output_language(result.scene_mood, lang)
            if not mood_ok:
                batch_input["scene_mood"] = result.scene_mood
        if result.passage_summary:
            sum_ok, _ = validate_output_language(result.passage_summary, lang)
            if not sum_ok:
                batch_input["passage_summary"] = result.passage_summary

        translated_title = result.scene_title
        translated_mood = result.scene_mood
        translated_summary = result.passage_summary

        if len(batch_input) >= 2:
            batch_result = self.translate_batch(
                batch_input,
                target_language=lang,
                preserve_terms=terms,
            )
            translated_title = batch_result.get("scene_title", translated_title)
            translated_mood = batch_result.get("scene_mood", translated_mood)
            translated_summary = batch_result.get("passage_summary", translated_summary)
        elif len(batch_input) == 1:
            key, text_val = next(iter(batch_input.items()))
            single_translated = self.translate_text(
                text_val,
                target_language=lang,
                preserve_terms=terms,
                validate_script=True,
            )
            if key == "scene_title":
                translated_title = single_translated
            elif key == "scene_mood":
                translated_mood = single_translated
            elif key == "passage_summary":
                translated_summary = single_translated

        # 3. Batch-translate dialogue entries (preserve character_name & order)
        dialogue_to_translate: dict[str, str] = {}
        for idx, entry in enumerate(result.dialogue):
            d_ok, _ = validate_output_language(entry.dialogue, lang)
            if not d_ok and entry.dialogue.strip():
                dialogue_to_translate[f"d_{idx}"] = entry.dialogue

        translated_dialogue_map: dict[str, str] = {}
        if len(dialogue_to_translate) >= 2:
            translated_dialogue_map = self.translate_batch(
                dialogue_to_translate,
                target_language=lang,
                preserve_terms=terms,
            )
        elif len(dialogue_to_translate) == 1:
            k, v = next(iter(dialogue_to_translate.items()))
            translated_dialogue_map[k] = self.translate_text(
                v,
                target_language=lang,
                preserve_terms=terms,
                validate_script=True,
            )

        translated_dialogue = [
            entry.model_copy(
                update={"dialogue": translated_dialogue_map.get(f"d_{idx}", entry.dialogue)}
            )
            for idx, entry in enumerate(result.dialogue)
        ]

        return result.model_copy(
            update={
                "narrative_text": translated_narrative,
                "scene_title": translated_title,
                "scene_mood": translated_mood,
                "passage_summary": translated_summary,
                "dialogue": translated_dialogue,
            }
        )

    def translate_dynamic_choices(
        self,
        choices: list[DynamicChoice],
        target_language: str,
        preserve_terms: Optional[list[str]] = None,
    ) -> list[DynamicChoice]:
        """Translate ``choice_text`` (and ``consequence_hint`` if present) of dynamic choices.

        Never alters ``choice_id``, ``action_intent``, ``target``, ``approach``,
        ``risk_level``, ``choice_type``, ``requires_validation``, or ``scene_id``.
        """
        lang = self._validate_target_language(target_language)
        if lang == "English" or not choices:
            return choices

        translated_choices: list[DynamicChoice] = []
        for ch in choices:
            ok, _ = validate_output_language(ch.choice_text, lang)
            new_text = ch.choice_text if ok else self.translate_text(
                ch.choice_text,
                target_language=lang,
                preserve_terms=preserve_terms,
                validate_script=True,
            )
            if len(new_text) > 200:
                new_text = new_text[:197].rstrip() + "..."
            translated_choices.append(ch.model_copy(update={"choice_text": new_text}))

        return translated_choices
