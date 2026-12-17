"""NEMESIS memory — the persistent "learn mode" fact store.

Facts about the user are kept in ``assistant.config.MEMORY_FILE`` as a JSON
list of records: ``{id, category, fact, source, created}``. Auto-categorization
uses a keyword rule table; recall/forget use fuzzy matching via difflib.
"""
from __future__ import annotations

import difflib
import json
import os
import threading
from datetime import datetime
from typing import Any, Optional

from assistant.config import MEMORY_FILE, AppConfig
from assistant.util import get_logger

# Ordered keyword rules: the first matching category wins. Each category maps
# to a tuple of lower-cased phrases / words that suggest it.
_CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("preferences", ("favorite", "favourite", "like", "love", "enjoy", "prefer", "want")),
    ("dislikes", ("dislike", "hate", "don't like", "dont like", "can't stand", "cant stand")),
    ("food", ("food", "eat", "eating", "meal", "breakfast", "lunch", "dinner", "coffee", "tea", "pizza", "cook", "restaurant")),
    ("health", ("health", "doctor", "medicine", "medication", "allerg", "exercise", "workout", "sleep", "tired", "pain")),
    ("family", ("family", "mom", "dad", "mother", "father", "brother", "sister", "wife", "husband", "son", "daughter", "grandma", "grandpa")),
    ("work", ("work", "job", "boss", "meeting", "client", "office", "career", "project", "deadline", "salary")),
    ("school", ("school", "class", "teacher", "professor", "exam", "test", "homework", "study", "university", "college", "student", "grade")),
    ("pets", ("pet", "dog", "cat", "bird", "fish", "hamster", "rabbit", "puppy", "kitten")),
    ("location", ("live", "living", "address", "city", "town", "house", "apartment", "neighbor")),
    ("schedule", ("schedule", "appointment", "plan", "planning", "today", "tomorrow", "next week", "event")),
    ("hobbies", ("hobby", "hobbies", "play", "playing", "game", "gaming", "read", "reading", "movie", "music", "listen", "watch", "draw", "paint", "hike", "travel")),
    ("personal", ("birthday", "birthdate", "age", "born", "my name", "i'm", "i am", "gender", "married", "single")),
]


class Memory:
    """Thread-safe JSON-backed store of facts about the user."""

    def __init__(self, cfg: "AppConfig", logger: Optional[Any] = None):
        self._cfg = cfg
        self._logger = logger or get_logger("core.memory")
        self._lock = threading.RLock()
        self._learn_mode = bool(cfg.learn_mode)
        self._records: list[dict[str, Any]] = []
        self._next_id = 1
        self._load()

    # ------------------------------------------------------------------ load
    def _load(self) -> None:
        """Load memory.json if present: a list of records."""
        try:
            if not MEMORY_FILE.exists():
                return
            raw = json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                self._logger.warning("memory file is not a list; starting fresh")
                return
        except (OSError, ValueError) as exc:
            self._logger.warning("could not load memory file: %s", exc)
            return
        cleaned: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict) or not item.get("fact"):
                continue
            rec = {
                "id": item.get("id", self._next_id),
                "category": str(item.get("category", "other")),
                "fact": str(item.get("fact", "")),
                "source": str(item.get("source", "user")),
                "created": str(item.get("created", "")),
            }
            cleaned.append(rec)
            if isinstance(rec["id"], int):
                self._next_id = max(self._next_id, rec["id"] + 1)
        self._records = cleaned

    # --------------------------------------------------------------- mutate
    def remember(self, fact: str, category: Optional[str] = None, source: str = "user") -> dict:
        """Store a fact, auto-categorizing it when category is None.

        Returns the stored record dict.
        """
        fact = (fact or "").strip()
        if not fact:
            return {"id": 0, "category": "other", "fact": "", "source": source, "created": ""}
        if not category or not str(category).strip():
            category = self._categorize(fact)
        record = {
            "id": self._next_id,
            "category": str(category),
            "fact": fact,
            "source": str(source),
            "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        self._next_id += 1
        with self._lock:
            self._records.append(record)
            self.save()
        return record

    def forget(self, query: str) -> int:
        """Remove records whose fact OR category fuzzy-matches the query.

        Returns the number of records removed.
        """
        query = (query or "").strip().lower()
        if not query:
            return 0
        removed = 0
        with self._lock:
            kept: list[dict[str, Any]] = []
            for rec in self._records:
                fact = str(rec.get("fact", "")).lower()
                category = str(rec.get("category", "")).lower()
                if difflib.get_close_matches(query, [fact], n=1, cutoff=0.6) or difflib.get_close_matches(query, [category], n=1, cutoff=0.6):
                    removed += 1
                else:
                    kept.append(rec)
            if removed:
                self._records = kept
                self.save()
        return removed

    # ---------------------------------------------------------------- query
    def recall(self, query: str = "", limit: int = 20) -> list[dict]:
        """Return records matching query (fuzzy on fact/category), newest
        first. An empty query returns everything."""
        query = (query or "").strip().lower()
        with self._lock:
            if query:
                matched = [
                    rec for rec in self._records
                    if difflib.get_close_matches(query, [str(rec.get("fact", "")).lower()], n=1, cutoff=0.6)
                    or difflib.get_close_matches(query, [str(rec.get("category", "")).lower()], n=1, cutoff=0.6)
                ]
            else:
                matched = list(self._records)
        matched.sort(key=lambda r: str(r.get("created", "")), reverse=True)
        return matched[:limit]

    def all(self) -> list[dict]:
        """Return a copy of every record."""
        with self._lock:
            return [dict(r) for r in self._records]

    def count(self) -> int:
        """Number of stored records."""
        with self._lock:
            return len(self._records)

    def profile_text(self, limit: int = 30) -> str:
        """Formatted for injection into the LLM system prompt. Returns ''
        when empty, and prefaces with the learn-mode state when OFF."""
        with self._lock:
            recent = self._records[-limit:]
        if not recent:
            return ""
        lines: list[str] = []
        if not self._learn_mode:
            lines.append("Note: learn mode is off, so I'm not saving new facts right now.")
        lines.append("Things I know about the user:")
        for rec in recent:
            category = rec.get("category", "other")
            fact = rec.get("fact", "")
            created = rec.get("created", "")
            date = created[:10] if created else "unknown date"
            lines.append(f"- [{category}] {fact} (learned {date})")
        return "\n".join(lines)

    def clear(self) -> None:
        """Remove every record and persist the change."""
        with self._lock:
            self._records = []
            self.save()

    # ----------------------------------------------------------- learn mode
    @property
    def learn_mode(self) -> bool:
        """Current learn-mode state."""
        with self._lock:
            return self._learn_mode

    def set_learn_mode(self, on: bool) -> None:
        """Turn learn mode on or off."""
        with self._lock:
            self._learn_mode = bool(on)
            self.save()

    # ---------------------------------------------------------------- save
    def save(self) -> None:
        """Atomic write (tmp + os.replace), UTF-8."""
        try:
            MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = MEMORY_FILE.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self._records, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp, MEMORY_FILE)
        except OSError as exc:
            self._logger.warning("could not write memory file: %s", exc)

    # ------------------------------------------------------------ internals
    def _categorize(self, fact: str) -> str:
        low = fact.lower()
        for category, keywords in _CATEGORY_RULES:
            for keyword in keywords:
                if keyword in low:
                    return category
        return "other"

    def __str__(self) -> str:
        return f"Memory({self.count()} records, learn_mode={self._learn_mode})"

    def __repr__(self) -> str:
        return self.__str__()
