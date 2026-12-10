"""Download the NHSN datasets and keep every pull, byte for byte.

Each pull is gzipped (with a fixed gzip timestamp, so the same bytes give the same file) to
data/snapshots/<dataset>/<UTC time>.csv.gz and described by one line in data/snapshots/index.jsonl.
A snapshot file is opened with mode "xb", so an existing file can never be overwritten.
"""

import gzip
import io
import time
import urllib.error
import urllib.request
from datetime import datetime
from urllib.parse import urlencode

import pandas as pd

from .config import append_jsonl, sha256_bytes
from .dates import utc_now
from .paths import Paths

SOCRATA = "https://data.cdc.gov/resource/{dataset_id}.csv"


def dataset_url(dataset_id: str, columns: list[str], limit: int) -> str:
    query = {"$limit": str(limit), "$select": ",".join(columns), "$order": "weekendingdate,jurisdiction"}
    return SOCRATA.format(dataset_id=dataset_id) + "?" + urlencode(query, safe="$,")


def download(url: str, attempts: int = 3, timeout: int = 120) -> bytes:
    """GET a URL. A 404 raises FileNotFoundError at once; other errors are retried."""
    last_error = None
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "flutrack (GitHub Actions)"})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code == 404:
                raise FileNotFoundError(url) from error
            last_error = error
            time.sleep(10 * (attempt + 1))
        except OSError as error:  # URLError and timeouts are OSErrors
            last_error = error
            time.sleep(10 * (attempt + 1))
    raise RuntimeError(f"download failed after {attempts} attempts: {url}: {last_error}")


def parse_nhsn_csv(raw: bytes) -> pd.DataFrame:
    """The raw pull as strings; conversion happens in snapshots.py and validate.py."""
    return pd.read_csv(io.BytesIO(raw), dtype=str, keep_default_na=False, na_values=[""])


def snapshot_relpath(dataset: str, pulled_at: datetime) -> str:
    return f"data/snapshots/{dataset}/{pulled_at.strftime('%Y%m%dT%H%M%SZ')}.csv.gz"


def save_snapshot(paths: Paths, dataset: str, dataset_id: str, url: str, raw: bytes,
                  pulled_at: datetime) -> dict:
    rel = snapshot_relpath(dataset, pulled_at)
    target = paths.root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "xb") as fh:  # "x" fails if the file exists
        fh.write(gzip.compress(raw, mtime=0))
    record = {
        "dataset": dataset,
        "dataset_id": dataset_id,
        "file": rel,
        "pulled_at": pulled_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sha256": sha256_bytes(raw),
        "rows": None,
        "max_weekendingdate": None,
        "url": url,
    }
    try:  # every pull is indexed, even one that cannot be parsed; validation then fails it
        frame = parse_nhsn_csv(raw)
        weeks = frame["weekendingdate"].str[:10] if "weekendingdate" in frame else pd.Series(dtype=str)
        record |= {"rows": int(len(frame)), "max_weekendingdate": weeks.max() if len(weeks) else None}
    except (ValueError, pd.errors.ParserError) as error:  # EmptyDataError is a ValueError
        record["parse_error"] = f"{type(error).__name__}: {error}"
    append_jsonl(paths.snapshot_index, record)
    return record


def pull(paths: Paths, dataset: str, pipeline_cfg: dict, downloader=download, clock=utc_now) -> dict:
    """Download one dataset and save it. Returns the index record."""
    nhsn = pipeline_cfg["nhsn"]
    dataset_id = nhsn["datasets"][dataset]
    url = dataset_url(dataset_id, nhsn["columns"], nhsn["limit"])
    raw = downloader(url)
    return save_snapshot(paths, dataset, dataset_id, url, raw, clock())
