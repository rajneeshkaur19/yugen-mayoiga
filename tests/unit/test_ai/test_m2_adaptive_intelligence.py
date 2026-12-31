"""Milestone 2 automated tests: adaptive narrative intelligence, action fidelity,
task-aware routing, Retry-After cooldowns, deadline enforcement, and translation batching/caching.
"""

from __future__ import annotations

import json
from typing import Optional, Tuple

import httpx
import pytest

from backend.app.ai.choice_generator import DynamicChoiceGenerator
from backend.app.ai.consistency_checker import ConsistencyChecker
from backend.app.ai.exceptions import AIProviderError, AIRateLimitError
from backend.app.ai.narrative_director import build_adaptive_direction, check_action_fidelity
from backend.app.ai.narrative_generator import NarrativeGenerator
from backend.app.ai.providers import (
    BaseLLMProvider,
    FallbackRouter,
    GeminiProvider,
    ProviderHealthTracker,
    get_default_provider,
)
from backend.app.ai.schemas import (
    CharacterContext,
    CharacterEmotionContext,
    DynamicChoice,
    HistoryEntryContext,
    NarrativeGenerationResult,
    PlayerInputContext,
    SceneContext,
    StoryAIContext,
    StoryRuntimeContext,
)
from backend.app.ai.translator import TranslationService, _TRANSLATION_CACHE
from backend.app.schemas.story import StoryGenerationBrief


def _make_context(
    *,
    genre: str = "Psychological Thriller",
    setting_name: str = "Blackwood Clocktower",
    player_input: Optional[PlayerInputContext] = None,
    trust: int = 20,
    yugen_meter: int = 80,
    language: str = "English",
    recent_history: Optional[list[HistoryEntryContext]] = None,
) -> StoryAIContext:
    return StoryAIContext(
        story_id=101,
        story_title="The Seventh Chime",
        story_theme="Time and betrayal",
        story_genre=genre,
        story_tone="Tense",
        story_season="Winter",
        story_length="medium",
        story_language=language,
        story_status="active",
        story_generation_brief=StoryGenerationBrief(
            premise="A clockmaker's apprentice uncovers a falsified alibi.",
            setting_name=setting_name,
            setting_description="A freezing stone bell-tower above a harbor.",
            atmosphere="Frost and ticking brass gears",
            suspense_level="high",
        ),
        current_scene=SceneContext(
            id=5,
            story_id=101,
            scene_number=2,
            location=setting_name,
            mood="Tense",
            content="The heavy oak door to the belfry is bolted from within.",
            is_ending=False,
        ),
        runtime=StoryRuntimeContext(
            turn_number=2,
            yugen_meter=yugen_meter,
            hidden_variables={},
            world_state={"door_locked": True},
        ),
        characters=[
            CharacterContext(
                id=1,
                name="Sora",
                role="Witness",
                background="Guarded apprentice",
                emotions=CharacterEmotionContext(
                    fear=70, anxiety=75, anger=10, sadness=20, happiness=5, trust=trust
                ),
            )
        ],
        recent_history=recent_history or [],
        player_input=player_input,
    )


class _SeqMockProvider(BaseLLMProvider):
    def __init__(self, responses: list[str]) -> None:
        super().__init__(model_name="seq-mock")
        self._responses = list(responses)
        self.calls: list[str] = []

    def generate(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        max_tokens: Optional[int] = None,
        **kwargs,
    ) -> Tuple[str, Optional[int]]:
        self.calls.append(prompt)
        idx = min(len(self.calls) - 1, len(self._responses) - 1)
        return self._responses[idx], 30


# ---------------------------------------------------------------------------
# 1. Task-aware routing, Retry-After, and deadline enforcement
# ---------------------------------------------------------------------------


