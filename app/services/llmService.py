"""
Calls Gemini to generate or translate crop-stage knowledge.
Output shapes match the crop_stage_knowledge table column format.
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

# ── bulk crop knowledge (all stages in one call) ──────────────────────────────

_BULK_PROMPT = """\
Crop: {crop_name}

You are an expert agronomist specialising in Indian crop production.
For each growth stage listed below, provide pest and disease knowledge
specific to {crop_name} in Indian agricultural conditions.

Return a JSON object with a single key "stages" — an array where EACH element
matches one stage below IN THE SAME ORDER, with exactly these fields:

{{
  "stages": [
    {{
      "main_stage":           "<phase name — exactly as given below>",
      "sub_stage_name":       "<sub-stage name — exactly as given below>",
      "start_day":            <integer>,
      "end_day":              <integer>,
      "susceptible_pests":    "<comma-separated list of major pests>",
      "pest_risk_factors":    "<comma-separated agronomic and climatic risk conditions>",
      "pest_management":      "Cultural: <practices>. Biological: <practices>. Chemical: <practices>.",
      "susceptible_diseases": "<comma-separated list of major diseases>",
      "disease_risk_factors": "<comma-separated conditions that promote disease>",
      "disease_management":   "Cultural: <practices>. Biological: <practices>. Chemical: <practices>."
    }},
    ...
  ]
}}

Stages to fill (do NOT change main_stage, sub_stage_name, start_day, end_day values):
{stages_list}
"""

_STAGE_FALLBACK_KEYS = (
    "susceptible_pests", "pest_risk_factors", "pest_management",
    "susceptible_diseases", "disease_risk_factors", "disease_management",
)

# ── single-stage pest / disease (kept as fallback) ────────────────────────────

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

# ── env conditions ────────────────────────────────────────────────────────────

_ENV_PROMPT = """\
Crop      : {crop_name}
Phase     : {main_stage}
Sub-stage : {sub_stage_name}  (day {start_day}–{end_day} after sowing)

Return JSON with exactly these keys (values as concise strings or ranges):

{{
  "irrigation_mm":      "<recommended irrigation per week in mm, e.g. 40-60>",
  "temp_min_c":         "<minimum tolerable temperature in °C>",
  "temp_max_c":         "<maximum tolerable temperature in °C>",
  "optimal_temp_c":     "<optimal temperature range in °C>",
  "avg_yield_kg_ha":    "<expected yield at this stage in kg/ha>",
  "soil_moisture_pct":  "<ideal soil moisture % range>",
  "rel_humidity_pct":   "<ideal relative humidity % range>",
  "uv_index":           "<typical UV index range>",
  "soil_temp_c":        "<optimal soil temperature range in °C>",
  "photoperiod":        "<day length hours required or typical>",
  "harvest_index_pct":  "<harvest index % at this stage>"
}}

Be specific to {crop_name} in Indian agronomic conditions.\
"""

_ENV_FALLBACK = {
    "irrigation_mm": None, "temp_min_c": None, "temp_max_c": None,
    "optimal_temp_c": None, "avg_yield_kg_ha": None, "soil_moisture_pct": None,
    "rel_humidity_pct": None, "uv_index": None, "soil_temp_c": None,
    "photoperiod": None, "harvest_index_pct": None,
}

# ── translation ───────────────────────────────────────────────────────────────

_LANGUAGE_NAMES = {
    "hi": "Hindi", "gu": "Gujarati", "ta": "Tamil", "te": "Telugu",
    "kn": "Kannada", "mr": "Marathi", "pa": "Punjabi", "bn": "Bengali",
    "ml": "Malayalam", "or": "Odia", "en": "English",
}

_TRANSLATE_PROMPT = """\
Translate the following Indian crop advisory content into {language_name} ({language_code}).
Keep technical terms accurate. Return ONLY a JSON object with these keys:

{{
  "crop_name_local":    "<crop name in {language_name}>",
  "phase_name_local":  "<phase/main-stage name in {language_name}>",
  "stage_name_local":  "<sub-stage name in {language_name}>",
  "pest_data_local":   "<full pest susceptibility and management in {language_name}>",
  "disease_data_local":"<full disease susceptibility and management in {language_name}>",
  "env_data_local":    "<environmental conditions summary in {language_name}>"
}}

