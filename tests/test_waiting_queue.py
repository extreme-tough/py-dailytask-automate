"""Queue behaviour for movies whose better version is still being uploaded.

Run:  python -m unittest discover tests      (offline, uses a temporary folder)
"""
import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from yts_monitor.main import Monitor  # noqa: E402

URL = "https://yts.pw/movies/club-kid-2026"


def page(available, uploading):
    blocks = "".join(
        f'<div class="modal-torrent"><div class="modal-quality"><span>{v.split(".")[0]}</span></div>'
        f'<p class="quality-size">{v.split(".", 1)[1]}</p><p class="quality-size">1 GB</p>'
        f'<a class="download-torrent" href="https://yts.pw/torrent/download/HASH-{v}">Download</a></div>'
        for v in available)
    bars = "".join(f'<span>{u}: <progress value="88" max="100"></progress> 88%</span>' for u in uploading)
    return (f'{blocks}<div id="movie-info"><h1>Club Kid</h1><h2>2026</h2><h2>Comedy / Drama</h2>'
            f'<p>{bars}</p><p>{bars}</p></div>'
            '<span itemprop="ratingValue">8.1</span><span itemprop="ratingCount">8313</span>')


class WaitingQueue(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.cfg = json.loads((ROOT / "yts_monitor" / "config.json").read_text(encoding="utf-8"))
        self.cfg.update(data_dir=self.dir / "data", notifications=False, request_delay_seconds=0)
        self.cfg["delivery"] = {"mode": "folder", "folder_path": str(self.dir / "downloads")}

    def run_once(self, available=(), uploading=(), listed=False, fail=False):
        """One scheduled run; state is reloaded from disk as in real life."""
        mon = Monitor(copy.deepcopy(self.cfg), dry_run=False)
        item = SimpleNamespace(slug="club-kid-2026", url=URL, title="Club Kid")
        mon.client.home_sections = lambda: ([item] if listed else [], [])
        mon.client.browse_latest = lambda n: []

        def get(url, attempts=3):
            if fail:
                raise RuntimeError("404")
            return SimpleNamespace(text=page(available, uploading), content=b"d1:ae", headers={})
        mon.client.get = get
        mon.run()
        return mon

    def rec(self):
        return json.loads((self.dir / "data" / "state.json").read_text(encoding="utf-8"))["movies"]["club-kid-2026"]

    def labels(self):
        return [d["label"] for d in self.rec()["downloads"]]

    def age(self, field, days):
        p = self.dir / "data" / "state.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        d["movies"]["club-kid-2026"][field] = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        p.write_text(json.dumps(d), encoding="utf-8")

    def test_waits_then_downloads_when_ready_even_if_no_longer_listed(self):
        self.run_once(["720p.WEB"], ["1080p"], listed=True)
        self.assertEqual((self.rec()["status"], self.labels()), ("waiting", []))
        since = self.rec()["waiting_since"]
        self.run_once(["720p.WEB"], [])            # bar gone, torrent not there yet
        self.assertEqual((self.rec()["status"], self.rec()["waiting_since"]), ("waiting", since))
        self.run_once(["720p.WEB", "1080p.WEB"], [])
        self.assertEqual((self.rec()["status"], self.labels()), ("downloaded", ["1080p.WEB"]))
        self.assertIsNone(self.rec()["waiting_since"])

    def test_gives_up_after_a_month_and_takes_best_available_once(self):
        self.run_once(["720p.WEB"], ["1080p"], listed=True)
        self.age("waiting_since", 29.5)
        self.run_once(["720p.WEB"], ["1080p"])
        self.assertEqual(self.labels(), [])
        self.age("waiting_since", 30.1)
        self.run_once(["720p.WEB"], ["1080p"])
        self.assertEqual((self.rec()["status"], self.labels()), ("downloaded", ["720p.WEB"]))
        self.age("last_checked", 4)
        self.run_once(["720p.WEB"], ["1080p"])     # not queued a second time
        self.assertEqual((self.rec()["status"], self.labels()), ("downloaded", ["720p.WEB"]))

    def test_owned_lower_resolution_is_queued_and_upgraded(self):
        self.run_once(["720p.WEB"], [], listed=True)
        self.age("last_checked", 1)
        self.run_once(["720p.WEB"], ["1080p"], listed=True)
        self.assertEqual(self.rec()["status"], "waiting")
        mon = self.run_once(["720p.WEB", "1080p.WEB"], [])
        self.assertEqual(self.labels(), ["720p.WEB", "1080p.WEB"])
        self.assertEqual(len(mon.summary["upgraded"]), 1)

    def test_does_not_wait_for_a_lower_or_equal_version(self):
        self.run_once(["2160p.WEB.x265"], ["1080p", "720p"], listed=True)
        self.assertEqual(self.labels(), ["2160p.WEB.x265"])

    def test_waits_for_x265_of_same_resolution(self):
        self.run_once(["1080p.WEB"], ["1080p.x265"], listed=True)
        self.assertEqual(self.rec()["waiting_for"], {"resolution": "1080p", "codec": "x265"})

    def test_removed_page_leaves_queue_after_a_month(self):
        self.run_once(["720p.WEB"], ["1080p"], listed=True)
        self.run_once(fail=True)
        self.assertEqual(self.rec()["status"], "waiting")
        self.age("waiting_since", 31)
        self.run_once(fail=True)
        self.assertEqual(self.rec()["status"], "no_match")


if __name__ == "__main__":
    unittest.main()
