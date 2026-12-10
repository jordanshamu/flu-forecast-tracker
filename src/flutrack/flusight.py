"""FluSight-ensemble and FluSight-baseline forecasts, used only as comparators.

Both are published in the FluSight hub under CC-BY-4.0 (checked in their model-metadata files
on 2026-12-10). Only their "wk inc flu hosp" quantile rows are kept, in
data/flusight/<model>/<reference_date>.csv.gz, with attribution in data/flusight/README.md.
"""

import gzip
import io

import pandas as pd

from .fetch import download
from .hubformat import TARGET, to_wide
from .paths import Paths

MODELS = ("FluSight-ensemble", "FluSight-baseline")
RAW_URL = ("https://raw.githubusercontent.com/cdcepi/FluSight-forecast-hub/main/model-output/"
           "{model}/{date}-{model}.csv")


def stored_path(paths: Paths, model: str, reference_date: str):
    return paths.flusight / model / f"{reference_date}.csv.gz"


def ensure(paths: Paths, model: str, reference_date: str, downloader=download) -> bool:
    """Download and keep the file if we do not have it yet. False if FluSight has not posted it."""
    path = stored_path(paths, model, reference_date)
    if path.exists():
        return True
    try:
        raw = downloader(RAW_URL.format(model=model, date=reference_date))
    except FileNotFoundError:
        return False
    frame = pd.read_csv(io.BytesIO(raw), dtype={"location": str, "output_type_id": str})
    frame = frame[(frame["target"] == TARGET) & (frame["output_type"] == "quantile")]
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "xb") as fh:
        fh.write(gzip.compress(frame.to_csv(index=False).encode(), mtime=0))
    return True


def load_wide(paths: Paths, model: str, reference_date: str) -> pd.DataFrame | None:
    path = stored_path(paths, model, reference_date)
    if not path.exists():
        return None
    frame = pd.read_csv(path, dtype={"location": str, "output_type_id": str, "reference_date": str,
                                     "target_end_date": str})
    return to_wide(frame)
