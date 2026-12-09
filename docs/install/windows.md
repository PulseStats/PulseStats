# Windows

PulseStats runs on Windows 10, 11 and Windows Server with **Docker Desktop**.

## 1. Install Docker Desktop

1. Download and install [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/). Keep the
   **WSL 2** option ticked.
2. Start it and wait until it says **Engine running**.

## 2. Download the installer

In PowerShell:

```powershell
mkdir pulsestats; cd pulsestats
Invoke-WebRequest -UseBasicParsing https://raw.githubusercontent.com/PulseStats/PulseStats/main/install.ps1 -OutFile install.ps1
```

This folder will hold your `.env` and the compose files: keep it. A clone of the repository works the same way.

## 3. Run it

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

It asks the same questions as the Linux installer, writes `.env` with random passwords, downloads and starts MySQL
and PulseStats, and prints the website's address and the `admin` password. Options: `-Yes`, `-WebPort 8080`, `-GamePort 27132`,
`-LocalOnly`, `-Build` ([build the image](docker.md#build-the-image-yourself) from a clone). Run it again to update; if you changed the code, add `-Build` once, or the release replaces it.

## 4. Open the firewall

Game servers on other machines must reach the game port. In an **administrator** PowerShell:

```powershell
New-NetFirewallRule -DisplayName "PulseStats game servers" -Direction Inbound -Protocol TCP -LocalPort 27132 -Action Allow
New-NetFirewallRule -DisplayName "PulseStats website" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow
```

Then continue with [Your first server](../getting-started/first-server.md).

## Good to know

- Docker Desktop must be running for PulseStats to run. Enable **Start Docker Desktop when you sign in** in its
  settings, and the containers start with it (`restart: unless-stopped`).
- A game server running on **the same Windows machine** connects to `127.0.0.1:27132`, but the daemon sees it
  coming from Docker's network: whitelist `["172.16.0.0/12", "192.168.65.0/24"]` (see the
  [FAQ](../help/faq.md#the-game-server-is-on-the-same-machine-as-pulsestats-what-do-i-whitelist)).
- Published on `0.0.0.0` (no reverse proxy), every visitor reaches the container from Docker Desktop's own address,
  so nobody's `X-Forwarded-For` is believed (`.\install.ps1` writes `PULSESTATS_TRUSTED_PROXIES='["127.0.0.1"]'`)
  and the website sees one address for everybody. With a reverse proxy on this machine, if every sign-in comes
  from the same address (`docker compose logs pulsestats | findstr "signed in from"`), add that address to `PULSESTATS_TRUSTED_PROXIES` in `.env`
  ([Which client IP](reverse-proxy.md#which-client-ip-the-website-sees)).
- Without Docker, the [manual installation](manual.md) works on Windows too: use `py -m venv .venv`,
  `.venv\Scripts\pip install -r requirements.txt` and `.venv\Scripts\python -m pulsestats`, with MySQL for Windows.
