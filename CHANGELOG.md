# Changelog

Model versions and the reason for each change. A new version runs in shadow for at least 4
scored weeks and is promoted only if its relative WIS over those weeks is lower than the
primary's (`flutrack promotion-check`). Each promoted version is tagged in git as
`model-<name>-v<version>`.

## 2026-12-10: version 1 of all models

- baseline v1, damped_trend v1, lgbm_pool v1, qavg v1 (settings in configs/models.yaml).
- Primary: baseline, as a placeholder until the development-season backtest applies the
  selection rule in configs/backtest.yaml. The selected model becomes primary before the first
  live forecast (due 2026-12-16); that choice is recorded here.
