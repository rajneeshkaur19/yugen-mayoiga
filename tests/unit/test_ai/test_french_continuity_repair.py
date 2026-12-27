"""Offline regression tests for French story continuity & established-character preservation.

All tests use mocked LLM providers and deterministic fixtures — no live AI or DB calls.
"""

from __future__ import annotations

import json
from typing import Any, Optional, Tuple

import pytest

from backend.app.ai.consistency_checker import ConsistencyChecker
from backend.app.ai.exceptions import AIResponseValidationError
from backend.app.ai.language_guard import validate_output_language
from backend.app.ai.narrative_generator import NarrativeGenerator
from backend.app.ai.providers import BaseLLMProvider
from backend.app.ai.schemas import (
    CharacterContext,
    CharacterEmotionContext,
    IssueCategory,
    MemoryContext,
    NarrativeGenerationResult,
    PlayerInputContext,
    SceneContext,
    StoryAIContext,
    StoryRuntimeContext,
)


class SequenceMockProvider(BaseLLMProvider):
    """Deterministic mock provider returning a sequence of configured responses."""

    def __init__(
        self,
        responses: list[str],
        model_name: str = "mock-qwen3",
        metadata_sequence: Optional[list[dict[str, Any]]] = None,
    ) -> None:
        super().__init__(model_name=model_name)
        self._responses = list(responses)
        self._metadata_sequence = list(metadata_sequence or [])
        self.prompts: list[str] = []
        self.max_tokens_history: list[Optional[int]] = []
        self.last_response_metadata: dict[str, Any] = {}

    def generate(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        max_tokens: Optional[int] = None,
    ) -> Tuple[str, Optional[int]]:
        self.prompts.append(prompt)
        self.max_tokens_history.append(max_tokens)
        if self._metadata_sequence:
            self.last_response_metadata = self._metadata_sequence.pop(0)
        else:
            self.last_response_metadata = {}
        if not self._responses:
            raise AssertionError("SequenceMockProvider exhausted all configured responses.")
        return self._responses.pop(0), 64


def _make_french_lighthouse_context(
    *,
    char_name: str = "Lucie",
    scene_presence: str = "required",
    world_state: Optional[dict[str, Any]] = None,
) -> StoryAIContext:
    """Build deterministic French continuity fixture matching EVAL-166..170."""
    return StoryAIContext(
        story_id=166,
        story_title="Le Phare des Brumes",
        story_genre="Psychological Thriller",
        story_theme="Les secrets engloutis du gardien",
        story_tone="Tense",
        story_season="Autumn",
        story_length="medium",
        story_status="in_progress",
        story_language="French",
        runtime=StoryRuntimeContext(
            turn_number=3,
            yugen_meter=55,
            hidden_variables={},
            world_state=world_state
            if world_state is not None
            else {"beacon_lit": False, "storm_level": "severe", "has_brass_key": True},
        ),
        current_scene=SceneContext(
            id=1,
            story_id=9001,
            scene_number=3,
            location="La Salle de Veille",
            mood="Oppressant",
            content=(
                "La pluie fouette les vitres de la lanterne. "
                "Un journal de bord ouvert repose près d'une clé en laiton."
            ),
            is_ending=False,
        ),
        characters=[
            CharacterContext(
                id=1,
                name=char_name,
                role="Enquêtrice",
                background="Une archiviste venue enquêter sur la disparition du dernier gardien.",
                emotions=CharacterEmotionContext(
                    fear=30,
                    anxiety=35,
                    anger=5,
                    sadness=20,
                    happiness=10,
                    trust=55,
                ),
                scene_presence=scene_presence,
            )
        ],
        relevant_memories=[
            MemoryContext(
                id=1,
                character_id=1,
                character_name=char_name,
                event="Elle a découvert une photo datée de trente ans dans le tiroir.",
                type="short_term",
                importance=80,
                emotional_weight=20,
                status="normal",
                created_turn=2,
                relevance_score=0.95,
            )
        ],
        player_input=PlayerInputContext(
            choice_text=(
                "J'examine attentivement le journal de bord et je cherche un indice sur le gardien."
            )
        ),
    )


