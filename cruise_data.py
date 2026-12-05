"""Create missing local Parquet tables and load the cruise port catalog."""

import os
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile

import geopandas as gpd
import pandas as pd

from download_ports import PORT_FILE, download_ports, publish_parquet

DATA_DIR = Path(os.environ.get("CRUISE_LOG_DATA_DIR", Path(__file__).resolve().parent))
BASE_LOG_FILE = "s00_log.parquet"
MANAGED_LOG_FILE = "s00_log_entries.parquet"
SHIP_FILE = "s00_stub_ship.parquet"
METADATA_FILE = "s00_ship_meta_data.parquet"
PORT_COLUMNS = ("Port", "PortName", "Country", "url")

SCHEMAS = {
    BASE_LOG_FILE: {
        "Cruise_Number": "Int64", "Date": "datetime64[ns]", "Year": "Int64",
        **dict.fromkeys(("Arrive", "Depart", "Line", "Ship", "Stateroom", "Port",
                          "With", "Notes", "ship"), "string"),
    },
    SHIP_FILE: {
        **dict.fromkeys(("ship", "Operator", "Class", "Began_Operation", "Status", "url"), "string"),
        **dict.fromkeys(("Length_Meters", "Length_Feet", "Tonnage", "Capacity"), "float64"),
    },
    METADATA_FILE: dict.fromkeys(("ship", "Item", "Value"), "string"),
}


def write_table(frame, path, replace=False):
    """Write on the destination filesystem before publishing the complete table."""
    with NamedTemporaryFile(dir=path.parent, suffix=".parquet", delete=False) as temporary:
        staged = Path(temporary.name)
    try:
        frame.to_parquet(staged, index=False)
        publish_parquet(staged, path, replace)
    finally:
        staged.unlink(missing_ok=True)


def initialize_data(data_dir=DATA_DIR):
    data_dir.mkdir(parents=True, exist_ok=True)
    for filename, schema in SCHEMAS.items():
        path = data_dir / filename
        if path.exists():
            continue
        # Support the earlier capitalized Parquet filenames on case-sensitive hosts.
        previous = data_dir / (Path(filename).stem.title() + ".parquet")
        frame = pd.read_parquet(previous) if previous.exists() else pd.DataFrame(
            {column: pd.Series(dtype=dtype) for column, dtype in schema.items()}
        )
        write_table(frame, path)

    path = data_dir / PORT_FILE
    if path.exists():
        return
    previous = data_dir / "S00_Port_Shapefile.parquet"
    if previous.exists():
        ports = pd.read_parquet(previous)
        if not ports.empty:
            geometry = gpd.points_from_xy(ports.pop("Longitude"), ports.pop("Latitude"), crs=4326)
            write_table(gpd.GeoDataFrame(ports, geometry=geometry), path)
            return

    # Leave the GIS file missing if the network is unavailable, so startup can retry.
    try:
        download_ports(path)
    except (OSError, ValueError, KeyError) as error:
        print(f"Port catalog unavailable. Cruise Log will retry at startup: {error}", flush=True)


def read_ports(data_dir=DATA_DIR):
    path = data_dir / PORT_FILE
    if path.exists():
        return gpd.read_parquet(path).drop_duplicates("Port").to_crs(4326)
    return gpd.GeoDataFrame(
        {column: pd.Series(dtype="string") for column in PORT_COLUMNS},
        geometry=gpd.GeoSeries([], crs=4326),
    )


def year_range(log):
    years = log["Year"].dropna()
    if years.empty:
        current = date.today().year
        return current, current + 1
    first, last = int(years.min()), int(years.max())
    return first, max(first + 1, last)


if __name__ == "__main__":
    initialize_data()
