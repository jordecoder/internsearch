"""Rebuilds Prometheus's history from the exporter's saved runs and publishes.

Runs once on each `docker compose up`, before Prometheus starts. Prometheus only
holds a copy: the saved history is the record, so rebuilding also fills the gaps
from any time this machine was off.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from slo import HELP, Timeline, line, ts

START = ts("2026-06-15T00:00:00Z")
STEP = 300  # Prometheus ignores samples older than 5 minutes, so wider steps leave gaps
# The labels Prometheus adds when it scrapes the exporter (prometheus.yml). Without
# them, old and new samples would be two separate series.
SCRAPE_LABELS = {"job": "slo-exporter", "instance": "exporter:9108"}


def write_openmetrics(timeline: Timeline, start: float, end: float, out) -> int:
    series: dict[tuple, list[str]] = {}
    t = start
    while t <= end:
        for name, labels, value in timeline.samples(t):
            series.setdefault((name, *labels.values()), []).append(line(name, labels | SCRAPE_LABELS, value, t))
        t += STEP
    count, family = 0, None
    for key in sorted(series):
        if key[0] != family:
            family = key[0]
            out.write(f"# HELP {family} {HELP[family]}\n# TYPE {family} gauge\n")
        out.write("\n".join(series[key]) + "\n")
        count += len(series[key])
    out.write("# EOF\n")
    return count


def prometheus_running(url: str) -> bool:
    try:
        return urllib.request.urlopen(f"{url}/-/healthy", timeout=3).status == 200
    except (urllib.error.URLError, OSError):
        return False


def main() -> None:
    if prometheus_running(os.environ.get("PROMETHEUS_URL", "http://prometheus:9090")):
        print("Prometheus is running, so its data was left alone. Run `docker compose down` first to rebuild it.")
        return
    history = json.loads(Path(os.environ.get("STORE_PATH", "/data/history.json")).read_text())
    timeline = Timeline(list(history["runs"].values()), list(history["publishes"].values()), history["synced_at"])
    target = Path(os.environ.get("PROMETHEUS_DATA", "/prometheus"))
    for old in target.iterdir():
        shutil.rmtree(old) if old.is_dir() else old.unlink()
    with tempfile.NamedTemporaryFile("w", suffix=".om") as f:
        count = write_openmetrics(timeline, START, history["synced_at"], f)
        f.flush()
        subprocess.run(["promtool", "tsdb", "create-blocks-from", "openmetrics", "--quiet",
                        "--max-block-duration=500h", f.name, str(target)], check=True)
    print(f"Backfilled {count} samples from June 2026 to now.")


if __name__ == "__main__":
    main()