--- Source content ---
Crop        : {crop_name}
Phase       : {phase_name}
Sub-stage   : {stage_name}
Pest data   : {pest_text}
Disease data: {disease_text}
Env data    : {env_text}
"""

_TRANSLATE_FALLBACK = {
    "crop_name_local": None, "phase_name_local": None, "stage_name_local": None,
    "pest_data_local": None, "disease_data_local": None, "env_data_local": None,
}

# ── bulk translation (all stages in one call) ─────────────────────────────────

_BULK_TRANSLATE_PROMPT = """\
Translate all the following crop advisory stages into {language_name} ({language_code}).
Keep technical agricultural terms accurate. Preserve the knowledge_uid exactly.

Return ONLY a JSON object:
{{
  "stages": [
    {{
      "knowledge_uid":    "<exact uid from input — do not change>",
      "crop_name_local":    "<crop name in {language_name}>",
      "phase_name_local":   "<phase name in {language_name}>",
      "stage_name_local":   "<sub-stage name in {language_name}>",
      "pest_data_local":    "<full pest info (susceptibility + management) in {language_name}>",
      "disease_data_local": "<full disease info (susceptibility + management) in {language_name}>",
      "env_data_local":     "<environmental conditions summary in {language_name}, or null>"
    }},
    ...
  ]
}}

