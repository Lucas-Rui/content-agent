import asyncio
import json
import logging
import os
import shutil
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Dict, Optional

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from models.schemas import JobResult, JobStatus
from services.clip_selector import select_best_clips
from services.content_generator import generate_content_metadata
from services.video_processor import add_text_overlays, cut_and_stitch_clips
from services.whisper_service import correct_with_transcript, enrich_segments, transcribe_video
from utils.file_handler import (
    OUTPUT_DIR,
    UPLOAD_DIR,
    download_video_from_url,
    generate_job_id,
    save_upload_file,
)
from utils.job_store import delete_old_job_records, load_all_jobs, save_job

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

# Fail fast with a clear message if FFmpeg is missing
for _tool in ("ffmpeg", "ffprobe"):
    if not shutil.which(_tool):
        print(
            f"\n[ERROR] '{_tool}' was not found in PATH.\n"
            "Install FFmpeg and make sure it is on your system PATH:\n"
            "  Windows : winget install Gyan.FFmpeg\n"
            "  macOS   : brew install ffmpeg\n"
            "  Linux   : sudo apt install ffmpeg\n"
            "Then restart the server.\n",
            file=sys.stderr,
        )
        sys.exit(1)

# CORS: lock down to explicit origins in production via the ALLOWED_ORIGINS env var.
# Default covers the Vite dev server and a plain http-server on 3000.
_origins_env = os.getenv("ALLOWED_ORIGINS", "http://localhost:5173,http://localhost:3000")
ALLOWED_ORIGINS = [o.strip() for o in _origins_env.split(",") if o.strip()]

# How long (hours) to keep output files and job records before cleanup.
OUTPUT_TTL_H = int(os.getenv("OUTPUT_TTL_HOURS", "48"))

# Ensure directories exist before StaticFiles is mounted.
OUTPUT_DIR.mkdir(exist_ok=True, parents=True)
UPLOAD_DIR.mkdir(exist_ok=True, parents=True)

# In-memory job store — hydrated from SQLite on startup so jobs survive restarts.
jobs: Dict[str, JobResult] = {}


# ---------------------------------------------------------------------------
# Startup / shutdown / periodic cleanup
# ---------------------------------------------------------------------------

def _cleanup_old_files() -> None:
    cutoff = time.time() - OUTPUT_TTL_H * 3600
    for directory in (OUTPUT_DIR, UPLOAD_DIR):
        if not directory.exists():
            continue
        for f in directory.iterdir():
            try:
                if f.is_file() and f.stat().st_mtime < cutoff:
                    f.unlink()
                    logger.info("Cleanup: deleted %s", f.name)
            except Exception as exc:
                logger.warning("Cleanup: could not delete %s: %s", f.name, exc)
    deleted = delete_old_job_records(OUTPUT_TTL_H * 3600)
    if deleted:
        logger.info("Cleanup: removed %d stale SQLite job records", deleted)


