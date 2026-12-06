"""Launch MATLAB workers with a lifetime tied to the viewer on Linux."""

from __future__ import annotations

import ctypes
import os
import selectors
import signal
import subprocess
import sys
from contextlib import suppress


def start_worker(command: list[str]) -> subprocess.Popen[str]:
    """Start a worker with captured output and, on Linux, a watchdog pipe.

    Parameters
    ----------
    command : list of str
        Executable and arguments of the worker to launch.

    Returns
    -------
    subprocess.Popen
        Worker process, or its supervisor on Linux.
    """
    if sys.platform == "linux":
        return subprocess.Popen(
            [sys.executable, "-m", "effusive.worker_process", *command],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
    return subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=os.name == "posix",
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )


def force_stop_worker(worker: subprocess.Popen[str]) -> None:
    """Request forced shutdown without blocking the viewer.

    Parameters
    ----------
    worker : subprocess.Popen
        Handle returned by `start_worker`.
    """
    if worker.stdin is not None:
        worker.stdin.close()
    elif worker.poll() is None:
        with suppress(ProcessLookupError):
            if os.name == "posix":
                os.killpg(worker.pid, signal.SIGKILL)
            else:
                worker.kill()


def _supervise(command: list[str]) -> int:
    """Kill and reap the worker group when the worker or the viewer exits."""
    # Adopt orphaned grandchildren so we can wait for their exit too.
    pr_set_child_subreaper = 36
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(pr_set_child_subreaper, 1, 0, 0, 0) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))

    worker = subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(sys.stdin, selectors.EVENT_READ)
            exit_flags = os.WEXITED | os.WNOHANG | os.WNOWAIT
            while os.waitid(os.P_PID, worker.pid, exit_flags) is None:
                if selector.select(timeout=0.1):
                    break
    finally:
        # The unreaped leader still reserves this process-group ID.
        with suppress(ProcessLookupError):
            os.killpg(worker.pid, signal.SIGKILL)
        worker.wait()
        with suppress(ChildProcessError):
            while True:
                os.waitpid(-worker.pid, 0)
    return worker.returncode


if __name__ == "__main__":
    raise SystemExit(_supervise(sys.argv[1:]))
