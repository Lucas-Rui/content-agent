import difflib
import json
import logging
import re
import time
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, List, Tuple

import openai
from openai import OpenAI

logger = logging.getLogger(__name__)

CHUNK_DURATION_S = 5 * 60
CHUNK_OVERLAP_S = 30
MAX_WHISPER_BYTES = 24 * 1024 * 1024
WHISPER_TIMEOUT_S = 600
MAX_RETRIES = 1
RETRY_DELAY_S = 5

# Parallel workers — 4 splits (I/O bound), 4 Whisper calls (API rate limit safe)
MAX_PARALLEL_SPLITS = 4
MAX_PARALLEL_TRANSCRIPTIONS = 4

# Enrichment: merge raw Whisper fragments into sentences via gpt-4o-mini
# Larger chunks = fewer round-trips; mini is fast enough for this cleanup task.
_ENRICH_CHUNK_SIZE = 60        # segments per GPT batch
_ENRICH_OVERLAP    = 5         # segments shared between consecutive batches
_ENRICH_TIMEOUT_S  = 90
_MAX_PARALLEL_ENRICHMENT = 6   # parallel GPT batches

_client     = None  # Whisper audio client (long timeout)
_gpt_client = None  # GPT text client (shorter timeout)


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(timeout=WHISPER_TIMEOUT_S)
    return _client


def _get_gpt_client() -> OpenAI:
    global _gpt_client
    if _gpt_client is None:
        _gpt_client = OpenAI(timeout=_ENRICH_TIMEOUT_S)
    return _gpt_client


