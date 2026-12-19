"""Get .torrent files onto the phone: via `adb push` or by copying into a (synced) folder."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)


class Delivery:
    def __init__(self, cfg: dict):
        self.mode = cfg["mode"].lower()
        self.adb = cfg.get("adb_path") or "adb"
        self.serial = cfg.get("adb_serial") or ""
        self.remote_dir = cfg.get("adb_remote_dir", "/sdcard/Download").rstrip("/")
        folder = cfg.get("folder_path")
        # "~" and %VARS% are expanded, e.g. "~/Downloads" -> C:\Users\<you>\Downloads
        self.folder = Path(os.path.expandvars(os.path.expanduser(folder))) if folder else None
        if self.mode not in ("adb", "folder", "none"):
            raise ValueError(f"delivery.mode must be adb, folder or none, not {self.mode!r}")
        if self.mode == "folder" and not self.folder:
            raise ValueError("delivery.folder_path is required when delivery.mode is 'folder'")
        self._device_ok: bool | None = None

    def _adb(self, *args: str, timeout: int = 60) -> subprocess.CompletedProcess:
        cmd = [self.adb] + (["-s", self.serial] if self.serial else []) + list(args)
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)

    def device_available(self) -> bool:
        if self._device_ok is None:
            try:
                out = self._adb("get-state", timeout=20)
                self._device_ok = out.returncode == 0 and out.stdout.strip() == "device"
                if not self._device_ok:
                    log.warning("No phone reachable over adb (%s). Files stay queued until next run.",
                                (out.stderr or out.stdout).strip())
            except (OSError, subprocess.TimeoutExpired) as e:
                log.warning("adb not usable: %s", e)
                self._device_ok = False
        return self._device_ok

    def deliver(self, local: Path) -> bool:
        """Return True once the file is on the phone / in the target folder."""
        if self.mode == "none":
            return True
        if self.mode == "folder":
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                shutil.copy2(local, self.folder / local.name)
                log.info("Copied %s -> %s", local.name, self.folder)
                return True
            except OSError as e:
                log.warning("Copy to %s failed: %s", self.folder, e)
                return False
        if not self.device_available():
            return False
        remote = f"{self.remote_dir}/{local.name}"
        out = self._adb("push", str(local), remote, timeout=120)
        if out.returncode != 0:
            log.warning("adb push failed for %s: %s", local.name, (out.stderr or out.stdout).strip())
            return False
        # Let the phone's media/download index see the new file.
        # (file names are sanitised by the caller, so single quotes are safe here)
        self._adb("shell", f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE "
                           f"-d 'file://{remote}'", timeout=20)
        log.info("Pushed %s -> phone:%s", local.name, remote)
        return True
