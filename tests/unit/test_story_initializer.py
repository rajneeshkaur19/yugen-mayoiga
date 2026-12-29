"""Tests for story-specific graph initialization (story_initializer)."""

from __future__ import annotations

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
