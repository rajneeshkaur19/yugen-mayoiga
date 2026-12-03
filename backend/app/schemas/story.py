from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


StoryLength = Literal["short", "medium", "long"]
StoryStatus = Literal["active", "completed", "abandoned"]
StoryLanguage = Literal["English", "Japanese", "Hindi", "French"]
SuspenseLevel = Literal["low", "medium", "high"]


class StoryGenerationBrief(BaseModel):
    """Persistent player-selected direction used by every narrative generation."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    premise: str | None = Field(default=None, max_length=500)
    setting_name: str = Field(min_length=1, max_length=100)
    setting_description: str = Field(default="", max_length=1500)
    atmosphere: str | None = Field(default=None, max_length=300)
    visual_details: str | None = Field(default=None, max_length=500)
    image_description: str | None = Field(default=None, max_length=2000)
    suspense_level: SuspenseLevel = "medium"


class StoryCreate(BaseModel):
    """Validated data required to create a story."""

    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    genre: str = Field(min_length=1, max_length=50)
    theme: str = Field(min_length=1, max_length=100)
    tone: str = Field(min_length=1, max_length=50)
    season: str = Field(min_length=1, max_length=30)
    length: StoryLength
    story_language: StoryLanguage = "English"
    cover_image_url: str | None = None
    generation_brief: StoryGenerationBrief | None = None

class StoryUpdate(BaseModel):
    """Fields that can be updated in an existing story."""

    model_config = ConfigDict(str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=200)
    genre: str | None = Field(default=None, min_length=1, max_length=50)
    theme: str | None = Field(default=None, min_length=1, max_length=100)
    tone: str | None = Field(default=None, min_length=1, max_length=50)
    season: str | None = Field(default=None, min_length=1, max_length=30)
    length: StoryLength | None = None
    story_language: StoryLanguage | None = None
    cover_image_url: str | None = None
    status: StoryStatus | None = None


class StoryRead(BaseModel):
    """Story response returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    title: str
    genre: str
    theme: str
    tone: str
    season: str
    length: StoryLength
    story_language: StoryLanguage = "English"
    cover_image_url: str | None = None

    status: StoryStatus
    created_at: datetime
