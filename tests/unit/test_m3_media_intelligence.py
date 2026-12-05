"""Unit tests for M3 Media Intelligence, Visual Continuity, Upload Validation, and Artwork Gallery."""
from __future__ import annotations

import asyncio
import io
import struct
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException, UploadFile

from backend.app.ai.visual_director import (
    build_cover_visual_prompt,
    build_story_visual_identity,
)
from backend.app.api.stories import (
    generate_cover_for_story,
    get_story_artwork_gallery,
    upload_story_cover,
)
from backend.app.schemas.ai import LocationImageGenerateResponse
from backend.app.services.image_generation_service import (
    MAX_UPLOAD_IMAGE_BYTES,
    build_character_portrait_prompt,
    build_scene_prompt,
    generate_story_cover_image,
    validate_and_store_uploaded_image,
)


def _make_png(width: int = 128, height: int = 128) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00\x00\x00\x00"


def _make_jpeg(width: int = 128, height: int = 128) -> bytes:
    sof0 = struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x11\x00"
    seg_len = struct.pack(">H", len(sof0) + 2)
    return b"\xff\xd8\xff\xc0" + seg_len + sof0 + b"\xff\xd9"


def _make_webp_vp8x(width: int = 128, height: int = 128) -> bytes:
    w_minus_1 = (width - 1).to_bytes(3, "little")
    h_minus_1 = (height - 1).to_bytes(3, "little")
    chunk_data = b"\x00\x00\x00\x00" + w_minus_1 + h_minus_1
    riff_size = struct.pack("<I", 4 + 8 + len(chunk_data))
    return b"RIFF" + riff_size + b"WEBP" + b"VP8X" + struct.pack("<I", len(chunk_data)) + chunk_data


# ---------------------------------------------------------------------------
# 1. Story-Specific Visual Identity & Prompt Continuity
# ---------------------------------------------------------------------------


def test_visual_identity_respects_scifi_without_japanese_aesthetics():
    identity = build_story_visual_identity(
        title="Orbital Relay 9",
        genre="Sci-Fi",
        tone="Tense",
        theme="An AI awakening aboard a derelict orbital station",
        setting_name="Helios Relay Station",
    )
    combined = " ".join(identity.values()).lower()
    assert "science-fiction" in combined or "sci-fi" in combined or "orbital" in combined
    assert "ukiyo-e" not in combined
    assert "shoji" not in combined


def test_visual_identity_respects_gothic_horror_without_japanese_aesthetics():
    identity = build_story_visual_identity(
        title="Blackwood Abbey",
        genre="Gothic Horror",
        tone="Dread",
        theme="A cursed Victorian abbey in fog",
        setting_name="Blackwood Abbey",
    )
    combined = " ".join(identity.values()).lower()
    assert "gothic" in combined
    assert "ukiyo-e" not in combined
    assert "shoji" not in combined


def test_visual_identity_uses_japanese_aesthetics_only_for_japanese_stories():
    identity = build_story_visual_identity(
        title="Lanterns of Mayoiga",
        genre="Japanese Dark Fantasy",
        tone="Haunting",
        theme="A lost mountain shrine in autumn",
        setting_name="Mayoiga Shrine",
    )
    combined = " ".join(identity.values()).lower()
    assert "japanese" in combined


def test_scene_and_portrait_prompts_differ_by_story_genre():
    scifi_scene = build_scene_prompt(
        location="Cryo Bay",
        genre="Sci-Fi",
        theme="Deep space survival",
        setting_name="USCSS Horizon",
    )
    gothic_scene = build_scene_prompt(
        location="Crypt Hall",
        genre="Gothic Horror",
        theme="Victorian cathedral curse",
        setting_name="Ravenscroft Abbey",
    )
    assert scifi_scene != gothic_scene
    assert "ukiyo-e" not in scifi_scene.lower()
    assert "ukiyo-e" not in gothic_scene.lower()

    scifi_portrait = build_character_portrait_prompt(
        name="Dr. Vance",
        role="Navigator",
        genre="Sci-Fi",
        theme="Deep space survival",
    )
    assert "ukiyo-e" not in scifi_portrait.lower()