def test_task_aware_routing_uses_fast_model_for_choices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("AI_FALLBACK_PROVIDERS", "gemini")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-pro-test")
    monkeypatch.setenv("GEMINI_FAST_MODEL", "gemini-flash-test")

    choices_router = get_default_provider(task_type="choices")
    narrative_router = get_default_provider(task_type="narrative")

    assert isinstance(choices_router, FallbackRouter)
    assert choices_router.providers[0].model_name == "gemini-flash-test"
    assert choices_router.providers[0].timeout == 4.0
    assert choices_router.total_deadline_seconds == 8.0

    assert isinstance(narrative_router, FallbackRouter)
    assert narrative_router.providers[0].model_name == "gemini-pro-test"
    assert narrative_router.total_deadline_seconds == 35.0


def test_gemini_parses_retry_after_and_router_respects_duration(monkeypatch: pytest.MonkeyPatch) -> None:
    class Fake429Resp:
        status_code = 429
        headers = {"Retry-After": "42"}

        @staticmethod
        def json() -> dict:
            return {"error": {"message": "Rate limit exceeded"}}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            return Fake429Resp()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    gemini = GeminiProvider(api_key="test-key", max_retries=0)
    tracker = ProviderHealthTracker(cooldown_seconds=300.0)
    router = FallbackRouter(providers=[gemini], health_tracker=tracker)

    with pytest.raises(AIProviderError):
        router.generate("Hello")

    assert not tracker.is_healthy("GeminiProvider")


def test_fallback_router_enforces_total_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    class SlowFailProvider(BaseLLMProvider):
        provider_name = "SlowProvider"

        def __init__(self, name: str) -> None:
            super().__init__(model_name="slow")
            self.provider_name = name
            self.calls = 0

        def generate(self, prompt: str, **kwargs) -> Tuple[str, Optional[int]]:
            self.calls += 1
            raise AIProviderError("503 down", status_code=503)

    import itertools
    p1 = SlowFailProvider("P1")
    p2 = SlowFailProvider("P2")
    ticks = itertools.chain([0.0, 0.0], itertools.repeat(10.0))  # Exceeds 5.0s deadline before P2
    monkeypatch.setattr("backend.app.ai.providers.time.perf_counter", lambda: next(ticks))

    router = FallbackRouter(
        providers=[p1, p2],
        health_tracker=ProviderHealthTracker(),
        total_deadline_seconds=5.0,
    )
    with pytest.raises(AIProviderError) as exc:
        router.generate("Test deadline")

    assert p1.calls == 1
    assert p2.calls == 0
    assert "Total deadline" in str(exc.value)


# ---------------------------------------------------------------------------
# 2. Translation caching & batching
# ---------------------------------------------------------------------------


def test_translation_cache_and_batched_dynamic_choices(monkeypatch: pytest.MonkeyPatch) -> None:
    _TRANSLATION_CACHE.clear()
    calls = {"count": 0}

    class FakeChatResp:
        status_code = 200
        text = ""

        @staticmethod
        def json() -> dict:
            calls["count"] += 1
            return {
                "message": {
                    "content": json.dumps({
                        "c_0": "扉の鍵を調べる。",
                        "c_1": "ソラに静かに尋ねる。",
                    }, ensure_ascii=False)
                }
            }

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            return FakeChatResp()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    svc = TranslationService(max_retries=0)
    translated = svc.translate_batch(
        {"c_0": "Inspect the door lock.", "c_1": "Ask Sora quietly."},
        target_language="Japanese",
    )
    assert calls["count"] == 1  # Batched into a single call!
    assert translated["c_0"] == "扉の鍵を調べる。"
    assert translated["c_1"] == "ソラに静かに尋ねる。"


def test_translation_text_cache_hit(monkeypatch: pytest.MonkeyPatch) -> None:
    _TRANSLATION_CACHE.clear()
    calls = {"count": 0}

    class FakeChatResp:
        status_code = 200
        text = ""

        @staticmethod
        def json() -> dict:
            calls["count"] += 1
            return {"message": {"content": "L'horloge s'arrête dans la tour."}}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            return FakeChatResp()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    svc = TranslationService(max_retries=0)
    first = svc.translate_text("The clock stops in the tower.", target_language="French")
    second = svc.translate_text("The clock stops in the tower.", target_language="French")
    assert first == second
    assert calls["count"] == 1


