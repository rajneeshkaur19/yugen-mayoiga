"""Unit tests for TranslationService (Ollama /api/chat integration).

All external HTTP calls to Ollama are mocked via ``httpx.Client`` so unit
tests never depend on a running Ollama instance.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import httpx
import pytest

from backend.app.ai.exceptions import AITranslationError
from backend.app.ai.schemas import (
    CharacterDialogueSnippet,
    ChoiceRiskLevel,
    DynamicChoice,
    NarrativeGenerationResult,
)
from backend.app.ai.translator import TranslationService


def _mock_chat_response(content: str, status_code: int = 200) -> MagicMock:
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = status_code
    resp.text = json.dumps({"message": {"role": "assistant", "content": content}})
    resp.json.return_value = {"message": {"role": "assistant", "content": content}}
    return resp


def _patch_httpx_post(side_effect_or_return):
    mock_client_instance = MagicMock()
    if callable(side_effect_or_return) and not isinstance(side_effect_or_return, MagicMock):
        mock_client_instance.post.side_effect = side_effect_or_return
    elif isinstance(side_effect_or_return, Exception):
        mock_client_instance.post.side_effect = side_effect_or_return
    else:
        mock_client_instance.post.return_value = side_effect_or_return

    mock_cm = MagicMock()
    mock_cm.__enter__.return_value = mock_client_instance
    mock_cm.__exit__.return_value = False
    return patch("backend.app.ai.translator.httpx.Client", return_value=mock_cm), mock_client_instance


class TestTranslationServiceBasics:
    def test_english_passthrough_makes_no_http_call(self):
        svc = TranslationService(max_retries=0)
        patcher, mock_client = _patch_httpx_post(_mock_chat_response("unused"))
        with patcher:
            out = svc.translate_text("The lantern flickered.", target_language="English")
        assert out == "The lantern flickered."
        mock_client.post.assert_not_called()

    def test_empty_text_returns_empty_without_http_call(self):
        svc = TranslationService(max_retries=0)
        patcher, mock_client = _patch_httpx_post(_mock_chat_response("unused"))
        with patcher:
            out = svc.translate_text("   ", target_language="Japanese")
        assert out == ""
        mock_client.post.assert_not_called()

    def test_unsupported_language_raises(self):
        svc = TranslationService(max_retries=0)
        with pytest.raises(AITranslationError, match="Unsupported target language"):
            svc.translate_text("Hello world", target_language="Klingon")

    def test_translate_text_japanese_success(self):
        svc = TranslationService(model_name="translategemma:4b", max_retries=0)
        jp_text = "霧の中で灯籠が静かに揺れていた。"
        patcher, mock_client = _patch_httpx_post(_mock_chat_response(jp_text))
        with patcher:
            out = svc.translate_text(
                "The lantern swayed quietly in the mist.",
                target_language="Japanese",
                preserve_terms=["Kurogane"],
            )
        assert out == jp_text
        mock_client.post.assert_called_once()
        call_args = mock_client.post.call_args
        assert call_args.args[0].endswith("/api/chat")
        assert call_args.kwargs["json"]["model"] == "translategemma:4b"
        assert call_args.kwargs["json"]["stream"] is False

    def test_translate_text_hindi_success(self):
        svc = TranslationService(max_retries=0)
        hi_text = "कोहरे के बीच लालटेन धीरे से झूल रही थी।"
        patcher, _ = _patch_httpx_post(_mock_chat_response(hi_text))
        with patcher:
            out = svc.translate_text(
                "The lantern swayed quietly in the mist.",
                target_language="Hindi",
            )
        assert out == hi_text

    def test_translate_text_french_success(self):
        svc = TranslationService(max_retries=0)
        fr_text = "La lanterne se balançait doucement dans la brume."
        patcher, _ = _patch_httpx_post(_mock_chat_response(fr_text))
        with patcher:
            out = svc.translate_text(
                "The lantern swayed quietly in the mist.",
                target_language="French",
            )
        assert out == fr_text


class TestTranslationErrorHandling:
    def test_connection_error_raises_ai_translation_error(self):
        svc = TranslationService(max_retries=0)
        patcher, _ = _patch_httpx_post(httpx.ConnectError("Connection refused"))
        with patcher:
            with pytest.raises(AITranslationError, match="Could not connect"):
                svc.translate_text("The mist thickens.", target_language="Japanese")

    def test_timeout_raises_ai_translation_error(self):
        svc = TranslationService(max_retries=0)
        patcher, _ = _patch_httpx_post(httpx.ReadTimeout("Timed out"))
        with patcher:
            with pytest.raises(AITranslationError, match="timed out"):
                svc.translate_text("The mist thickens.", target_language="Japanese")

    def test_http_error_status_raises_ai_translation_error(self):
        svc = TranslationService(max_retries=0)
        resp = _mock_chat_response("", status_code=503)
        resp.text = "Service Unavailable"
        patcher, _ = _patch_httpx_post(resp)
        with patcher:
            with pytest.raises(AITranslationError, match="HTTP 503"):
                svc.translate_text("The mist thickens.", target_language="Japanese")

    def test_empty_model_response_raises_ai_translation_error(self):
        svc = TranslationService(max_retries=0)
        patcher, _ = _patch_httpx_post(_mock_chat_response("   "))
        with patcher:
            with pytest.raises(AITranslationError, match="empty response"):
                svc.translate_text("The mist thickens.", target_language="Japanese")

    def test_language_validation_failure_raises_instead_of_returning_english(self):
        svc = TranslationService(max_retries=0)
        # Model returned English despite Japanese being requested
        patcher, _ = _patch_httpx_post(
            _mock_chat_response("The mist thickens around the shrine.")
        )
        with patcher:
            with pytest.raises(AITranslationError, match="failed 'Japanese' language validation"):
                svc.translate_text("The mist thickens.", target_language="Japanese")


class TestTranslateBatch:
    def test_batch_json_roundtrip(self):
        svc = TranslationService(max_retries=0)
        payload = json.dumps(
            {
                "title": "霧の社",
                "summary": "霧の中で古い社を見つけた。",
            },
            ensure_ascii=False,
        )
        patcher, mock_client = _patch_httpx_post(_mock_chat_response(payload))
        with patcher:
            out = svc.translate_batch(
                {
                    "title": "Shrine in the Mist",
                    "summary": "You discovered an ancient shrine hidden within the mist.",
                },
                target_language="Japanese",
            )
        assert out["title"] == "霧の社"
        assert out["summary"] == "霧の中で古い社を見つけた。"
        assert mock_client.post.call_count == 1

    def test_batch_falls_back_to_per_item_on_malformed_json(self):
        svc = TranslationService(max_retries=0)
        responses = iter(
            [
                _mock_chat_response("not valid json at all"),
                _mock_chat_response("霧の社"),
                _mock_chat_response("古い社を見つけた。"),
            ]
        )
        patcher, mock_client = _patch_httpx_post(lambda *a, **kw: next(responses))
        with patcher:
            out = svc.translate_batch(
                {"title": "Shrine", "summary": "Found the old shrine."},
                target_language="Japanese",
            )
        assert out["title"] == "霧の社"
        assert out["summary"] == "古い社を見つけた。"
        assert mock_client.post.call_count == 3


class TestTranslateStructuredObjects:
    def test_translate_narrative_result_skips_already_valid_language(self):
        svc = TranslationService(max_retries=0)
        already_jp = NarrativeGenerationResult(
            narrative_text="霧の向こうで鐘が鳴った。",
            scene_title="霧の鐘",
            scene_mood="静寂",
            passage_summary="鐘の音が響いた。",
            dialogue=[
                CharacterDialogueSnippet(
                    character_name="Haruka",
                    dialogue="聞こえましたか？",
                )
            ],
            model_name="gemini-2.5-flash",
            tokens_used=120,
        )
        patcher, mock_client = _patch_httpx_post(_mock_chat_response("unused"))
        with patcher:
            out = svc.translate_narrative_result(already_jp, target_language="Japanese")
        assert out == already_jp
        mock_client.post.assert_not_called()

    def test_translate_narrative_result_preserves_internal_fields_and_character_names(self):
        svc = TranslationService(max_retries=0)
        en_result = NarrativeGenerationResult(
            narrative_text="A cold wind swept through the cedar trees.",
            scene_title="Cedar Path",
            scene_mood="Eerie",
            passage_summary="The wind blew through the cedars.",
            dialogue=[
                CharacterDialogueSnippet(
                    character_name="Haruka",
                    dialogue="Stay close to the lantern.",
                )
            ],
            model_name="gemini-2.5-flash",
            tokens_used=215,
        )
        # translate_narrative_result now batches ≥2 metadata fields in a single
        # translate_batch call (1 JSON HTTP round-trip).  Call sequence:
        #   1. translate_text  → narrative_text
        #   2. translate_batch → JSON with scene_title + scene_mood + passage_summary
        #   3. translate_text  → dialogue entry
        _batch_json = json.dumps(
            {
                "scene_title": "杉の小道",
                "scene_mood": "不気味",
                "passage_summary": "杉の間を風が吹き抜けた。",
            },
            ensure_ascii=False,
        )
        responses = iter(
            [
                _mock_chat_response("冷たい風が杉木立を吹き抜けた。"),
                _mock_chat_response(_batch_json),
                _mock_chat_response("提灯のそばを離れないで。"),
            ]
        )
        patcher, _ = _patch_httpx_post(lambda *a, **kw: next(responses))
        with patcher:
            out = svc.translate_narrative_result(en_result, target_language="Japanese")

        assert out.narrative_text == "冷たい風が杉木立を吹き抜けた。"
        assert out.scene_title == "杉の小道"
        assert out.scene_mood == "不気味"
        assert out.passage_summary == "杉の間を風が吹き抜けた。"
        assert out.dialogue[0].character_name == "Haruka"
        assert out.dialogue[0].dialogue == "提灯のそばを離れないで。"
        assert out.model_name == "gemini-2.5-flash"
        assert out.tokens_used == 215

    def test_translate_dynamic_choices_preserves_all_internal_fields(self):
        svc = TranslationService(max_retries=0)
        choices = [
            DynamicChoice(
                choice_id="dynamic_ai_1",
                choice_text="Inspect the weathered stone lantern.",
                action_intent="inspect",
                target="stone_lantern",
                approach="cautiously",
                risk_level=ChoiceRiskLevel.LOW,
                choice_type="dynamic_ai",
                requires_validation=True,
                scene_id=42,
            ),
            DynamicChoice(
                choice_id="dynamic_ai_2",
                choice_text="Call out to Haruka in the fog.",
                action_intent="speak",
                target="haruka",
                approach="loudly",
                risk_level=ChoiceRiskLevel.MEDIUM,
                choice_type="emergent_fallback",
                requires_validation=True,
                scene_id=42,
            ),
        ]
        responses = iter(
            [
                _mock_chat_response("風化した石灯籠を調べる。"),
                _mock_chat_response("霧の中のハルカに呼びかける。"),
            ]
        )
        patcher, _ = _patch_httpx_post(lambda *a, **kw: next(responses))
        with patcher:
            out = svc.translate_dynamic_choices(choices, target_language="Japanese")

        assert len(out) == 2
        assert out[0].choice_text == "風化した石灯籠を調べる。"
        assert out[0].choice_id == "dynamic_ai_1"
        assert out[0].action_intent == "inspect"
        assert out[0].target == "stone_lantern"
        assert out[0].approach == "cautiously"
        assert out[0].risk_level == ChoiceRiskLevel.LOW
        assert out[0].choice_type == "dynamic_ai"
        assert out[0].requires_validation is True
        assert out[0].scene_id == 42

        assert out[1].choice_text == "霧の中のハルカに呼びかける。"
        assert out[1].choice_id == "dynamic_ai_2"
        assert out[1].action_intent == "speak"
        assert out[1].target == "haruka"
        assert out[1].choice_type == "emergent_fallback"
        assert out[1].scene_id == 42

    def test_translate_narrative_result_single_metadata_field_uses_translate_text(self):
        svc = TranslationService(max_retries=0)
        en_result = NarrativeGenerationResult(
            narrative_text="A cold wind swept through the cedar trees.",
            scene_title="Cedar Path",
            scene_mood=None,
            passage_summary=None,
            dialogue=[],
        )
        responses = iter(
            [
                _mock_chat_response("冷たい風が杉木立を吹き抜けた。"),
                _mock_chat_response("杉の小道"),
            ]
        )
        calls: list[dict] = []

        def _capture(*a, **kw):
            calls.append(kw.get("json", {}))
            return next(responses)

        patcher, _ = _patch_httpx_post(_capture)
        with patcher:
            out = svc.translate_narrative_result(en_result, target_language="Japanese")

        assert len(calls) == 2
        assert out.narrative_text == "冷たい風が杉木立を吹き抜けた。"
        assert out.scene_title == "杉の小道"
        assert out.scene_mood is None
        assert out.passage_summary is None
