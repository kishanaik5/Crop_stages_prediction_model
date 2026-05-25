import csv
import re
from datetime import date, timedelta
from functools import lru_cache


# ── crop name aliases ─────────────────────────────────────────────────────────
# Maps app-side crop identifiers (lowercase) → canonical CSV crop names.
# Handles formats like "bajra_(pearl_millet)" or simple local names.
_CROP_ALIASES: dict[str, str] = {
    # Pearl Millet / Bajra
    "bajra":                   "Pearl Millet",
    "bajra_(pearl_millet)":    "Pearl Millet",
    "pearl millet":            "Pearl Millet",
    # Sorghum / Jowar
    "jowar":                   "Sorghum",
    "jowar_(sorghum)":         "Sorghum",
    # Maize
    "maize_(corn)":            "Maize",
    "corn":                    "Maize",
    # Groundnut
    "groundnut_(peanut)":      "Groundnut",
    "peanut":                  "Groundnut",
    # Rice / Paddy
    "paddy":                   "Rice",
    "rice_(paddy)":            "Rice",
    # Ragi / Finger millet
    "ragi":                    "Ragi",
    "finger millet":           "Ragi",
    "ragi_(finger_millet)":    "Ragi",
    # Tur Dhal / Pigeon pea
    "tur":                     "Tur Dhal",
    "tur_dhal":                "Tur Dhal",
    "pigeon pea":              "Tur Dhal",
    "red gram":                "Tur Dhal",
    # Others
    "chilli_(red_pepper)":     "Chilli",
    "chili":                   "Chilli",
    "red pepper":              "Chilli",
    "orange":                  "Oranges",
    "citrus":                  "Oranges",
    "betel nut":               "Arecanut",
    "areca nut":               "Arecanut",
    "arecanut_(betel_nut)":    "Arecanut",
    "black pepper":            "Pepper",
    "pepper_(black_pepper)":   "Pepper",
    "sunflower_(helianthus)":  "Sunflower",
    "soybean_(soya)":          "Soybean",
    "soya":                    "Soybean",
    "sugarcane_(ganna)":       "Sugarcane",
    "ganna":                   "Sugarcane",
}


def _resolve_crop_key(name: str, data: dict) -> str | None:
    """Return the exact key from `data` that matches `name`, using aliases + partial match."""
    lo = name.strip().lower()
    # 1. Direct case-insensitive match
    direct = next((k for k in data if k.lower() == lo), None)
    if direct:
        return direct
    # 2. Alias lookup
    canonical = _CROP_ALIASES.get(lo)
    if canonical:
        matched = next((k for k in data if k.lower() == canonical.lower()), None)
        if matched:
            return matched
    # 3. Partial match — CSV key is a substring of the provided name or vice versa
    for k in data:
        if k.lower() in lo or lo in k.lower():
            return k
    return None


# ── helpers ──────────────────────────────────────────────────────────────────

def _norm(text: str) -> str:
    """Normalize encoding artifacts (latin-1 en-dash \\x96) and unicode dashes to ASCII -."""
    return (
        text.replace("\x96", "-")
            .replace("\x97", "-")
            .replace("–", "-")
            .replace("—", "-")
    )


def _extract_day_range(text: str) -> tuple[int, int] | None:
    """
    Parse (start_day, end_day) from stage text.
    Handles formats:
      (0-20 days)   (20-50 days)   (1 to 14 DAS)
      (0-35/45 days)  (110-130+ days)  (80-110 days)
    """
    t = _norm(text)

    # "X to Y days/DAS"
    m = re.search(r"(\d+)\s+to\s+(\d+)\s*(?:[+/]\d+)?\s*(?:DAS|days?)", t, re.IGNORECASE)
    if m:
        return int(m.group(1)), int(m.group(2))

    # "(X-Y/Z days)" or "(X-Y+ days)"
    m = re.search(r"(\d+)\s*-\s*(\d+)(?:[/+]\d*)?\s*(?:DAS|days?)", t, re.IGNORECASE)
    if m:
        return int(m.group(1)), int(m.group(2))

    # "X+ days" — open-ended: extend by 30
    m = re.search(r"(\d+)\s*[+]\s*(?:DAS|days?)", t, re.IGNORECASE)
    if m:
        s = int(m.group(1))
        return s, s + 30

    return None


def _clean_name(text: str) -> str:
    """Extract a short readable name from the full stage description line."""
    t = _norm(text)
    # Drop day-range parenthetical: "(0-20 days)"
    t = re.sub(r"\([^)]*(?:days?|DAS)[^)]*\)", "", t, flags=re.IGNORECASE)
    # Drop inline day text: "15 to 39 DAS"
    t = re.sub(r"\d+\s*(?:-|to)\s*\d+[^,;:(]*(?:DAS|days?)", "", t, flags=re.IGNORECASE)
    # Drop stage code prefix like "Stage I:", "Stage R5:", "1. ", "R1 "
    t = re.sub(r"^(?:Stage\s+[IVXLCR\d]+\s*[:\-]\s*|R\d+[-–]?R?\d*\s*[:(]?\s*|\d+\.\s*)", "", t)
    # Trim at colon (description follows)
    t = re.sub(r":.*", "", t)
    return t.strip(" .,;-")


