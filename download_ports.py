"""Download World Port Index coordinates into CruiseLog's local Parquet file."""

import argparse
import errno
import json
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from urllib.request import urlopen

import geopandas as gpd
import pandas as pd
import pycountry

SOURCE = "https://msi.nga.mil/Publications/WPI"
QUERY = (
    "https://services.arcgis.com/hRUr1F8lE8Jq2uJo/arcgis/rest/services/"
    "World_Port_Index/FeatureServer/0/query"
)
PORT_FILE = Path("s00_port_shapefile.geoparquet")
PAGE_SIZE = 1000


def publish_parquet(staged, output, replace=False):
    """Publish a complete staged file, including on shares without hard links."""
    if replace:
        os.replace(staged, output)
        return
    try:
        os.link(staged, output)
    except FileExistsError:
        return
    except OSError as error:
        if error.errno not in {errno.ENOTSUP, errno.EOPNOTSUPP}:
            raise
        # Some NAS mounts reject hard links. Serialize fallback publishers
        # with a directory created atomically on the same filesystem.
        lock = output.with_name(f".{output.name}.publishing")
        try:
            lock.mkdir()
        except FileExistsError as conflict:
            if output.exists():
                return
            raise OSError(f"Another process is publishing {output}") from conflict
        try:
            if not output.exists():
                os.replace(staged, output)
        finally:
            lock.rmdir()


def query_ports(**parameters):
    with urlopen(f"{QUERY}?{urlencode(dict(where='1=1', **parameters))}", timeout=15) as response:
        payload = json.load(response)
    if "error" in payload:
        raise ValueError("The World Port Index service returned an error.")
    return payload


def download_ports(output, replace=False):
    if output.exists() and not replace:
        raise FileExistsError(f"{output} already exists. Use --replace to overwrite it.")

    count = query_ports(returnCountOnly="true", f="json").get("count")
    if not isinstance(count, int) or count < 1:
        raise ValueError("The port service returned an invalid feature count.")

    # Page by a stable feature ID and reject truncated or duplicate responses.
    features = []
    for offset in range(0, count, PAGE_SIZE):
        page = query_ports(
            outFields="FID,PORT_NAME,COUNTRY", outSR=4326, orderByFields="FID",
            f="geojson", resultRecordCount=PAGE_SIZE, resultOffset=offset,
        )
        features.extend(page["features"])
    ids = {feature["properties"]["FID"] for feature in features}
    if len(features) != count or len(ids) != count:
        raise ValueError("The port download was incomplete or returned duplicate IDs.")

    # Keep one WGS84 point per itinerary key.
    rows = {}
    for feature in features:
        geometry = feature["geometry"]
        if not geometry or geometry["type"] != "Point":
            continue
        longitude, latitude = geometry["coordinates"][:2]
        if not (math.isfinite(longitude) and math.isfinite(latitude)
                and -180 <= longitude <= 180 and -90 <= latitude <= 90):
            continue
        properties = feature["properties"]
        name = (properties["PORT_NAME"] or "").strip().title()
        code = (properties["COUNTRY"] or "").strip().upper()
        country = pycountry.countries.get(alpha_2=code) if code else None
        country_name = country.name if country else code
        if name and country_name:
            key = f"{name}, {country_name}"
            rows.setdefault(key, {
                "Port": key, "PortName": name, "Country": country_name, "url": SOURCE,
                "Longitude": float(longitude), "Latitude": float(latitude),
            })
    if not rows:
        raise ValueError("The download contained no usable port points.")

    # Write a complete file before publishing it. A concurrent first start
    # may publish the same catalog, but cannot overwrite an existing file.
    with NamedTemporaryFile(dir=output.parent, suffix=".parquet", delete=False) as handle:
        staged = Path(handle.name)
    try:
        ports = pd.DataFrame(rows.values())
        geometry = gpd.points_from_xy(ports.pop("Longitude"), ports.pop("Latitude"), crs=4326)
        gpd.GeoDataFrame(ports, geometry=geometry).to_parquet(staged, index=False)
        publish_parquet(staged, output, replace)
    finally:
        staged.unlink(missing_ok=True)
    print(f"Saved {len(rows):,} port locations to {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    data_dir = Path(os.environ.get("CRUISE_LOG_DATA_DIR", "."))
    parser.add_argument("--output", type=Path, default=data_dir / PORT_FILE)
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    try:
        download_ports(args.output, replace=args.replace)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"Port download failed: {error}\n")