Stages to translate ({n} total):
{stages_json}
"""


# ── shared Gemini caller ──────────────────────────────────────────────────────

async def _call_gemini(prompt: str, fallback: dict, api_key: str, model: str) -> dict:
    if not api_key:
        logger.warning("GEMINI_API_KEY not set — skipping LLM call")
        return fallback.copy()

    payload = {
        "system_instruction": {"parts": [{"text": _SYSTEM}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "maxOutputTokens": 2048,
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
        return fallback.copy()
    except httpx.RequestError as e:
        logger.error("Gemini request failed: %s", e)
        return fallback.copy()

    try:
        raw = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        data = json.loads(raw)
    except (KeyError, IndexError, json.JSONDecodeError) as e:
        logger.error("Failed to parse Gemini response: %s", e)
        return fallback.copy()

    result = fallback.copy()
    result.update({k: v or None for k, v in data.items() if k in result})
    return result


# ── public API ────────────────────────────────────────────────────────────────

async def generate_stage_knowledge(
    *, crop_name: str, main_stage: str, sub_stage_name: str,
    start_day: int, end_day: int, api_key: str, model: str,
) -> dict:
    prompt = _PROMPT.format(
        crop_name=crop_name, main_stage=main_stage,
        sub_stage_name=sub_stage_name, start_day=start_day, end_day=end_day,
    )
    return await _call_gemini(prompt, _FALLBACK, api_key, model)


async def generate_env_conditions(
    *, crop_name: str, main_stage: str, sub_stage_name: str,
    start_day: int, end_day: int, api_key: str, model: str,
) -> dict:
    prompt = _ENV_PROMPT.format(
        crop_name=crop_name, main_stage=main_stage,
        sub_stage_name=sub_stage_name, start_day=start_day, end_day=end_day,
    )
    return await _call_gemini(prompt, _ENV_FALLBACK, api_key, model)


async def generate_all_crop_knowledge(
    *, crop_name: str, stages: list[dict], api_key: str, model: str,
) -> list[dict]:
    """
    Single Gemini call → pest/disease data for ALL sub-stages of a crop.

    `stages` is a list of dicts with keys: main_stage, sub_stage_name, start_day, end_day
    Returns a list in the same order, each dict augmented with the six knowledge fields.
    Falls back to per-stage empty dicts on parse failure.
    """
    stages_list = "\n".join(
        f"- main_stage: \"{s['main_stage']}\", sub_stage_name: \"{s['sub_stage_name']}\","
        f" start_day: {s['start_day']}, end_day: {s['end_day']}"
        for s in stages
    )
    prompt = _BULK_PROMPT.format(crop_name=crop_name, stages_list=stages_list)

    if not api_key:
        logger.warning("GEMINI_API_KEY not set — skipping bulk LLM call for %s", crop_name)
        return [
            {**s, **{k: None for k in _STAGE_FALLBACK_KEYS}} for s in stages
        ]

    payload = {
        "system_instruction": {"parts": [{"text": _SYSTEM}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "maxOutputTokens": 8192,
            "temperature": 0.2,
            "responseMimeType": "application/json",
        },
    }

    try:
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                _API_URL.format(model=model, api_key=api_key),
                json=payload,
                headers={"content-type": "application/json"},
            )
            resp.raise_for_status()
    except (httpx.HTTPStatusError, httpx.RequestError) as e:
        logger.error("Gemini bulk call failed for %s: %s", crop_name, e)
        return [{**s, **{k: None for k in _STAGE_FALLBACK_KEYS}} for s in stages]

    try:
        raw = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        returned_stages = json.loads(raw).get("stages", [])
    except (KeyError, IndexError, json.JSONDecodeError) as e:
        logger.error("Failed to parse Gemini bulk response for %s: %s", crop_name, e)
        return [{**s, **{k: None for k in _STAGE_FALLBACK_KEYS}} for s in stages]

    # Merge returned data back onto original stage dicts (by position)
    result = []
    for i, orig in enumerate(stages):
        merged = {**orig, **{k: None for k in _STAGE_FALLBACK_KEYS}}
        if i < len(returned_stages):
            ret = returned_stages[i]
            for k in _STAGE_FALLBACK_KEYS:
                merged[k] = ret.get(k) or None
        result.append(merged)

    logger.info("generate_all_crop_knowledge | crop=%s | %d stages returned", crop_name, len(returned_stages))
    return result


async def generate_all_translations(
    *, crop_name: str, rows: list[dict], language_code: str, api_key: str, model: str,
) -> list[dict]:
    """
    Single Gemini call → translations for ALL stages of a crop in one language.

    `rows` must have keys: uid, main_stage, sub_stage_name,
                           susceptible_pests, pest_management,
                           susceptible_diseases, disease_management
    Returns list of dicts with knowledge_uid + the six local-text fields.
    """
    if language_code == "en":
        return []

    lang_name = _LANGUAGE_NAMES.get(language_code, language_code)

    stages_input = [
        {
            "knowledge_uid":      row["uid"],
            "main_stage":         row.get("main_stage", ""),
            "sub_stage_name":     row.get("sub_stage_name", ""),
            "crop_name":          crop_name,
            "susceptible_pests":  row.get("susceptible_pests") or "",
            "pest_management":    row.get("pest_management") or "",
            "susceptible_diseases": row.get("susceptible_diseases") or "",
            "disease_management": row.get("disease_management") or "",
        }
        for row in rows
    ]

    prompt = _BULK_TRANSLATE_PROMPT.format(
        language_name=lang_name,
        language_code=language_code,
        n=len(stages_input),
        stages_json=json.dumps(stages_input, ensure_ascii=False, indent=2),
    )

    if not api_key:
        logger.warning("GEMINI_API_KEY not set — skipping bulk translation for %s", language_code)
        return []

    payload = {
        "system_instruction": {"parts": [{"text": _SYSTEM}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "maxOutputTokens": 8192,
            "temperature": 0.2,
            "responseMimeType": "application/json",
        },
    }

    try:
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                _API_URL.format(model=model, api_key=api_key),
                json=payload,
                headers={"content-type": "application/json"},
            )
            resp.raise_for_status()
    except (httpx.HTTPStatusError, httpx.RequestError) as e:
        logger.error("Gemini bulk translation failed for %s lang=%s: %s", crop_name, language_code, e)
        return []

    try:
        raw = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        returned = json.loads(raw).get("stages", [])
    except (KeyError, IndexError, json.JSONDecodeError) as e:
        logger.error("Failed to parse Gemini bulk translation for %s lang=%s: %s", crop_name, language_code, e)
        return []

    logger.info("generate_all_translations | crop=%s lang=%s | %d stages translated",
                crop_name, language_code, len(returned))
    return returned


async def translate_stage_knowledge(
    *, crop_name: str, phase_name: str, stage_name: str,
    pest_text: str, disease_text: str, env_text: str,
    language_code: str, api_key: str, model: str,
) -> dict:
    lang_name = _LANGUAGE_NAMES.get(language_code, language_code)
    prompt = _TRANSLATE_PROMPT.format(
        language_name=lang_name, language_code=language_code,
        crop_name=crop_name, phase_name=phase_name, stage_name=stage_name,
        pest_text=pest_text or "N/A",
        disease_text=disease_text or "N/A",
        env_text=env_text or "N/A",
    )
    return await _call_gemini(prompt, _TRANSLATE_FALLBACK, api_key, model)
