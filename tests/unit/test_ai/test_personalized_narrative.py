"""Regression tests for personalized narrative prompts and bounded validation."""

from __future__ import annotations

import json
from typing import Optional, Tuple

import pytest

from backend.app.ai.exceptions import AIProviderError
from backend.app.ai.narrative_generator import (
    NarrativeGenerator,
    build_deterministic_fallback_narrative,
)
from backend.app.ai.prompts.narrative_prompt import build_narrative_user_prompt
from backend.app.ai.providers import BaseLLMProvider, FallbackRouter, ProviderHealthTracker
from backend.app.ai.schemas import (
    CharacterContext,
    CharacterEmotionContext,
    MemoryContext,
    NarrativeBeatContext,
    NarrativeGenerationResult,
    PlayerInputContext,
    SceneContext,
    StoryAIContext,
    StoryRuntimeContext,
)
from backend.app.schemas.story import StoryGenerationBrief


class ScriptedProvider(BaseLLMProvider):
    provider_name = "ScriptedProvider"

    def __init__(self, responses: list[str | Exception], name: str = "scripted") -> None:
        super().__init__(model_name=name)
        self.responses = list(responses)
        self.prompts: list[str] = []

    def generate(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        max_tokens: Optional[int] = None,
        **kwargs,
    ) -> Tuple[str, Optional[int]]:
        self.prompts.append(prompt)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response, 20


def _narrative(text: str, **fields: object) -> str:
    return json.dumps(
        {
            "narrative_text": text,
            "scene_title": "A Different Threshold",
            "scene_location": "Platform Four",
            "scene_mood": "Uneasy",
            "passage_summary": "The selected mystery begins to unfold.",
            "dialogue": [],
            **fields,
        }
    )


def _review(adequate: bool, missing: list[str] | None = None) -> str:
    return json.dumps(
        {
            "adequate": adequate,
            "missing_dimensions": missing or [],
            "feedback": "Make the selected premise drive the scene's central event.",
        }
    )


def make_context(
    *,
    genre: str = "Mystery",
    premise: str | None = "The final train arrives carrying passengers who have forgotten their names.",
    suspense: str = "high",
    language: str = "English",
    turn: int = 0,
    generated_ids: list[int] | None = None,
    current: SceneContext | None = None,
    previous: SceneContext | None = None,
    characters: list[CharacterContext] | None = None,
    memories: list[MemoryContext] | None = None,
    beats: list[NarrativeBeatContext] | None = None,
) -> StoryAIContext:
    return StoryAIContext(
        story_id=31,
        story_title="The Last Arrival",
        story_theme="Memory and departure",
        story_genre=genre,
        story_tone="Suspenseful",
        story_season="Winter",
        story_length="medium",
        story_language=language,
        story_status="active",
        story_generation_brief=StoryGenerationBrief(
            premise=premise,
            setting_name="Platform Four",
            setting_description="A snowbound railway station whose clock advances when no train is present.",
            atmosphere="Isolated, frost-bound, and increasingly uncanny",
            visual_details="Snow-covered tracks and a signal lamp glowing through fog",
            image_description="An empty station under heavy snow, with a single amber signal lamp and an incoming train blurred by fog.",
            suspense_level=suspense,
        ),
        generated_scene_ids=generated_ids or [],
        established_narrative=beats or [],
        current_scene=current or SceneContext(
            id=101,
            story_id=31,
            scene_number=1,
            location="Seeded sanctuary",
            mood="Generic template mood",
            content="A generic envelope waits beside a generic temple bell.",
            is_ending=False,
        ),
        previous_scene=previous,
        runtime=StoryRuntimeContext(
            turn_number=turn,
            yugen_meter=25,
            hidden_variables={},
            world_state={"weather": "snow"},
        ),
        characters=characters or [],
        relevant_memories=memories or [],
        player_input=PlayerInputContext(choice_text="Wait for the arriving train."),
    )


