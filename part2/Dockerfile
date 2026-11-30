# Lab queue service - small, runtime-only image (no pytest, no tests, no site, no postman).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8000 \
    DATA_DIR=/data

# Unprivileged user. /data is created and owned by it BEFORE the volume is mounted, so a new
# named volume inherits this ownership and the service can write queue.txt / queue.lock.
RUN useradd --system --uid 10001 --no-create-home appuser \
    && mkdir /data \
    && chown appuser /data

WORKDIR /srv

# Only the app/ package is copied (the .dockerignore keeps the rest of the context out).
COPY app/ ./app/

USER appuser
EXPOSE 8000

# -m so that /srv (the directory containing app/) is on sys.path and app/queue.py does not
# shadow the stdlib "queue" module. The process is the container's main process (PID 1).
CMD ["python", "-m", "app.server"]
