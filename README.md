# DailyTaskAutomate

A collection of small daily automations. Each task is its own Python package in this folder.

| Task | Package | What it does |
|------|---------|--------------|
| YTS monitor | `yts_monitor/` | Checks yts.pw for new releases every day and saves the best `.torrent` file to this PC's Downloads folder |

## Setup

```powershell
pip install -r requirements.txt
```

---

## YTS monitor

### What one run does

1. Reads the **Latest** and **Popular YTS Downloads** sections of `https://yts.pw/home`. The *Upcoming* section is ignored. Popular movies go through the same filters, quality choice and no-repeat rules as everything else.
2. Also walks `/browse-movies` (the same "latest" list, paged) until it reaches movies it has already seen, so nothing gets missed between runs (at most `scan.max_browse_pages` pages, and only 1 page on the very first run).
3. Opens each new movie page and applies the filters:
   - Excluded: any **Documentary**, **Animation**, **Music**, or **Musical** genre.
   - Excluded: IMDb rating **< 5**, or no IMDb rating.
   - Excluded: rating **between 5 and 6** (both included) with **< 500 votes**.
   - Excluded: rating above 6 with **< 200 votes**.
   - Excluded: **Drama** or **Biography as the main genre**, unless rating **> 8.5** and **> 2000 votes**.
   - Excluded: **non-English** movies rated **< 8**, and non-English movies rated 8 or higher with **< 400 votes**.
     The language comes from the tag yts.pw shows next to the year (e.g. `[FR]`). If there's no tag, it uses the audio language in the tech specs, and assumes English if neither is there.
4. Picks the torrent in this order (`quality_preference` in the config):
   `2160p` → `1080p WEB x265` → `1080p x265` (BluRay) → `1080p` → `720p` → `480p`.
5. If the page shows that a **better version is still being uploaded** (a progress bar such as `1080p: 88%`), it doesn't download yet. The movie goes into a queue in `state.json` and is checked on every run, even when the site no longer lists it.
   - "Better" means a higher resolution than what is available now, or x265 when only x264 is available at that resolution. This also applies to movies you already have in a lower resolution.
   - When the better version is ready, it is downloaded and the movie leaves the queue.
   - After `pending_upload.wait_max_days` (30) days the movie is removed from the queue. If you have no version of it yet, the best available one is downloaded then. It isn't queued a second time.
6. Never downloads the same torrent twice. A movie it already has is downloaded again only when a **higher resolution** appears, for example a 1080p you already have and a new 2160p.
   - A movie it downloaded below 2160p is checked again when yts.pw lists it again (which happens when a new torrent is added). It is also checked every `upgrades.recheck_every_days` (3) days for `upgrades.watch_days` (60) days after the first download.
   - The rating, vote and language filters don't apply to upgrades, because the movie already passed them once.
   - An upgrade is logged as `UPGRADE ... newer higher resolution 2160p... replaces 1080p...`, recorded in the download history, and announced in a Windows notification.
7. Saves the `.torrent` to `data/yts_monitor/torrents/` and copies it to the Downloads folder (see below). If the copy fails, the file stays queued and is retried on the next run.
8. Adds every download to `data/yts_monitor/download_history.csv` as `NEW` or `UPGRADE`, with the version it replaces. When anything was downloaded, it shows a Windows notification such as *"YTS: downloaded 1 newer higher-resolution and 2 new torrent(s)"*. Set `"notifications": false` to turn that off.

### Where the files go (`delivery` in `yts_monitor/config.json`)

| `mode` | How it works |
|--------|--------------|
| `folder` (default) | Copies the file into `folder_path`, which defaults to `~/Downloads` (this PC's Downloads folder). `~` and `%VARS%` are expanded. |
| `adb` | `adb push` to `/sdcard/Download` on the phone. The phone needs USB debugging on and must be reachable over USB or **wireless debugging** (`adb connect <phone-ip>:<port>`). Set `adb_serial` if more than one device is connected. |
| `none` | Only keeps the local copy in `data/yts_monitor/torrents/`. |

### Commands

```powershell
python -m yts_monitor                 # normal run (this is what the scheduler runs)
python -m yts_monitor --dry-run       # show what it would download; changes nothing
python -m yts_monitor --movie https://yts.pw/movies/dont-move-2026   # check how one page is parsed and judged
python -m yts_monitor --history       # last 50 downloads (NEW / UPGRADE); --history 200 for more
python -m yts_monitor -v              # verbose logging
```

Exit code: `0` = ok, `1` = every movie page failed, `2` = fatal error (site layout changed, config error, …).

### Schedule it for 10:00 every day

```powershell
.\scripts\register_yts_monitor_task.ps1
```

This registers the task **"DailyTaskAutomate - YTS Monitor"**. It runs `python -m yts_monitor` from this folder every day at 10:00. If the PC was off at 10:00, it runs as soon as possible afterwards. The task runs as you, only while you're logged on, so the Windows notification can appear on your screen. You can also point Task Scheduler at `scripts\run_yts_monitor.cmd` yourself.

### Files

- `data/yts_monitor/state.json`: every movie seen, the reason it was excluded or what was downloaded, and the queue of files not yet delivered. Delete it to start fresh.
- `data/yts_monitor/download_history.csv`: every download with date, NEW/UPGRADE, quality, size, the version it replaced, rating, votes, language and file name. It opens in Excel.
- `data/yts_monitor/logs/YYYY-MM.log`: run logs.
- `data/yts_monitor/torrents/`: local copies of every downloaded `.torrent`.

### Notes / assumptions

- **"Main genre"**: yts.pw lists genres alphabetically, so the site doesn't say which genre is the main one. The default `"first_listed"` rule counts a genre as the main one when it is listed first. So `Drama / Thriller` counts as Drama and `Biography / Drama` counts as Biography, but `Crime / Drama` counts as neither. Set `filters.main_genre_mode` to `"any"` (the genre appears anywhere) or `"only"` (it's the only genre) if you want it stricter or looser. Add more genres to `filters.main_genre_exclusions` the same way.
- **Upload detection** reads the progress bars the site shows under "Available in". If the site changes that layout, unfinished uploads are no longer noticed and the best available version is downloaded right away.
- Movies excluded for rating or votes are checked again when they show up in the latest list later, because ratings change. Movies excluded for genre are never checked again.
