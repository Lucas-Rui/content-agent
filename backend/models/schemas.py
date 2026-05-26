from pydantic import BaseModel
from typing import Optional, List
from enum import Enum


class JobStatus(str, Enum):
    PENDING = "pending"
    TRANSCRIBING = "transcribing"
    ANALYZING = "analyzing"
    PROCESSING = "processing"
    GENERATING = "generating"
    COMPLETED = "completed"
    FAILED = "failed"


class JobResult(BaseModel):
    job_id: str
    status: JobStatus
    progress: int = 0
    message: str = ""
    video_url: Optional[str] = None
    title: Optional[str] = None
    caption: Optional[str] = None
    hashtags: Optional[List[str]] = None
    key_quotes: Optional[List[str]] = None
    error: Optional[str] = None
    # Path to the original unprocessed upload; kept so revisions use the
    # pre-overlay source rather than the watermarked final video.
    original_video_path: Optional[str] = None
