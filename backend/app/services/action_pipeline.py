"""Integrated rule-driven narrative action pipeline for YÅ«gen Mayoiga.

Executes atomic state updates for a player choice or action in a single database transaction:
1. Verify story ownership & fetch current state
2. Validate choice selection & condition check
3. Read configured choice effects
4. Apply character emotion deltas & decay across scene transition
5. Apply directed relationship changes
6. Apply world-state modifications
7. Update hidden variables & YÅ«gen Meter
8. Create player-choice and emotional memories
9. Promote and trigger scheduled events (using PriorityEventManager logic)
10. Evaluate conditional endings
11. Advance current_scene_id and turn_number
12. Append to user_choices_log
13. Commit atomically; rollback on any failure
"""

from __future__ import annotations

import copy
import time
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.app.core.timing import logger

from algorithms.priority_events import PriorityEventManager, StoryEvent
from algorithms.state_store import EMOTIONS, clamp
from backend.app.models.character import Character
from backend.app.models.character_state import CharacterState
from backend.app.models.choice import Choice
from backend.app.models.ending import Ending
from backend.app.models.event import Event
from backend.app.models.memory import Memory
from backend.app.models.relationship import Relationship
from backend.app.models.scene import Scene
from backend.app.models.story import Story
from backend.app.models.user_choices_log import UserChoicesLog
from backend.app.models.user_ending import UserEnding
from backend.app.models.world_state import WorldState
from backend.app.services.emotion_engine import record_character_emotions
from backend.app.services.ending_engine import (
    check_and_trigger_endings,
    evaluate_condition_clause,
)
from backend.app.services.relationship_engine import apply_relationship_deltas
from backend.app.services.state_service import (
    get_or_create_story_state,
    get_unified_story_state,
    update_hidden_variables,
    update_yugen_meter,
)
from backend.app.core.timing import pipeline_timer
from backend.app.services.world_state_engine import (
    _INTERNAL_WORLD_STATE_KEYS,
    get_all_world_vars,
    set_world_var,
    update_world_state,
)


def _is_significant_action(
    choice: Choice | None,
    raw_effects: dict[str, Any],
    current_scene_id: int,
) -> bool:
    """Determine whether an action warrants creating a permanent character memory."""
    if raw_effects:
        return True
    if choice is not None and choice.next_scene_id is not None and choice.next_scene_id != current_scene_id:
        return True
    return False


def _resolve_memory_status(raw_effects: dict[str, Any], emotional_weight: int) -> str:
    """Resolve memory status preserving normal/cracked/gilded semantics."""
    explicit = raw_effects.get("memory_status")
    if explicit in ("normal", "cracked", "gilded"):
        return explicit
    if emotional_weight <= -40:
        return "cracked"
    if emotional_weight >= 40:
        return "gilded"
    return "normal"


