#!/bin/bash
#
# Disruptor installer for Debian 13 (trixie).
#
# Usage:  sudo DISRUPTOR_HOSTNAME=radio.example.com ./install/install.sh
#
# Safe to re-run: secrets (database password, keys, Icecast passwords) are
# generated once, on first install, and kept on later runs.
#
set -euo pipefail

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
print_info()  { echo -e "${GREEN}[INFO]${NC} $1"; }
print_warn()  { echo -e "${YELLOW}[WARN]${NC} $1"; }
print_error() { echo -e "${RED}[ERROR]${NC} $1"; }

INSTALL_DIR=/opt/disruptor
CONFIG_DIR=/etc/disruptor
CONF=$CONFIG_DIR/disruptor.conf
LOG_DIR=/disruptor-system/logs
MEDIA_DIR=/disruptor-media/tenants
VENV_DIR=$INSTALL_DIR/venv
USER=disruptor
GROUP=disruptor
ZFS_MEDIA_POOL=disruptor-media
HOST=${DISRUPTOR_HOSTNAME:-_}
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ "$EUID" -ne 0 ]; then
    print_error "Please run as root (use sudo)"
    exit 1
fi

. /etc/os-release
if [ "${ID:-}" != "debian" ] || [ "${VERSION_ID:-}" != "13" ]; then
    print_error "Disruptor supports Debian 13 (trixie). Detected: ${PRETTY_NAME:-unknown}"
    [ "${DISRUPTOR_FORCE_OS:-0}" = "1" ] || exit 1
    print_warn "DISRUPTOR_FORCE_OS=1 set, continuing anyway"
fi
print_info "Installing Disruptor on ${PRETTY_NAME} (hostname: ${HOST})"

# --- packages ---------------------------------------------------------------
print_info "Installing system packages..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq \
    python3 python3-venv python3-dev \
    postgresql postgresql-contrib \
    redis-server \
    nginx \
    liquidsoap icecast2 \
    polkitd \
    ffmpeg \
    openssl curl ca-certificates \
    build-essential libpq-dev pkg-config

# --- service user and directories ------------------------------------------
if ! id -u $USER >/dev/null 2>&1; then
    print_info "Creating $USER user..."
    useradd --system --home-dir $INSTALL_DIR --create-home --shell /usr/sbin/nologin $USER
fi
install -d -m 0755 $INSTALL_DIR $CONFIG_DIR
install -d -o $USER -g $GROUP -m 0750 $LOG_DIR $LOG_DIR/liquidsoap

# --- ZFS (media storage) ------------------------------------------------------
# ZFS is not installed here: on Debian it needs the contrib component and a
# DKMS kernel module, which is the operator's call. Without it Disruptor still
# runs, but tenant creation (which creates a ZFS dataset) will fail.
if command -v zfs >/dev/null 2>&1 && zpool list $ZFS_MEDIA_POOL >/dev/null 2>&1; then
    if ! zfs list $ZFS_MEDIA_POOL/tenants >/dev/null 2>&1; then
        print_info "Creating ZFS dataset $ZFS_MEDIA_POOL/tenants..."
        zfs create -o recordsize=1M -o compression=lz4 -o atime=off \
            -o mountpoint=$MEDIA_DIR $ZFS_MEDIA_POOL/tenants
    fi
    chown $USER:$GROUP $MEDIA_DIR
    # Delegate to the service user (re-applied on every run):
    #  - on tenants itself: only create/mount (it may add tenant datasets);
    #  - on tenant datasets: the properties it manages + snapshot.
    # NOT delegated: destroy, mountpoint, setuid/exec/canmount, and anything
    # on tenants itself (so it can't lift the server-wide quota).
    # Mounting still needs root on Linux: disruptor-zfs-mount@<slug>.service.
    zfs unallow -u $USER $ZFS_MEDIA_POOL/tenants 2>/dev/null || true
    zfs allow -l -u $USER create,mount $ZFS_MEDIA_POOL/tenants
    zfs allow -d -u $USER atime,compression,mount,quota,recordsize,snapshot,userprop $ZFS_MEDIA_POOL/tenants
    print_info "ZFS media storage: $ZFS_MEDIA_POOL/tenants at $(zfs get -H -o value mountpoint $ZFS_MEDIA_POOL/tenants)"
