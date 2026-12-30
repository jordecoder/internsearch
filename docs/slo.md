# Service level objectives: job monitor

These objectives cover `.github/workflows/job-monitor.yml`, which fetches job
listings, exports them and publishes `docs/jobs.json` to the live dashboard.

- **SLI (service level indicator):** a measured number that shows how well the
  service is working.
- **SLO (service level objective):** the target for an SLI over a set window.
- **Error budget:** the amount of failure an SLO allows, which is 100% minus the
  target.

All three SLOs use a rolling 30-day window. All times are UTC.

## Objectives

| SLO | Target | Error budget over 30 days |
|---|---|---|
| Run success | 98% | 2% of completed runs (14 of 720 at one run an hour) |
| Schedule coverage | 90% | 72 of 720 hourly slots |
| Data freshness | 95% | 36 of 720 hours |

## Definitions

### Run success

    good  = completed job-monitor runs with conclusion "success" that also
            committed a new docs/jobs.json
    valid = all completed job-monitor runs, whatever triggered them
    SLI   = good / valid

- A green run that published nothing is a failure. The export and publish steps
  use `continue-on-error`, so the run's own status can't be trusted alone.
- A cancelled run is a failure.
- If there were no runs, the SLI is "no data", not 100%. Schedule coverage
  catches that case.

### Schedule coverage

    good  = cron slots in which an automatic run started before the next slot
    valid = all cron slots whose window has ended
    SLI   = good / valid

- A slot that never ran is a failure, even though GitHub keeps no record of it.
- Slots follow the cron that was live at the time: every 3 hours until
  2026-11-07 08:44, then hourly at minute 17.
- An automatic run is one started by GitHub's cron or by the hourly timer, whose
  runs are titled "Timed run". Runs started by a person or by the ReadyTalent
  extension do not count.
- GitHub does not report which slot a delayed run belonged to. A run is credited
  to the slot it started in.

### Data freshness

    good  = minutes in which (now - exported_at of the live jobs.json) < 2 hours
    valid = all minutes in the window
    SLI   = good / valid

- Age is measured from the version live on GitHub Pages, not from the commit.
- `exported_at` shows when the data was exported. It does not prove that every
  job source returned results.

## Baseline

Measured at 2026-12-30 07:17 from the GitHub Actions API and git history. The
data is in `monitoring/baseline/`.

| SLO | Last 30 days | Budget used | Best 30-day window |
|---|---|---|---|
| Run success | 98.9% (91 of 92 runs) | 54% | 100% |
| Schedule coverage | 11.8% (85 of 720 slots) | 882% | 98.8% |
| Data freshness | 24.6% (542.7 hours stale) | 1507% | 95.2% |

The best windows for coverage and freshness ended in late August 2026. Coverage
was then measured against 3-hourly slots, which are easier to meet than hourly
ones.

## Why these targets

- **Run success, 98%.** Every full 30-day window so far met it (lowest 98.9%). At
  the current volume of about 92 runs in 30 days, one failure would already miss
  99%.
- **Schedule coverage, 90%.** One missed hour does not make the data stale, so
  this can be looser than freshness. In a simulation with 10% of hours missed at
  random, the data was still fresh 98.8% of the time. Real misses come in
  clusters, so the true figure will be lower.
- **Data freshness, 95%.** This is the objective users feel. The dashboard gained
  about 7 new listings a day in the last 30 days, so a 2-hour limit is quick
  enough. It is a demanding target: since the first full window on 28 July, only
  the 30-day windows ending in a 12-hour stretch on 26 August 2026 met it. Meeting
  it again depends on fixing the missed schedules.

## Alerts

**Burn rate** is how fast the error budget is being spent. At 1x, the budget lasts
exactly 30 days. At 6x, it lasts 5 days.

| Alert | Fires when | Budget used by then | Meaning |
|---|---|---|---|
| Fast burn | 6x or more over the last 6 hours, and still 6x over the last hour | 5% | Something broke. Check now. |
| Slow burn | 1x or more over the last 3 days, and still 1x over the last 6 hours | 10% | A steady leak. Look within a day or two. |

The long window shows the problem is real. The short window shows it is still
happening, so an alert doesn't fire for something that has already recovered.

### Why not the usual windows

A common fast alert is 14.4x over 1 hour, checked against the last 5 minutes. It
is made for services with many requests a second. This job runs about once an hour,
so it doesn't work here:

- **It could never fire for coverage.** With a 90% target, missing every hour is a
  10x burn, which is the highest possible value.
- **One hour holds one slot.** A single late run would look like a 100% failure.
  Six hours holds six slots, so the fast alert needs four of them to be missed.
- **Five minutes usually holds no runs at all.** The short windows are 1 hour and
  6 hours, so there is something to measure.

Two more rules keep the messages useful:

- **Run success needs at least two bad runs.** One failure out of six is already an
  8x burn.
- **Alerts hold for 3 hours (fast) or 6 hours (slow) after clearing.** Otherwise
  each run that does start would clear the alert and the next gap would send it
  again. Replayed over 8 November to 29 December, this cuts new fast alerts from
  6.2 a day to 0.1.

### Tested against history

The rules were replayed over the backfilled data:

- **8 to 25 August, when schedules worked:** no fast alerts and one slow alert, on
  9 August, caused by an outage on 6 August still being in the 3-day window.
- **26 August, when schedules dropped off:** the fast freshness alert would have
  fired at 00:30 on 27 August, just under 4 hours after the last publish.

### What the alerts depend on

Prometheus evaluates the alerts and reads GitHub's API, so they don't depend on
GitHub's scheduler. They do need the computer running them to be on.

A **dead man's switch** raises an alert when an expected signal stops, and it works
while that computer is off. `timer.yml` does this without any outside service:

- **The timer watches the data.** Every hour it reads the live dashboard's data and
  sends a Telegram alert once it is 3 hours old. It runs on a wait timer, not on
  GitHub's scheduler.
- **GitHub's scheduler watches the timer.** If the timer stops, its cron backup gets
  through, restarts it and says so on Telegram.
- **Prometheus watches both** while the computer is on.

What this can't catch is GitHub Actions being down completely while the computer is
off. Only a service outside GitHub could. The cron backup can also take several
hours to start, so a stopped timer may go unnoticed for that long.

## When the budget is spent

- **Budget left:** changes to the workflow can go ahead as normal.
- **Budget spent:** reliability fixes come before new job sources or features
  until the 30-day SLI is back above target.

Review the targets after 30 days of data from the fixed schedule.
