"""Pull a dataset, validate it, and log revisions against the previous pull of the same dataset."""

from .config import append_jsonl, write_json
from .fetch import download, pull
from .paths import Paths
from .revisions import append as append_revisions
from .revisions import compare
from .snapshots import latest_record, read_raw_snapshot, snapshot_long, usable_records
from .validate import ValidationReport, validate_pull


def pull_and_validate(paths: Paths, dataset: str, pipeline_cfg: dict, locations, clock, downloader=download):
    """Returns (index record, validation report, revisions DataFrame or None).

    Revisions are measured against the newest earlier pull of the same dataset that passed
    validation, never against a failed one.
    """
    previous = latest_record(usable_records(paths, dataset))
    record = pull(paths, dataset, pipeline_cfg, downloader=downloader, clock=clock)
    try:
        raw = read_raw_snapshot(paths, record)
        report = validate_pull(raw, record, locations, pipeline_cfg, clock())
    except Exception as error:  # noqa: BLE001 - a pull that cannot be read is a failed pull, never a silent one
        report = ValidationReport(dataset=dataset, file=record["file"],
                                  failures=[f"could not read or check the pull: {type(error).__name__}: {error}"])
    result = report.to_dict()
    result["pulled_at"] = record["pulled_at"]
    write_json(paths.results / "validation" / f"latest_{dataset}.json", result)
    append_jsonl(paths.results / "validation" / "log.jsonl",
                 {"dataset": dataset, "file": record["file"], "pulled_at": record["pulled_at"], "ok": report.ok,
                  "failures": report.failures, "n_warnings": len(report.warnings)})

    changes = None
    if report.ok and previous is not None:
        changes = compare(snapshot_long(paths, previous, locations), snapshot_long(paths, record, locations),
                          dataset, previous["file"], record["file"])
        if len(changes):
            append_revisions(paths, changes)
    # For this run's alert check only (build/ is not committed).
    if changes is not None:
        (paths.root / "build").mkdir(exist_ok=True)
        changes.to_csv(paths.root / "build" / f"new_revisions_{dataset}.csv", index=False)
    return record, report, changes
