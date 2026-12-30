"""The real client against canned HTTP answers, to check the URLs it asks for."""
import io
import json
from urllib.parse import parse_qs, urlsplit

import pytest

import collector
from slo import ts

SINCE = ts("2026-12-29T00:00:00Z")


@pytest.fixture
def web(monkeypatch):
    asked, answers = [], []

    def urlopen(request, timeout):
        url = request if isinstance(request, str) else request.full_url
        asked.append((urlsplit(url).path, {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}, getattr(request, "headers", {})))
        return io.BytesIO(json.dumps(answers.pop(0)).encode())

    monkeypatch.setattr(collector.urllib.request, "urlopen", urlopen)
    return asked, answers


def test_runs_reads_every_page(web):
    asked, answers = web
    answers += [{"workflow_runs": [{"id": i} for i in range(100)]}, {"workflow_runs": [{"id": 100}]}]
    assert len(collector.GitHub().runs("job-monitor.yml", SINCE)) == 101
    assert asked[0][0] == "/repos/jordecoder/internsearch/actions/workflows/job-monitor.yml/runs"
    assert asked[0][1] == {"per_page": "100", "page": "1", "created": ">=2026-12-29T00:00:00Z"}
    assert asked[1][1]["page"] == "2"


def test_commits_asks_only_for_the_published_file_on_main(web):
    asked, answers = web
    answers.append([])
    assert collector.GitHub().commits(SINCE) == []
    assert asked[0][1] | {"path": "docs/jobs.json", "sha": "main", "since": "2026-12-29T00:00:00Z"} == asked[0][1]


def test_finished_at_uses_the_last_job(web):
    web[1].append({"jobs": [{"completed_at": "2026-12-29T01:00:00Z"}, {"completed_at": "2026-12-29T02:00:00Z"}, {"completed_at": None}]})
    assert collector.GitHub().finished_at(1) == ts("2026-12-29T02:00:00Z")
    web[1].append({"jobs": []})
    assert collector.GitHub().finished_at(1) is None


def test_exported_at_is_read_from_the_file(web):
    web[1].append({"exported_at": "2026-12-29T01:00:00.123456+00:00", "total": 1, "jobs": ["x" * 1000]})
    assert collector.GitHub().exported_at("abc") == pytest.approx(ts("2026-12-29T01:00:00Z"), abs=1)


def test_token_is_sent_only_when_given_and_never_to_the_file_host(web):
    asked, answers = web
    answers += [[], [], {"exported_at": "2026-12-29T01:00:00+00:00"}]
    collector.GitHub().commits(SINCE)
    gh = collector.GitHub("t0ken")
    gh.commits(SINCE)
    gh.exported_at("abc")
    assert ["Authorization" in headers for _, _, headers in asked] == [False, True, False]
