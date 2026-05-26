import difflib
import json
import logging
from typing import Dict, List, Optional

from openai import OpenAI

logger = logging.getLogger(__name__)

# GPT-4o with a large transcript can take 1-2 minutes — allow 3 minutes headroom.
GPT_TIMEOUT_S = 180

# Cap transcript sent to Stage 1. 40k chars covers ~90-min interviews at typical
# speaking rates; beyond that the model gains little from extra context.
MAX_TRANSCRIPT_CHARS = 40_000

_client = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(timeout=GPT_TIMEOUT_S)
    return _client


def _sample_segments(segments: List[Dict], max_chars: int) -> str:
    lines = [
        f"[{seg['start']:.1f}s - {seg['end']:.1f}s]: {seg['text']}"
        for seg in segments
    ]
    # Estimate total length without allocating the full joined string.
    estimated = sum(len(l) for l in lines) + max(len(lines) - 1, 0)
    if estimated <= max_chars:
        return "\n".join(lines)

    n = len(lines)
    third = n // 3
    sampled = (
        lines[:third]
        + ["... [middle section] ..."]
        + lines[third: 2 * third]
        + ["... [later section] ..."]
        + lines[2 * third:]
    )
    # Truncate at a line boundary to avoid cutting mid-sentence.
    kept: List[str] = []
    remaining = max_chars
    for line in sampled:
        needed = len(line) + (1 if kept else 0)  # +1 for the newline separator
        if remaining < needed:
            break
        kept.append(line)
        remaining -= needed
    return "\n".join(kept)


def _refine_quote_timestamps(
    key_quotes: List[Dict],
    segments: List[Dict],
    raw_segments: Optional[List[Dict]] = None,
) -> List[Dict]:
    """Snap each key_quote's timestamps to audio-aligned Whisper boundaries.

    Strategy:
    1. Fuzzy-match the quote text against enriched segments (same text GPT read)
       within a ±60 s window around GPT's estimate — overlap logic so no segment
       is excluded just because it straddles the window edge.
    2. Use the best-matching enriched window to identify the correct time region.
    3. Snap start/end to raw Whisper segment boundaries within that region.
       Raw timestamps are audio-aligned by Whisper and more precise than the
       GPT-4o-mini timestamps produced during enrichment (which can drift ±1-2 s).
    """
    seg_texts_lower = [s["text"].lower().strip() for s in segments]

    refined = []
    for quote in key_quotes[:3]:
        if not (isinstance(quote, dict) and "text" in quote):
            continue

        text = quote["text"].lower().strip()
        approx_start = float(quote.get("start", 0.0))

        # Use overlap logic with ±60 s symmetric window around approx_start.
        # Containment logic ("start >= lo AND end <= hi") excludes segments that
        # straddle the boundary; overlap logic does not.
        lo = approx_start - 60.0
        hi = approx_start + 60.0
        candidate_indices = [
            i for i, s in enumerate(segments)
            if s["end"] > lo and s["start"] < hi
        ]
        if not candidate_indices:
            candidate_indices = list(range(len(segments)))

        best_start = approx_start
        best_end = float(quote.get("end", approx_start + 30.0))
        best_score = 0.0

        for ci in range(len(candidate_indices)):
            idx_i = candidate_indices[ci]
            window_parts: List[str] = []
            for cj in range(ci, min(ci + 12, len(candidate_indices))):
                idx_j = candidate_indices[cj]
                window_parts.append(seg_texts_lower[idx_j])
                score = difflib.SequenceMatcher(
                    None, text, " ".join(window_parts), autojunk=False
                ).ratio()
                if score > best_score:
                    best_score = score
                    best_start = segments[idx_i]["start"]
                    best_end = segments[idx_j]["end"]
                if score > 0.85:
                    break
            if best_score > 0.85:
                break

        # Snap to raw Whisper segment boundaries for maximum timing precision.
        # Enriched timestamps come from GPT-4o-mini which may shift them slightly;
        # raw boundaries are directly from Whisper's audio alignment.
        # Use ±2.0 s tolerance so enrichment drift of up to ~2 s still finds raw segments.
        if raw_segments and best_score >= 0.40:
            raw_in_window = [
                s for s in raw_segments
                if s["start"] >= best_start - 2.0 and s["end"] <= best_end + 2.0
            ]
            if raw_in_window:
                best_start = raw_in_window[0]["start"]
                best_end = raw_in_window[-1]["end"]
                logger.debug(
                    "Snapped to raw boundaries %.1fs–%.1fs (enriched was %.1fs–%.1fs)",
                    best_start, best_end,
                    segments[candidate_indices[0]]["start"] if candidate_indices else 0,
                    best_end,
                )

        if best_score < 0.40:
            logger.warning(
                "Low timestamp match (score=%.2f) for quote starting '%s...'; "
                "overlay may be slightly out of sync — using GPT-4o estimate %.1fs",
                best_score, text[:40], approx_start,
            )
        else:
            logger.debug("Quote snapped at %.1fs–%.1fs (score=%.2f)", best_start, best_end, best_score)

        refined.append({**quote, "start": best_start, "end": best_end})

    return refined


