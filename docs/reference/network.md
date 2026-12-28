# Network and firewall

| Port | Protocol | Direction | Purpose | Setting |
|---|---|---|---|---|
| `27132` | TCP | game servers → PulseStats | the plugins' connection (length-prefixed JSON, token authentication; see [Protocol](protocol.md)) | `PulseStats.port`, `PULSESTATS_PORT` (Docker) |
| `8080` (host) / `5000` (container) | HTTP | browsers → PulseStats | the website and its API | `WebAPI.port`, `PULSESTATS_WEB_PORT` (Docker) |
| `3306` | TCP | PulseStats → MySQL | the database | `PULSESTATS_DB_PORT` |
| `443` | HTTPS | PulseStats → Steam | `api.steampowered.com` and `avatars.steamstatic.com`: avatars, only with `Steam.WebAPIKey`; `steamcommunity.com`: the players' clans | |
| `443` | HTTPS | PulseStats → GitHub | `api.github.com`: is there a newer release; `github.com` and `*.githubusercontent.com`: its download, when you click [Update](../install/upgrading.md#from-the-website) | |
| `443` | HTTPS | PulseStats → your webhooks | the messages of your [webhooks](../guides/webhooks.md), to the host of each URL (`discord.com`) | |
| `443` | HTTPS | PulseStats → PyPI | `pypi.org` and `files.pythonhosted.org`: only for an update whose Python packages changed | |

## Firewall

- `27132`: open it **to your game servers' IPs only**. The daemon also refuses any address that is not in
  `PulseStats.WhitelistedIPs` (loopback is always allowed), and every server must present its token.
- `8080`: open to everybody, or to nobody when a reverse proxy on the same machine serves HTTPS (then publish it
  on `127.0.0.1` with `PULSESTATS_WEB_BIND=127.0.0.1`).
- `3306`: never open to the internet. The Docker install does not publish it.

`ufw` example:

```bash
sudo ufw allow from 203.0.113.10 to any port 27132 proto tcp     # a game server
sudo ufw allow 443/tcp                                           # the website through your HTTPS proxy
```

!!! warning "Docker and ufw"
    Ports published by Docker bypass `ufw` rules on Linux. To restrict `27132` with Docker, rely on
    `PulseStats.WhitelistedIPs` (which the daemon enforces) or use the `DOCKER-USER` iptables chain.

## Encryption

The game-server connection is plain TCP unless you set `PulseStats.TLS.certfile` and `PulseStats.TLS.keyfile`.
The TLS handshake only starts once the peer's IP has passed `PulseStats.WhitelistedIPs`.
The token is sent once per connection; keep the link on a trusted network, or enable TLS. The website must be
served over HTTPS by a [reverse proxy](../install/reverse-proxy.md).