def process_story_action(
    db: Session,
    user_id: int,
    story_id: int,
    choice_id: int | None = None,
    free_text: str | None = None,
    active_character_id: int | None = None,
) -> dict[str, Any]:
    """Execute the integrated state update pipeline atomically inside one transaction."""

    t0 = time.perf_counter()
    try:
        # 1. Verify story ownership
        story = db.scalar(
            select(Story).where(
                Story.id == story_id,
                Story.user_id == user_id,
            )
        )
        if story is None:
            raise ValueError(f"Story {story_id} not found or does not belong to user {user_id}.")

        # 2. Get current state and scene
        story_state = get_or_create_story_state(db, story_id, commit=False)
        current_scene_id = story_state.current_scene_id
        next_turn = story_state.turn_number + 1

        current_scene = db.scalar(
            select(Scene).where(
                Scene.id == current_scene_id,
                Scene.story_id == story_id,
            )
        )
        if current_scene is None:
            raise ValueError(f"Current scene {current_scene_id} not found in story {story_id}.")

        if story.status == "completed" or current_scene.is_ending:
            raise ValueError(
                f"Story {story_id} has already reached an ending and cannot accept further actions."
            )

        # 3. Validate choice if provided
        choice: Choice | None = None
        if choice_id is not None:
            choice = db.scalar(
                select(Choice).where(
                    Choice.id == choice_id,
                    Choice.scene_id == current_scene_id,
                    Choice.story_id == story_id,
                )
            )
            if choice is None:
                raise ValueError(
                    f"Choice {choice_id} is not an available option for current scene {current_scene_id}."
                )

            if not choice.allow_loop:
                prior_use = db.scalar(
                    select(UserChoicesLog.id).where(
                        UserChoicesLog.story_id == story_id,
                        UserChoicesLog.choice_id == choice_id,
                        UserChoicesLog.undone.is_(False),
                    )
                )
                if prior_use is not None:
                    raise ValueError(
                        f"Choice {choice_id} has already been executed and cannot be repeated."
                    )

            if choice.condition and isinstance(choice.condition, dict):
                pre_state = get_unified_story_state(db, story_id, include_hidden=True)
                for cond_key, cond_rule in choice.condition.items():
                    if not evaluate_condition_clause(cond_key, cond_rule, pre_state):
                        raise ValueError(
                            f"Choice {choice_id} prerequisites are not met ({cond_key})."
                        )

        if choice is None and not free_text:
            raise ValueError("Either a choice_id or free_text action must be supplied.")

        # 4. Extract effects and capture complete pre-action snapshot
        raw_effects: dict[str, Any] = choice.effects if choice else {}
        action_text: str = choice.choice_text if choice else (free_text or "")

        previous_relationships = [
            {
                "from_character": rel.from_character,
                "to_character": rel.to_character,
                "trust": rel.trust,
                "friendship": rel.friendship,
                "suspicion": rel.suspicion,
                "fear": rel.fear,
                "dependency": rel.dependency,
            }
            for rel in db.scalars(
                select(Relationship)
                .where(Relationship.story_id == story_id)
                .order_by(Relationship.id)
            ).all()
        ]
        story_ending_ids = list(
            db.scalars(select(Ending.id).where(Ending.story_id == story_id)).all()
        )
        previous_user_ending_ids = set(
            db.scalars(
                select(UserEnding.id).where(
                    UserEnding.user_id == user_id,
                    UserEnding.ending_id.in_(story_ending_ids),
                )
            ).all()
            if story_ending_ids
            else []
        )
        undo_snapshot: dict[str, Any] = {
            "previous_scene_id": current_scene_id,
            "previous_turn_number": story_state.turn_number,
            "previous_yugen_meter": story_state.yugen_meter,
            "previous_hidden_variables": copy.deepcopy(story_state.hidden_variables or {}),
            "previous_story_status": story.status,
            "previous_world_vars": copy.deepcopy(
                get_all_world_vars(db, story_id, include_internal=False)
            ),
            "previous_relationships": previous_relationships,
            "created_memory_ids": [],
            "triggered_events": [],
            "created_user_ending_ids": [],
        }

        # 5. Determine active character (default to first character in story if unspecified)
        if active_character_id is None:
            first_char = db.scalar(
                select(Character.id).where(Character.story_id == story_id)
            )
            active_character_id = first_char

        # 6. Apply Emotion Updates & Decay
        emotion_deltas: dict[str, int] = {}
        updated_emotion_chars: set[int] = set()
        if "emotions" in raw_effects and isinstance(raw_effects["emotions"], dict):
            for k, v in raw_effects["emotions"].items():
                if isinstance(v, dict):
                    cid = int(k)
                    record_character_emotions(
                        db,
                        story_id=story_id,
                        character_id=cid,
                        scene_id=choice.next_scene_id if (choice and choice.next_scene_id) else current_scene_id,
                        turn_number=next_turn,
                        deltas=v,
                        decay=True,
                    )
                    updated_emotion_chars.add(cid)
                elif k in EMOTIONS and active_character_id is not None:
                    emotion_deltas[k] = int(v)

        # Flat emotion deltas
        for emo in EMOTIONS:
            if emo in raw_effects and isinstance(raw_effects[emo], (int, float)):
                emotion_deltas[emo] = int(raw_effects[emo])

        if active_character_id is not None and (
            active_character_id not in updated_emotion_chars or emotion_deltas
        ):
            record_character_emotions(
                db,
                story_id=story_id,
                character_id=active_character_id,
                scene_id=choice.next_scene_id if (choice and choice.next_scene_id) else current_scene_id,
                turn_number=next_turn,
                deltas=emotion_deltas,
                decay=active_character_id not in updated_emotion_chars,
            )

        # 7. Apply Relationship Changes
        if "relationships" in raw_effects and isinstance(raw_effects["relationships"], dict):
            for rel_key, rel_deltas in raw_effects["relationships"].items():
                if isinstance(rel_key, (list, tuple)) and len(rel_key) == 2:
                    fc, tc = int(rel_key[0]), int(rel_key[1])
                    apply_relationship_deltas(db, story_id, fc, tc, rel_deltas)
                elif isinstance(rel_key, str) and "->" in rel_key:
                    parts = rel_key.split("->")
                    if len(parts) != 2:
                        raise ValueError(f"Invalid relationship key: {rel_key}")
                    fc, tc = int(parts[0].strip()), int(parts[1].strip())
                    apply_relationship_deltas(db, story_id, fc, tc, rel_deltas)
                else:
                    raise ValueError(f"Invalid relationship key: {rel_key}")

        # 8. Apply World State Modifications
        world_updates = raw_effects.get("world", {})
        if not isinstance(world_updates, dict):
            world_updates = {}
        for k, v in raw_effects.items():
            if k.startswith("world_"):
                world_updates[k[6:]] = v
        if world_updates:
            update_world_state(db, story_id, world_updates)

        # 9. Update Hidden Variables & YÅ«gen Meter
        hidden_updates = raw_effects.get("hidden", {})
        if not isinstance(hidden_updates, dict):
            hidden_updates = {}
        for k, v in raw_effects.items():
            if k.startswith("hidden_"):
                hidden_updates[k[7:]] = v
        if hidden_updates:
            update_hidden_variables(db, story_id, hidden_updates)

        # YÅ«gen meter adjustment
        yugen_delta = int(raw_effects.get("yugen_meter", 0))
        if yugen_delta:
            update_yugen_meter(db, story_id, yugen_delta)

        # 10. Create Permanent Memory only for significant decisions (with duplicate prevention)
        if active_character_id is not None and _is_significant_action(
            choice, raw_effects, current_scene_id
        ):
            memory_event = str(
                raw_effects.get("memory_event")
                or f"Selected: '{action_text}' in {current_scene.location}"
            )
            existing_memory = db.scalar(
                select(Memory.id).where(
                    Memory.story_id == story_id,
                    Memory.character_id == active_character_id,
                    Memory.event == memory_event,
                )
            )
            if existing_memory is None:
                emotional_weight = int(raw_effects.get("emotional_weight", 0))
                memory_status = _resolve_memory_status(raw_effects, emotional_weight)
                memory_type = raw_effects.get("memory_type")
                if memory_type not in ("short_term", "long_term", "emotional", "player_choice"):
                    memory_type = "emotional" if abs(emotional_weight) >= 30 else "player_choice"

                mem_record = Memory(
                    story_id=story_id,
                    character_id=active_character_id,
                    event=memory_event,
                    type=memory_type,
                    importance=clamp(int(raw_effects.get("memory_importance", 50))),
                    emotional_weight=max(-100, min(100, emotional_weight)),
                    status=memory_status,
                    created_turn=next_turn,
                )
                db.add(mem_record)
                db.flush()
                undo_snapshot["created_memory_ids"].append(mem_record.id)

        # 11. Process scheduled events through the priority queue.
        due_events = list(
            db.scalars(
                select(Event)
                .where(
                    Event.story_id == story_id,
                    Event.status.in_(("pending", "ready")),
                    Event.due_turn <= next_turn,
                )
                .order_by(Event.due_turn.asc(), Event.id.asc())
            ).all()
        )

        event_manager = PriorityEventManager()
        for ev in due_events:
            event_manager.add_event(
                StoryEvent(
                    event_id=str(ev.id),
                    due_time=ev.due_turn,
                    priority=ev.priority,
                    payload=ev,
                )
            )

        event_manager.schedule_pending()
        event_manager.promote_due_events(next_turn)

        triggered_events_desc: list[str] = []
        event_scene_id = (
            choice.next_scene_id
            if choice is not None and choice.next_scene_id is not None
            else current_scene_id
        )

        while True:
            queued_event = event_manager.pop_ready_event()
            if queued_event is None:
                break

            ev = queued_event.payload
            conditions = ev.trigger_condition or {}

            if not isinstance(conditions, dict):
                raise ValueError(
                    f"Event {ev.id} trigger_condition must be a JSON object."
                )

            current_event_state = get_unified_story_state(
                db, story_id, include_hidden=True
            )
            conditions_met = all(
                evaluate_condition_clause(key, rule, current_event_state)
                for key, rule in conditions.items()
            )

            if not conditions_met:
                ev.status = "ready"
                continue

            event_effects = ev.effects or {}
            if not isinstance(event_effects, dict):
                raise ValueError(f"Event {ev.id} effects must be a JSON object.")

            # Apply emotion deltas.
            event_emotions = event_effects.get("emotions", {})
            if not isinstance(event_emotions, dict):
                event_emotions = {}

            event_flat_emotions: dict[str, int] = {}

            for character_key, deltas in event_emotions.items():
                if isinstance(deltas, dict):
                    record_character_emotions(
                        db,
                        story_id=story_id,
                        character_id=int(character_key),
                        scene_id=event_scene_id,
                        turn_number=next_turn,
                        deltas=deltas,
                        decay=True,
                    )
                elif character_key in EMOTIONS and active_character_id is not None:
                    event_flat_emotions[character_key] = int(deltas)

            for emotion in EMOTIONS:
                if isinstance(event_effects.get(emotion), (int, float)):
                    event_flat_emotions[emotion] = int(event_effects[emotion])

            if active_character_id is not None and event_flat_emotions:
                record_character_emotions(
                    db,
                    story_id=story_id,
                    character_id=active_character_id,
                    scene_id=event_scene_id,
                    turn_number=next_turn,
                    deltas=event_flat_emotions,
                    decay=True,
                )

            # Apply directed relationship deltas.
            event_relationships = event_effects.get("relationships", {})
            if isinstance(event_relationships, dict):
                for rel_key, rel_deltas in event_relationships.items():
                    if isinstance(rel_key, (list, tuple)) and len(rel_key) == 2:
                        from_char, to_char = int(rel_key[0]), int(rel_key[1])
                    elif isinstance(rel_key, str) and "->" in rel_key:
                        parts = rel_key.split("->")
                        if len(parts) != 2:
                            raise ValueError(
                                f"Invalid relationship key in event {ev.id}: {rel_key}"
                            )
                        from_char, to_char = int(parts[0].strip()), int(parts[1].strip())
                    else:
                        raise ValueError(
                            f"Invalid relationship key in event {ev.id}: {rel_key}"
                        )

                    apply_relationship_deltas(
                        db, story_id, from_char, to_char, rel_deltas
                    )

            # Apply world-state updates.
            event_world = event_effects.get("world", {})
            if not isinstance(event_world, dict):
                raise ValueError(f"Event {ev.id} world effects must be an object.")

            for key, value in event_effects.items():
                if key.startswith("world_"):
                    event_world[key[6:]] = value

            if event_world:
                update_world_state(db, story_id, event_world)

            # Apply hidden-variable updates.
            event_hidden = event_effects.get("hidden", {})
            if not isinstance(event_hidden, dict):
                raise ValueError(f"Event {ev.id} hidden effects must be an object.")

            for key, value in event_effects.items():
                if key.startswith("hidden_"):
                    event_hidden[key[7:]] = value

            if event_hidden:
                update_hidden_variables(db, story_id, event_hidden)

            # Apply Yugen meter delta.
            event_yugen_delta = int(event_effects.get("yugen_meter", 0))
            if event_yugen_delta:
                update_yugen_meter(db, story_id, event_yugen_delta)

            undo_snapshot["triggered_events"].append(
                {"id": ev.id, "previous_status": ev.status}
            )
            ev.status = "done"
            triggered_events_desc.append(ev.description)

        # 12. Advance scene destination
        destination_scene_id = current_scene_id
        if choice and choice.next_scene_id:
            destination_scene_id = choice.next_scene_id

        dest_scene = db.scalar(
            select(Scene).where(
                Scene.id == destination_scene_id,
                Scene.story_id == story_id,
            )
        )

        story_state.current_scene_id = destination_scene_id
        story_state.turn_number = next_turn

        # 13. Evaluate Endings against updated unified state
        unified_state = get_unified_story_state(db, story_id, include_hidden=True)
        achieved_endings = check_and_trigger_endings(
            db, story_id=story_id, user_id=user_id, current_state=unified_state
        )

        if (dest_scene and dest_scene.is_ending) or achieved_endings:
            story.status = "completed"

        if story_ending_ids and achieved_endings:
            current_user_ending_ids = set(
                db.scalars(
                    select(UserEnding.id).where(
                        UserEnding.user_id == user_id,
                        UserEnding.ending_id.in_(story_ending_ids),
                    )
                ).all()
            )
            undo_snapshot["created_user_ending_ids"] = sorted(
                current_user_ending_ids - previous_user_ending_ids
            )

        # 14. Append to user_choices_log (reuse undone slot if turn was previously reverted)
        log_delta = dict(raw_effects) if isinstance(raw_effects, dict) else {}
        log_delta["_undo_snapshot"] = undo_snapshot
        existing_undone_log = db.scalar(
            select(UserChoicesLog).where(
                UserChoicesLog.story_id == story_id,
                UserChoicesLog.turn_number == next_turn,
                UserChoicesLog.undone.is_(True),
            )
        )
        if existing_undone_log is not None:
            prior_attempts = list(
                (existing_undone_log.delta or {}).get("_prior_undone_attempts") or []
            )
            prior_attempts.append(
                {
                    "scene_id": existing_undone_log.scene_id,
                    "choice_id": existing_undone_log.choice_id,
                    "free_text": existing_undone_log.free_text,
                    "parsed_action": existing_undone_log.parsed_action,
                }
            )
            log_delta["_prior_undone_attempts"] = prior_attempts
            existing_undone_log.user_id = user_id
            existing_undone_log.scene_id = current_scene_id
            existing_undone_log.choice_id = choice_id
            existing_undone_log.free_text = free_text
            existing_undone_log.parsed_action = action_text[:100]
            existing_undone_log.delta = log_delta
            existing_undone_log.undone = False
        else:
            log_entry = UserChoicesLog(
                user_id=user_id,
                story_id=story_id,
                turn_number=next_turn,
                scene_id=current_scene_id,
                choice_id=choice_id,
                free_text=free_text,
                parsed_action=action_text[:100],
                delta=log_delta,
                undone=False,
            )
            db.add(log_entry)

        # Commit single atomic transaction
        db.commit()
        db.refresh(story_state)

        logger.info(
            f"[TIMING] Deterministic State Mutation (DB Transaction): {time.perf_counter() - t0:.3f}s | "
            f"story_id={story_id} | turn={story_state.turn_number} | scene={story_state.current_scene_id}"
        )

        # Build clean user response
        return {
            "story_id": story_id,
            "turn_number": story_state.turn_number,
            "current_scene_id": story_state.current_scene_id,
            "scene_content": dest_scene.content if dest_scene else "",
            "scene_location": dest_scene.location if dest_scene else "",
            "scene_mood": dest_scene.mood if dest_scene else "",
            "is_ending": bool(dest_scene.is_ending) if dest_scene else False,
            "yugen_meter": story_state.yugen_meter,
            "applied_effects": raw_effects,
            "triggered_events": triggered_events_desc,
            "achieved_endings": [
                {"id": e.id, "name": e.name, "seal_text": e.seal_text}
                for e in achieved_endings
            ],
        }

    except Exception:
        db.rollback()
        raise


