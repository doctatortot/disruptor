# Disruptor station template (Liquidsoap 2.3+)
#
# One static script shared by every station. All station-specific data is
# read from the JSON file named by $DISRUPTOR_STATION_CONFIG, written by the
# API (app/services/stream_service.py). Nothing station-specific is ever
# generated as Liquidsoap code: Liquidsoap strings interpolate "#{...}", so
# templating names/descriptions into a script would let a station name run
# code as the disruptor user.
#
# Signal chain:  live DJ (harbor)  ->  music dir (randomized)  ->  silence
#                                  -> Icecast mount (MP3 128 kbps)

cfg_path = environment.get("DISRUPTOR_STATION_CONFIG")
if cfg_path == "" then
  log.critical("DISRUPTOR_STATION_CONFIG is not set")
  exit(1)
end

let json.parse (cfg :
  {
    station_id: int,
    name: string,
    description: string,
    mount: string,
    music_dir: string,
    control_socket: string,
    icecast: {host: string, port: int, password: string},
    harbor: {port: int, mount: string, password: string}
  }
) = file.contents(cfg_path)

log.important("Disruptor station #{cfg.station_id} starting, mount #{cfg.mount}")

# Logs go to stdout; systemd appends them to the per-station log file.
settings.log.stdout := true
settings.log.file := false

# Control interface for the API (now playing, skip): a Unix socket that only
# the disruptor user can open. Never TCP telnet, which any local user could
# reach (skip, or push requests that make the station play arbitrary files).
settings.server.telnet := false
settings.server.socket := true
settings.server.socket.path := cfg.control_socket
settings.server.socket.permissions := 0o600

# Live DJ input. Source clients connect to <host>:<harbor.port><harbor.mount>
# with user "source" and the station's own harbor password.
live =
  input.harbor(
    cfg.harbor.mount,
    port=cfg.harbor.port,
    user="source",
    password=cfg.harbor.password
  )

# Automation: everything in the station's music directory, shuffled,
# picking up files as they are added or removed.
music = playlist(cfg.music_dir, mode="randomize", reload_mode="watch")

# Live wins as soon as a DJ connects; silence keeps the mount up when the
# music directory is empty, so listeners are never dropped.
radio =
  fallback(
    id="radio",
    track_sensitive=false,
    [live, music, blank(id="silence")]
  )

# Now playing: remember the last metadata that went on air.
last_meta = ref([])
last_change = ref(time())
radio =
  source.on_metadata(
    radio,
    fun (m) ->
      begin
        last_meta := m
        last_change := time()
      end
  )

def on_air_source() =
  if live.is_ready() then
    "live"
  elsif music.is_ready() then
    "automation"
  else
    "silence"
  end
end

# `nowplaying` -> one line of JSON for the API.
server.register(
  "nowplaying",
  description="Current track as JSON",
  fun (_) ->
    begin
      m = last_meta()
      src = on_air_source()
      # Live input has no end: remaining() is infinite, which JSON can't
      # represent. Report -1 for anything that isn't a finite, sane number
      # (r == r is false for NaN).
      r = radio.remaining()
      rem = if r == r and r >= 0. and r < 1000000000. then r else -1. end
      json.stringify(
        compact=true,
        {
          source=src,
          title=if src == "silence" then "" else m["title"] end,
          artist=if src == "silence" then "" else m["artist"] end,
          album=if src == "silence" then "" else m["album"] end,
          filename=if src == "automation" then path.basename(m["filename"]) else "" end,
          remaining=rem,
          elapsed=time() - last_change()
        }
      )
    end
)

# `skip` -> end the current automation track. Live DJs aren't skippable.
server.register(
  "skip",
  description="Skip the current automation track",
  fun (_) ->
    begin
      if live.is_ready() then
        "live"
      elsif music.is_ready() then
        music.skip()
        "skipped"
      else
        "nothing"
      end
    end
)

output.icecast(
  %mp3(bitrate = 128),
  id="icecast",
  host=cfg.icecast.host,
  port=cfg.icecast.port,
  password=cfg.icecast.password,
  mount=cfg.mount,
  name=cfg.name,
  description=cfg.description,
  radio
)
