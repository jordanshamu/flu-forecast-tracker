# Flu Forecast Tracker

Every week this repository forecasts flu hospital admissions for the US, the 50 states, DC and
Puerto Rico, one to four weeks ahead. Each forecast is committed before the week it predicts
has happened, scored automatically once the data comes in, and compared with CDC FluSight's
ensemble and baseline forecasts for the same targets. It runs on GitHub Actions with no API
keys and no paid services.

The target and file format are the same as CDC's FluSight 2026-27 challenge (weekly
laboratory-confirmed influenza hospital admissions, 23 quantiles), so the scores are directly
comparable with FluSight's. Nothing here is submitted to FluSight.

## How it works

```mermaid
flowchart TD
    W1[Wednesday: NHSN preliminary release] --> F[forecast.yml, runs from about noon to 9 PM ET]
    F --> P[pull data, save snapshot, validate]
    P -->|validation fails| A[alert issue, no forecast]
    P -->|new week not in, before 19:30 ET| R[wait for the next run]
    P -->|new week in, or after 19:30 ET| M[refit models on the data as known now]
    M --> C[hub format check]
    C --> L[commit forecasts/DATE/ and meta.json before 11 PM ET]
    T[Thursday: check.yml] -->|no forecast| A
    W2[Friday: NHSN official release] --> S[score.yml on Saturday]
    S --> S2[pull, snapshot, validate, log revisions]
    S2 --> S3[score every forecast whose weeks now have data, plus FluSight's]
    S3 --> S4[results/, README block, alerts]
```

- `forecasts/<reference_date>/`: the primary model's forecast in FluSight format and
  `meta.json` (data snapshot used, model version, Actions run).
- `shadow/<reference_date>/`: the other models, forecast every week but never primary.
- `data/snapshots/`: every data pull, unchanged, with SHA-256 hashes in `index.jsonl`.
- `results/`: scores and summaries, computed separately for live, rehearsal and backtest.

## Why the timing can be trusted

