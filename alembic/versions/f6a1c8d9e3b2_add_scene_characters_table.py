"""add scene_characters association table

Revision ID: f6a1c8d9e3b2
Revises: e5f9b2c1d4a7
Create Date: 2026-12-11 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "f6a1c8d9e3b2"
down_revision: Union[str, Sequence[str], None] = "e5f9b2c1d4a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create scene_characters table for explicit scene-to-character presence."""
    op.create_table(
        "scene_characters",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("story_id", sa.BigInteger(), nullable=False),
        sa.Column("scene_id", sa.BigInteger(), nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "presence",
            sa.String(length=20),
            server_default=sa.text("'present'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "presence IN ('required', 'present', 'absent', 'may_be_present')",
            name="ck_scene_characters_presence",
        ),
        sa.ForeignKeyConstraint(
            ["story_id"],
            ["stories.id"],
            ondelete="CASCADE",
            name="fk_scene_characters_story_id_stories",
        ),
        sa.ForeignKeyConstraint(
            ["scene_id", "story_id"],
            ["scenes.id", "scenes.story_id"],
            ondelete="CASCADE",
            name="fk_scene_characters_scene_story",
        ),
        sa.ForeignKeyConstraint(
            ["character_id", "story_id"],
            ["characters.id", "characters.story_id"],
            ondelete="CASCADE",
            name="fk_scene_characters_character_story",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "scene_id",
            "character_id",
            name="uq_scene_characters_scene_id_character_id",
        ),
    )
    op.create_index(
        "ix_scene_characters_story_id",
        "scene_characters",
        ["story_id"],
        unique=False,
    )
    op.create_index(
        "ix_scene_characters_scene_id",
        "scene_characters",
        ["scene_id"],
        unique=False,
    )
    op.create_index(
        "ix_scene_characters_character_id",
        "scene_characters",
        ["character_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop scene_characters table and its indexes."""
    op.drop_index("ix_scene_characters_character_id", table_name="scene_characters")
    op.drop_index("ix_scene_characters_scene_id", table_name="scene_characters")
    op.drop_index("ix_scene_characters_story_id", table_name="scene_characters")
    op.drop_table("scene_characters")
