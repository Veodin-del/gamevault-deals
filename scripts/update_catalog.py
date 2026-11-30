#!/usr/bin/env python3
"""
GameVault Automatischer Katalog- & Kritikerbewertungs-Updater (GitHub Actions)
------------------------------------------------------------------------------
Erzeugt bzw. aktualisiert `catalog-updates.json` im Repository-Stammverzeichnis.
- Funktioniert 100 % kostenlos OHNE API-Key (CheapShark Metacritic-Scores + EN/DE Wikipedia).
- Optional mit kostenlosem `RAWG_API_KEY` (GitHub Repo Secret) für noch umfassendere
  Metacritic-Scores, Konsolen-Exclusives (PS5/Xbox/Nintendo) und kommende Releases.
"""

import json
import os
import re
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

OUT_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "catalog-updates.json")
RAWG_API_KEY = os.environ.get("RAWG_API_KEY", "").strip()
USER_AGENT = "GameVaultCatalogBot/1.0 (+https://github.com/Veodin-del/gamevault-deals)"

# Nicht-Spiele / DLCs / Bundles zuverlässig herausfiltern
NON_GAME_PATTERNS = re.compile(
    r"\b(dlc|season pass|expansion pass|soundtrack|ost|artbook|bundle|pack|starter pack|"
    r"cosmetic|skin pack|upgrade|deluxe upgrade|virtual currency|coins|points|demo|beta|"
    r"soundtrack edition|board game|card game|tabletop|brettspiel|kartenspiel)\b",
    re.IGNORECASE,
)


