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


def test_uploaded_image_persists_inside_configured_storage_dir(tmp_path: Path) -> None:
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
