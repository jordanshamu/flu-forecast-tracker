"""The 53 FluSight locations: US, 50 states, DC and Puerto Rico.

data/reference/locations.csv is copied unchanged from the FluSight hub (auxiliary-data/locations.csv, MIT).
FIPS codes stay strings so leading zeros survive.
"""

import pandas as pd

from .paths import Paths

NATIONAL = "US"


def load_locations(paths: Paths) -> pd.DataFrame:
    loc = pd.read_csv(paths.locations, dtype={"location": str, "abbreviation": str})
    return loc[["abbreviation", "location", "location_name", "population"]].reset_index(drop=True)


def state_codes(locations: pd.DataFrame) -> list[str]:
    """FIPS codes of the 52 locations that add up to the national total."""
    return [c for c in locations["location"] if c != NATIONAL]


def abbreviation_to_fips(locations: pd.DataFrame) -> dict[str, str]:
    """NHSN uses postal codes (AZ, PR) and USA for the nation."""
    mapping = dict(zip(locations["abbreviation"], locations["location"], strict=True))
    mapping.pop(NATIONAL, None)
    return mapping


def population(locations: pd.DataFrame) -> dict[str, int]:
    return dict(zip(locations["location"], locations["population"].astype(int), strict=True))
