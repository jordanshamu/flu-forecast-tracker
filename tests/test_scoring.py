"""Known-answer tests for the scores, worked by hand (see comments)."""

import numpy as np
import pandas as pd
import pytest

from flutrack.compare import relative_wis, summary
from flutrack.hubformat import QUANTILES
from flutrack.scoring import ALPHAS, coverage, wis

LOWER = [q for q in QUANTILES if q < 0.5]


def three_point(low, mid, high):
    """Every quantile below 0.5 equals low, the median equals mid, every one above equals high."""
    return np.array([[low if q < 0.5 else mid if q == 0.5 else high for q in QUANTILES]], dtype=float)


def test_eleven_intervals_with_the_paper_alphas():
    assert list(ALPHAS) == [0.02, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]


def test_oracle_forecast_scores_zero():
    y = np.array([0.0, 7.0, 1234.0])
    q = np.repeat(y[:, None], len(QUANTILES), axis=1)
    assert np.allclose(wis(q, y), 0)
    assert np.allclose(coverage(q, y, 0.95), 1) and np.allclose(coverage(q, y, 0.5), 1)


def test_point_forecast_wis_equals_absolute_error():
    # All 23 quantiles at 10, truth 12: each interval has width 0 and misses by 2, so
    # (alpha/2) * (2/alpha) * 2 = 2 per interval; 11 intervals + 0.5 * 2 = 23; 23 / 11.5 = 2.
    q = np.full((1, len(QUANTILES)), 10.0)
    assert wis(q, np.array([12.0]))[0] == pytest.approx(2.0)


def test_truth_above_the_upper_quantiles():
    # low 8, median 10, high 12, truth 15.
    # median term: 0.5 * |15 - 10| = 2.5
    # each interval: (alpha/2) * (4 + (2/alpha) * 3) = 2 * alpha + 3
    # sum of alphas = 4.57, so intervals add 2 * 4.57 + 11 * 3 = 42.14
    # WIS = (2.5 + 42.14) / 11.5 = 3.88174
    assert wis(three_point(8, 10, 12), np.array([15.0]))[0] == pytest.approx(44.64 / 11.5)
    assert coverage(three_point(8, 10, 12), np.array([15.0]), 0.95)[0] == 0


def test_truth_inside_every_interval():
    # truth 9: median term 0.5 * 1 = 0.5; each interval only pays its width: (alpha/2) * 4 = 2 * alpha
    # WIS = (0.5 + 9.14) / 11.5 = 0.83826
    assert wis(three_point(8, 10, 12), np.array([9.0]))[0] == pytest.approx(9.64 / 11.5)
    assert coverage(three_point(8, 10, 12), np.array([9.0]), 0.5)[0] == 1


def test_wis_equals_scaled_pinball_loss():
    rng = np.random.default_rng(0)
    q = np.sort(rng.gamma(2, 50, size=(200, len(QUANTILES))), axis=1)
    y = rng.gamma(2, 50, size=200)
    tau = np.array(QUANTILES)
    u = y[:, None] - q
    pinball = (u * (tau - (u < 0))).sum(axis=1)
    assert np.allclose(wis(q, y), pinball / 11.5)


def scores_frame(model_wis: dict[str, list[float]]) -> pd.DataFrame:
    rows = []
    for model, values in model_wis.items():
        for i, value in enumerate(values):
            rows.append({"model": model, "reference_date": f"2026-12-{(i % 4) + 1:02d}", "location": str(i),
                         "horizon": 0, "wis": value, "ae": value, "cov50": 1.0, "cov95": 1.0})
    return pd.DataFrame(rows)


def test_relative_wis_is_ratio_of_means_on_shared_targets():
    s = scores_frame({"a": [1, 2, 3, 4, 5, 6, 7, 8], "b": [2, 4, 6, 8, 10, 12, 14, 16]})
    r = relative_wis(s, "a", "b")
    assert r["ratio"] == pytest.approx(0.5) and r["n_dates"] == 4 and r["n_targets"] == 8
    assert r["lo"] == pytest.approx(0.5) and r["hi"] == pytest.approx(0.5)  # same ratio on every date


def test_relative_wis_ignores_targets_the_comparator_lacks():
    s = scores_frame({"a": [1, 1, 1, 1, 100], "b": [2, 2, 2, 2]})
    assert relative_wis(s, "a", "b")["ratio"] == pytest.approx(0.5)


def test_summary_has_bootstrap_intervals():
    s = scores_frame({"a": [1, 2, 3, 4, 5, 6, 7, 8]})
    out = summary(s, "a")
    assert out["wis"]["mean"] == pytest.approx(4.5)
    assert out["wis"]["lo"] <= 4.5 <= out["wis"]["hi"]
