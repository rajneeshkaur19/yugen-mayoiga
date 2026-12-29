"""Focused regression tests for story progression, DAG integrity, and AI-action transitions."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.ai.action_validator import execute_ai_mediated_action
from backend.app.ai.context_builder import StoryContextBuilder
from backend.app.ai.narrative_generator import build_deterministic_fallback_narrative
from backend.app.ai.schemas import AIStoryActionRequest, ChoiceRiskLevel, DynamicChoice
from backend.app.models.story_state import StoryState
from backend.app.models.user_choices_log import UserChoicesLog
from backend.app.models.user_ending import UserEnding
from backend.app.schemas.story import StoryCreate, StoryGenerationBrief
from backend.app.services.action_pipeline import process_story_action, undo_last_action
from backend.app.services.choice_service import list_choices
from backend.app.services.scene_service import list_scenes
from backend.app.services.story_initializer import initialize_story_graph
from backend.app.services.story_service import create_story


def _create_initialized_story(db_session: Session, user_id: int, length: str = "medium"):
    story = create_story(
        db_session,
        user_id,
        StoryCreate(
            title="hello",
            genre="Dark Fantasy",
            theme="Whispers in the grove",
            tone="Eerie",
            season="Autumn",
            length=length,
            story_language="English",
            generation_brief=StoryGenerationBrief(
                premise="A lantern glows inside the bamboo grove.",
                setting_name="The Bamboo Grove",
                setting_description="Tall bamboo stalks in midnight fog.",
                suspense_level="high",
            ),
        ),
    )
    init = initialize_story_graph(db_session, story, setting_id="bamboo-grove")
    return story, init


def test_choices_transition_to_distinct_scenes_with_distinct_consequences(
    db_session: Session,
    test_user,
) -> None:
    story, init = _create_initialized_story(db_session, test_user.id, length="medium")
    start_id = init["first_scene_id"]
    start_choices = list_choices(db_session, story.id, start_id)
    assert len(start_choices) >= 2

    choice_a, choice_b = start_choices[0], start_choices[1]
    assert choice_a.next_scene_id != choice_b.next_scene_id

    res_a = process_story_action(
        db=db_session,
        user_id=test_user.id,
        story_id=story.id,
        choice_id=choice_a.id,
    )
    assert res_a["current_scene_id"] == choice_a.next_scene_id
    assert res_a["current_scene_id"] != start_id
    assert res_a["turn_number"] == 1
    assert res_a["yugen_meter"] == 55

    # Repeated identical choice cannot duplicate a committed turn
    with pytest.raises(ValueError, match="not an available option"):
        process_story_action(
            db=db_session,
            user_id=test_user.id,
            story_id=story.id,
            choice_id=choice_a.id,
        )

    # Fresh story taking Choice B goes to a different scene & yugen_meter
    story2, init2 = _create_initialized_story(db_session, test_user.id, length="medium")
    choice_b2 = list_choices(db_session, story2.id, init2["first_scene_id"])[1]
    res_b = process_story_action(
        db=db_session,
        user_id=test_user.id,
        story_id=story2.id,
        choice_id=choice_b2.id,
    )
    assert res_b["current_scene_id"] == choice_b2.next_scene_id
    assert res_b["yugen_meter"] == 45
    assert res_b["scene_location"] != res_a["scene_location"]


def test_dynamic_choice_advances_scene_and_fallback_does_not_repeat_opening(
    db_session: Session,
    test_user,
) -> None:
    story, init = _create_initialized_story(db_session, test_user.id, length="long")
    start_id = init["first_scene_id"]

    # Dynamic choice targeting "Sunken Lantern Hollow" or using movement intent advances scene
    dyn = DynamicChoice(
        choice_id="dyn_move_1",
        choice_text="Follow the boundary stone path toward Sunken Lantern Hollow",
        action_intent="enter",
        target="Boundary Stone Path",
        risk_level=ChoiceRiskLevel.MEDIUM,
        scene_id=start_id,
    )
    exec_res = execute_ai_mediated_action(
        db=db_session,
        user_id=test_user.id,
        story_id=story.id,
        action_request=AIStoryActionRequest(dynamic_choice=dyn),
    )
    assert exec_res.status == "executed"
    assert exec_res.story_action_result is not None
    next_scene_id = exec_res.story_action_result["current_scene_id"]
    assert next_scene_id != start_id

    # Deterministic fallback after transition uses previous_scene -> new scene context
    ctx = StoryContextBuilder(db_session).build(story.id)
    assert ctx.previous_scene is not None
    assert ctx.previous_scene.id == start_id
    assert ctx.current_scene is not None
    assert ctx.current_scene.id == next_scene_id

    fallback = build_deterministic_fallback_narrative(ctx, reason="offline")
    assert ctx.previous_scene.location in fallback.narrative_text
    assert ctx.current_scene.location in fallback.narrative_text
    assert "A lantern glows inside the bamboo grove." not in fallback.narrative_text


def test_consecutive_transitions_reach_climax_and_terminal_ending_without_loops(
    db_session: Session,
    test_user,
) -> None:
    for length in ("short", "medium", "long"):
        story, init = _create_initialized_story(db_session, test_user.id, length=length)
        scenes = list_scenes(db_session, story.id)
        adj: dict[int, list[int]] = {s.id: [] for s in scenes}
        for s in scenes:
            for ch in list_choices(db_session, story.id, s.id):
                if ch.next_scene_id is not None:
                    adj[s.id].append(ch.next_scene_id)

        # Verify initialized graph has no cycles (pure DAG)
        visiting: set[int] = set()
        visited: set[int] = set()

        def _has_cycle(node: int) -> bool:
            if node in visiting:
                return True
            if node in visited:
                return False
            visiting.add(node)
            for nxt in adj.get(node, []):
                if _has_cycle(nxt):
                    return True
            visiting.remove(node)
            visited.add(node)
            return False

        assert not _has_cycle(init["first_scene_id"])

        # Play consecutive choices from start to a terminal ending
        visited_path: list[int] = [init["first_scene_id"]]
        for _ in range(10):
            state = db_session.scalar(select(StoryState).where(StoryState.story_id == story.id))
            assert state is not None
            cur_choices = list_choices(db_session, story.id, state.current_scene_id)
            if not cur_choices:
                break
            res = process_story_action(
                db=db_session,
                user_id=test_user.id,
                story_id=story.id,
                choice_id=cur_choices[0].id,
            )
            assert res["current_scene_id"] not in visited_path
            visited_path.append(res["current_scene_id"])
            if res["is_ending"]:
                break

        db_session.refresh(story)
        assert story.status == "completed"
        logs = list(
            db_session.scalars(
                select(UserChoicesLog)
                .where(UserChoicesLog.story_id == story.id)
                .order_by(UserChoicesLog.turn_number.asc())
            ).all()
        )
        assert len(logs) >= 2


def test_short_story_has_complete_arc_and_distinct_endings(
    db_session: Session,
    test_user,
) -> None:
    story, init = _create_initialized_story(db_session, test_user.id, length="short")
    assert init["scenes_created"] == 5
    assert init["choices_created"] == 4
    assert init["endings_created"] == 2

    scenes = sorted(list_scenes(db_session, story.id), key=lambda s: s.scene_number)
    start_scene, branch_scene, climax_scene, ending_a, ending_b = scenes
    assert start_scene.is_ending is False
    assert branch_scene.is_ending is False
    assert climax_scene.is_ending is False
    assert ending_a.is_ending is True
    assert ending_b.is_ending is True

    # Each stage has distinct, meaningful narrative progression and distinct endings
    assert start_scene.content != branch_scene.content
    assert branch_scene.content != climax_scene.content
    assert ending_a.content != ending_b.content
    assert "ancient bargain" in start_scene.content.lower() or "pact" in start_scene.content.lower()
    assert "shatter" in ending_a.content.lower() or "break" in ending_a.content.lower()
    assert "covenant" in ending_b.content.lower() or "remain" in ending_b.content.lower()


def test_every_branch_in_short_medium_long_reaches_an_ending_and_completion_blocks_further_actions(
    db_session: Session,
    test_user,
) -> None:
    for length in ("short", "medium", "long"):
        story, init = _create_initialized_story(db_session, test_user.id, length=length)
        scenes = {s.id: s for s in list_scenes(db_session, story.id)}
        adj: dict[int, list[int]] = {}
        for sid, s in scenes.items():
            outgoing = list_choices(db_session, story.id, sid)
            for ch in outgoing:
                assert ch.next_scene_id in scenes
            adj[sid] = [ch.next_scene_id for ch in outgoing if ch.next_scene_id is not None]
            if not s.is_ending:
                assert len(adj[sid]) >= 1

        # Every reachable playable scene must have a path to an ending scene
        def _can_reach_ending(node_id: int) -> bool:
            seen: set[int] = set()
            stack = [node_id]
            while stack:
                cur = stack.pop()
                if cur in seen:
                    continue
                seen.add(cur)
                if scenes[cur].is_ending:
                    return True
                stack.extend(adj.get(cur, []))
            return False

        for sid in scenes:
            assert _can_reach_ending(sid)

    # Play short story to ending, verify completed state, block further actions, and verify Undo rollback
    story, init = _create_initialized_story(db_session, test_user.id, length="short")
    c1 = list_choices(db_session, story.id, init["first_scene_id"])[0]  # start -> branch_a
    r1 = process_story_action(db=db_session, user_id=test_user.id, story_id=story.id, choice_id=c1.id)
    assert r1["is_ending"] is False

    c2 = list_choices(db_session, story.id, r1["current_scene_id"])[0]  # branch_a -> climax
    r2 = process_story_action(db=db_session, user_id=test_user.id, story_id=story.id, choice_id=c2.id)
    assert r2["is_ending"] is False

    c3 = list_choices(db_session, story.id, r2["current_scene_id"])[0]  # climax -> ending_a
    r3 = process_story_action(db=db_session, user_id=test_user.id, story_id=story.id, choice_id=c3.id)
    assert r3["is_ending"] is True
    assert len(r3["achieved_endings"]) >= 1
    db_session.refresh(story)
    assert story.status == "completed"

    user_endings = list(
        db_session.scalars(select(UserEnding).where(UserEnding.user_id == test_user.id)).all()
    )
    assert len(user_endings) >= 1

    # Additional actions rejected after completion
    with pytest.raises(ValueError, match="already reached an ending"):
        process_story_action(
            db=db_session,
            user_id=test_user.id,
            story_id=story.id,
            free_text="Keep exploring",
        )

    # Undo rolls back completed story cleanly to active
    undo_res = undo_last_action(db=db_session, user_id=test_user.id, story_id=story.id)
    assert undo_res["story_status"] == "active"
    assert undo_res["is_ending"] is False


def test_long_story_intermediate_scenes_have_unique_title_driven_content(
    db_session: Session,
    test_user,
) -> None:
    story, _ = _create_initialized_story(db_session, test_user.id, length="long")
    scenes = sorted(list_scenes(db_session, story.id), key=lambda s: s.scene_number)
    contents = [s.content for s in scenes]
    assert len(contents) == 10
    assert len(set(contents)) == 10
    assert all("hello" in s.content for s in scenes)
    assert ", Someone" not in scenes[0].content


def test_generate_narrative_fallback_does_not_overwrite_initialized_scene_content(
    client,
    db_session: Session,
    test_user,
    auth_headers: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.ai.exceptions import AIProviderError
    from backend.app.ai.narrative_generator import NarrativeGenerator

    story, init = _create_initialized_story(db_session, test_user.id, length="short")
    first_scene_id = init["first_scene_id"]
    original_scene = list_scenes(db_session, story.id)[0]
    original_content = original_scene.content

    def _fail_generate(*args, **kwargs):
        raise AIProviderError("All providers offline")

    monkeypatch.setattr(NarrativeGenerator, "generate_narrative", _fail_generate)

    resp = client.post(
        f"/stories/{story.id}/generate-narrative",
        json={},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["is_fallback"] is True
    assert data["generation_source"] == "deterministic_fallback"
    assert data["scene"]["content"] == original_content

    db_session.expire_all()
    persisted_scene = list_scenes(db_session, story.id)[0]
    assert persisted_scene.content == original_content
