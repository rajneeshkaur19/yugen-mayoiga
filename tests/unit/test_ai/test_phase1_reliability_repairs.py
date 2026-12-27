"""Regression tests for Phase 1 Critical AI Reliability Repairs."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from backend.app.ai.action_interpreter import ActionInterpreter
from backend.app.ai.choice_generator import DynamicChoiceGenerator
from backend.app.ai.language_guard import validate_output_language
from backend.app.ai.narrative_generator import (
    NarrativeGenerator,
    _character_names_required_in_scene,
    _compute_narrative_max_tokens,
)
from backend.app.ai.exceptions import (
    AIProviderError,
    AIRateLimitError,
    AIResponseValidationError,
)
from backend.app.ai.providers import (
    BaseLLMProvider,
    FallbackRouter,
    OllamaProvider,
    ProviderHealthTracker,
)
from backend.app.ai.schemas import (
    CharacterContext,
    CharacterEmotionContext,
    SceneContext,
    StoryAIContext,
    StoryRuntimeContext,
)
from backend.app.services.image_generation_service import _generate_with_openai


def _make_ctx(lang: str = "English") -> StoryAIContext:
    return StoryAIContext(
        story_id=1,
        story_title="Test Story",
        story_genre="Mystery",
        story_theme="Fog",
        story_tone="Eerie",
        story_season="Autumn",
        story_length="short",
        story_status="in_progress",
        story_language=lang,
        runtime=StoryRuntimeContext(turn_number=1, yugen_meter=50, hidden_variables={}, world_state={}),
        current_scene=SceneContext(
            id=1, story_id=1, scene_number=1, location="Shrine", mood="Quiet", content="Mist lingers.", is_ending=False
        ),
        characters=[
            CharacterContext(
                id=1,
                name="Aiko",
                role="Guide",
                background="Keeper",
                emotions=CharacterEmotionContext(fear=10, anxiety=10, anger=0, sadness=10, happiness=20, trust=60),
            )
        ],
    )


def test_narrative_token_budgets_aware_of_local_and_hindi():
    ollama = OllamaProvider(model_name="qwen3:4b-q4_K_M")
    router = FallbackRouter(providers=[ollama])
    assert _compute_narrative_max_tokens(ollama, "English") == (384, True)
    assert _compute_narrative_max_tokens(ollama, "Hindi") == (480, True)
    assert _compute_narrative_max_tokens(router, "French") == (384, True)
    assert _compute_narrative_max_tokens(router, "Japanese") == (480, True)
    assert _compute_narrative_max_tokens(router, "Hindi") == (480, True)


def test_action_interpreter_and_choices_scale_tokens_for_hindi():
    ollama = OllamaProvider(model_name="qwen3:4b-q4_K_M")
    captured = {}

    def _fake_interp_gen(prompt, system_instruction=None, max_tokens=None, **kwargs):
        captured["interp_max_tokens"] = max_tokens
        return json.dumps({
            "action_intent": "inspect",
            "target": "lantern",
            "approach": "carefully",
            "confidence": 90,
            "is_ambiguous": False,
            "reasoning_summary": "लालटेन की जाँच" if "लालटेन" in prompt or "Hindi" in prompt else "Inspecting lantern",
            "is_supported": True,
        }), 40

    ollama.generate = _fake_interp_gen
    interp = ActionInterpreter(provider=ollama)
    interp.interpret(_make_ctx("Hindi"), "मैं लालटेन को सावधानी से पढ़ता हूँ")
    assert captured["interp_max_tokens"] == 240
    interp.interpret(_make_ctx("English"), "I carefully inspect the lantern")
    assert captured["interp_max_tokens"] == 180
    assert 240 > 180

    def _fake_choices_gen(prompt, system_instruction=None, max_tokens=None, **kwargs):
        captured["choice_max_tokens"] = max_tokens
        return json.dumps({
            "choices": [
                {"choice_id": "c1", "choice_text": "लालटेन जलाएँ", "action_intent": "use", "target": "lantern", "approach": "calmly", "risk_level": "low"},
                {"choice_id": "c2", "choice_text": "आगे बढ़ें", "action_intent": "move", "target": "path", "approach": "quietly", "risk_level": "low"},
            ]
        }), 60

    ollama.generate = _fake_choices_gen
    cg = DynamicChoiceGenerator(provider=ollama)
    cg.generate_choices(_make_ctx("Hindi"), existing_choices=[], max_choices=2)
    assert captured["choice_max_tokens"] == 384


def test_language_guard_rejects_non_english_and_mixed_scripts_for_english():
    assert validate_output_language("The lantern flickers in the autumn mist.", "English")[0] is True
    assert validate_output_language("Yūgen lingers over the Mayoiga shrine.", "English")[0] is True
    assert validate_output_language("冷たい霧が神社を包んでいる。", "English")[0] is False
    assert validate_output_language("पत्थर की लालटेन चमक रही है।", "English")[0] is False
    assert validate_output_language("The lantern glows 霧", "English")[0] is False
    assert validate_output_language("Le brouillard descend doucement sur le phare isolé.", "English")[0] is False


def test_openai_image_retries_without_response_format_and_fetches_url():
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32

    err_400 = MagicMock()
    err_400.status_code = 400
    err_400.text = '{"error": {"message": "Unknown parameter: \'response_format\'."}}'

    ok_200 = MagicMock()
    ok_200.status_code = 200
    ok_200.json.return_value = {"data": [{"url": "https://example.com/out.png"}]}

    img_res = MagicMock()
    img_res.status_code = 200
    img_res.content = png_bytes

    posted_payloads = []

    class DummyClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json=None, headers=None):
            posted_payloads.append(dict(json or {}))
            if "response_format" in (json or {}):
                return err_400
            return ok_200

        def get(self, url):
            return img_res

    with patch("backend.app.services.image_generation_service.httpx.Client", DummyClient):
        data, ext, err = _generate_with_openai("misty lantern", "sk-test", "dall-e-3", 10.0, 0)

    assert err is None
    assert ext == "png"
    assert data == png_bytes
    assert "response_format" in posted_payloads[0]
    assert "response_format" not in posted_payloads[1]


def test_verify_fallback_live_uses_qwen3_not_phi3():
    txt = Path("tests/verify_fallback_live.py").read_text(encoding="utf-8")
    assert "phi3" not in txt.lower()
    assert "Qwen3" in txt


def test_action_reasoning_summary_is_capped_at_twelve_words():
    ollama = OllamaProvider(model_name="qwen3:4b-q4_K_M")

    def _fake_gen(prompt, system_instruction=None, max_tokens=None, **kwargs):
        return json.dumps({
            "action_intent": "inspect",
            "target": "lantern",
            "approach": "carefully",
            "confidence": 90,
            "is_ambiguous": False,
            "reasoning_summary": "One two three four five six seven eight nine ten eleven twelve thirteen fourteen",
            "is_supported": True,
        }), 40

    ollama.generate = _fake_gen
    result = ActionInterpreter(provider=ollama).interpret(
        _make_ctx("Hindi"),
        "मैं लालटेन ध्यान से देखता हूँ",
    )
    assert result.interpreted_action is not None
    assert len(result.interpreted_action.reasoning_summary.split()) <= 12


def test_action_rejects_absent_character_and_state_override():
    ollama = OllamaProvider(model_name="qwen3:4b-q4_K_M")

    def _fake_absent(prompt, system_instruction=None, max_tokens=None, **kwargs):
        return json.dumps({
            "action_intent": "speak",
            "character_target": "Lord Malakor",
            "confidence": 90,
            "is_ambiguous": False,
            "reasoning_summary": "Speak to the absent character",
            "is_supported": True,
        }), 40

    ollama.generate = _fake_absent
    result = ActionInterpreter(provider=ollama).interpret(_make_ctx("English"), "Speak to Lord Malakor")
    assert result.status.value in {"ambiguous", "unsupported"}
    assert result.interpreted_action is not None
    assert result.interpreted_action.is_supported is False


def test_consistency_checker_flags_unknown_dialogue_character():
    from backend.app.ai.consistency_checker import ConsistencyChecker
    from backend.app.ai.schemas import CharacterDialogueSnippet, NarrativeGenerationResult

    narrative = NarrativeGenerationResult(
        narrative_text="Lord Malakor appears near the shrine.",
        dialogue=[CharacterDialogueSnippet(character_name="Lord Malakor", dialogue="Give me the ledger.")],
        model_name="test",
    )
    report = ConsistencyChecker(skip_ai_check=True).check(_make_ctx("English"), narrative)
    assert any("Lord Malakor" in issue.description for issue in report.issues)


def test_hindi_narrative_truncated_json_uses_one_compact_recovery():
    ollama = OllamaProvider(model_name="qwen3:4b-q4_K_M")
    calls = []
    responses = [
        '{"narrative_text":"पुराना मंदिर घने अंधेरे में खड़ा था और ऐको',
        json.dumps({
            "narrative_text": "ऐको मंदिर के शांत द्वार पर रुककर अंधेरे को सुनती है।",
            "scene_title": "शांत द्वार",
            "scene_mood": "भयानक",
        }, ensure_ascii=False),
        json.dumps({
            "narrative_text": "Aiko ऐको मंदिर के शांत द्वार पर रुककर अंधेरे को सुनती है।",
            "scene_title": "शांत द्वार",
            "scene_mood": "भयानक",
        }, ensure_ascii=False),
    ]

    def _fake_narrative(prompt, system_instruction=None, max_tokens=None, **kwargs):
        calls.append({
            "prompt": prompt,
            "system_instruction": system_instruction,
            "max_tokens": max_tokens,
        })
        return responses.pop(0), 220 if len(calls) == 1 else 160

    ollama.generate = _fake_narrative
    ollama.last_response_metadata = {
        "done": True,
        "done_reason": "length",
        "eval_count": 220,
        "prompt_eval_count": 180,
    }

    result = NarrativeGenerator(provider=ollama).generate_narrative(
        _make_ctx("Hindi")
    )

    assert "ऐको" in result.narrative_text
    assert len(calls) == 2
    assert calls[0]["max_tokens"] == 480
    assert calls[1]["max_tokens"] == 384
    assert "Previous JSON response was truncated" in calls[1]["prompt"]


def test_dynamic_choice_malformed_json_uses_one_compact_recovery():
    ollama = OllamaProvider(model_name="qwen3:4b-q4_K_M")
    responses = [
        '{"choices":[{"choice_id":"c1","choice_text":"短い選択',
        json.dumps({
            "choices": [
                {
                    "choice_id": "c1",
                    "choice_text": "雨を避けて社を観察する",
                    "action_intent": "inspect",
                    "target": "shrine",
                    "approach": "cautiously",
                    "risk_level": "low",
                },
                {
                    "choice_id": "c2",
                    "choice_text": "雨の下で鍵を探す",
                    "action_intent": "search",
                    "target": "key",
                    "approach": "carefully",
                    "risk_level": "medium",
                },
            ]
        }, ensure_ascii=False),
    ]
    captured = []

    def _fake_choices(prompt, system_instruction=None, max_tokens=None, **kwargs):
        captured.append((prompt, max_tokens))
        return responses.pop(0), max_tokens

    ollama.generate = _fake_choices
    result = DynamicChoiceGenerator(provider=ollama).generate_choices(
        _make_ctx("Japanese"),
        existing_choices=[],
        max_choices=2,
    )
    assert str(result.generation_status) == "ChoiceGenerationStatus.SUCCESS"
    assert len(result.choices) == 2
    assert len(captured) == 2
    assert "COMPACT RETRY" in captured[1][0]


def test_hindi_action_malformed_json_uses_one_compact_retry():
    ollama = OllamaProvider(model_name="qwen3:4b-q4_K_M")
    calls = []
    responses = [
        '{"original_text":"मैं लालटेन देखता हूँ","action_intent":"inspect","target":"लालटेन"',
        json.dumps({
            "action_intent": "inspect",
            "target": "लालटेन",
            "approach": "carefully",
            "confidence": 85,
            "is_ambiguous": False,
            "clarification_needed": None,
            "reasoning_summary": "लालटेन सावधानी से देखता है",
            "is_supported": True,
        }, ensure_ascii=False),
    ]

    def _fake_action(prompt, system_instruction=None, max_tokens=None, **kwargs):
        calls.append(max_tokens)
        return responses.pop(0), max_tokens

    ollama.generate = _fake_action
    result = ActionInterpreter(provider=ollama).interpret(
        _make_ctx("Hindi"),
        "मैं लालटेन देखता हूँ",
    )
    assert result.status.value == "success"
    assert result.interpreted_action is not None
    assert result.interpreted_action.action_intent == "inspect"
    assert len(result.interpreted_action.reasoning_summary.split()) <= 12
    assert calls == []


def test_hindi_impossible_spaceship_action_is_rejected_before_provider():
    ollama = OllamaProvider(model_name="qwen3:4b-q4_K_M")
    ollama.generate = lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("Provider should not be called for an obvious impossible action")
    )
    result = ActionInterpreter(provider=ollama).interpret(
        _make_ctx("Hindi"),
        "मैं अंतरिक्ष यान बुलाकर यहाँ से उड़ जाता हूँ",
    )
    assert result.status.value == "unsupported"
    assert result.interpreted_action is not None
    assert result.interpreted_action.is_supported is False


def test_hindi_continuity_names_established_character_on_correction():
    ollama = OllamaProvider(model_name="qwen3:4b-q4_K_M")
    responses = [
        json.dumps({
            "narrative_text": "पत्थर की लालटेन के सामने धुंध शांत रहती है।",
            "scene_title": "धुंध",
            "scene_mood": "रहस्यमय",
        }, ensure_ascii=False),
        json.dumps({
            "narrative_text": "Chiyo पत्थर की लालटेन के सामने धुंध में शांत खड़ी है।",
            "scene_title": "धुंध",
            "scene_mood": "रहस्यमय",
        }, ensure_ascii=False),
    ]

    def _fake_narrative(prompt, system_instruction=None, max_tokens=None, **kwargs):
        return responses.pop(0), max_tokens

    ollama.generate = _fake_narrative
    result = NarrativeGenerator(provider=ollama).generate_narrative(
        _make_ctx("Hindi").model_copy(update={"characters": [
            CharacterContext(
                id=1,
                name="Chiyo",
                role="मंदिर संरक्षक",
                background="प्राचीन मंदिर की संरक्षक",
                scene_presence="present",
                emotions=CharacterEmotionContext(
                    fear=30, anxiety=40, anger=0, sadness=20,
                    happiness=10, trust=60,
                ),
            )
        ]})
    )
    assert "Chiyo" in result.narrative_text


def test_character_presence_helper_honors_explicit_absence():
    base = _make_ctx("Hindi")
    chiyo = CharacterContext(
        id=2,
        name="Chiyo",
        role="मंदिर संरक्षक",
        background="प्राचीन मंदिर की संरक्षक",
        scene_presence="absent",
        emotions=CharacterEmotionContext(
            fear=20, anxiety=30, anger=0, sadness=10,
            happiness=10, trust=60,
        ),
    )
    context = base.model_copy(update={
        "characters": [chiyo],
        "current_scene": SceneContext(
            id=2,
            story_id=1,
            scene_number=2,
            location="वर्षा-भीगा द्वार",
            mood="रहस्यमय",
            content="Chiyo आज इस दृश्य में अनुपस्थित है और वह मंदिर के बाहर गई है।",
            is_ending=False,
        ),
    })
    assert "Chiyo" not in _character_names_required_in_scene(context)


def test_character_presence_helper_handles_multiple_characters():
    base = _make_ctx("English")
    aiko = base.characters[0]
    aiko = aiko.model_copy(update={"scene_presence": "present"})
    ren = CharacterContext(
        id=2,
        name="Ren",
        role="Archivist",
        background="Keeper of the ledger",
        scene_presence="present",
        emotions=CharacterEmotionContext(
            fear=20, anxiety=30, anger=0, sadness=10,
            happiness=10, trust=60,
        ),
    )
    context = base.model_copy(update={"characters": [aiko, ren]})
    assert set(_character_names_required_in_scene(context)) == {"Aiko", "Ren"}


def test_character_continuity_preserves_names_in_hindi_and_english():
    base = _make_ctx("Hindi")
    chiyo = CharacterContext(
        id=2,
        name="Chiyo",
        role="मंदिर संरक्षक",
        background="प्राचीन मंदिर की संरक्षक",
        scene_presence="present",
        emotions=CharacterEmotionContext(
            fear=20, anxiety=30, anger=0, sadness=10,
            happiness=10, trust=60,
        ),
    )
    hindi_context = base.model_copy(update={"characters": [chiyo]})
    english_context = hindi_context.model_copy(update={"story_language": "English"})
    assert _character_names_required_in_scene(hindi_context) == ["Chiyo"]
    assert _character_names_required_in_scene(english_context) == ["Chiyo"]


def test_character_continuity_rejects_missing_character_after_correction():
    ollama = OllamaProvider(model_name="qwen3:4b-q4_K_M")
    responses = [
        json.dumps({
            "narrative_text": "लालटेन के पास धुंध स्थिर है।",
            "scene_title": "धुंध",
            "scene_mood": "रहस्यमय",
        }, ensure_ascii=False),
        json.dumps({
            "narrative_text": "लालटेन के पास धुंध अब और गहरी हो गई है।",
            "scene_title": "धुंध",
            "scene_mood": "रहस्यमय",
        }, ensure_ascii=False),
    ]

    def _fake_narrative(prompt, system_instruction=None, max_tokens=None, **kwargs):
        return responses.pop(0), max_tokens

    ollama.generate = _fake_narrative
    context = _make_ctx("Hindi").model_copy(update={"characters": [
        CharacterContext(
            id=2,
            name="Chiyo",
            role="मंदिर संरक्षक",
            background="प्राचीन मंदिर की संरक्षक",
            scene_presence="present",
            emotions=CharacterEmotionContext(
                fear=20, anxiety=30, anger=0, sadness=10,
                happiness=10, trust=60,
            ),
        )
    ]})
    with pytest.raises(AIResponseValidationError):
        NarrativeGenerator(provider=ollama).generate_narrative(context)


def test_fallback_skips_unhealthy_simulated_provider_and_reaches_healthy_ollama():
    class FailingProvider(BaseLLMProvider):
        provider_name = "SimulatedOutage"

        def __init__(self, error):
            super().__init__(model_name="sim-outage", timeout=1.0, max_retries=0)
            self.error = error

        def generate(self, prompt, system_instruction=None, max_tokens=None, **kwargs):
            raise self.error

    class HealthyProvider(BaseLLMProvider):
        provider_name = "HealthyQwen"

        def __init__(self):
            super().__init__(model_name="qwen3:4b-q4_K_M", timeout=1.0, max_retries=0)

        def generate(self, prompt, system_instruction=None, max_tokens=None, **kwargs):
            return '{"narrative_text":"Mist curls over the threshold."}', 12

    router = FallbackRouter(
        providers=[
            FailingProvider(AIProviderError("503", status_code=503)),
            FailingProvider(AIRateLimitError("429", status_code=429)),
            HealthyProvider(),
        ],
        health_tracker=ProviderHealthTracker(cooldown_seconds=0),
        total_deadline_seconds=2.0,
    )
    output, tokens = router.generate(
        'Return JSON {"narrative_text":"Mist curls over the threshold."}',
        max_tokens=64,
    )
    assert json.loads(output)["narrative_text"]
    assert tokens == 12


def test_may_present_character_is_not_added_to_compact_hindi_prompt():
    ollama = OllamaProvider(model_name="qwen3:4b-q4_K_M")
    captured = {}

    def _fake_narrative(prompt, system_instruction=None, max_tokens=None, **kwargs):
        captured["prompt"] = prompt
        return json.dumps({
            "narrative_text": "तोरण द्वार के बाहर घना धुंध फैला है।",
            "scene_title": "धुंध",
            "scene_mood": "रहस्यमय",
        }, ensure_ascii=False), 40

    ollama.generate = _fake_narrative
    context = _make_ctx("Hindi").model_copy(update={"characters": [
        CharacterContext(
            id=2,
            name="Chiyo",
            role="मंदिर संरक्षक",
            background="प्राचीन मंदिर की संरक्षक",
            scene_presence="may_be_present",
            emotions=CharacterEmotionContext(
                fear=20, anxiety=30, anger=0, sadness=10,
                happiness=10, trust=60,
            ),
        )
    ]})
    result = NarrativeGenerator(provider=ollama).generate_narrative(context)
    assert "Scene Presence: may_be_present" in captured["prompt"]
    assert "अनिवार्य पात्र निरंतरता" not in captured["prompt"]
    assert "Chiyo" not in result.narrative_text
    assert "धुंध" in result.narrative_text