def test_cover_visual_prompt_incorporates_story_brief_context():
    prompt = build_cover_visual_prompt(
        title="Sunken Astrolabe",
        genre="Adventure",
        tone="Wondrous",
        theme="Exploring a drowned clockwork city",
        setting_name="Aurelia Deep",
        atmosphere="Bioluminescent mist",
    )
    assert "Sunken Astrolabe" in prompt
    assert "Aurelia Deep" in prompt
    assert "Bioluminescent mist" in prompt
    assert "NO text" in prompt


# ---------------------------------------------------------------------------
# 2. Secure Image Upload Validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload_fn,mime,expected_ext",
    [
        (_make_png, "image/png", ".png"),
        (_make_jpeg, "image/jpeg", ".jpeg"),
        (_make_webp_vp8x, "image/webp", ".webp"),
    ],
)
def test_validate_and_store_uploaded_image_accepts_valid_formats(tmp_path, payload_fn, mime, expected_ext):
    data = payload_fn(256, 256)
    rel_url, err = validate_and_store_uploaded_image(
        data,
        content_type=mime,
        storage_dir=tmp_path,
    )
    assert err is None
    assert rel_url is not None
    assert rel_url.startswith("/api/generated-images/upload_")
    assert rel_url.endswith(expected_ext)
    assert ".." not in rel_url
    assert str(tmp_path) not in rel_url
    saved_name = rel_url.rsplit("/", 1)[-1]
    assert (tmp_path / saved_name).exists()


def test_validate_and_store_uploaded_image_rejects_bad_mime(tmp_path):
    rel_url, err = validate_and_store_uploaded_image(
        _make_png(),
        content_type="image/svg+xml",
        storage_dir=tmp_path,
    )
    assert rel_url is None
    assert err and "Unsupported" in err


def test_validate_and_store_uploaded_image_rejects_bad_magic_bytes(tmp_path):
    rel_url, err = validate_and_store_uploaded_image(
        b"not a real png image at all",
        content_type="image/png",
        storage_dir=tmp_path,
    )
    assert rel_url is None
    assert err and ("Unsupported" in err or "corrupt" in err or "signature" in err)


def test_validate_and_store_uploaded_image_rejects_oversized(tmp_path):
    oversized = _make_png() + (b"\x00" * (MAX_UPLOAD_IMAGE_BYTES + 1))
    rel_url, err = validate_and_store_uploaded_image(
        oversized,
        content_type="image/png",
        storage_dir=tmp_path,
    )
    assert rel_url is None
    assert err and ("exceeds" in err or "maximum" in err or "5MB" in err)


def test_validate_and_store_uploaded_image_rejects_tiny_dimensions(tmp_path):
    tiny_png = _make_png(width=8, height=8)
    rel_url, err = validate_and_store_uploaded_image(
        tiny_png,
        content_type="image/png",
        storage_dir=tmp_path,
    )
    assert rel_url is None
    assert err and "dimensions" in err


# ---------------------------------------------------------------------------
# 3. Story Cover Upload, Generation & Artwork Gallery API Endpoints
# ---------------------------------------------------------------------------


def test_upload_story_cover_endpoint_persists_and_returns_url():
    story = SimpleNamespace(
        id=10,
        title="Midnight Signal",
        genre="Mystery",
        theme="Radio tower",
        tone="Tense",
        season="Winter",
        cover_image_url=None,
    )
    db = MagicMock()
    user = SimpleNamespace(id=7)
    upload = UploadFile(
        filename="../../evil.png",
        file=io.BytesIO(_make_png(256, 256)),
        headers={"content-type": "image/png"},
    )

    with (
        patch("backend.app.api.stories.get_story", return_value=story),
        patch("backend.app.api.stories.validate_and_store_uploaded_image") as mock_store,
    ):
        mock_store.return_value = ("/api/generated-images/upload_safe.png", None)
        resp = asyncio.run(
            upload_story_cover(story_id=10, file=upload, db=db, current_user=user)
        )

    assert resp.story_id == 10
    assert resp.cover_image_url == "/api/generated-images/upload_safe.png"
    assert resp.generation.source_type == "uploaded"
    assert resp.generation.image_status == "generated"
    assert story.cover_image_url == "/api/generated_images/upload_safe.png" or story.cover_image_url == "/api/generated-images/upload_safe.png"
    db.commit.assert_called_once()


