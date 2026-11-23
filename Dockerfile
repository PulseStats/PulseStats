# syntax=docker/dockerfile:1
#
# PulseStats daemon image.
#   docker build -t pulsestats .
#   docker run --rm -p 27132:27132 -e PULSESTATS_DB_HOST=db -e PULSESTATS_DB_PASSWORD=... pulsestats
#
# There is no config file: the database connection comes from PULSESTATS_DB_* environment variables and every other
# setting is read from the table `pulsestats_settings` (see README). `PULSESTATS__PulseStats__host` below makes the daemon
# listen on all interfaces inside the container (the database default is 127.0.0.1); override it with -e if you prefer.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# dependencies first: this layer is cached until requirements.txt changes
COPY requirements.txt .
RUN pip install -r requirements.txt

# the application: the package, the schema and the numbered migrations, plus the game packs (the panel's "Load a
# pack", POST /api/servers/<ref>/apply-pack, lists games/*.json) and the pack tools (python tools/import_pack_to_defaults.py
# runs here: in a Docker deployment the container is what reaches the database)
COPY pulsestats ./pulsestats
COPY schema.sql ./schema.sql
COPY migrations ./migrations
COPY games ./games
COPY tools ./tools

# never run as root (USER by uid: a runtime that checks for a non-root user, like Kubernetes runAsNonRoot, can read it)
RUN useradd --system --uid 10001 --no-create-home pulsestats && chown -R pulsestats /app
USER 10001

ENV PULSESTATS_SCHEMA=/app/schema.sql \
    PULSESTATS_MIGRATIONS=/app/migrations \
    PULSESTATS__PulseStats__host=0.0.0.0

EXPOSE 27132

# healthy = the game-server port accepts a TCP connection (set PULSESTATS__PulseStats__port if you changed the port)
HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
    CMD ["python", "-c", "import os, socket; socket.create_connection(('127.0.0.1', int(os.environ.get('PULSESTATS__PulseStats__port', '27132'))), 3).close()"]

STOPSIGNAL SIGTERM
CMD ["python", "-m", "pulsestats"]
