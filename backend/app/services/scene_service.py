"""Service operations for scene management."""

from typing import Sequence

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.attributes import set_committed_value

from backend.app.models.character import Character
from backend.app.models.scene import Scene
from backend.app.models.scene_character import SceneCharacter
from backend.app.schemas.scene import SceneCreate, SceneUpdate


class InvalidSceneCharacterError(ValueError):
    """Raised when scene character associations reference invalid or cross-story IDs."""


def _get_story_scene(db: Session, story_id: int, scene_id: int) -> Scene | None:
    return db.scalar(
        select(Scene)
        .options(selectinload(Scene.scene_characters))
        .where(
            Scene.id == scene_id,
            Scene.story_id == story_id,
        )
    )


def sync_scene_characters(
    db: Session,
    story_id: int,
    scene_id: int,
    character_ids: Sequence[int],
    *,
    presence: str = "present",
    commit: bool = False,
) -> list[SceneCharacter]:
    """Validate and synchronize authoritative scene-character associations.

    Rejects invalid or cross-story character IDs with ``ValueError``, prevents
    duplicate rows, and updates existing associations in place.
    """
    deduped_ids: list[int] = list(dict.fromkeys(int(cid) for cid in character_ids))
    if deduped_ids:
        valid_ids = set(
            db.scalars(
                select(Character.id).where(
                    Character.story_id == story_id,
                    Character.id.in_(deduped_ids),
                )
            ).all()
        )
        invalid_ids = [cid for cid in deduped_ids if cid not in valid_ids]
        if invalid_ids:
            raise InvalidSceneCharacterError(
                f"Invalid or cross-story character_id(s) for story {story_id}: {invalid_ids}"
            )

    existing_rows = list(
        db.scalars(
            select(SceneCharacter).where(
                SceneCharacter.story_id == story_id,
                SceneCharacter.scene_id == scene_id,
            )
        ).all()
    )
    existing_by_char = {row.character_id: row for row in existing_rows}
    target_set = set(deduped_ids)

    for char_id, row in existing_by_char.items():
        if char_id not in target_set:
            db.delete(row)

    result: list[SceneCharacter] = []
    for char_id in deduped_ids:
        existing = existing_by_char.get(char_id)
        if existing is not None:
            if existing.presence != "required":
                existing.presence = presence
            result.append(existing)
        else:
            row = SceneCharacter(
                story_id=story_id,
                scene_id=scene_id,
                character_id=char_id,
                presence=presence,
            )
            db.add(row)
            result.append(row)

    db.flush()
    if commit:
        db.commit()
    return result


def create_scene(db: Session, story_id: int, data: SceneCreate) -> Scene:
    scene = Scene(
        story_id=story_id,
        scene_number=data.scene_number,
        content=data.content,
        location=data.location,
        mood=data.mood,
        haiku=data.haiku,
        scene_image_url=data.scene_image_url,
        is_ending=data.is_ending,
    )
    try:
        db.add(scene)
        db.flush()
        synced_rows: list[SceneCharacter] = []
        if data.character_ids is not None:
            synced_rows = sync_scene_characters(
                db,
                story_id,
                scene.id,
                data.character_ids,
                presence="present",
                commit=False,
            )
        db.commit()
        db.refresh(scene)
        if hasattr(type(scene), "__mapper__"):
            set_committed_value(scene, "scene_characters", synced_rows)
        return scene
    except IntegrityError as exc:
        db.rollback()
        raise ValueError(
            "A scene with this scene_number already exists in the story"
        ) from exc
    except Exception:
        db.rollback()
        raise


def get_scene(db: Session, story_id: int, scene_id: int) -> Scene | None:
    return _get_story_scene(db, story_id, scene_id)


def list_scenes(db: Session, story_id: int) -> list[Scene]:
    return list(
        db.scalars(
            select(Scene)
            .options(selectinload(Scene.scene_characters))
            .where(Scene.story_id == story_id)
            .order_by(Scene.scene_number)
        ).all()
    )


def update_scene(
    db: Session,
    story_id: int,
    scene_id: int,
    data: SceneUpdate,
) -> Scene | None:
    scene = _get_story_scene(db, story_id, scene_id)
    if scene is None:
        return None

    updates = data.model_dump(exclude_unset=True)
    character_ids = updates.pop("character_ids", None)
    has_character_update = "character_ids" in data.model_fields_set and character_ids is not None
    if not updates and not has_character_update:
        return scene

    try:
        for field, value in updates.items():
            setattr(scene, field, value)
        if has_character_update:
            sync_scene_characters(
                db,
                story_id,
                scene.id,
                character_ids,
                presence="present",
                commit=False,
            )
        db.commit()
        return _get_story_scene(db, story_id, scene.id) or scene
    except Exception:
        db.rollback()
        raise


def delete_scene(db: Session, story_id: int, scene_id: int) -> bool:
    scene = _get_story_scene(db, story_id, scene_id)
    if scene is None:
        return False
    try:
        db.delete(scene)
        db.commit()
        return True
    except Exception:
        db.rollback()
        raise
