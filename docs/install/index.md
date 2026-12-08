# Which installation?

| Method | For | What runs |
|---|---|---|
| [**Docker** (recommended)](docker.md) | a Linux server, a VPS, a home server | `install.sh` downloads and starts two containers, MySQL and PulseStats |
| [**Windows**](windows.md) | a Windows machine or Windows Server | the same, with Docker Desktop and `install.ps1` |
| [**Docker with your own MySQL**](docker-external-mysql.md) | you already run MySQL / MariaDB and want to use it | one container, PulseStats only |
| [**Manual**](manual.md) | no Docker, or you want to run the Python process yourself | a recent Python 3, MySQL, and optionally Node.js to build the website |

Whatever you pick, the result is the same daemon and the same website, and you can move from one to another later
(see [Backups](backup.md#moving-to-another-machine)).

## Requirements

| | Minimum | Comfortable |
|---|---|---|
| CPU | 1 core | 2 cores |
| RAM | 1 GB (MySQL included) | 2 GB for several busy servers |
| Disk | 2 GB | 10 GB+ (the raw event log grows with traffic; see `CleanupTimeDays`) |
| OS | anything Docker runs on: Linux x86-64 or ARM64, Windows 10/11 or Server, macOS | |

The game servers need **SourceMod 1.12 or newer** and the **socket** extension. See [Install the plugins](../game-servers/install.md).

## After installing

1. [Connect your first game server](../getting-started/first-server.md).
2. [Put the website behind HTTPS](reverse-proxy.md) if people outside your network will use it.
3. Set up [backups](backup.md).
