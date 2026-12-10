# Changelog

Model versions and the reason for each change. A new version runs in shadow for at least 4
scored weeks and is promoted only if its relative WIS over those weeks is lower than the
primary's (`flutrack promotion-check`). Each promoted version is tagged in git as
`model-<name>-v<version>`.

## 2026-12-10: qavg v1 is the primary model

- Chosen by the selection rule in configs/backtest.yaml, applied by the development-season
  backtest (Actions run 48507489069; results/backtest/dev/summary.json): qavg had the lowest
  average of per-season relative WIS against FluSight-baseline (0.953; 2023-24 0.945,
  2024-25 0.961). The other three run in shadow. Tagged `model-qavg-v1`.
- This choice was made before the first live forecast. From the first live forecast on, any
  change goes through shadow and the promotion rule.

## 2026-12-10: version 1 of all models

- baseline v1, damped_trend v1, lgbm_pool v1, qavg v1 (settings in configs/models.yaml).
- Primary: baseline, as a placeholder until the development-season backtest applies the
  selection rule in configs/backtest.yaml. The selected model becomes primary before the first
  live forecast (due 2026-12-16); that choice is recorded here.
