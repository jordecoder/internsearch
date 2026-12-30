import pytest

import collector
from slo import FRESH_LIMIT, HOUR, OBJECTIVES, Timeline, slot_starts, ts

BASELINE = collector.Path(__file__).resolve().parents[2] / "baseline"
T0 = ts("2026-12-01T00:17:00Z")  # an hourly slot


def run(created, *, ended=None, event="schedule", conclusion="success", commit="abc"):
    return {"created_at": created, "ended_at": ended or created + 600, "event": event, "conclusion": conclusion, "commit": commit}


def version(live, exported=None):
    return {"live_at": live, "exported_at": live if exported is None else exported}


def test_matches_the_published_baseline():
    """The figures in docs/slo.md, recomputed from the committed CSVs."""
    history = collector.load(BASELINE, collector.Path("/nonexistent"))
    end = history["synced_at"]
    timeline = Timeline(list(history["runs"].values()), list(history["publishes"].values()), end)
    assert timeline.window("run_success", "30d", end) == (91, 92)
    assert timeline.window("schedule_coverage", "30d", end) == (85, 720)
    good, valid = timeline.window("data_freshness", "30d", end)
    assert good / valid == pytest.approx(0.2462, abs=5e-5)


def test_slots_follow_the_cron_that_was_live():
    slots = slot_starts(ts("2026-11-07T11:00:00Z"))
    assert slots[-4:] == [ts(f"2026-11-07T{t}:00Z") for t in ("03:00", "06:00", "09:17", "10:17")]


def test_hour_that_never_ran_is_a_failure():
    runs = [run(T0 + 60), run(T0 + 2 * HOUR + 60)]  # nothing in the second hour
    t = Timeline(runs, [], T0 + 3 * HOUR)
    assert t.window("schedule_coverage", "1h", T0 + HOUR) == (1, 1)
    assert t.window("schedule_coverage", "1h", T0 + 2 * HOUR) == (0, 1)
    assert t.window("schedule_coverage", "6h", T0 + 3 * HOUR) == (2, 6)


def test_open_slot_is_not_judged_early():
    t = Timeline([], [], T0 + HOUR - 1)
    assert t.window("schedule_coverage", "1h", T0 + HOUR - 1) == (0, 1)  # only the previous slot
    assert t.totals["schedule_coverage"].times[-1] == T0


def test_two_runs_in_one_slot_cover_one_slot():
    t = Timeline([run(T0 + 60), run(T0 + 1800)], [], T0 + HOUR)
    assert t.window("schedule_coverage", "1h", T0 + HOUR) == (1, 1)


@pytest.mark.parametrize("event,covered", [("schedule", 1), ("repository_dispatch", 1), ("workflow_dispatch", 0)])
def test_only_automatic_runs_count_for_coverage(event, covered):
    t = Timeline([run(T0 + 60, event=event)], [], T0 + HOUR)
    assert t.window("schedule_coverage", "1h", T0 + HOUR) == (covered, 1)


@pytest.mark.parametrize("fields,good", [
    ({}, 1),
    ({"commit": ""}, 0),  # green, but published nothing
    ({"conclusion": "failure", "commit": ""}, 0),
    ({"conclusion": "cancelled", "commit": ""}, 0),
])
def test_run_success_needs_a_publish(fields, good):
    assert Timeline([run(T0, **fields)], [], T0 + HOUR).window("run_success", "1h", T0 + HOUR) == (good, 1)


def test_unfinished_run_is_not_counted_yet():
    r = run(T0) | {"ended_at": None, "conclusion": None}
    assert Timeline([r], [], T0 + HOUR).window("run_success", "1h", T0 + HOUR) == (0, 0)


def test_freshness_counts_only_time_under_the_limit():
    t = Timeline([], [version(T0), version(T0 + 5 * HOUR)], T0 + 6 * HOUR)
    # Fresh for hours 0-2, stale for 2-5, fresh again from 5.
    assert t.window("data_freshness", "6h", T0 + 6 * HOUR) == (3 * HOUR, 6 * HOUR)
    assert t.window("data_freshness", "1h", T0 + 5 * HOUR) == (0, HOUR)


def test_age_runs_from_export_not_from_deployment():
    t = Timeline([], [version(T0, exported=T0 - HOUR)], T0 + 2 * HOUR)
    assert dict((n, v) for n, _, v in t.samples(T0 + HOUR))["internsearch_data_age_seconds"] == 2 * HOUR
    assert t.window("data_freshness", "6h", T0 + 2 * HOUR) == (FRESH_LIMIT - HOUR, 2 * HOUR)


def test_older_version_deployed_late_does_not_reset_freshness():
    t = Timeline([], [version(T0 + 60, exported=T0), version(T0 + 120, exported=T0 - HOUR)], T0 + HOUR)
    assert t.totals["data_freshness"].age(T0 + 180) == 180


def test_no_age_before_the_first_publish():
    names = {n for n, _, _ in Timeline([], [], T0).samples(T0)}
    assert "internsearch_data_age_seconds" not in names


def test_every_slo_reports_a_target():
    got = {l["slo"]: v for n, l, v in Timeline([], [], T0).samples(T0) if n == "internsearch_slo_objective_ratio"}
    assert got == OBJECTIVES == {"run_success": 0.98, "schedule_coverage": 0.90, "data_freshness": 0.95}
