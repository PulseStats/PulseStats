# syntax=docker/dockerfile:1
#
# PulseStats, all in one image: the daemon (game servers connect to :27132), its web API and the website, served
# together on :5000. Pair it with MySQL - docker-compose.yml does both, and ./install.sh writes the .env for you.
# Every release is published as ghcr.io/pulsestats/pulsestats (amd64 and arm64): build it only to run your own code.
#   docker build -t pulsestats .
#   docker run --rm -p 27132:27132 -p 8080:5000 -e PULSESTATS_DB_HOST=db -e PULSESTATS_DB_PASSWORD=... pulsestats
#
# There is no config file: the database connection comes from PULSESTATS_DB_* environment variables and every other
# setting is read from the table `pulsestats_settings` (see docs/reference/settings.md). The PULSESTATS__* variables
# below make the daemon and its web API listen on all interfaces inside the container, and serve the panel.

# ---- the panel: static files, so they are built once on the build machine whatever platform the image is for
FROM --platform=$BUILDPLATFORM node:22-alpine AS panel
WORKDIR /web
# dependencies first: this layer is cached until the lock file changes
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---- the daemon
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# dependencies first: this layer is cached until requirements.txt changes
COPY requirements.txt .
RUN pip install -r requirements.txt

# never run as root (USER by uid: a runtime that checks for a non-root user, like Kubernetes runAsNonRoot, can read it).
# uploads/ (pictures uploaded in the panel), packs/ (the game packs written in the panel) and geoip/ (an optional
# GeoLite2 database) are where volumes go. The files below are copied as this user's: a chown afterwards would store
# every one of them a second time in the image.
RUN useradd --system --uid 10001 --no-create-home pulsestats \
    && mkdir -p pulsestats_images/uploads packs geoip updates \
    && chown -R pulsestats /app

# the application: the package, the schema and the numbered migrations, plus the game packs (the panel's "Load a
# pack" lists games/*.json) and the pack tools (python tools/import_pack_to_defaults.py runs here: in a Docker
# deployment the container is what reaches the database)
COPY --chown=10001 schema.sql ./schema.sql
COPY --chown=10001 migrations ./migrations
COPY --chown=10001 games ./games
COPY --chown=10001 tools ./tools
# the flags, weapons and hitgroup pictures the web API serves under /api/images/ (WebAPI.ImagesPath)
COPY --chown=10001 pulsestats_images ./pulsestats_images
# the built website, served by the web API itself (WebAPI.PanelPath)
COPY --chown=10001 --from=panel /web/dist ./web/dist
COPY --chown=10001 pulsestats ./pulsestats
USER 10001
# compiled here once: PYTHONDONTWRITEBYTECODE would make every start compile the daemon again
RUN python -m compileall -q pulsestats

ENV PULSESTATS_SCHEMA=/app/schema.sql \
    PULSESTATS_MIGRATIONS=/app/migrations \
    PULSESTATS__PulseStats__host=0.0.0.0 \
    PULSESTATS__WebAPI__host=0.0.0.0 \
    PULSESTATS__WebAPI__PanelPath=/app/web/dist

# 27132: the game servers (TCP). 5000: the website and its API (HTTP; put HTTPS in front of it).
EXPOSE 27132 5000
# updates/: releases installed from the website (Settings > Version, pulsestats/updater.py); packs/: the game packs
# made or edited in the website (games/ is the code's own and is replaced by every image and every update)
VOLUME ["/app/pulsestats_images/uploads", "/app/updates", "/app/packs"]

# healthy = the website answers (set PULSESTATS__WebAPI__port if you changed its port)
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('PULSESTATS__WebAPI__port', '5000'), timeout=4).close()"]

STOPSIGNAL SIGTERM
CMD ["python", "-m", "pulsestats"]