# ── CSV loader ────────────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def _load(path: str) -> dict:
    """
    Returns nested structure:
    {
      "Rice": {
        "main_stages": [
          {
            "name": "Vegetative Phase",
            "sub_stages": [
              {
                "name": "Germination & Seedling",
                "start_day": 0,
                "end_day": 20,
                "pest_susceptibility": "...",
                "pest_factors": "...",
                "pest_management": "...",
                "disease_susceptibility": "...",
                "disease_factors": "...",
                "disease_management": "..."
              }, ...
            ]
          }, ...
        ]
      }, ...
    }
    """
    result: dict = {}
    current_crop: str | None = None
    current_main: dict | None = None

    with open(path, encoding="latin-1", newline="") as f:
        rows = list(csv.reader(f))

    for row in rows:
        while len(row) < 9:
            row.append("")

        if row[0].strip() == "Sl,No":
            continue

        if row[1].strip():
            current_crop = row[1].strip()
            current_main = None
            result.setdefault(current_crop, {"main_stages": []})

        if not current_crop:
            continue

        stage_text = row[2].strip()
        if not stage_text:
            continue

        day_range = _extract_day_range(stage_text)

        if day_range:
            # ── sub-stage with a day range ─────────────────────────────
            start_day, end_day = day_range

            # If no parent phase yet, create a default
            if current_main is None:
                current_main = {"name": "Growth Stages", "sub_stages": []}
                result[current_crop]["main_stages"].append(current_main)

            current_main["sub_stages"].append({
                "name": _clean_name(stage_text) or stage_text[:60],
                "start_day": start_day,
                "end_day": end_day,
                "pest_susceptibility": row[3].strip() or None,
                "pest_factors": row[4].strip() or None,
                "pest_management": row[5].strip() or None,
                "disease_susceptibility": row[6].strip() or None,
                "disease_factors": row[7].strip() or None,
                "disease_management": row[8].strip() or None,
            })

        else:
            # ── main phase / grouping header ───────────────────────────
            raw = _norm(stage_text)
            # clean numbering "1. Vegetative Phase (...)"
            name = re.sub(r"^\d+\.\s*", "", raw)
            name = re.sub(r"\([^)]+\)", "", name).strip(" .,;-") or raw[:60]

            current_main = {"name": name, "sub_stages": []}
            result[current_crop]["main_stages"].append(current_main)

    # Drop empty phase groups
    for crop in result:
        result[crop]["main_stages"] = [
            ms for ms in result[crop]["main_stages"] if ms["sub_stages"]
        ]

    return result


# ── public API ────────────────────────────────────────────────────────────────

def get_stage_timeline(
    crop_name: str,
    sowing_date: date | None,
    today: date,
    dashboard_path: str,
) -> dict | None:
    """
    Returns the full sub-stage timeline for a crop anchored on sowing_date.

    Each stage entry:
      flag        : 1 = completed (today past end_date), 0 = current or upcoming
      is_current  : True for the one sub-stage today falls inside
      stage_start / stage_end : ISO date strings (null if sowing_date unknown)

    Returns None if the crop has no day-range data in the dashboard.
    """
    try:
        data = _load(dashboard_path)
    except FileNotFoundError:
        return None

    matched = _resolve_crop_key(crop_name, data)
    if not matched or not data[matched].get("main_stages"):
        return None

    crop_data = data[matched]
    days_since_sowing = (today - sowing_date).days if sowing_date else None

    stages: list[dict] = []
    current_sub_stage: str | None = None

    for main_stage in crop_data["main_stages"]:
        for sub in main_stage["sub_stages"]:
            if sowing_date:
                s_date = sowing_date + timedelta(days=sub["start_day"])
                e_date = sowing_date + timedelta(days=sub["end_day"])
                is_completed = today > e_date
                is_current = s_date <= today <= e_date
                flag = 1 if is_completed else 0
                stage_start = s_date.isoformat()
                stage_end = e_date.isoformat()
            else:
                # No sowing date — show structure without dates
                is_completed = False
                is_current = False
                flag = 0
                stage_start = None
                stage_end = None

            if is_current and current_sub_stage is None:
                current_sub_stage = sub["name"]

            stages.append({
                "flag": flag,
                "main_stage": main_stage["name"],
                "stage_name": sub["name"],
                "start_day": sub["start_day"],
                "end_day": sub["end_day"],
                "stage_start": stage_start,
                "stage_end": stage_end,
                "is_current": is_current,
                "pest_susceptibility": sub["pest_susceptibility"],
                "pest_management": sub["pest_management"],
                "disease_susceptibility": sub["disease_susceptibility"],
                "disease_management": sub["disease_management"],
            })

    return {
        "current_sub_stage": current_sub_stage,
        "days_since_sowing": days_since_sowing,
        "stages": stages,
    }


def list_supported_crops(dashboard_path: str) -> list[str]:
    try:
        data = _load(dashboard_path)
        return sorted(
            crop for crop, v in data.items()
            if v["main_stages"]
        )
    except FileNotFoundError:
        return []


def get_crop_stages(crop_name: str, dashboard_path: str) -> dict | None:
    """
    Returns nested phase → sub-stage structure for a crop (used for dropdowns).

    Shape: {crop, phases: [{phase_name, sub_stages: [{name, start_day, end_day}]}]}
    """
    try:
        data = _load(dashboard_path)
    except FileNotFoundError:
        return None

    matched = _resolve_crop_key(crop_name, data)
    if not matched or not data[matched].get("main_stages"):
        return None

    phases = []
    for ms in data[matched]["main_stages"]:
        phases.append({
            "phase_name": ms["name"],
            "sub_stages": [
                {
                    "name":      s["name"],
                    "start_day": s["start_day"],
                    "end_day":   s["end_day"],
                }
                for s in ms["sub_stages"]
            ],
        })

    return {"crop": matched, "phases": phases}