def test_genre_and_premise_change_the_opening_direction() -> None:
    mystery = build_narrative_user_prompt(make_context())
    adventure_context = make_context(
        genre="Adventure",
        premise="Map the paths hidden beneath a forest that moves at dawn.",
    )
    adventure = build_narrative_user_prompt(adventure_context)

    assert "clues drive the scene" in mystery
    assert "exploration, discovery, obstacles" in adventure
    assert "passengers who have forgotten their names" in mystery
    assert "forest that moves at dawn" in adventure
    assert mystery != adventure


def test_suspense_and_image_description_are_explicit_generation_constraints() -> None:
    high_tension = build_narrative_user_prompt(make_context(suspense="high"))
    low_tension = build_narrative_user_prompt(make_context(suspense="low"))

    assert "Tighten pacing through immediate uncertainty" in high_tension
    assert "favor discovery, wonder, and low-stakes curiosity" in low_tension
    assert "single amber signal lamp and an incoming train blurred by fog" in high_tension
    assert high_tension != low_tension


def test_opening_is_reviewed_and_corrected_once_when_it_is_generic() -> None:
    provider = ScriptedProvider(
        [
            _narrative("A traveler enters a quiet room and sees a sealed letter."),
            _review(False, ["premise", "genre", "setting", "image_description"]),
            _narrative(
                "The train arrives before its signal changes, carrying a passenger whose ticket "
                "is stamped with tomorrow's date. As the station clock loses an hour, the traveler "
                "recognizes the passenger's forgotten name as the one erased from their own memory."
            ),
            _review(True),
        ]
    )

    result = NarrativeGenerator(provider=provider).generate_narrative(make_context())

    assert "station clock loses an hour" in result.narrative_text
    assert len(provider.prompts) == 4
    assert "CORRECTION REQUIRED" in provider.prompts[2]
    assert "premise, genre, setting, image_description" in provider.prompts[2]


def test_japanese_language_failure_is_retried_with_language_directive() -> None:
    context = make_context(
        language="Japanese",
        turn=1,
        generated_ids=[101],
    )
    provider = ScriptedProvider(
        [
            _narrative("The snow falls over the empty platform."),
            _narrative("雪が無人のホームに降り積もり、遠い信号灯が霧の中で揺れている。"),
        ]
    )

    result = NarrativeGenerator(provider=provider).generate_narrative(context)

    assert "雪" in result.narrative_text
    assert len(provider.prompts) == 2
    assert "Japanese" in provider.prompts[1]


def test_continuations_keep_the_established_direction_and_character_memories() -> None:
    previous_scene = SceneContext(
        id=101,
        story_id=31,
        scene_number=1,
        location="Platform Four",
        mood="Suspenseful",
        content="The arriving train carried a ticket with tomorrow's date and the protagonist's erased name.",
        is_ending=False,
    )
    current_scene = SceneContext(
        id=102,
        story_id=31,
        scene_number=2,
        location="Seeded western corridor",
        mood="Generic template mood",
        content="A generic photograph waits behind a generic mirror.",
        is_ending=False,
    )
    character = CharacterContext(
        id=8,
        name="Mina",
        role="Station attendant",
        age=29,
        background="She remembers every train but not the passengers.",
        goals=["Keep the final train from departing"],
        fears=["Forgetting her own name"],
        secrets=["She has been listed as a passenger for decades."],
        emotions=CharacterEmotionContext(
            fear=70, anxiety=65, anger=5, sadness=40, happiness=10, trust=25
        ),
    )
    memory = MemoryContext(
        id=12,
        character_id=8,
        character_name="Mina",
        event="Mina hid the timetable showing the protagonist's name.",
        type="player_choice",
        importance=80,
        emotional_weight=20,
        status="normal",
        created_turn=1,
        relevance_score=0.9,
    )
    passenger_memory = MemoryContext(
        id=13,
        character_id=8,
        character_name="Mina",
        event="Mina has been listed as a passenger for decades.",
        type="long_term",
        importance=90,
        emotional_weight=50,
        status="normal",
        created_turn=1,
        relevance_score=0.95,
    )
    context = make_context(
        turn=2,
        generated_ids=[101],
        previous=previous_scene,
        current=current_scene,
        characters=[character],
        memories=[memory, passenger_memory],
        beats=[
            NarrativeBeatContext(
                scene_number=1,
                turn_number=1,
                location="Platform Four",
                summary="The final train carried a ticket stamped with the player's future disappearance.",
            )
        ],
    )

    prompt = build_narrative_user_prompt(context)
    memory_section = prompt.split("=== RELEVANT PAST MEMORIES ===", 1)[1].split("\n===", 1)[0]

    assert "tomorrow's date and the protagonist's erased name" in prompt
    assert "player's future disappearance" in prompt
    assert "She has been listed as a passenger for decades" in prompt
    assert passenger_memory.event in memory_section
    assert memory_section.count(passenger_memory.event) == 1
    assert "Mina hid the timetable showing the protagonist's name" in prompt
    assert "generic photograph waits behind a generic mirror" not in prompt
    assert "Ignore its seeded sample location, mood, and prose" in prompt


