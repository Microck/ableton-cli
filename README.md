# Ableton CLI

Control an open Ableton Live Set from your terminal. `ableton-cli` connects
directly to the Live Remote Script. It needs no MCP server, AI client, or account.

## Connect to Live

You need Ableton Live on macOS or Windows and Python 3.10 or newer for the CLI.
Live 10.1.13 and newer can load scripts from the User Library. Some commands
depend on APIs available only in newer versions of Live.

1. From this repository's checkout, install the CLI with [uv](https://docs.astral.sh/uv/):

   ```sh
   uv tool install .
   ableton-cli install-script
   ```

   If the installer can't pick a User Library, find its location in
   **Settings → Library** and pass its `Remote Scripts` directory with
   `--target`. Use `--list-targets` to see which libraries it found.
   To replace a different copy of the script, rerun with `--force`. The installer
   keeps a backup of the file it replaces.

2. Restart Live. In **Settings → Link, Tempo & MIDI**, select **AbletonMCP**
   in an unused **Control Surface** slot. Leave **Input** and **Output** set to
   **None**.

3. Check the connection:

   ```sh
   ableton-cli status
   ableton-cli session
   ```

The script listens on `127.0.0.1:9877`. Keep it on loopback: its TCP port has
no authentication. For a local tunnel, point the CLI at its local port with
`--port` or `ABLETON_PORT`. `--host` and `ABLETON_HOST` set the host. Flags
take precedence over environment variables.

## Control a Set

Commands use zero-based track and clip-slot indices. Try edits on a blank Set
first. Run `ableton-cli --help` for the command list and
`ableton-cli <command> --help` for its arguments.

```sh
ableton-cli tracks
ableton-cli tempo 124
ableton-cli new-track midi
ableton-cli new-clip --track 0 --clip 0 --length 4
ableton-cli notes --track 0 --clip 0
ableton-cli play
ableton-cli stop
```

## Call the Remote Script directly

`ableton-cli status` lists the commands the installed script supports.
`call` accepts those names and a JSON object. These are the Remote Script
command names, not MCP tool names.

```sh
ableton-cli call get_mixer_state
ableton-cli call get_track_info --params '{"track_index":0}'
printf '%s\n' '{"track_index":0,"clip_index":0}' |
  ableton-cli call get_clip_notes --params-file -
ableton-cli call set_track_name --params '{"track_index":0,"name":"Drums"}' --force
```

Raw writes require `--force`. It does not override the Remote Script's
[safety policy](docs/integration-safety.md). The policy blocks deletion by
default. If a write loses its connection before a reply comes back, inspect
your Set before retrying.

Successful commands print JSON to stdout. Use `ableton-cli --json <command>`
for compact output. Errors go to stderr. Exit codes: 0 for success, 1 for a
failed operation, and 2 for invalid arguments or JSON.

## Analyze audio or preview MIDI offline

```sh
uv tool install '.[analysis]'
ableton-cli analyze-audio mix.wav --bpm 124
ableton-cli preview-midi --length 4 --ops '{"transpose":12}' notes.json
```

`notes.json` is a JSON array of notes with `pitch`, `start_time`, and
`duration` fields. Use `-` to read the array from stdin. If you get notes from
Live, pass the response's `notes` array rather than the whole response.

On macOS, `record-audio --output take.wav` records the audio that Live is
already playing through a loopback input. It requires ffmpeg and a loopback
device such as BlackHole 2ch. Set Live's output to a Multi-Output Device that
includes the loopback input. The CLI won't overwrite an existing WAV file.
Use `analyze-audio` on the saved WAV, or `audio-levels` for a levels-only
report on a WAV in your temporary directory.

To uninstall the CLI, run `uv tool uninstall ableton-cli`. To remove the
bridge, deselect AbletonMCP in Live and remove the `AbletonMCP` folder from
your User Library's `Remote Scripts` directory.

## License

Forked from [Siddharth Ahuja's Ableton MCP](https://github.com/ahujasid/ableton-mcp).
The CLI does not send telemetry or collect training datasets. See the
[MIT license](LICENSE).
