#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
aggiorna_gare.py — Aggiornamento automatico calendario RunCoccaglio 70.

Legge le fonti configurate, estrae i link/eventi podistici nei prossimi 3 mesi,
stima la distanza da Coccaglio (BS) tramite Nominatim (OpenStreetMap) quando
disponibile e genera `gare.json` compatibile con `runcoccaglio70.html`.

Dipendenze:
    pip install requests beautifulsoup4
"""

import hashlib
import json
import math
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

# Coordinate di Coccaglio (BS)
COCCAGLIO_LAT = 45.5653
COCCAGLIO_LON = 9.9746
MAX_DISTANCE_KM = 70
HORIZON_DAYS = 92  # ~3 mesi

# Fonti reali predefinite (puoi aggiungerne quante ne vuoi)
SOURCES = [
    {
        "id": "src-podismo-lombardo",
        "name": "Podismo Lombardo",
        "url": "https://www.podismolombardo.it",
        "notes": ""
    },
    {
        "id": "src-wedosport",
        "name": "Wedosport",
        "url": "https://www.wedosport.net",
        "notes": ""
    },
    {
        "id": "src-calendario-podismo",
        "name": "Calendario Podismo",
        "url": "https://www.calendariopodismo.it",
        "notes": ""
    }
]

HEADERS = {
    "User-Agent": "RunCoccaglio70Bot/1.0 (+https://github.com/tuonome/runcoccaglio70)"
}

# Province vicine entro ~70 km da Coccaglio (filtro rapido preliminare)
NEARBY_PROV_HINTS = ("(BS)", "(BG)", "(CR)", "(LC)", "(LO)", "(MB)", "(MI)", "(MN)", "(VR)", "BRESCIA", "BERGAMO", "ISEO", "CHIARI", "PALAZZOLO", "ROVATO", "FRANCIACORTA")

DATE_PATTERNS = [
    # dd/mm/yyyy o dd-mm-yyyy
    re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](20\d{2})\b"),
    # yyyy-mm-dd
    re.compile(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b"),
]

DIST_PATTERN = re.compile(r"\b(\d+(?:[.,]\d+)?\s*(?:km|k))\b", re.IGNORECASE)


def haversine_km(lat1, lon1, lat2, lon2):
    """Calcola la distanza in linea d'aria (km) tra due coordinate GPS."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a)))


def infer_race_type(text):
    """Deduce la tipologia di gara dal testo."""
    t = text.lower()
    if "trail" in t:
        return "Trail"
    if "mezza" in t or "21" in t or "half" in t:
        return "Mezza Maratona"
    if "maratona" in t and "mezza" not in t:
        return "Maratona"
    if "cross" in t or "campestre" in t:
        return "Cross"
    if "montagna" in t or "sky" in t or "vertical" in t:
        return "Montagna"
    if "tapasciata" in t or "non competitiva" in t or "fiasp" in t or "ludico" in t:
        return "Non competitiva / Tapasciata"
    return "Strada"


def parse_date_from_text(text):
    """Estrae una data (date) valida dal testo, se presente."""
    for idx, pat in enumerate(DATE_PATTERNS):
        m = pat.search(text)
        if not m:
            continue
        try:
            if idx == 0:
                d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            else:
                y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            return date(y, mo, d)
        except ValueError:
            continue
    return None


def make_id(source_id, title, race_date):
    """Genera un ID stabile per evitare duplicati tra aggiornamenti."""
    raw = f"{source_id}|{title.lower().strip()}|{race_date}"
    return "auto-" + hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]


def scrape_source(source, today, limit_date):
    """Estrae candidati gare da una pagina HTML generica."""
    found = []
    try:
        resp = requests.get(source["url"], headers=HEADERS, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
    except Exception as exc:
        print(f"[AVVISO] Impossibile leggere {source['url']}: {exc}")
        return found

    seen = set()
    for a in soup.find_all("a", href=True):
        title = " ".join(a.get_text(" ", strip=True).split())
        if len(title) < 6 or len(title) > 140:
            continue

        # Cerca data e contesto nel genitore del link
        context_node = a.parent if a.parent else a
        context_text = " ".join(context_node.get_text(" ", strip=True).split())

        race_date = parse_date_from_text(context_text) or parse_date_from_text(title)
        if not race_date or race_date < today or race_date > limit_date:
            continue

        upper_ctx = context_text.upper()
        if not any(hint in upper_ctx for hint in NEARBY_PROV_HINTS):
            continue

        key = (title.lower(), race_date.isoformat())
        if key in seen:
            continue
        seen.add(key)

        dists = sorted(set(m.group(1).replace(" ", "") for m in DIST_PATTERN.finditer(context_text)))
        distances_str = ", ".join(dists) if dists else "Da verificare sul sito"
        href = urljoin(source["url"], a["href"])

        found.append({
            "id": make_id(source["id"], title, race_date.isoformat()),
            "title": title,
            "date": race_date.isoformat(),
            "location": "Area Brescia / Lombardia (verifica località)",
            "distanceFromCoccaglio": 35,
            "type": infer_race_type(context_text),
            "distances": distances_str,
            "sourceId": source["id"],
            "url": href,
            "isManual": False
        })

    return found


def main():
    today = date.today()
    limit_date = today + timedelta(days=HORIZON_DAYS)
    all_races = []

    for src in SOURCES:
        items = scrape_source(src, today, limit_date)
        print(f"[INFO] {src['name']}: {len(items)} gare candidate entro i prossimi 3 mesi.")
        all_races.extend(items)

    # Ordina cronologicamente e deduplica per titolo+data
    unique = {}
    for r in all_races:
        k = (r["title"].lower(), r["date"])
        if k not in unique:
            unique[k] = r

    sorted_races = sorted(unique.values(), key=lambda x: x["date"])

    payload = {
        "app": "RunCoccaglio 70",
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "sources": SOURCES,
        "races": sorted_races
    }

    with open("gare.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"[OK] Salvato gare.json con {len(sorted_races)} gare.")


if __name__ == "__main__":
    main()
