"""Terminal commands for inspecting and editing a Live Set."""

import argparse
import json
import math
import os
import re
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

from .connection import (
    MAX_REQUEST_BYTES,
    AbletonCommandError,
    AbletonConnection,
    is_read_command,
)
from .remote_script_install import (
    discover_user_library_remote_script_dirs,
    install_remote_script,
)


def finite_number(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("expected a finite number")
    return number


def nonnegative_index(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("use a zero-based index (0 or higher)")
    return number


def port_number(value: str) -> int:
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 1 and 65535")
    return port


def json_input(text, path: Path | None, expected: type, label: str):
    if path == Path("-"):
        text = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
    elif path is not None:
        with path.expanduser().open("rb") as stream:
            text = stream.read(MAX_REQUEST_BYTES + 1)
    if len(text) > MAX_REQUEST_BYTES:
        raise ValueError(f"{label} exceeds 16 MiB.")
    try:
        value = json.loads(
            text, parse_float=finite_number, parse_constant=finite_number
        )
    except (ValueError, RecursionError) as error:
        raise ValueError(f"Invalid JSON for {label}: {error}") from error
    if not isinstance(value, expected):
        kind = "object" if expected is dict else "array"
        raise TypeError(f"{label} must be a JSON {kind}.")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ableton-cli",
        description="Inspect and edit your open Ableton Live Set.",
        epilog="Start with 'ableton-cli install-script', then run 'ableton-cli status'.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('ableton-cli')}"
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("ABLETON_HOST", "127.0.0.1"),
        help="Live host (default: ABLETON_HOST or 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=port_number,
        default=os.environ.get("ABLETON_PORT", "9877"),
        help="Live port (default: ABLETON_PORT or 9877)",
    )
    parser.add_argument("--json", action="store_true", help="Print compact JSON")
    commands = parser.add_subparsers(dest="action", title="commands")

    def add(name, help_text, live_command=None, params=()):
        sub = commands.add_parser(
            name, help=help_text, description=help_text, allow_abbrev=False
        )
        sub.set_defaults(live_command=live_command, param_names=params)
        return sub

    install = add(
        "install-script",
        "Install the AbletonMCP Control Surface in Live's User Library",
    )
    target = install.add_mutually_exclusive_group()
    target.add_argument(
        "--target",
        type=Path,
        help="Path to the User Library's Remote Scripts directory",
    )
    target.add_argument(
        "--list-targets",
        action="store_true",
        help="Find candidate directories without writing",
    )
    install.add_argument(
        "--force",
        action="store_true",
        help="Back up and replace a different installed script",
    )

    add(
        "status",
        "Show the connected Remote Script version and commands",
        "get_script_info",
    )
    add("session", "Show the current Set", "get_session_info")
    add(
        "tracks",
        "List tracks, return tracks, and the main track",
        "get_tracks_overview",
    )
    track = add(
        "track",
        "Show a track, its devices, and Session View clips",
        "get_track_info",
        ("track_index",),
    )
    track.add_argument(
        "--track", dest="track_index", type=nonnegative_index, required=True
    )
    tempo = add("tempo", "Set the tempo in beats per minute", "set_tempo", ("tempo",))
    tempo.add_argument("tempo", type=finite_number, metavar="BPM")
    add("play", "Start playback", "start_playback")
    add("stop", "Stop playback", "stop_playback")

    new_track = add("new-track", "Create a MIDI or audio track", params=("index",))
    new_track.add_argument("kind", choices=("midi", "audio"))
    new_track.add_argument(
        "--index",
        type=nonnegative_index,
        default=-1,
        help="Insert at this index (default: append)",
    )

    for name, help_text, command, params in [
        ("new-clip", "Create a Session View MIDI clip", "create_clip", ("length",)),
        ("notes", "Read notes in a Session View MIDI clip", "get_clip_notes", ()),
        ("add-notes", "Add notes to a Session View MIDI clip", "add_notes_to_clip", ()),
    ]:
        sub = add(name, help_text, command, ("track_index", "clip_index", *params))
        sub.add_argument(
            "--track", dest="track_index", type=nonnegative_index, required=True
        )
        sub.add_argument(
            "--clip", dest="clip_index", type=nonnegative_index, required=True
        )
        if name == "new-clip":
            sub.add_argument(
                "--length",
                type=finite_number,
                default=4.0,
                help="Length in beats (default: 4)",
            )
        if name == "add-notes":
            sub.add_argument(
                "notes_file",
                metavar="FILE",
                type=Path,
                help="JSON array of notes, or - for stdin",
            )

    call = add("call", "Run a Remote Script command listed by status")
    call.add_argument(
        "command",
        metavar="COMMAND",
        help="Remote Script command name, such as get_mixer_state",
    )
    inputs = call.add_mutually_exclusive_group()
    inputs.add_argument("--params", default="{}", help="JSON object (default: {})")
    inputs.add_argument(
        "--params-file",
        type=Path,
        metavar="FILE",
        help="Read params from a file, or - for stdin",
    )
    call.add_argument(
        "--force",
        action="store_true",
        help="Allow raw writes subject to Live's safety policy",
    )

    preview = add("preview-midi", "Preview a MIDI transform without editing Live")
    preview.add_argument(
        "notes_file",
        type=Path,
        metavar="FILE",
        help="JSON array of notes, or - for stdin",
    )
    preview.add_argument(
        "--ops", default="{}", help="JSON object with MIDI transform options"
    )
    preview.add_argument(
        "--length", type=finite_number, required=True, help="Clip length in beats"
    )

    analyze = add(
        "analyze-audio",
        "Analyze loudness, spectrum, rhythm, and tonality in an audio file",
    )
    analyze.add_argument("path", type=Path, metavar="FILE")
    analyze.add_argument("--start", type=finite_number, help="Start time in seconds")
    analyze.add_argument("--end", type=finite_number, help="End time in seconds")
    analyze.add_argument(
        "--bpm", type=finite_number, help="Supply a tempo instead of estimating it"
    )

    levels = add(
        "audio-levels",
        "Measure levels and stereo balance in a WAV in your temporary directory",
    )
    levels.add_argument("path", type=Path, metavar="FILE")

    record = add("record-audio", "Record a loopback input to WAV on macOS")
    record.add_argument(
        "--output", "-o", type=Path, required=True, help="Path to a new WAV file"
    )
    record.add_argument(
        "--seconds",
        type=finite_number,
        default=4.0,
        help="Recording length (default: 4, max: 30)",
    )
    record.add_argument(
        "--device", help="Exact audio input name (default: BlackHole 2ch)"
    )

    return parser


def run_live(args: argparse.Namespace):
    command = args.live_command
    params = {name: getattr(args, name) for name in args.param_names}
    if args.action == "call":
        command = args.command
        if not re.fullmatch(r"[a-z][a-z0-9_]*", command):
            raise ValueError(
                "Use a Remote Script command name from 'ableton-cli status'."
            )
        if not is_read_command(command) and not args.force:
            raise ValueError(
                "Raw writes require --force. Check the command and its target first."
            )
        params = json_input(args.params, args.params_file, dict, "params")
    elif args.action == "new-track":
        command = f"create_{args.kind}_track"
    elif args.action == "add-notes":
        params["notes"] = json_input(None, args.notes_file, list, "notes")

    connection = AbletonConnection(args.host, args.port)
    try:
        return connection.send_command(command, params)
    finally:
        connection.disconnect()


def run_local(args: argparse.Namespace):
    if args.action == "install-script":
        if args.target is not None:
            return install_remote_script(args.target, force=args.force)
        targets = discover_user_library_remote_script_dirs()
        if args.list_targets:
            return [str(target) for target in targets]
        if not targets:
            raise RuntimeError(
                "No Live User Library found. Pass its Remote Scripts directory with --target."
            )
        if len(targets) > 1:
            raise RuntimeError(
                "Found more than one User Library. Run install-script --list-targets and pick one with --target."
            )
        return install_remote_script(targets[0], force=args.force)
    if args.action == "preview-midi":
        from .midi_preview import describe_ops, transform_notes

        notes = json_input(None, args.notes_file, list, "notes")
        ops = json_input(args.ops, None, dict, "ops")
        return {
            "preview_only": True,
            "notes": transform_notes(notes, ops, args.length),
            "description": describe_ops(ops),
        }
    if args.action == "analyze-audio":
        try:
            from .ears import analyze
        except ImportError as error:
            raise RuntimeError(
                "Install ableton-cli with the [analysis] extra to analyze audio."
            ) from error
        return analyze(
            args.path.expanduser(), start_s=args.start, end_s=args.end, bpm=args.bpm
        )

    from . import audio

    if args.action == "audio-levels":
        return audio.analyze(str(args.path.expanduser()))
    output = audio.record(
        args.seconds,
        args.device or audio.DEFAULT_DEVICE,
        str(args.output.expanduser().absolute()),
    )
    return {"path": output, "seconds": args.seconds}


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.action is None:
        parser.print_help()
        return 0
    try:
        if args.live_command is not None or args.action in ("call", "new-track"):
            result = run_live(args)
        else:
            result = run_local(args)
    except AbletonCommandError as error:
        code = error.error.get("code")
        prefix = f"{code}: " if code else ""
        print(f"ableton-cli: {prefix}{error}", file=sys.stderr)
        if details := error.error.get("details"):
            print(json.dumps(details), file=sys.stderr)
        return 1
    except (TypeError, ValueError) as error:
        print(f"ableton-cli: {error}", file=sys.stderr)
        return 2
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"ableton-cli: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(
            "ableton-cli: Interrupted. Inspect your Set before repeating a write.",
            file=sys.stderr,
        )
        return 130

    print(
        json.dumps(
            result,
            indent=None if args.json else 2,
            separators=(",", ":") if args.json else None,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
