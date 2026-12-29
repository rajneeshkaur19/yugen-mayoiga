"""Focused regression tests for Hindi localization and multilingual consistency."""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from backend.app.ai.language_guard import (
    deduplicate_narrative_text,
    extract_continuity_anchor,
    is_untranslated_english_prose,
    localize_character_name,
    localize_genre,
    localize_location_name,
    localize_mood,
    localize_season,
    localize_setting_description,
    validate_output_language,
)
from backend.app.ai.narrative_generator import build_deterministic_fallback_narrative
from backend.app.ai.prompts.narrative_prompt import build_narrative_user_prompt
from backend.app.ai.schemas import (
    CharacterContext,
    CharacterEmotionContext,
    PlayerInputContext,
    SceneContext,
    StoryAIContext,
    StoryRuntimeContext,
)
from backend.app.schemas.story import StoryCreate, StoryGenerationBrief
from backend.app.services.choice_service import list_choices
from backend.app.services.ending_engine import list_story_endings
from backend.app.services.scene_service import list_scenes
from backend.app.services.story_initializer import initialize_story_graph
from backend.app.services.story_service import create_story


def _make_hindi_context(
    *,
    turn: int = 0,
    current: SceneContext | None = None,
    previous: SceneContext | None = None,
    action_text: str | None = None,
) -> StoryAIContext:
    return StoryAIContext(
        story_id=77,
        story_title="hello",
        story_theme="बाँस के जंगल की फुसफुसाहट",
        story_genre="Dark Fantasy",
        story_tone="Eerie",
        story_season="Spring",
        story_length="medium",
        story_language="Hindi",
        story_status="active",
        story_generation_brief=StoryGenerationBrief(
            premise=None,
            setting_name="The Bamboo Grove",
            setting_description="Towering green bamboo stalks clicking in the midnight wind, hiding stone altars and faded offerings.",
            atmosphere="Eerie and submerged",
            suspense_level="high",
        ),
        current_scene=current
        or SceneContext(
            id=1,
            story_id=77,
            scene_number=1,
            location="The Whispering Path",
            mood="Submerged",
            content="प्रारंभिक दृश्य।",
            is_ending=False,
        ),
        previous_scene=previous,
        runtime=StoryRuntimeContext(story_id=77, turn_number=turn, current_scene_id=1, yugen_meter=50),
        characters=[
            CharacterContext(
                id=1,
                name="Takeo",
                role="The Forest Hermit",
                background="Forest hermit.",
                emotions=CharacterEmotionContext(
                    fear=0, anxiety=0, anger=0, sadness=0, happiness=50, trust=50
                ),
                scene_presence="present",
            ),
            CharacterContext(
                id=2,
                name="Shiori",
                role="The Masked Maiden",
                background="Masked maiden.",
                emotions=CharacterEmotionContext(
                    fear=0, anxiety=0, anger=0, sadness=0, happiness=50, trust=50
                ),
                scene_presence="present",
            ),
        ],
        player_input=PlayerInputContext(free_text=action_text) if action_text else None,
    )