else
    print_warn "No ZFS pool '$ZFS_MEDIA_POOL': tenant creation will fail until it exists."
    print_warn "  Enable 'contrib' in /etc/apt/sources.list.d/debian.sources, then:"
    print_warn "  apt install linux-headers-amd64 zfs-dkms zfsutils-linux"
    print_warn "  zpool create $ZFS_MEDIA_POOL <disks>   # then re-run this installer"
fi
install -d -o $USER -g $GROUP -m 0750 $MEDIA_DIR

# --- application ------------------------------------------------------------
print_info "Installing application..."
rm -rf $INSTALL_DIR/backend.new
cp -r "$SCRIPT_DIR/backend" $INSTALL_DIR/backend.new
find $INSTALL_DIR/backend.new -name __pycache__ -type d -prune -exec rm -rf {} +
rm -rf $INSTALL_DIR/backend.old
[ -d $INSTALL_DIR/backend ] && mv $INSTALL_DIR/backend $INSTALL_DIR/backend.old
mv $INSTALL_DIR/backend.new $INSTALL_DIR/backend
rm -rf $INSTALL_DIR/backend.old
cp "$SCRIPT_DIR/requirements.txt" $INSTALL_DIR/
chown -R $USER:$GROUP $INSTALL_DIR

print_info "Creating Python virtual environment..."
[ -x $VENV_DIR/bin/python ] || runuser -u $USER -- python3 -m venv $VENV_DIR
runuser -u $USER -- $VENV_DIR/bin/pip install -q -r $INSTALL_DIR/requirements.txt

# --- PostgreSQL / Redis -------------------------------------------------------
print_info "Setting up PostgreSQL and Redis..."
systemctl enable --now postgresql redis-server

# --- configuration (first install only: never regenerate secrets) -------------
if [ ! -f "$CONF" ]; then
    print_info "Generating configuration and secrets..."
    DB_PASSWORD=$(openssl rand -hex 24)
    ICECAST_SOURCE_PASSWORD=$(openssl rand -hex 24)
    ICECAST_ADMIN_PASSWORD=$(openssl rand -hex 24)

    install -o root -g $GROUP -m 0640 "$SCRIPT_DIR/install/config/disruptor.example.conf" "$CONF"
    sed -i \
        -e "s|^DATABASE_URL=.*|DATABASE_URL=postgresql+asyncpg://disruptor:$DB_PASSWORD@localhost/disruptor|" \
        -e "s|^SECRET_KEY=.*|SECRET_KEY=$(openssl rand -hex 32)|" \
        -e "s|^JWT_SECRET_KEY=.*|JWT_SECRET_KEY=$(openssl rand -hex 32)|" \
        -e "s|^ICECAST_SOURCE_PASSWORD=.*|ICECAST_SOURCE_PASSWORD=$ICECAST_SOURCE_PASSWORD|" \
        -e "s|^ICECAST_ADMIN_PASSWORD=.*|ICECAST_ADMIN_PASSWORD=$ICECAST_ADMIN_PASSWORD|" \
        "$CONF"
    if [ "$HOST" != "_" ]; then
        sed -i \
            -e "s|^#ICECAST_PUBLIC_URL=.*|ICECAST_PUBLIC_URL=http://$HOST/stream|" \
            -e "s|^#HARBOR_PUBLIC_HOST=.*|HARBOR_PUBLIC_HOST=$HOST|" \
            "$CONF"
    fi

    # Database: the app user owns its database (PostgreSQL 15+ no longer lets
    # a merely-granted user create tables in the public schema).
    runuser -u postgres -- psql -qtA -v ON_ERROR_STOP=1 <<SQL
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'disruptor') THEN
    CREATE ROLE disruptor LOGIN PASSWORD '$DB_PASSWORD';
  ELSE
    ALTER ROLE disruptor LOGIN PASSWORD '$DB_PASSWORD';
  END IF;
END \$\$;
SQL
    runuser -u postgres -- psql -qtAc "SELECT 1 FROM pg_database WHERE datname='disruptor'" | grep -q 1 \
        || runuser -u postgres -- createdb -O disruptor disruptor

    # Icecast gets the SAME passwords (Liquidsoap authenticates with them).
    sed -i \
        -e "s|<source-password>[^<]*</source-password>|<source-password>$ICECAST_SOURCE_PASSWORD</source-password>|" \
        -e "s|<relay-password>[^<]*</relay-password>|<relay-password>$(openssl rand -hex 24)</relay-password>|" \
        -e "s|<admin-password>[^<]*</admin-password>|<admin-password>$ICECAST_ADMIN_PASSWORD</admin-password>|" \
        /etc/icecast2/icecast.xml
    [ "$HOST" != "_" ] && sed -i "s|<hostname>[^<]*</hostname>|<hostname>$HOST</hostname>|" /etc/icecast2/icecast.xml
