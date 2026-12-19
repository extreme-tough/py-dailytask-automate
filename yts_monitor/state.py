"""Persistent JSON state: what was seen, excluded, downloaded, and still to deliver."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hours_since(iso: str | None) -> float:
    if not iso:
        return float("inf")
    return (datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds() / 3600


class State:
    def __init__(self, path: Path):
        self.path = path
        if path.exists():
            self.data = json.loads(path.read_text(encoding="utf-8"))
        else:
            self.data = {}
        self.data.setdefault("movies", {})
        self.data.setdefault("delivery_queue", [])

    @property
    def is_empty(self) -> bool:
        return not self.data["movies"]

    @property
    def movies(self) -> dict:
        return self.data["movies"]

    @property
    def queue(self) -> list:
        return self.data["delivery_queue"]

    def movie(self, slug: str) -> dict | None:
        return self.movies.get(slug)

    def upsert(self, slug: str, **fields) -> dict:
        rec = self.movies.setdefault(slug, {"first_seen": now_iso(), "downloads": []})
        rec.update(fields)
        return rec

    def downloaded_hashes(self, slug: str) -> set[str]:
        rec = self.movie(slug) or {}
        return {d["hash"] for d in rec.get("downloads", [])}

    def best_downloaded_res(self, slug: str) -> int:
        rec = self.movie(slug) or {}
        return max((d.get("res_value", 0) for d in rec.get("downloads", [])), default=0)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)
