# Disruptor - Internet Radio Automation System

**Disruptor** is a full-featured internet radio automation platform built to disrupt competition with modern Python architecture, true multi-tenant design, and unmatched portability.

## Why Disruptor?

- **Modern Python Stack**: FastAPI async performance vs PHP
- **True Multi-Tenancy**: Organization-level isolation from the ground up
- **Professional Clockwheel**: Visual format clock editor with category-based programming
- **ZFS Storage**: First-class support for snapshots, compression, and quotas
- **Instant Backups**: ZFS snapshots in <1 second
- **10x Faster Migration**: ZFS send/receive vs file copying
- **Storage Efficiency**: 30-50% savings with automatic lz4 compression

## Features

- Multi-tenant with complete data isolation
- Multiple stations per tenant
- Professional clockwheel (format clock) support
- Automated DJ scheduling
- Live broadcasting with automatic source switching
- Real-time "Now Playing" updates via WebSocket
- Media library with metadata extraction
- Role-based access control (RBAC)
- Analytics with TimescaleDB
- RESTful API with auto-documentation
- ZFS-optimized storage

## Requirements

- **Debian 13 (trixie)**, the only supported OS. The installer checks for it.
- **ZFS for media storage** (per-tenant datasets with quotas and snapshots). On Debian it
  needs the `contrib` component and a DKMS module, so the installer doesn't install it.
- **Everything else comes from Debian** and is installed by `install.sh`:
  PostgreSQL 17, Redis, nginx, Liquidsoap 2.3, Icecast 2.4, polkit and Python 3.13.

## Installation

```bash
# 1. ZFS (enable 'contrib' in /etc/apt/sources.list.d/debian.sources first)
sudo apt install linux-headers-amd64 zfs-dkms zfsutils-linux
sudo zpool create -o ashift=12 disruptor-media raidz /dev/sda /dev/sdb /dev/sdc

# 2. Install (safe to re-run: upgrades in place, keeps secrets)
git clone https://forgejo.synchresis.net/synchresis/disruptor.git
cd disruptor
sudo DISRUPTOR_HOSTNAME=radio.example.com ./install/install.sh

# 3. Bootstrap
sudo disruptor-cli superuser create --email you@example.com      # logs in with tenant "system"
sudo disruptor-cli tenant create --slug my-radio --name "My Radio" --quota-gb 100
sudo disruptor-cli tenant add-admin --tenant my-radio --email admin@example.com
sudo disruptor-cli status
```

Passwords are prompted for, or read with `--password-stdin` in scripts. They are never
taken as arguments, because arguments are visible in `ps`.

| `disruptor-cli` command | What it does |
|---|---|
| `superuser create` | superuser in the internal `system` tenant |
| `tenant create` / `tenant add-admin` / `tenant list` | tenants and their admins |
| `tenant snapshot-all` | snapshot every tenant (the daily timer runs this at 02:00) |
| `stream resume` | start every stream that should be running (runs at boot) |
| `status` | database, Redis, Icecast and every station's stream |

The installer was verified end to end on a clean Debian 13 VM with ZFS: install, bootstrap,
upload, stream through nginx, snapshots, upgrade in place, and streams resuming after a
reboot. See [docs/INSTALL.md](docs/INSTALL.md) for what it sets up and why.

After installing, open `http://<your-host>/` and sign in. The web UI is server-rendered and
built for keyboard and screen reader use (see [docs/ACCESSIBILITY.md](docs/ACCESSIBILITY.md)).

## Architecture

Built with:
- **FastAPI** - Modern async Python web framework
- **PostgreSQL + TimescaleDB** - Database with time-series analytics
- **Redis** - Caching, sessions, task queue, pub/sub
- **Dramatiq** - Background task processing
- **Liquidsoap** - AutoDJ and audio processing
- **Icecast** - Streaming server
- **ZFS** - First-class storage with snapshots and compression

## Documentation

- [CI and running the tests locally](docs/CI.md)
- [Streaming: Liquidsoap, Icecast, going live](docs/STREAMING.md)
- [Accessibility: how the web UI is built, and a screen reader test checklist](docs/ACCESSIBILITY.md)

## License

[License TBD]

## Contributing

[Contributing guidelines TBD]
