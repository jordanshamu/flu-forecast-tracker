# Design notes

Decisions and the reasons for them. Facts about the FluSight hub were checked against the
hub's own files on 2026-12-10 (hub commit 0d8b9c4).

## Target and format

- Target `wk inc flu hosp`: weekly confirmed flu hospital admissions, per FluSight 2026-27.
- Horizons 0 to 3 only. The hub accepts -1 to 3 and all are optional in `hub-config/tasks.json`;
  -1 is never scored, and when the new week is in it is already observed.
- Every file is valid hub format, so a later submission would be a copy.

## Data

- Source: NHSN Weekly Hospital Respiratory Data on data.cdc.gov. Preliminary release on
  Wednesdays (dataset mpgq-jmmr), official release on Fridays (ua7e-t2fy).
- Columns pulled: weekendingdate, jurisdiction, totalconfflunewadm, and
  totalconfflunewadmhosprep (hospitals reporting flu admissions; found in the dataset's
  column metadata).
- Every pull is kept unchanged in `data/snapshots/<dataset>/<UTC time>.csv.gz` and listed in
  `data/snapshots/index.jsonl` with its SHA-256, row count and newest week. Files are opened in
  exclusive-create mode, so an existing snapshot cannot be overwritten.
- NHSN codes jurisdictions as postal abbreviations, `USA`, regions and territories. Only the 50
  states, DC and Puerto Rico are kept, mapped to FIPS codes with the hub's `locations.csv`. The
  national value is their sum, as FluSight defines it. NHSN's own `USA` row is compared with
  that sum on every pull and any difference is reported (it can include other territories).
- Reporting history: mandatory reporting of flu admissions began in February 2022, so training
  data starts with the week ending 2022-02-05. Reporting was voluntary from May 1 to Nov 1,
  2024, and US counts drop sharply over those months (monthly averages in
  `results/hub_checks.json`, key `us_monthly_mean_weekly_admissions_2024`). Those weeks (ending
  2024-05-04 to 2024-11-02) are set to missing for every model.

## as_of: what was known when

`as_of(t)` returns every location-week value as it was known at time t, with the time each value
was released. Every value it returns was released at or before t (a property test checks this
for random t).

- From our own pulls, once any exists before t: the newest pull of each dataset made at or
  before t; where the two overlap, the more recent pull wins.
- Before that, from the hub's `target-data/time-series.csv`, which keeps every weekly
  vintage: the newest vintage released at or before t.

### When was each hub vintage known?

The hub's `as_of` column means two different things:

- From 2025-07-23 on, it is a Wednesday: the release date. The vintage holds data through the
  Saturday four days earlier. Treated as released at noon ET that Wednesday.
- Up to 2025-07-05, it is a Saturday, and the vintage holds data through that same Saturday,
  so it cannot have been released on that date. The hub README calls it the release's
  reference date. A Saturday label L is treated as released on Wednesday L + 4 at noon ET, the
  day the hub updates its target data ("every Wednesday by midday", hub target-data README).
  For a Wednesday forecast this means data through the Saturday before, the same as in live
  operation.
- Evidence, recomputed by `flutrack hub-checks` in the backtest workflow and saved in
  `results/hub_checks.json`: FluSight-baseline's horizon-0 median is its last observed value,
  and in both development seasons it almost always equals week R - 7 from the vintage labeled
  R - 7, and almost never week R - 14 (`flusight_baseline_last_value`). So real-time
  forecasters had week R - 7 on the due Wednesday.
- History of this decision: the first version (until 2026-12-10) assumed Friday L + 6, based
  on the 2023-24 FluSight-ensemble's horizon -1 forecasts (`ensemble_h_minus_1_2023_24`: wide
  intervals, medians rarely equal to the reported value). That was weak evidence: an ensemble's
  median need not equal a known value. The FluSight-baseline check is direct, so the rule was
  changed to Wednesday L + 4 before the held-out season was scored, and the development
  backtest was rerun (logged with the reason in `results/backtest/RERUN_LOG.jsonl`).
