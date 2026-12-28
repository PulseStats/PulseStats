# HTTPS and a domain

The website speaks plain HTTP. For anything public, put a **reverse proxy** in front of it that handles HTTPS. These
examples serve `https://stats.example.com`.

Before you start:

1. Point the domain's DNS (`A` / `AAAA` record) at your server.
2. With Docker, publish the website on `127.0.0.1` only, so it is reachable only through the proxy: in `.env`,
   `PULSESTATS_WEB_BIND=127.0.0.1`, then `docker compose up -d`.
3. The login cookie is marked `Secure` (never sent over plain HTTP) by itself when the proxy says the browser used
   HTTPS (`X-Forwarded-Proto: https`, which Caddy always sends and the nginx example below sets) and is a trusted
   proxy (see [Which client IP the website sees](#which-client-ip-the-website-sees)). A proxy that does not send
   it: set **Settings → `WebAPI.SessionCookieSecure`** to `true` and restart (`docker compose restart pulsestats`).

The game port (`27132`) is **not** HTTP and does not go through the proxy.

## Caddy (simplest)

[Caddy](https://caddyserver.com/docs/install) gets and renews the certificate by itself. `/etc/caddy/Caddyfile`:

```caddy
stats.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

`sudo systemctl reload caddy`. That is all.

## nginx

With [certbot](https://certbot.eff.org/) for the certificate. `/etc/nginx/sites-available/pulsestats`:

```nginx
server {
    listen 80;
    server_name stats.example.com;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        # the real client IP, for the login throttle and the audit log. Never append to what the client sent.
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        client_max_body_size 10m;     # pictures uploaded on the website
    }
}
```

```bash
sudo ln -s /etc/nginx/sites-available/pulsestats /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d stats.example.com
```

## Traefik, Nginx Proxy Manager, Cloudflare Tunnel...

Any proxy works: forward everything to `http://<docker host>:8080` (or `5000` for a manual install) and pass the
client's address in `X-Forwarded-For`. The website and its API are on one address, so there is nothing else to
route.

## Which client IP the website sees

The website believes `X-Forwarded-For` and `X-Forwarded-Proto` only from **trusted proxies**
(`WebAPI.TrustedProxies`): from anybody else they could pick their own IP, and the login throttle and the audit log
would believe it. The Docker compose files trust `127.0.0.1` and `172.30.27.1`, the gateway of their network
(a fixed subnet, `172.30.27.0/24`), which is where a proxy on the same machine comes from. `./install.sh` and
`.\install.ps1` trust only `127.0.0.1` when you answer that no proxy is in front.

A proxy elsewhere, or in another container: set `PULSESTATS_TRUSTED_PROXIES` in `.env` to a JSON list of its
addresses, then `docker compose up -d`:

```bash
PULSESTATS_TRUSTED_PROXIES='["127.0.0.1", "172.30.27.1", "192.0.2.10"]'
```

**No proxy in front?** Set `PULSESTATS_TRUSTED_PROXIES='["127.0.0.1"]'` (the installers do). On Docker Desktop and
rootless Docker every visitor reaches the container through the network's gateway, so trusting `172.30.27.1`
without a proxy behind it lets a visitor choose their own IP - and get around the login throttle.

The variable wins over **Settings → `WebAPI.TrustedProxies`** (the page shows it as overridden). Trust the proxy's
own address, never a whole private range: on Docker Desktop, rootless Docker or behind NAT, every visitor can come
from a private address. The subnet is taken on your network or VPN already: set `PULSESTATS_SUBNET` to another one
and `PULSESTATS_TRUSTED_PROXIES` to its `.1`.

## nginx serving the website files itself

For a manual installation you can also let nginx serve `web/dist` and forward only `/api/`:

```nginx
server {
    server_name stats.example.com;

    location /api/ {
        proxy_pass http://127.0.0.1:5000;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;     # marks the login cookie Secure over HTTPS
        proxy_set_header Host $host;
        client_max_body_size 10m;                       # pictures uploaded on the website
    }

    location / {
        root /opt/pulsestats/app/web/dist;
        try_files $uri /index.html;        # a single-page app: unknown paths go to index.html
        # what WebAPI.PanelPath and the pulsestats-web image send with the website: no MIME sniffing, no full
        # URL in the Referer to other sites, no framing by another site
        add_header X-Content-Type-Options nosniff always;
        add_header Referrer-Policy strict-origin-when-cross-origin always;
        add_header X-Frame-Options SAMEORIGIN always;
        add_header Content-Security-Policy "frame-ancestors 'self'; object-src 'none'; base-uri 'self'" always;
    }
}
```

The website cannot be shown inside a frame on another site. The pictures under `/api/images/` come from the
daemon with a policy of their own that forbids script, so an uploaded SVG opened in a tab runs nothing.

## A path instead of a subdomain

Serving the website under `https://example.com/stats/` is not supported by the built website: use a subdomain.
