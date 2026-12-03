"""Regression tests for personalized narrative prompts and bounded validation."""

from __future__ import annotations

import json
from typing import Optional, Tuple

import pytest

from backend.app.ai.exceptions import AIProviderError
from backend.app.ai.narrative_generator import NarrativeGenerator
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
