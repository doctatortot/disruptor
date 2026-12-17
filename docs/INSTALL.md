# What install.sh sets up

`install/install.sh` targets **Debian 13** and is safe to re-run. The first run generates
the secrets. Later runs upgrade the code, run migrations and restart the API, and keep
`/etc/disruptor/disruptor.conf` as it is.

## Layout

| Path | Owner | What |
|---|---|---|
| `/opt/disruptor/backend`, `/opt/disruptor/venv` | disruptor | application and virtualenv |
| `/etc/disruptor/disruptor.conf` | root:disruptor 0640 | all settings and secrets |
| `/usr/share/disruptor/liquidsoap/station.liq` | root 0644 | shared stream template (the API can't modify it) |
| `/opt/disruptor/liquidsoap/station_<id>.json` | disruptor 0600 | per-station stream config, written by the API |
| `/disruptor-media/tenants/<slug>/` | disruptor | tenant ZFS datasets (media) |
| `/disruptor-system/logs/` | disruptor | API, Liquidsoap and snapshot logs |
| `/usr/local/bin/disruptor-cli` | root | operator CLI; always runs as `disruptor` |

## Services

| Unit | Runs as | What |
|---|---|---|
| `disruptor-api` | disruptor | API on `127.0.0.1:8080`, behind nginx (`/api`) |
| `disruptor-liquidsoap@<id>` | disruptor | one stream per station, started/stopped by the API |
| `disruptor-streams` | disruptor | at boot, restarts every stream that was running |
| `disruptor-zfs-mount@<slug>` | **root** | mounts one new tenant dataset (see ZFS below) |
| `disruptor-snapshot.timer` | disruptor | daily 02:00 `tenant snapshot-all` |
| `icecast2` | icecast2 | `:8000`, served to listeners at `/stream/` by nginx |

The polkit rule (`/etc/polkit-1/rules.d/50-disruptor-liquidsoap.rules`) allows the
`disruptor` user to do exactly two things:

- start, stop and restart `disruptor-liquidsoap@<number>`;
- start `disruptor-zfs-mount@<slug>`.

## ZFS and the unprivileged API

The API runs as `disruptor`, not root. On the tenants dataset, the installer delegates:

- **on `disruptor-media/tenants` itself:** only `create` and `mount`, so it can add tenant datasets;
- **on tenant datasets:** `quota`, `compression`, `recordsize`, `atime`, `userprop` and `snapshot`.

**Not delegated:** `destroy`, `mountpoint`, `setuid`, `exec`, `canmount`, and anything on
`tenants` itself, so the server-wide quota can't be lifted. All of this was verified on
Debian 13 with ZFS 2.3.

On Linux only root can mount. When a non-root user runs `zfs create`, the dataset is
created but left unmounted. The API then starts `disruptor-zfs-mount@<slug>`, a root
oneshot that runs only `zfs mount <pool>/tenants/<slug>`, and checks that the dataset is
mounted. The slug is `[a-z0-9-]`, so it can't point outside `tenants/`.

Each tenant dataset carries a lifecycle marker, `com.disruptor:state`:

- **`pending`:** created, not yet mounted.
- **`active`:** in use.
- **`deleted`:** the tenant was removed.

Behaviour:

- A failed create leaves `pending`, and a retry resumes it.
- A dataset in any other state is never handed to a new tenant that reuses the slug.
- **Deleting a tenant never destroys media.** The dataset is marked `deleted` and kept.
  Find these datasets with `zfs get -r com.disruptor:state disruptor-media/tenants` and
  remove them deliberately.
- **Deleting a station never destroys media either.** Its folder is moved to
  `stations/.deleted/<short-name>-<id>-<time>` inside the tenant dataset, so a new
  station with the same short name starts empty. Remove `.deleted/` deliberately. (A
  folder left by a station deleted before this existed is moved there as
  `<short-name>-orphan-<time>` when the short name is reused.)

## Not done by the installer

- **ZFS itself:** `contrib` + `zfs-dkms`, and creating the pool. This is an operator decision.
- **TLS:** see the commented `listen 443` block in `/etc/nginx/sites-available/disruptor`.
- **Snapshot pruning:** snapshots are created daily but never deleted automatically.
- **Harbor ports:** firewalling them, and opening `8001` and up to the DJs who need them.
