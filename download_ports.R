# Download World Port Index points and save the workspace consumed by Cruise Log.
download_ports <- function(output = "S00_Port_Shapefile.RData", replace = FALSE) {
  if (file.exists(output) && !replace) {
    existing <- new.env(parent = emptyenv())
    load(output, envir = existing)
    ports <- existing[["S00_Port_Shapefile"]]
    if (!inherits(ports, "sf") || nrow(ports) > 0L) {
      stop("The port file already exists. Use --replace to overwrite it.", call. = FALSE)
    }
  }

  source_page <- "https://msi.nga.mil/Publications/WPI"
  query <- paste0(
    "https://services.arcgis.com/hRUr1F8lE8Jq2uJo/arcgis/rest/services/",
    "World_Port_Index/FeatureServer/0/query?where=1%3D1"
  )
  download_dir <- tempfile("cruise-ports-")
  dir.create(download_dir)
  on.exit(unlink(download_dir, recursive = TRUE))

  count_file <- file.path(download_dir, "count.json")
  utils::download.file(paste0(query, "&returnCountOnly=true&f=json"), count_file,
                       method = "libcurl", quiet = TRUE)
  count <- jsonlite::fromJSON(count_file)$count
  if (length(count) != 1L || !is.numeric(count) || is.na(count) || count < 1) {
    stop("The port service did not return a valid feature count.", call. = FALSE)
  }

  # ArcGIS caps each response. Stable ordering and a total check prevent
  # saving a silently truncated catalog.
  page_size <- 1000L
  page_file <- file.path(download_dir, "ports.geojson")
  pages <- lapply(seq(0, count - 1, by = page_size), function(offset) {
    url <- paste0(query, "&outFields=FID,PORT_NAME,COUNTRY&outSR=4326",
                  "&orderByFields=FID&f=geojson&resultRecordCount=", page_size,
                  "&resultOffset=", offset)
    utils::download.file(url, page_file, method = "libcurl", quiet = TRUE)
    page <- sf::read_sf(page_file)
    if (!all(c("FID", "PORT_NAME", "COUNTRY") %in% names(page))) {
      stop("The port service returned an unexpected schema.", call. = FALSE)
    }
    page
  })
  ports <- do.call(rbind, pages)
  if (nrow(ports) != count || anyDuplicated(ports$FID)) {
    stop("The port download was incomplete or returned duplicate IDs.", call. = FALSE)
  }

  # Match the log's "Port Name, Country" key and keep one point per key.
  countries <- ISOcodes::ISO_3166_1
  codes <- toupper(trimws(ports$COUNTRY))
  country_names <- countries$Name[match(codes, countries$Alpha_2)]
  country_names[is.na(country_names)] <- codes[is.na(country_names)]
  port_names <- stringr::str_to_title(trimws(ports$PORT_NAME), locale = "en")
  S00_Port_Shapefile <- sf::st_sf(
    Port = paste(port_names, country_names, sep = ", "),
    PortName = port_names,
    Country = country_names,
    url = source_page,
    geometry = sf::st_transform(sf::st_geometry(ports), 4326)
  )
  valid <- !is.na(port_names) & nzchar(port_names) &
    !is.na(country_names) & nzchar(country_names) &
    sf::st_geometry_type(S00_Port_Shapefile) == "POINT" &
    !sf::st_is_empty(S00_Port_Shapefile)
  S00_Port_Shapefile <- S00_Port_Shapefile[valid, ]
  S00_Port_Shapefile <- S00_Port_Shapefile[!duplicated(S00_Port_Shapefile$Port), ]
  if (!nrow(S00_Port_Shapefile)) {
    stop("The download contained no usable port points.", call. = FALSE)
  }

  # Write beside the destination so a download or save failure leaves the
  # previous catalog intact.
  staged <- tempfile(".cruise-log-ports-", tmpdir = dirname(output))
  on.exit(unlink(staged), add = TRUE)
  save(S00_Port_Shapefile, file = staged)
  if (!file.rename(staged, output)) stop("Could not save ", output, call. = FALSE)
  message("Saved ", nrow(S00_Port_Shapefile), " port locations to ", output)
}

if (sys.nframe() == 0L) {
  args <- commandArgs(trailingOnly = TRUE)
  if (length(args) && !identical(args, "--replace")) {
    stop("Usage: Rscript download_ports.R [--replace]", call. = FALSE)
  }
  download_ports(replace = identical(args, "--replace"))
}
