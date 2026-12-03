"""World State Engine for Yūgen Mayoiga.

Handles:
- Persistent key-value world variables (weather, time, door, power, etc.)
- Values stored as JSONB
- Deterministic updates from choices and story events
- Story isolation
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models.world_state import WorldState

STORY_GENERATION_BRIEF_KEY = "_story_generation_brief"
GENERATED_NARRATIVE_SCENES_KEY = "_generated_narrative_scene_ids"
NARRATIVE_HISTORY_KEY = "_narrative_history"
_INTERNAL_WORLD_STATE_KEYS = {
    STORY_GENERATION_BRIEF_KEY,
    GENERATED_NARRATIVE_SCENES_KEY,
    NARRATIVE_HISTORY_KEY,
}


def get_all_world_vars(
    db: Session,
    story_id: int,
    *,
    include_internal: bool = False,
) -> dict[str, Any]:
    """Return world variables, excluding private narrative metadata by default."""
    records = list(
        db.scalars(
            select(WorldState)
            .where(WorldState.story_id == story_id)
            .order_by(WorldState.key)
        ).all()
    )
    return {
        record.key: record.value
        for record in records
        if include_internal or record.key not in _INTERNAL_WORLD_STATE_KEYS
    }


def get_world_var(db: Session, story_id: int, key: str, default: Any = None) -> Any:
    """Get a single world variable value."""
    record = db.scalar(
        select(WorldState).where(
            WorldState.story_id == story_id,
            WorldState.key == key,
        )
    )
    if record is None:
        return default
    return record.value


def set_world_var(
    db: Session,
    story_id: int,
    key: str,
    value: Any,
) -> WorldState:
    """Set or update a single world variable."""
    if not isinstance(key, str) or not key.strip():
        raise ValueError("World state variable key must be a non-empty string.")
    key = key.strip()
    record = db.scalar(
        select(WorldState).where(
            WorldState.story_id == story_id,
            WorldState.key == key,
        )
    )
    now = datetime.now(timezone.utc)
    if record is None:
        record = WorldState(
            story_id=story_id,
            key=key,
            value=value,
            updated_at=now,
        )
        db.add(record)
        db.flush()
    else:
        record.value = value
        record.updated_at = now
        db.flush()

    return record


def update_world_state(
    db: Session,
    story_id: int,
    updates: dict[str, Any],
) -> dict[str, Any]:
    """Apply a dictionary of world state updates."""
    for k, v in updates.items():
        set_world_var(db, story_id, k, v)
    return get_all_world_vars(db, story_id)
