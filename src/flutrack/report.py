"""The README results block, rendered only from files in results/.

`flutrack report` rewrites the text between the two markers in README.md.
`flutrack report --check` renders it in memory and fails if README.md differs, so CI catches a
README whose numbers do not match the results files.
"""

import json
from pathlib import Path

from .paths import Paths

START = "<!-- results:start -->"
END = "<!-- results:end -->"
LIVE_SINCE = "Dec 16, 2026"


def _load(path: Path):
    return json.loads(path.read_text()) if path.exists() else None


def _ci(stat: dict | None, fmt: str) -> str:
    if not stat:
        return "n/a"
    if stat.get("lo") is None:
        return format(stat["mean"] if "mean" in stat else stat["ratio"], fmt)
    value = stat["mean"] if "mean" in stat else stat["ratio"]
    return f"{value:{fmt}} ({stat['lo']:{fmt}} to {stat['hi']:{fmt}})"


def _table(block: dict, entries: list[str], labels: dict[str, str]) -> list[str]:
    rows = ["| Model | Mean WIS | Relative WIS vs FluSight-baseline | Relative WIS vs FluSight-ensemble | "
            "50% coverage | 95% coverage | Targets | Rounds |",
            "|---|---|---|---|---|---|---|---|"]
    for entry in entries:
        s = block["entries"].get(entry)
        if not s:
            continue
        rel_b = block["relative"].get(f"{entry} vs FluSight-baseline")
        rel_e = block["relative"].get(f"{entry} vs FluSight-ensemble")
        rows.append(f"| {labels.get(entry, entry)} | {_ci(s['wis'], '.1f')} | {_ci(rel_b, '.2f')} | "
                    f"{_ci(rel_e, '.2f')} | {_ci(s['cov50'], '.0%')} | {_ci(s['cov95'], '.0%')} | "
                    f"{s['n_targets']:,} | {s['n_dates']} |")
    return rows


def render(paths: Paths) -> str:
    lines = [START, ""]
    dev = _load(paths.results / "backtest" / "dev" / "summary.json")
    holdout = _load(paths.results / "backtest" / "holdout" / "summary.json")
    lines += ["### Backtest (retrospective)", ""]
    if not dev:
        lines += ["The backtest has not been run yet.", ""]
    for result in (dev, holdout):
        if not result:
            continue
        name = "Development seasons" if result["stage"] == "dev" else "Held-out season"
        block = result["summary"]["all"]
        ours = sorted(e for e in block["entries"] if not e.startswith("FluSight"))
        lines += [f"**{name}: {', '.join(result['seasons'])}** (truth: hub vintage {result['truth_vintage']}; "
                  "95% bootstrap intervals over rounds in brackets)", ""]
        lines += _table(block, ours + ["FluSight-ensemble", "FluSight-baseline"], {})
        if "selection" in result:
            sel = result["selection"]
            lines += ["", f"Selection rule ({sel['rule']} vs {sel['comparator']}): **{sel['selected']}**."]
        lines += [""]
    if holdout is None and dev:
        lines += ["The held-out season has not been run yet.", ""]

    live = _load(paths.results / "live" / "summary.json")
    lines += [f"### Live record since {LIVE_SINCE}", ""]
    if not live or "primary" not in live.get("entries", {}):
        lines += ["No live forecast has been scored yet.", ""]
    else:
        counts = live.get("status_counts", {})
        lines += [f"Scored against official data through {live['latest_truth_week']}. "
                  f"{counts.get('frozen', 0)} frozen and {counts.get('provisional', 0)} provisional target scores "
                  "(provisional until target week + 28 days).", ""]
        shadows = sorted(e for e in live["entries"] if e.startswith("shadow:"))
        lines += _table(live, ["primary"] + shadows + ["FluSight-ensemble", "FluSight-baseline"],
                        {"primary": "Primary (live)"})
        lines += [""]
    lines.append(END)
    return "\n".join(lines)


def update_readme(paths: Paths, check: bool = False) -> bool:
    text = paths.readme.read_text()
    if START not in text or END not in text:
        raise ValueError("README.md has no results markers")
    head, rest = text.split(START, 1)
    _, tail = rest.split(END, 1)
    new = head + render(paths) + tail
    if check:
        return new == text
    paths.readme.write_text(new)
    return True
