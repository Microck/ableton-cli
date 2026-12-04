import json
import os
import socket
import socketserver
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args, port=None, stdin=None):
    env = {**os.environ, "ABLETON_HOST": "127.0.0.1", "ABLETON_PORT": str(port or 1)}
    return subprocess.run(
        [sys.executable, "-m", "ableton_cli.cli", *args],
        cwd=ROOT,
        env=env,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
        check=False,
    )


@pytest.fixture
def bridge():
    commands = []

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.settimeout(3)
            data = bytearray()
            while chunk := self.request.recv(8192):
                data.extend(chunk)
                try:
                    command = json.loads(data)
                except ValueError:
                    continue
                commands.append(command)
                if command["type"] == "delete_clip":
                    response = {
                        "status": "error",
                        "message": "Safety policy refuses delete",
                        "error": {"code": "safety_refused"},
                    }
                else:
                    response = {
                        "status": "success",
                        "result": (
                            {"name": "Música", "capabilities": ["get_script_info"]}
                            if command["type"] == "get_script_info"
                            else command["params"]
                        ),
                    }
                self.request.sendall(
                    json.dumps(response, ensure_ascii=False).encode("utf-8")
                )
                return

    with socketserver.TCPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}
        )
        worker.start()
        try:
            yield server.server_address[1], commands
        finally:
            server.shutdown()
            worker.join()


def test_help_and_version_do_not_contact_live():
    help_result = run_cli("--help")
    assert help_result.returncode == 0
    assert "install-script" in help_result.stdout
    assert "call" in help_result.stdout
    version = run_cli("--version")
    assert version.returncode == 0
    assert version.stdout.startswith("ableton-cli ")


def test_status_and_tempo_use_the_wire_protocol(bridge):
    port, commands = bridge
    status = run_cli("--json", "status", port=port)
    assert status.returncode == 0, status.stderr
    assert len(status.stdout.splitlines()) == 1
    assert json.loads(status.stdout)["name"] == "Música"

    tempo = run_cli("tempo", "124.5", port=port)
    assert tempo.returncode == 0, tempo.stderr
    assert json.loads(tempo.stdout) == {"tempo": 124.5}
    assert commands == [
        {"type": "get_script_info", "params": {}},
        {"type": "set_tempo", "params": {"tempo": 124.5}},
    ]


def test_notes_and_json_stdin_keep_extended_fields(bridge):
    port, commands = bridge
    read = run_cli("notes", "--track", "2", "--clip", "5", port=port)
    assert read.returncode == 0, read.stderr
    assert json.loads(read.stdout) == {"track_index": 2, "clip_index": 5}

    note = {
        "pitch": 60,
        "start_time": 0,
        "duration": 0.5,
        "velocity": 92,
        "probability": 0.75,
    }
    inputs = {"track_index": 2, "clip_index": 5, "notes": [note]}
    add = run_cli(
        "add-notes",
        "--track",
        "2",
        "--clip",
        "5",
        "-",
        port=port,
        stdin=json.dumps([note]),
    )
    assert add.returncode == 0, add.stderr
    raw = run_cli(
        "call",
        "add_notes_to_clip",
        "--force",
        "--params-file",
        "-",
        port=port,
        stdin=json.dumps(inputs),
    )
    assert raw.returncode == 0, raw.stderr
    assert commands == [
        {"type": "get_clip_notes", "params": {"track_index": 2, "clip_index": 5}},
        {"type": "add_notes_to_clip", "params": inputs},
        {"type": "add_notes_to_clip", "params": inputs},
    ]


def test_invalid_input_and_unconfirmed_raw_writes_send_nothing(bridge):
    port, commands = bridge
    for args in [
        ("tempo", "nan"),
        ("call", "get_track_info", "--params", "[]"),
        ("call", "get_track_info", "--params", '{"track_index":NaN}'),
        ("call", "delete_clip"),
    ]:
        result = run_cli(*args, port=port)
        assert result.returncode == 2
        assert result.stderr and not result.stdout
    assert commands == []


def test_bridge_safety_error_is_a_failed_command(bridge):
    port, commands = bridge
    result = run_cli("call", "delete_clip", "--force", port=port)
    assert result.returncode == 1
    assert "safety_refused" in result.stderr
    assert "Safety policy refuses delete" in result.stderr
    assert not result.stdout
    assert len(commands) == 1


def test_unavailable_bridge_tells_user_how_to_connect():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        result = run_cli("status", port=sock.getsockname()[1])
    assert result.returncode == 1
    assert not result.stdout
    assert "Control Surface" in result.stderr


def test_install_preserves_an_existing_script_until_confirmed(tmp_path):
    target = tmp_path / "Remote Scripts"
    output = target / "AbletonMCP" / "__init__.py"
    output.parent.mkdir(parents=True)
    output.write_text("# custom script\n", encoding="utf-8")
    refused = run_cli("install-script", "--target", str(target))
    assert refused.returncode == 1
    assert "--force" in refused.stderr
    assert output.read_text(encoding="utf-8") == "# custom script\n"

    installed = run_cli("install-script", "--target", str(target), "--force")
    assert installed.returncode == 0, installed.stderr
    backup = Path(json.loads(installed.stdout)["backup"])
    assert backup.read_text(encoding="utf-8") == "# custom script\n"
    assert (
        output.read_bytes()
        == (ROOT / "AbletonMCP_Remote_Script" / "__init__.py").read_bytes()
    )


def test_midi_preview_works_offline():
    notes = [{"pitch": 60, "start_time": 0.0, "duration": 0.5, "velocity": 90}]
    result = run_cli(
        "preview-midi",
        "--length",
        "4",
        "--ops",
        '{"transpose":12}',
        "-",
        stdin=json.dumps(notes),
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["notes"][0]["pitch"] == 72
