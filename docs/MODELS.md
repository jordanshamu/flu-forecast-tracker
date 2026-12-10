# Models

Every model is refit each week on the data as known at forecast time and returns the 23
FluSight quantiles for every location and horizons 0 to 3. Settings live in
`configs/models.yaml`; the code is in `src/flutrack/models/`.

All models start from the same table: weeks (rows) by locations (columns) of weekly confirmed
flu admissions, from the week ending 2022-02-05 (mandatory reporting began in February 2022).
Weeks ending 2024-05-04 to 2024-11-02 are set to missing: reporting was voluntary then, and
counts fell because fewer hospitals reported, not because flu fell.

"k" below is the number of weeks from the last observed week to the target week. When the new
week is in on Wednesday, horizon 0 is k = 1 and horizon 3 is k = 4. A stale run adds one.

## baseline (reimplementation of the FluSight baseline idea)

- Median: the last observed count.
- Spread: the location's week-over-week changes over its whole history, mirrored (each change
  d is also counted as -d), so the spread is symmetric around zero.
- For k weeks ahead: draw k changes at random, add them up; 20,000 draws, each paired with its
  negative so the median change is exactly zero. Quantiles = last count + quantiles of the
  sums, floored at zero.
- This follows the idea of FluSight's own baseline. It is not a copy of their code, so the two
  will differ somewhat; both are scored.

## damped_trend (per location)

- Work on z = log(count + 1).
- Trend at the last week t: the average weekly change over the last 2 weeks.
- The trend fades each week ahead by a factor 0.75:
  z(t + k) = z(t) + trend x (0.75 + 0.75^2 + ... + 0.75^k).
- Spread: run the same rule at every earlier week of the location's last 104 weeks that had at
  least 10 admissions, and keep the errors z(actual) - z(predicted) for each k. The forecast's
  quantiles are exp(z_hat + error quantiles) - 1. With fewer than 30 errors, the errors of all
  locations for that k are used.
- Why 10 admissions: starting from 0 to 9, ordinary noise looks like a huge change on the log
  scale (0 to 30 is a 30-fold jump), which made the upper quantiles absurd in testing.

## lgbm_pool (one model for all locations)

- One LightGBM model per quantile level (23 models), objective "quantile".
- Target: the change in log(count + 1) from week t to week t + k, for k = 1 to 5.
- Features at week t: log rate per 100,000 people; the 1-, 2- and 4-week changes; the previous
  week's 1-week change; how far below this season's peak so far; week of season; k.
- Training rows: every location, every week t, every k where week t + k is observed in the
  data as known at forecast time.
- Predicted changes are sorted per row so quantiles never cross, then turned back into counts.
- Not used as features: reporting-hospital counts. The hub's archive has no history of them,
  so a backtest could not use them the way a live forecast would.
- Settings: 200 trees, learning rate 0.05, 15 leaves, at least 50 rows per leaf, 80% row
  sampling, fixed seed, deterministic mode.

## qavg

The average of damped_trend's and lgbm_pool's quantiles, level by level and location by
location ("Vincent averaging", as the FluSight ensemble does with its members' quantiles).

## Rounding and the format check

Quantiles are rounded to whole numbers and made non-decreasing across levels. Every file then
goes through the hub format check (`src/flutrack/hubformat.py`) before it is written: all 23
levels, non-negative integers, non-decreasing, correct dates and locations, and no value above
0.5% of the location's population (the limit in the hub's `hub-config/validations.yml`; the
hub README says 30%, so the stricter one is used). A shadow model that fails is skipped and
reported; a primary model that fails stops the run and raises an alert.

## Versions and promotion

- The primary model refits every week with the same frozen settings. That is not a new
  version.
- Any change to a model's code or settings is a new version: add it to `CHANGELOG.md` with the
  reason, bump `version` in `configs/models.yaml`, and run it in shadow.
- After at least 4 scored reference dates in shadow, `flutrack promotion-check` reports whether
  its relative WIS (against FluSight-baseline, on targets the shadow, the primary and
  FluSight-baseline all scored) is lower than the primary's. Only then is it promoted:
  change `primary` in `configs/models.yaml`, note it in `CHANGELOG.md`, and tag the commit
  `model-<name>-v<version>`.
- The first primary model is chosen by the backtest's selection rule (`configs/backtest.yaml`)
  before the first live forecast.