- Where the rule and real time disagree: `backtest_data_timing` in `results/hub_checks.json`
  compares, round by round, the newest week the backtest used with the week FluSight-baseline's
  real-time median came from. A few rounds at the start of the 2023-24 season are "ahead": the
  vintage was apparently not yet available to forecasters that Wednesday, so the backtest saw
  one week more than they did. Some rounds are "behind": the hub has no vintage for that
  Wednesday, so the backtest used the week before. Neither can be corrected now without
  rerunning the development seasons after the held-out season was scored, which the protocol
  forbids. Instead, `flutrack timing-sensitivity` repeats the selection rule and the held-out
  comparison with only the "same" rounds (`results/backtest/timing_sensitivity.json`). The
  selection rule picks the same model without those rounds. The held-out season's vintages
  carry their release dates, so none of its rounds can be "ahead".

## Population limit

The hub's `model-output/README.md` says quantiles above 30% of a location's population fail.
The hub's `hub-config/validations.yml` sets `popn_frac: 0.005` (0.5%) for this target, plus a
check that counts are below the population. The checker enforces 0.5%.

## Model choices

See `docs/MODELS.md` for the math. Why these three candidates:

- damped_trend: a simple per-location rule that captures growth and decline, with its own
  error history as the spread. Easy to explain and hard to break.
- lgbm_pool: pools all 53 locations so small states borrow strength from large ones, works on
  log changes so scale does not matter, and can learn season-phase effects the trend rule
  cannot. Quantile objectives give the 23 levels directly.
- qavg: averaging quantiles of two different models usually helps; FluSight's ensemble works
  the same way.
- Reporting-hospital counts are watched for alerts but not used as features: there is no
  vintage history of them before our own pulls, so a backtest could not use them honestly.

## Backtest