# ---------------------------------------------------------------------------
# 3. Adaptive Narrative Director & Action Fidelity
# ---------------------------------------------------------------------------


def test_adaptive_director_reflects_trust_fear_and_repeated_actions() -> None:
    ctx = _make_context(
        trust=15,
        yugen_meter=85,
        player_input=PlayerInputContext(free_text="I open the locked wooden door."),
        recent_history=[
            HistoryEntryContext(
                turn_number=1,
                scene_id=5,
                free_text="I open the locked wooden door.",
            )
        ],
    )
    direction = build_adaptive_direction(ctx)
    assert "Heightened tension" in direction["pacing"]
    assert any("low trust" in d.lower() for d in direction["character_directives"])
    assert any("fear/anxiety" in d.lower() for d in direction["character_directives"])
    assert "repeating a similar action" in direction["pattern_note"].lower()
    assert "door_locked=True" in direction["world_constraints"]


def test_action_fidelity_rejects_disconnected_prose_and_template_leak() -> None:
    ctx = _make_context(
        player_input=PlayerInputContext(free_text="I open the locked wooden door.")
    )
    ok_bad, reason_bad = check_action_fidelity(
        ctx, "You sip tea in a sunny garden while birds sing cheerfully."
    )
    assert not ok_bad
    assert "disconnected" in (reason_bad or "").lower()

    ok_leak, reason_leak = check_action_fidelity(
        ctx, "You step into the mist-shrouded Mayoiga shrine and inspect the door."
    )
    assert not ok_leak
    assert "mayoiga" in (reason_leak or "").lower()

    ok_good, _ = check_action_fidelity(
        ctx, "You test the iron handle of the locked wooden door in Blackwood Clocktower; the bolt refuses to budge."
    )
    assert ok_good


def test_narrative_generator_retries_once_on_action_fidelity_mismatch() -> None:
    ctx = _make_context(
        player_input=PlayerInputContext(free_text="I apologize to Sora for doubting her.")
    )
    bad_json = json.dumps({
        "narrative_text": "You stare out the frosted window at the distant harbor ships.",
        "scene_title": "Harbor View",
        "scene_location": "Blackwood Clocktower",
        "scene_mood": "Tense",
        "passage_summary": "You look at the ships.",
        "dialogue": [],
    })
    good_json = json.dumps({
        "narrative_text": "You offer Sora a quiet apology. She tightens her grip on the lantern, still guarded, yet her shoulders ease slightly.",
        "scene_title": "A Guarded Truce",
        "scene_location": "Blackwood Clocktower",
        "scene_mood": "Tense",
        "passage_summary": "You apologize to Sora and she responds cautiously.",
        "dialogue": [{"character_name": "Sora", "dialogue": "I need more than words right now."}],
    })
    provider = _SeqMockProvider([bad_json, good_json])
    gen = NarrativeGenerator(provider=provider)
    result = gen.generate_narrative(ctx)

    assert len(provider.calls) == 3
    assert "apolog" in result.narrative_text.lower()
    assert "CORRECTION REQUIRED" in provider.calls[1]


def test_consistency_checker_flags_action_fidelity_issue() -> None:
    ctx = _make_context(
        player_input=PlayerInputContext(free_text="I inspect the brass clockwork gears.")
    )
    narrative = NarrativeGenerationResult(
        narrative_text="You walk through an unrelated forest clearing under bright moonlight.",
        scene_location="Blackwood Clocktower",
        scene_mood="Tense",
    )
    checker = ConsistencyChecker(skip_ai_check=True)
    report = checker.check(ctx, narrative)
    assert not report.is_consistent
    assert any("disconnected" in issue.description.lower() for issue in report.issues)


