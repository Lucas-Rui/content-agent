import json
import logging
import subprocess
import textwrap
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Tuple

from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger(__name__)

MAX_CLIP_DURATION_S = 65
MIN_QUOTE_DISPLAY_S = 3.0
MAX_PARALLEL_CUTS = 4

# Output format: portrait 9:16 for TikTok
_PORTRAIT_W = 1080
_PORTRAIT_H = 1920

# Brand colors
_NAVY = (27, 79, 114)
_GOLD = (243, 156, 18)
_WHITE = (255, 255, 255)

# Brand header (top bar)
_BRAND_SUBTITLE = "Executive Insights"
_BRAND_BAR_H = 120          # height of the top brand bar in pixels
_FONT_SIZE_BRAND = 54       # "ProMazo" display size
_FONT_SIZE_BRAND_SUB = 26   # subtitle size

# Quote overlay
_FONT_SIZE_QUOTE = 38
_BOX_COLOR = (*_NAVY, int(0.88 * 255))
_TEXT_COLOR = (*_WHITE, 255)
_PAD = 22
_LINE_GAP = 10
_WRAP_WIDTH = 36            # characters per line (portrait 1080 px wide)
_BOTTOM_MARGIN = 300        # px from bottom — clears TikTok UI chrome


def _safe_unlink(path: Path, retries: int = 5, delay: float = 0.3) -> None:
    for attempt in range(retries):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            if attempt < retries - 1:
                time.sleep(delay)
    try:
        path.unlink(missing_ok=True)
    except PermissionError:
        pass


