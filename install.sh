#!/usr/bin/env bash
# PulseStats installer for Linux and macOS: MySQL + PulseStats (daemon, web API and website) with Docker.
#
#   ./install.sh                 interactive: asks for the ports, writes .env, downloads and starts everything
#   ./install.sh --yes           the defaults, no questions (website :8080, game servers :27132)
#   ./install.sh --web-port 80 --game-port 27132 --local-only --yes
#   ./install.sh --build         builds the image from the code in this folder instead of downloading the last release
#
# Run it again at any time, that is also how you upgrade: an existing .env is kept (your passwords are never
# replaced), the last release is downloaded and the containers are restarted. The options you give are applied to it.
# It needs no checkout: alone in an empty folder, it downloads the compose files it uses.
set -euo pipefail

cd "$(dirname "$0")"

WEB_PORT=""
GAME_PORT=""
WEB_BIND=""
ASSUME_YES=0
BUILD=0
FILES_URL="https://raw.githubusercontent.com/PulseStats/PulseStats/main"
LOCAL_IMAGE="pulsestats:local"

bold() { printf '\033[1m%s\033[0m\n' "$*"; }
info() { printf '  \033[36m>\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
fail() { printf '  \033[31mx\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
    sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
}

check_port() {   # check_port <what> <value>
    [[ "$2" =~ ^[1-9][0-9]{0,4}$ ]] && [ "$2" -le 65535 ] || fail "$1: a port is a number from 1 to 65535, not '$2'"
}

while [ $# -gt 0 ]; do
    case "$1" in
        --web-port)   check_port "$1" "${2:-}"; WEB_PORT="$2"; shift 2 ;;
        --game-port)  check_port "$1" "${2:-}"; GAME_PORT="$2"; shift 2 ;;
        --local-only) WEB_BIND="127.0.0.1"; shift ;;
        --build)      BUILD=1; shift ;;
        -y|--yes)     ASSUME_YES=1; shift ;;
        -h|--help)    usage ;;
        *) fail "unknown option: $1 (see --help)" ;;
    esac
done

ask() {   # ask <question> <default> -> the answer on stdout
    local answer=""
    if [ "$ASSUME_YES" -eq 0 ] && [ -t 0 ]; then
        read -r -p "  $1 [$2]: " answer || true
    fi
    printf '%s' "${answer:-$2}"
}

random_password() {
    # 24 characters a shell, a .env and a MySQL URL all take as they are
    LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 24 || true
}

bold "PulseStats installer"

# ---- 1. Docker ---------------------------------------------------------------------------------------------------
command -v docker >/dev/null 2>&1 \
    || fail "Docker is not installed. Install it first: https://docs.docker.com/engine/install/ (or: curl -fsSL https://get.docker.com | sh)"
docker compose version >/dev/null 2>&1 \
    || fail "the Docker Compose plugin is missing ('docker compose'). See https://docs.docker.com/compose/install/linux/"
docker info >/dev/null 2>&1 \
    || fail "Docker is installed but this user cannot use it. Start Docker, or add yourself to the docker group (sudo usermod -aG docker \$USER, then log in again), or run with sudo."
info "Docker $(docker version --format '{{.Server.Version}}' 2>/dev/null || echo '?') with $(docker compose version --short 2>/dev/null || echo 'compose')"

# ---- 2. the compose files: here already in a checkout ------------------------------------------------------------
for name in docker-compose.yml docker-compose.external-db.yml .env.example; do
    [ -f "$name" ] && continue
    curl -fsSL "$FILES_URL/$name" -o "$name.part" || fail "could not download $FILES_URL/$name"
    mv "$name.part" "$name"
    info "downloaded $name"
done
mkdir -p geoip          # before the umask below: the container, another user, reads it
if [ "$BUILD" -eq 1 ] && [ ! -f Dockerfile ]; then
    fail "--build needs the code: git clone https://github.com/PulseStats/PulseStats.git"
fi

# ---- 3. .env -----------------------------------------------------------------------------------------------------
env_value() { { grep -E "^$1=" .env || true; } | tail -n 1 | cut -d= -f2- ; }

set_env() {   # set_env <key> <value>: change that line of .env, or add it
    [ "$(env_value "$1")" = "$2" ] && return
    if grep -qE "^$1=" .env; then
        # written back into the same file: it keeps its owner and its mode
        local changed
        changed="$(sed "s/^$1=.*/$1=$2/" .env)"
        printf '%s\n' "$changed" > .env
    else
        printf '\n%s=%s\n' "$1" "$2" >> .env
    fi
    info "changed in .env: $1=$2"
}

if [ -s .env ]; then                            # an empty one is what an installer that was stopped left: start again
    info ".env exists: keeping it (your passwords stay as they are, and the ports unless you gave others)"
    if [ -n "$WEB_PORT" ]; then set_env PULSESTATS_WEB_PORT "$WEB_PORT"; fi
    if [ -n "$GAME_PORT" ]; then set_env PULSESTATS_PORT "$GAME_PORT"; fi
    if [ -n "$WEB_BIND" ]; then
        set_env PULSESTATS_WEB_BIND "$WEB_BIND"
        # what this script wrote for "no reverse proxy": there is one now (see below)
        if [ "$(env_value PULSESTATS_TRUSTED_PROXIES)" = "'[\"127.0.0.1\"]'" ]; then
            set_env PULSESTATS_TRUSTED_PROXIES ""
        fi
    fi
