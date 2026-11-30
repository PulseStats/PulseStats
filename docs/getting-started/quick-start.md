# Quick start

This installs **MySQL, the PulseStats daemon and the website** on one machine with Docker, in about five minutes.

!!! info "What you need"
    - A Linux server (or macOS / Windows with Docker Desktop) with **1 GB of RAM** free and **2 GB of disk**.
    - **Docker** with the **Compose plugin**. On Linux: `curl -fsSL https://get.docker.com | sh`.
    - **git**, to download PulseStats (or download the repository as a ZIP).

    On Windows, follow [Windows](../install/windows.md) instead: it is the same thing with `install.ps1`.

## 1. Download PulseStats

```bash
git clone https://github.com/Dolly132/PulseStats-Dev.git pulsestats
cd pulsestats
```

## 2. Run the installer

```bash
./install.sh
```

It asks three questions (press **Enter** to keep the defaults):

| Question | Default | |
|---|---|---|
| Port of the website | `8080` | Where you will open the website. |
| Port the game servers connect to | `27132` | What you will set as `sm_pulsestats_port` on the game servers. |
| Will a reverse proxy serve the website over HTTPS? | no | Answer **y** if you will put nginx or Caddy in front (see [HTTPS and a domain](../install/reverse-proxy.md)): the website is then only reachable from this machine. |

Then it:

1. writes a `.env` file with **random passwords** for MySQL and for the website's `admin` account,
2. builds the image and starts the two containers (`db` and `pulsestats`),
3. waits until the website answers and prints how to sign in:

```text
PulseStats is running.

  Website        http://203.0.113.5:8080   (from this machine: http://localhost:8080)
  Sign in        admin / Xk2v9QpL7mN4rT8wZ3yB6cDf   (change it after signing in)
  Game servers   connect to 203.0.113.5:27132
```

!!! tip "No questions"
    `./install.sh --yes` uses the defaults. `./install.sh --help` lists every option.

## 3. Sign in

Open the website, click **Sign in** and use `admin` with the password the installer printed (it is also in `.env`,
as `PULSESTATS_WEB_ADMIN_PASSWORD`). Change it right away: **Panel users** → `admin` → change the password. (You can then remove
`PULSESTATS_WEB_ADMIN_PASSWORD` from `.env`: it is only used when the website has no user yet.)

## 4. Connect your first game server

You now have an empty PulseStats. Follow [Your first server](first-server.md): add the game and the server on the
website, load a game pack, allow the server's IP and install the plugins.

## Everyday commands

Run them from the `pulsestats` folder:

| | |
|---|---|
| See the logs | `docker compose logs -f pulsestats` |
| Restart (after changing a setting) | `docker compose restart pulsestats` |
| Stop everything | `docker compose down` (your data stays in the Docker volumes) |
| Start again | `docker compose up -d` |
| Upgrade | `git pull && ./install.sh` (see [Upgrading](../install/upgrading.md)) |
| Back up the database | see [Backups](../install/backup.md) |
