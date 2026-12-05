# Initialize Parquet tables, preserving existing data and migrating legacy files.
read_legacy_data <- function(data_dir, name) {
  path <- file.path(data_dir, paste0(name, ".RData"))
  if (!file.exists(path)) return(NULL)
  objects <- new.env(parent = emptyenv())
  load(path, envir = objects)
  if (!exists(name, envir = objects, inherits = FALSE)) {
    stop("Missing object ", name, " in ", path, call. = FALSE)
  }
  objects[[name]]
}

write_missing_parquet <- function(data, path) {
  staged <- tempfile(".cruise-log-", tmpdir = dirname(path))
  on.exit(unlink(staged))
  nanoparquet::write_parquet(as.data.frame(data), staged)
  if (!suppressWarnings(file.link(staged, path)) && !file.exists(path)) {
    stop("Could not create ", path, call. = FALSE)
  }
}

empty_port_table <- function() {
  data.frame(Port = character(), PortName = character(), Country = character(),
             url = character(), Longitude = numeric(), Latitude = numeric())
}

initialize_ports <- function(data_dir) {
  path <- file.path(data_dir, "S00_Port_Shapefile.parquet")
  if (file.exists(path)) return(invisible(NULL))

  # Preserve a populated catalog from an older local installation.
  legacy <- read_legacy_data(data_dir, "S00_Port_Shapefile")
  if (!is.null(legacy) && nrow(legacy)) {
    ports <- sf::st_transform(legacy, 4326)
    ports <- ports[!sf::st_is_empty(ports), ]
    if (nrow(ports)) {
      coordinates <- sf::st_coordinates(ports)
      table <- sf::st_drop_geometry(ports)
      table$Longitude <- coordinates[, "X"]
      table$Latitude <- coordinates[, "Y"]
      write_missing_parquet(table, path)
      return(invisible(NULL))
    }
  }

  # A clean install downloads the catalog. On failure, leave it missing so
  # the next startup can retry and allow the log to open without a map.
  python <- Sys.getenv("CRUISE_LOG_PYTHON")
  if (!nzchar(python)) {
    python <- if (file.exists(".venv/bin/python")) ".venv/bin/python" else "python3"
  }
  status <- tryCatch(
    suppressWarnings(system2(python, c("download_ports.py", "--output", shQuote(path)))),
    error = function(e) 1L
  )
  if (status != 0L && !file.exists(path)) {
    warning("Port catalog unavailable. Cruise Log will retry at the next startup.", call. = FALSE)
  }
}

read_port_catalog <- function(data_dir = ".") {
  path <- file.path(data_dir, "S00_Port_Shapefile.parquet")
  ports <- if (file.exists(path)) nanoparquet::read_parquet(path) else empty_port_table()
  if (!nrow(ports)) {
    return(sf::st_sf(ports[c("Port", "PortName", "Country", "url")],
                     geometry = sf::st_sfc(crs = 4326)))
  }
  sf::st_as_sf(ports, coords = c("Longitude", "Latitude"), crs = 4326)
}

initialize_data <- function(data_dir = ".") {
  dir.create(data_dir, recursive = TRUE, showWarnings = FALSE)
  defaults <- list(
    S00_Log = data.frame(
      Cruise_Number = numeric(), Date = as.POSIXct(character(), tz = "UTC"),
      Arrive = character(), Depart = character(), Line = character(),
      Ship = character(), Stateroom = character(), Port = character(),
      With = character(), Notes = character(), Year = character(),
      ship = character()
    ),
    S00_Stub_Ship = data.frame(
      ship = character(), Operator = character(), Class = character(),
      Began_Operation = character(), Status = character(), url = character(),
      Length_Meters = numeric(), Length_Feet = numeric(), Tonnage = numeric(),
      Capacity = numeric()
    ),
    S00_Ship_Meta_Data = data.frame(
      ship = character(), Item = character(), Value = character()
    )
  )

  for (name in names(defaults)) {
    path <- file.path(data_dir, paste0(name, ".parquet"))
    if (file.exists(path)) next
    legacy <- read_legacy_data(data_dir, name)
    write_missing_parquet(if (is.null(legacy)) defaults[[name]] else legacy, path)
  }
  initialize_ports(data_dir)
}

if (sys.nframe() == 0L) initialize_data(Sys.getenv("CRUISE_LOG_DATA_DIR", unset = "."))