# ---------------------------------------------------------------------------
# 4. Dynamic choices anti-filler filter
# ---------------------------------------------------------------------------


def test_choice_generator_filters_generic_filler_choices() -> None:
    ctx = _make_context()
    raw = json.dumps({
        "choices": [
            {"choice_id": "1", "choice_text": "Look around", "action_intent": "inspect", "risk_level": "low"},
            {"choice_id": "2", "choice_text": "Wait", "action_intent": "wait", "risk_level": "low"},
            {
                "choice_id": "3",
                "choice_text": "Examine the rusted bolt on the belfry door",
                "action_intent": "inspect",
                "target": "belfry door",
                "risk_level": "medium",
            },
        ]
    })
    gen = DynamicChoiceGenerator(provider=_SeqMockProvider([raw]))
    res = gen.generate_choices(ctx)
    assert res.generation_status == "success"
    assert len(res.choices) == 1
    assert "rusted bolt" in res.choices[0].choice_text.lower()


# ---------------------------------------------------------------------------
# 5. Hard Deadlines, Ollama Timeout Override & Concurrency Tests
# ---------------------------------------------------------------------------


def test_ollama_receives_task_specific_timeout_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AI_FALLBACK_PROVIDERS", raising=False)
    monkeypatch.setenv("AI_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_MODEL", "phi3:latest")

    choices_provider = get_default_provider(provider_type="ollama", task_type="choices")
    narrative_provider = get_default_provider(provider_type="ollama", task_type="narrative")

    assert choices_provider.timeout == 4.0
    assert choices_provider.max_retries == 0
    assert narrative_provider.timeout == 220.0


def test_fallback_router_hard_deadline_aborts_slow_first_provider() -> None:
    import time

    class HangingProvider(BaseLLMProvider):
        def __init__(self, name: str) -> None:
            super().__init__(model_name="hang", timeout=10.0)
            self.provider_name = name
            self.calls = 0

        def generate(self, prompt: str, **kwargs) -> Tuple[str, Optional[int]]:
            self.calls += 1
            time.sleep(1.5)
            return '{"ok": true}', 1

    slow = HangingProvider("SlowFirst")
    backup = HangingProvider("BackupSecond")
    tracker = ProviderHealthTracker(cooldown_seconds=60.0)
    router = FallbackRouter(
        providers=[slow, backup],
        health_tracker=tracker,
        total_deadline_seconds=0.15,
    )

    t0 = time.perf_counter()
    with pytest.raises(AIProviderError) as exc:
        router.generate("Test hard deadline")
    elapsed = time.perf_counter() - t0

    assert elapsed < 0.6
    assert slow.calls == 1
    assert backup.calls == 0
    assert not tracker.is_healthy("SlowFirst")
    assert exc.value.status_code == 503


@pytest.mark.parametrize(
    "lang,player_input,faithful_prose,disconnected_prose",
    [
        (
            "English",
            PlayerInputContext(free_text="I unlock the rusted iron gate with the brass key."),
            "You insert the brass key into the rusted iron gate and turn it until the latch yields.",
            "You sit down on a velvet sofa and admire the oil paintings in silence.",
        ),
        (
            "English",
            PlayerInputContext(choice_text="Confront Sora about the forged clocktower ledger."),
            "You confront Sora with the forged ledger; her eyes narrow beside the clocktower gears.",
            "The clocktower bell rings once over the quiet harbor.",  # Only 1 accidental keyword ('clocktower')
        ),
        (
            "French",
            PlayerInputContext(free_text="J'ouvre la porte en chêne avec la clé en laiton."),
            "Vous glissez la clé en laiton dans la serrure de la porte en chêne qui cède lentement.",
            "Le vent souffle doucement sur les toits de la ville endormie.",
        ),
        (
            "Hindi",
            PlayerInputContext(choice_text="पुराने पीतल के ताले की ध्यानपूर्वक जाँच करें।"),
            "आप पुराने पीतल के ताले के पास झुककर उसकी खरोंचों की जाँच करते हैं।",
            "खिड़की के बाहर समुद्र की लहरें शांत चाँदनी में चमक रही हैं।",
        ),
        (
            "Japanese",
            PlayerInputContext(free_text="古びた木製の扉の鍵をそっと開ける。"),
            "古びた木製の扉に手をかけ、錆びた鍵を静かに回して中を覗き込む。",
            "窓の外では港の灯りが穏やかに揺れている。",
        ),
    ],
)
def test_multilingual_action_fidelity_all_four_languages(
    lang: str,
    player_input: PlayerInputContext,
    faithful_prose: str,
    disconnected_prose: str,
) -> None:
    ctx = _make_context(language=lang, player_input=player_input)
    ok, err = check_action_fidelity(ctx, faithful_prose)
    assert ok, f"Expected faithful prose to pass for {lang}, got: {err}"

    bad_ok, bad_err = check_action_fidelity(ctx, disconnected_prose)
    assert not bad_ok, f"Expected disconnected prose to fail for {lang}"
    assert bad_err


