import logging
import os
import uuid
from pathlib import Path

import aiofiles
import httpx
from fastapi import UploadFile

logger = logging.getLogger(__name__)

UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "./uploads"))
OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "./outputs"))


def ensure_dirs():
    UPLOAD_DIR.mkdir(exist_ok=True, parents=True)
    OUTPUT_DIR.mkdir(exist_ok=True, parents=True)


def generate_job_id() -> str:
    return str(uuid.uuid4())


async def save_upload_file(file: UploadFile, job_id: str) -> Path:
    ensure_dirs()
    suffix = Path(file.filename).suffix if file.filename else ".mp4"
    if not suffix:
        suffix = ".mp4"
    file_path = UPLOAD_DIR / f"{job_id}_video{suffix}"

    total = 0
    async with aiofiles.open(file_path, "wb") as f:
        while True:
            chunk = await file.read(1024 * 1024)  # 1 MB chunks
            if not chunk:
                break
            total += len(chunk)
            await f.write(chunk)

    logger.info(
        "Saved upload for job %s: %s (%.1f MB)", job_id[:8], file_path.name, total / 1024 / 1024
    )
    return file_path


async def download_video_from_url(url: str, job_id: str) -> Path:
    ensure_dirs()
    file_path = UPLOAD_DIR / f"{job_id}_video.mp4"

    total = 0
    async with httpx.AsyncClient(timeout=300.0) as client:
        async with client.stream("GET", url, follow_redirects=True) as response:
            response.raise_for_status()
            async with aiofiles.open(file_path, "wb") as f:
                async for chunk in response.aiter_bytes(chunk_size=1024 * 1024):
                    total += len(chunk)
                    await f.write(chunk)

    logger.info(
        "Downloaded video for job %s: %.1f MB", job_id[:8], total / 1024 / 1024
    )
    return file_path