def _json_narrative(
    narrative_text: str,
    *,
    scene_title: str = "La Salle de Veille",
    scene_mood: str = "Oppressant",
    dialogue: Optional[list[dict[str, str]]] = None,
) -> str:
    return json.dumps(
        {
            "narrative_text": narrative_text,
            "scene_title": scene_title,
            "scene_mood": scene_mood,
            "dialogue": dialogue or [],
        },
        ensure_ascii=False,
    )


def test_french_continuity_correction_preserves_lucie() -> None:
    """1. French continuity correction preserves Lucie with French directive and >=240 token budget."""
    initial_without_lucie = _json_narrative(
        "Vous examinez attentivement le journal de bord sous la pluie battante. "
        "La lanterne demeure éteinte tandis que la tempête secoue la salle de veille."
    )
    corrected_with_lucie = _json_narrative(
        "Lucie examine attentivement le journal de bord près de la clé en laiton, "
        "se souvenant de la photo datée de trente ans. La lanterne reste éteinte sous la tempête."
    )
    provider = SequenceMockProvider([initial_without_lucie, corrected_with_lucie])
    gen = NarrativeGenerator(provider=provider)

    res = gen.generate_narrative(_make_french_lighthouse_context())

    assert "Lucie" in res.narrative_text
    assert len(provider.prompts) == 2
    assert "CORRECTION DE CONTINUITÉ" in provider.prompts[1]
    assert "Lucie" in provider.prompts[1]
    assert provider.max_tokens_history[1] is not None and provider.max_tokens_history[1] >= 240


def test_french_character_name_not_translated_or_dropped() -> None:
    """2. Translating 'Lucie' to 'Lucy' or dropping her is rejected."""
    initial_missing = _json_narrative(
        "Vous tournez les pages humides du journal de bord dans la pénombre."
    )
    translated_name = _json_narrative(
        "Lucy examine le journal de bord près de la clé en laiton dans la salle de veille."
    )
    provider = SequenceMockProvider([initial_missing, translated_name])
    gen = NarrativeGenerator(provider=provider)

    with pytest.raises(
        AIResponseValidationError,
        match="Narrative continuity correction failed to preserve established character",
    ):
        gen.generate_narrative(_make_french_lighthouse_context())


def test_valid_corrected_french_narrative_passes_validation() -> None:
    """3. Valid corrected French narrative passes language guard and consistency check."""
    initial_missing = _json_narrative(
        "Le vent hurle contre les vitres de la salle de veille alors que les pages frémissent."
    )
    truncated_retry = '{"narrative_text": "Lucie observe'
    valid_compact_french = _json_narrative(
        "Lucie feuillette le journal de bord près de la clé en laiton ; "
        "le phare reste éteint dans la tempête."
    )
    provider = SequenceMockProvider(
        [initial_missing, truncated_retry, valid_compact_french],
        metadata_sequence=[{}, {"done_reason": "length", "eval_count": 280}, {}],
    )
    gen = NarrativeGenerator(provider=provider)
    ctx = _make_french_lighthouse_context()

    res = gen.generate_narrative(ctx)
    lang_ok, lang_err = validate_output_language(res.narrative_text, "French")
    report = ConsistencyChecker(skip_ai_check=True).check(ctx, res)

    assert lang_ok, lang_err
    assert "Lucie" in res.narrative_text
    assert report.is_consistent is True
    assert report.issues == []


def test_invalid_character_replacement_rejected() -> None:
    """4. Replacing established character 'Lucie' with another name ('Claire') is rejected."""
    initial_missing = _json_narrative(
        "Dans la salle de veille, quelqu'un ouvre lentement le journal de bord."
    )
    replaced_character = _json_narrative(
        "Claire inspecte attentivement le journal de bord près de la clé en laiton."
    )
    provider = SequenceMockProvider([initial_missing, replaced_character])
    gen = NarrativeGenerator(provider=provider)

    with pytest.raises(
        AIResponseValidationError,
        match="Narrative continuity correction failed to preserve established character",
    ):
        gen.generate_narrative(_make_french_lighthouse_context())


def test_french_world_state_contradiction_remains_rejected() -> None:
    """5. World-state contradictions (e.g. beacon_lit=False but narrative says lit) remain rejected."""
    ctx = _make_french_lighthouse_context(
        world_state={"beacon_lit": False, "fog_level": "heavy", "has_brass_key": True}
    )
    contradictory = NarrativeGenerationResult(
        narrative_text=(
            "Lucie regarde par la fenêtre : le phare est allumé et brille sous un ciel dégagé."
        ),
        scene_title="La Salle de Veille",
        scene_mood="Oppressant",
        dialogue=[],
    )
    report = ConsistencyChecker(skip_ai_check=True).check(ctx, contradictory)

    assert report.is_consistent is False
    assert any(
        issue.issue_type == IssueCategory.WORLD_STATE_CONTRADICTION
        for issue in report.issues
    )


