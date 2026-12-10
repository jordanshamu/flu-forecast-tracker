"""Where every file lives. All code takes a Paths object so tests can run in a temporary copy."""

from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Paths:
    root: Path = REPO_ROOT

    @property
    def configs(self) -> Path:
        return self.root / "configs"

    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def locations(self) -> Path:
        return self.data / "reference" / "locations.csv"

    @property
    def snapshots(self) -> Path:
        return self.data / "snapshots"

    @property
    def snapshot_index(self) -> Path:
        return self.snapshots / "index.jsonl"

    @property
    def revisions(self) -> Path:
        return self.data / "revisions" / "revisions.csv"

    @property
    def flusight(self) -> Path:
        """Rows of FluSight-ensemble and FluSight-baseline forecasts (CC-BY-4.0), one file per date."""
        return self.data / "flusight"

    # Separate folders for each kind of forecast. Nothing reads across them.
    @property
    def live(self) -> Path:
        return self.root / "forecasts"

    @property
    def shadow(self) -> Path:
        return self.root / "shadow"

    @property
    def rehearsals(self) -> Path:
        return self.root / "rehearsals"

    @property
    def results(self) -> Path:
        return self.root / "results"

    @property
    def readme(self) -> Path:
        return self.root / "README.md"

    @property
    def changelog(self) -> Path:
        return self.root / "CHANGELOG.md"

    @property
    def site(self) -> Path:
        return self.root / "site"

    def forecast_dir(self, kind: str) -> Path:
        return {"live": self.live, "shadow": self.shadow, "rehearsal": self.rehearsals}[kind]
