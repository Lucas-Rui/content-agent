import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Dict

if TYPE_CHECKING:
    from models.schemas import JobResult

logger = logging.getLogger(__name__)

DB_PATH = Path("./jobs.db")
_lock = threading.Lock()
_conn: sqlite3.Connection | None = None


def _get_conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                job_id     TEXT PRIMARY KEY,
                data       TEXT NOT NULL,
                updated_at REAL NOT NULL DEFAULT 0
            )
        """)
        _conn.commit()
    return _conn


def load_all_jobs() -> Dict:
    """Load all persisted jobs from SQLite on startup."""
    from models.schemas import JobResult  # local import avoids circular dep at module load

    try:
        rows = _get_conn().execute("SELECT job_id, data FROM jobs").fetchall()
    except Exception as exc:
        logger.warning("Could not load persisted jobs: %s", exc)
        return {}

    result: Dict = {}
    for job_id, data in rows:
        try:
            result[job_id] = JobResult(**json.loads(data))
        except Exception as exc:
            logger.warning("Skipping corrupt job record %s: %s", job_id, exc)

    return result


def save_job(job: "JobResult") -> None:
    """Upsert one job record to SQLite."""
    try:
        with _lock:
            _get_conn().execute(
                "INSERT OR REPLACE INTO jobs (job_id, data, updated_at) VALUES (?, ?, ?)",
                (job.job_id, job.model_dump_json(), time.time()),
            )
            _get_conn().commit()
    except Exception as exc:
        logger.warning("Failed to persist job %s: %s", job.job_id, exc)


def delete_old_job_records(max_age_s: float) -> int:
    """Delete records older than max_age_s seconds. Returns number deleted."""
    cutoff = time.time() - max_age_s
    try:
        with _lock:
            cur = _get_conn().execute(
                "DELETE FROM jobs WHERE updated_at < ?", (cutoff,)
            )
            _get_conn().commit()
            return cur.rowcount
    except Exception as exc:
        logger.warning("Failed to delete old job records: %s", exc)
        return 0