def test_missing_established_character_triggers_continuity_validation() -> None:
    """6. Missing required established character triggers continuity correction and fails if still omitted."""
    still_missing = _json_narrative(
        "La pluie bat les vitres de la lanterne tandis que le journal de bord reste ouvert."
    )
    provider = SequenceMockProvider([still_missing, still_missing])
    gen = NarrativeGenerator(provider=provider)

    with pytest.raises(
        AIResponseValidationError,
        match="Narrative continuity correction failed to preserve established character",
    ):
        gen.generate_narrative(_make_french_lighthouse_context())

    assert len(provider.prompts) == 2


@pytest.mark.parametrize(
    "language,char_name,choice_text,initial_text,corrected_text",
    [
        (
            "English",
            "Eleanor",
            "Inspect the threshold",
            "The rain beats against the belltower window as the brass key glints.",
            "Eleanor steps closer to inspect the threshold as the mist curls inward.",
        ),
        (
            "Hindi",
            "Chiyo",
            "दहलीज़ की जाँच करें",
            "बारिश की बूंदें पुरानी लकड़ी पर गिर रही हैं और कोहरा गहराता जा रहा है।",
            "चियो ने काँपते हाथों से दहलीज़ की जाँच की और कोहरे में छिपे निशान देखे।",
        ),
        (
            "Japanese",
            "Aiko",
            "霧のしきいを調べる",
            "霧が立ち込める中、古い日誌の頁が静かに揺れている。",
            "アイコは霧のしきいを調べ、古い日誌の手がかりを探した。",
        ),
    ],
)
def test_english_hindi_japanese_continuity_unaffected(
    language: str,
    char_name: str,
    choice_text: str,
    initial_text: str,
    corrected_text: str,
) -> None:
    """7. Existing English, Hindi, and Japanese continuity correction behavior remains intact."""
    ctx = StoryAIContext(
        story_id=10,
        story_title="Mayoiga",
        story_genre="Mystery",
        story_theme="Memory",
        story_tone="Eerie",
        story_season="Autumn",
        story_length="medium",
        story_status="in_progress",
        story_language=language,
        runtime=StoryRuntimeContext(turn_number=2, yugen_meter=50, world_state={}),
        current_scene=SceneContext(
            id=1,
            story_id=10,
            scene_number=2,
            location="Sanctuary",
            mood="Eerie",
            content="Mist clings to the threshold.",
            is_ending=False,
        ),
        characters=[
            CharacterContext(
                id=1,
                name=char_name,
                role="Witness",
                background="Traveler",
                emotions=CharacterEmotionContext(
                    fear=20, anxiety=25, anger=5, sadness=15, happiness=10, trust=60
                ),
                scene_presence="required",
            )
        ],
        player_input=PlayerInputContext(choice_text=choice_text),
    )
    provider = SequenceMockProvider(
        [_json_narrative(initial_text), _json_narrative(corrected_text)]
    )
    gen = NarrativeGenerator(provider=provider)

    res = gen.generate_narrative(ctx)
    lang_ok, lang_err = validate_output_language(res.narrative_text, language)
    assert lang_ok, lang_err
    assert len(provider.prompts) == 2


def test_narrative_generator_retries_on_length_truncation() -> None:
    """5. NarrativeGenerator retries once with compact instruction when response is truncated."""
    truncated_json = '{"narrative_text": "La lumière tremblante des'
    valid_json = _json_narrative(
        "Lucie examine le journal de bord près de la clé en laiton dans la salle de veille."
    )
    provider = SequenceMockProvider(
        [truncated_json, valid_json],
        metadata_sequence=[{"done_reason": "length", "eval_count": 640}, {"done_reason": "stop", "eval_count": 48}],
    )
    gen = NarrativeGenerator(provider=provider)
    res = gen.generate_narrative(_make_french_lighthouse_context())
    assert "Lucie" in res.narrative_text
    assert len(provider.prompts) == 2
    assert "truncated" in provider.prompts[1]
