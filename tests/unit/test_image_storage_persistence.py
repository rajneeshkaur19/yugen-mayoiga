import struct
import zlib
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.services.image_generation_service import validate_and_store_uploaded_image


def _minimal_png_bytes(width: int = 64, height: int = 64) -> bytes:
    def _chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw_scanlines = b"".join(b"\x00" + (b"\x10\x20\x30" * width) for _ in range(height))
    idat = zlib.compress(raw_scanlines)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def test_uploaded_image_persists_inside_configured_storage_dir(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("CLOUDINARY_CLOUD_NAME", raising=False)
    monkeypatch.delenv("CLOUDINARY_API_KEY", raising=False)
    monkeypatch.delenv("CLOUDINARY_API_SECRET", raising=False)
    storage_dir = tmp_path / "persistent-generated-images"
    png_bytes = _minimal_png_bytes()

    rel_url, err = validate_and_store_uploaded_image(
        png_bytes,
        content_type="image/png",
        storage_dir=storage_dir,
    )

    assert err is None
    assert rel_url is not None
    assert rel_url.startswith("/api/generated-images/upload_")

    filename = rel_url.rsplit("/", 1)[-1]
    stored_file = (storage_dir / filename).resolve()
    assert stored_file.exists()
    assert storage_dir.resolve() in stored_file.parents
    assert stored_file.read_bytes() == png_bytes


def test_missing_generated_image_returns_404_gracefully() -> None:
    client = TestClient(app)
    res = client.get("/generated-images/nonexistent_asset_12345.png")
    assert res.status_code == 404


def test_uploaded_image_uses_cloudinary_when_configured(monkeypatch, tmp_path: Path) -> None:
    import cloudinary.uploader

    monkeypatch.setenv("CLOUDINARY_CLOUD_NAME", "demo-cloud")
    monkeypatch.setenv("CLOUDINARY_API_KEY", "1234567890")
    monkeypatch.setenv("CLOUDINARY_API_SECRET", "super-secret-value")

    captured = {}

    def fake_upload(file_obj, **kwargs):
        captured["bytes"] = file_obj.read()
        captured["kwargs"] = kwargs
        return {"secure_url": "https://res.cloudinary.com/demo-cloud/image/upload/v1/yugen-mayoiga/upload_abc.png"}

    monkeypatch.setattr(cloudinary.uploader, "upload", fake_upload)

    png_bytes = _minimal_png_bytes()
    url, err = validate_and_store_uploaded_image(
        png_bytes,
        content_type="image/png",
        storage_dir=tmp_path / "unused",
    )

    assert err is None
    assert url == "https://res.cloudinary.com/demo-cloud/image/upload/v1/yugen-mayoiga/upload_abc.png"
    assert captured["bytes"] == png_bytes
    assert captured["kwargs"]["folder"] == "yugen-mayoiga"
    assert captured["kwargs"]["format"] == "png"


def test_uploaded_image_cloudinary_failure_scrubs_secrets_and_does_not_succeed(monkeypatch, tmp_path: Path) -> None:
    import cloudinary.uploader

    monkeypatch.setenv("CLOUDINARY_CLOUD_NAME", "demo-cloud")
    monkeypatch.setenv("CLOUDINARY_API_KEY", "1234567890")
    monkeypatch.setenv("CLOUDINARY_API_SECRET", "super-secret-value")

    def failing_upload(file_obj, **kwargs):
        raise RuntimeError("Upload rejected for secret super-secret-value")

    monkeypatch.setattr(cloudinary.uploader, "upload", failing_upload)

    url, err = validate_and_store_uploaded_image(
        _minimal_png_bytes(),
        content_type="image/png",
        storage_dir=tmp_path / "unused",
    )

    assert url is None
    assert err is not None
    assert "super-secret-value" not in err
    assert "[REDACTED_CLOUDINARY_CRED]" in err


def test_generated_image_persists_to_cloudinary_and_uses_remote_cache(monkeypatch, tmp_path: Path) -> None:
    import cloudinary.api
    import cloudinary.uploader
    from backend.app.services import image_generation_service as svc

    monkeypatch.setenv("CLOUDINARY_CLOUD_NAME", "demo-cloud")
    monkeypatch.setenv("CLOUDINARY_API_KEY", "1234567890")
    monkeypatch.setenv("CLOUDINARY_API_SECRET", "super-secret-value")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyDummyTestKey12345678901234567890")
    monkeypatch.setattr(svc, "IMAGE_STORAGE_DIR", tmp_path / "empty-local")

    png_bytes = _minimal_png_bytes()
    monkeypatch.setattr(svc, "_generate_with_gemini", lambda **kwargs: (png_bytes, "png", None))
    monkeypatch.setattr(
        cloudinary.api,
        "resource",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("Not found")),
    )
    monkeypatch.setattr(
        cloudinary.uploader,
        "upload",
        lambda *args, **kwargs: {
            "secure_url": f"https://res.cloudinary.com/demo-cloud/image/upload/v1/yugen-mayoiga/{kwargs['public_id']}.png"
        },
    )

    resp = svc.generate_scene_image(location="Misty Shrine", genre="Mystery")
    assert resp.success is True
    assert resp.is_fallback is False
    assert resp.image_status == "generated"
    assert resp.image_url is not None
    assert resp.image_url.startswith("https://res.cloudinary.com/demo-cloud/")

    # Subsequent call with remote cache hit should return cached HTTPS URL without regenerating
    monkeypatch.setattr(
        cloudinary.api,
        "resource",
        lambda public_id, **kwargs: {
            "secure_url": f"https://res.cloudinary.com/demo-cloud/image/upload/v1/{public_id}.png"
        },
    )
    cached_resp = svc.generate_scene_image(location="Misty Shrine", genre="Mystery")
    assert cached_resp.image_status == "cached"
    assert cached_resp.is_fallback is False
    assert cached_resp.image_url.startswith("https://res.cloudinary.com/demo-cloud/")


def test_generated_image_cloudinary_upload_failure_falls_back_safely(monkeypatch, tmp_path: Path) -> None:
    import cloudinary.api
    import cloudinary.uploader
    from backend.app.services import image_generation_service as svc

    monkeypatch.setenv("CLOUDINARY_CLOUD_NAME", "demo-cloud")
    monkeypatch.setenv("CLOUDINARY_API_KEY", "1234567890")
    monkeypatch.setenv("CLOUDINARY_API_SECRET", "super-secret-value")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyDummyTestKey12345678901234567890")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(svc, "IMAGE_STORAGE_DIR", tmp_path / "empty-local")

    monkeypatch.setattr(svc, "_generate_with_gemini", lambda **kwargs: (_minimal_png_bytes(), "png", None))
    monkeypatch.setattr(
        cloudinary.api,
        "resource",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("Not found")),
    )
    monkeypatch.setattr(
        cloudinary.uploader,
        "upload",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("Network down for super-secret-value")),
    )

    resp = svc.generate_scene_image(location="Misty Shrine", genre="Mystery")
    assert resp.is_fallback is True
    assert resp.image_status == "fallback"
    assert resp.image_url.startswith("/assets/")
    assert "super-secret-value" not in resp.message
