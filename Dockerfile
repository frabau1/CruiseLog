FROM rocker/r-ver:4.5.1

# Build tools and system libraries for sf, tmap, and their R dependencies.
RUN apt-get update && apt-get install -y --no-install-recommends \
    cmake libcurl4-openssl-dev libssl-dev libxml2-dev libicu-dev \
    libgdal-dev libgeos-dev libproj-dev libsqlite3-dev libudunits2-dev \
    libfontconfig1-dev libfreetype6-dev libharfbuzz-dev libfribidi-dev \
    libpng-dev libjpeg-dev libtiff-dev python3 python3-venv \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements-r.txt requirements.txt ./
RUN Rscript -e 'packages <- readLines("requirements-r.txt"); install.packages(packages); stopifnot(all(vapply(packages, requireNamespace, logical(1), quietly = TRUE)))'
RUN python3 -m venv /opt/cruise-python \
    && /opt/cruise-python/bin/python -m pip install --no-cache-dir -r requirements.txt

COPY app.R initialize_data.R download_ports.py ./
ENV CRUISE_LOG_PYTHON=/opt/cruise-python/bin/python \
    CRUISE_LOG_DATA_DIR=/data

EXPOSE 3838
CMD ["Rscript", "-e", "shiny::runApp('.', host = '0.0.0.0', port = 3838)"]
