"""Keeps the run and publish history up to date from public GitHub data.

The committed baseline CSVs are the starting point. Each sync adds what happened
since the last one, so days when this machine was off are filled in afterwards.
"""
from __future__ import annotations

import csv
import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path

from slo import HOUR, iso, ts

REPO = "jordecoder/internsearch"
MONITOR = "job-monitor.yml"
PAGES = "303604082"  # GitHub's built-in "pages-build-deployment" workflow in this repo
TIMER_TITLE = "Timed run"  # run-name in job-monitor.yml for runs started by the outside timer
BOT = "github-actions[bot]"
BASELINE_END = ts("2026-12-30T07:17:00Z")
OVERLAP = 24 * HOUR  # re-read the last day so runs that were in progress get completed


class GitHub:
    def __init__(self, token: str = ""):
        self.headers = {"User-Agent": "slo-exporter", "Accept": "application/vnd.github+json"}
        if token:
            self.headers["Authorization"] = f"Bearer {token}"

    def _get(self, endpoint: str, /, **params) -> dict | list:
        url = f"https://api.github.com/repos/{REPO}/{endpoint}?{urllib.parse.urlencode(params)}"
        with urllib.request.urlopen(urllib.request.Request(url, headers=self.headers), timeout=30) as r:
            return json.load(r)

    def _pages(self, endpoint: str, key: str | None, /, **params) -> list[dict]:
        items, page = [], 1
        while True:
            body = self._get(endpoint, per_page=100, page=page, **params)
            batch = body[key] if key else body
            items += batch
            if len(batch) < 100:
                return items
            page += 1

    def runs(self, workflow: str, since: float) -> list[dict]:
        return self._pages(f"actions/workflows/{workflow}/runs", "workflow_runs", created=f">={iso(since)}")

    def commits(self, since: float) -> list[dict]:
        return self._pages("commits", None, path="docs/jobs.json", sha="main", since=iso(since))

    def finished_at(self, run_id: int) -> float | None:
        """None if the run was cancelled before any job started."""
        jobs = self._get(f"actions/runs/{run_id}/jobs")["jobs"]
        return max((ts(j["completed_at"]) for j in jobs if j["completed_at"]), default=None)

    def exported_at(self, sha: str) -> float:
        url = f"https://raw.githubusercontent.com/{REPO}/{sha}/docs/jobs.json"
        with urllib.request.urlopen(url, timeout=30) as r:
            head = r.read(400).decode("utf-8", "replace")
        return ts(re.search(r'"exported_at":\s*"([^"]+)"', head).group(1))


def load(baseline: Path, store: Path) -> dict:
    """The saved history, or the baseline CSVs on first start."""
    if store.exists():
        return json.loads(store.read_text())
    runs, publishes = {}, {}
    with open(baseline / "runs.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["workflow"] == MONITOR:
                runs[r["run_id"]] = {
                    "event": r["event"], "conclusion": r["conclusion"], "created_at": ts(r["created_at"]),
                    "ended_at": ts(r["job_completed_at"]) if r["job_completed_at"] else None, "commit": r["publish_commit"],
                }
    with open(baseline / "publishes.csv", encoding="utf-8") as f:
        for p in csv.DictReader(f):
            publishes[p["commit"]] = {
                "committed_at": ts(p["committed_at"]), "exported_at": ts(p["exported_at"]), "bot": p["author"] == BOT,
                "live_at": ts(p["live_on_pages_at"]) if p["live_on_pages_at"] else None,
            }
    return {"runs": runs, "publishes": publishes, "synced_at": BASELINE_END}


def save(history: dict, store: Path) -> None:
    tmp = store.with_suffix(".tmp")
    tmp.write_text(json.dumps(history))
    os.replace(tmp, store)


def _finished(gh: GitHub, run: dict, usual_max: float) -> float:
    # updated_at is the finish time of a recent run, but GitHub changes it again
    # about 90 days later. Look up the exact time when it seems too long.
    start, end = ts(run["created_at"]), ts(run["updated_at"])
    return end if end - start <= usual_max else gh.finished_at(run["id"]) or end


def match_commits(runs: dict, publishes: dict, since: float) -> None:
    """Link each run to the commit it published. Runs publish last, and an overlapping
    run finishes later, so working in finish order gives each commit to the right run."""
    taken = {r["commit"] for r in runs.values() if r["commit"]}
    for run in sorted((r for r in runs.values() if r["ended_at"] and r["created_at"] >= since), key=lambda r: r["ended_at"]):
        if run["commit"] or run["conclusion"] != "success":
            continue
        mine = [(p["committed_at"], sha) for sha, p in publishes.items()
                if p["bot"] and sha not in taken and run["created_at"] <= p["committed_at"] <= run["ended_at"] + 5]
        if mine:
            run["commit"] = max(mine)[1]
            taken.add(run["commit"])


def sync(gh: GitHub, history: dict, now: float) -> dict:
    """Return the history brought up to `now`. On an error the old history is untouched."""
    since = min(history["synced_at"], now) - OVERLAP
    runs, publishes = dict(history["runs"]), {k: dict(v) for k, v in history["publishes"].items()}

    # Runs are read before commits, so a finished run's commit is always visible.
    for r in gh.runs(MONITOR, since):
        old = runs.get(str(r["id"]))
        if old and old["ended_at"]:
            continue
        done = r["status"] == "completed"
        runs[str(r["id"])] = {
            "event": "timer" if r["display_title"] == TIMER_TITLE else r["event"],
            "conclusion": r["conclusion"], "created_at": ts(r["created_at"]),
            "ended_at": _finished(gh, r, HOUR / 2) if done else None, "commit": "",
        }
    for c in gh.commits(since):
        if c["sha"] not in publishes:
            publishes[c["sha"]] = {
                "committed_at": ts(c["commit"]["committer"]["date"]), "exported_at": gh.exported_at(c["sha"]),
                "bot": c["commit"]["author"]["name"] == BOT, "live_at": None,
            }
    runs = {k: dict(v) for k, v in runs.items()}
    match_commits(runs, publishes, since)

    # main is linear, so the first deployment started after a commit contains it.
    waiting = [p for p in publishes.values() if p["live_at"] is None and p["committed_at"] >= since]
    if waiting:
        deploys = [(ts(d["created_at"]), _finished(gh, d, HOUR / 6)) for d in gh.runs(PAGES, since) if d["conclusion"] == "success"]
        for p in waiting:
            p["live_at"] = min((end for start, end in deploys if start >= p["committed_at"] - 5), default=None)
    return {"runs": runs, "publishes": publishes, "synced_at": now}
