"""
Calls Gemini to generate flat-text pest/disease knowledge for a crop sub-stage.
Output matches the crop_stage_knowledge table TEXT column format exactly.
"""

import json
import logging

import httpx

logger = logging.getLogger(__name__)

_API_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}"
    ":generateContent?key={api_key}"
)

_SYSTEM = (
    "You are an expert agronomist specialising in Indian crop production. "
    "Return ONLY a valid JSON object — no prose, no markdown fences."
)

_PROMPT = """\
Crop      : {crop_name}
Phase     : {main_stage}
Sub-stage : {sub_stage_name}  (day {start_day}–{end_day} after sowing)

Return JSON with exactly these six string keys:

{{
  "susceptible_pests":    "<comma-separated list of major pests at this sub-stage>",
  "pest_risk_factors":    "<comma-separated agronomic and climatic conditions that increase pest risk>",
  "pest_management":      "Cultural: <practices>. Biological: <practices>. Chemical: <practices>.",
  "susceptible_diseases": "<comma-separated list of major diseases at this sub-stage>",
  "disease_risk_factors": "<comma-separated conditions that promote disease>",
  "disease_management":   "Cultural: <practices>. Biological: <practices>. Chemical: <practices>."
}}

Be specific to {crop_name} at this exact sub-stage. Use Indian crop-protection context.\
"""

_FALLBACK = {
    "susceptible_pests":    None,
    "pest_risk_factors":    None,
    "pest_management":      None,
    "susceptible_diseases": None,
    "disease_risk_factors": None,
    "disease_management":   None,
}


async def generate_stage_knowledge(
    *, crop_name: str, main_stage: str, sub_stage_name: str,
    start_day: int, end_day: int, api_key: str, model: str,
) -> dict:
    if not api_key:
        logger.warning("GEMINI_API_KEY not set — skipping LLM enrichment")
        return _FALLBACK.copy()

    prompt = _PROMPT.format(
        crop_name=crop_name, main_stage=main_stage,
        sub_stage_name=sub_stage_name, start_day=start_day, end_day=end_day,
    )

    payload = {
        "system_instruction": {"parts": [{"text": _SYSTEM}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "maxOutputTokens": 1024,
            "temperature": 0.2,
            "responseMimeType": "application/json",
        },
    }

    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                _API_URL.format(model=model, api_key=api_key),
                json=payload,
                headers={"content-type": "application/json"},
            )
            resp.raise_for_status()
    except httpx.HTTPStatusError as e:
        logger.error("Gemini API %s: %s", e.response.status_code, e.response.text[:300])
        return _FALLBACK.copy()
    except httpx.RequestError as e:
        logger.error("Gemini request failed: %s", e)
        return _FALLBACK.copy()

    try:
        raw = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        data = json.loads(raw)
    except (KeyError, IndexError, json.JSONDecodeError) as e:
        logger.error("Failed to parse Gemini response: %s", e)
        return _FALLBACK.copy()

    result = _FALLBACK.copy()
    result.update({k: v or None for k, v in data.items() if k in result})
    return result
