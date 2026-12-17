"""Server-side watch store: per-show progress + watchlist.

A single ``data/watch.json`` file holds two namespaces:

* ``progress``: ``{show_id_key: {season_key: {episode: {...}}}}`` — one entry
  per episode played across every season of a show, the unified "Watch
  together" history.
* ``watchlist``: a list of shows the user saved to "My List".
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Optional

from assistant.config import DATA_DIR

WATCH_FILE = DATA_DIR / "watch.json"

_lock = threading.Lock()


def _load() -> dict:
    try:
        with open(WATCH_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {"progress": {}, "watchlist": []}


def _save(data: dict) -> None:
    with open(WATCH_FILE, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)


def _show_key(anime: dict) -> str:
    return (anime.get("path") or anime.get("title") or "").strip() or "unknown"


def episode_progress(anime: dict, season: str, episode: int) -> dict:
    """Record that an episode of a show/season was opened (or fully watched)."""
    with _lock:
        data = _load()
        key = _show_key(anime)
        seasons = data["progress"].setdefault(key, {})
        eps = seasons.setdefault(season or "season1", {})
        prev = eps.get(str(episode), {})
        eps[str(episode)] = {
            "ep": episode,
            "starred": prev.get("starred", False),
            "watched": True,
            "ts": int(time.time()),
        }
        _save(data)
    return {"ok": True, "key": key}


def mark_episode(anime: dict, season: str, episode: int, watched: bool,
                 resume: float = 0.0, duration: float = 0.0) -> dict:
    """Update one episode's watched flag plus optional resume time."""
    with _lock:
        data = _load()
        key = _show_key(anime)
        seasons = data["progress"].setdefault(key, {})
        eps = seasons.setdefault(season or "season1", {})
        prev = eps.get(str(episode), {})
        eps[str(episode)] = {
            "ep": episode,
            "starred": prev.get("starred", False),
            "watched": bool(watched),
            "ts": int(time.time()),
        }
        if resume:
            eps[str(episode)]["resume"] = round(float(resume), 1)
        if duration:
            eps[str(episode)]["duration"] = round(float(duration), 1)
        _save(data)
    return {"ok": True, "key": key}


def show_progress(anime: dict) -> dict:
    with _lock:
        data = _load()
        return data["progress"].get(_show_key(anime), {})


def all_progress() -> dict:
    with _lock:
        return _load().get("progress", {})


def continue_watching() -> list:
    """Rows for the home Continue-watching rail, newest touch first.

    Only episodes explicitly marked ``watched`` count toward a row, so
    merely opening an episode doesn't push a show up the rail.
    """
    with _lock:
        progress = _load().get("progress", {})
        rows: list[dict] = []
        for key, seasons in progress.items():
            latest_ts = 0
            season_map: dict[str, list] = {}
            for sname, eps in seasons.items():
                if not isinstance(eps, dict):
                    continue
                watched_eps = [
                    e for e in eps.values()
                    if isinstance(e, dict) and e.get("watched") and e.get("ep")
                ]
                if watched_eps:
                    season_map[sname] = sorted(watched_eps, key=lambda e: e.get("ep", 0))
                    latest_ts = max(latest_ts, max(e.get("ts", 0) for e in watched_eps))
            if not season_map:
                continue
            rows.append({"key": key, "seasons": season_map, "ts": latest_ts})
        rows.sort(key=lambda r: r["ts"], reverse=True)
        return rows


def watchlist_add(anime: dict) -> dict:
    with _lock:
        data = _load()
        key = _show_key(anime)
        for item in data["watchlist"]:
            if item.get("key") == key:
                return {"ok": True, "added": False}
        data["watchlist"].insert(0, {
            "key": key,
            "title": anime.get("title") or key,
            "poster": anime.get("poster") or "",
            "path": anime.get("path") or "",
            "ts": int(time.time()),
        })
        _save(data)
    return {"ok": True, "added": True}


def watchlist_remove(key: str) -> dict:
    with _lock:
        data = _load()
        before = len(data["watchlist"])
        data["watchlist"] = [i for i in data["watchlist"] if i.get("key") != key]
        _save(data)
    return {"ok": True, "removed": before != len(data["watchlist"])}


def watchlist() -> list:
    with _lock:
        return list(_load().get("watchlist", []))