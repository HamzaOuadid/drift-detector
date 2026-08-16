from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

from drift_detector.alerting import format_alert, send_alerts
from drift_detector.models import DriftEvent

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat()
EVENT = DriftEvent("billing-faq", "payment-methods", "stale", "srchash1234", "idxhash5678", NOW)


def test_format_alert_is_human_readable_and_names_the_type():
    line = format_alert(EVENT)
    assert "stale" in line
    assert "billing-faq" in line
    assert "payment-methods" in line


def test_send_alerts_writes_json_lines_to_log_path(tmp_path):
    log_path = tmp_path / "alerts.log"
    send_alerts([EVENT], log_path=log_path)

    lines = log_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["document_id"] == "billing-faq"
    assert record["drift_type"] == "stale"


def test_send_alerts_appends_across_multiple_calls(tmp_path):
    log_path = tmp_path / "alerts.log"
    send_alerts([EVENT], log_path=log_path)
    send_alerts([EVENT], log_path=log_path)
    assert len(log_path.read_text(encoding="utf-8").strip().splitlines()) == 2


class _CapturingHandler(BaseHTTPRequestHandler):
    received: list = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        _CapturingHandler.received.append(json.loads(body))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass  # silence test output


def test_send_alerts_posts_to_webhook_url():
    _CapturingHandler.received = []
    server = HTTPServer(("127.0.0.1", 0), _CapturingHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        send_alerts([EVENT], webhook_url=f"http://127.0.0.1:{port}/alert")
    finally:
        server.shutdown()
        thread.join(timeout=5)

    assert len(_CapturingHandler.received) == 1
    assert _CapturingHandler.received[0]["document_id"] == "billing-faq"
    assert _CapturingHandler.received[0]["drift_type"] == "stale"


def test_send_alerts_swallows_webhook_failures_without_raising():
    # Nothing listening on this port -- delivery should fail internally and
    # NOT raise, because alert delivery must never crash the job.
    send_alerts([EVENT], webhook_url="http://127.0.0.1:1/unreachable")
