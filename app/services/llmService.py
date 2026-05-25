"""
Calls Gemini to generate or translate crop-stage knowledge.
Output shapes match the crop_stage_knowledge table column format.
"""

import asyncio
import json
import logging

import httpx

logger = logging.getLogger(__name__)

_API_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}"
    ":generateContent?key={api_key}"
)

_SYSTEM = (
    "You are an experienced agronomist advising small and marginal Indian farmers. "
    "Write every response in simple, everyday language that any farmer can easily understand — "
    "avoid scientific jargon, Latin pest names, and complex chemical terms. "
    "Use the common local names for pests and diseases. "
    "Keep advice practical, short, and actionable. "
    "End each piece of advice with a clear, complete sentence. "
    "Return ONLY a valid JSON object — no prose, no markdown fences."
)

_STAGE_FALLBACK_KEYS = (
    "susceptible_pests", "pest_risk_factors", "pest_management",
    "susceptible_diseases", "disease_risk_factors", "disease_management",
)

# ── single-stage pest / disease (kept as fallback) ────────────────────────────

_PROMPT = """\
Crop      : {crop_name}
Phase     : {main_stage}
Sub-stage : {sub_stage_name}  (day {start_day}–{end_day} after sowing)

Write advice that a farmer with no formal education can read and act on immediately.
Use simple words and the common names farmers use in India for pests and diseases.
Do not use Latin names or chemical compound names — say "neem spray" not "azadirachtin".

Return JSON with exactly these six string keys:

{{
  "susceptible_pests":    "<comma-separated common pest names a farmer would recognise at this stage>",
  "pest_risk_factors":    "<simple field or weather conditions that bring these pests, e.g. 'waterlogged soil', 'hot dry days'>",
  "pest_management":      "Field care: <simple cultural steps>. Natural control: <neem, predator insects, etc.>. Spray if needed: <generic spray advice in plain words>.",
  "susceptible_diseases": "<comma-separated common disease names a farmer would recognise at this stage>",
  "disease_risk_factors": "<simple conditions that spread disease, e.g. 'too much moisture', 'dense sowing'>",
  "disease_management":   "Field care: <simple steps to reduce disease>. Natural control: <bio-based methods>. Spray if needed: <plain-language spray advice>."
}}

Be specific to {crop_name} during this sub-stage in Indian farming conditions.\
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
Translate the following Indian crop advisory into {language_name} ({language_code}).

Translation rules:
- Use simple, everyday words that a farmer in a village can easily understand.
- Use the common local names for pests, diseases, and crops that farmers already know.
- Keep advice short and actionable — one clear sentence per tip.
- Do not use scientific or Latin names. Do not use complex chemical terms.
- End each field with a complete, well-formed sentence.
- CRITICAL: Maintain the exact structure of the text (including commas and colons) as the original, just translating the words!

Return ONLY a JSON object with these keys:

{{
  "crop_name_local":      "<crop name as commonly called in {language_name}>",
  "phase_name_local":     "<growth phase name in simple {language_name}>",
  "stage_name_local":     "<sub-stage name in simple {language_name}>",
  "susceptible_pests":    "<translate comma-separated pests>",
  "pest_risk_factors":    "<translate risk factors>",
  "pest_management":      "<translate management text, preserving 'Cultural:', 'Biological:', 'Chemical:' markers if present>",
  "susceptible_diseases": "<translate comma-separated diseases>",
  "disease_risk_factors": "<translate risk factors>",
  "disease_management":   "<translate management text, preserving markers>"
}}

--- Source content ---
Crop        : {crop_name}
Phase       : {phase_name}
Sub-stage   : {stage_name}
Pests       : {susceptible_pests}
Pest Risks  : {pest_risk_factors}
Pest Mgmt   : {pest_management}
Diseases    : {susceptible_diseases}
Dis. Risks  : {disease_risk_factors}
Dis. Mgmt   : {disease_management}
"""

_TRANSLATE_FALLBACK = {
    "crop_name_local": None, "phase_name_local": None, "stage_name_local": None,
    "susceptible_pests": None, "pest_risk_factors": None, "pest_management": None,
    "susceptible_diseases": None, "disease_risk_factors": None, "disease_management": None,
}

# ── bulk translation (all stages in one call) ─────────────────────────────────

_BULK_TRANSLATE_PROMPT = """\
Translate all the following crop advisory stages into {language_name} ({language_code}).

Translation rules (apply to every stage):
- Use simple, everyday words that a farmer in a village can easily understand.
- Use the common local names for pests, diseases, and crops that farmers already know.
- Keep advice short and actionable — one clear sentence per tip.
- Do not use scientific or Latin names. Do not use complex chemical terms.
- End each field with a complete, well-formed sentence.
- Copy the knowledge_uid exactly as given — do not change it.
- CRITICAL: Maintain the exact structure of the text (including commas and colons) as the original, just translating the words!

Return ONLY a JSON object:
{{
  "stages": [
    {{
      "knowledge_uid":        "<exact uid from input — do not change>",
      "crop_name_local":      "<crop name as commonly called in {language_name}>",
      "phase_name_local":     "<growth phase name in simple {language_name}>",
      "stage_name_local":     "<sub-stage name in simple {language_name}>",
      "susceptible_pests":    "<translate comma-separated pests>",
      "pest_risk_factors":    "<translate risk factors>",
      "pest_management":      "<translate management text, preserving markers>",
      "susceptible_diseases": "<translate comma-separated diseases>",
      "disease_risk_factors": "<translate risk factors>",
      "disease_management":   "<translate management text, preserving markers>"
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


# ── bulk generation: 1st call — get stage structure for any crop ──────────────

_STAGES_PROMPT = """\
Crop: {crop_name}