else
    print_info "Keeping existing $CONF (secrets are not regenerated)"
fi
chown root:$GROUP "$CONF"
chmod 0640 "$CONF"
install -o root -g $GROUP -m 0640 "$SCRIPT_DIR/install/config/logging.conf" $CONFIG_DIR/logging.conf
systemctl enable icecast2
systemctl restart icecast2

# --- streaming: template, station config dir, polkit ---------------------------
print_info "Installing Liquidsoap template and polkit rule..."
install -d -o root -g root -m 0755 /usr/share/disruptor/liquidsoap
install -o root -g root -m 0644 "$SCRIPT_DIR/install/liquidsoap/station.liq" /usr/share/disruptor/liquidsoap/station.liq
install -d -o $USER -g $GROUP -m 0750 $INSTALL_DIR/liquidsoap
install -o root -g root -m 0644 "$SCRIPT_DIR/install/polkit/50-disruptor-liquidsoap.rules" /etc/polkit-1/rules.d/50-disruptor-liquidsoap.rules
systemctl restart polkit

# --- CLI and systemd units --------------------------------------------------
install -o root -g root -m 0755 "$SCRIPT_DIR/install/bin/disruptor-cli" /usr/local/bin/disruptor-cli
for unit in disruptor-api.service disruptor-liquidsoap@.service disruptor-zfs-mount@.service disruptor-streams.service disruptor-snapshot.service disruptor-snapshot.timer; do
    install -o root -g root -m 0644 "$SCRIPT_DIR/install/systemd/$unit" /etc/systemd/system/$unit
done
systemctl daemon-reload

# --- database migrations ----------------------------------------------------
print_info "Running database migrations..."
runuser -u $USER -- sh -c "set -a; . $CONF; set +a; cd $INSTALL_DIR/backend && $VENV_DIR/bin/alembic upgrade head"

# --- nginx ------------------------------------------------------------------
print_info "Configuring nginx..."
sed "s|server_name radio.example.com;|server_name $HOST;|" "$SCRIPT_DIR/install/nginx/disruptor.conf" \
    > /etc/nginx/sites-available/disruptor
ln -sf /etc/nginx/sites-available/disruptor /etc/nginx/sites-enabled/disruptor
if [ -L /etc/nginx/sites-enabled/default ] && \
   [ "$(readlink /etc/nginx/sites-enabled/default)" = "/etc/nginx/sites-available/default" ]; then
    print_info "Disabling Debian's default nginx site (it would shadow Disruptor on port 80)"
    rm /etc/nginx/sites-enabled/default
fi
nginx -t
systemctl enable nginx
systemctl reload nginx || systemctl restart nginx

# --- start ------------------------------------------------------------------
print_info "Starting Disruptor..."
# restart (not `enable --now`): on a re-run/upgrade the API must load the
# newly installed code, and `--now` leaves an already-running service alone.
systemctl enable disruptor-api disruptor-streams.service disruptor-snapshot.timer
systemctl restart disruptor-api
systemctl start disruptor-snapshot.timer
# Bring every enabled stream onto the newly installed code: rewrite each
# station config and restart it. A station still running the old template
# would crash-loop on its next restart if the config format changed.
systemctl restart disruptor-streams.service
for i in $(seq 1 30); do
    curl -fs http://127.0.0.1:8080/health >/dev/null 2>&1 && break
    sleep 1
done
if curl -fs http://127.0.0.1:8080/health; then
    echo
    print_info "API is healthy."
else
    print_error "API did not become healthy: journalctl -u disruptor-api"
    exit 1
fi

cat <<EOF

============================================================
 Disruptor is installed.

 1. Create the first superuser (log in with tenant "system"):
      sudo disruptor-cli superuser create --email you@example.com
 2. Create a tenant and its admin:
      sudo disruptor-cli tenant create --slug my-radio --name "My Radio"
      sudo disruptor-cli tenant add-admin --tenant my-radio --email admin@example.com
 3. Check everything:
      sudo disruptor-cli status

 API:      http://${HOST/_/<this-host>}/api   (docs at /api/docs)
 Streams:  http://${HOST/_/<this-host>}/stream/<tenant>/<station>
 Config:   $CONF   Logs: $LOG_DIR
============================================================
EOF
