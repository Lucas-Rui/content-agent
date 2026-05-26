import json
import logging
from typing import List, Dict
from openai import OpenAI

logger = logging.getLogger(__name__)

_CONTENT_TIMEOUT_S = 60

_client = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(timeout=_CONTENT_TIMEOUT_S)
    return _client


def generate_content_metadata(key_quotes: List[str], transcript_excerpt: str) -> Dict:
    """Generate title, caption, and hashtags for the short-form video."""
    quotes_text = "\n".join(f"- {q}" for q in key_quotes)

    prompt = f"""You are a social media content strategist for ProMazo, a platform connecting college students with Fortune 500 executives and innovative leaders.

A short-form video has been cut from a podcast interview. The on-screen key sentences are:
{quotes_text}

Transcript context:
{transcript_excerpt[:600]}

Write the metadata for this TikTok clip. Return ONLY a JSON object:
{{
  "title": "Thumbnail title — max 55 chars, bold hook that makes a college student stop scrolling",
  "caption": "2-3 sentence TikTok caption. Conversational tone. Relate to students' career anxiety or ambition. End with a question or call-to-action.",
  "hashtags": ["CareerAdvice", "CollegeLife", "ProMazo", "Leadership", "CareerTips", "StudentLife", "ExecutiveWisdom", "CareerGrowth"]
}}

Rules:
- Title: speak directly to the student — use \"you\", numbers, or a provocative statement
- Caption: first sentence hooks, second adds context, third drives action
- Hashtags: 7-9 tags, no # prefix, mix broad (CareerAdvice) and niche (ProMazo) tags"""

    logger.info("Generating metadata for %d quotes", len(key_quotes))
    response = _get_client().chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}],
        response_format={"type": "json_object"},
        temperature=0.7,
    )

    result = json.loads(response.choices[0].message.content)
    logger.info("Metadata generated — title: %s", result.get("title", "")[:60])
    return result
