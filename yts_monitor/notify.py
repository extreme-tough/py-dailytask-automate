"""Windows toast notification (no extra packages; uses Windows PowerShell's WinRT access)."""
from __future__ import annotations

import logging
import os
import subprocess

log = logging.getLogger(__name__)

# Title/body come in through environment variables, so no quoting problems with movie titles.
_PS = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$t = $xml.GetElementsByTagName('text')
$t.Item(0).AppendChild($xml.CreateTextNode($env:YTS_TOAST_TITLE)) | Out-Null
$t.Item(1).AppendChild($xml.CreateTextNode($env:YTS_TOAST_BODY)) | Out-Null
$appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def toast(title: str, body: str) -> None:
    if os.name != "nt":
        return
    env = dict(os.environ, YTS_TOAST_TITLE=title, YTS_TOAST_BODY=body)
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _PS],
                           env=env, capture_output=True, text=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0:
            log.warning("Notification failed: %s", r.stderr.strip()[:300])
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("Notification failed: %s", e)