def _cut_one_clip(
    video_path: Path, seg: Dict, clip_path: Path, idx: int, max_duration: float
) -> Path:
    duration = min(seg["end"] - seg["start"], max_duration)
    result = subprocess.run(
        [
            "ffmpeg",
            "-ss", str(seg["start"]),
            "-i", str(video_path),
            "-t", str(duration),
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-threads", "0",
            "-c:a", "aac",
            "-avoid_negative_ts", "make_zero",
            "-y", str(clip_path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Clip extraction failed (segment {idx}): {result.stderr}")
    return clip_path


def cut_and_stitch_clips(
    video_path: Path,
    selected_segments: List[Dict],
    output_dir: Path,
    job_id: str,
) -> tuple:
    """Cut segments in parallel (duration-capped) then concatenate.

    Returns (stitched_path, effective_segments) where effective_segments
    carry the actual end times after budget capping.
    """
    budget = float(MAX_CLIP_DURATION_S)
    clip_specs: List[tuple] = []
    effective_segments: List[Dict] = []
    for i, seg in enumerate(selected_segments):
        if budget <= 0:
            break
        seg_dur = seg["end"] - seg["start"]
        capped = min(seg_dur, budget)
        budget -= capped
        clip_path = output_dir / f"{job_id}_clip_{i}.mp4"
        clip_specs.append((clip_path, seg, i, capped))
        effective_segments.append({**seg, "end": seg["start"] + capped})

    clip_paths: List[Path] = [None] * len(clip_specs)
    workers = min(MAX_PARALLEL_CUTS, len(clip_specs))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        future_to_idx = {
            executor.submit(_cut_one_clip, video_path, seg, path, idx, cap): idx
            for path, seg, idx, cap in clip_specs
        }
        for future in as_completed(future_to_idx):
            i = future_to_idx[future]
            clip_paths[i] = future.result()

    # Sync effective_segments to actual measured durations to avoid overlay drift.
    for i, cp in enumerate(clip_paths):
        try:
            actual_dur = _get_video_info(cp)["duration"]
            effective_segments[i] = {
                **effective_segments[i],
                "end": effective_segments[i]["start"] + actual_dur,
            }
        except Exception:
            pass

    if len(clip_paths) == 1:
        return clip_paths[0], effective_segments

    concat_file = output_dir / f"{job_id}_concat.txt"
    with open(concat_file, "w") as f:
        for cp in clip_paths:
            f.write(f"file '{cp.absolute()}'\n")

    stitched_path = output_dir / f"{job_id}_stitched.mp4"
    result = subprocess.run(
        [
            "ffmpeg", "-f", "concat", "-safe", "0",
            "-i", str(concat_file),
            "-c", "copy",
            "-y", str(stitched_path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Clip concatenation failed: {result.stderr}")

    _safe_unlink(concat_file)
    for cp in clip_paths:
        _safe_unlink(cp)

    return stitched_path, effective_segments


def _get_video_info(video_path: Path) -> Dict:
    result = subprocess.run(
        [
            "ffprobe", "-v", "quiet",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            str(video_path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {result.stderr}")
    data = json.loads(result.stdout)
    duration = float(data["format"]["duration"])
    width, height = 1280, 720
    for stream in data.get("streams", []):
        if stream.get("codec_type") == "video":
            width = int(stream["width"])
            height = int(stream["height"])
            break
    return {"duration": duration, "width": width, "height": height}


def _quote_to_stitched(original_time: float, quote_idx: int, selected_segments: List[Dict]) -> float:
    """Map a quote's original-video timestamp to its position in the stitched clip."""
    stitched_offset = sum(s["end"] - s["start"] for s in selected_segments[:quote_idx])
    if quote_idx >= len(selected_segments):
        return stitched_offset
    seg = selected_segments[quote_idx]
    within = max(0.0, min(original_time - seg["start"], seg["end"] - seg["start"]))
    return stitched_offset + within


@lru_cache(maxsize=8)
def _find_font(size: int) -> ImageFont.FreeTypeFont:
    candidates = [
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/Arial.ttf",
        "C:/Windows/Fonts/calibri.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/Library/Fonts/Arial.ttf",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except (IOError, OSError):
            continue
    logger.warning(
        "No TrueType font found at expected paths — falling back to PIL default bitmap font. "
        "Install Arial (Windows) or DejaVu/Liberation fonts (Linux) to fix this."
    )
    return ImageFont.load_default()


def _render_brand_header_png(output_path: Path) -> None:
    """Render the ProMazo brand bar on a transparent full-frame portrait PNG."""
    img = Image.new("RGBA", (_PORTRAIT_W, _PORTRAIT_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Navy background bar
    draw.rectangle([0, 0, _PORTRAIT_W, _BRAND_BAR_H], fill=(*_NAVY, 230))

    # Thin gold accent line at bottom of bar
    draw.rectangle(
        [0, _BRAND_BAR_H - 4, _PORTRAIT_W, _BRAND_BAR_H],
        fill=(*_GOLD, 255),
    )

    font_main = _find_font(_FONT_SIZE_BRAND)
    font_sub = _find_font(_FONT_SIZE_BRAND_SUB)

    draw.text((32, 10), "ProMazo", fill=(*_GOLD, 255), font=font_main)
    draw.text((36, 76), _BRAND_SUBTITLE, fill=(*_WHITE, 200), font=font_sub)

    img.save(output_path, "PNG")


def _render_quote_png(text: str, output_path: Path) -> None:
    """Render a quote card on a transparent full-frame portrait PNG."""
    img = Image.new("RGBA", (_PORTRAIT_W, _PORTRAIT_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = _find_font(_FONT_SIZE_QUOTE)

    lines = textwrap.wrap(text, width=_WRAP_WIDTH)
    if not lines:
        img.save(output_path, "PNG")
        return

    line_dims: List[Tuple[int, int]] = []
    for line in lines:
        bb = draw.textbbox((0, 0), line, font=font)
        line_dims.append((bb[2] - bb[0], bb[3] - bb[1]))

    max_w = max(w for w, _ in line_dims)
    total_h = sum(h for _, h in line_dims) + _LINE_GAP * (len(lines) - 1)

    box_w = max_w + 2 * _PAD
    box_h = total_h + 2 * _PAD
    box_x = (_PORTRAIT_W - box_w) // 2
    box_y = _PORTRAIT_H - box_h - _BOTTOM_MARGIN

    draw.rectangle([box_x, box_y, box_x + box_w, box_y + box_h], fill=_BOX_COLOR)

    y = box_y + _PAD
    for line, (lw, lh) in zip(lines, line_dims):
        x = box_x + (box_w - lw) // 2
        draw.text((x, y), line, fill=_TEXT_COLOR, font=font)
        y += lh + _LINE_GAP

    img.save(output_path, "PNG")


def add_text_overlays(
    video_path: Path,
    key_quotes: List,
    selected_segments: List[Dict],
    output_dir: Path,
    job_id: str,
) -> Path:
    """Convert to portrait 9:16 and composite ProMazo brand header + quote overlays.

    FFmpeg filter pipeline:
      split source → blurred background (fills 1080×1920) + foreground (fit, centered)
      → overlay foreground on background
      → overlay brand header (permanent)
      → overlay timed quote cards
    """
    info = _get_video_info(video_path)
    duration = info["duration"]

    num_clips = len(selected_segments)
    n = max(num_clips, 1)
    section = duration / n

    # Render quote PNGs at portrait dimensions
    overlay_specs: List[Tuple[Path, float, float]] = []
    for i, quote in enumerate(key_quotes[:num_clips]):
        if isinstance(quote, dict) and "start" in quote and "text" in quote:
            quote_text = quote["text"]
            t_start = _quote_to_stitched(quote["start"], i, selected_segments)
            t_end = _quote_to_stitched(quote["end"], i, selected_segments)
            t_end = max(t_end, t_start + MIN_QUOTE_DISPLAY_S)
            t_end = min(t_end, duration)
        else:
            quote_text = quote if isinstance(quote, str) else str(quote)
            t_start = i * section
            t_end = (i + 1) * section

        png_path = output_dir / f"{job_id}_q{i}.png"
        _render_quote_png(quote_text, png_path)
        overlay_specs.append((png_path, t_start, t_end))

    brand_header_path = output_dir / f"{job_id}_brand.png"
    _render_brand_header_png(brand_header_path)

    # Build FFmpeg inputs:
    #   0 = stitched video
    #   1 = brand header PNG
    #   2..N = quote PNGs
    cmd = ["ffmpeg", "-i", str(video_path)]
    cmd += ["-loop", "1", "-i", str(brand_header_path)]
    for png_path, _, _ in overlay_specs:
        cmd += ["-loop", "1", "-i", str(png_path)]

    # Filter graph
    #   [_bg]: source scaled to fill 9:16, blurred
    #   [_fg]: source scaled to fit 1080 wide, centered on [_bg]
    #   portrait → brand header overlay → timed quote overlays
    filters = [
        "[0:v]split=2[_src1][_src2]",
        (
            "[_src1]scale=w=1080:h=1920:force_original_aspect_ratio=increase"
            ",crop=1080:1920,boxblur=25:3[_bg]"
        ),
        "[_src2]scale=w=1080:h=-2[_fg]",
        "[_bg][_fg]overlay=x=(W-w)/2:y=(H-h)/2[portrait]",
        "[portrait][1:v]overlay=0:0[v_brand]",
    ]
    prev = "v_brand"

    # Timed quote overlays (inputs start at index 2)
    for i, (_, t_start, t_end) in enumerate(overlay_specs):
        out = f"vq{i}"
        filters.append(
            f"[{prev}][{i + 2}:v]overlay=0:0"
            f":enable=between(t\\,{t_start:.3f}\\,{t_end:.3f})[{out}]"
        )
        prev = out

    output_path = output_dir / f"{job_id}_final.mp4"
    result = subprocess.run(
        cmd + [
            "-filter_complex", ";".join(filters),
            "-map", f"[{prev}]",
            "-map", "0:a",
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-threads", "0",
            "-crf", "23",
            "-c:a", "copy",
            "-t", str(duration),
            "-y", str(output_path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Text overlay failed: {result.stderr}")

    _safe_unlink(video_path)
    for png_path, _, _ in overlay_specs:
        _safe_unlink(png_path)
    _safe_unlink(brand_header_path)

    return output_path