def undo_last_action(
    db: Session,
    user_id: int,
    story_id: int,
) -> dict[str, Any]:
    """Atomically revert the latest non-undone story action using its pre-action snapshot."""
    try:
        story = db.scalar(
            select(Story).where(
                Story.id == story_id,
                Story.user_id == user_id,
            )
        )
        if story is None:
            raise ValueError(f"Story {story_id} not found or does not belong to user {user_id}.")

        story_state = get_or_create_story_state(db, story_id, commit=False)
        if story_state.turn_number <= 0:
            raise ValueError("Nothing to undo: story is already at turn 0.")

        log_entry = db.scalar(
            select(UserChoicesLog)
            .where(
                UserChoicesLog.story_id == story_id,
                UserChoicesLog.undone.is_(False),
            )
            .order_by(UserChoicesLog.turn_number.desc(), UserChoicesLog.id.desc())
        )
        if log_entry is None:
            raise ValueError("Nothing to undo: no reversible action found.")

        delta = log_entry.delta if isinstance(log_entry.delta, dict) else {}
        snapshot = delta.get("_undo_snapshot")
        if not isinstance(snapshot, dict):
            raise ValueError("Latest action cannot be undone because no snapshot was recorded.")

        undone_turn = log_entry.turn_number
        prev_scene_id = int(snapshot["previous_scene_id"])
        prev_turn = int(snapshot["previous_turn_number"])
        prev_yugen = int(snapshot["previous_yugen_meter"])
        prev_hidden = copy.deepcopy(snapshot.get("previous_hidden_variables") or {})
        prev_story_status = str(snapshot.get("previous_story_status") or "active")
        prev_world_vars = snapshot.get("previous_world_vars") or {}
        prev_relationships = snapshot.get("previous_relationships") or []
        created_memory_ids = [int(mid) for mid in (snapshot.get("created_memory_ids") or [])]
        triggered_events = snapshot.get("triggered_events") or []
        created_user_ending_ids = [
            int(eid) for eid in (snapshot.get("created_user_ending_ids") or [])
        ]

        # 1. Restore StoryState and Story.status
        story_state.current_scene_id = prev_scene_id
        story_state.turn_number = prev_turn
        story_state.yugen_meter = clamp(prev_yugen)
        story_state.hidden_variables = prev_hidden
        story.status = prev_story_status

        # 2. Restore non-internal WorldState rows
        current_world_rows = list(
            db.scalars(
                select(WorldState).where(
                    WorldState.story_id == story_id,
                    WorldState.key.notin_(_INTERNAL_WORLD_STATE_KEYS),
                )
            ).all()
        )
        for row in current_world_rows:
            if row.key not in prev_world_vars:
                db.delete(row)
        for key, value in prev_world_vars.items():
            set_world_var(db, story_id, key, copy.deepcopy(value))

        # 3. Revert CharacterState emotion snapshots created after previous_turn_number
        db.execute(
            delete(CharacterState).where(
                CharacterState.story_id == story_id,
                CharacterState.turn_number > prev_turn,
            )
        )

        # 4. Restore Relationship rows
        prev_rel_map = {
            (int(item["from_character"]), int(item["to_character"])): item
            for item in prev_relationships
        }
        current_rels = list(
            db.scalars(select(Relationship).where(Relationship.story_id == story_id)).all()
        )
        seen_pairs: set[tuple[int, int]] = set()
        for rel in current_rels:
            pair = (rel.from_character, rel.to_character)
            if pair in prev_rel_map:
                saved = prev_rel_map[pair]
                rel.trust = clamp(int(saved["trust"]))
                rel.friendship = clamp(int(saved["friendship"]))
                rel.suspicion = clamp(int(saved["suspicion"]))
                rel.fear = clamp(int(saved["fear"]))
                rel.dependency = clamp(int(saved["dependency"]))
                seen_pairs.add(pair)
            else:
                db.delete(rel)

        for pair, saved in prev_rel_map.items():
            if pair not in seen_pairs:
                db.add(
                    Relationship(
                        story_id=story_id,
                        from_character=pair[0],
                        to_character=pair[1],
                        trust=clamp(int(saved["trust"])),
                        friendship=clamp(int(saved["friendship"])),
                        suspicion=clamp(int(saved["suspicion"])),
                        fear=clamp(int(saved["fear"])),
                        dependency=clamp(int(saved["dependency"])),
                    )
                )

        # 5. Remove memories created by this action
        if created_memory_ids:
            db.execute(
                delete(Memory).where(
                    Memory.story_id == story_id,
                    Memory.id.in_(created_memory_ids),
                )
            )

        # 6. Restore triggered event statuses
        for ev_info in triggered_events:
            ev_obj = db.scalar(
                select(Event).where(
                    Event.id == int(ev_info["id"]),
                    Event.story_id == story_id,
                )
            )
            if ev_obj is not None:
                ev_obj.status = str(ev_info.get("previous_status") or "pending")

        # 7. Remove newly achieved user endings
        if created_user_ending_ids:
            db.execute(
                delete(UserEnding).where(
                    UserEnding.user_id == user_id,
                    UserEnding.id.in_(created_user_ending_ids),
                )
            )

        # 8. Mark the action log entry as undone (never delete historical logs)
        log_entry.undone = True

        db.commit()
        db.refresh(story_state)

        restored_scene = db.scalar(
            select(Scene).where(
                Scene.id == story_state.current_scene_id,
                Scene.story_id == story_id,
            )
        )

        return {
            "story_id": story_id,
            "turn_number": story_state.turn_number,
            "undone_turn": undone_turn,
            "current_scene_id": story_state.current_scene_id,
            "scene_content": restored_scene.content if restored_scene else "",
            "scene_location": restored_scene.location if restored_scene else "",
            "scene_mood": restored_scene.mood if restored_scene else "",
            "is_ending": bool(restored_scene.is_ending) if restored_scene else False,
            "yugen_meter": story_state.yugen_meter,
            "story_status": story.status,
        }
    except Exception:
        db.rollback()
        raise
