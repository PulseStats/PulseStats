# HTTPS and a domain

The website speaks plain HTTP. For anything public, put a **reverse proxy** in front of it that handles HTTPS. These
examples serve `https://stats.example.com`.

Before you start:

1. Point the domain's DNS (`A` / `AAAA` record) at your server.
2. With Docker, publish the website on `127.0.0.1` only, so it is reachable only through the proxy: in `.env`,
   `PULSESTATS_WEB_BIND=127.0.0.1`, then `docker compose up -d`.
3. After HTTPS works, set **Settings → `WebAPI.SessionCookieSecure`** to `true` and restart
   (`docker compose restart pulsestats`): the login cookie is then never sent over plain HTTP.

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

The website believes `X-Forwarded-For` only from **trusted proxies** (`WebAPI.TrustedProxies`). The Docker compose
files already trust `127.0.0.1` and the private ranges, which covers a proxy on the same machine or in the same
Docker network. A proxy elsewhere: add its address in **Settings → `WebAPI.TrustedProxies`** (or in the compose
file, which overrides the setting).

## nginx serving the website files itself

For a manual installation you can also let nginx serve `web/dist` and forward only `/api/`:

```nginx
server {
    server_name stats.example.com;

    location /api/ {
        proxy_pass http://127.0.0.1:5000;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header Host $host;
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
