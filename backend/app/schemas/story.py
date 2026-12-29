from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


StoryLength = Literal["short", "medium", "long"]
StoryStatus = Literal["active", "completed", "abandoned"]
StoryLanguage = Literal["English", "Japanese", "Hindi", "French"]
SuspenseLevel = Literal["low", "medium", "high"]


class MysteryTruthPlan(BaseModel):
    """Consistent underlying truth for mystery and secret-driven stories."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    central_question: str = Field(min_length=1, max_length=400)
    actual_truth: str = Field(min_length=1, max_length=500)
    underlying_cause: str = Field(min_length=1, max_length=400)
    responsible_character_or_force: str = Field(min_length=1, max_length=200)
    motive: str = Field(min_length=1, max_length=400)
    important_clues: list[str] = Field(default_factory=list)
    clue_revelations: list[str] = Field(default_factory=list)
    final_revelation: str = Field(min_length=1, max_length=500)
    resolution_consequences: str = Field(min_length=1, max_length=400)


class StoryNarrativePlan(BaseModel):
    """Persistent internal story outline guiding plot, characters, climax, and endings."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    central_concept: str = Field(min_length=1, max_length=400)
    main_conflict: str = Field(min_length=1, max_length=400)
    protagonist_objective: str = Field(min_length=1, max_length=300)
    character_motivations: list[str] = Field(default_factory=list)
    important_relationships: str = Field(default="", max_length=300)
    major_developments: list[str] = Field(default_factory=list)
    important_discoveries: list[str] = Field(default_factory=list)
    climax_goal: str = Field(min_length=1, max_length=400)
    resolution_goal: str = Field(min_length=1, max_length=400)
    character_fates: str = Field(default="", max_length=400)
    mystery_truth: MysteryTruthPlan | None = None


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
    narrative_plan: StoryNarrativePlan | None = None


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


class StoryInitializeRequest(BaseModel):
    """Optional hints for initializing a newly created story's branching graph."""

    model_config = ConfigDict(str_strip_whitespace=True)

    setting_id: str | None = Field(default=None, max_length=80)


class StoryInitializeResponse(BaseModel):
    """Summary of initialized story graph entities."""

    story_id: int
    first_scene_id: int
    scenes_created: int
    choices_created: int
    characters_created: int
    endings_created: int
