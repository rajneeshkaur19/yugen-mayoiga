"""Character API endpoints — CRUD for characters and their traits."""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from backend.app.ai.exceptions import AITranslationError
from backend.app.ai.translator import TranslationService



from backend.app.api.auth import get_current_user, get_db
from backend.app.models.user import User
from backend.app.schemas.character import (
    CharacterCreate,
    CharacterRead,
    CharacterTraitsCreate,
    CharacterTraitsRead,
    CharacterUpdate,
)
from backend.app.services.image_generation_service import generate_character_portrait
from backend.app.services.character_service import (
    create_character,
    delete_character,
    get_character,
    get_traits,
    list_characters,
    update_character,
    upsert_traits,
)
from backend.app.services.story_service import get_story
from backend.app.services.world_state_engine import STORY_GENERATION_BRIEF_KEY, get_world_var

def _translate_character_content(data: CharacterCreate, target_language: str) -> CharacterCreate:
    """Translate player-facing text while preserving identity and visual prompts."""
    if not target_language or target_language == "English":
        return data

    payload = {}
    locations = {}

    for field in ("role", "background"):
        value = getattr(data, field)
        if isinstance(value, str) and value.strip():
            payload[field] = value
            locations[field] = (field, None)

    for field in ("goals", "fears", "secrets"):
        for index, value in enumerate(getattr(data, field)):
            if isinstance(value, str) and value.strip():
                key = f"{field}__{index}"
                payload[key] = value
                locations[key] = (field, index)

    if not payload:
        return data

    translated = TranslationService().translate_batch(
        payload,
        target_language=target_language,
        preserve_terms=[data.name],
    )

    if set(translated) != set(payload):
        raise ValueError("Translator returned an incomplete character translation.")

    updates = {}
    translated_lists = {}

    for key in payload:
        value = translated[key]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Empty translation returned for '{key}'.")

        field, index = locations[key]
        if index is None:
            updates[field] = value
        else:
            if field not in translated_lists:
                translated_lists[field] = list(getattr(data, field))
            translated_lists[field][index] = value

    updates.update(translated_lists)
    return data.model_copy(update=updates)


router = APIRouter(
    prefix="/stories/{story_id}/characters",
    tags=["Characters"],
)


def _require_story(story_id: int, user: User, db: Session):
    story = get_story(db, story_id, user.id)
    if story is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Story not found",
        )
    return story


@router.post("", response_model=CharacterRead, status_code=status.HTTP_201_CREATED)
def create_new_character(
    story_id: int,
    data: CharacterCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Add a character to a story."""
    story = _require_story(story_id, current_user, db)

    try:
        translated_data = _translate_character_content(
            data,
            story.story_language,
        )
    except (AITranslationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Character translation failed: {exc}",
        ) from exc

    try:
        return create_character(db, story_id, translated_data)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        )


@router.get("", response_model=list[CharacterRead])
def list_story_characters(
    story_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List all characters in a story."""
    _require_story(story_id, current_user, db)
    return list_characters(db, story_id)


@router.get("/{character_id}", response_model=CharacterRead)
def get_story_character(
    story_id: int,
    character_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retrieve a character from a story."""
    _require_story(story_id, current_user, db)
    char = get_character(db, story_id, character_id)
    if char is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Character not found")
    return char


@router.patch("/{character_id}", response_model=CharacterRead)
def edit_character(
    story_id: int,
    character_id: int,
    data: CharacterUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update a character's fields."""
    _require_story(story_id, current_user, db)
    try:
        char = update_character(db, story_id, character_id, data)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if char is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Character not found")
    return char


@router.delete("/{character_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_character(
    story_id: int,
    character_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Delete a character from a story."""
    _require_story(story_id, current_user, db)
    deleted = delete_character(db, story_id, character_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Character not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{character_id}/traits", response_model=CharacterTraitsRead)
def get_character_traits(
    story_id: int,
    character_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retrieve personality traits for a character."""
    _require_story(story_id, current_user, db)
    char = get_character(db, story_id, character_id)
    if char is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Character not found")
    traits = get_traits(db, character_id)
    if traits is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Traits not set")
    return traits


@router.put("/{character_id}/traits", response_model=CharacterTraitsRead)
def set_character_traits(
    story_id: int,
    character_id: int,
    data: CharacterTraitsCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Create or replace personality traits for a character."""
    _require_story(story_id, current_user, db)
    traits = upsert_traits(db, story_id, character_id, data.model_dump())
    if traits is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Character not found")
    return traits


@router.post("/{character_id}/generate-portrait", response_model=CharacterRead, status_code=status.HTTP_200_OK)
def generate_portrait_for_character(
    story_id: int,
    character_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Generate and persist an ink-wash gothic portrait for the given character.

    If portrait_image_url is already present, returns it immediately without consuming AI quota.
    """
    story = _require_story(story_id, current_user, db)
    char = get_character(db, story_id, character_id)
    if char is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Character not found")

    if char.portrait_image_url:
        return char

    brief = get_world_var(db, story.id, STORY_GENERATION_BRIEF_KEY)
    brief_dict = brief if isinstance(brief, dict) else {}

    result = generate_character_portrait(
        name=char.name,
        role=char.role,
        visual_description=char.visual_description,
        visual_prompt_anchor=char.visual_prompt_anchor,
        background=char.background,
        tone=getattr(story, "tone", None),
        genre=getattr(story, "genre", None),
        theme=getattr(story, "theme", None),
        title=getattr(story, "title", None),
        setting_name=brief_dict.get("setting_name"),
        atmosphere=brief_dict.get("atmosphere"),
        visual_style=brief_dict.get("visual_style"),
    )

    if result.success and result.image_url:
        try:
            char.portrait_image_url = result.image_url
            db.commit()
            db.refresh(char)
        except Exception:
            db.rollback()
            raise

    return char