A git commit date is written by whoever makes the commit and can be set to anything, so it
proves nothing. The record that counts is GitHub's own: each forecast's `meta.json` names the
Actions run that made it (run ID, link, and the start time taken from GitHub's API). That run's
page shows when GitHub started it; its log prints the SHA-256 of every forecast file it wrote
and the commit it pushed; and the repository's Activity page lists each push with GitHub's own
timestamp. Step logs are kept only for the repository's log retention period, so the hashes in
a log can be checked within that window.

Also enforced in code and tests:
- No live forecast is written within 10 minutes of the 11 PM ET deadline, so the push lands
  before it, and a live run only ever forecasts the round that is open.
- One primary forecast per week: a run stops if one exists; files are written to a staging
  folder and moved into place in one step, so a round is complete or absent; nothing is ever
  opened in a mode that could overwrite.
- A committed forecast is only ever added: the commit step refuses any change, deletion or
  rename under `forecasts/`, `shadow/` or `rehearsals/`; a test checks the whole history; and
  scoring refuses a file whose SHA-256 differs from the one recorded when it was made.

## Results

Rendered from files in `results/` by `flutrack report`; CI fails if this block does not match
them.

<!-- results:start -->

### Backtest (retrospective)

**Development seasons: 2023-24, 2024-25** (truth: hub vintage 2026-12-09; 95% bootstrap intervals over rounds in brackets)

| Model | Mean WIS | Relative WIS vs FluSight-baseline | Relative WIS vs FluSight-ensemble | 50% coverage | 95% coverage | Targets | Rounds |
|---|---|---|---|---|---|---|---|
| baseline | 174.6 (127.9 to 224.0) | 1.03 (1.00 to 1.08) | 1.50 (1.31 to 1.78) | 29% (23% to 36%) | 81% (75% to 87%) | 12,078 | 57 |
| damped_trend | 165.5 (111.7 to 227.4) | 0.98 (0.76 to 1.22) | 1.42 (1.14 to 1.78) | 44% (39% to 48%) | 86% (83% to 90%) | 12,078 | 57 |
| lgbm_pool | 134.2 (93.0 to 180.3) | 0.79 (0.64 to 0.96) | 1.15 (1.02 to 1.31) | 35% (30% to 39%) | 81% (76% to 86%) | 12,078 | 57 |
| qavg | 117.7 (82.7 to 156.2) | 0.70 (0.60 to 0.80) | 1.01 (0.92 to 1.13) | 45% (41% to 49%) | 90% (87% to 93%) | 12,078 | 57 |
| FluSight-ensemble | 116.3 (79.5 to 157.7) | n/a | n/a | 50% (45% to 56%) | 87% (82% to 92%) | 12,078 | 57 |
| FluSight-baseline | 169.2 (124.3 to 214.9) | n/a | n/a | 30% (23% to 37%) | 81% (75% to 87%) | 12,078 | 57 |

Selection rule (mean of per-season relative WIS vs FluSight-baseline): **qavg**.

**Held-out season: 2025-26** (truth: hub vintage 2026-12-09; 95% bootstrap intervals over rounds in brackets)

| Model | Mean WIS | Relative WIS vs FluSight-baseline | Relative WIS vs FluSight-ensemble | 50% coverage | 95% coverage | Targets | Rounds |
|---|---|---|---|---|---|---|---|
| baseline | 177.0 (104.7 to 260.2) | 1.01 (1.00 to 1.02) | 1.54 (1.36 to 1.73) | 41% (29% to 55%) | 86% (78% to 94%) | 5,936 | 28 |
| damped_trend | 204.6 (96.1 to 338.3) | 1.17 (0.73 to 1.78) | 1.78 (1.19 to 2.44) | 37% (31% to 42%) | 81% (75% to 85%) | 5,936 | 28 |
| lgbm_pool | 94.0 (57.3 to 133.6) | 0.54 (0.46 to 0.65) | 0.82 (0.70 to 0.98) | 36% (32% to 39%) | 85% (82% to 88%) | 5,936 | 28 |
| qavg | 140.7 (75.9 to 219.1) | 0.80 (0.59 to 1.10) | 1.22 (0.95 to 1.53) | 38% (34% to 42%) | 85% (81% to 89%) | 5,936 | 28 |
| FluSight-ensemble | 115.2 (67.0 to 170.1) | n/a | n/a | 52% (44% to 61%) | 90% (84% to 95%) | 5,936 | 28 |
| FluSight-baseline | 174.9 (103.7 to 256.6) | n/a | n/a | 43% (31% to 56%) | 86% (78% to 94%) | 5,936 | 28 |

### Live record since Dec 16, 2026

No live forecast has been scored yet.

<!-- results:end -->

The backtest forecasts are retrospective: they were made after the fact from the FluSight
hub's archive, using for each round only the data released by that round's deadline.
FluSight-ensemble's and FluSight-baseline's forecasts in the same tables were made in real time.

## Models

Four models, all refit every week (details in [docs/MODELS.md](docs/MODELS.md)):

- **baseline**: last observed count as the median, spread from past week-over-week changes
  (the idea behind FluSight's baseline).
- **damped_trend**: per-location trend on the log scale that fades each week ahead, with the
  location's own past errors as the spread.
- **lgbm_pool**: LightGBM quantile models trained on all locations together, on log changes.
- **qavg**: the average of damped_trend's and lgbm_pool's quantiles.

The primary model was chosen by a rule fixed before any scoring (lowest average relative WIS
against FluSight-baseline over the 2023-24 and 2024-25 seasons): qavg, on 2026-12-10. 2025-26
is held out and run once. After that, a changed model runs in shadow for at least 4 scored weeks and replaces the
primary only if its relative WIS over those weeks is lower. Every version is logged in
[CHANGELOG.md](CHANGELOG.md) and each promotion is tagged.

Scores: WIS (weighted interval score), absolute error of the median, and 50% and 95%
interval coverage. Relative WIS is a model's mean WIS divided by the comparator's on exactly the
same targets, with bootstrap intervals over forecast dates. Live scores are provisional until
the target week plus 28 days, then frozen.

## Fallbacks

- If the primary model crashes or fails the format check, the baseline's forecast is committed
  as that week's primary, marked `fallback: true` in `meta.json` (and on the dashboard), and an
  alert is opened.
- If the data fails validation, runs stop and alert. Only the last scheduled run (01:43 UTC
  Thursday) forecasts from the newest pull that passed validation, flagged `stale_data`.
- Nothing is written after the deadline, so a missed week stays missed.

## Monitoring

A GitHub issue labelled `alert` is opened (or commented on) when data validation fails, a
forecast uses stale data or is missing, a past week is revised by more than the threshold,
reporting hospitals drop sharply, the rolling 4-week relative WIS goes above 1, or 95%
coverage over the last 8 scored weeks falls below 80%. Thresholds and the reasons for them are
in [configs/monitoring.yaml](configs/monitoring.yaml).

## Run it locally

Python 3.12.

```bash
make install     # exact versions from requirements.txt
make check       # lint, tests, the whole weekly cycle on fixtures (offline), README check
flutrack check-file forecasts/<date>/<file>.csv   # hub format check for one file
make backtest-dev   # downloads a sparse copy of the FluSight hub first
```

Live data comes in only through GitHub Actions (`forecast.yml`, `score.yml`); locally,
everything runs on the fixtures in `tests/fixtures/`.

## Limitations

- One forecaster, and a short live record: early intervals are wide.
- The backtest is retrospective. It uses only data available at each deadline, but the models
  were designed after those seasons happened.
- Before July 2025 the hub's archive does not record exact release dates. The backtest assumes
  each of those vintages was released on the Wednesday after its newest week, the hub's
  weekly update day; FluSight-baseline's real-time forecasts match that in most rounds
  (evidence and the history of this choice in [docs/DESIGN.md](docs/DESIGN.md)). A few
  development rounds at the start of 2023-24 saw a week that real-time forecasters did not yet
  have, and a few rounds had a week less; `results/backtest/timing_sensitivity.json` repeats
  the selection and the held-out comparison without them, and the selection does not change.
  The held-out season does not depend on the release-date assumption.
- Counts are revised after release. Live scores stay provisional for 4 weeks; later revisions
  do not change a frozen score.
- Rehearsal forecasts are a test of the machinery, not real-time forecasts, and are never
  counted.

## Data and attribution

- Hospital admissions: NHSN Weekly Hospital Respiratory Data, CDC, via data.cdc.gov
  (preliminary dataset mpgq-jmmr, official dataset ua7e-t2fy).
- CDC FluSight forecast hub (https://github.com/cdcepi/FluSight-forecast-hub, MIT): the
  location list and the archive of past data versions used for the backtest.
- FluSight-ensemble and FluSight-baseline forecasts (CC-BY-4.0), CDC FluSight; used as
  comparators, see [data/flusight/README.md](data/flusight/README.md).

MIT License.
