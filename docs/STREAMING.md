# Streaming

Each station runs its own Liquidsoap process (`disruptor-liquidsoap@<station-id>.service`)
that streams MP3 at 128 kbps to the host's shared Icecast server.

```
live DJ (harbor, /live)  ──┐
music directory (shuffle) ─┼─ fallback ─▶ Icecast /<tenant-slug>/<station>
silence ───────────────────┘
```

- **Live wins.** As soon as a DJ connects, they are on air. When they disconnect, the
  station falls back to its music directory.
- **The mount never drops.** If the music directory is empty, the station plays silence
  instead of disconnecting listeners.
- **The music directory is watched.** Files added or removed are picked up without a restart.

## Using it (API)

| Call | Who | What |
|---|---|---|
| `GET /api/v1/stations/{id}/stream` | any tenant user | state (`active`, `inactive`, `failed`, ...), mount, listen URL; tenant admins also get the DJ connection details |
| `POST /api/v1/stations/{id}/stream/start` | tenant admin | writes the station config, starts the unit |
| `POST /api/v1/stations/{id}/stream/restart` | tenant admin | rewrites the config from current station settings, restarts |
| `POST /api/v1/stations/{id}/stream/stop` | tenant admin | stops the unit |
| `POST /api/v1/stations/{id}/stream/skip` | tenant admin | skips the current automation track; 409 if a live DJ is on air, it's playing silence, or the stream isn't running |

### Now playing

While a stream is active, `GET .../stream` includes `now_playing`:

```json
{"source": "automation", "title": "Song A", "artist": "Artist", "album": "Album", "remaining_seconds": 112.2}
```

- **`source`** is `live` (a DJ is on air), `automation` or `silence`.
- **`remaining_seconds`** is `null` for live shows.
- **`now_playing` is `null`** if the station can't be asked. Stream status never fails
  because of that.
- **Where it comes from:** the station's own Liquidsoap, through two commands the
  template registers itself (`nowplaying`, `skip`). That's more stable than Liquidsoap's
  built-in command names, which change between versions.

**Control is a Unix socket, never TCP.** It lives at
`/run/disruptor-liquidsoap/station_<id>.sock`, mode `0600`, owned by `disruptor`, in a
`0700` directory, so only the service user can skip a track or query a station. The old
localhost TCP telnet interface had no authentication: any local user could have used it
to skip tracks, or queue requests that make the station play any file `disruptor` can read.

A rename or mount change takes effect on the next `restart` (the web UI's edit page
restarts an on-air station for you). A station's **short name can't be changed** after
creation: its music folder is named after it. Deleting a station stops its stream
first, then moves its files to `stations/.deleted/`. The delete is refused (503) if the
stream can't be stopped or the files can't be moved, and nothing is removed.

**Streams survive reboots.** `start` and `restart` record that the stream should be
running (`stations.stream_enabled`), and `stop` clears it. At boot,
`disruptor-streams.service` runs `disruptor-cli stream resume`, which starts every stream
that should be running and whose station and tenant are active. Verified by rebooting a
Debian 13 VM: the enabled station came back on air by itself, and a stopped one stayed off.

## Media library

| Call | Who | What |
|---|---|---|
| `POST /api/v1/stations/{id}/tracks` (multipart `file`) | tenant admin | add a track; it is on rotation immediately |
| `GET /api/v1/stations/{id}/tracks?q=&limit=&offset=` | any tenant user | list/search title, artist, album, filename |
| `GET /api/v1/stations/{id}/tracks/{track_id}` | any tenant user | one track |
| `DELETE /api/v1/stations/{id}/tracks/{track_id}` | tenant admin | remove the track; it is off rotation as soon as it is gone |

Uploaded files go into `$MEDIA_BASE_PATH/<tenant-slug>/stations/<short_name>/music/`, which
the station's Liquidsoap watches. No restart is needed in either direction.