def test_provider_fallback_receives_the_same_personalized_prompt() -> None:
    personalized_prompt = build_narrative_user_prompt(make_context())
    first = ScriptedProvider(
        [AIProviderError("temporary outage")],
        name="primary",
    )
    second = ScriptedProvider(['{"ok": true}'], name="fallback")
    router = FallbackRouter(
        providers=[first, second],
        health_tracker=ProviderHealthTracker(cooldown_seconds=0),
    )

    router.generate(personalized_prompt, system_instruction="narrate")

    assert first.prompts == [personalized_prompt]
    assert second.prompts == [personalized_prompt]


def test_provider_failure_does_not_return_a_generic_seed_as_ai_narrative() -> None:
    provider = ScriptedProvider([AIProviderError("provider unavailable")])

    with pytest.raises(AIProviderError, match="provider unavailable"):
        NarrativeGenerator(provider=provider).generate_narrative(make_context(turn=1))

    assert len(provider.prompts) == 1


@pytest.mark.parametrize(
    ("language", "expected_snippet"),
    [
        ("English", "Psychological Thriller"),
        ("Japanese", "サイコスリラー"),
        ("Hindi", "मनोवैज्ञानिक थ्रिलर"),
        ("French", "Thriller psychologique"),
    ],
)
def test_deterministic_fallback_includes_story_context_in_all_languages(
    language: str,
    expected_snippet: str,
) -> None:
    context = make_context(
        genre="Psychological Thriller",
        premise="Every passenger's ticket bears tomorrow's date.",
        language=language,
    )
    res = build_deterministic_fallback_narrative(context, reason="offline")

    assert res.model_name == "deterministic-engine"
    assert res.tokens_used == 0
    assert "The Last Arrival" in res.narrative_text
    assert expected_snippet in res.narrative_text
    if language == "English":
        assert "Every passenger's ticket bears tomorrow's date." in res.narrative_text
    else:
        assert "Every passenger's ticket bears tomorrow's date." not in res.narrative_text


def test_deterministic_fallback_differs_across_distinct_stories() -> None:
    ctx_a = make_context(
        genre="Horror",
        premise="The cedar bell tolls by itself before midnight.",
    )
    ctx_b = make_context(
        genre="Romance",
        premise="Two childhood friends reunite at the lantern bridge.",
    ).model_copy(update={"story_title": "Lanterns of Spring", "story_season": "Spring"})

    res_a = build_deterministic_fallback_narrative(ctx_a)
    res_b = build_deterministic_fallback_narrative(ctx_b)

    assert res_a.narrative_text != res_b.narrative_text
    assert "The Last Arrival" in res_a.narrative_text
    assert "Lanterns of Spring" in res_b.narrative_text


