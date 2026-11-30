# syntax=docker/dockerfile:1
#
# PulseStats panel image: the built panel (web/dist) served by Caddy, with /api/ forwarded to the daemon's web API,
# so the browser sees one origin and the session cookie works with no CORS setup (web/README.md, "Run it").
#   docker build -t pulsestats-web web
#   docker run --rm -p 8080:8080 -e PULSESTATS_API=daemon:5000 pulsestats-web
# PULSESTATS_API is host:port of the daemon's web API (WebAPI.host must not be 127.0.0.1 then: in the daemon's
# container that is the container itself). You usually do not need this image: the root Dockerfile serves the panel
# from the daemon itself (WebAPI.PanelPath). It is for running the panel on its own, behind Caddy.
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
ENV PULSESTATS_API=daemon:5000
EXPOSE 8080
