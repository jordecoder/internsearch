import io
import re

import backfill
import collector
import exporter
from slo import HOUR, Timeline

BASELINE = collector.Path(__file__).resolve().parents[2] / "baseline"
HISTORY = collector.load(BASELINE, collector.Path("/nonexistent"))
END = HISTORY["synced_at"]


def values(text):
    return dict(re.findall(r"^(internsearch_\S+) (\S+)", text, re.M))


def test_metrics_page_reports_the_baseline():
    v = values(exporter.State(HISTORY).render(END + 60))
    assert v['internsearch_slo_good_events{slo="schedule_coverage",window="30d"}'] == "85"
    assert v['internsearch_slo_valid_events{slo="schedule_coverage",window="30d"}'] == "720"
    assert float(v["internsearch_exporter_last_sync_timestamp_seconds{}"]) == END


def test_slos_disappear_when_github_cannot_be_read():
    text = exporter.State(HISTORY).render(END + exporter.MAX_STALE + 1)
    assert "internsearch_slo" not in text and "internsearch_exporter_last_sync_timestamp_seconds" in text


def test_failed_poll_is_counted_and_keeps_serving(tmp_path, monkeypatch):
    monkeypatch.setattr(exporter, "STORE", tmp_path / "h.json")
    monkeypatch.setattr(collector, "sync", lambda *a: (_ for _ in ()).throw(OSError("offline")))
    state = exporter.State(HISTORY)
    exporter.poll_once(None, state)
    assert values(state.render(END))["internsearch_exporter_sync_failures_total{}"] == "1"


def test_backfill_ends_on_the_values_the_live_exporter_reports():
    timeline = Timeline(list(HISTORY["runs"].values()), list(HISTORY["publishes"].values()), END)
    out = io.StringIO()
    count = backfill.write_openmetrics(timeline, END - HOUR, END, out)
    lines = out.getvalue().splitlines()
    assert lines[-1] == "# EOF" and count == sum(not l.startswith("#") for l in lines)
    scraped = "".join(f',{k}="{v}"' for k, v in backfill.SCRAPE_LABELS.items())
    last = {l.rsplit(" ", 2)[0].replace(scraped, "").replace(scraped[1:], ""): l.rsplit(" ", 2)[1]
            for l in lines if l.endswith(f" {END:.0f}")}
    live = values(exporter.State(HISTORY).render(END))
    assert last and all(live[k] == v for k, v in last.items())


def test_backfill_leaves_a_running_prometheus_alone(tmp_path, monkeypatch):
    (tmp_path / "block").mkdir()
    monkeypatch.setenv("PROMETHEUS_DATA", str(tmp_path))
    monkeypatch.setattr(backfill, "prometheus_running", lambda url: True)
    backfill.main()
    assert (tmp_path / "block").exists()


def test_backfill_labels_match_the_scrape_config():
    config = (BASELINE.parent / "prometheus" / "prometheus.yml").read_text()
    assert f"job_name: {backfill.SCRAPE_LABELS['job']}" in config
    assert f'targets: ["{backfill.SCRAPE_LABELS["instance"]}"]' in config