def test_deterministic_fallback_varies_between_opening_transition_and_in_scene() -> None:
    opening_ctx = make_context(
        turn=0,
        premise="A lantern flickers in the cedar mist.",
    )
    opening_res = build_deterministic_fallback_narrative(opening_ctx)
    assert "The Last Arrival" in opening_res.narrative_text
    assert "A lantern flickers in the cedar mist." in opening_res.narrative_text

    prev_scene = SceneContext(
        id=10,
        story_id=31,
        scene_number=1,
        location="Bamboo Clearing",
        mood="Eerie",
        content="Opening scene.",
        is_ending=False,
    )
    next_scene = SceneContext(
        id=11,
        story_id=31,
        scene_number=2,
        location="Sunken Lantern Hollow",
        mood="Suspenseful",
        content="Hollow scene.",
        is_ending=False,
    )
    transition_ctx = make_context(
        turn=1,
        current=next_scene,
        previous=prev_scene,
        premise="A lantern flickers in the cedar mist.",
    )
    transition_res = build_deterministic_fallback_narrative(transition_ctx)
    assert "Bamboo Clearing" in transition_res.narrative_text
    assert "Sunken Lantern Hollow" in transition_res.narrative_text
    assert "A lantern flickers in the cedar mist." not in transition_res.narrative_text

    in_scene_ctx = make_context(
        turn=2,
        current=next_scene,
        previous=None,
        premise="A lantern flickers in the cedar mist.",
    )
    in_scene_res = build_deterministic_fallback_narrative(in_scene_ctx)
    assert "Sunken Lantern Hollow" in in_scene_res.narrative_text
    assert transition_res.narrative_text != in_scene_res.narrative_text
    assert "A lantern flickers in the cedar mist." not in in_scene_res.narrative_text


def test_unrelated_generic_continuation_triggers_title_corrective_retry() -> None:
    provider = ScriptedProvider(
        [
            _narrative(
                "A quiet bell rings in the cedar mist while shadows gather along the floor.",
                passage_summary="Shadows gather near the bell.",
            ),
            _narrative(
                "The stationmaster unlocks the signal logbook, revealing that the last train was diverted to an abandoned siding.",
                passage_summary="The diverted last train is traced to an abandoned siding.",
            ),
        ]
    )
    ctx = make_context(
        turn=1,
        generated_ids=[10],
        current=SceneContext(
            id=11,
            story_id=31,
            scene_number=2,
            location="Old Signal Box",
            mood="Tense",
            content="Platform investigation.",
            is_ending=False,
        ),
    ).model_copy(update={"story_title": "The Last Train Never Arrived", "player_input": None})

    result = NarrativeGenerator(provider=provider).generate_narrative(ctx)
    assert len(provider.prompts) == 2
    assert "CORRECTION REQUIRED" in provider.prompts[1]
    assert "The Last Train Never Arrived" in provider.prompts[1]
    assert "train" in result.narrative_text.lower()


def test_fragmentary_filler_narrative_triggers_quality_retry() -> None:
    from backend.app.ai.exceptions import AIResponseValidationError

    provider = ScriptedProvider(
        [
            _narrative("Mist lingers."),
            _narrative(
                "The stationmaster checks the frozen clock and admits the last train never left the tunnel."
            ),
        ]
    )
    ctx = make_context(
        turn=1,
        generated_ids=[10],
        current=SceneContext(
            id=11,
            story_id=31,
            scene_number=2,
            location="Silent Station Platform",
            mood="Tense",
            content="Opening scene.",
            is_ending=False,
        ),
    ).model_copy(update={"story_title": "The Last Train Never Arrived", "player_input": None})

    result = NarrativeGenerator(provider=provider).generate_narrative(ctx)
    assert len(provider.prompts) == 2
    assert "QUALITY CORRECTION" in provider.prompts[1]
    assert "tunnel" in result.narrative_text.lower()

    # If retries are exhausted and output remains fragmentary, raise validation error
    bad_provider = ScriptedProvider([_narrative("Silence."), _narrative("Cold mist.")])
    with pytest.raises(AIResponseValidationError, match="too brief or fragmentary"):
        NarrativeGenerator(provider=bad_provider, max_retries=1).generate_narrative(ctx)


