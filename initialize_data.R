# Create the data files required by a clean Cruise Log installation.
initialize_data <- function(data_dir = ".") {
  dir.create(data_dir, recursive = TRUE, showWarnings = FALSE)

  # Match the original object names and column types, even with zero rows.
  empty_log <- function() {
    data.frame(
      Cruise_Number = numeric(), Date = as.POSIXct(character(), tz = "UTC"),
      Arrive = character(), Depart = character(), Line = character(),
      Ship = character(), Stateroom = character(), Port = character(),
      With = character(), Notes = character(), Year = character(),
      ship = character()
    )
  }
  empty_ports <- function() {
    sf::st_sf(
      Port = character(), PortName = character(), Country = character(),
      url = character(), geometry = sf::st_sfc(crs = 4326)
    )
  }
  empty_ships <- function() {
    data.frame(
      ship = character(), Operator = character(), Class = character(),
      Began_Operation = character(), Status = character(), url = character(),
      Length_Meters = numeric(), Length_Feet = numeric(), Tonnage = numeric(),
      Capacity = numeric()
    )
  }
  empty_metadata <- function() {
    data.frame(ship = character(), Item = character(), Value = character())
  }

  defaults <- list(
    S00_Log = empty_log,
    S00_Port_Shapefile = empty_ports,
    S00_Stub_Ship = empty_ships,
    S00_Ship_Meta_Data = empty_metadata
  )

  for (name in names(defaults)) {
    path <- file.path(data_dir, paste0(name, ".RData"))
    if (file.exists(path)) next

    # Stage the workspace beside its destination. A hard link publishes it
    # only if another startup has not already created the destination.
    local({
      staged <- tempfile(pattern = ".cruise-log-", tmpdir = data_dir)
      on.exit(unlink(staged))
      object <- new.env(parent = emptyenv())
      object[[name]] <- defaults[[name]]()
      save(list = name, file = staged, envir = object)
      if (!suppressWarnings(file.link(staged, path)) && !file.exists(path)) {
        stop("Could not create ", path, call. = FALSE)
      }
    })
  }
}

# Support both Rscript initialization and sourcing from the app.
if (sys.nframe() == 0L) initialize_data()
