"""Build the dashboard: one static HTML file, written by Python, no frontend framework.

Everything shown is read from files in the repository (forecasts, snapshots, results) plus,
when built in GitHub Actions, build/open_alerts.json (open issues labelled "alert"). Charts are
SVG drawn here; a few lines of plain JavaScript switch locations, show hover readouts, and
toggle light and dark. Every value in a hover readout is also in the table under each chart.
"""

import html
import json
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from . import flusight
from .config import load_config, read_json, read_jsonl
from .hubformat import QUANTILES, read_forecast, to_wide
from .locations import NATIONAL, load_locations
from .paths import Paths
from .snapshots import as_of, usable_records

WEEKS_SHOWN = 20  # observed weeks before the forecast
W, H = 720, 320
M = {"left": 64, "right": 24, "top": 16, "bottom": 40}


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def fmt_count(value: float) -> str:
    return f"{value:,.0f}"


def fmt_tick(value: float) -> str:
    if value >= 10000:
        return f"{value / 1000:,.0f}K"
    return f"{value:,.0f}"


def nice_max(value: float) -> tuple[float, float]:
    """A round axis maximum and step (4 or 5 intervals)."""
    value = max(value, 1)
    magnitude = 10 ** len(str(int(value))) / 100
    for step in (1, 2, 2.5, 5, 10, 20, 25, 50):
        s = step * magnitude
        if value / s <= 5:
            return s * int(-(-value // s)), s
    return value, value / 5


# ------------------------------------------------------------------ data


def latest_meta(folder: Path) -> tuple[str, dict] | None:
    metas = sorted(folder.glob("*/meta.json"))
    if not metas:
        return None
    return metas[-1].parent.name, read_json(metas[-1])


def forecast_frame(paths: Paths, meta: dict, role: str) -> pd.DataFrame | None:
    for f in meta["files"]:
        if f["role"] == role:
            return to_wide(read_forecast(paths.root / f["file"]))
    return None


def observed(paths: Paths, locations: pd.DataFrame) -> pd.DataFrame | None:
    records = usable_records(paths)
    if not records:
        return None
    newest = max(r["pulled_at"] for r in records)
    return as_of(paths, pd.Timestamp(newest), locations)


# ------------------------------------------------------------------ charts


def fan_svg(name: str, obs: pd.DataFrame, fc: pd.DataFrame | None, ens: pd.DataFrame | None, ref: str) -> str:
    """One location's fan chart: observed weeks, our 50% and 95% bands and median, ensemble median."""
    R = pd.Timestamp(ref)
    obs = obs[(obs["week"] > R - pd.Timedelta(weeks=WEEKS_SHOWN + 1)) & obs["value"].notna()].sort_values("week")
    weeks = sorted(set(obs["week"]) | set(pd.to_datetime(fc["target_end_date"]) if fc is not None else []))
    if not weeks:
        return "<p class='muted'>No data.</p>"
    top = max([obs["value"].max() if len(obs) else 0] + ([fc[0.975].max()] if fc is not None else [])
              + ([ens[0.5].max()] if ens is not None and len(ens) else []))
    ymax, ystep = nice_max(top * 1.02)
    x0, x1 = M["left"], W - M["right"]
    y0, y1 = H - M["bottom"], M["top"]
    span = max((weeks[-1] - weeks[0]).days, 7)

    def X(week):
        return x0 + (x1 - x0) * (week - weeks[0]).days / span

    def Y(value):
        return y0 - (y0 - y1) * value / ymax

    parts = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{esc(name)}: observed weekly flu admissions '
             f'and forecast for the round of {esc(ref)}">']
    tick = 0.0
    while tick <= ymax + 1e-9:  # gridlines and y labels
        parts.append(f'<line class="grid" x1="{x0}" x2="{x1}" y1="{Y(tick):.1f}" y2="{Y(tick):.1f}"/>')
        parts.append(f'<text class="tick" x="{x0 - 8}" y="{Y(tick) + 4:.1f}" text-anchor="end">{fmt_tick(tick)}</text>')
        tick += ystep
    parts.append(f'<line class="axis" x1="{x0}" x2="{x1}" y1="{y0}" y2="{y0}"/>')
    for i, week in enumerate(weeks):  # x labels every 4th week, plus the last
        if i % 4 == 0 or i == len(weeks) - 1:
            parts.append(f'<text class="tick" x="{X(week):.1f}" y="{y0 + 20}" text-anchor="middle">'
                         f'{week.strftime("%b %-d")}</text>')
    parts.append(f'<line class="axis" x1="{X(R):.1f}" x2="{X(R):.1f}" y1="{y1}" y2="{y0}"/>')
    parts.append(f'<text class="tick" x="{X(R) + 4:.1f}" y="{y1 + 10}">reference date</text>')

    if fc is not None:
        fc = fc.assign(week=pd.to_datetime(fc["target_end_date"])).sort_values("week")
        for lo, hi, cls in ((0.025, 0.975, "band95"), (0.25, 0.75, "band50")):
            upper = " ".join(f"{X(w):.1f},{Y(v):.1f}" for w, v in zip(fc["week"], fc[hi], strict=True))
            lower = " ".join(f"{X(w):.1f},{Y(v):.1f}" for w, v in zip(fc["week"][::-1], fc[lo][::-1], strict=True))
            parts.append(f'<polygon class="{cls}" points="{upper} {lower}"/>')
        line = " ".join(f"{X(w):.1f},{Y(v):.1f}" for w, v in zip(fc["week"], fc[0.5], strict=True))
        parts.append(f'<polyline class="median" points="{line}"/>')
        for w, v in zip(fc["week"], fc[0.5], strict=True):
            parts.append(f'<circle class="median-dot" cx="{X(w):.1f}" cy="{Y(v):.1f}" r="4"/>')
    if ens is not None and len(ens):
        ens = ens.assign(week=pd.to_datetime(ens["target_end_date"])).sort_values("week")
        line = " ".join(f"{X(w):.1f},{Y(v):.1f}" for w, v in zip(ens["week"], ens[0.5], strict=True))
        parts.append(f'<polyline class="ensemble" points="{line}"/>')
        for w, v in zip(ens["week"], ens[0.5], strict=True):
            parts.append(f'<circle class="ensemble-dot" cx="{X(w):.1f}" cy="{Y(v):.1f}" r="4"/>')
    if len(obs):
        line = " ".join(f"{X(w):.1f},{Y(v):.1f}" for w, v in zip(obs["week"], obs["value"], strict=True))
        parts.append(f'<polyline class="observed" points="{line}"/>')
        last = obs.iloc[-1]
        parts.append(f'<circle class="observed-dot" cx="{X(last["week"]):.1f}" cy="{Y(last["value"]):.1f}" r="4"/>')

    # hover columns: one transparent target per week, readout in data attributes
    obs_by_week = obs.set_index("week")["value"].to_dict()
    fc_by_week = fc.set_index("week") if fc is not None else None
    ens_by_week = ens.set_index("week")[0.5].to_dict() if ens is not None and len(ens) else {}
    half = (x1 - x0) / max(len(weeks) - 1, 1) / 2
    parts.append(f'<line class="crosshair" x1="0" x2="0" y1="{y1}" y2="{y0}" visibility="hidden"/>')
    for week in weeks:
        rows = []
        if week in obs_by_week:
            rows.append(["observed", fmt_count(obs_by_week[week])])
        if fc_by_week is not None and week in fc_by_week.index:
            r = fc_by_week.loc[week]
            rows += [["forecast median", fmt_count(r[0.5])],
                     ["50% interval", f"{fmt_count(r[0.25])} to {fmt_count(r[0.75])}"],
                     ["95% interval", f"{fmt_count(r[0.025])} to {fmt_count(r[0.975])}"]]
        if week in ens_by_week:
            rows.append(["FluSight ensemble median", fmt_count(ens_by_week[week])])
        readout = esc(json.dumps({"week": f"Week ending {week.strftime('%b %-d, %Y')}", "rows": rows}))
        parts.append(f'<rect class="hit" x="{X(week) - half:.1f}" y="{y1}" width="{2 * half:.1f}" '
                     f'height="{y0 - y1}" data-x="{X(week):.1f}" data-readout="{readout}" tabindex="-1"/>')
    parts.append("</svg>")
    return "".join(parts)


def fan_table(obs: pd.DataFrame, fc: pd.DataFrame | None, ens: pd.DataFrame | None, ref: str) -> str:
    R = pd.Timestamp(ref)
    obs = obs[(obs["week"] > R - pd.Timedelta(weeks=6)) & obs["value"].notna()]
    rows = {w: {"observed": v} for w, v in zip(obs["week"], obs["value"], strict=True)}
    if fc is not None:
        for r in fc.itertuples(index=False):
            week = pd.Timestamp(r.target_end_date)
            q = dict(zip(QUANTILES, r[-len(QUANTILES):], strict=True))
            rows.setdefault(week, {}).update({"median": q[0.5], "q25": q[0.25], "q75": q[0.75], "q025": q[0.025],
                                              "q975": q[0.975]})
    if ens is not None:
        for week, value in zip(pd.to_datetime(ens["target_end_date"]), ens[0.5], strict=True):
            rows.setdefault(week, {})["ens"] = value
    head = ("<tr><th>Week ending</th><th>Observed</th><th>Median</th><th>50% interval</th><th>95% interval</th>"
            "<th>FluSight ensemble median</th></tr>")
    body = []
    def cell(r, key):
        return fmt_count(r[key]) if key in r else ""

    def rng(r, lo, hi):
        return f"{fmt_count(r[lo])} to {fmt_count(r[hi])}" if lo in r else ""

    for week in sorted(rows):
        r = rows[week]
        body.append(f"<tr><td>{week:%Y-%m-%d}</td><td>{cell(r, 'observed')}</td><td>{cell(r, 'median')}</td>"
                    f"<td>{rng(r, 'q25', 'q75')}</td><td>{rng(r, 'q025', 'q975')}</td><td>{cell(r, 'ens')}</td></tr>")
    return f"<table class='num'>{head}{''.join(body)}</table>"


def fan_section(paths: Paths, locations: pd.DataFrame, obs: pd.DataFrame, ref: str, meta: dict, kind: str) -> str:
    fc_all = forecast_frame(paths, meta, "primary") if kind == "live" else _rehearsal_primary(paths, meta)
    ens_all = flusight.load_wide(paths, "FluSight-ensemble", ref)
    names = dict(zip(locations["location"], locations["location_name"], strict=True))
    order = [NATIONAL] + sorted((c for c in names if c != NATIONAL), key=lambda c: names[c])
    options, panels = [], []
    for i, loc in enumerate(order):
        fc = fc_all[fc_all["location"] == loc] if fc_all is not None else None
        ens = ens_all[(ens_all["location"] == loc) & ens_all["horizon"].between(0, 3)] if ens_all is not None else None
        o = obs[obs["location"] == loc]
        options.append(f'<option value="{esc(loc)}">{esc(names[loc])}</option>')
        hidden = "" if i == 0 else " hidden"
        panels.append(f'<div class="panel" data-loc="{esc(loc)}"{hidden}>{fan_svg(names[loc], o, fc, ens, ref)}'
                      f"<details><summary>Table view</summary>{fan_table(o, fc, ens, ref)}</details></div>")
    flags = []
    if meta.get("fallback"):
        flags.append(_badge("warning", "Fallback: baseline forecast committed because the primary model failed"))
    if meta.get("stale_data"):
        flags.append(_badge("warning", f"Stale data: newest week in data {meta.get('newest_week_in_data')}"))
    model = meta.get("forecast_model", meta.get("primary_model"))
    run = meta.get("github_run", {}).get("run_url")
    run_link = f' · <a href="{esc(run)}">Actions run</a>' if run else ""
    legend = ('<div class="legend"><span><i class="key observed-key"></i>Observed (NHSN)</span>'
              f'<span><i class="key median-key"></i>Forecast median ({esc(model)})</span>'
              '<span><i class="swatch band50-key"></i>50% interval</span>'
              '<span><i class="swatch band95-key"></i>95% interval</span>'
              + ('<span><i class="key ensemble-key"></i>FluSight ensemble median</span>' if ens_all is not None
                 else '<span class="muted">FluSight ensemble not posted for this round yet</span>')
              + '</div>')
    return (f'<div class="fan" data-kind="{kind}"><div class="controls"><label>Location '
            f'<select class="loc-select">{"".join(options)}</select></label>'
            f'<span class="muted">Round {esc(ref)}{run_link}</span></div>{"".join(flags)}{legend}'
            f'{"".join(panels)}<div class="tooltip" hidden></div></div>')


def _rehearsal_primary(paths: Paths, meta: dict) -> pd.DataFrame | None:
    wanted = meta.get("forecast_model", meta.get("primary_model"))
    for f in meta["files"]:
        if f["model"] == wanted:
            return to_wide(read_forecast(paths.root / f["file"]))
    return None


def _badge(kind: str, text: str) -> str:
    icon = {"warning": "!", "critical": "×", "good": "✓"}[kind]
    return f'<p class="badge {kind}"><span class="icon" aria-hidden="true">{icon}</span>{esc(text)}</p>'


# ------------------------------------------------------------------ tables


def _ci(stat: dict | None, fmt: str) -> str:
    if not stat:
        return "n/a"
    value = stat["mean"] if "mean" in stat else stat["ratio"]
    if stat.get("lo") is None:
        return format(value, fmt)
    return f"{value:{fmt}} <span class='muted'>({stat['lo']:{fmt}} to {stat['hi']:{fmt}})</span>"


def score_table(block: dict, entries: list[str], labels: dict[str, str]) -> str:
    head = ("<tr><th>Model</th><th>Mean WIS</th><th>Relative WIS vs FluSight-baseline</th>"
            "<th>Relative WIS vs FluSight-ensemble</th><th>50% coverage</th><th>95% coverage</th>"
            "<th>Targets</th><th>Rounds</th></tr>")
    rows = []
    for entry in entries:
        s = block["entries"].get(entry)
        if not s:
            continue
        rows.append(f"<tr><td>{esc(labels.get(entry, entry))}</td><td>{_ci(s['wis'], '.1f')}</td>"
                    f"<td>{_ci(block['relative'].get(f'{entry} vs FluSight-baseline'), '.2f')}</td>"
                    f"<td>{_ci(block['relative'].get(f'{entry} vs FluSight-ensemble'), '.2f')}</td>"
                    f"<td>{_ci(s['cov50'], '.0%')}</td><td>{_ci(s['cov95'], '.0%')}</td>"
                    f"<td>{s['n_targets']:,}</td><td>{s['n_dates']}</td></tr>")
    return f"<table class='num'>{head}{''.join(rows)}</table>"


def live_record(paths: Paths) -> str:
    metas = sorted(paths.live.glob("*/meta.json"))
    if not metas:
        return "<p class='muted'>No live forecast yet. The first is due Wednesday, Dec 16, 2026, 11 PM ET.</p>"
    scores_path = paths.results / "live" / "scores.csv"
    scores = pd.read_csv(scores_path, dtype={"location": str}) if scores_path.exists() else pd.DataFrame()
    rows = []
    for path in reversed(metas):
        meta = read_json(path)
        R = meta["reference_date"]
        mine = scores[(scores["entry"] == "primary") & (scores["reference_date"] == R)] if len(scores) else scores
        counts = mine["status"].value_counts().to_dict() if len(mine) else {}
        flags = []
        if meta.get("fallback"):
            flags.append('<span class="badge warning inline"><span class="icon">!</span>fallback</span>')
        if meta.get("stale_data"):
            flags.append('<span class="badge warning inline"><span class="icon">!</span>stale data</span>')
        run = meta.get("github_run", {})
        link = f'<a href="{esc(run["run_url"])}">run {esc(run.get("run_id"))}</a>' if run.get("run_url") else ""
        rows.append(f"<tr><td>{esc(R)}</td><td>{esc(meta.get('forecast_model', meta['primary_model']))}</td>"
                    f"<td>{esc(meta['written_at_utc'][:16].replace('T', ' '))} UTC</td><td>{link}</td>"
                    f"<td>{' '.join(flags)}</td><td>{counts.get('frozen', 0)} frozen, "
                    f"{counts.get('provisional', 0)} provisional</td></tr>")
    return ("<table><tr><th>Reference date</th><th>Model</th><th>Committed</th><th>GitHub record</th>"
            "<th>Flags</th><th>Scored targets</th></tr>" + "".join(rows) + "</table>")


def freshness(paths: Paths) -> str:
    rows = []
    for dataset in ("prelim", "official"):
        records = [r for r in read_jsonl(paths.snapshot_index) if r["dataset"] == dataset]
        if not records:
            continue
        r = records[-1]
        latest = paths.results / "validation" / f"latest_{dataset}.json"
        ok = read_json(latest)["ok"] if latest.exists() else None
        state = _badge("good", "passed") if ok else _badge("critical", "failed") if ok is False else ""
        rows.append(f"<tr><td>{dataset}</td><td>{esc(r['pulled_at'].replace('T', ' '))}</td>"
                    f"<td>{esc(r['max_weekendingdate'])}</td><td>{r['rows'] or 0:,}</td><td>{state}</td></tr>")
    if not rows:
        return "<p class='muted'>No data pulled yet.</p>"
    return ("<table><tr><th>Dataset</th><th>Newest pull (UTC)</th><th>Newest week</th><th>Rows</th>"
            "<th>Validation</th></tr>" + "".join(rows) + "</table>")


def last_runs(paths: Paths) -> str:
    items = []
    for label, folder in (("Live forecast", paths.live), ("Rehearsal", paths.rehearsals)):
        latest = latest_meta(folder)
        if latest:
            items.append(f"<li>{label}: round {esc(latest[0])}, committed "
                         f"{esc(latest[1]['written_at_utc'][:16].replace('T', ' '))} UTC</li>")
    for kind in ("live", "rehearsal"):
        path = paths.results / kind / "scores.csv"
        if path.exists():
            scored_at = pd.read_csv(path, usecols=["scored_at"])["scored_at"].max()
            items.append(f"<li>Scoring ({kind}): {esc(str(scored_at).replace('T', ' '))}</li>")
    return "<ul>" + "".join(items) + "</ul>" if items else "<p class='muted'>No runs yet.</p>"


def alerts_html(paths: Paths) -> str:
    path = paths.root / "build" / "open_alerts.json"
    if not path.exists():
        return "<p class='muted'>Open alerts are listed when the dashboard is built in GitHub Actions.</p>"
    issues = json.loads(path.read_text())
    if not issues:
        return _badge("good", "No open alerts")
    items = "".join(f'<li><a href="{esc(i["url"])}">#{i["number"]}</a> {esc(i["title"])}</li>' for i in issues)
    return _badge("critical", f"{len(issues)} open alert(s)") + f"<ul>{items}</ul>"


def changelog_html(paths: Paths) -> str:
    if not paths.changelog.exists():
        return "<p class='muted'>No changelog.</p>"
    out, in_list = [], False
    for line in paths.changelog.read_text().splitlines():
        if line.startswith("- ") or (in_list and line.startswith("  ")):
            if line.startswith("- "):
                out.append(("<ul>" if not in_list else "") + f"<li>{esc(line[2:])}")
                in_list = True
            else:
                out.append(" " + esc(line.strip()))
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if line.startswith("## "):
            out.append(f"<h4>{esc(line[3:])}</h4>")
        elif line.strip() and not line.startswith("# "):
            if out and out[-1].endswith("</p>") and out[-1].startswith("<p"):
                out[-1] = out[-1][:-4] + " " + esc(line) + "</p>"  # join a wrapped paragraph
            else:
                out.append(f"<p class='muted'>{esc(line)}</p>")
    if in_list:
        out.append("</ul>")
    return "".join(out)


def models_html(paths: Paths) -> str:
    cfg = load_config(paths, "models")
    rows = "".join(f"<tr><td>{esc(name)}</td><td>v{m['version']}</td><td>"
                   f"{'primary' if name == cfg['primary'] else 'shadow' if name in cfg['shadow'] else ''}</td></tr>"
                   for name, m in cfg["models"].items())
    return f"<table><tr><th>Model</th><th>Version</th><th>Role</th></tr>{rows}</table>"


def backtest_html(paths: Paths) -> str:
    parts = []
    for stage, title in (("dev", "Development seasons"), ("holdout", "Held-out season")):
        path = paths.results / "backtest" / stage / "summary.json"
        if not path.exists():
            parts.append(f"<p class='muted'>{title}: not run yet.</p>")
            continue
        r = read_json(path)
        block = r["summary"]["all"]
        ours = sorted(e for e in block["entries"] if not e.startswith("FluSight"))
        parts.append(f"<h3>{title}: {esc(', '.join(r['seasons']))}</h3>")
        parts.append(score_table(block, ours + ["FluSight-ensemble", "FluSight-baseline"], {}))
        if "selection" in r:
            parts.append(f"<p>Selection rule ({esc(r['selection']['rule'])}): "
                         f"<strong>{esc(r['selection']['selected'])}</strong>.</p>")
    return "".join(parts)


# ------------------------------------------------------------------ page


CSS = """
.viz-root{color-scheme:light;--surface:#ffffff;--page:#f9f9f9;--ink:#191919;--ink2:#666666;--grid:#e7e7e7;
--axis:#c2c2c2;--s1:#257de0;--s2:#f47230;--border:rgba(11,11,11,.10);--good:#006c10;--warning:#fbb315;
--critical:#dc3c3d}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])) .viz-root{color-scheme:dark;
--surface:#191919;--page:#0b0b0b;--ink:#efefef;--ink2:#9c9c9c;--grid:#303030;--axis:#474747;--s1:#338ced;
--s2:#e76624;--border:rgba(255,255,255,.10);--good:#53c556}}
:root[data-theme="dark"] .viz-root{color-scheme:dark;--surface:#191919;--page:#0b0b0b;--ink:#efefef;--ink2:#9c9c9c;
--grid:#303030;--axis:#474747;--s1:#338ced;--s2:#e76624;--border:rgba(255,255,255,.10);--good:#53c556}
body{margin:0}
.viz-root{background:var(--page);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;
min-height:100vh}
main{max-width:1000px;margin:0 auto;padding:24px 16px 64px}
header{display:flex;justify-content:space-between;align-items:baseline;gap:16px;flex-wrap:wrap}
h1{font-size:24px;margin:0}h2{font-size:18px;margin:0 0 12px}h3{font-size:15px;margin:16px 0 8px}
h4{font-size:14px;margin:12px 0 4px}
section{background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:16px;margin-top:16px}
.muted{color:var(--ink2)}a{color:var(--ink)}
table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;padding:6px 8px;
border-bottom:1px solid var(--grid);vertical-align:top}th{color:var(--ink2);font-weight:600}
table.num td{font-variant-numeric:tabular-nums}
.controls{display:flex;gap:16px;align-items:center;flex-wrap:wrap;margin-bottom:8px}
select,button{font:inherit;color:var(--ink);background:var(--surface);border:1px solid var(--axis);border-radius:6px;
padding:4px 8px}
.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:13px;color:var(--ink2);margin:4px 0 8px}
.legend span{display:inline-flex;align-items:center;gap:6px}
.key{display:inline-block;width:16px;height:2px;background:var(--ink)}.median-key{background:var(--s1)}
.ensemble-key{background:var(--s2)}.swatch{display:inline-block;width:14px;height:10px;border-radius:2px}
.band50-key{background:var(--s1);opacity:.30}.band95-key{background:var(--s1);opacity:.12}
.fan{position:relative}svg{width:100%;height:auto;display:block}
.grid{stroke:var(--grid);stroke-width:1}.axis{stroke:var(--axis);stroke-width:1}
.tick{fill:var(--ink2);font-size:11px;font-variant-numeric:tabular-nums}
.band95{fill:var(--s1);opacity:.12}.band50{fill:var(--s1);opacity:.30}
.median,.ensemble,.observed{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.median{stroke:var(--s1)}.ensemble{stroke:var(--s2)}.observed{stroke:var(--ink)}
.median-dot{fill:var(--s1);stroke:var(--surface);stroke-width:2}.ensemble-dot{fill:var(--s2);stroke:var(--surface);
stroke-width:2}.observed-dot{fill:var(--ink);stroke:var(--surface);stroke-width:2}
.hit{fill:transparent}.crosshair{stroke:var(--axis);stroke-width:1}
.tooltip{position:absolute;pointer-events:none;background:var(--surface);border:1px solid var(--border);
border-radius:6px;padding:8px 10px;font-size:12px;box-shadow:0 2px 8px rgba(0,0,0,.12);min-width:180px}
.tooltip .row{display:flex;justify-content:space-between;gap:12px}.tooltip strong{font-variant-numeric:tabular-nums}
.badge{display:inline-flex;align-items:center;gap:6px;font-size:13px;margin:4px 0;padding:2px 8px;border-radius:6px;
border:1px solid var(--border)}.badge.inline{margin:0}
.icon{display:inline-flex;width:16px;height:16px;border-radius:50%;align-items:center;justify-content:center;
font-size:11px;font-weight:700;color:#fff}.warning .icon{background:var(--warning);color:#0b0b0b}
.critical .icon{background:var(--critical)}.good .icon{background:var(--good)}
details{margin-top:8px}summary{cursor:pointer;color:var(--ink2);font-size:13px}
"""

JS = """
(function(){
  var root=document.documentElement;
  try{var saved=localStorage.getItem('theme');if(saved)root.setAttribute('data-theme',saved);}catch(e){}
  var btn=document.getElementById('theme');
  btn.addEventListener('click',function(){
    var dark=root.getAttribute('data-theme')==='dark'||(!root.getAttribute('data-theme')&&
      window.matchMedia('(prefers-color-scheme: dark)').matches);
    var next=dark?'light':'dark';root.setAttribute('data-theme',next);
    try{localStorage.setItem('theme',next);}catch(e){}
  });
  document.querySelectorAll('.fan').forEach(function(fan){
    var sel=fan.querySelector('.loc-select'),tip=fan.querySelector('.tooltip');
    sel.addEventListener('change',function(){
      fan.querySelectorAll('.panel').forEach(function(p){p.hidden=p.dataset.loc!==sel.value;});
    });
    fan.querySelectorAll('svg').forEach(function(svg){
      var cross=svg.querySelector('.crosshair');
      svg.querySelectorAll('.hit').forEach(function(hit){
        hit.addEventListener('pointermove',function(ev){
          var d=JSON.parse(hit.dataset.readout);
          cross.setAttribute('x1',hit.dataset.x);cross.setAttribute('x2',hit.dataset.x);
          cross.setAttribute('visibility','visible');
          tip.textContent='';var h=document.createElement('div');h.className='muted';h.textContent=d.week;
          tip.appendChild(h);
          d.rows.forEach(function(r){var row=document.createElement('div');row.className='row';
            var a=document.createElement('span');a.className='muted';a.textContent=r[0];
            var b=document.createElement('strong');b.textContent=r[1];row.appendChild(b);row.appendChild(a);
            tip.appendChild(row);});
          var box=fan.getBoundingClientRect();
          var x=ev.clientX-box.left+12;if(x>box.width-200)x=ev.clientX-box.left-212;
          tip.style.left=x+'px';tip.style.top=(ev.clientY-box.top+12)+'px';tip.hidden=false;
        });
        hit.addEventListener('pointerleave',function(){tip.hidden=true;cross.setAttribute('visibility','hidden');});
      });
    });
  });
})();
"""


def build(paths: Paths, out_dir: Path | None = None) -> Path:
    out_dir = out_dir or paths.site
    locations = load_locations(paths)
    obs = observed(paths, locations)
    live = latest_meta(paths.live)
    rehearsal = latest_meta(paths.rehearsals)
    sections = []

    if live and obs is not None:
        sections.append("<section><h2>Latest live forecast</h2>"
                        + fan_section(paths, locations, obs, live[0], live[1], "live") + "</section>")
    else:
        sections.append("<section><h2>Latest live forecast</h2><p class='muted'>No live forecast yet. The first is "
                        "due Wednesday, Dec 16, 2026, 11 PM ET.</p></section>")
        if rehearsal and obs is not None:
            sections.append("<section><h2>Latest rehearsal (not counted)</h2><p class='muted'>A test of the "
                            "machinery: data pulled at the time of the run, cut off at the week before the "
                            "reference date. Never part of any score.</p>"
                            + fan_section(paths, locations, obs, rehearsal[0], rehearsal[1], "rehearsal")
                            + "</section>")

    summary_path = paths.results / "live" / "summary.json"
    if summary_path.exists() and "primary" in read_json(summary_path).get("entries", {}):
        s = read_json(summary_path)
        counts = s.get("status_counts", {})
        shadows = sorted(e for e in s["entries"] if e.startswith("shadow:"))
        card = (f"<p class='muted'>Against official data through {esc(s['latest_truth_week'])}. "
                f"{counts.get('frozen', 0)} frozen and {counts.get('provisional', 0)} provisional target scores "
                "(provisional until the target week plus 28 days). 95% bootstrap intervals over rounds in "
                "brackets.</p>" + score_table(s, ["primary"] + shadows + ["FluSight-ensemble", "FluSight-baseline"],
                                              {"primary": "Primary (live)"}))
    else:
        card = "<p class='muted'>No live forecast has been scored yet.</p>"
    sections.append(f"<section><h2>Scorecard (live)</h2>{card}</section>")
    sections.append(f"<section><h2>Live record</h2>{live_record(paths)}</section>")
    sections.append(f"<section><h2>Data freshness</h2>{freshness(paths)}<h3>Last runs</h3>{last_runs(paths)}"
                    "</section>")
    sections.append(f"<section><h2>Open alerts</h2>{alerts_html(paths)}</section>")
    sections.append(f"<section><h2>Models</h2>{models_html(paths)}<h3>Changelog</h3>{changelog_html(paths)}"
                    "</section>")
    sections.append("<section><h2>Backtest (retrospective)</h2><p class='muted'>Made after the fact from the "
                    "FluSight hub's archive, using for each round only data released by its deadline. "
                    "FluSight's forecasts in the same tables were made in real time.</p>"
                    f"{backtest_html(paths)}</section>")

    built = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Flu Forecast Tracker</title><style>{CSS}</style></head>
<body><div class="viz-root"><main>
<header><h1>Flu Forecast Tracker</h1><div class="muted">Built {built}
<button id="theme" type="button">Light / dark</button></div></header>
<p class="muted">Weekly flu hospital admission forecasts in FluSight format, committed before the data exists and
scored when it arrives. <a href="https://github.com/jordanshamu/flu-forecast-tracker">Source and method</a>.</p>
{"".join(sections)}
<p class="muted">Data: NHSN Weekly Hospital Respiratory Data (CDC, data.cdc.gov). Comparators: FluSight-ensemble
and FluSight-baseline (CDC FluSight, CC-BY-4.0).</p>
</main></div><script>{JS}</script></body></html>
"""
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "index.html").write_text(page)
    return out_dir / "index.html"
