"""Tests for story-specific graph initialization (story_initializer)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.app.schemas.story import StoryCreate, StoryGenerationBrief
from backend.app.services.choice_service import list_choices
from backend.app.services.ending_engine import list_story_endings
from backend.app.services.scene_service import list_scenes
from backend.app.services.story_initializer import initialize_story_graph
from backend.app.services.story_service import create_story


def test_different_titles_premises_genres_settings_produce_distinct_graphs(
    db_session: Session,
    test_user,
) -> None:
    story_a = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title="The Midnight Timetable",
            genre="Mystery",
            theme="Erased departures",
            tone="Suspenseful",
            season="Winter",
            length="short",
            story_language="English",
            cover_image_url="/assets/story-covers/cover-silent-station.png",
            generation_brief=StoryGenerationBrief(
                premise="An unscheduled train stops only for passengers without memories.",
                setting_name="Silent Station",
                setting_description="Fog-covered wooden platform.",
                suspense_level="high",
            ),
        ),
    )
    story_b = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title="Vows Under Bamboo",
            genre="Romance",
            theme="Reunion at dusk",
            tone="Dreamlike",
            season="Spring",
            length="long",
            story_language="English",
            generation_brief=StoryGenerationBrief(
                premise="Two estranged musicians meet beneath glowing bamboo stalks.",
                setting_name="Bamboo Grove",
                setting_description="Moonlit bamboo forest.",
                suspense_level="low",
            ),
        ),
    )

    init_a = initialize_story_graph(db_session, story_a, setting_id="silent-station")
    init_b = initialize_story_graph(db_session, story_b, setting_id="bamboo-grove")

    assert init_a["scenes_created"] == 5
    assert init_b["scenes_created"] == 10
    assert init_a["choices_created"] < init_b["choices_created"]

    scenes_a = list_scenes(db_session, story_a.id)
    scenes_b = list_scenes(db_session, story_b.id)
    assert scenes_a[0].scene_image_url == "/assets/story-covers/cover-silent-station.png"
    assert all(
        sc.scene_image_url == "/assets/story-covers/cover-silent-station.png"
        for sc in scenes_a
    )
    assert scenes_a[0].location == "Silent Station Platform"
    assert scenes_b[0].location == "Moonlit Bamboo Clearing"
    assert "The Midnight Timetable" in scenes_a[0].content
    assert "Vows Under Bamboo" in scenes_b[0].content
    assert scenes_a[0].content != scenes_b[0].content

    choices_a = list_choices(db_session, story_a.id, scenes_a[0].id)
    choices_b = list_choices(db_session, story_b.id, scenes_b[0].id)
    assert choices_a[0].choice_text != choices_b[0].choice_text

    endings_a = list_story_endings(db_session, story_a.id)
    endings_b = list_story_endings(db_session, story_b.id)
    assert len(endings_a) == 2
    assert len(endings_b) == 3
    assert endings_a[0].name != endings_b[0].name


def test_initialize_story_endpoint_is_idempotent_and_auth_enforced(
    client: TestClient,
    auth_headers: dict,
    other_auth_headers: dict,
) -> None:
    create_resp = client.post(
        "/stories",
        json={
            "title": "Echoes of Rain",
            "genre": "Horror",
            "theme": "Curse",
            "tone": "Eerie",
            "season": "Autumn",
            "length": "medium",
            "story_language": "English",
            "generation_brief": {
                "premise": "A bronze bell rings whenever someone lies.",
                "setting_name": "Rain-Soaked Shrine",
                "setting_description": "Mossy cedar steps.",
                "suspense_level": "high",
            },
        },
        headers=auth_headers,
    )
    assert create_resp.status_code == 201
    story_id = create_resp.json()["id"]

    # Unauthorized user blocked
    assert (
        client.post(
            f"/stories/{story_id}/initialize",
            json={"setting_id": "mountain-shrine"},
            headers=other_auth_headers,
        ).status_code
        == 404
    )

    first = client.post(
        f"/stories/{story_id}/initialize",
        json={"setting_id": "mountain-shrine"},
        headers=auth_headers,
    )
    assert first.status_code == 200
    data = first.json()
    assert data["scenes_created"] == 8
    assert data["choices_created"] == 9
    assert data["characters_created"] == 2
    assert data["endings_created"] == 3

    # Idempotent second call
    second = client.post(
        f"/stories/{story_id}/initialize",
        json={"setting_id": "mountain-shrine"},
        headers=auth_headers,
    )
    assert second.status_code == 200
    assert second.json()["scenes_created"] == 0


def test_arbitrary_titles_without_premise_synthesize_distinct_title_driven_concepts(
    db_session: Session,
    test_user,
) -> None:
    from backend.app.services.world_state_engine import STORY_GENERATION_BRIEF_KEY, get_world_var

    s1 = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title="The Last Train Never Arrived",
            genre="Mystery",
            theme="Railway",
            tone="Suspenseful",
            season="Winter",
            length="short",
            story_language="English",
            generation_brief=StoryGenerationBrief(
                premise=None,
                setting_name="Silent Station",
                setting_description="Foggy platform.",
                suspense_level="high",
            ),
        ),
    )
    s2 = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title="The Missing Violinist",
            genre="Mystery",
            theme="Railway",
            tone="Suspenseful",
            season="Winter",
            length="short",
            story_language="English",
            generation_brief=StoryGenerationBrief(
                premise=None,
                setting_name="Silent Station",
                setting_description="Foggy platform.",
                suspense_level="high",
            ),
        ),
    )

    initialize_story_graph(db_session, s1, setting_id="silent-station")
    initialize_story_graph(db_session, s2, setting_id="silent-station")

    b1 = get_world_var(db_session, s1.id, STORY_GENERATION_BRIEF_KEY)
    b2 = get_world_var(db_session, s2.id, STORY_GENERATION_BRIEF_KEY)
    assert b1["premise"] != b2["premise"]
    assert "The Last Train Never Arrived" in b1["premise"]
    assert "The Missing Violinist" in b2["premise"]

    scenes1 = list_scenes(db_session, s1.id)
    scenes2 = list_scenes(db_session, s2.id)
    assert scenes1[0].content != scenes2[0].content
    assert scenes1[-1].content != scenes2[-1].content


def test_persistent_narrative_plan_and_mystery_pacing_respect_genre(db_session, test_user) -> None:
    from backend.app.services.world_state_engine import (
        STORY_GENERATION_BRIEF_KEY,
        get_world_var,
    )

    mystery_story = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title="The Last Train Never Arrived",
            genre="Mystery",
            theme="Truth",
            tone="Suspenseful",
            season="Autumn",
            length="short",
            story_language="English",
            generation_brief=StoryGenerationBrief(
                premise="The midnight express vanished between two tunnels.",
                setting_name="Silent Station",
                setting_description="Foggy platform.",
                suspense_level="high",
            ),
        ),
    )
    romance_story = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title="Letters Across the Harbor",
            genre="Romance",
            theme="Reunion",
            tone="Bittersweet",
            season="Spring",
            length="short",
            story_language="English",
            generation_brief=StoryGenerationBrief(
                premise="Two estranged friends meet at the ferry pier.",
                setting_name="Harbor Pier",
                setting_description="Lanterns along the quay.",
                suspense_level="low",
            ),
        ),
    )

    initialize_story_graph(db_session, mystery_story, setting_id="silent-station")
    initialize_story_graph(db_session, romance_story)

    mystery_brief = get_world_var(db_session, mystery_story.id, STORY_GENERATION_BRIEF_KEY)
    romance_brief = get_world_var(db_session, romance_story.id, STORY_GENERATION_BRIEF_KEY)

    m_plan = mystery_brief["narrative_plan"]
    assert m_plan["mystery_truth"] is not None
    assert m_plan["mystery_truth"]["central_question"]
    assert m_plan["mystery_truth"]["actual_truth"]
    assert m_plan["mystery_truth"]["responsible_character_or_force"]
    assert m_plan["mystery_truth"]["motive"]
    assert m_plan["mystery_truth"]["final_revelation"]

    m_scenes = list_scenes(db_session, mystery_story.id)
    opening_scene = m_scenes[0]
    ending_scene = next(s for s in m_scenes if s.is_ending)
    # Opening must hook without spoiling the final revelation; ordinary ending must explain it
    assert m_plan["mystery_truth"]["final_revelation"] not in opening_scene.content
    assert m_plan["mystery_truth"]["final_revelation"] in ending_scene.content

    r_plan = romance_brief["narrative_plan"]
    assert r_plan.get("mystery_truth") is None
    assert "Letters Across the Harbor" in r_plan["central_concept"]


def test_same_genre_different_premises_produce_materially_different_plots_and_resolutions(
    db_session, test_user
) -> None:
    from backend.app.services.world_state_engine import (
        STORY_GENERATION_BRIEF_KEY,
        get_world_var,
    )

    train_story = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title="The Last Train Never Arrived",
            genre="Mystery",
            theme="Disappearance",
            tone="Suspenseful",
            season="Autumn",
            length="medium",
            story_language="English",
            generation_brief=StoryGenerationBrief(
                premise="The 11:42 mountain express vanished between two tunnels.",
                setting_name="Silent Station",
                setting_description="Foggy platform.",
                suspense_level="high",
            ),
        ),
    )
    clock_story = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title="The Clockmaker's Forged Alibi",
            genre="Mystery",
            theme="Deception",
            tone="Tense",
            season="Winter",
            length="medium",
            story_language="English",
            generation_brief=StoryGenerationBrief(
                premise="Someone poisoned the bellfounder's wine and forged the workshop alibi.",
                setting_name="Silent Station",
                setting_description="Foggy platform.",
                suspense_level="high",
            ),
        ),
    )

    initialize_story_graph(db_session, train_story, setting_id="silent-station")
    initialize_story_graph(db_session, clock_story, setting_id="silent-station")

    train_plan = get_world_var(db_session, train_story.id, STORY_GENERATION_BRIEF_KEY)["narrative_plan"]
    clock_plan = get_world_var(db_session, clock_story.id, STORY_GENERATION_BRIEF_KEY)["narrative_plan"]

    # Materially different conflicts, developments, culprits/truths, and final revelations
    assert train_plan["main_conflict"] != clock_plan["main_conflict"]
    assert "boarding pass" in train_plan["major_developments"][0].lower() or "siding" in train_plan["mystery_truth"]["actual_truth"].lower()
    assert "blackmail" in clock_plan["major_developments"][1].lower() or "extortion" in clock_plan["mystery_truth"]["final_revelation"].lower()
    assert train_plan["mystery_truth"]["responsible_character_or_force"] != clock_plan["mystery_truth"]["responsible_character_or_force"]
    assert train_plan["mystery_truth"]["final_revelation"] != clock_plan["mystery_truth"]["final_revelation"]

    train_scenes = list_scenes(db_session, train_story.id)
    clock_scenes = list_scenes(db_session, clock_story.id)
    # Intermediate scenes and endings advance different events, not just swapped titles
    assert train_scenes[1].content != clock_scenes[1].content
    assert "siding" in train_scenes[-3].content.lower() or "boarding pass" in train_scenes[1].content.lower()
    assert "swapped seal" in clock_scenes[1].content.lower() or "extortion" in clock_scenes[-3].content.lower()

    from backend.app.services.character_service import list_characters
    from backend.app.services.choice_service import list_choices

    assert {c.name for c in list_characters(db_session, train_story.id)} != {
        c.name for c in list_characters(db_session, clock_story.id)
    }
    assert [c.choice_text for c in list_choices(db_session, train_story.id, train_scenes[0].id)] != [
        c.choice_text for c in list_choices(db_session, clock_story.id, clock_scenes[0].id)
    ]


def test_similar_titles_with_different_premises_and_genres_diverge_meaningfully(
    db_session, test_user
) -> None:
    from backend.app.services.world_state_engine import (
        STORY_GENERATION_BRIEF_KEY,
        get_world_var,
    )

    kingdom_story = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title="Ashes of the Crown",
            genre="Dark Fantasy",
            theme="Legacy",
            tone="Eerie",
            season="Winter",
            length="short",
            story_language="English",
            generation_brief=StoryGenerationBrief(
                premise="A forgotten kingdom's blood-oath awakens beneath the frozen shrine.",
                setting_name="The Bamboo Grove",
                setting_description="Ancient stone shrine.",
                suspense_level="medium",
            ),
        ),
    )
    romance_story = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title="Ashes of the Crown",
            genre="Romance",
            theme="Reunion",
            tone="Bittersweet",
            season="Spring",
            length="short",
            story_language="English",
            generation_brief=StoryGenerationBrief(
                premise="Two estranged actors reunite at a small theater after ten years.",
                setting_name="The Bamboo Grove",
                setting_description="Lantern courtyard.",
                suspense_level="low",
            ),
        ),
    )

    initialize_story_graph(db_session, kingdom_story)
    initialize_story_graph(db_session, romance_story)

    k_plan = get_world_var(db_session, kingdom_story.id, STORY_GENERATION_BRIEF_KEY)["narrative_plan"]
    r_plan = get_world_var(db_session, romance_story.id, STORY_GENERATION_BRIEF_KEY)["narrative_plan"]

    assert k_plan["mystery_truth"] is not None
    assert r_plan.get("mystery_truth") is None
    assert "royal sigil" in k_plan["major_developments"][0].lower() or "pact" in k_plan["main_conflict"].lower()
    assert "unsent letter" in r_plan["major_developments"][0].lower() or "silence" in r_plan["main_conflict"].lower()


def test_same_station_three_genres_produce_distinct_characters_scenes_choices_and_fallback(
    db_session, test_user
) -> None:
    from backend.app.ai.context_builder import StoryContextBuilder
    from backend.app.ai.narrative_generator import build_deterministic_fallback_narrative
    from backend.app.services.character_service import list_characters
    from backend.app.services.choice_service import list_choices

    story_a = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title="The Passenger Without a Name",
            genre="Mystery",
            theme="Concealed Identity",
            tone="Suspenseful",
            season="Autumn",
            length="medium",
            story_language="English",
            generation_brief=StoryGenerationBrief(
                premise="A missing passenger boarded under a concealed identity and vanished before dawn.",
                setting_name="Silent Station",
                setting_description="Foggy platform.",
                suspense_level="high",
            ),
        ),
    )
    story_b = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title="Two Versions of 11:40",
            genre="Psychological Thriller",
            theme="Unreliable Memory",
            tone="Unsettling",
            season="Winter",
            length="medium",
            story_language="English",
            generation_brief=StoryGenerationBrief(
                premise="A station employee experiences contradictory memories of the same night after a signal sabotage.",
                setting_name="Silent Station",
                setting_description="Foggy platform.",
                suspense_level="high",
            ),
        ),
    )
    story_c = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title="The 00:05 Return",
            genre="Horror",
            theme="Unfinished Reckoning",
            tone="Eerie",
            season="Winter",
            length="medium",
            story_language="English",
            generation_brief=StoryGenerationBrief(
                premise="A phantom train arrives at midnight carrying passengers who should no longer exist.",
                setting_name="Silent Station",
                setting_description="Foggy platform.",
                suspense_level="high",
            ),
        ),
    )

    for s in (story_a, story_b, story_c):
        initialize_story_graph(db_session, s, setting_id="silent-station")

    chars_a = list_characters(db_session, story_a.id)
    chars_b = list_characters(db_session, story_b.id)
    chars_c = list_characters(db_session, story_c.id)

    names_a = {c.name for c in chars_a}
    names_b = {c.name for c in chars_b}
    names_c = {c.name for c in chars_c}

    # Same setting must NOT lock all stories to the same Stationmaster/Minato cast
    assert names_a != names_b
    assert names_b != names_c
    assert names_a != names_c
    assert all(c.goals and c.secrets for c in (*chars_a, *chars_b, *chars_c))

    scenes_a = sorted(list_scenes(db_session, story_a.id), key=lambda x: x.scene_number)
    scenes_b = sorted(list_scenes(db_session, story_b.id), key=lambda x: x.scene_number)
    scenes_c = sorted(list_scenes(db_session, story_c.id), key=lambda x: x.scene_number)

    # Opening, intermediate discoveries, climax, and endings must all differ materially
    for idx in (0, 1, 2, 3, 4, 5):
        assert scenes_a[idx].content != scenes_b[idx].content
        assert scenes_b[idx].content != scenes_c[idx].content
        assert scenes_a[idx].content != scenes_c[idx].content

    choices_a = [c.choice_text for c in list_choices(db_session, story_a.id, scenes_a[0].id)]
    choices_b = [c.choice_text for c in list_choices(db_session, story_b.id, scenes_b[0].id)]
    choices_c = [c.choice_text for c in list_choices(db_session, story_c.id, scenes_c[0].id)]
    assert choices_a != choices_b
    assert choices_b != choices_c
    assert choices_a != choices_c

    # Verify actual runtime fallback narrative delivered to frontend differs in cast, plot, and dialogue
    builder = StoryContextBuilder(db_session)
    fb_a = build_deterministic_fallback_narrative(builder.build(story_a.id), reason="offline")
    fb_b = build_deterministic_fallback_narrative(builder.build(story_b.id), reason="offline")
    fb_c = build_deterministic_fallback_narrative(builder.build(story_c.id), reason="offline")

    assert fb_a.narrative_text != fb_b.narrative_text != fb_c.narrative_text
    assert fb_a.dialogue[0].character_name in names_a
    assert fb_b.dialogue[0].character_name in names_b
    assert fb_c.dialogue[0].character_name in names_c
    assert fb_a.dialogue[0].dialogue != fb_b.dialogue[0].dialogue != fb_c.dialogue[0].dialogue


def test_five_identical_selections_produce_five_distinct_stories(db_session, test_user) -> None:
    from backend.app.ai.context_builder import StoryContextBuilder
    from backend.app.ai.narrative_generator import build_deterministic_fallback_narrative
    from backend.app.services.character_service import list_characters
    from backend.app.services.choice_service import list_choices
    from backend.app.services.world_state_engine import STORY_GENERATION_BRIEF_KEY, get_world_var

    stories = []
    for _ in range(5):
        s = create_story(
            db_session,
            test_user.id,
            StoryCreate(
                title="The Last Train Never Arrived",
                genre="Mystery",
                theme="Truth",
                tone="Suspenseful",
                season="Autumn",
                length="medium",
                story_language="English",
                cover_image_url="/assets/story-covers/cover-silent-station.png",
                generation_brief=StoryGenerationBrief(
                    premise="The midnight express failed to arrive at the fogbound platform.",
                    setting_name="Silent Station",
                    setting_description="Foggy platform.",
                    suspense_level="high",
                ),
            ),
        )
        initialize_story_graph(db_session, s, setting_id="silent-station")
        stories.append(s)

    cast_sets = []
    conflicts = []
    branch_a_contents = []
    ending_contents = []
    first_choice_sets = []
    fallback_texts = []
    builder = StoryContextBuilder(db_session)

    for s in stories:
        chars = list_characters(db_session, s.id)
        cast_sets.append(frozenset(c.name for c in chars))
        brief = get_world_var(db_session, s.id, STORY_GENERATION_BRIEF_KEY)
        conflicts.append(brief["narrative_plan"]["main_conflict"])
        scenes = sorted(list_scenes(db_session, s.id), key=lambda x: x.scene_number)
        branch_a_contents.append(scenes[1].content)
        ending_contents.append(scenes[-3].content)
        first_choice_sets.append(tuple(c.choice_text for c in list_choices(db_session, s.id, scenes[0].id)))
        fallback_texts.append(build_deterministic_fallback_narrative(builder.build(s.id), reason="offline").narrative_text)

    assert len(set(cast_sets)) == 5
    assert len(set(conflicts)) == 5
    assert len(set(branch_a_contents)) == 5
    assert len(set(ending_contents)) == 5
    assert len(set(first_choice_sets)) == 5
    assert len(set(fallback_texts)) == 5


@pytest.mark.parametrize(
    ("language", "title", "premise"),
    [
        ("English", "The Last Train Never Arrived", "The midnight express vanished before dawn."),
        ("Hindi", "अंतिम रेलगाड़ी कभी नहीं आई", "मध्यरात्रि की एक्सप्रेस धुंध में गायब हो गई।"),
        ("Japanese", "終電は来なかった", "深夜の急行列車が霧の途中で姿を消した。"),
        ("French", "Le Dernier Train N'est Jamais Arrivé", "L'express de minuit a disparu dans la brume."),
    ],
)
def test_repeated_identical_selections_diverge_in_all_four_languages(
    db_session, test_user, language: str, title: str, premise: str
) -> None:
    from backend.app.ai.language_guard import validate_output_language
    from backend.app.services.character_service import list_characters

    s1 = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title=title,
            genre="Mystery",
            theme="Truth",
            tone="Suspenseful",
            season="Autumn",
            length="short",
            story_language=language,
            generation_brief=StoryGenerationBrief(
                premise=premise,
                setting_name="Silent Station",
                setting_description="Foggy platform.",
                suspense_level="high",
            ),
        ),
    )
    s2 = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title=title,
            genre="Mystery",
            theme="Truth",
            tone="Suspenseful",
            season="Autumn",
            length="short",
            story_language=language,
            generation_brief=StoryGenerationBrief(
                premise=premise,
                setting_name="Silent Station",
                setting_description="Foggy platform.",
                suspense_level="high",
            ),
        ),
    )

    initialize_story_graph(db_session, s1, setting_id="silent-station")
    initialize_story_graph(db_session, s2, setting_id="silent-station")

    assert {c.name for c in list_characters(db_session, s1.id)} != {
        c.name for c in list_characters(db_session, s2.id)
    }
    scenes1 = sorted(list_scenes(db_session, s1.id), key=lambda x: x.scene_number)
    scenes2 = sorted(list_scenes(db_session, s2.id), key=lambda x: x.scene_number)
    assert scenes1[1].content != scenes2[1].content
    assert scenes1[3].content != scenes2[3].content
    ok1, err1 = validate_output_language(scenes1[1].content, language)
    ok2, err2 = validate_output_language(scenes2[1].content, language)
    assert ok1, err1
    assert ok2, err2


def test_six_genres_on_same_setting_diverge_meaningfully(db_session, test_user) -> None:
    from backend.app.services.world_state_engine import STORY_GENERATION_BRIEF_KEY, get_world_var

    genres = ("Mystery", "Psychological Thriller", "Horror", "Romance", "Adventure", "Drama")
    conflicts = []
    branch_contents = []
    for g in genres:
        s = create_story(
            db_session,
            test_user.id,
            StoryCreate(
                title=f"Echoes of {g}",
                genre=g,
                theme="Choice",
                tone="Suspenseful",
                season="Autumn",
                length="short",
                story_language="English",
                generation_brief=StoryGenerationBrief(
                    premise=f"A {g.lower()} crisis unfolds at the old shrine.",
                    setting_name="Rain-Soaked Shrine",
                    setting_description="Stone torii in rain.",
                    suspense_level="medium",
                ),
            ),
        )
        initialize_story_graph(db_session, s, setting_id="mountain-shrine")
        brief = get_world_var(db_session, s.id, STORY_GENERATION_BRIEF_KEY)
        conflicts.append(brief["narrative_plan"]["main_conflict"])
        scenes = sorted(list_scenes(db_session, s.id), key=lambda x: x.scene_number)
        branch_contents.append(scenes[1].content)

    assert len(set(conflicts)) == 6
    assert len(set(branch_contents)) == 6


@pytest.mark.parametrize(
    ("language", "title", "premise"),
    [
        ("English", "The Last Train Never Arrived", "The midnight express vanished before dawn."),
        ("Hindi", "अंतिम रेलगाड़ी कभी नहीं आई", "मध्यरात्रि की एक्सप्रेस धुंध में गायब हो गई।"),
        ("Japanese", "終電は来なかった", "深夜の急行列車が霧の途中で姿を消した。"),
        ("French", "Le Dernier Train N'est Jamais Arrivé", "L'express de minuit a disparu dans la brume."),
    ],
)
def test_ending_decisions_control_truth_disclosure_across_all_four_languages(
    db_session, test_user, language: str, title: str, premise: str
) -> None:
    from backend.app.services.world_state_engine import STORY_GENERATION_BRIEF_KEY, get_world_var

    story = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title=title,
            genre="Mystery",
            theme="Truth",
            tone="Suspenseful",
            season="Autumn",
            length="medium",
            story_language=language,
            generation_brief=StoryGenerationBrief(
                premise=premise,
                setting_name="Silent Station",
                setting_description="Foggy platform.",
                suspense_level="high",
            ),
        ),
    )
    initialize_story_graph(db_session, story, setting_id="silent-station")
    plan = get_world_var(db_session, story.id, STORY_GENERATION_BRIEF_KEY)["narrative_plan"]
    mt = plan["mystery_truth"]
    scenes = sorted(list_scenes(db_session, story.id), key=lambda x: x.scene_number)
    ending_a, ending_b, ending_c = [s for s in scenes if s.is_ending]

    # Discover truth ending must reveal the story-specific revelation
    assert mt["final_revelation"] in ending_a.content
    # Keep secret hidden ending must NEVER reveal actual_truth or final_revelation
    assert mt["actual_truth"] not in ending_b.content
    assert mt["final_revelation"] not in ending_b.content
    # Leave unfinished ending must NEVER reveal actual_truth or final_revelation
    assert mt["actual_truth"] not in ending_c.content
    assert mt["final_revelation"] not in ending_c.content
    assert len({ending_a.content, ending_b.content, ending_c.content}) == 3


@pytest.mark.parametrize(
    ("title", "genre", "setting_id"),
    [
        ("The Last Train", "Mystery", "silent-station"),
        ("The Midnight Lantern", "Horror", "abandoned-house"),
        ("Echoes of Kyoto", "Romance", "old-shrine"),
    ],
)
def test_initialized_opening_and_scenes_do_not_duplicate_premise_or_sentences(
    db_session,
    test_user,
    title: str,
    genre: str,
    setting_id: str,
) -> None:
    from backend.app.services.world_state_engine import STORY_GENERATION_BRIEF_KEY, get_world_var

    story = create_story(
        db_session,
        test_user.id,
        StoryCreate(
            title=title,
            genre=genre,
            theme="Memory",
            tone="Melancholic",
            season="Autumn",
            length="medium",
            story_language="English",
        ),
    )
    initialize_story_graph(db_session, story, setting_id=setting_id)
    # Repeated initialization call must be idempotent and never append duplicate opening text
    initialize_story_graph(db_session, story, setting_id=setting_id)

    brief = get_world_var(db_session, story.id, STORY_GENERATION_BRIEF_KEY)
    premise = (brief or {}).get("premise", "")
    assert premise

    scenes = sorted(list_scenes(db_session, story.id), key=lambda x: x.scene_number)
    opening_content = scenes[0].content
    assert opening_content.count(premise) == 1
    assert f"Centered on '{title}'" not in opening_content

    sentences = [s.strip() for s in opening_content.split(".") if s.strip()]
    assert len(sentences) == len(set(sentences))

    for scene in scenes[1:]:
        assert premise not in scene.content