def _extract_candidate_clips(segments_text: str, extra_context: str) -> List[Dict]:
    """Stage 1: Extract 5-6 scored candidate moments from the full transcript.

    Returns a list of candidate dicts with multi-dimensional quality scores.
    These scores are used by _select_final_clips to choose the best 2-3 moments
    that work together as a coherent narrative arc.
    """
    prompt = f"""You are an expert short-form video strategist and transcript analyst for ProMazo, a platform connecting college students with Fortune 500 executives and innovative leaders.

Analyze this transcript and identify the 5-6 strongest candidate moments for short-form video content (TikTok, YouTube Shorts, Instagram Reels, LinkedIn).

Transcript (format: [start_time - end_time]: text):
{segments_text}
{extra_context}

TARGET AUDIENCE: College students navigating careers, internships, and early professional life.

PRIORITIZE moments where the speaker:
- Gives specific, actionable advice (not vague platitudes)
- Shares a counterintuitive insight that challenges common assumptions
- Tells a story with concrete stakes, numbers, or named outcomes
- Admits vulnerability, failure, or a hard truth most executives wouldn't say
- Provides a memorable framework or mental model students can apply next week
- Corrects a common career mistake with a clear lesson
- Says something surprising that reframes how students think about success

REJECT moments that:
- Are generic motivational filler ("work hard, believe in yourself, stay curious")
- Need heavy surrounding context to make sense
- Use "this," "that," or "we discussed earlier" without explanation — unclear references
- Are purely statistics with no lesson ("we make 30,000 decisions a day" — so what?)
- Are transitional remarks, small talk, or scene-setting
- Would be misleading or incomplete when removed from the full conversation
- Contain sensitive, private, or confidential information

RULES:
- Each candidate = 1 to 3 CONSECUTIVE sentences forming one COMPLETE, self-contained insight
- Copy text EXACTLY as it appears in the transcript — do not paraphrase
- Use the start time from the [Xs - Ys] label at the first line of the moment

Score each candidate (0-10 per dimension, 0-100 overall):
- hook_strength: Does it open with a line that stops a scrolling student cold?
- insight_quality: Is the advice/perspective genuinely meaningful vs. generic?
- standalone_clarity: Can a viewer understand it with zero prior context?
- audience_value: Will a college student learn something they can act on?
- non_generic_value: Is this specific enough to be memorable (not "just work hard")?

Return ONLY a JSON object:
{{
  "candidates": [
    {{
      "text": "Exact verbatim text from transcript (1-3 consecutive sentences).",
      "approx_start": 12.5,
      "hook_strength": 8,
      "insight_quality": 9,
      "standalone_clarity": 8,
      "audience_value": 9,
      "non_generic_value": 9,
      "overall_score": 86,
      "main_insight": "One sentence: the core thing the student learns from this moment.",
      "role_suggestion": "hook | insight | takeaway"
    }}
  ]
}}

List candidates from best to worst overall_score. role_suggestion is your best guess for how this clip functions in a narrative arc.
"""

    response = _get_client().chat.completions.create(
        model="gpt-4o",
        messages=[{"role": "user", "content": prompt}],
        response_format={"type": "json_object"},
        temperature=0.2,
    )

    result = json.loads(response.choices[0].message.content)
    return result.get("candidates", [])


def _select_final_clips(candidates: List[Dict]) -> List[Dict]:
    """Stage 2: Select the best 2-3 clips from scored candidates.

    Chooses clips that:
    - Are well-spaced in the video (not back-to-back)
    - Form a narrative arc: hook → insight/framework → takeaway
    - Each independently pass a minimum quality threshold

    Falls back to top-scored candidates by overall_score if the model
    returns nothing usable.
    """
    if not candidates:
        return []

    candidates_json = json.dumps(candidates[:6], ensure_ascii=False, indent=2)

    prompt = f"""You are selecting the final 2-3 short-form video clips from these pre-scored candidate moments.

Scored candidates (ranked best-first):
{candidates_json}

SELECTION GOAL:
Choose 2-3 clips that together form a compelling short-form video package.
The clips will be cut and stitched in order of selection, so consider narrative flow.

SELECTION RULES:
1. Each clip must score ≥ 6 on both standalone_clarity and non_generic_value
2. Clips must be well-spaced in the video — different sections of the talk, not adjacent moments
3. Aim for a narrative arc across the 2-3 clips:
   - First clip: strongest hook (grabs attention immediately)
   - Middle clip: core insight, framework, or key lesson
   - Final clip (if 3): a memorable takeaway or call-to-action
4. Prefer higher overall_score candidates, but narrative coherence matters more than raw score
5. Never select two clips with approx_start times within 60 seconds of each other

Return ONLY a JSON object:
{{
  "selected": [
    {{
      "text": "Exact text copied from the candidate (do not change a word).",
      "approx_start": 12.5,
      "role": "hook | insight | takeaway"
    }}
  ]
}}

Order the selected array from first clip to last clip in the final video.
"""

    response = _get_client().chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}],
        response_format={"type": "json_object"},
        temperature=0.1,
    )

    result = json.loads(response.choices[0].message.content)
    selected = result.get("selected", [])

    # Validate: each item must have text and approx_start
    valid = [
        item for item in selected
        if isinstance(item, dict) and "text" in item and "approx_start" in item
    ]
    return valid


