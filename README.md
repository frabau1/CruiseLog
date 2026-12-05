# Cruise Log

An R Shiny app for browsing cruise itineraries, viewing port visits on a map, and summarizing cruises by ship, line, year, or travel companion.

## Run locally

From the project directory, set up the Python dependencies for the port downloader.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Install the R packages in [requirements-r.txt](requirements-r.txt), then launch Shiny.

```r
install.packages(readLines("requirements-r.txt"))
shiny::runApp()
```

On first launch the app creates the local Parquet tables and downloads the port catalog if it is missing. If the download is unavailable, the log still opens and retries on the next launch. To initialize without starting Shiny, run `Rscript initialize_data.R`. The initializer uses `.venv/bin/python` when present, or `python3` otherwise. Set `CRUISE_LOG_PYTHON` to use a different interpreter.

## Run with Docker

The [Dockerfile](Dockerfile) installs the R and Python packages from [requirements-r.txt](requirements-r.txt) and [requirements.txt](requirements.txt). The [Compose example](compose.yaml) stores all four local Parquet files in the `cruise_data` volume. With Docker and its Compose plugin installed, run this from the project directory.

```sh
docker compose up -d --build
docker compose logs -f cruiselog
```

Open [Cruise Log](http://localhost:3838). First launch downloads the port catalog if needed. To stop the app and keep your data, run `docker compose down`.

To use Docker directly, run these commands instead.

```sh
docker build -t cruise-log .
docker run -d --name cruise-log -p 127.0.0.1:3838:3838 \
  -v cruise_log_data:/data cruise-log
```

The standalone example uses a separate volume called `cruise_log_data`. To import an existing log into the Compose app, run `docker compose cp ./S00_Log.parquet cruiselog:/data/S00_Log.parquet` and then `docker compose restart cruiselog`. The copy replaces the container's log file.

## Add local data

To upgrade an existing installation, place its compatible local `.RData` files in the project directory. The initializer creates a Parquet copy of each legacy table that has no Parquet counterpart. It preserves the original files and any existing Parquet data. Data files and spreadsheets are ignored by Git.

To start from a spreadsheet, export a CSV with one row per itinerary stop and these headers. Use `YYYY-MM-DD` for dates and a numeric cruise number. Use `At Sea` as the port for sea days. Arrival, departure, stateroom, companions, and notes may be blank.

```text
Cruise_Number,Date,Arrive,Depart,Line,Ship,Stateroom,Port,With,Notes
```

From R in the project directory, import the CSV to replace the empty log. If the log already contains entries, back it up first.

```r
S00_Log <- readr::read_csv("cruises.csv", col_types = readr::cols(
  .default = readr::col_character(),
  Cruise_Number = readr::col_double(),
  Date = readr::col_date()
))
stopifnot(!anyNA(S00_Log$Cruise_Number), !anyNA(S00_Log$Date))
S00_Log$Date <- as.POSIXct(S00_Log$Date, tz = "UTC")
S00_Log$Year <- format(S00_Log$Date, "%Y", tz = "UTC")
S00_Log$ship <- S00_Log$Ship
nanoparquet::write_parquet(S00_Log, "S00_Log.parquet")
```

Restart the app after changing the local data. The Cruise Number dropdown shows each entry as `number - ship name`.

| File | Contents |
| --- | --- |
| `S00_Log.parquet` | Cruise itinerary, companions, and notes |
| `S00_Port_Shapefile.parquet` | Port names, country names, and WGS84 longitude and latitude keyed by the log's `Port` field |
| `S00_Stub_Ship.parquet` | Optional ship specifications keyed by ship name |
| `S00_Ship_Meta_Data.parquet` | Optional ship metadata, with `ship`, `Item`, and `Value` columns |

### Download or refresh port locations

Startup runs the Python downloader when there is no local port catalog to migrate. To run it yourself, use the following commands.

```sh
.venv/bin/python download_ports.py
.venv/bin/python download_ports.py --replace  # Replace an existing catalog
```

The utility downloads point data from an ArcGIS-hosted copy of the [World Port Index](https://msi.nga.mil/Publications/WPI) and writes only the local port Parquet file. Restart the app after refreshing the catalog.

The index covers major ports. It may omit some cruise stops or list them under different names. The map matches the log's `Port` field to the catalog's key in `Port Name, Country` format. To look up the catalog's keys, run this in R.

```r
ports <- nanoparquet::read_parquet("S00_Port_Shapefile.parquet")
head(sort(ports$Port))
```
