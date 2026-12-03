"""Cloudinary helper for product images.

Flows (senior requirement):
  1) Multipart files → Cloudinary → CDN URL in `product_images`.
  2) CSV sheet image URLs (Drive/public) → download → Cloudinary → CDN URL in DB.
  Never store the original Drive/external URL as the long-term image link.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from io import BytesIO
from urllib.parse import parse_qs, urlparse

import cloudinary
import cloudinary.uploader
import httpx
from fastapi import HTTPException, UploadFile, status

from app.core.config import settings

logger = logging.getLogger(__name__)

# Production-minded limits for upload requests.
ALLOWED_CONTENT_TYPES = frozenset(
    {
        "image/jpeg",
        "image/jpg",
        "image/png",
        "image/webp",
    }
)
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB per file
MAX_IMAGES_PER_REQUEST = 10
UPLOAD_FOLDER = "inventory_works/products"
DOWNLOAD_TIMEOUT_SECONDS = 30.0

_JPEG_MAGIC = b"\xff\xd8\xff"
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_WEBP_RIFF = b"RIFF"
_WEBP_WEBP = b"WEBP"

_DRIVE_FILE_ID_RE = re.compile(r"/file/d/([a-zA-Z0-9_-]+)")
_DRIVE_OPEN_ID_RE = re.compile(r"[?&]id=([a-zA-Z0-9_-]+)")


@dataclass(frozen=True)
class UploadedImage:
    """Result of one successful Cloudinary upload."""

    url: str  # secure CDN URL stored in DB
    public_id: str  # used later for best-effort cloud delete


def _configure_cloudinary() -> None:
    """Apply env credentials before any Cloudinary SDK call."""
    if not settings.cloudinary_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Image upload is not configured "
                "(CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY, CLOUDINARY_API_SECRET)."
            ),
        )
    cloudinary.config(
        cloud_name=(settings.cloudinary_cloud_name or "").strip(),
        api_key=(settings.cloudinary_api_key or "").strip(),
        api_secret=(settings.cloudinary_api_secret or "").strip(),
        secure=True,
    )


def _validate_upload_file(file: UploadFile, *, index: int) -> None:
    content_type = (file.content_type or "").strip().lower()
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Image {index + 1}: unsupported type '{content_type or 'unknown'}'. "
                "Allowed: jpeg, png, webp."
            ),
        )


def validate_image_files(files: list[UploadFile]) -> None:
    """Reject empty lists, oversized batches, and wrong MIME types early."""
    if not files:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="At least one image file is required.",
        )
    if len(files) > MAX_IMAGES_PER_REQUEST:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"At most {MAX_IMAGES_PER_REQUEST} images are allowed per request.",
        )
    for index, file in enumerate(files):
        _validate_upload_file(file, index=index)


def _detect_image_content_type(raw: bytes) -> str | None:
    if raw.startswith(_JPEG_MAGIC):
        return "image/jpeg"
    if raw.startswith(_PNG_MAGIC):
        return "image/png"
    if len(raw) >= 12 and raw.startswith(_WEBP_RIFF) and raw[8:12] == _WEBP_WEBP:
        return "image/webp"
    return None


def normalize_image_source_url(url: str) -> str:
    """Turn Drive share/view links into a direct download URL; leave others as-is."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Image URL is required.",
        )
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Image URL must start with http:// or https://.",
        )

    host = (parsed.netloc or "").lower()
    if "drive.google.com" not in host and "docs.google.com" not in host:
        return cleaned

    file_id: str | None = None
    match = _DRIVE_FILE_ID_RE.search(parsed.path or "")
    if match:
        file_id = match.group(1)
    if not file_id:
        query_id = parse_qs(parsed.query or "").get("id")
        if query_id and query_id[0]:
            file_id = query_id[0]
    if not file_id:
        open_match = _DRIVE_OPEN_ID_RE.search(cleaned)
        if open_match:
            file_id = open_match.group(1)

    if not file_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Could not read a Google Drive file id from the image URL. "
                "Use a share link like https://drive.google.com/file/d/<ID>/view"
            ),
        )
    return f"https://drive.google.com/uc?export=download&id={file_id}"


