"""The words a listener needs, as data: one JSON file per language, no code change to add one.

Every file carries the keys it can fill — `confirm`, `reject`, `closing`, `ordinals`, `done`,
`units`, `setup_units` — and anything it leaves out is taken from the Hindi file, which holds the
shared Devanagari and romanised vocabulary. `pa.json` in this folder is a new language.

These lists never decide what the owner *meant*: the planner does that (`providers/prompt.py`) and
returns its `reading`. They are the fast path for a blind owner saying a bare "haan", and the
literal readers that pull numbers, units and ordinals out of a sentence after the meaning is known.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

DIR = Path(__file__).parent
BASE = "hi"


@lru_cache(maxsize=1)
def _docs() -> dict[str, dict[str, Any]]:
    docs: dict[str, dict[str, Any]] = {}
    for path in sorted(DIR.glob("*.json")):
        try:
            docs[path.stem] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # a half-written file must not take the agent down
            continue
    return docs


def reload() -> None:
    """Re-read the folder. Tests point `DIR` somewhere else and call this."""
    _docs.cache_clear()
    _list.cache_clear()
    _map.cache_clear()


def languages() -> tuple[str, ...]:
    return tuple(sorted(_docs()))


@lru_cache(maxsize=None)
def _list(key: str) -> tuple[str, ...]:
    words: list[str] = []
    docs = _docs()
    order = ([BASE] if BASE in docs else []) + [code for code in docs if code != BASE]
    for code in order:
        for word in docs[code].get(key) or ():
            if isinstance(word, str) and word not in words:
                words.append(word)
    return tuple(words)


@lru_cache(maxsize=None)
def _map(key: str) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    docs = _docs()
    order = ([BASE] if BASE in docs else []) + [code for code in docs if code != BASE]
    for code in order:
        table = docs[code].get(key)
        if isinstance(table, dict):
            merged.update(table)
    return merged


def phrases(key: str) -> frozenset[str]:
    return frozenset(_list(key))


def table(key: str) -> dict[str, Any]:
    return dict(_map(key))


def confirm_words() -> frozenset[str]:
    """Words that agree with what was just read back."""
    return phrases("confirm")


def reject_words() -> frozenset[str]:
    """Words that turn a read-back down."""
    return phrases("reject")


def closing_phrases() -> frozenset[str]:
    """Short phrases that mean "put yourself to sleep", not a command."""
    return phrases("closing")


def ordinals() -> dict[str, int]:
    """"doosra wala" → 1. Adding a language adds its own places."""
    return table("ordinals")


def done_phrases() -> frozenset[str]:
    """"that is the whole shelf, open the shop"."""
    return phrases("done")


def unit_words() -> dict[str, str]:
    """A spoken unit word as the unit it counts."""
    return table("units")


def setup_unit_words() -> dict[str, str]:
    """The narrower unit map the setup reader keeps."""
    return table("setup_units")