def test_ollama_narrative_provider_is_not_clamped_to_12s_cloud_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.ai.providers import OllamaProvider, get_default_provider

    monkeypatch.setenv("AI_PROVIDER", "ollama")
    monkeypatch.delenv("AI_FALLBACK_PROVIDERS", raising=False)
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3:4b-q4_K_M")

    provider = get_default_provider(task_type="narrative")
    assert isinstance(provider, OllamaProvider)
    assert provider.timeout >= 120.0


def test_deterministic_fallback_preserves_scene_content_adds_dialogue_and_plural_grammar() -> None:
    ctx = make_context(
        turn=0,
        premise="At 11:42 PM, the final mountain express vanished between two tunnels.",
        current=SceneContext(
            id=10,
            story_id=31,
            scene_number=1,
            location="Silent Station Platform",
            mood="Suspenseful",
            content="At 11:42 PM, the final mountain express vanished between two tunnels. An unmanned lantern glows on Platform Four.",
            is_ending=False,
        ),
        characters=[
            CharacterContext(
                id=1,
                name="The Stationmaster",
                role="Keeper",
                background="Station keeper.",
                emotions=CharacterEmotionContext(
                    fear=0, anxiety=0, anger=0, sadness=0, happiness=50, trust=50
                ),
                scene_presence="present",
            ),
            CharacterContext(
                id=2,
                name="Minato",
                role="Traveler",
                background="Traveler.",
                emotions=CharacterEmotionContext(
                    fear=0, anxiety=0, anger=0, sadness=0, happiness=50, trust=50
                ),
                scene_presence="present",
            ),
        ],
    )
    res = build_deterministic_fallback_narrative(ctx, reason="offline")
    assert "final mountain express vanished" in res.narrative_text
    assert "the atmosphere remains" not in res.narrative_text.lower()
    assert len(res.dialogue) == 1
    assert res.dialogue[0].character_name == "The Stationmaster"

    # Without scaffold, plural characters use plural verb agreement ("and ... watch")
    ctx_no_scaffold = ctx.model_copy(
        update={
            "runtime": StoryRuntimeContext(story_id=31, turn_number=2, current_scene_id=11, yugen_meter=50),
            "generated_scene_ids": [11],
            "current_scene": SceneContext(
                id=11,
                story_id=31,
                scene_number=2,
                location="Old Signal Box",
                mood="Tense",
                content="Signal box logbook.",
                is_ending=False,
            ),
        }
    )
    res_plural = build_deterministic_fallback_narrative(ctx_no_scaffold, reason="offline")
    assert "The Stationmaster and Minato watch closely" in res_plural.narrative_text