async def _cleanup_loop() -> None:
    while True:
        await asyncio.sleep(3600)  # run every hour
        try:
            await asyncio.get_running_loop().run_in_executor(None, _cleanup_old_files)
        except Exception as exc:
            logger.warning("Cleanup loop error: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    jobs.update(load_all_jobs())
    logger.info("Loaded %d persisted jobs from SQLite", len(jobs))
    asyncio.create_task(_cleanup_loop())
    yield
    logger.info("Server shutting down.")


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(title="ProMazo Content Agent API", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/outputs", StaticFiles(directory=str(OUTPUT_DIR)), name="outputs")


# ---------------------------------------------------------------------------
# Job helpers
# ---------------------------------------------------------------------------

def _update_job(job_id: str, **kwargs) -> None:
    if job_id in jobs:
        for key, value in kwargs.items():
            setattr(jobs[job_id], key, value)
        save_job(jobs[job_id])


async def _run_in_executor(func, *args):
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, func, *args)


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

async def process_video_job(
    job_id: str,
    video_path: Path,
    transcript_content: Optional[str],
    transcript_cache_path: Optional[Path] = None,
) -> None:
    t0 = time.monotonic()
    logger.info("[%s] Job started — video: %s", job_id[:8], video_path.name)

    try:
        transcript_cache = transcript_cache_path or (OUTPUT_DIR / f"{job_id}_transcript.json")

        raw_segments = None
        if transcript_cache.exists():
            cached = json.loads(transcript_cache.read_text(encoding="utf-8"))
            if isinstance(cached, list):
                segments = cached
            else:
                segments = cached.get("enriched", [])
                raw_segments = cached.get("raw")
            _update_job(
                job_id,
                status=JobStatus.TRANSCRIBING,
                progress=30,
                message="Loaded transcript from cache.",
            )
            logger.info("[%s] Transcript loaded from cache (%d segments)", job_id[:8], len(segments))
        else:
            _update_job(
                job_id,
                status=JobStatus.TRANSCRIBING,
                progress=10,
                message="Transcribing audio with Whisper...",
            )
            t_w = time.monotonic()
            raw_segments = await _run_in_executor(transcribe_video, video_path)
            logger.info(
                "[%s] Whisper done in %.1fs — %d raw segments",
                job_id[:8], time.monotonic() - t_w, len(raw_segments),
            )

            _update_job(job_id, progress=20, message="Building meaningful context from transcript...")
            segments = await _run_in_executor(enrich_segments, raw_segments)
            logger.info("[%s] Enrichment done — %d sentences", job_id[:8], len(segments))

            transcript_cache.write_text(
                json.dumps(
                    {"enriched": segments, "raw": raw_segments},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            (OUTPUT_DIR / f"{job_id}_whisper_raw.json").write_text(
                json.dumps(raw_segments, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            (OUTPUT_DIR / f"{job_id}_whisper_enriched.json").write_text(
                json.dumps(segments, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            logger.info(
                "[%s] Transcript saved — raw: %d segments, enriched: %d sentences",
                job_id[:8], len(raw_segments), len(segments),
            )

        if transcript_content:
            _update_job(job_id, progress=28, message="Aligning provided transcript with audio timing...")
            segments = await _run_in_executor(
                correct_with_transcript, segments, transcript_content
            )

        _update_job(
            job_id,
            status=JobStatus.ANALYZING,
            progress=30,
            message="Extracting most important sentences...",
        )
        t_s = time.monotonic()
        clip_data = await _run_in_executor(
            select_best_clips, segments, transcript_content, raw_segments
        )
        logger.info("[%s] Clip selection done in %.1fs", job_id[:8], time.monotonic() - t_s)

        selected_segments = clip_data["selected_segments"]
        key_quotes = clip_data.get("key_quotes", [])

        if not key_quotes:
            raise ValueError("No key quotes returned from clip selection.")

        key_quote_texts = [q["text"] if isinstance(q, dict) else q for q in key_quotes]

        _parts: list = []
        _chars = 0
        for _s in segments:
            _parts.append(_s["text"])
            _chars += len(_s["text"]) + 1
            if _chars >= 600:
                break
        transcript_excerpt = " ".join(_parts)

        # Fire content generation concurrently with video processing.
        content_task = asyncio.create_task(
            _run_in_executor(generate_content_metadata, key_quote_texts, transcript_excerpt)
        )

        _update_job(
            job_id,
            status=JobStatus.PROCESSING,
            progress=55,
            message="Cutting clips and stitching...",
        )
        t_v = time.monotonic()
        stitched_path, effective_segments = await _run_in_executor(
            cut_and_stitch_clips, video_path, selected_segments, OUTPUT_DIR, job_id
        )
        logger.info("[%s] Cut & stitch done in %.1fs", job_id[:8], time.monotonic() - t_v)

        _update_job(job_id, progress=75, message="Adding sentence overlays...")
        final_path = await _run_in_executor(
            add_text_overlays, stitched_path, key_quotes, effective_segments, OUTPUT_DIR, job_id
        )
        logger.info("[%s] Overlays applied", job_id[:8])

        # Video is done; surface the GENERATING status while we await metadata.
        _update_job(
            job_id,
            status=JobStatus.GENERATING,
            progress=92,
            message="Writing title, caption, and hashtags...",
        )
        metadata = await content_task

        _update_job(
            job_id,
            status=JobStatus.COMPLETED,
            progress=100,
            message="Your clip is ready!",
            video_url=f"/outputs/{final_path.name}",
            title=metadata.get("title"),
            caption=metadata.get("caption"),
            hashtags=metadata.get("hashtags", []),
            key_quotes=key_quote_texts,
        )
        logger.info("[%s] Job completed in %.1fs total", job_id[:8], time.monotonic() - t0)

    except Exception as exc:
        error_msg = str(exc)
        if "insufficient_quota" in error_msg or "429" in error_msg:
            error_msg = (
                "OpenAI quota exceeded. Add billing credits at "
                "https://platform.openai.com/settings/billing and retry."
            )
        elif "invalid_api_key" in error_msg or "401" in error_msg:
            error_msg = "Invalid OpenAI API key. Check the OPENAI_API_KEY in your .env file."
        elif "Connection error" in error_msg or "connection" in error_msg.lower():
            error_msg = (
                "Cannot reach the OpenAI API. Check your internet connection and that "
                "api.openai.com is not blocked by a firewall or proxy. "
                f"(Original: {str(exc)[:120]})"
            )
        logger.error("[%s] Job failed: %s", job_id[:8], error_msg, exc_info=True)
        _update_job(
            job_id,
            status=JobStatus.FAILED,
            progress=0,
            message="Processing failed.",
            error=error_msg,
        )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.post("/api/process")
async def process_video(
    background_tasks: BackgroundTasks,
    video_file: Optional[UploadFile] = File(None),
    transcript_file: Optional[UploadFile] = File(None),
    video_url: Optional[str] = Form(None),
):
    if not video_file and not video_url:
        raise HTTPException(status_code=400, detail="Provide either video_file or video_url.")

    job_id = generate_job_id()
    jobs[job_id] = JobResult(
        job_id=job_id, status=JobStatus.PENDING, progress=0, message="Starting..."
    )
    save_job(jobs[job_id])

    if video_file:
        video_path = await save_upload_file(video_file, job_id)
    else:
        _update_job(job_id, progress=5, message="Downloading video from URL...")
        video_path = await download_video_from_url(video_url, job_id)

    # Store original path now so revision can re-use the unmodified source.
    _update_job(job_id, original_video_path=str(video_path))

    transcript_content: Optional[str] = None
    if transcript_file:
        raw = await transcript_file.read(10 * 1024 * 1024)  # cap at 10 MB
        transcript_content = raw.decode("utf-8", errors="ignore")

    background_tasks.add_task(process_video_job, job_id, video_path, transcript_content)
    return {"job_id": job_id}


@app.get("/api/status/{job_id}", response_model=JobResult)
async def get_status(job_id: str):
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job not found.")
    return jobs[job_id]


@app.get("/api/result/{job_id}", response_model=JobResult)
async def get_result(job_id: str):
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job not found.")
    job = jobs[job_id]
    if job.status != JobStatus.COMPLETED:
        raise HTTPException(status_code=400, detail=f"Job not completed. Status: {job.status}")
    return job


@app.get("/api/download/{job_id}")
async def download_video(job_id: str):
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job not found.")
    if jobs[job_id].status != JobStatus.COMPLETED:
        raise HTTPException(status_code=400, detail="Job not completed.")

    video_path = OUTPUT_DIR / f"{job_id}_final.mp4"
    if not video_path.exists():
        raise HTTPException(status_code=404, detail="Video file not found.")

    return FileResponse(
        str(video_path),
        media_type="video/mp4",
        filename=f"promazo_clip_{job_id[:8]}.mp4",
    )


@app.post("/api/revise/{job_id}")
async def request_revision(
    job_id: str,
    comments: str = Form(...),
    background_tasks: BackgroundTasks = None,
):
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job not found.")
    job = jobs[job_id]
    if job.status != JobStatus.COMPLETED:
        raise HTTPException(status_code=400, detail="Can only revise completed jobs.")

    # Use the original pre-overlay upload so we don't re-encode burnt-in text.
    original_video: Optional[Path] = (
        Path(job.original_video_path) if job.original_video_path else None
    )
    if original_video is None or not original_video.exists():
        # Original has been cleaned up by the TTL task — fall back to the final video.
        logger.warning(
            "[%s] Revision: original upload gone, falling back to overlaid final video", job_id[:8]
        )
        original_video = OUTPUT_DIR / f"{job_id}_final.mp4"
        if not original_video.exists():
            raise HTTPException(
                status_code=404,
                detail="Source video not found for revision. The original may have expired.",
            )

    extra_context = (
        f"[REVISION REQUEST]: {comments}\n\nPrevious key quotes:\n"
        + "\n".join(job.key_quotes or [])
    )

    new_job_id = generate_job_id()
    jobs[new_job_id] = JobResult(
        job_id=new_job_id,
        status=JobStatus.PENDING,
        progress=0,
        message="Starting revision...",
        original_video_path=str(original_video),
    )
    save_job(jobs[new_job_id])

    original_cache = OUTPUT_DIR / f"{job_id}_transcript.json"
    logger.info("[%s] Revision of job %s started", new_job_id[:8], job_id[:8])
    background_tasks.add_task(
        process_video_job,
        new_job_id,
        original_video,
        extra_context,
        original_cache if original_cache.exists() else None,
    )
    return {"job_id": new_job_id, "message": "Revision started."}


@app.get("/health")
async def health():
    return {"status": "ok"}
