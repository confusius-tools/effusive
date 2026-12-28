"""Client for the remote control of a running Effusive.

Effusive listens on the local machine only. Each request is one line of JSON,
`{"command": ..., "params": {...}}`, answered by one line: `{"ok": true,
"result": ...}` or `{"ok": false, "error": "..."}`. A reply that worked may carry
`"warnings"`, the warnings the window showed meanwhile. This module needs only the
standard library, so another program can drive Effusive with it:

```python
from effusive.client import EffusiveClient

with EffusiveClient() as effusive:
    effusive.call("set", voltage_v=3.0)
    print(effusive.call("status"))
```

The same commands are available from a terminal as `effusive ctl`.
"""

from __future__ import annotations

import json
import socket
import sys
import warnings
from types import TracebackType
from typing import Any

DEFAULT_PORT = 18861
"""Port Effusive listens on unless the configuration says otherwise."""

EXIT_REFUSED = 1
"""Exit status of `effusive ctl` when Effusive answered and refused the command."""
EXIT_USAGE = 2
"""Exit status when the command line itself is wrong: nothing was sent."""
EXIT_UNREACHABLE = 3
"""Exit status when no Effusive answered: none runs, or it did not reply in time."""


class EffusiveError(RuntimeError):
    """Effusive refused a command; the message says why."""


class EffusiveClient:
    """Connection to the remote control of a running Effusive.

    Parameters
    ----------
    port : int, default: 18861
        Port Effusive listens on, `remote_control_port` in its configuration.
    timeout_s : float, default: 10.0
        Longest wait for a connection and for each reply [s]. A command that
        waits, such as `wait`, extends it by its own timeout.

    Raises
    ------
    OSError
        If no Effusive listens on the port.
    """

    def __init__(self, port: int = DEFAULT_PORT, timeout_s: float = 10.0) -> None:
        self._timeout_s = timeout_s
        self._socket = socket.create_connection(("127.0.0.1", port), timeout=timeout_s)
        self._reader = self._socket.makefile("rb")

    def __enter__(self) -> EffusiveClient:
        """Return the client, for use in a `with` block."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the connection when the `with` block ends."""
        self.close()

    def close(self) -> None:
        """Close the connection."""
        self._reader.close()
        self._socket.close()

    def call(self, command: str, **params: Any) -> Any:
        """Send one command and return its result.

        Parameters
        ----------
        command : str
            Name of the command, such as `status`, `set` or `run`.
        **params
            Parameters of the command.

        Returns
        -------
        Any
            The result Effusive returned, usually a dictionary.

        Raises
        ------
        EffusiveError
            If Effusive refused the command.

        Warns
        -----
        UserWarning
            For each warning the Effusive window showed while the command ran.
        ConnectionError
            If Effusive closed the connection without answering.
        """
        # A command that waits answers only when its own timeout has passed.
        wait_s = params.get("timeout_s", 0)
        extra_s = float(wait_s) if isinstance(wait_s, (int, float)) else 0.0
        self._socket.settimeout(self._timeout_s + extra_s)
        request = json.dumps({"command": command, "params": params})
        self._socket.sendall(request.encode() + b"\n")
        line = self._reader.readline()
        if not line:
            raise ConnectionError("Effusive closed the connection without answering.")
        reply = json.loads(line)
        if not reply.get("ok"):
            raise EffusiveError(reply.get("error", "Effusive refused the command."))
        for warning in reply.get("warnings", []):
            warnings.warn(warning, stacklevel=2)
        return reply.get("result")


def _parse_value(text: str) -> Any:
    """Read a command-line value as JSON, or as plain text when it is not JSON.

    Parameters
    ----------
    text : str
        Value typed after `name=`.

    Returns
    -------
    Any
        `3.5` gives a number and `true` a boolean; `sub-01` stays text.
    """
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def main(arguments: list[str]) -> int:
    """Run one command from the terminal and print its result as JSON.

    Parameters
    ----------
    arguments : list of str
        The command, then its parameters as `name=value`. A leading
        `--port=N` selects another port.

    Returns
    -------
    int
        Exit status: 0 when Effusive accepted the command, `EXIT_REFUSED` when it
        refused it, `EXIT_USAGE` when the command line is wrong, and
        `EXIT_UNREACHABLE` when no Effusive answered. A program can retry or start
        Effusive on the last one, and must change its request on the first two.
    """
    port = DEFAULT_PORT
    if arguments and arguments[0].startswith("--port="):
        port = int(arguments[0].removeprefix("--port="))
        arguments = arguments[1:]
    if not arguments or any("=" not in argument for argument in arguments[1:]):
        print(
            "usage: effusive ctl [--port=N] <command> [name=value ...]\n"
            "Try `effusive ctl --help` for the commands.",
            file=sys.stderr,
        )
        return EXIT_USAGE
    params = {
        name: _parse_value(value)
        for name, value in (argument.split("=", 1) for argument in arguments[1:])
    }
    try:
        with EffusiveClient(port) as client:
            result = client.call(arguments[0], **params)
    except EffusiveError as exc:
        print(f"Effusive refused: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    except OSError as exc:
        print(f"No Effusive answered on port {port}: {exc}", file=sys.stderr)
        return EXIT_UNREACHABLE
    print(json.dumps(result, indent=2))
    return 0