def test_narrative_plan_mystery_pacing_in_prompts_and_ending_fallback() -> None:
    from backend.app.ai.prompts.narrative_prompt import build_narrative_user_prompt
    from backend.app.schemas.story import MysteryTruthPlan, StoryNarrativePlan

    plan = StoryNarrativePlan(
        central_concept="'The Last Train Never Arrived' — midnight train disappearance.",
        main_conflict="The Stationmaster altered the signal log before you arrived.",
        protagonist_objective="Uncover why the express was diverted.",
        character_motivations=["The Stationmaster: protect Minato from the inquiry"],
        climax_goal="Confront The Stationmaster with the original logbook.",
        resolution_goal="Reveal the diversion and its human cost.",
        character_fates="The Stationmaster accepts responsibility while Minato steps onto the dawn platform.",
        mystery_truth=MysteryTruthPlan(
            central_question="Why did the 11:42 express never arrive at Silent Station?",
            actual_truth="The Stationmaster diverted the train to an abandoned siding to stop a sabotage attempt.",
            underlying_cause="An anonymous threat aimed at Minato's carriage.",
            responsible_character_or_force="The Stationmaster",
            motive="Keep Minato alive without triggering panic.",
            important_clues=["Altered signal log", "Rust on the north switch"],
            clue_revelations=["The switch was thrown manually from inside the station."],
            final_revelation="The Stationmaster threw the north switch at 11:40 PM to save Minato from the sabotaged bridge.",
            resolution_consequences="With the truth revealed, the bridge is inspected and The Stationmaster faces the board.",
        ),
    )

    opening_ctx = make_context(turn=0, premise="The midnight express vanished.").model_copy(
        update={
            "story_generation_brief": StoryGenerationBrief(
                premise="The midnight express vanished.",
                setting_name="Silent Station",
                setting_description="Foggy platform.",
                narrative_plan=plan,
            )
        }
    )
    opening_prompt = build_narrative_user_prompt(opening_ctx)
    assert "PERSISTENT STORY PLAN" in opening_prompt
    assert "OPENING PACING RULE" in opening_prompt
    assert "MYSTERY ENDING REVELATION" not in opening_prompt
    assert plan.mystery_truth.final_revelation not in opening_prompt

    ending_ctx = opening_ctx.model_copy(
        update={
            "runtime": StoryRuntimeContext(story_id=31, turn_number=4, current_scene_id=99, yugen_meter=40),
            "current_scene": SceneContext(
                id=99,
                story_id=31,
                scene_number=5,
                location="Signal Tower",
                mood="Revealed",
                content="Final chamber.",
                is_ending=True,
            ),
        }
    )
    ending_prompt = build_narrative_user_prompt(ending_ctx)
    assert "ENDING OUTCOME — DISCOVER THE TRUTH" in ending_prompt
    assert plan.mystery_truth.final_revelation in ending_prompt

    ending_fallback = build_deterministic_fallback_narrative(ending_ctx, reason="offline")
    assert plan.mystery_truth.final_revelation in ending_fallback.narrative_text
    assert plan.mystery_truth.resolution_consequences in ending_fallback.narrative_text

    # Keep secret hidden: neither AI prompt nor deterministic fallback may reveal the truth
    hide_ctx = ending_ctx.model_copy(
        update={
            "runtime": StoryRuntimeContext(
                story_id=31,
                turn_number=4,
                current_scene_id=99,
                yugen_meter=80,
                hidden_variables={"sanctuary_bound": True},
            ),
        }
    )
    hide_prompt = build_narrative_user_prompt(hide_ctx)
    assert "KEEP SECRET HIDDEN" in hide_prompt
    assert plan.mystery_truth.final_revelation not in hide_prompt
    assert plan.mystery_truth.actual_truth not in hide_prompt
    hide_fallback = build_deterministic_fallback_narrative(hide_ctx, reason="offline")
    assert plan.mystery_truth.final_revelation not in hide_fallback.narrative_text
    assert plan.mystery_truth.actual_truth not in hide_fallback.narrative_text

    # Leave unfinished: neither AI prompt nor deterministic fallback may disclose the full truth
    unfinished_ctx = ending_ctx.model_copy(
        update={
            "runtime": StoryRuntimeContext(
                story_id=31,
                turn_number=4,
                current_scene_id=99,
                yugen_meter=50,
                hidden_variables={"journey_concluded": True},
            ),
        }
    )
    unfinished_prompt = build_narrative_user_prompt(unfinished_ctx)
    assert "LEAVE MYSTERY UNFINISHED" in unfinished_prompt
    assert plan.mystery_truth.final_revelation not in unfinished_prompt
    assert plan.mystery_truth.actual_truth not in unfinished_prompt
    unfinished_fallback = build_deterministic_fallback_narrative(unfinished_ctx, reason="offline")
    assert plan.mystery_truth.final_revelation not in unfinished_fallback.narrative_text
    assert plan.mystery_truth.actual_truth not in unfinished_fallback.narrative_text
    assert len({ending_fallback.narrative_text, hide_fallback.narrative_text, unfinished_fallback.narrative_text}) == 3


