FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY app.py cruise_data.py download_ports.py ./
ENV CRUISE_LOG_DATA_DIR=/data PORT=3838 PYTHONUNBUFFERED=1
EXPOSE 3838
CMD ["python", "app.py"]
