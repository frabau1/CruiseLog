# Cruise Log

A Python Dash app for browsing cruise itineraries, mapping port visits, and summarizing cruises by ship, cruise line, year, or travel companion.

## Run with Docker

With Docker Compose installed, run this from the project directory.

```sh
docker compose up -d --build
```

Open [Cruise Log](http://localhost:3838). The [Dockerfile](Dockerfile) installs [requirements.txt](requirements.txt), and the [Compose example](compose.yaml) keeps the Parquet files in the `cruise_data` volume. Run `docker compose logs -f cruiselog` to follow startup. Stop the app with `docker compose down` to keep the data volume.

To use Docker directly, run the following commands. This example uses its own named volume.

```sh
docker build -t cruise-log .
docker run -d --name cruise-log -p 127.0.0.1:3838:3838 \
  -e CRUISE_MANAGE_PASSWORD -v cruise_log_data:/data cruise-log
```

## Run locally

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

Open [Cruise Log](http://localhost:8050). The app creates its missing local Parquet tables on launch and downloads the port catalog if needed. The app still opens offline and retries the download on its next launch. Set `CRUISE_LOG_DATA_DIR` to keep your data in a separate directory.

## Add cruise records

Keep data files local. If you already have compatible Parquet files, place them in the data directory before starting the app. For Compose, copy a file into the container and restart the app.

```sh
docker compose cp ./s00_log.parquet cruiselog:/data/s00_log.parquet
docker compose restart cruiselog
```

To import from a spreadsheet, export a CSV with one row per itinerary stop and the following headers. Use a numeric cruise number and dates in `YYYY-MM-DD` format. Use `At Sea` for days without a port stop. Arrival, departure, stateroom, companions, and notes are optional.

```text
Cruise_Number,Date,Arrive,Depart,Line,Ship,Stateroom,Port,With,Notes
```

Set `CRUISE_MANAGE_PASSWORD` in your shell before starting locally, or in a local `.env` file before running Compose. Unlock **Manage Entries** to import or export CSV, add or edit individual stops, or remove a row. Changes are saved to a separate managed log and appear in the app immediately. The original log file is preserved.

To enter a cruise, use the suggested next cruise number or enter your own, fill in the shared details, then click **Add Day** to build its itinerary. Arrival and departure times such as `6 AM` format to `6:00 AM` after you leave the field. The port field suggests names from the local catalog as you type. A warning icon marks an unlisted stop, which can still be saved. Day 1 uses the sail date. Enter `At Sea` for sea days, or repeat a day number for multiple stops on the same day. **Save Cruise** validates and saves the whole itinerary together. To edit an existing trip, choose its number and ship under **Cruise to edit** and click **Load Cruise**. Edit the shared fields or any itinerary row and click **Save Cruise Changes**. To delete the loaded cruise and all of its itinerary rows, click **Remove Cruise** and confirm.

The Cruise Number dropdown and **By Cruise** views show `number - ship name`.

| File | Contents |
| --- | --- |
| `s00_log.parquet` | Base itinerary, companions, and notes |
| `s00_log_entries.parquet` | Managed itinerary, created when you save changes |
| `s00_port_shapefile.geoparquet` | Port names, countries, and WGS84 point geometry |
| `s00_stub_ship.parquet` | Optional ship specifications keyed by ship name |
| `s00_ship_meta_data.parquet` | Optional ship metadata with `ship`, `Item`, and `Value` columns |

## Refresh port locations

Run `python download_ports.py --replace` from the project directory to refresh the local catalog. In Compose, run `docker compose exec cruiselog python download_ports.py --output /data/s00_port_shapefile.geoparquet --replace`. Restart the app to use the updated data.

The [World Port Index](https://msi.nga.mil/Publications/WPI) covers major ports. The map matches the itinerary's `Port` field to the catalog's `Port Name, Country` key. Some cruise stops may be missing or listed under different names.