def test_local_opening_skips_redundant_final_personalization_review() -> None:
    from backend.app.ai.providers import OllamaProvider

    class LocalScriptedOllama(OllamaProvider):
        def __init__(self, responses: list[str]) -> None:
            super().__init__(model_name="qwen3:4b-q4_K_M")
            self.responses = list(responses)
            self.prompts: list[str] = []

        def generate(self, prompt: str, system_instruction=None, max_tokens=None, **kwargs):
            self.prompts.append(prompt)
            return self.responses.pop(0), 20

    provider = LocalScriptedOllama(
        [
            _narrative("A traveler enters a quiet room and sees a sealed letter."),
            _review(False, ["premise"]),
            _narrative(
                "The train arrives before its signal changes, carrying a passenger whose ticket "
                "is stamped with tomorrow's date. As the station clock loses an hour, the traveler "
                "recognizes the passenger's forgotten name as the one erased from their own memory."
            ),
        ]
    )

    result = NarrativeGenerator(provider=provider).generate_narrative(make_context())

    assert "station clock loses an hour" in result.narrative_text
    assert len(provider.prompts) == 3


def test_hindi_character_names_from_language_guard_pass_continuity() -> None:
    characters = [
        CharacterContext(
            id=1,
            name="Mei Lin",
            role="Witness",
            background="Returned to the station.",
            emotions=CharacterEmotionContext(
                fear=20, anxiety=30, anger=0, sadness=10, happiness=0, trust=40
            ),
            scene_presence="present",
        ),
        CharacterContext(
            id=2,
            name="Julian Reed",
            role="Station guard",
            background="Kept the old map.",
            emotions=CharacterEmotionContext(
                fear=10, anxiety=20, anger=15, sadness=10, happiness=0, trust=30
            ),
            scene_presence="present",
        ),
    ]
    ctx = make_context(
        language="Hindi",
        turn=1,
        generated_ids=[101],
        characters=characters,
    )
    hindi_text = (
        "धुंध से भरे प्लेटफ़ॉर्म पर मेई लिन ने जूलियन रीड की ओर देखा और पुराने नक्शे के बारे में पूछा। "
        "जूलियन रीड ने शांत स्वर में उत्तर दिया कि अंतिम गाड़ी का समय बदल चुका है।"
    )
    provider = ScriptedProvider([_narrative(hindi_text, present_character_ids=[1, 2])])

    result = NarrativeGenerator(provider=provider).generate_narrative(ctx)

    assert "मेई लिन" in result.narrative_text
    assert "जूलियन रीड" in result.narrative_text
    assert len(provider.prompts) == 1


def test_opening_preserves_initial_ai_narrative_when_personalization_correction_times_out() -> None:
    from backend.app.ai.exceptions import AITimeoutError

    initial_text = (
        "Snow drifts across Platform Four as the station clock ticks backward, "
        "and the arriving train's headlamp pierces the fog with a passenger holding a blank ticket."
    )
    provider = ScriptedProvider(
        [
            _narrative(initial_text),
            _review(False, ["premise"]),
            AITimeoutError("Correction call timed out"),
        ]
    )

    result = NarrativeGenerator(provider=provider).generate_narrative(make_context())

    assert result.narrative_text == initial_text
    assert len(provider.prompts) == 3


def test_local_opening_skips_extra_review_when_initial_generation_exceeds_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.ai import narrative_generator as ng
    from backend.app.ai.providers import OllamaProvider

    initial_text = (
        "Snow drifts across Platform Four as the station clock ticks backward, "
        "and the arriving train's headlamp pierces the fog with a passenger holding a blank ticket."
    )

    class SlowLocalOllama(OllamaProvider):
        def __init__(self) -> None:
            super().__init__(model_name="qwen3:4b-q4_K_M")
            self.calls = 0

        def generate(self, prompt: str, system_instruction=None, max_tokens=None, **kwargs):
            self.calls += 1
            return _narrative(initial_text), 20

    ticks = iter([0.0, 120.0, 120.0, 120.0])
    monkeypatch.setattr(ng.time, "perf_counter", lambda: next(ticks, 120.0))

    provider = SlowLocalOllama()
    result = NarrativeGenerator(provider=provider).generate_narrative(make_context())

    assert result.narrative_text == initial_text
    assert provider.calls == 1