def upload_image_bytes(raw: bytes, *, index: int = 0) -> UploadedImage:
    """Upload raw image bytes to Cloudinary after size/type checks."""
    _configure_cloudinary()
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Image {index + 1}: file is empty.",
        )
    if len(raw) > MAX_IMAGE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Image {index + 1}: exceeds maximum size of 5 MB.",
        )
    detected = _detect_image_content_type(raw)
    if detected is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Image {index + 1}: file is not a valid jpeg/png/webp image "
                "(HTML or non-image responses are rejected)."
            ),
        )

    try:
        result = cloudinary.uploader.upload(
            BytesIO(raw),
            folder=UPLOAD_FOLDER,
            resource_type="image",
        )
    except Exception as exc:  # noqa: BLE001 — surface as API error
        logger.exception("Cloudinary upload failed for image %s", index + 1)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Failed to upload image {index + 1} to Cloudinary.",
        ) from exc

    url = (result.get("secure_url") or result.get("url") or "").strip()
    public_id = (result.get("public_id") or "").strip()
    if not url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Cloudinary did not return a URL for image {index + 1}.",
        )
    return UploadedImage(url=url, public_id=public_id)


def upload_image_file(file: UploadFile, *, index: int = 0) -> UploadedImage:
    """Read one file from the request, validate MIME, upload, return URL + public_id."""
    _validate_upload_file(file, index=index)
    raw = file.file.read()
    return upload_image_bytes(raw, index=index)


def upload_image_files(files: list[UploadFile]) -> list[UploadedImage]:
    """Upload many files. If a later file fails, delete earlier uploads (best-effort)."""
    validate_image_files(files)
    uploaded: list[UploadedImage] = []
    try:
        for index, file in enumerate(files):
            uploaded.append(upload_image_file(file, index=index))
    except Exception:
        for item in uploaded:
            destroy_by_public_id(item.public_id)
        raise
    return uploaded


def download_image_bytes(url: str, *, index: int = 0) -> bytes:
    """Download remote image bytes (after Drive URL normalize)."""
    source = normalize_image_source_url(url)
    try:
        with httpx.Client(
            timeout=DOWNLOAD_TIMEOUT_SECONDS,
            follow_redirects=True,
        ) as client:
            with client.stream("GET", source) as response:
                if response.status_code >= 400:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=(
                            f"Image {index + 1}: download failed "
                            f"(HTTP {response.status_code}). "
                            "If this is Google Drive, share as Anyone with the link."
                        ),
                    )
                header_type = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
                if header_type.startswith("text/html"):
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=(
                            f"Image {index + 1}: URL returned HTML instead of an image. "
                            "Drive files must be public (Anyone with the link)."
                        ),
                    )
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes():
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_IMAGE_BYTES:
                        raise HTTPException(
                            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail=f"Image {index + 1}: exceeds maximum size of 5 MB.",
                        )
                    chunks.append(chunk)
                raw = b"".join(chunks)
    except HTTPException:
        raise
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Image {index + 1}: download timed out.",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Image {index + 1}: could not download image URL.",
        ) from exc

    if not raw:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Image {index + 1}: downloaded file is empty.",
        )
    if _detect_image_content_type(raw) is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Image {index + 1}: downloaded content is not jpeg/png/webp. "
                "Drive virus-scan or login pages are not allowed."
            ),
        )
    return raw


def upload_image_from_url(url: str, *, index: int = 0) -> UploadedImage:
    """Download a remote/Drive image URL and re-host it on Cloudinary."""
    raw = download_image_bytes(url, index=index)
    return upload_image_bytes(raw, index=index)


def destroy_by_public_id(public_id: str) -> None:
    """Best-effort delete from Cloudinary (ignore failures — DB is source of truth)."""
    if not public_id or not settings.cloudinary_configured:
        return
    try:
        _configure_cloudinary()
        cloudinary.uploader.destroy(public_id, resource_type="image")
    except Exception:  # noqa: BLE001
        logger.warning("Cloudinary destroy failed for public_id=%s", public_id, exc_info=True)


def public_id_from_url(image_url: str) -> str | None:
    """Best-effort extract public_id from a Cloudinary delivery URL (for delete)."""
    marker = "/upload/"
    if marker not in image_url:
        return None
    try:
        after = image_url.split(marker, 1)[1]
        # Strip version segment like v123456/
        parts = after.split("/")
        if parts and parts[0].startswith("v") and parts[0][1:].isdigit():
            parts = parts[1:]
        path = "/".join(parts)
        if "." in path:
            path = path.rsplit(".", 1)[0]
        return path or None
    except Exception:  # noqa: BLE001
        return None