else
    WEB_PORT="${WEB_PORT:-$(ask 'Port of the website' 8080)}"
    GAME_PORT="${GAME_PORT:-$(ask 'Port the game servers connect to' 27132)}"
    check_port "Port of the website" "$WEB_PORT"
    check_port "Port the game servers connect to" "$GAME_PORT"
    if [ -z "$WEB_BIND" ]; then
        behind_proxy="$(ask 'Will a reverse proxy (nginx, Caddy...) on this machine serve the website over HTTPS? y/N' n)"
        case "$behind_proxy" in [yY]*) WEB_BIND="127.0.0.1" ;; *) WEB_BIND="0.0.0.0" ;; esac
    fi
    # no reverse proxy in front: believe nobody's X-Forwarded-For. The compose default also trusts the network's
    # gateway, where a proxy on this machine comes from, but on Docker Desktop or rootless Docker every client does
    TRUSTED_PROXIES=""
    if [ "$WEB_BIND" != "127.0.0.1" ]; then TRUSTED_PROXIES="'[\"127.0.0.1\"]'"; fi
    ADMIN_PASSWORD="$(random_password)"
    umask 077                                   # the .env holds passwords: readable by its owner only
    sed -e "s/^PULSESTATS_DB_PASSWORD=.*/PULSESTATS_DB_PASSWORD=$(random_password)/" \
        -e "s/^MYSQL_ROOT_PASSWORD=.*/MYSQL_ROOT_PASSWORD=$(random_password)/" \
        -e "s/^PULSESTATS_WEB_ADMIN_PASSWORD=.*/PULSESTATS_WEB_ADMIN_PASSWORD=$ADMIN_PASSWORD/" \
        -e "s/^PULSESTATS_WEB_PORT=.*/PULSESTATS_WEB_PORT=$WEB_PORT/" \
        -e "s/^PULSESTATS_WEB_BIND=.*/PULSESTATS_WEB_BIND=$WEB_BIND/" \
        -e "s/^PULSESTATS_TRUSTED_PROXIES=.*/PULSESTATS_TRUSTED_PROXIES=$TRUSTED_PROXIES/" \
        -e "s/^PULSESTATS_PORT=.*/PULSESTATS_PORT=$GAME_PORT/" \
        .env.example > .env.part || { rm -f .env.part; fail "could not write .env"; }
    mv .env.part .env
    info "wrote .env with random passwords (keep it safe, never commit it)"
fi

WEB_PORT="$(env_value PULSESTATS_WEB_PORT)"; WEB_PORT="${WEB_PORT:-8080}"
GAME_PORT="$(env_value PULSESTATS_PORT)"; GAME_PORT="${GAME_PORT:-27132}"
ADMIN_PASSWORD="$(env_value PULSESTATS_WEB_ADMIN_PASSWORD)"

# ---- 4. download (or build) and start ----------------------------------------------------------------------------
# no -f: COMPOSE_FILE in .env picks docker-compose.external-db.yml for a MySQL of your own
if [ "$BUILD" -eq 1 ] && [ "$(env_value PULSESTATS_IMAGE)" != "$LOCAL_IMAGE" ]; then
    # kept in .env, so the next run builds again instead of replacing your code with the release
    printf '\nPULSESTATS_IMAGE=%s\n' "$LOCAL_IMAGE" >> .env
fi
if [ "$(env_value PULSESTATS_IMAGE)" = "$LOCAL_IMAGE" ]; then
    info "building the image from this folder (a few minutes the first time)"
    docker compose build pulsestats
else
    info "downloading PulseStats"
    docker compose pull pulsestats \
        || fail "the image could not be downloaded. Try again, or build it here: ./install.sh --build (needs the repository)"
fi
info "starting"
docker compose up -d --no-build

# ---- 5. wait until the website answers ---------------------------------------------------------------------------
info "waiting for PulseStats to come up"
ready=0
for _ in $(seq 1 90); do
    if docker compose exec -T pulsestats \
        python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/api/health', timeout=3)" \
        >/dev/null 2>&1; then
        ready=1
        break
    fi
    sleep 2
done
if [ "$ready" -ne 1 ]; then
    warn "PulseStats did not answer within 3 minutes. Its logs:"
    docker compose logs --tail 40 pulsestats || true
    fail "see https://pulsestats.github.io/PulseStats-docs/help/troubleshooting/"
fi

HOST_IP="$( (hostname -I 2>/dev/null || true) | awk '{print $1}')"
HOST_IP="${HOST_IP:-<this-machine>}"

echo
bold "PulseStats is running."
echo
if [ "$(env_value PULSESTATS_WEB_BIND)" = "127.0.0.1" ]; then
    echo "  Website        http://localhost:$WEB_PORT   (this machine only: point your HTTPS reverse proxy at it)"
else
    echo "  Website        http://$HOST_IP:$WEB_PORT   (from this machine: http://localhost:$WEB_PORT)"
fi
if [ -n "$ADMIN_PASSWORD" ]; then
    echo "  Sign in        admin / $ADMIN_PASSWORD   (change it after signing in)"
else
    echo "  Sign in        admin / the generated password: docker compose exec pulsestats cat /app/updates/admin-password.txt"
fi
echo "  Game servers   connect to $HOST_IP:$GAME_PORT"
echo
echo "  Next:"
echo "    1. Sign in, open Games: New game, then + Server on that game (copy its token: it is shown once)."
echo "    2. On the server's page: Load a pack, the one of your game (css_default, source_default...)."
echo "    3. Settings > PulseStats.WhitelistedIPs: add the game server's public IP, then: docker compose restart pulsestats"
echo "    4. Install the SourceMod plugins on the game server and set sm_pulsestats_host / _port / _token."
echo
echo "  Every step explained: https://pulsestats.github.io/PulseStats-docs/getting-started/first-server/"
echo "  Logs: docker compose logs -f pulsestats     Stop: docker compose down     Upgrade: ./install.sh"
