"""Download history: one CSV row per downloaded .torrent (new movie or higher-resolution upgrade)."""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

FIELDS = ["downloaded_at", "event", "title", "year", "quality", "resolution", "size",
          "replaces", "imdb", "rating", "votes", "language", "file", "url"]


class History:
    def __init__(self, path: Path):
        self.path = path

    def add(self, **row) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new_file = not self.path.exists()
        row.setdefault("downloaded_at", datetime.now().strftime("%Y-%m-%d %H:%M"))
        # utf-8-sig so Excel shows accented titles correctly
        with self.path.open("a", newline="", encoding="utf-8-sig" if new_file else "utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
            if new_file:
                w.writeheader()
            w.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in FIELDS})

    def rows(self) -> list[dict]:
        if not self.path.exists():
            return []
        with self.path.open(newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))

    def print_table(self, last: int = 50) -> None:
        rows = self.rows()[-last:]
        if not rows:
            print(f"No downloads yet ({self.path})")
            return
        for r in rows:
            extra = f"  (replaces {r['replaces']})" if r.get("replaces") else ""
            print(f"{r['downloaded_at']}  {r['event']:<8} {r['title']} ({r['year']})  "
                  f"{r['quality']}  {r['size']}{extra}")
        print(f"\n{len(rows)} shown. Full history: {self.path}")