def test_hindi_deterministic_fallback_excludes_english_metadata_and_descriptions() -> None:
    # 1. Opening
    opening = build_deterministic_fallback_narrative(_make_hindi_context(turn=0))
    assert opening.model_name == "deterministic-engine"
    for leaked in (
        "Dark Fantasy",
        "Spring",
        "Submerged",
        "Towering green bamboo",
        "The Whispering Path",
        "Takeo",
        "Shiori",
    ):
        assert leaked not in opening.narrative_text
    assert "डार्क फ़ैंटेसी" in opening.narrative_text
    assert "वसंत" in opening.narrative_text
    assert "फुसफुसाता रास्ता" in opening.narrative_text
    assert "ताको" in opening.narrative_text
    assert "शिओरी" in opening.narrative_text

    # 2. Scene transition
    prev_scene = SceneContext(
        id=1,
        story_id=77,
        scene_number=1,
        location="The Whispering Path",
        mood="Eerie",
        content="ताको ने लालटेन उठाई और आगे की ओर इशारा किया।",
        is_ending=False,
    )
    next_scene = SceneContext(
        id=2,
        story_id=77,
        scene_number=2,
        location="Sunken Lantern Hollow",
        mood="Tense",
        content="...",
        is_ending=False,
    )
    transition = build_deterministic_fallback_narrative(
        _make_hindi_context(turn=1, current=next_scene, previous=prev_scene)
    )
    assert "फुसफुसाता रास्ता" in transition.narrative_text
    assert "धँसा लालटेन कुंड" in transition.narrative_text
    assert "The Whispering Path" not in transition.narrative_text
    assert "Sunken Lantern Hollow" not in transition.narrative_text
    assert "Towering green bamboo" not in transition.narrative_text
    assert "Dark Fantasy" not in transition.narrative_text

    # 3. In-scene continuation with unresolved dialogue question
    question_scene = SceneContext(
        id=2,
        story_id=77,
        scene_number=2,
        location="Sunken Lantern Hollow",
        mood="Tense",
        content="शिओरी ने धीमे से पूछा — क्या आपने वह घंटी सुनी?",
        is_ending=False,
    )
    in_scene = build_deterministic_fallback_narrative(
        _make_hindi_context(
            turn=2,
            current=question_scene,
            previous=None,
            action_text="शांत रहकर दूर की आवाज़ें सुनना",
        )
    )
    assert "धँसा लालटेन कुंड" in in_scene.narrative_text
    assert "अनुत्तरित प्रश्न" in in_scene.narrative_text
    assert "शांत रहकर दूर की आवाज़ें सुनना" in in_scene.narrative_text
    assert "Towering green bamboo" not in in_scene.narrative_text


def test_language_guard_rejects_mixed_hindi_english_and_allows_pure_hindi_with_proper_nouns() -> None:
    mixed = (
        "'hello' (Dark Fantasy) के इस Spring अध्याय में, The Whispering Path का वातावरण "
        "Submerged बना हुआ है। The Bamboo Grove. Towering green bamboo stalks clicking in the midnight wind."
    )
    ok_mixed, reason = validate_output_language(mixed, "Hindi")
    assert ok_mixed is False
    assert reason is not None

    pure_hindi = (
        "मध्यरात्रि की हवा में बाँस के झुरमुट सरसरा रहे थे। "
        "Takeo ने लालटेन उठाई और Shiori ने शांत स्वर में कहा कि आगे का मार्ग सुरक्षित नहीं है।"
    )
    ok_pure, err = validate_output_language(pure_hindi, "Hindi")
    assert ok_pure is True
    assert err is None


def test_hindi_story_initializer_produces_hindi_scenes_choices_moods_and_endings(
    db_session: Session,
    test_user,
) -> None:
    story = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title="hello",
            genre="Dark Fantasy",
            theme="बाँस के जंगल का रहस्य",
            tone="Eerie",
            season="Spring",
            length="medium",
            story_language="Hindi",
            generation_brief=StoryGenerationBrief(
                premise=None,
                setting_name="The Bamboo Grove",
                setting_description="Towering green bamboo stalks clicking in the midnight wind, hiding stone altars and faded offerings.",
                suspense_level="high",
            ),
        ),
    )
    init = initialize_story_graph(db_session, story, setting_id="bamboo-grove")
    scenes = list_scenes(db_session, story.id)
    assert len(scenes) == 8

    for sc in scenes:
        assert not is_untranslated_english_prose(sc.content)
        assert not is_untranslated_english_prose(sc.mood)
        assert "Towering green bamboo" not in sc.content

    choices = list_choices(db_session, story.id, init["first_scene_id"])
    for ch in choices:
        assert not is_untranslated_english_prose(ch.choice_text)

    endings = list_story_endings(db_session, story.id)
    assert len(endings) == 3
    for end in endings:
        assert not is_untranslated_english_prose(end.seal_text)