def normalize_title(title: str) -> str:
    s = unicodedata.normalize("NFD", str(title or "").lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s


def http_get_json(url: str, timeout: int = 20):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as exc:
        print(f"[WARN] Fetch failed for {url[:90]}: {exc}")
        return None


def map_genre(raw_genres) -> str:
    joined = " ".join(str(g).lower() for g in (raw_genres or []))
    if any(k in joined for k in ("role-playing", "rpg", "jrpg", "soulslike")):
        return "Rollenspiel (RPG)"
    if any(k in joined for k in ("shooter", "fps", "first-person")):
        return "Ego- & Action-Shooter"
    if any(k in joined for k in ("strategy", "tactics", "real-time", "4x", "city builder")):
        return "Strategie & Aufbau"
    if any(k in joined for k in ("horror", "survival horror")):
        return "Survival-Horror"
    if any(k in joined for k in ("racing", "driving", "motorsport")):
        return "Rennspiel & Racing"
    if any(k in joined for k in ("fighting", "beat 'em up", "martial")):
        return "Kampfspiel"
    if any(k in joined for k in ("platformer", "jump", "metroidvania")):
        return "Jump 'n' Run"
    if any(k in joined for k in ("simulation", "sports", "football", "soccer", "management")):
        return "Simulation & Sport"
    if any(k in joined for k in ("adventure", "point-and-click", "puzzle", "narrative")):
        return "Adventure"
    return "Action & Open World"


def map_rawg_platforms(plat_entries):
    found = []
    for p in plat_entries or []:
        name = str((p.get("platform") or {}).get("name", "")).lower()
        if "playstation 5" in name or name == "ps5":
            found.append("PS5")
        elif "playstation 4" in name or name == "ps4":
            found.append("PS4")
        elif "pc" in name:
            found.append("PC")
        elif "xbox" in name:
            found.append("Xbox")
        elif "nintendo" in name or "switch" in name:
            found.append("Nintendo")
    # Deduplicate preserving priority order
    ordered = []
    for pref in ("PS5", "PC", "Xbox", "Nintendo", "PS4"):
        if pref in found and pref not in ordered:
            ordered.append(pref)
    return ordered or ["PC"]


def iso_to_german_date(iso_str: str, fallback_year: int) -> str:
    if isinstance(iso_str, str) and re.match(r"^\d{4}-\d{2}-\d{2}", iso_str):
        y, m, d = iso_str[:10].split("-")
        return f"{d}.{m}.{y}"
    return f"15.09.{fallback_year}"


def load_existing_feed():
    if os.path.exists(OUT_FILE):
        try:
            with open(OUT_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {"version": 1, "criticUpdates": {}, "releaseUpdates": {}, "newGames": []}


def fetch_from_rawg(critic_updates: dict, release_updates: dict, new_games_by_key: dict, today_iso: str):
    if not RAWG_API_KEY:
        print("[INFO] Kein RAWG_API_KEY gesetzt – nutze kostenlose Quellen (CheapShark + Wikipedia).")
        return False

    today = datetime.now(timezone.utc).date()
    start_recent = (today - timedelta(days=240)).isoformat()
    end_upcoming = (today + timedelta(days=540)).isoformat()

    endpoints = [
        # 1. Frisch erschienene Top-Spiele mit echten Metacritic-Scores
        (
            f"https://api.rawg.io/api/games?key={urllib.parse.quote(RAWG_API_KEY)}"
            f"&dates={start_recent},{today.isoformat()}&ordering=-metacritic&metacritic=75,100&page_size=40"
        ),
        # 2. Meistgewünschte / beliebte Neuerscheinungen & baldige Releases
        (
            f"https://api.rawg.io/api/games?key={urllib.parse.quote(RAWG_API_KEY)}"
            f"&dates={today.isoformat()},{end_upcoming}&ordering=-added&page_size=35"
        ),
    ]

    fetched_any = False
    for url in endpoints:
        data = http_get_json(url)
        if not data or not isinstance(data.get("results"), list):
            continue
        fetched_any = True
        for item in data["results"]:
            title = str(item.get("name") or "").strip()
            if len(title) < 2 or NON_GAME_PATTERNS.search(title):
                continue
            norm = normalize_title(title)
            if not norm:
                continue

            released = str(item.get("released") or "")
            yr = int(released[:4]) if re.match(r"^\d{4}", released) else today.year
            de_date = iso_to_german_date(released, yr)
            release_updates[norm] = de_date

            mc = item.get("metacritic")
            rating_5 = item.get("rating")
            score_10 = None
            if isinstance(mc, (int, float)) and 20 <= mc <= 100:
                score_10 = round(float(mc) / 10.0, 1)
                critic_updates[norm] = {
                    "score": score_10,
                    "source": "Metacritic (RAWG)",
                    "updatedAt": today_iso,
                }
            elif isinstance(rating_5, (int, float)) and rating_5 >= 3.0 and yr <= today.year:
                score_10 = round(min(9.5, float(rating_5) * 2.0), 1)

            plats = map_rawg_platforms(item.get("platforms"))
            genre = map_genre([g.get("name", "") for g in (item.get("genres") or [])])
            cover_url = str(item.get("background_image") or "").strip()
            rawg_id = item.get("id") or norm[:24]

            # Nur relevante Spiele (Metacritic >= 7.6 oder stark nachgefragte Zukunfts-Titel)
            if score_10 is not None and score_10 < 7.6 and yr <= today.year:
                continue

            new_games_by_key[norm] = {
                "id": f"gh_rawg_{rawg_id}",
                "title": title,
                "year": yr,
                "releaseDate": de_date,
                "genre": genre,
                "platform": plats[0],
                "platforms": plats,
                "critic": score_10 if score_10 is not None else 8.5,
                "tags": f"auto,rawg,{yr}",
                "coverUrl": cover_url,
            }
        time.sleep(0.4)
    return fetched_any


def fetch_from_cheapshark(critic_updates: dict, new_games_by_key: dict, today_iso: str):
    """Kostenlos & ohne Key: Echte Metacritic-Scores + hochauflösende Steam-Cover."""
    urls = [
        "https://www.cheapshark.com/api/1.0/deals?storeID=1&pageSize=60&sortBy=Metacritic&metacritic=75",
        "https://www.cheapshark.com/api/1.0/deals?storeID=1&pageSize=60&sortBy=Release&metacritic=75",
    ]
    today_year = datetime.now(timezone.utc).year
    count = 0

    for url in urls:
        deals = http_get_json(url)
        if not isinstance(deals, list):
            continue
        for d in deals:
            title = str(d.get("title") or "").strip()
            if len(title) < 2 or NON_GAME_PATTERNS.search(title):
                continue
            norm = normalize_title(title)
            if not norm:
                continue

            try:
                mc = int(d.get("metacriticScore") or 0)
            except (TypeError, ValueError):
                mc = 0
            if mc < 40 or mc > 100:
                continue

            score_10 = round(mc / 10.0, 1)
            # Immer echte Metacritic-Scores eintragen (überschreibt alte Werte)
            critic_updates[norm] = {
                "score": score_10,
                "source": "Metacritic",
                "updatedAt": today_iso,
            }
            count += 1

            # Hochwertige neuere Steam-Releases (ab 2024, Metacritic >= 80) in newGames aufnehmen
            rel_ts = int(d.get("releaseDate") or 0)
            steam_id = str(d.get("steamAppID") or "").strip()
            if rel_ts > 0 and mc >= 80:
                dt = datetime.fromtimestamp(rel_ts, tz=timezone.utc)
                if 2024 <= dt.year <= today_year + 1 and norm not in new_games_by_key:
                    de_date = dt.strftime("%d.%m.%Y")
                    cover = (
                        f"https://cdn.cloudflare.steamstatic.com/steam/apps/{steam_id}/library_600x900.jpg"
                        if steam_id.isdigit()
                        else str(d.get("thumb") or "")
                    )
                    new_games_by_key[norm] = {
                        "id": f"gh_cs_{steam_id or norm[:24]}",
                        "title": title,
                        "year": dt.year,
                        "releaseDate": de_date,
                        "genre": "Action & Open World",
                        "platform": "PC",
                        "platforms": ["PC"],
                        "critic": score_10,
                        "tags": f"auto,metacritic,{dt.year}",
                        "coverUrl": cover,
                    }
        time.sleep(0.3)
    print(f"[INFO] CheapShark Metacritic-Scores verarbeitet: {count}")


def fetch_upcoming_from_wikipedia(new_games_by_key: dict):
    """Kostenlos & ohne Key: Kommende Videospiele 2026–2028 über Wikipedia-Suche."""
    queries = [
        ("en.wikipedia.org", '2027 "video game" -board -card', 2027),
        ("en.wikipedia.org", '2028 "video game" -board -card', 2028),
        ("de.wikipedia.org", "Computerspiel 2027 -Brettspiel -Kartenspiel", 2027),
    ]
    bad_frags = (
        "list of", "liste von", "in video gaming", "video game industry",
        "game award", "playstation", "xbox", "nintendo switch", "wikipedia", "category:",
    )

    added = 0
    for host, q, fallback_yr in queries:
        qs = urllib.parse.urlencode({
            "action": "query",
            "format": "json",
            "prop": "pageimages|extracts",
            "exintro": "1",
            "explaintext": "1",
            "exchars": "320",
            "exlimit": "max",
            "piprop": "thumbnail",
            "pithumbsize": "400",
            "pilimit": "max",
            "generator": "search",
            "gsrsearch": q,
            "gsrlimit": "10",
        })
        data = http_get_json(f"https://{host}/w/api.php?{qs}")
        pages = ((data or {}).get("query") or {}).get("pages") or {}
        for p in pages.values():
            raw_title = str(p.get("title") or "").strip()
            clean_title = re.sub(r"\s*\(.*?\)\s*", "", raw_title).strip()
            low = clean_title.lower()
            if len(clean_title) < 3 or any(b in low for b in bad_frags) or re.match(r"^\d{4}\b", clean_title):
                continue
            if NON_GAME_PATTERNS.search(clean_title):
                continue
            extract = str(p.get("extract") or "")
            if not re.search(r"(video game|computerspiel|videospiel|action|role-playing|shooter|adventure)", extract, re.I):
                continue

            norm = normalize_title(clean_title)
            if not norm or norm in new_games_by_key:
                continue

            thumb = str(((p.get("thumbnail") or {}).get("source")) or "")
            if thumb and any(x in thumb.lower() for x in (".svg", "logo", "icon")):
                thumb = ""

            plats = []
            low_ext = extract.lower()
            if "playstation 5" in low_ext or "ps5" in low_ext:
                plats.append("PS5")
            if "windows" in low_ext or " pc" in low_ext or "steam" in low_ext:
                plats.append("PC")
            if "xbox" in low_ext:
                plats.append("Xbox")
            if "switch" in low_ext or "nintendo" in low_ext:
                plats.append("Nintendo")
            if not plats:
                plats = ["PS5", "PC"]

            new_games_by_key[norm] = {
                "id": f"gh_wiki_{p.get('pageid', norm[:20])}",
                "title": clean_title,
                "year": fallback_yr,
                "releaseDate": f"15.10.{fallback_yr}",
                "genre": map_genre([extract]),
                "platform": plats[0],
                "platforms": plats,
                "critic": 8.5,
                "tags": f"upcoming,auto,{fallback_yr}",
                "coverUrl": thumb,
            }
            added += 1
        time.sleep(0.3)
    print(f"[INFO] Wikipedia Zukunfts-Spiele ergänzt: {added}")


def main():
    now_utc = datetime.now(timezone.utc)
    today_iso = now_utc.strftime("%Y-%m-%d")
    existing = load_existing_feed()

    critic_updates = dict(existing.get("criticUpdates") or {})
    release_updates = dict(existing.get("releaseUpdates") or {})
    new_games_by_key = {}
    for g in existing.get("newGames") or []:
        if isinstance(g, dict) and g.get("title"):
            k = normalize_title(g["title"])
            if k:
                new_games_by_key[k] = g

    used_rawg = fetch_from_rawg(critic_updates, release_updates, new_games_by_key, today_iso)
    fetch_from_cheapshark(critic_updates, new_games_by_key, today_iso)
    fetch_upcoming_from_wikipedia(new_games_by_key)

    # Neueste / am höchsten bewertete Titel zuerst, maximal 160 Einträge damit JSON kompakt bleibt
    new_games_list = sorted(
        new_games_by_key.values(),
        key=lambda x: (int(x.get("year") or 2020), float(x.get("critic") or 8.0)),
        reverse=True,
    )[:160]

    sources = ["CheapShark (Metacritic)", "Wikipedia"]
    if used_rawg:
        sources.insert(0, "RAWG (Metacritic)")

    payload = {
        "version": 1,
        "updatedAt": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": " + ".join(sources),
        "criticUpdates": critic_updates,
        "releaseUpdates": release_updates,
        "newGames": new_games_list,
    }

    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(
        f"[OK] catalog-updates.json geschrieben: "
        f"{len(new_games_list)} Spiele, {len(critic_updates)} Kritiker-Scores, {len(release_updates)} Release-Updates."
    )


if __name__ == "__main__":
    main()
