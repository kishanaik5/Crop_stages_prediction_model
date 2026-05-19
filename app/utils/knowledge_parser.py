"""
Converts flat-text CSV/LLM knowledge fields into the structured response
shapes expected by the pest and disease dashboard endpoints.
"""

import re

_CLIMATIC_KEYWORDS = {
    "humidity", "temperature", "rain", "rainfall", "sunlight",
    "weather", "wind", "drought", "cloud", "season", "moisture",
}

_MGMT_SPLIT = re.compile(
    r"\b(Cultural|Biological|Chemical)\s*:", re.IGNORECASE
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def parse_susceptibility(raw: str | None) -> list[dict]:
    """'Stem borer, BPH, Leaf folder' → [{name, severity, monitoring_note}]"""
    if not raw:
        return []
    items = []
    for name in raw.split(","):
        name = name.strip(" .*-\n")
        if not name:
            continue
        # Rough severity hint from name keywords
        severity = "critical" if any(k in name.lower() for k in ("borer", "hopper", "blast", "blight")) else "moderate"
        items.append({
            "name": name,
            "severity": severity,
            "monitoring_note": f"Monitor crop for {name} incidence.",
        })
    return items


def parse_risk_factors(raw: str | None) -> tuple[list[dict], str | None]:
    """
    Split a comma-separated risk-factor string into:
      contributing_factors  → [{title, description}]  (agronomic / field-level)
      climatic_triggers     → str                      (weather-related items joined)
    """
    if not raw:
        return [], None

    agronomic, climatic = [], []
    for item in raw.split(","):
        item = item.strip(" .*-\n")
        if not item:
            continue
        if any(kw in item.lower() for kw in _CLIMATIC_KEYWORDS):
            climatic.append(item)
        else:
            agronomic.append(item)

    factors = [{"title": f, "description": f} for f in agronomic]
    triggers = "; ".join(climatic) if climatic else None
    return factors, triggers


def parse_management(raw: str | None) -> dict:
    """
    Split 'Cultural: ... Biological: ... Chemical: ...' text into three lists.
    Falls back to putting everything in cultural_ecological if no headers found.
    """
    empty = {"cultural_ecological": [], "biological_mechanical": [], "judicious_chemical": []}
    if not raw:
        return empty

    parts = _MGMT_SPLIT.split(raw)

    if len(parts) == 1:
        # No section headers — put whole text as bullet points
        lines = [s.strip() for s in _SENTENCE_SPLIT.split(raw.strip()) if len(s.strip()) > 8]
        return {**empty, "cultural_ecological": lines}

    result = dict(empty)
    current = None
    for part in parts:
        lower = part.strip().lower()
        if lower == "cultural":
            current = "cultural_ecological"
        elif lower == "biological":
            current = "biological_mechanical"
        elif lower == "chemical":
            current = "judicious_chemical"
        elif current:
            sentences = [s.strip().rstrip(".") for s in _SENTENCE_SPLIT.split(part.strip()) if len(s.strip()) > 8]
            result[current].extend(sentences)
    return result


def row_to_pest(row: dict) -> dict:
    """Convert a DB/CSV row dict into the structured pest dashboard dict."""
    susc = parse_susceptibility(row.get("susceptible_pests"))
    factors, triggers = parse_risk_factors(row.get("pest_risk_factors"))
    mgmt = parse_management(row.get("pest_management"))
    return {
        "susceptibility":      susc,
        "contributing_factors": factors,
        "climatic_triggers":   triggers,
        "management":          mgmt,
    }


def row_to_disease(row: dict) -> dict:
    """Convert a DB/CSV row dict into the structured disease dashboard dict."""
    susc = parse_susceptibility(row.get("susceptible_diseases"))
    factors, triggers = parse_risk_factors(row.get("disease_risk_factors"))
    mgmt = parse_management(row.get("disease_management"))
    return {
        "susceptibility":      susc,
        "contributing_factors": factors,
        "climatic_triggers":   triggers,
        "management":          mgmt,
    }
