"""Daily YTS monitor: find new releases, filter them, download the best torrent (and higher-resolution upgrades).

Run:  python -m yts_monitor [--dry-run] [--movie URL] [--history [N]] [--config PATH] [-v]
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from datetime import datetime
from pathlib import Path

from . import rules
from .delivery import Delivery
from .history import History
from .notify import toast
from .scraper import ListedMovie, Movie, YtsClient
from .state import State, hours_since, now_iso

log = logging.getLogger("yts_monitor")
PKG_DIR = Path(__file__).resolve().parent


def load_config(path: Path) -> dict:
    cfg = json.loads(path.read_text(encoding="utf-8"))
    data_dir = Path(cfg.get("data_dir", "../data/yts_monitor"))
    if not data_dir.is_absolute():
        data_dir = (path.parent / data_dir).resolve()
    cfg["data_dir"] = data_dir
    return cfg


def setup_logging(log_dir: Path, verbose: bool) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = logging.FileHandler(log_dir / f"{datetime.now():%Y-%m}.log", encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    root.addHandler(fh)
    root.addHandler(sh)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def safe_filename(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9 ._()\[\]+-]", "", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name.lower().endswith(".torrent"):
        name += ".torrent"
    return name


class Monitor:
    def __init__(self, cfg: dict, dry_run: bool):
        self.cfg = cfg
        self.dry = dry_run
        self.client = YtsClient(cfg)
        self.state = State(cfg["data_dir"] / "state.json")
        self.delivery = Delivery(cfg["delivery"])
        self.torrent_dir = cfg["data_dir"] / "torrents"
        self.prefs = cfg["quality_preference"]
        self.history = History(cfg["data_dir"] / "download_history.csv")
        self.summary: dict[str, list[str]] = {"downloaded": [], "upgraded": [], "excluded": [],
                                              "waiting": [], "skipped": [], "errors": []}

    # --------------------------------------------------------------- listing
    def collect_candidates(self) -> list[ListedMovie]:
        scan = self.cfg["scan"]
        first_run = self.state.is_empty
        seen: dict[str, ListedMovie] = {}

        latest, popular = self.client.home_sections()
        for lm in latest + popular:
            seen.setdefault(lm.slug, lm)
        log.info("Home page: %d in 'Latest', %d in 'Popular YTS Downloads'", len(latest), len(popular))

        max_pages = scan["max_browse_pages_first_run"] if first_run else scan["max_browse_pages"]
        for page in range(1, max_pages + 1):
            items = self.client.browse_latest(page)
            new = [lm for lm in items if not self.state.movie(lm.slug)]
            for lm in items:
                seen.setdefault(lm.slug, lm)
            log.info("Browse page %d: %d movies, %d never seen", page, len(items), len(new))
            if not new:          # caught up with what earlier runs already saw
                break

        # Movies waiting for a 2160p upload are re-checked even if no longer listed.
        # Movies downloaded below 2160p are re-checked for a higher resolution every few days
        # for a while after their first download (yts.pw usually also re-lists a movie when
        # it gets a new torrent, which is caught by the listing above).
        up = self.cfg.get("upgrades", {})
        watch_days = up.get("watch_days", 60)
        every_h = up.get("recheck_every_days", 3) * 24
        watched = 0
        for slug, rec in self.state.movies.items():
            if slug in seen:
                continue
            downloads = rec.get("downloads", [])
            due = False
            if rec.get("status") == "waiting_2160p":
                due = True
            elif (downloads and self.state.best_downloaded_res(slug) < 2160
                  and hours_since(downloads[0]["at"]) <= watch_days * 24
                  and hours_since(rec.get("last_checked")) >= every_h):
                due = True
                watched += 1
            if due:
                seen[slug] = ListedMovie(slug=slug, url=rec["url"], title=rec.get("title", slug))
        if watched:
            log.info("Re-checking %d earlier download(s) for a higher resolution", watched)
        return list(seen.values())

    def needs_check(self, lm: ListedMovie) -> bool:
        rec = self.state.movie(lm.slug)
        if rec is None:
            return True
        status = rec.get("status")
        if status == "waiting_2160p":
            return True
        if status == "excluded" and str(rec.get("reason", "")).startswith(rules.PERMANENT_REASONS):
            return False
        if status == "downloaded" and self.state.best_downloaded_res(lm.slug) >= 2160:
            return False
        # Excluded for rating/votes, downloaded below 2160p, or no usable torrent:
        # look again, but at most once per recheck window.
        return hours_since(rec.get("last_checked")) >= self.cfg["scan"]["recheck_after_hours"]

    # ----------------------------------------------------------- per movie
    def process(self, lm: ListedMovie) -> None:
        m = self.client.movie(lm.url)
        tag = f"{m.title} ({m.year})"
        rating_txt = f"IMDb {m.rating} / {m.votes} votes, {'/'.join(m.genres)}, {m.language}"
        base = dict(title=m.title, year=m.year, url=m.url, imdb=m.imdb_code, genres=m.genres, language=m.language,
                    rating=m.rating, votes=m.votes, last_checked=now_iso())

        rec = self.state.movie(m.slug) or {}
        have_res = self.state.best_downloaded_res(m.slug)
        prev = rec["downloads"][-1] if rec.get("downloads") else None

        # A movie we already downloaded passed the filters once; don't drop its upgrade
        # just because its rating/votes moved since.
        reason = None if have_res else rules.exclusion_reason(m, self.cfg["filters"])
        if reason:
            log.info("EXCLUDE  %s: %s [%s]", tag, reason, rating_txt)
            self.summary["excluded"].append(f"{tag}: {reason}")
            self.state.upsert(m.slug, status="excluded", reason=reason, **base)
            return

        # Wait for an announced 2160p only if we have nothing yet for this movie;
        # if we already hold a lower quality, the finished 2160p arrives as an upgrade.
        if m.pending_2160p and not have_res:
            since = rec.get("waiting_since") or now_iso()
            waited_days = hours_since(since) / 24
            limit = self.cfg["pending_upload"]["wait_max_days"]
            if waited_days < limit:
                log.info("WAIT     %s: 2160p is still uploading (waiting %.1f of %d days)",
                         tag, waited_days, limit)
                self.summary["waiting"].append(tag)
                self.state.upsert(m.slug, status="waiting_2160p", waiting_since=since, **base)
                return
            log.info("%s: waited %d days for 2160p, falling back to best available", tag, limit)

        best = rules.best_torrent(m.torrents, self.prefs)
        if best is None:
            log.info("SKIP     %s: no torrent matches the quality preferences (%s)",
                     tag, ", ".join(t.label for t in m.torrents) or "no torrents")
            self.summary["skipped"].append(f"{tag}: no matching quality")
            self.state.upsert(m.slug, status="no_match", **base)
            return

        if best.info_hash in self.state.downloaded_hashes(m.slug) or (have_res and best.res_value <= have_res):
            log.debug("Already have %s at %sp; best now %s", tag, have_res, best.label)
            self.state.upsert(m.slug, status="downloaded", **base)
            return

        is_upgrade = bool(have_res)
        replaces = prev["label"] if prev else ""
        if is_upgrade:
            msg = f"{tag}: newer higher resolution {best.label} ({best.size}) replaces {replaces}"
            log.info("UPGRADE  %s [%s]", msg, rating_txt)
        else:
            msg = f"{tag}: {best.label} ({best.size})"
            log.info("DOWNLOAD %s [%s]", msg, rating_txt)
        key = "upgraded" if is_upgrade else "downloaded"
        if self.dry:
            self.summary[key].append(msg + " (dry run)")
            return

        data, server_name = self.client.download_torrent(best)
        fname = safe_filename(server_name or f"{m.title} ({m.year}) [{best.label}] [YTS]")
        self.torrent_dir.mkdir(parents=True, exist_ok=True)
        local = self.torrent_dir / fname
        local.write_bytes(data)

        rec = self.state.upsert(m.slug, status="downloaded", waiting_since=None, **base)
        rec["downloads"].append(dict(hash=best.info_hash, label=best.label, res_value=best.res_value,
                                     size=best.size, file=fname, at=now_iso()))
        self.state.queue.append(str(local))
        self.state.save()
        self.history.add(event="UPGRADE" if is_upgrade else "NEW", title=m.title, year=m.year,
                         quality=best.label, resolution=best.resolution, size=best.size,
                         replaces=replaces if is_upgrade else "", imdb=m.imdb_code, rating=m.rating,
                         votes=m.votes, language=m.language, file=fname, url=m.url)
        self.summary[key].append(msg)

    # ------------------------------------------------------------- delivery
    def flush_queue(self) -> None:
        remaining = []
        for p in self.state.queue:
            path = Path(p)
            if not path.exists():
                log.warning("Queued file vanished: %s", p)
                continue
            if not self.delivery.deliver(path):
                remaining.append(p)
        self.state.data["delivery_queue"] = remaining
        if remaining:
            log.warning("%d torrent file(s) not delivered yet; will retry next run. "
                        "Local copies: %s", len(remaining), self.torrent_dir)

    # ------------------------------------------------------------------ run
    def run(self) -> int:
        log.info("=== YTS monitor run started%s ===", " (DRY RUN)" if self.dry else "")
        candidates = [lm for lm in self.collect_candidates() if self.needs_check(lm)]
        log.info("%d movie page(s) to check", len(candidates))
        for lm in candidates:
            try:
                self.process(lm)
            except Exception as e:  # keep going with the other movies
                log.exception("ERROR    %s: %s", lm.url, e)
                self.summary["errors"].append(f"{lm.title}: {e}")
        if not self.dry:
            self.flush_queue()
            self.state.save()

        s = self.summary
        log.info("=== Done: %d new, %d upgraded to higher resolution, %d waiting for 2160p, "
                 "%d excluded, %d skipped, %d errors ===",
                 len(s["downloaded"]), len(s["upgraded"]), len(s["waiting"]), len(s["excluded"]),
                 len(s["skipped"]), len(s["errors"]))
        for line in s["downloaded"]:
            log.info("  NEW      %s", line)
        for line in s["upgraded"]:
            log.info("  UPGRADE  %s", line)
        self.notify()
        return 1 if s["errors"] and not s["downloaded"] and len(s["errors"]) == len(candidates) else 0

    def notify(self) -> None:
        s = self.summary
        if self.dry or not self.cfg.get("notifications", True) or not (s["downloaded"] or s["upgraded"]):
            return
        lines = [f"Higher resolution: {x}" for x in s["upgraded"]] + [f"New: {x}" for x in s["downloaded"]]
        parts = []
        if s["upgraded"]:
            parts.append(f"{len(s['upgraded'])} newer higher-resolution")
        if s["downloaded"]:
            parts.append(f"{len(s['downloaded'])} new")
        title = "YTS: downloaded " + " and ".join(parts) + " torrent(s)"
        body = "\n".join(lines[:6]) + (f"\n… and {len(lines) - 6} more" if len(lines) > 6 else "")
        toast(title, body)

    def check_single(self, url: str) -> int:
        m = self.client.movie(url)
        print(f"{m.title} ({m.year})  imdb={m.imdb_code}  rating={m.rating}  votes={m.votes}")
        print(f"genres: {m.genres}   language: {m.language}   2160p pending upload: {m.pending_2160p}")
        for t in m.torrents:
            print(f"  {t.label:28} {t.size:>10}  rank={rules.rank(t, self.prefs)}  {t.url}")
        print("exclusion:", rules.exclusion_reason(m, self.cfg["filters"]))
        best = rules.best_torrent(m.torrents, self.prefs)
        print("would pick:", best.label if best else None)
        return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="yts_monitor", description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=PKG_DIR / "config.json")
    ap.add_argument("--dry-run", action="store_true", help="evaluate only: no downloads, no state changes")
    ap.add_argument("--movie", metavar="URL", help="show how one movie page is parsed and judged, then exit")
    ap.add_argument("--history", nargs="?", const=50, type=int, metavar="N",
                    help="print the last N downloads (default 50) and exit")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    if args.history:
        History(cfg["data_dir"] / "download_history.csv").print_table(args.history)
        return 0
    setup_logging(cfg["data_dir"] / "logs", args.verbose)
    try:
        mon = Monitor(cfg, dry_run=args.dry_run or bool(args.movie))
        return mon.check_single(args.movie) if args.movie else mon.run()
    except Exception as e:
        log.exception("Fatal: %s", e)
        return 2
