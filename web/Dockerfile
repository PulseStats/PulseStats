# syntax=docker/dockerfile:1
#
# PulseStats panel image: the built panel (web/dist) served by Caddy, with /api/ forwarded to the daemon's web API,
# so the browser sees one origin and the session cookie works with no CORS setup (web/README.md, "Run it").
#   docker build -t pulsestats-web web
#   docker run --rm -p 8080:8080 -e PULSESTATS_API=daemon:5000 pulsestats-web
# PULSESTATS_API is host:port of the daemon's web API (WebAPI.host must not be 127.0.0.1 then: in the daemon's
# container that is the container itself). You usually do not need this image: the root Dockerfile serves the panel
# from the daemon itself (WebAPI.PanelPath). It is for running the panel on its own, behind Caddy.
# PULSESTATS_WEB_TRUSTED_PROXIES: the proxies in front of this container whose X-Forwarded-For Caddy believes,
# space separated (default: none but the container itself), e.g. -e PULSESTATS_WEB_TRUSTED_PROXIES=172.17.0.1
FROM node:22-alpine AS build
WORKDIR /web
# dependencies first: this layer is cached until the lock file changes
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM caddy:2.10-alpine
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /web/dist /srv
# never root (by uid, like the main image): :8080 needs no privilege, and Caddy writes nothing that matters here
# (no admin API, no certificates), so its data and config folders go to /tmp instead of the image's root-owned
# /data and /config volumes
ENV PULSESTATS_API=daemon:5000 \
    XDG_DATA_HOME=/tmp/caddy-data \
    XDG_CONFIG_HOME=/tmp/caddy-config
USER 65534:65534
EXPOSE 8080
