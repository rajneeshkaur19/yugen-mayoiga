from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from backend.app.api.auth import get_current_user, get_db
from backend.app.models.character import Character
from backend.app.models.scene import Scene
from backend.app.models.user import User
from backend.app.schemas.ai import (
    ArtworkGalleryItem,
    ArtworkGalleryResponse,
    LocationImageGenerateResponse,
    StoryCoverGenerateResponse,
)
from backend.app.schemas.story import (
    StoryCreate,
    StoryInitializeRequest,
    StoryInitializeResponse,
    StoryRead,
    StoryUpdate,
)
from backend.app.services.image_generation_service import (
    MAX_UPLOAD_IMAGE_BYTES,
    generate_story_cover_image,
    validate_and_store_uploaded_image,
)
from backend.app.services.story_initializer import initialize_story_graph
from backend.app.services.story_service import (
    create_story,
    delete_story,
    get_story,
    get_user_stories,
    update_story,
)
from backend.app.services.world_state_engine import STORY_GENERATION_BRIEF_KEY, get_world_var

router = APIRouter(prefix="/stories", tags=["Stories"])


@router.post(
    "",
    response_model=StoryRead,
    status_code=status.HTTP_201_CREATED,
)
def create_new_story(
    story_data: StoryCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return create_story(db, current_user.id, story_data)


@router.post(
    "/{story_id}/initialize",
    response_model=StoryInitializeResponse,
    status_code=status.HTTP_200_OK,
)
def initialize_story(
    story_id: int,
    payload: StoryInitializeRequest | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    story = get_story(db, story_id, current_user.id)
    if story is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Story not found",
        )
    return initialize_story_graph(
        db,
        story,
        setting_id=payload.setting_id if payload else None,
    )


@router.get("", response_model=list[StoryRead])
def list_stories(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_user_stories(db, current_user.id)


@router.get("/{story_id}", response_model=StoryRead)
def retrieve_story(
    story_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    story = get_story(db, story_id, current_user.id)

    if story is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Story not found",
        )

    return story


@router.patch("/{story_id}", response_model=StoryRead)
def edit_story(
    story_id: int,
    story_data: StoryUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    story = update_story(db, story_id, current_user.id, story_data)

    if story is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Story not found",
        )

    return story


@router.delete(
    "/{story_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_story(
    story_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    deleted = delete_story(db, story_id, current_user.id)

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Story not found",
        )

    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _infer_image_status(url: str | None) -> str:
    if not url:
        return "missing"
    if "/assets/" in url or "fallback" in url.lower():
        return "fallback"
    return "generated"


@router.post("/{story_id}/cover-upload", response_model=StoryCoverGenerateResponse)
async def upload_story_cover(
    story_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    story = get_story(db, story_id, current_user.id)
    if not story:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Story not found",
        )

    raw_bytes = await file.read(MAX_UPLOAD_IMAGE_BYTES + 1)
    if len(raw_bytes) > MAX_UPLOAD_IMAGE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Image exceeds maximum allowed size of {MAX_UPLOAD_IMAGE_BYTES // (1024 * 1024)}MB.",
        )

    rel_url, err = validate_and_store_uploaded_image(raw_bytes, content_type=file.content_type)
    if err or not rel_url:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err or "Invalid image upload.")

    story.cover_image_url = rel_url
    db.commit()
    db.refresh(story)

    return StoryCoverGenerateResponse(
        story_id=story.id,
        cover_image_url=rel_url,
        generation=LocationImageGenerateResponse(
            success=True,
            image_url=rel_url,
            prompt_used="User uploaded custom cover",
            provider="User Upload",
            source_type="uploaded",
            image_status="generated",
            is_fallback=False,
            quota_exhausted=False,
            missing_config=None,
            message="Custom cover uploaded and saved successfully.",
        ),
    )


@router.post("/{story_id}/generate-cover", response_model=StoryCoverGenerateResponse)
def generate_cover_for_story(
    story_id: int,
    force: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    story = get_story(db, story_id, current_user.id)
    if not story:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Story not found",
        )

    if story.cover_image_url and not force:
        return StoryCoverGenerateResponse(
            story_id=story.id,
            cover_image_url=story.cover_image_url,
            generation=LocationImageGenerateResponse(
                success=True,
                image_url=story.cover_image_url,
                prompt_used="Existing story cover",
                provider="Cache",
                source_type="cached",
                image_status="cached",
                is_fallback=_infer_image_status(story.cover_image_url) == "fallback",
                quota_exhausted=False,
                missing_config=None,
                message="Existing story cover returned.",
            ),
        )

    brief = get_world_var(db, story.id, STORY_GENERATION_BRIEF_KEY)
    brief_dict = brief if isinstance(brief, dict) else {}

    result = generate_story_cover_image(
        title=story.title,
        genre=story.genre,
        tone=story.tone,
        theme=story.theme,
        season=story.season,
        setting_name=brief_dict.get("setting_name"),
        setting_description=brief_dict.get("setting_description"),
        atmosphere=brief_dict.get("atmosphere"),
        visual_style=brief_dict.get("visual_style"),
        opening_premise=brief_dict.get("opening_premise"),
    )

    if result.image_url:
        story.cover_image_url = result.image_url
        db.commit()
        db.refresh(story)

    return StoryCoverGenerateResponse(
        story_id=story.id,
        cover_image_url=story.cover_image_url,
        generation=result,
    )


@router.get("/{story_id}/artwork-gallery", response_model=ArtworkGalleryResponse)
def get_story_artwork_gallery(
    story_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    story = get_story(db, story_id, current_user.id)
    if not story:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Story not found",
        )

    items: list[ArtworkGalleryItem] = []
    seen_urls: set[str] = set()

    def _add_item(item: ArtworkGalleryItem) -> None:
        if item.image_url:
            if item.image_url in seen_urls:
                return
            seen_urls.add(item.image_url)
        items.append(item)

    _add_item(
        ArtworkGalleryItem(
            item_id=f"cover-{story.id}",
            category="cover",
            title=story.title,
            subtitle=story.genre or story.theme or "Story Cover",
            image_url=story.cover_image_url,
            image_status=_infer_image_status(story.cover_image_url),
        )
    )

    scenes = (
        db.query(Scene)
        .filter(Scene.story_id == story.id)
        .order_by(Scene.scene_number.asc(), Scene.id.asc())
        .all()
    )
    for scene in scenes:
        _add_item(
            ArtworkGalleryItem(
                item_id=f"scene-{scene.id}",
                category="scene",
                title=scene.location or f"Scene {scene.scene_number}",
                subtitle=scene.mood,
                image_url=scene.scene_image_url,
                image_status=_infer_image_status(scene.scene_image_url),
                scene_id=scene.id,
                scene_number=scene.scene_number,
            )
        )

    characters = (
        db.query(Character)
        .filter(Character.story_id == story.id)
        .order_by(Character.id.asc())
        .all()
    )
    for char in characters:
        _add_item(
            ArtworkGalleryItem(
                item_id=f"character-{char.id}",
                category="portrait",
                title=char.name,
                subtitle=char.role,
                image_url=char.portrait_image_url,
                image_status=_infer_image_status(char.portrait_image_url),
                character_id=char.id,
            )
        )

    return ArtworkGalleryResponse(
        story_id=story.id,
        story_title=story.title,
        items=items,
    )
