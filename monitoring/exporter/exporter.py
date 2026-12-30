"""Prometheus exporter for the job monitor's SLOs. Serves /metrics on port 9108."""
from __future__ import annotations

import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import collector
from slo import HELP, Timeline, line

BASELINE = Path(os.environ.get("BASELINE_DIR", "/app/baseline"))
STORE = Path(os.environ.get("STORE_PATH", "/data/history.json"))
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "300"))
MAX_STALE = 1800  # after this long without GitHub, stop reporting instead of guessing
log = logging.getLogger("exporter")


class State:
    def __init__(self, history: dict):
        self.failures = 0
        self.update(history)

    def update(self, history: dict) -> None:
        timeline = Timeline(list(history["runs"].values()), list(history["publishes"].values()), history["synced_at"])
        self.history, self.current = history, (timeline, history["synced_at"])

    def render(self, now: float) -> str:
        timeline, synced_at = self.current
        out = []
        if now - synced_at <= MAX_STALE:
            # Judge the SLOs as of the last sync: later runs aren't known yet, and an
            # unknown run must not be reported as a missed one.
            samples, families = timeline.samples(synced_at), {}
            for name, labels, value in samples:
                families.setdefault(name, []).append(line(name, labels, value))
            for name, lines in families.items():
                out += [f"# HELP {name} {HELP[name]}", f"# TYPE {name} gauge", *lines]
        for name, kind, text, value in (
            ("internsearch_exporter_last_sync_timestamp_seconds", "gauge", "When GitHub was last read successfully.", synced_at),
            ("internsearch_exporter_sync_failures_total", "counter", "Failed reads from GitHub since start.", self.failures),
        ):
            out += [f"# HELP {name} {text}", f"# TYPE {name} {kind}", line(name, {}, value)]
        return "\n".join(out) + "\n"


def poll_once(gh: collector.GitHub, state: State) -> None:
    try:
        history = collector.sync(gh, state.history, time.time())
        state.update(history)
        collector.save(history, STORE)
    except Exception as e:  # noqa: BLE001 - keep serving; the staleness check reports it
        state.failures += 1
        log.warning("sync failed: %s", e)


def handler(state: State) -> type[BaseHTTPRequestHandler]:
    class Metrics(BaseHTTPRequestHandler):
        def do_GET(self):
            found = self.path == "/metrics"
            body = state.render(time.time()).encode() if found else b"See /metrics\n"
            self.send_response(200 if found else 404)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Metrics


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    gh = collector.GitHub(os.environ.get("GITHUB_TOKEN", ""))
    state = State(collector.load(BASELINE, STORE))
    poll_once(gh, state)  # before serving, so "healthy" means the history is loaded
    collector.save(state.history, STORE)
    log.info("history loaded: %d runs, %d publishes", len(state.history["runs"]), len(state.history["publishes"]))
    server = ThreadingHTTPServer(("", 9108), handler(state))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    while True:
        time.sleep(POLL_SECONDS)
        poll_once(gh, state)


if __name__ == "__main__":
    main()