List all the main growth phases and their sub-stages for this crop in Indian farming conditions.
For each sub-stage, give the typical day range after sowing (start_day, end_day).

Return ONLY a JSON object:
{{
  "stages": [
    {{
      "main_stage": "<phase name, e.g. Vegetative Phase>",
      "sub_stage_name": "<sub-stage name, e.g. Seedling Establishment>",
      "start_day": <integer>,
      "end_day": <integer>
    }},
    ...
  ]
}}

Be specific to {crop_name} grown in India. Include all key stages from sowing to harvest.
"""


async def generate_crop_stages_structure(
    *, crop_name: str, api_key: str, model: str,
) -> list[dict]:
    """
    1st Gemini call: get the full stage structure (main_stage, sub_stage_name,
    start_day, end_day) for any crop not found in the local CSV.
    Returns a list of stage dicts.
    """
    if not api_key:
        logger.warning("GEMINI_API_KEY not set — cannot generate stage structure for %s", crop_name)
        return []

    prompt = _STAGES_PROMPT.format(crop_name=crop_name)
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
        raw = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        stages = json.loads(raw).get("stages", [])
        logger.info("generate_crop_stages_structure | crop=%s | %d stages returned from Gemini",
                    crop_name, len(stages))
        return stages
    except Exception as e:
        logger.error("generate_crop_stages_structure | failed for %s | %s", crop_name, e)
        return []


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


async def generate_crop_knowledge_per_stage(
    *, crop_name: str, stages: list[dict], api_key: str, model: str,
) -> list[dict]:
    """
    Parallel Gemini calls — two per sub-stage (pest/disease + env_conditions) — fired concurrently.

    Each individual call returns a small JSON (~150-200 tokens) so no truncation occurs.
    All calls across all stages fire at once via asyncio.gather.

    `stages` must have keys: main_stage, sub_stage_name, start_day, end_day
    Returns a list in the same order, each dict augmented with the six knowledge fields
    plus an `env_conditions` dict.
    """
    if not api_key:
        logger.warning("GEMINI_API_KEY not set — skipping per-stage LLM calls for %s", crop_name)
        return [{**s, **{k: None for k in _STAGE_FALLBACK_KEYS}, "env_conditions": None} for s in stages]

    async def _fetch_one(stage: dict) -> dict:
        knowledge, env = await asyncio.gather(
            generate_stage_knowledge(
                crop_name=crop_name,
                main_stage=stage["main_stage"],
                sub_stage_name=stage["sub_stage_name"],
                start_day=stage["start_day"],
                end_day=stage["end_day"],
                api_key=api_key,
                model=model,
            ),
            generate_env_conditions(
                crop_name=crop_name,
                main_stage=stage["main_stage"],
                sub_stage_name=stage["sub_stage_name"],
                start_day=stage["start_day"],
                end_day=stage["end_day"],
                api_key=api_key,
                model=model,
            ),
        )
        return {**stage, **knowledge, "env_conditions": env}

    results = await asyncio.gather(*(_fetch_one(s) for s in stages))
    logger.info("generate_crop_knowledge_per_stage | crop=%s | %d stages completed (pest+env)", crop_name, len(results))
    return list(results)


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
            "pest_risk_factors":  row.get("pest_risk_factors") or "",
            "pest_management":    row.get("pest_management") or "",
            "susceptible_diseases": row.get("susceptible_diseases") or "",
            "disease_risk_factors": row.get("disease_risk_factors") or "",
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
    susceptible_pests: str, pest_risk_factors: str, pest_management: str,
    susceptible_diseases: str, disease_risk_factors: str, disease_management: str,
    language_code: str, api_key: str, model: str,
) -> dict:
    lang_name = _LANGUAGE_NAMES.get(language_code, language_code)
    prompt = _TRANSLATE_PROMPT.format(
        language_name=lang_name, language_code=language_code,
        crop_name=crop_name, phase_name=phase_name, stage_name=stage_name,
        susceptible_pests=susceptible_pests or "N/A",
        pest_risk_factors=pest_risk_factors or "N/A",
        pest_management=pest_management or "N/A",
        susceptible_diseases=susceptible_diseases or "N/A",
        disease_risk_factors=disease_risk_factors or "N/A",
        disease_management=disease_management or "N/A",
    )
    return await _call_gemini(prompt, _TRANSLATE_FALLBACK, api_key, model)
