# Changelog

Model versions and the reason for each change. A new version runs in shadow for at least 4
scored weeks and is promoted only if its relative WIS over those weeks is lower than the
primary's (`flutrack promotion-check`). Each promoted version is tagged in git as
`model-<name>-v<version>`.

## 2026-12-10: qavg v1 is the primary model

- Chosen by the selection rule in configs/backtest.yaml, applied by the development-season
  backtest (results/backtest/dev/summary.json). The first run (Actions run 48507489069)
  assumed Saturday-labeled hub vintages were released Friday L + 6; the rerun (Actions run
  48523064208, reason in results/backtest/RERUN_LOG.jsonl) uses Wednesday L + 4, after
  results/hub_checks.json showed FluSight-baseline had week R - 7 on the due Wednesday. Both
  runs selected qavg. In the rerun its average of per-season relative WIS against
  FluSight-baseline was 0.710 (2023-24 0.741, 2024-25 0.679). The other three run in shadow.
  Tagged `model-qavg-v1`.
- This choice was made before the first live forecast. From the first live forecast on, any
  change goes through shadow and the promotion rule.

## 2026-12-10: version 1 of all models

- baseline v1, damped_trend v1, lgbm_pool v1, qavg v1 (settings in configs/models.yaml).
- Primary: baseline, as a placeholder until the development-season backtest applies the
  selection rule in configs/backtest.yaml. The selected model becomes primary before the first
  live forecast (due 2026-12-16); that choice is recorded here.
