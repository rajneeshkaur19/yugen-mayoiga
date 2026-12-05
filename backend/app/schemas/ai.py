from typing import Optional
from pydantic import BaseModel, ConfigDict, Field


class LocationImageGenerateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=500)
    atmosphere: Optional[str] = Field(default="Mysterious and atmospheric", max_length=100)
    visual_details: Optional[str] = Field(default=None, max_length=300)


class LocationImageGenerateResponse(BaseModel):
    success: bool
    image_url: Optional[str] = None
    prompt_used: str
    provider: Optional[str] = None
    source_type: str = "ai_generated"
    image_status: str = "generated"  # generated | cached | fallback | failed | missing
    is_fallback: bool = False
    quota_exhausted: bool = False
    missing_config: Optional[str] = None
    message: str


class StoryCoverGenerateResponse(BaseModel):
    story_id: int
    cover_image_url: Optional[str] = None
    generation: LocationImageGenerateResponse


class ArtworkGalleryItem(BaseModel):
    item_id: str
    category: str  # cover | scene | portrait
    title: str
    subtitle: Optional[str] = None
    image_url: Optional[str] = None
    image_status: str  # generated | cached | fallback | missing
    scene_id: Optional[int] = None
    scene_number: Optional[int] = None
    character_id: Optional[int] = None


class ArtworkGalleryResponse(BaseModel):
    story_id: int
    story_title: str
    items: list[ArtworkGalleryItem]