def select_best_clips(
    segments: List[Dict],
    user_transcript: Optional[str] = None,
    raw_segments: Optional[List[Dict]] = None,
) -> Dict:
    """Two-stage GPT-4o pipeline to extract the 2-3 most impactful video moments.

    Stage 1 (_extract_candidate_clips): Scans the full transcript and produces
    5-6 scored candidate moments, each evaluated on hook strength, insight quality,
    standalone clarity, audience value, and non-generic value.

    Stage 2 (_select_final_clips): Selects the best 2-3 candidates that form a
    narrative arc (hook → insight → takeaway) and are well-spaced in the video.

    Stage 3 (_refine_quote_timestamps): Snaps GPT-4o's approximate timestamps to
    exact Whisper segment boundaries via fuzzy text matching.

    Pipeline steps fulfilled here:
      5. Analyse context and score the most important moments.
      6. Select 2-3 that form a narrative arc.
      7. Locate their exact timestamps via fuzzy matching against Whisper segments.

    Returns a dict consumed by the rest of the pipeline:
      {
        "selected_segments": [{start, end}, ...],   # clip windows (moment + padding)
        "key_quotes":        [{text, start, end}, ...],  # moments with exact timestamps
      }
    """
    segments_text = _sample_segments(segments, MAX_TRANSCRIPT_CHARS)

    extra_context = ""
    if user_transcript:
        extra_context = (
            f"\n\nAdditional context / revision notes:\n{user_transcript[:2000]}"
        )

    # Stage 1: extract scored candidates from the full transcript
    candidates = _extract_candidate_clips(segments_text, extra_context)
    if not candidates:
        raise ValueError("GPT-4o returned no candidate clips.")
    logger.info("Stage 1: %d candidate moments scored", len(candidates))

    # Stage 2: select best 2-3 with narrative arc consideration
    selected_raw = _select_final_clips(candidates)
    logger.info("Stage 2: %d clips selected", len(selected_raw))

    # Fall back to top candidates by score if stage 2 returns nothing usable
    if not selected_raw:
        selected_raw = sorted(
            [c for c in candidates if isinstance(c, dict) and "text" in c],
            key=lambda x: x.get("overall_score", 0),
            reverse=True,
        )[:3]

    # Multi-sentence moments can span up to ~30 s; give the refiner a wider
    # initial end-time estimate so its ±30 s search window covers the full passage.
    pseudo_quotes = [
        {
            "text":  item["text"],
            "start": float(item.get("approx_start", 0.0)),
            "end":   float(item.get("approx_start", 0.0)) + 30.0,
        }
        for item in selected_raw[:3]
        if isinstance(item, dict) and "text" in item
    ]

    if not pseudo_quotes:
        raise ValueError("No valid clips after selection stage.")

    # Stage 3: snap GPT-4o's approximate timestamps to exact Whisper boundaries.
    # Enriched segments are used for text matching (high similarity since Stage 1
    # GPT read the same text). Raw segments are then used to pin the final
    # start/end times — they are audio-aligned by Whisper and more precise than
    # the timestamps GPT-4o-mini tracked during enrichment.
    key_quotes = _refine_quote_timestamps(pseudo_quotes, segments, raw_segments)
    if not key_quotes:
        raise ValueError("Failed to map key sentences to Whisper timestamps.")
    logger.info(
        "Stage 3: timestamps snapped — quotes at %s",
        ", ".join(f"{q['start']:.1f}s" for q in key_quotes),
    )

    # Build clip windows: moment timestamps + padding for natural feel.
    _PAD_BEFORE = 1.5
    _PAD_AFTER  = 1.0
    video_end = segments[-1]["end"] if segments else 9_999.0
    selected_segments = [
        {
            "start": max(0.0, q["start"] - _PAD_BEFORE),
            "end":   min(video_end, q["end"] + _PAD_AFTER),
        }
        for q in key_quotes
    ]

    return {"selected_segments": selected_segments, "key_quotes": key_quotes}