- Seasons with usable vintages: 2023-24 (first vintage 2023-09-23) and 2024-25 (from
  FluSight's 2024-11-23 round, after mandatory reporting resumed) for development; 2025-26
  held out. 2022-23 has no vintages, so it is training data only.
- Rounds: every reference date with a FluSight-ensemble file in that season.
- For each round: train only on `as_of(round deadline)`, forecast, score against one fixed
  final vintage (as_of label 2026-12-09).
- Selection rule, committed in `configs/backtest.yaml` before any model was scored: lowest
  average over the two development seasons of relative WIS against FluSight-baseline. Applied
  on 2026-12-10 (see `CHANGELOG.md`).
- The dev run writes `results/backtest/frozen.json` with SHA-256 hashes of the model code and
  settings. The held-out run refuses to start if they changed, and both runs are logged in
  `results/backtest/RERUN_LOG.jsonl`. A dev rerun is refused once the held-out season is scored.
- FluSight's forecasts were made in real time; ours are made now from archived vintages. Using
  only data available at the time removes the most direct advantage of hindsight, but the
  model designs were still chosen later.
- What else the backtest could see, stated plainly:
  - The model code and settings were written before any score was computed, but during
    development the test fixtures held real counts from August 2025 on, which includes the
    held-out season. One setting was changed after looking at fixture forecasts: the damped
    trend's `min_origin_count` (its upper quantiles were absurd). That was a fix for broken
    tails, not tuning for a score; no score on 2025-26 data was computed before the held-out
    run.
  - Populations come from the hub's current `locations.csv` for every season. They only set
    the scale of a feature and the format limit, but they are newer than the early rounds.
  - Code changed after the held-out run (the fixes from the review below), including files
    whose hashes were frozen. The held-out results are tied to the commit recorded in
    `results/backtest/RERUN_LOG.jsonl`. The later changes are to how our own pulls are used, to
    the format check and to the live job; none touches the hub-vintage, model or scoring code
    the backtest runs.

## Scoring

- WIS from the 23 quantiles (Bracher et al. 2021): median plus 11 central intervals, divided by
  11.5. Equivalent to the summed quantile (pinball) loss divided by 11.5; a test checks this.
- Absolute error of the median; 50% and 95% interval coverage (bounds included).
- Relative WIS: mean WIS of a model divided by the comparator's mean WIS on exactly the targets
  both scored. Interval: resample reference dates with replacement 2,000 times. Dates, not
  single targets, because forecasts made on the same date share data and epidemic phase.
  This is a plain ratio, not FluSight's pairwise geometric-mean relative WIS.
- Live scores are provisional until target week + 28 days, then frozen at the next scoring run;
  later revisions do not change a frozen score.

## Live operation

- Wednesday runs (`forecast.yml`) at eight odd-minute times between 17:13 and 01:43 UTC. Before
  19:30 ET a run forecasts only if the new week is in; after it, a run forecasts with whatever
  data exists and records `stale_data: true`. In winter the last run is at 20:43 ET, in summer
  21:43 ET, both well before 11 PM ET. A test checks every cron time against the deadline in
  both seasons.
- No live forecast is written within `write_margin_minutes` (10) of the deadline, checked at
  the start, after the models run, and just before the files are moved into place. A live run
  only forecasts the round that is open; any other reference date is refused (other dates are
  rehearsals), and a reference date must be a Saturday.
- Exactly one primary forecast per reference date:
  - every job first moves to the newest `main`, because a queued or re-run job checks out the
    commit from when it was triggered and could miss a forecast pushed since;
  - a run stops if `forecasts/<date>/meta.json` exists, and stops with an alert if the folder
    exists without it (an earlier run stopped part way);
  - files are written to a staging folder in `build/` and each folder is moved into place
    with one rename, which fails if the folder exists; files are opened in exclusive-create
    mode; runs are serialized by a concurrency group;
  - the commit step refuses any change, deletion or rename of a committed file under
    `forecasts/`, `shadow/` or `rehearsals/` (CI does not run on pushes made by workflows, so
    the history test alone would only catch it later); a test checks the whole history;
  - scoring refuses a forecast whose SHA-256 differs from the one in its `meta.json`, or whose
    `meta.json` mode does not match the folder.
- Append-only logs (`index.jsonl`, the validation and alert logs, `revisions.csv`,
  `RERUN_LOG.jsonl`) use git's union merge, so two runs pushing at about the same time keep
  both runs' lines instead of failing on a conflict.
- Every pull is indexed, including one that cannot be parsed; a pull counts as usable only
  once its validation has passed. Revisions are measured against the last usable pull.
- Live, shadow, rehearsal and backtest forecasts live in separate folders (`forecasts/`,
  `shadow/`, `rehearsals/`, `results/backtest/`), and scoring reads each set separately into
  `results/live/`, `results/rehearsal/` and `results/backtest/`.
- Fallbacks, decided before the first live forecast:
  - If the primary model crashes or fails the format check, the baseline's forecast is
    committed as that week's primary forecast, with `fallback: true` and the reason in
    `meta.json`; an alert is opened and the dashboard marks the week. The baseline always runs
    for this reason, even when it is not configured as a shadow model.
  - If the data fails validation or cannot be downloaded, the run stops and alerts and a later
    run tries again. The exception is the last scheduled run (`final_run_utc`, 01:43 UTC
    Thursday, the last cron line; a test keeps them in step): it forecasts from the newest pull
    that passed validation and sets `stale_data`. A pull that failed validation is kept but
    never used.
  - Nothing is written after the deadline, by any path. A missed week stays missed.
  - Any other model that crashes or fails the check is skipped for that week and reported.
- Pushes made with the workflow token do not start other workflows, so each job builds what it
  needs itself.
- Automated commits are made as `github-actions[bot]`, so they are easy to tell apart from
  commits by a person.

## 60-day inactivity

GitHub disables scheduled workflows in public repositories after 60 days without repository
activity. Its documentation does not say whether commits pushed by the workflow token count.
The Saturday scoring job commits every week all year (it snapshots the official release even
off-season), which probably counts, but that is not guaranteed. So `score.yml` and `check.yml`
also re-enable all three scheduled workflows through the API every week
(`gh workflow enable`, which needs `actions: write`); re-enabling restarts the 60-day clock.
