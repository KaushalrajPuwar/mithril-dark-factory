FROM python:3.13-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    EXPOSURE_DB=/app/data/exposure.sqlite3

COPY exposure/ ./exposure/

CMD ["python", "-m", "exposure.http"]