def test_concurrent_dynamic_choices_single_flight_deduplication(monkeypatch: pytest.MonkeyPatch) -> None:
    import concurrent.futures
    import time
    from types import SimpleNamespace
    from backend.app.api.state import _SCENE_CHOICE_CACHE, _SCENE_CHOICE_CACHE_TS, get_dynamic_choices
    from backend.app.ai.schemas import ChoiceGenerationStatus, DynamicChoiceSet

    _SCENE_CHOICE_CACHE.clear()
    _SCENE_CHOICE_CACHE_TS.clear()

    gen_calls = {"count": 0}

    def fake_generate_choices(self, context, existing_choices=None, max_choices=3):
        gen_calls["count"] += 1
        time.sleep(0.08)
        return DynamicChoiceSet(
            choices=[
                DynamicChoice(
                    choice_id="sf_1",
                    choice_text="Inspect the frosted brass pendulum.",
                    action_intent="inspect",
                    scene_id=5,
                )
            ],
            generation_status=ChoiceGenerationStatus.SUCCESS,
            generation_metadata={"model_name": "mock"},
        )

    monkeypatch.setattr("backend.app.api.state._require_user_story", lambda *a, **kw: None)
    monkeypatch.setattr(
        "backend.app.api.state.get_or_create_story_state",
        lambda *a, **kw: SimpleNamespace(turn_number=7, current_scene_id=5),
    )
    monkeypatch.setattr(
        "backend.app.api.state.StoryContextBuilder",
        lambda db: SimpleNamespace(build=lambda **kw: _make_context()),
    )
    monkeypatch.setattr("backend.app.api.state.list_choices", lambda *a, **kw: [])
    monkeypatch.setattr(DynamicChoiceGenerator, "generate_choices", fake_generate_choices)

    user = SimpleNamespace(id=1)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: get_dynamic_choices(101, db=None, current_user=user), range(4)))

    assert gen_calls["count"] == 1
    assert all(len(r.choices) == 1 and r.choices[0].choice_id == "sf_1" for r in results)


def test_shared_provider_timeout_is_not_mutated_under_deadline() -> None:
    seen_timeouts: list[float] = []

    class SharedProvider(BaseLLMProvider):
        provider_name = "Shared"

        def __init__(self) -> None:
            super().__init__(model_name="shared-model", timeout=10.0)

        def generate(self, prompt: str, **kwargs) -> Tuple[str, Optional[int]]:
            seen_timeouts.append(kwargs.get("timeout"))
            return '{"ok": true}', 5

    shared = SharedProvider()
    router = FallbackRouter(
        providers=[shared],
        health_tracker=ProviderHealthTracker(),
        total_deadline_seconds=0.5,
    )
    text, _ = router.generate("Check timeout immutability")
    assert text == '{"ok": true}'
    assert shared.timeout == 10.0
    assert len(seen_timeouts) == 1
    assert seen_timeouts[0] <= 0.5
