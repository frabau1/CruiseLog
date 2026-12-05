# Cruise Log

An R Shiny app for browsing cruise itineraries, viewing port visits on a map, and summarizing cruises by ship, line, year, or travel companion.

## Run locally

From the project directory, install the R packages once, then launch Shiny.

```r
install.packages(c(
  "shiny", "shinythemes", "tidyr", "stringr", "dplyr", "readr",
  "sf", "tmap", "data.table", "RColorBrewer", "DT"
))
shiny::runApp()
```

The app initializes four empty data files on first launch and recreates individual files if they go missing. It preserves existing files. To initialize without starting Shiny, run `Rscript initialize_data.R`.

## Add local data

Existing Cruise Log installations can copy their four compatible `.RData` files into the project directory. Keep them local. The repository ignores generated data files and spreadsheets.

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
save(S00_Log, file = "S00_Log.RData")
```

Restart the app after changing the local data. The Cruise Number dropdown shows each entry as `number - ship name`.

| File | R object | Role |
| --- | --- | --- |
| `S00_Log.RData` | `S00_Log` | Cruise itinerary, companions, and notes |
| `S00_Port_Shapefile.RData` | `S00_Port_Shapefile` | Optional `sf` port points keyed by the log's `Port` field |
| `S00_Stub_Ship.RData` | `S00_Stub_Ship` | Optional ship specifications keyed by ship name |
| `S00_Ship_Meta_Data.RData` | `S00_Ship_Meta_Data` | Optional ship metadata, with `ship`, `Item`, and `Value` columns |

The map needs port coordinates and ship statistics need reference data. The initializer creates the required schemas with zero rows.

### Download port locations

Install the downloader's dependencies once, then run it from the project directory.

```sh
Rscript -e 'install.packages(c("sf", "jsonlite", "ISOcodes", "stringr"))'
Rscript download_ports.R
```

The utility downloads point data from an ArcGIS-hosted copy of the [World Port Index](https://msi.nga.mil/Publications/WPI) and builds the local `S00_Port_Shapefile.RData` used by the map. It reads no cruise records and uploads no data. It fills a missing or empty port file. To replace a populated file intentionally, use `Rscript download_ports.R --replace`. Restart the app after downloading.

The index covers major ports. It may omit some cruise stops or list them under different names. The map matches the log's `Port` field to the catalog's `Port` key in `Port Name, Country` format. To look up the catalog's keys, run the following in R.

```r
load("S00_Port_Shapefile.RData")
head(sort(S00_Port_Shapefile$Port))
```
