from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Identity,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.database.base import Base


class SceneCharacter(Base):
    """Explicit association between a scene and a character's presence in that scene.

    Composite FKs ``(scene_id, story_id) -> scenes(id, story_id)`` and
    ``(character_id, story_id) -> characters(id, story_id)`` prevent cross-story
    links at the database level.
    """

    __tablename__ = "scene_characters"

    __table_args__ = (
        UniqueConstraint(
            "scene_id",
            "character_id",
            name="uq_scene_characters_scene_id_character_id",
        ),
        CheckConstraint(
            "presence IN ('required', 'present', 'absent', 'may_be_present')",
            name="ck_scene_characters_presence",
        ),
        ForeignKeyConstraint(
            ["story_id"],
            ["stories.id"],
            ondelete="CASCADE",
            name="fk_scene_characters_story_id_stories",
        ),
        ForeignKeyConstraint(
            ["scene_id", "story_id"],
            ["scenes.id", "scenes.story_id"],
            ondelete="CASCADE",
            name="fk_scene_characters_scene_story",
        ),
        ForeignKeyConstraint(
            ["character_id", "story_id"],
            ["characters.id", "characters.story_id"],
            ondelete="CASCADE",
            name="fk_scene_characters_character_story",
        ),
        Index("ix_scene_characters_story_id", "story_id"),
        Index("ix_scene_characters_scene_id", "scene_id"),
        Index("ix_scene_characters_character_id", "character_id"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )

    story_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    scene_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    character_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    presence: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="present",
        server_default=text("'present'"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