def extract_audio(video_path: Path) -> Path:
    audio_path = video_path.with_suffix(".mp3")
    try:
        result = subprocess.run(
            [
                "ffmpeg", "-i", str(video_path),
                "-vn",
                "-ac", "1",
                "-ar", "16000",
                "-acodec", "libmp3lame",
                "-b:a", "64k",
                "-threads", "0",
                "-y", str(audio_path),
            ],
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        raise RuntimeError(
            "ffmpeg not found. Install it and add it to PATH: https://ffmpeg.org/download.html"
        )
    if result.returncode != 0:
        raise RuntimeError(f"Audio extraction failed: {result.stderr}")
    return audio_path


def _get_duration(audio_path: Path) -> float:
    result = subprocess.run(
        [
            "ffprobe", "-v", "quiet",
            "-print_format", "json",
            "-show_format", str(audio_path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {result.stderr}")
    return float(json.loads(result.stdout)["format"]["duration"])


def _split_one_chunk(audio_path: Path, start: float, length: float, chunk_path: Path) -> Path:
    result = subprocess.run(
        [
            "ffmpeg",
            "-ss", f"{start:.3f}",
            "-i", str(audio_path),
            "-t", f"{length:.3f}",
            "-ac", "1",
            "-ar", "16000",
            "-acodec", "libmp3lame",
            "-b:a", "64k",
            "-y", str(chunk_path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Audio split failed for chunk at {start:.1f}s: {result.stderr}")
    return chunk_path


def _split_audio_parallel(audio_path: Path) -> List[Tuple[Path, float]]:
    """Plan all chunks then split them in parallel."""
    total = _get_duration(audio_path)
    specs: List[Tuple[Path, float, float]] = []  # (path, start, length)
    start = 0.0
    idx = 0

    while start < total:
        length = min(CHUNK_DURATION_S + CHUNK_OVERLAP_S, total - start)
        if length < 1.0:
            break
        chunk_path = audio_path.with_name(f"{audio_path.stem}_chunk{idx}.mp3")
        specs.append((chunk_path, start, length))
        start += CHUNK_DURATION_S
        idx += 1

    workers = min(MAX_PARALLEL_SPLITS, len(specs))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [
            executor.submit(_split_one_chunk, audio_path, start, length, path)
            for path, start, length in specs
        ]
        for f in futures:
            f.result()  # propagate any FFmpeg errors

    return [(path, start) for path, start, _ in specs]


def _parse_segments(response) -> List[Dict]:
    segments = []
    for seg in response.segments:
        if isinstance(seg, dict):
            segments.append({
                "start": float(seg["start"]),
                "end": float(seg["end"]),
                "text": seg.get("text", "").strip(),
            })
        else:
            segments.append({
                "start": float(seg.start),
                "end": float(seg.end),
                "text": seg.text.strip(),
            })
    return segments


def _transcribe_file(audio_path: Path) -> List[Dict]:
    """Call Whisper API with one automatic retry on timeout."""
    for attempt in range(MAX_RETRIES + 1):
        try:
            with open(audio_path, "rb") as f:
                response = _get_client().audio.transcriptions.create(
                    model="whisper-1",
                    file=f,
                    response_format="verbose_json",
                    timestamp_granularities=["segment"],
                )
            return _parse_segments(response)
        except openai.APITimeoutError:
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_DELAY_S)
                continue
            raise RuntimeError(
                "Whisper API timed out. The OpenAI API may be under heavy load — "
                "please retry in a few minutes."
            )


def _transcribe_chunks_parallel(chunks: List[Tuple[Path, float]]) -> List[Dict]:
    """Transcribe all chunks in parallel, merge results in original order."""
    results: List[List[Dict]] = [None] * len(chunks)

    workers = min(MAX_PARALLEL_TRANSCRIPTIONS, len(chunks))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        future_to_idx = {
            executor.submit(_transcribe_file, chunk_path): i
            for i, (chunk_path, _) in enumerate(chunks)
        }
        for future in as_completed(future_to_idx):
            results[future_to_idx[future]] = future.result()

    merged: List[Dict] = []
    for i, (_, offset) in enumerate(chunks):
        is_last = (i == len(chunks) - 1)
        for seg in results[i]:
            if not is_last and seg["start"] >= CHUNK_DURATION_S:
                continue  # drop overlap tail — next chunk covers it
            merged.append({
                "start": round(seg["start"] + offset, 3),
                "end": round(seg["end"] + offset, 3),
                "text": seg["text"],
            })
    return merged


def transcribe_video(video_path: Path) -> List[Dict]:
    """Transcribe video via Whisper.

    Short files (≤5 min) go directly. Longer files are split in parallel
    then transcribed in parallel, keeping total API time near that of
    a single longest-chunk call.
    """
    audio_path = extract_audio(video_path)
    chunk_paths: List[Path] = []
    try:
        duration = _get_duration(audio_path)
        logger.info("Audio duration: %.1fs, size: %.1f MB", duration, audio_path.stat().st_size / 1024 / 1024)
        if (audio_path.stat().st_size <= MAX_WHISPER_BYTES
                and duration <= CHUNK_DURATION_S):
            logger.info("Sending audio directly to Whisper (single chunk)")
            return _transcribe_file(audio_path)

        chunks = _split_audio_parallel(audio_path)
        logger.info("Split into %d chunks for parallel Whisper transcription", len(chunks))
        chunk_paths = [cp for cp, _ in chunks]
        return _transcribe_chunks_parallel(chunks)
    finally:
        audio_path.unlink(missing_ok=True)
        for cp in chunk_paths:
            cp.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Segment enrichment  (Whisper fragments → meaningful sentences via GPT-4o)
# ---------------------------------------------------------------------------

def _enrich_chunk(chunk: List[Dict]) -> List[Dict]:
    """Ask GPT-4o to merge one batch of raw Whisper segments into sentences.

    Input/output both use the same [{start, end, text}] schema.
    Output timestamps must stay within the input chunk's time range;
    any entry that falls outside is silently dropped.  If the entire
    response is unusable the original chunk is returned unchanged.
    """
    payload = json.dumps(
        [{"start": s["start"], "end": s["end"], "text": s["text"]} for s in chunk],
        ensure_ascii=False,
    )

    response = _get_gpt_client().chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {
                "role": "user",
                "content": (
                    "You are reassembling a speech transcript that was split into fragments at arbitrary audio pauses.\n\n"
                    "Task: join consecutive fragments that belong to the SAME sentence into one entry.\n\n"
                    "STRICT SENTENCE RULES:\n"
                    "- One output entry = exactly one sentence. Never combine two sentences into one entry.\n"
                    "- A sentence ends at a natural grammatical boundary: period, question mark, or exclamation mark.\n"
                    "- If a fragment is already a complete sentence on its own, keep it as a single entry.\n"
                    "- If a fragment is an incomplete sentence (cut mid-thought), merge it with the next fragment(s) until the sentence is grammatically complete.\n"
                    "- NEVER merge across a sentence boundary — when one sentence ends and the next begins, start a new entry.\n\n"
                    "TIMESTAMP RULES:\n"
                    "- start = 'start' of the FIRST fragment that belongs to this sentence\n"
                    "- end   = 'end'   of the LAST  fragment that belongs to this sentence\n\n"
                    "TEXT CLEANUP (apply lightly):\n"
                    "- Remove filler words: uh, um, you know, like (when used as filler)\n"
                    "- Fix obvious speech-recognition errors you are confident about\n"
                    "- Do NOT add, invent, or omit any words that were actually spoken\n"
                    "- Preserve ALL content — every sentence must appear in the output\n\n"
                    f"Input segments (JSON):\n{payload}\n\n"
                    'Return ONLY: {"segments": [{"start": ..., "end": ..., "text": "..."}, ...]}'
                ),
            }
        ],
        response_format={"type": "json_object"},
        temperature=0.1,
    )

    parsed = json.loads(response.choices[0].message.content)
    items = parsed.get("segments", [])
    if not isinstance(items, list):
        return chunk

    min_start = chunk[0]["start"]
    max_end   = chunk[-1]["end"]
    result: List[Dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            s = float(item["start"])
            e = float(item["end"])
        except (KeyError, TypeError, ValueError):
            continue
        # Reject any timestamp the model invented outside the input window
        if s < min_start - 1.0 or e > max_end + 1.0 or e <= s:
            continue
        text = str(item.get("text", "")).strip()
        if text:
            result.append({"start": s, "end": e, "text": text})

    return result if result else chunk


def enrich_segments(segments: List[Dict]) -> List[Dict]:
    """Merge Whisper's raw fragments into complete, meaningful sentences.

    Whisper splits speech at arbitrary audio pauses, producing short fragments
    that lack sentence-level context.  This function batches those fragments and
    asks GPT-4o to:
      - combine consecutive fragments into whole sentences
      - remove filler words (uh, um, you know)
      - correct obvious speech-recognition errors

    Batches are processed in parallel.  Any batch that raises an exception
    falls back silently to the original raw segments, so a partial GPT outage
    cannot break the overall pipeline.

    Returns the same [{start, end, text}] schema — just with fewer, richer
    entries — so all downstream functions work without changes.
    """
    if len(segments) <= 3:
        return segments

    # Overlapping batches: each batch advances by (CHUNK_SIZE - OVERLAP) segments
    # so consecutive batches share _ENRICH_OVERLAP segments at their boundary.
    # This gives GPT forward context to complete sentences that span batch edges.
    step = _ENRICH_CHUNK_SIZE - _ENRICH_OVERLAP
    chunk_starts = list(range(0, len(segments), step))
    chunks = [segments[i: i + _ENRICH_CHUNK_SIZE] for i in chunk_starts]

    logger.info(
        "Enriching %d raw segments in %d batches (size=%d, overlap=%d)",
        len(segments), len(chunks), _ENRICH_CHUNK_SIZE, _ENRICH_OVERLAP,
    )
    results: List[List[Dict]] = [None] * len(chunks)
    workers = min(_MAX_PARALLEL_ENRICHMENT, len(chunks))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        future_to_idx = {
            executor.submit(_enrich_chunk, chunk): i
            for i, chunk in enumerate(chunks)
        }
        for future in as_completed(future_to_idx):
            i = future_to_idx[future]
            try:
                results[i] = future.result()
            except Exception as exc:
                logger.warning("Enrichment batch %d failed, using raw segments: %s", i, exc)
                results[i] = chunks[i]

    # Each batch owns sentences that START in its unique region:
    # [segments[chunk_starts[i]].start, segments[chunk_starts[i+1]].start).
    # Sentences in the overlap tail of batch i are re-processed by batch i+1,
    # which has forward context to merge them correctly — so we take them from
    # batch i+1, not batch i.
    enriched: List[Dict] = []
    for i, batch_result in enumerate(results):
        region_lo = segments[chunk_starts[i]]["start"]
        region_hi = (
            segments[chunk_starts[i + 1]]["start"]
            if i + 1 < len(chunk_starts)
            else float("inf")
        )
        for seg in batch_result:
            if seg["start"] >= region_lo and seg["start"] < region_hi:
                enriched.append(seg)

    logger.info("Enrichment: %d raw → %d sentences", len(segments), len(enriched))
    return enriched


# ---------------------------------------------------------------------------
# Transcript correction
# ---------------------------------------------------------------------------

def _clean_transcript_text(text: str) -> str:
    """Strip common transcript formatting: speaker labels, timecodes, brackets."""
    text = re.sub(r'\[.*?\]', '', text)                          # [speaker] / [label]
    text = re.sub(r'\b\d{1,2}:\d{2}(:\d{2})?\b', '', text)     # HH:MM:SS or MM:SS
    text = re.sub(r'^\s*\d+\s*$', '', text, flags=re.MULTILINE) # lone line numbers
    return ' '.join(text.split())


def correct_with_transcript(
    whisper_segments: List[Dict],
    transcript_text: str,
) -> List[Dict]:
    """Align a clean user-provided transcript with Whisper's timestamped segments.

    Treats the provided text as the authoritative word content and Whisper's
    segment boundaries as the authoritative timing source.  Each sentence from
    the cleaned transcript is matched to the nearest Whisper segment window via
    a forward-scan fuzzy search; the matched timestamps are then adopted.

    Falls back to the original Whisper segments when the input is too short to
    be a real transcript (e.g. a revision comment) or when overall alignment
    quality is poor.
    """
    clean = _clean_transcript_text(transcript_text)
    sentences = [
        s.strip()
        for s in re.split(r'(?<=[.!?])\s+', clean)
        if len(s.strip()) > 15
    ]
    # Require enough sentences to treat this as a real transcript, not a
    # short revision comment or instruction string.
    if len(sentences) < 5:
        return whisper_segments

    seg_lower = [s["text"].lower().strip() for s in whisper_segments]
    corrected: List[Dict] = []
    seg_cursor = 0  # only search forward so earlier segments aren't reused

    for sentence in sentences:
        sent_lower = sentence.lower().strip()
        best_score = 0.0
        best_i = seg_cursor
        best_j = seg_cursor

        search_end = min(len(whisper_segments), seg_cursor + 25)
        for i in range(seg_cursor, search_end):
            window: List[str] = []
            for j in range(i, min(i + 5, len(whisper_segments))):
                window.append(seg_lower[j])
                score = difflib.SequenceMatcher(
                    None, sent_lower, " ".join(window), autojunk=False
                ).ratio()
                if score > best_score:
                    best_score = score
                    best_i = i
                    best_j = j
                if score > 0.85:
                    break
            if best_score > 0.85:
                break

        if best_score > 0.3:
            seg_cursor = best_j + 1
            corrected.append({
                "start": whisper_segments[best_i]["start"],
                "end":   whisper_segments[best_j]["end"],
                "text":  sentence,
            })

    # Fall back if too few sentences were matched — the text probably wasn't
    # a genuine transcript of this audio.
    if len(corrected) < max(5, len(sentences) // 4):
        return whisper_segments

    return corrected
