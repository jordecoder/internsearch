# SLO monitoring

Shows whether the hourly job monitor meets the objectives in
[docs/slo.md](../docs/slo.md). It runs on your own computer with Docker, and
everything in it is free.

| Part | What it does |
|---|---|
| `exporter/` | Reads runs, publishes and deployments from GitHub and turns them into SLO metrics |
| `prometheus/` | Stores the metrics and checks the alert rules |
| `alertmanager/` | Sends alerts to Telegram |
| `grafana/` | The dashboard, loaded from files |
| `baseline/` | Run and publish history from June to December 2026, as CSV |

## Start it

You need Docker Desktop. In this folder:

```bash
docker compose up -d --build
```

Then open <http://localhost:3000>. The graphs start in June 2026.

No GitHub token is needed because the repo is public. If you do want to use one,
put `GITHUB_TOKEN=...` in `monitoring/.env`, which git ignores.

## Get alerts on Telegram

1. Copy `.env.example` to `.env` in this folder.
2. Fill in the bot token and chat ID that the job monitor already uses.
3. Start the stack again with `docker compose up -d`.

To send yourself a test message, which arrives after about a minute:

```bash
docker compose exec alertmanager amtool --alertmanager.url=http://localhost:9093 alert add TestAlert --annotation=summary="Test message" --annotation=action="Nothing to do."
```

Alerts only work while this computer is on. The rules and windows are explained in
[docs/slo.md](../docs/slo.md#alerts).

## Hourly timer

GitHub's own cron starts only about 3 of 24 runs a day, so
`.github/workflows/timer.yml` starts the job every hour instead. It waits 55
minutes, starts the job, checks the live data and starts itself again. Waiting uses
no runner time. GitHub's cron stays on as a backup.

To set it up:

1. In the repo, open **Settings > Environments** and create an environment named
   `hourly-timer`.
2. Tick **Wait timer**, enter `55` and save.
3. Open **Actions > Hourly timer** and click **Run workflow**. It keeps itself going
   from there.

To stop it, disable the workflow in the Actions tab. If the wait timer is missing,
the workflow fails on purpose instead of looping without a pause.

It also sends a Telegram alert when the live data is 3 hours old, so you hear about
problems while your computer is off. What it can and can't catch is in
[docs/slo.md](../docs/slo.md#what-the-alerts-depend-on).

## After your computer was off

The exporter catches up by itself, but the graphs keep a gap for the time it was
off. To fill it, rebuild the history:

```bash
docker compose down
```

```bash
docker compose up -d
```

## How it works

- The exporter saves every run and publish. The SLOs are calculated from that
  record, not from what Prometheus happened to scrape, so a gap in the graphs
  never changes an SLO figure.
- On each start, `backfill.py` writes the history since June as OpenMetrics text
  and `promtool` turns it into Prometheus data. The live metrics and the backfill
  use the same function, so they always agree.
- If GitHub can't be read for 30 minutes, the SLO metrics disappear instead of
  showing unknown runs as missed.
- When the workflow's cron changes, update `SCHEDULE` in `exporter/slo.py`.

## Tests

```bash
python -m pytest exporter/tests
```

```bash
docker compose exec -w /etc/prometheus prometheus promtool test rules rules_test.yml
```
