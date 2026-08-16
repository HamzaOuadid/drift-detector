"""Alerting on confirmed drift: a log line always, a webhook POST if configured.

Kept deliberately dependency-free (stdlib ``urllib`` instead of ``requests``)
so alerting never becomes a reason the reconciliation job itself can't run.
"""
from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Iterable, Optional, Union

from .models import DriftEvent

logger = logging.getLogger("drift_detector.alerts")


def format_alert(event: DriftEvent) -> str:
    return (
        f"DRIFT type={event.drift_type} document={event.document_id} "
        f"section={event.section_id} detected_at={event.detected_at} "
        f"source_hash={_short(event.source_hash)} index_hash={_short(event.index_hash)}"
    )


def _short(h: Optional[str]) -> str:
    return h[:12] if h else "-"


def send_alerts(
    events: Iterable[DriftEvent],
    *,
    webhook_url: Optional[str] = None,
    log_path: Optional[Union[str, Path]] = None,
) -> None:
    """Emit one alert per confirmed drift event.

    Always logs a WARNING line (visible on the console / in whatever
    collects Python logging). Additionally:

    - appends a JSON line to ``log_path`` if given (evidence trail for the
      demo -- see ``demo/alerts.log``)
    - POSTs a JSON payload to ``webhook_url`` (or the ``DRIFT_WEBHOOK_URL``
      env var) if one is configured. A dead/unreachable webhook is logged
      and swallowed -- alert delivery must never crash the reconciliation
      job itself.
    """
    webhook_url = webhook_url or os.environ.get("DRIFT_WEBHOOK_URL")
    for event in events:
        line = format_alert(event)
        logger.warning(line)
        if log_path:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(event.as_dict()) + "\n")
        if webhook_url:
            _post_webhook(webhook_url, event)


def _post_webhook(url: str, event: DriftEvent) -> None:
    payload = json.dumps(event.as_dict()).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=5)
    except (urllib.error.URLError, OSError):
        logger.exception(
            "webhook delivery failed for %s/%s", event.document_id, event.section_id
        )
