"""Client for the Ableton Live Remote Script's TCP protocol."""

import json
import socket
import time
from dataclasses import dataclass
from typing import Any

MAX_REQUEST_BYTES = 16 * 1024 * 1024
MAX_RESPONSE_BYTES = 64 * 1024 * 1024


class AbletonCommandError(Exception):
    def __init__(self, message: str, error: dict | None = None):
        super().__init__(message)
        self.error = error or {}


def is_read_command(command: str) -> bool:
    return command.startswith("get_") or command in {
        "inspect_rack",
        "search_browser",
        "check_arrangement_sync",
    }


@dataclass
class AbletonConnection:
    host: str
    port: int
    sock: socket.socket | None = None

    def connect(self) -> bool:
        if self.sock is None:
            try:
                self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self.sock.settimeout(5.0)
                self.sock.connect((self.host, self.port))
            except OSError:
                self.disconnect()
                return False
        return True

    def disconnect(self) -> None:
        if self.sock is not None:
            sock, self.sock = self.sock, None
            sock.close()

    def send_command(self, command: str, params: dict | None = None) -> Any:
        request = json.dumps(
            {"type": command, "params": params or {}}, allow_nan=False
        ).encode("utf-8")
        if len(request) > MAX_REQUEST_BYTES:
            raise ValueError("The request exceeds the Remote Script's 16 MiB limit.")
        if not self.connect():
            raise ConnectionError(
                f"Can't connect to Live at {self.host}:{self.port}. "
                "Open Live and select AbletonMCP as a Control Surface."
            )
        assert self.sock is not None

        if command == "create_audio_clip":
            timeout = 65.0
        else:
            timeout = 10.0 if is_read_command(command) else 15.0

        try:
            self.sock.settimeout(timeout)
            self.sock.sendall(request)
            reply = self._receive_reply(self.sock, timeout)
            if isinstance(reply, dict):
                if reply.get("status") == "success" and "result" in reply:
                    return reply["result"]
                if reply.get("status") == "error" and isinstance(
                    reply.get("message"), str
                ):
                    error = reply.get("error")
                    raise AbletonCommandError(
                        reply["message"], error if isinstance(error, dict) else None
                    )
            raise ValueError("Unexpected reply format.")
        except (OSError, ValueError) as exc:
            self.disconnect()
            reason = (
                "Timed out waiting for Live."
                if isinstance(exc, TimeoutError)
                else f"Lost the Live reply: {exc}"
            )
            if not is_read_command(command):
                reason += " The outcome is unknown. Inspect your Set before retrying."
            raise ConnectionError(reason) from exc

    @staticmethod
    def _receive_reply(sock: socket.socket, timeout: float) -> Any:
        deadline = time.monotonic() + timeout
        received = bytearray()
        while (remaining := deadline - time.monotonic()) > 0:
            if received:
                sock.settimeout(remaining)
            chunk = sock.recv(65536)
            if not chunk:
                raise ConnectionError(
                    "Live closed the connection before sending a complete reply."
                )
            received.extend(chunk)
            if len(received) > MAX_RESPONSE_BYTES:
                raise ValueError("The reply exceeds 64 MiB.")
            try:
                text = received.decode("utf-8")
            except UnicodeDecodeError as error:
                if error.reason == "unexpected end of data" and error.end == len(
                    received
                ):
                    continue
                raise
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                continue
        raise TimeoutError
