import json

import pytest

import collector
from slo import HOUR, iso, ts

T0 = ts("2026-12-30T10:00:00Z")


class FakeGitHub:
    """Answers with the same fields the GitHub API returns."""

    def __init__(self, runs=(), commits=(), deploys=(), finished=None):
        self._runs, self._commits, self._deploys = list(runs), list(commits), list(deploys)
        self._finished, self.lookups, self.since = finished or {}, [], None

    def runs(self, workflow, since):
        self.since = since
        return self._runs if workflow == collector.MONITOR else self._deploys

    def commits(self, since):
        return self._commits

    def finished_at(self, run_id):
        self.lookups.append(run_id)
        return self._finished.get(run_id)

    def exported_at(self, sha):
        return next(ts(c["commit"]["committer"]["date"]) for c in self._commits if c["sha"] == sha) - 5


def api_run(id, start, end, event="schedule", status="completed", conclusion="success", title="Singapore Internship Job Monitor"):
    return {"id": id, "display_title": title, "event": event, "status": status, "conclusion": conclusion, "created_at": iso(start), "updated_at": iso(end)}


def api_commit(sha, at, author=collector.BOT):
    return {"sha": sha, "commit": {"author": {"name": author}, "committer": {"date": iso(at)}}}


def empty():
    return {"runs": {}, "publishes": {}, "synced_at": T0 - HOUR}


def test_new_run_is_linked_to_its_publish_and_deployment():
    gh = FakeGitHub([api_run(1, T0, T0 + 900)], [api_commit("aaa", T0 + 890)], [api_run(9, T0 + 892, T0 + 930)])
    h = collector.sync(gh, empty(), T0 + HOUR)
    assert h["runs"]["1"]["commit"] == "aaa"
    assert h["publishes"]["aaa"]["live_at"] == T0 + 930
    assert h["synced_at"] == T0 + HOUR


def test_overlapping_run_that_published_nothing_gets_no_commit():
    """24 Dec 2026: a queued run hit a merge conflict. Its window also contains the
    first run's commit, which must not be credited to it."""
    gh = FakeGitHub([api_run(1, T0, T0 + 1050), api_run(2, T0 + 300, T0 + 1700)], [api_commit("aaa", T0 + 1040)])
    h = collector.sync(gh, empty(), T0 + HOUR)
    assert (h["runs"]["1"]["commit"], h["runs"]["2"]["commit"]) == ("aaa", "")


def test_timer_runs_are_told_apart_from_manual_ones():
    gh = FakeGitHub([api_run(1, T0, T0 + 900, "workflow_dispatch", title=collector.TIMER_TITLE), api_run(2, T0, T0 + 900, "workflow_dispatch")])
    h = collector.sync(gh, empty(), T0 + HOUR)
    assert (h["runs"]["1"]["event"], h["runs"]["2"]["event"]) == ("timer", "workflow_dispatch")


def test_timer_starts_the_job_the_way_the_exporter_expects():
    timer = (collector.Path(__file__).resolve().parents[3] / ".github/workflows/timer.yml").read_text(encoding="utf-8")
    assert "inputs[from_timer]=true" in timer
    assert "inputs[send_status_messages]=false" in timer  # or Telegram gets two messages an hour


def test_timer_title_matches_the_workflow():
    workflow = (collector.Path(__file__).resolve().parents[3] / ".github/workflows/job-monitor.yml").read_text(encoding="utf-8")
    assert f"run-name: ${{{{ inputs.from_timer && '{collector.TIMER_TITLE}' ||" in workflow


def test_a_persons_commit_is_not_credited_to_a_run():
    gh = FakeGitHub([api_run(1, T0, T0 + 900)], [api_commit("aaa", T0 + 500, author="jordecoder")])
    assert collector.sync(gh, empty(), T0 + HOUR)["runs"]["1"]["commit"] == ""


def test_run_in_progress_is_completed_by_a_later_sync():
    h = collector.sync(FakeGitHub([api_run(1, T0, T0 + 60, status="in_progress", conclusion=None)]), empty(), T0 + 120)
    assert h["runs"]["1"]["ended_at"] is None
    h = collector.sync(FakeGitHub([api_run(1, T0, T0 + 900)], [api_commit("aaa", T0 + 890)]), h, T0 + HOUR)
    assert h["runs"]["1"]["ended_at"] == T0 + 900 and h["runs"]["1"]["commit"] == "aaa"


def test_deployment_that_finishes_later_is_picked_up():
    commits = [api_commit("aaa", T0 + 890)]
    h = collector.sync(FakeGitHub(commits=commits), empty(), T0 + 900)
    assert h["publishes"]["aaa"]["live_at"] is None
    h = collector.sync(FakeGitHub(commits=commits, deploys=[api_run(9, T0 + 892, T0 + 930)]), h, T0 + HOUR)
    assert h["publishes"]["aaa"]["live_at"] == T0 + 930


def test_failed_deployment_does_not_make_data_live():
    gh = FakeGitHub(commits=[api_commit("aaa", T0)], deploys=[api_run(9, T0 + 2, T0 + 40, conclusion="failure")])
    assert collector.sync(gh, empty(), T0 + HOUR)["publishes"]["aaa"]["live_at"] is None


def test_exact_finish_time_is_looked_up_when_updated_at_was_changed_later():
    gh = FakeGitHub([api_run(1, T0, T0 + 90 * 24 * HOUR), api_run(2, T0, T0 + 900)], finished={1: T0 + 700})
    h = collector.sync(gh, empty(), T0 + HOUR)
    assert h["runs"]["1"]["ended_at"] == T0 + 700 and gh.lookups == [1]


def test_run_cancelled_before_it_started_does_not_break_the_sync():
    gh = FakeGitHub([api_run(1, T0, T0 + 2 * HOUR, conclusion="cancelled")])
    assert collector.sync(gh, empty(), T0 + 3 * HOUR)["runs"]["1"]["ended_at"] == T0 + 2 * HOUR


def test_catches_up_from_the_last_sync_after_downtime():
    gh = FakeGitHub()
    collector.sync(gh, empty() | {"synced_at": T0 - 9 * 24 * HOUR}, T0)
    assert gh.since == T0 - 10 * 24 * HOUR


def test_failed_sync_leaves_the_history_untouched():
    class Broken(FakeGitHub):
        def commits(self, since):
            raise OSError("offline")

    h = empty()
    before = json.dumps(h)
    with pytest.raises(OSError):
        collector.sync(Broken([api_run(1, T0, T0 + 900)]), h, T0 + HOUR)
    assert json.dumps(h) == before


def test_saved_history_round_trips(tmp_path):
    h = collector.sync(FakeGitHub([api_run(1, T0, T0 + 900)]), empty(), T0 + HOUR)
    collector.save(h, tmp_path / "h.json")
    assert collector.load(tmp_path, tmp_path / "h.json") == h