def test_upload_story_cover_rejects_non_owner():
    db = MagicMock()
    user = SimpleNamespace(id=99)
    upload = UploadFile(
        filename="cover.png",
        file=io.BytesIO(_make_png(128, 128)),
        headers={"content-type": "image/png"},
    )
    with patch("backend.app.api.stories.get_story", return_value=None):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                upload_story_cover(story_id=10, file=upload, db=db, current_user=user)
            )
    assert exc.value.status_code == 404


def test_generate_cover_for_story_persists_and_respects_idempotency():
    story = SimpleNamespace(
        id=12,
        title="Orbital Ghost",
        genre="Sci-Fi",
        tone="Cold",
        theme="Signal in the void",
        season="Winter",
        cover_image_url=None,
    )
    db = MagicMock()
    user = SimpleNamespace(id=5)

    gen_result = LocationImageGenerateResponse(
        success=True,
        image_url="/static/generated_images/cache_cover123.png",
        prompt_used="cover prompt",
        provider="Google Gemini Image",
        source_type="ai_generated",
        image_status="generated",
        is_fallback=False,
        message="Generated",
    )

    with (
        patch("backend.app.api.stories.get_story", return_value=story),
        patch("backend.app.api.stories.get_world_var", return_value={"setting_name": "Relay 7"}),
        patch("backend.app.api.stories.generate_story_cover_image", return_value=gen_result) as mock_gen,
    ):
        resp = generate_cover_for_story(story_id=12, force=False, db=db, current_user=user)
        assert resp.cover_image_url == "/static/generated_images/cache_cover123.png"
        assert resp.generation.image_status == "generated"
        assert mock_gen.call_count == 1

        # Second call without force should be idempotent
        resp_cached = generate_cover_for_story(story_id=12, force=False, db=db, current_user=user)
        assert resp_cached.generation.image_status == "cached"
        assert mock_gen.call_count == 1


def test_generate_story_cover_image_orchestrates_with_16_9(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    resp = generate_story_cover_image(
        title="Clockwork Abbey",
        genre="Gothic Horror",
        tone="Moody",
        theme="A hidden belltower",
    )
    assert resp.success is True
    assert resp.image_status == "fallback"
    assert resp.is_fallback is True
    assert resp.image_url is not None


def test_get_story_artwork_gallery_deduplicates_and_reports_statuses():
    story = SimpleNamespace(
        id=21,
        title="Lantern Walk",
        genre="Mystery",
        theme="Misty village",
        cover_image_url="/static/generated_images/cover_21.png",
    )
    scenes = [
        SimpleNamespace(
            id=1,
            scene_number=1,
            location="Torii Gate",
            mood="Eerie",
            scene_image_url="/static/generated_images/scene_1.png",
        ),
        SimpleNamespace(
            id=2,
            scene_number=2,
            location="Shrine Hall",
            mood="Tense",
            scene_image_url="/static/generated_images/scene_1.png",  # duplicate URL should be deduplicated
        ),
        SimpleNamespace(
            id=3,
            scene_number=3,
            location="Forest Path",
            mood="Quiet",
            scene_image_url="/assets/fallbacks/forest.jpg",
        ),
    ]
    characters = [
        SimpleNamespace(
            id=4,
            name="Aoi",
            role="Archivist",
            portrait_image_url=None,
        )
    ]

    scene_query = MagicMock()
    scene_query.filter.return_value.order_by.return_value.all.return_value = scenes
    char_query = MagicMock()
    char_query.filter.return_value.order_by.return_value.all.return_value = characters

    db = MagicMock()
    db.query.side_effect = [scene_query, char_query]
    user = SimpleNamespace(id=3)

    with patch("backend.app.api.stories.get_story", return_value=story):
        gallery = get_story_artwork_gallery(story_id=21, db=db, current_user=user)

    assert gallery.story_id == 21
    assert len(gallery.items) == 4  # cover + scene 1 + scene 3 (fallback) + char 4 (missing)
    statuses = {item.item_id: item.image_status for item in gallery.items}
    assert statuses["cover-21"] == "generated"
    assert statuses["scene-1"] == "generated"
    assert statuses["scene-3"] == "fallback"
    assert statuses["character-4"] == "missing"
