"""Regression tests for schema-backed scene-character presence & continuity.

All tests are offline and deterministic (mocked LLM providers and mocked DB session).
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Optional, Tuple
from unittest.mock import MagicMock

import pytest

from backend.app.ai.context_builder import StoryContextBuilder
from backend.app.ai.exceptions import AIResponseValidationError
from backend.app.ai.language_guard import validate_output_language
from backend.app.ai.narrative_generator import NarrativeGenerator
from backend.app.ai.providers import BaseLLMProvider
from backend.app.ai.schemas import (
    CharacterContext,
    CharacterEmotionContext,
    NarrativeGenerationResult,
    PlayerInputContext,
    SceneContext,
    StoryAIContext,
    StoryRuntimeContext,
)
from backend.app.models.character_state import CharacterState
from backend.app.models.scene_character import SceneCharacter
from backend.app.services.scene_service import sync_scene_characters


class _SequenceMockProvider(BaseLLMProvider):
    """Deterministic mock provider returning configured responses in order."""

    def __init__(self, responses: list[str], model_name: str = "mock-model") -> None:
        super().__init__(model_name=model_name)
        self._responses = list(responses)
        self.prompts: list[str] = []

    def generate(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        max_tokens: Optional[int] = None,
    ) -> Tuple[str, Optional[int]]:
        self.prompts.append(prompt)
        if not self._responses:
            raise AssertionError("Mock provider ran out of configured responses.")
        return self._responses.pop(0), 48


def _make_context(
    *,
    story_id: int = 1,
    language: str = "French",
    characters: Optional[list[CharacterContext]] = None,
    choice_text: str = "J'examine le journal de bord.",
) -> StoryAIContext:
    default_chars = [
        CharacterContext(
            id=11,
            name="Lucie",
            role="Enquêtrice",
            background="Archiviste",
            emotions=CharacterEmotionContext(
                fear=25, anxiety=30, anger=5, sadness=15, happiness=10, trust=60
            ),
            scene_presence="present",
        )
    ]
    return StoryAIContext(
        story_id=story_id,
        story_title="Le Phare des Brumes",
        story_genre="Psychological Thriller",
        story_theme="Secrets",
        story_tone="Tense",
        story_season="Autumn",
        story_length="medium",
        story_status="in_progress",
        story_language=language,
        runtime=StoryRuntimeContext(
            turn_number=3,
            yugen_meter=50,
            hidden_variables={},
            world_state={"beacon_lit": False},
        ),
        current_scene=SceneContext(
            id=101,
            story_id=story_id,
            scene_number=3,
            location="La Salle de Veille",
            mood="Oppressant",
            content="La pluie fouette les vitres de la lanterne.",
            is_ending=False,
        ),
        characters=characters if characters is not None else default_chars,
        player_input=PlayerInputContext(choice_text=choice_text),
    )


def test_narrative_output_with_explicit_character_ids() -> None:
    """1. Valid present_character_ids belonging to story characters are preserved."""
    payload = json.dumps(
        {
            "narrative_text": "Lucie examine attentivement le journal de bord.",
            "scene_title": "La Salle de Veille",
            "scene_mood": "Oppressant",
            "dialogue": [],
            "present_character_ids": [11, 11],
        },
        ensure_ascii=False,
    )
    gen = NarrativeGenerator(provider=_SequenceMockProvider([payload]))
    res = gen.generate_narrative(_make_context())
    assert res.present_character_ids == [11]


def test_narrative_output_with_empty_present_character_ids() -> None:
    """2. Empty present_character_ids is valid when no character is physically present."""
    unassociated = CharacterContext(
        id=11,
        name="Lucie",
        role="Enquêtrice",
        background="Archiviste",
        emotions=CharacterEmotionContext(
            fear=25, anxiety=30, anger=5, sadness=15, happiness=10, trust=60
        ),
        scene_presence="may_be_present",
    )
    payload = json.dumps(
        {
            "narrative_text": "Le vent souffle sur le journal de bord abandonné.",
            "scene_title": "La Salle de Veille",
            "scene_mood": "Oppressant",
            "dialogue": [],
            "present_character_ids": [],
        },
        ensure_ascii=False,
    )
    gen = NarrativeGenerator(provider=_SequenceMockProvider([payload]))
    res = gen.generate_narrative(_make_context(characters=[unassociated]))
    assert res.present_character_ids == []


def test_narrative_output_rejects_invalid_and_cross_story_character_ids() -> None:
    """3 & 4. Invalid or cross-story character IDs in present_character_ids are rejected."""
    payload = json.dumps(
        {
            "narrative_text": "Lucie examine attentivement le journal de bord.",
            "scene_title": "La Salle de Veille",
            "scene_mood": "Oppressant",
            "dialogue": [],
            "present_character_ids": [999],
        },
        ensure_ascii=False,
    )
    gen = NarrativeGenerator(provider=_SequenceMockProvider([payload]))
    with pytest.raises(AIResponseValidationError, match="invalid or cross-story"):
        gen.generate_narrative(_make_context())


def test_narrative_output_rejects_non_integer_character_ids() -> None:
    """14. Non-integer IDs in present_character_ids fail strict schema validation."""
    payload = json.dumps(
        {
            "narrative_text": "Lucie examine attentivement le journal de bord.",
            "scene_title": "La Salle de Veille",
            "scene_mood": "Oppressant",
            "dialogue": [],
            "present_character_ids": ["11"],
        },
        ensure_ascii=False,
    )
    gen = NarrativeGenerator(provider=_SequenceMockProvider([payload]))
    with pytest.raises(AIResponseValidationError, match="integer character IDs"):
        gen.generate_narrative(_make_context())


def test_sync_scene_characters_persists_deduplicates_and_updates() -> None:
    """5, 6, 7. Association persistence, duplicate prevention, and repeated-generation updates."""
    db = MagicMock()
    # First call: valid story characters [11, 12], existing SceneCharacter rows []
    existing_row_11 = SceneCharacter(story_id=1, scene_id=101, character_id=11, presence="present")
    db.scalars.side_effect = [
        MagicMock(all=MagicMock(return_value=[11, 12])),
        MagicMock(all=MagicMock(return_value=[])),
    ]

    created = sync_scene_characters(db, story_id=1, scene_id=101, character_ids=[11, 11, 12])
    assert len(created) == 2
    assert {r.character_id for r in created} == {11, 12}
    assert db.add.call_count == 2

    # Second call (repeated generation): character 12 no longer present, 11 remains
    db.reset_mock()
    existing_row_12 = SceneCharacter(story_id=1, scene_id=101, character_id=12, presence="present")
    db.scalars.side_effect = [
        MagicMock(all=MagicMock(return_value=[11])),
        MagicMock(all=MagicMock(return_value=[existing_row_11, existing_row_12])),
    ]

    updated = sync_scene_characters(db, story_id=1, scene_id=101, character_ids=[11])
    assert [r.character_id for r in updated] == [11]
    db.delete.assert_called_once_with(existing_row_12)
    db.add.assert_not_called()


def test_sync_scene_characters_rejects_cross_story_character_ids() -> None:
    """4. sync_scene_characters rejects character IDs not belonging to story_id."""
    db = MagicMock()
    db.scalars.return_value = MagicMock(all=MagicMock(return_value=[11]))

    with pytest.raises(ValueError, match="Invalid or cross-story character_id"):
        sync_scene_characters(db, story_id=1, scene_id=101, character_ids=[11, 777])

    db.add.assert_not_called()


def test_context_builder_populates_presence_only_from_scene_characters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """8, 9, 10. Associated characters are 'present'; unassociated remain 'may_be_present'; CharacterState ignored."""
    story = SimpleNamespace(
        id=1,
        title="Le Phare des Brumes",
        theme="Secrets",
        genre="Mystery",
        tone="Tense",
        season="Autumn",
        length="medium",
        story_language="French",
        status="active",
    )
    story_state = SimpleNamespace(
        story_id=1,
        current_scene_id=101,
        turn_number=3,
        yugen_meter=55,
        hidden_variables={},
    )
    scene = SimpleNamespace(
        id=101,
        story_id=1,
        scene_number=3,
        location="La Salle de Veille",
        mood="Oppressant",
        content="La pluie fouette les vitres.",
        haiku=None,
        is_ending=False,
    )
    char_lucie = SimpleNamespace(
        id=11,
        story_id=1,
        name="Lucie",
        role="Enquêtrice",
        age=29,
        background="Archiviste",
        goals=[],
        fears=[],
        secrets=[],
    )
    char_marc = SimpleNamespace(
        id=12,
        story_id=1,
        name="Marc",
        role="Gardien",
        age=54,
        background="Ancien gardien",
        goals=[],
        fears=[],
        secrets=[],
    )
    # Only Lucie has an explicit SceneCharacter row for scene 101; Marc has CharacterState at scene 101 but NO SceneCharacter row.
    sc_lucie = SceneCharacter(story_id=1, scene_id=101, character_id=11, presence="present")
    _unused_marc_emotion_snapshot = CharacterState(
        story_id=1,
        character_id=12,
        scene_id=101,
        turn_number=3,
        fear=40,
        anxiety=40,
        anger=10,
        sadness=10,
        happiness=10,
        trust=30,
    )

    db = MagicMock()
    db.get.return_value = story
    db.scalar.side_effect = [
        story_state,  # StoryState
        scene,        # current Scene
        None,         # last UserChoicesLog
    ]
    db.scalars.side_effect = [
        MagicMock(all=MagicMock(return_value=[char_lucie, char_marc])),  # Character list
        MagicMock(all=MagicMock(return_value=[])),                       # CharacterTraits
        MagicMock(all=MagicMock(return_value=[sc_lucie])),               # SceneCharacter for scene 101
        MagicMock(all=MagicMock(return_value=[])),                       # Relationships
        MagicMock(all=MagicMock(return_value=[])),                       # UserChoicesLog history
    ]

    monkeypatch.setattr("backend.app.ai.context_builder.get_all_world_vars", lambda *_a, **_kw: {})
    monkeypatch.setattr(
        "backend.app.ai.context_builder.get_world_var",
        lambda _db, _sid, _key, default=None: [] if default == [] else None,
    )
    monkeypatch.setattr(
        "backend.app.ai.context_builder.get_character_emotions_dict",
        lambda *_a, **_kw: {
            "fear": 20, "anxiety": 25, "anger": 5, "sadness": 15, "happiness": 10, "trust": 55
        },
    )
    monkeypatch.setattr("backend.app.ai.context_builder.retrieve_relevant_memories", lambda *_a, **_kw: [])

    ctx = StoryContextBuilder(db).build(
        story_id=1,
        player_input=PlayerInputContext(free_text="Où est Marc ?"),
    )

    by_name = {c.name: c for c in ctx.characters}
    assert by_name["Lucie"].scene_presence == "present"
    assert by_name["Marc"].scene_presence == "may_be_present"


def test_continuity_correction_triggers_for_explicitly_present_lucie() -> None:
    """11 & 12. Explicitly present Lucie triggers French continuity correction and preserves Lucie."""
    initial_omitting_lucie = json.dumps(
        {
            "narrative_text": "Vous examinez le journal de bord sous la pluie battante.",
            "scene_title": "La Salle de Veille",
            "scene_mood": "Oppressant",
            "dialogue": [],
            "present_character_ids": [11],
        },
        ensure_ascii=False,
    )
    corrected_with_lucie = json.dumps(
        {
            "narrative_text": "Lucie examine le journal de bord sous la pluie battante.",
            "scene_title": "La Salle de Veille",
            "scene_mood": "Oppressant",
            "dialogue": [],
            "present_character_ids": [11],
        },
        ensure_ascii=False,
    )
    provider = _SequenceMockProvider([initial_omitting_lucie, corrected_with_lucie])
    res = NarrativeGenerator(provider=provider).generate_narrative(_make_context())

    assert "Lucie" in res.narrative_text
    assert res.present_character_ids == [11]
    assert len(provider.prompts) == 2
    assert "CORRECTION DE CONTINUITÉ" in provider.prompts[1]


@pytest.mark.parametrize(
    "language,char_name,choice_text,initial_text,corrected_text",
    [
        (
            "English",
            "Eleanor",
            "Inspect the logbook",
            "Rain batters the window while the logbook lies open.",
            "Eleanor inspects the logbook as rain batters the window.",
        ),
        (
            "Hindi",
            "Chiyo",
            "डायरी की जाँच करें",
            "खिड़की के बाहर बारिश तेज़ हो रही है और कमरा शांत है।",
            "चियो ने डायरी की जाँच की और पन्नों पर पुराने निशान देखे।",
        ),
        (
            "Japanese",
            "Aiko",
            "日誌を調べる",
            "雨音が響く中、古い日誌が開かれている。",
            "アイコは古い日誌を調べ、手がかりを探した。",
        ),
    ],
)
def test_english_hindi_japanese_localization_regression(
    language: str,
    char_name: str,
    choice_text: str,
    initial_text: str,
    corrected_text: str,
) -> None:
    """13. English, Hindi, and Japanese continuity and language validation remain intact."""
    char = CharacterContext(
        id=11,
        name=char_name,
        role="Witness",
        background="Archivist",
        emotions=CharacterEmotionContext(
            fear=20, anxiety=25, anger=5, sadness=10, happiness=15, trust=60
        ),
        scene_presence="present",
    )
    ctx = _make_context(language=language, characters=[char], choice_text=choice_text)
    r1 = json.dumps(
        {
            "narrative_text": initial_text,
            "scene_title": "Scene",
            "scene_mood": "Tense",
            "dialogue": [],
            "present_character_ids": [11],
        },
        ensure_ascii=False,
    )
    r2 = json.dumps(
        {
            "narrative_text": corrected_text,
            "scene_title": "Scene",
            "scene_mood": "Tense",
            "dialogue": [],
            "present_character_ids": [11],
        },
        ensure_ascii=False,
    )
    res = NarrativeGenerator(provider=_SequenceMockProvider([r1, r2])).generate_narrative(ctx)
    lang_ok, lang_err = validate_output_language(res.narrative_text, language)
    assert lang_ok, lang_err
    assert res.present_character_ids == [11]


def test_legacy_narrative_response_without_present_character_ids_compatible() -> None:
    """14. Existing narrative responses omitting present_character_ids remain valid."""
    legacy_payload = json.dumps(
        {
            "narrative_text": "Lucie ouvre lentement le journal de bord.",
            "scene_title": "La Salle de Veille",
            "scene_mood": "Oppressant",
            "dialogue": [],
        },
        ensure_ascii=False,
    )
    res = NarrativeGenerator(provider=_SequenceMockProvider([legacy_payload])).generate_narrative(
        _make_context()
    )
    assert res.present_character_ids == []
    assert NarrativeGenerationResult.model_validate(
        {"narrative_text": "Lucie reste immobile."}
    ).present_character_ids == []


def test_japanese_continuity_correction_uses_localized_prompt_and_alias() -> None:
    """15. Japanese continuity correction uses Japanese directive and Katakana alias (アイコ)."""
    aiko = CharacterContext(
        id=21,
        name="Aiko",
        role="案内人",
        background="迷い家の記録を守る静かな語り部。",
        emotions=CharacterEmotionContext(
            fear=25, anxiety=30, anger=5, sadness=15, happiness=10, trust=60
        ),
        scene_presence="required",
    )
    ctx = _make_context(
        language="Japanese",
        characters=[aiko],
        choice_text="封蝋の押された手紙をそっと開いて中身を読む。",
    )
    initial_missing = json.dumps(
        {
            "narrative_text": "封蝋が静かに割れ、古い手紙の文字が月明かりに浮かび上がる。",
            "scene_title": "月明かりの縁側",
            "scene_mood": "静謐で不穏",
            "dialogue": [],
            "present_character_ids": [],
        },
        ensure_ascii=False,
    )
    corrected_japanese = json.dumps(
        {
            "narrative_text": "アイコは封蝋が割れる音を聞き、古い手紙の文字を静かに見つめる。",
            "scene_title": "月明かりの縁側",
            "scene_mood": "静謐で不穏",
            "dialogue": [],
            "present_character_ids": [21],
        },
        ensure_ascii=False,
    )
    provider = _SequenceMockProvider([initial_missing, corrected_japanese])
    res = NarrativeGenerator(provider=provider).generate_narrative(ctx)

    assert len(provider.prompts) == 2
    assert "Aiko (アイコ)" in provider.prompts[0]
    assert "継続性修正（必須）" in provider.prompts[1]
    assert "アイコ" in provider.prompts[1]
    assert "アイコ" in res.narrative_text
    assert res.present_character_ids == [21]


def test_hindi_continuity_correction_anchors_chiyo_and_recovers_truncated_json() -> None:
    """16. Hindi continuity correction anchors 'चियो' and recovers from mid-JSON truncation."""
    chiyo = CharacterContext(
        id=31,
        name="Chiyo",
        role="मंदिर संरक्षक",
        background="प्राचीन मंदिर की संरक्षक",
        emotions=CharacterEmotionContext(
            fear=25, anxiety=30, anger=5, sadness=15, happiness=10, trust=60
        ),
        scene_presence="required",
    )
    ctx = _make_context(
        language="Hindi",
        characters=[chiyo],
        choice_text="मैं पत्थर की लालटेन को ध्यान से देखता हूँ।",
    )
    initial_missing = json.dumps(
        {
            "narrative_text": "पत्थर की लालटेन के पास धुंध धीरे-धीरे घनी हो रही है।",
            "scene_title": "वर्षा-भीगा तोरण द्वार",
            "scene_mood": "रहस्यमय",
            "dialogue": [],
            "present_character_ids": [],
        },
        ensure_ascii=False,
    )
    truncated_correction = '{"narrative_text": "चियो पत्थर की लालटेन'
    compact_recovered = json.dumps(
        {
            "narrative_text": "चियो पत्थर की लालटेन को ध्यान से देखती है।",
            "scene_title": "वर्षा-भीगा तोरण द्वार",
            "scene_mood": "रहस्यमय",
            "dialogue": [],
            "present_character_ids": [31],
        },
        ensure_ascii=False,
    )
    provider = _SequenceMockProvider([initial_missing, truncated_correction, compact_recovered])
    res = NarrativeGenerator(provider=provider).generate_narrative(ctx)

    assert len(provider.prompts) == 3
    assert '"narrative_text":"चियो ..."' in provider.prompts[1]
    assert "चियो" in res.narrative_text
    assert res.present_character_ids == [31]