- **What a file is comes from parsing it** (mutagen), not from its name or Content-Type.
  Allowed formats: `MEDIA_ALLOWED_FORMATS` (default `mp3,flac,aac,ogg,wav,m4a`).
  Anything else, empty files, and audio with no duration get **415**.
- **Title, artist, album, genre and duration** come from the file's own tags.
  Listeners see the same tags.
- **Duplicates** (the same audio bytes in the same station) get **409**, with the
  existing track id.
- **Size limit** is `MEDIA_MAX_UPLOAD_SIZE_MB` (default 100; nginx allows 500 MB
  bodies), enforced while streaming: **413**.
- **A full tenant ZFS quota** gets **507**, and nothing is left behind.
- **Atomic writes:** uploads stream into `<station>/.incoming/` on the same
  filesystem, then are renamed into `music/`, so Liquidsoap never sees a partial file.
- **Stored filenames come from the content hash** (`<sha256 prefix>.<format>`). The
  uploaded name is only kept as metadata, so names like `../../x` can't escape the
  directory. Files are `0640`. The API and Liquidsoap both run as `disruptor`, so a
  station can read its own files and other OS users can't.

## Going live (DJs)

A tenant admin gets the connection details from `GET .../stream` (`harbor`). In BUTT,
Mixxx or any Icecast-compatible encoder, enter:

- **Server:** `HARBOR_PUBLIC_HOST`; **Port:** the station's harbor port
- **Mount:** `/live`; **User:** `source`; **Password:** the station's harbor password

Each station has its own harbor password. It never appears in normal station responses.

## How it fits together

- **Template:** `/usr/share/disruptor/liquidsoap/station.liq` is one shared script,
  root-owned, so the API user cannot change the code Liquidsoap runs.
- **Per-station config:** `/opt/disruptor/liquidsoap/station_<id>.json` is written by
  the API, mode 0600, because it contains the Icecast source password and the harbor
  password.
  - Station names and descriptions are only ever **data** in this JSON, never code.
    Liquidsoap strings evaluate `#{...}`, so putting them into a script would let a
    station name run commands.
- **Permissions:** `/etc/polkit-1/rules.d/50-disruptor-liquidsoap.rules` lets the
  `disruptor` user start, stop and restart `disruptor-liquidsoap@<number>.service`,
  and nothing else.
- **Icecast:** passwords are generated by `install.sh` and written to both
  `/etc/icecast2/icecast.xml` and `/etc/disruptor/disruptor.conf`. They must match.
- **Ports:** Icecast is on `:8000`, and nginx serves it at `/stream/`, so
  `ICECAST_PUBLIC_URL=https://<host>/stream`. The API is on `127.0.0.1:8080`, behind nginx.
  Harbor ports (from `8001` up) must be reachable by DJs.

## Troubleshooting

```bash
systemctl status disruptor-liquidsoap@<id>
tail -f /disruptor-system/logs/liquidsoap/station_<id>.log   # "Switch to ..." lines show source changes
curl -s http://127.0.0.1:8000/status-json.xsl                # Icecast's view of mounts
```

- **Every API start/stop fails with "Interactive authentication required":** the polkit
  rule is missing, or `polkitd` isn't installed.
- **Liquidsoap can't connect to Icecast:** `ICECAST_SOURCE_PASSWORD` doesn't match
  `<source-password>` in `icecast.xml`.

## Verified on

Debian 13 packages: Liquidsoap 2.3.2, Icecast 2.4.4. Checked under systemd with this
unit and polkit rule:

- a listener receives the stream;
- a wrong DJ password gets 401;
- a live DJ takes over, and the station falls back to the music directory when they disconnect;
- polkit refuses any other unit or verb;
- `#{...}` in a station name stays literal text.

Limits: fixed MP3 128 kbps (Liquidsoap encoder parameters are compile-time).

**Upgrades:** the template and the per-station config change together, so every install
or upgrade ends by restarting `disruptor-streams.service`, which rewrites each enabled
station's config and restarts it. Without this, a running station kept the old template
and crash-looped on its next restart once the config format changed (found in the VM).
Listeners reconnect briefly during an upgrade.