@pytest.mark.parametrize(
    ("lang", "expected_genre", "expected_season"),
    [
        ("English", "Dark Fantasy", "Spring"),
        ("Hindi", "डार्क फ़ैंटेसी", "वसंत"),
        ("Japanese", "ダークファンタジー", "春"),
        ("French", "Dark Fantasy", "printemps"),
    ],
)
def test_localization_helpers_preserve_all_supported_languages(
    lang: str,
    expected_genre: str,
    expected_season: str,
) -> None:
    assert localize_genre("Dark Fantasy", lang) == expected_genre
    assert localize_season("Spring", lang) == expected_season
    assert localize_mood("Submerged", lang)
    if lang != "English":
        desc = localize_setting_description(
            "The Bamboo Grove",
            "Towering green bamboo stalks clicking in the midnight wind.",
            lang,
        )
        assert desc
        assert "Towering green bamboo" not in desc


def test_narrative_prompt_includes_language_purity_for_hindi() -> None:
    prompt = build_narrative_user_prompt(_make_hindi_context())
    assert "LANGUAGE PURITY" in prompt
    assert "Hindi" in prompt
    assert "ताको" in prompt
    assert "शिओरी" in prompt


def test_transliteration_and_continuity_anchor_helpers() -> None:
    assert localize_character_name("Takeo", "Hindi") == "ताको"
    assert localize_character_name("Shiori", "Hindi") == "शिओरी"
    assert localize_character_name("Takeo", "English") == "Takeo"
    assert localize_location_name("The Whispering Path", "Hindi") == "फुसफुसाता रास्ता"
    assert localize_location_name("The Bamboo Grove", "Japanese") == "竹林"
    assert localize_location_name("The Whispering Path", "French") == "Le Sentier des Murmures"

    anchor = extract_continuity_anchor("पहले सन्नाटा छाया था। शिओरी ने पूछा — क्या कोई द्वार के बाहर खड़ा है?")
    assert anchor == "शिओरी ने पूछा — क्या कोई द्वार के बाहर खड़ा है?"

    prev_scene = SceneContext(
        id=1,
        story_id=77,
        scene_number=1,
        location="The Whispering Path",
        mood="Eerie",
        content="शिओरी ने पूछा — क्या कोई द्वार के बाहर खड़ा है?",
        is_ending=False,
    )
    next_scene = SceneContext(
        id=2,
        story_id=77,
        scene_number=2,
        location="Sunken Lantern Hollow",
        mood="Tense",
        content="...",
        is_ending=False,
    )
    ctx = _make_hindi_context(turn=1, current=next_scene, previous=prev_scene).model_copy(
        update={"generated_scene_ids": [1]}
    )
    prompt = build_narrative_user_prompt(ctx)
    assert "शिओरी ने पूछा — क्या कोई द्वार के बाहर खड़ा है?" in prompt
    assert "फुसफुसाता रास्ता" in prompt


@pytest.mark.parametrize(
    ("language", "expected_marker"),
    [
        ("English", "reaches its conclusion"),
        ("Hindi", "निर्णायक अंत"),
        ("Japanese", "明確な結末"),
        ("French", "conclusion"),
    ],
)
def test_deterministic_fallback_renders_meaningful_ending_resolution(
    language: str,
    expected_marker: str,
) -> None:
    ending_scene = SceneContext(
        id=9,
        story_id=77,
        scene_number=5,
        location="Forest Mist Altar",
        mood="Resolved",
        content="अंतिम दृश्य।",
        is_ending=True,
    )
    ctx = _make_hindi_context(turn=3, current=ending_scene).model_copy(
        update={"story_language": language, "story_length": "short"}
    )
    res = build_deterministic_fallback_narrative(ctx)
    assert expected_marker in res.narrative_text
    assert "next decision" not in res.narrative_text.lower()


def test_deduplicate_narrative_text_removes_intra_and_cross_scene_repeats() -> None:
    prior = [
        "At Silent Station, the timetable hangs crooked on the wall. Footsteps echo near the gate."
    ]
    raw = (
        "At Silent Station, the timetable hangs crooked on the wall. "
        "You inspect the torn ticket stamped with yesterday's date. "
        "You inspect the torn ticket stamped with yesterday's date."
    )
    cleaned = deduplicate_narrative_text(raw, prior)
    assert cleaned == "You inspect the torn ticket stamped with yesterday's date."
