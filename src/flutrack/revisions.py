"""Record every past week whose value changed between two pulls of the same dataset.

data/revisions/revisions.csv is append-only: one row per changed location-week per pull.
"""

import pandas as pd

from .paths import Paths

COLUMNS = ["dataset", "old_file", "new_file", "location", "week", "old_value", "new_value", "change",
           "pct_change"]


def compare(old: pd.DataFrame, new: pd.DataFrame, dataset: str, old_file: str, new_file: str) -> pd.DataFrame:
    """Location-weeks present in both pulls whose value differs (a value appearing or vanishing counts)."""
    merged = old[["location", "week", "value"]].merge(
        new[["location", "week", "value"]], on=["location", "week"], suffixes=("_old", "_new"))
    both_missing = merged["value_old"].isna() & merged["value_new"].isna()
    changed = merged[~both_missing & (merged["value_old"] != merged["value_new"])].copy()
    changed["change"] = changed["value_new"] - changed["value_old"]
    changed["pct_change"] = (changed["change"] / changed["value_old"].where(changed["value_old"] > 0)).round(4)
    changed = changed.rename(columns={"value_old": "old_value", "value_new": "new_value"})
    changed.insert(0, "dataset", dataset)
    changed.insert(1, "old_file", old_file)
    changed.insert(2, "new_file", new_file)
    changed["week"] = changed["week"].dt.strftime("%Y-%m-%d")
    return changed[COLUMNS].sort_values(["location", "week"]).reset_index(drop=True)


def append(paths: Paths, changes: pd.DataFrame) -> None:
    path = paths.revisions
    path.parent.mkdir(parents=True, exist_ok=True)
    changes.to_csv(path, mode="a", header=not path.exists(), index=False)


def read(paths: Paths) -> pd.DataFrame:
    if not paths.revisions.exists():
        return pd.DataFrame(columns=COLUMNS)
    return pd.read_csv(paths.revisions, dtype={"location": str})
