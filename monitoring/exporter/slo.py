"""SLO maths for the job monitor. Definitions and targets: docs/slo.md.

Every SLI is a pair of running totals (good, valid) that can be read at any
moment, so a rolling window is total(now) - total(now - window). The live exporter
and the history backfill both call Timeline.samples(), so they always agree.
All times are Unix seconds, UTC.
"""
from __future__ import annotations

from bisect import bisect_right
from datetime import datetime, timezone

OBJECTIVES = {"run_success": 0.98, "schedule_coverage": 0.90, "data_freshness": 0.95}
HOUR = 3600
WINDOWS = {"1h": HOUR, "6h": 6 * HOUR, "3d": 72 * HOUR, "30d": 720 * HOUR}
FRESH_LIMIT = 2 * HOUR
# "schedule" is GitHub's cron. "repository_dispatch" is reserved for an external
# scheduler. Manual and extension runs use workflow_dispatch and don't count.
AUTOMATIC_EVENTS = {"schedule", "repository_dispatch"}


def ts(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# (first slot, seconds between slots, when that cron stopped being live).
# When the cron changes, close the last entry and add a new one.
SCHEDULE = [
    (ts("2026-06-15T00:00:00Z"), 3 * HOUR, ts("2026-11-07T08:44:08Z")),
    (ts("2026-11-07T09:17:00Z"), HOUR, float("inf")),
]
# job-monitor.yml first published jobs.json on this date.
PUBLISHING_SINCE = ts("2026-06-28T10:55:38Z")


def slot_starts(until: float) -> list[float]:
    slots = []
    for first, step, end in SCHEDULE:
        t = first
        while t < end and t <= until:
            slots.append(t)
            t += step
    return slots


class Totals:
    """Running (good, valid) counts of events that each happen at one moment."""

    def __init__(self, events: list[tuple[float, bool]]):
        events = sorted(events)
        self.times = [t for t, _ in events]
        self.good = [0]
        for _, ok in events:
            self.good.append(self.good[-1] + ok)

    def at(self, t: float) -> tuple[float, float]:
        n = bisect_right(self.times, t)
        return self.good[n], n


class FreshTime:
    """Running (fresh seconds, total seconds) since the dashboard first went live."""

    def __init__(self, versions: list[tuple[float, float]]):
        self.live, self.exported, self.fresh = [], [], []
        for live_at, exported_at in sorted(versions):
            if self.exported and exported_at <= self.exported[-1]:
                continue  # an older version finishing late does not replace newer data
            self.fresh.append(self.at(live_at)[0] if self.live else 0.0)
            self.live.append(live_at)
            self.exported.append(exported_at)

    def at(self, t: float) -> tuple[float, float]:
        i = bisect_right(self.live, t) - 1
        if i < 0:
            return 0.0, 0.0
        fresh_until = self.exported[i] + FRESH_LIMIT
        return self.fresh[i] + max(0.0, min(t, fresh_until) - self.live[i]), t - self.live[0]

    def age(self, t: float) -> float | None:
        i = bisect_right(self.live, t) - 1
        return None if i < 0 else t - self.exported[i]


class Timeline:
    def __init__(self, runs: list[dict], publishes: list[dict], until: float):
        done = [r for r in runs if r["ended_at"] and r["created_at"] >= PUBLISHING_SINCE]
        slots = slot_starts(until)
        ran = {bisect_right(slots, r["created_at"]) - 1 for r in runs if r["event"] in AUTOMATIC_EVENTS}
        self.totals = {
            "run_success": Totals([(r["ended_at"], r["conclusion"] == "success" and bool(r["commit"])) for r in done]),
            # A slot is judged once the next one starts.
            "schedule_coverage": Totals([(slots[i + 1], i in ran) for i in range(len(slots) - 1)]),
            "data_freshness": FreshTime([(p["live_at"], p["exported_at"]) for p in publishes if p["live_at"]]),
        }

    def window(self, slo: str, window: str, t: float) -> tuple[float, float]:
        (good, valid), (good0, valid0) = self.totals[slo].at(t), self.totals[slo].at(t - WINDOWS[window])
        return good - good0, valid - valid0

    def samples(self, t: float) -> list[tuple[str, dict, float]]:
        """Every SLO metric at time t, as (metric, labels, value)."""
        out = []
        for slo, objective in OBJECTIVES.items():
            out.append(("internsearch_slo_objective_ratio", {"slo": slo}, objective))
            for w in WINDOWS:
                good, valid = self.window(slo, w, t)
                out.append(("internsearch_slo_good_events", {"slo": slo, "window": w}, good))
                out.append(("internsearch_slo_valid_events", {"slo": slo, "window": w}, valid))
        age = self.totals["data_freshness"].age(t)
        if age is not None:
            out.append(("internsearch_data_age_seconds", {}, age))
        return out


HELP = {
    "internsearch_slo_objective_ratio": "Target for each SLO, as a ratio.",
    "internsearch_slo_good_events": "Good runs, slots or seconds in the rolling window.",
    "internsearch_slo_valid_events": "All runs, slots or seconds in the rolling window.",
    "internsearch_data_age_seconds": "Age of the jobs.json version live on the dashboard.",
}


def line(name: str, labels: dict, value: float, at: float | None = None) -> str:
    text = ",".join(f'{k}="{v}"' for k, v in labels.items())
    number = f"{value:.4f}".rstrip("0").rstrip(".")
    return f"{name}{{{text}}} {number}" + ("" if at is None else f" {at:.0f}")
