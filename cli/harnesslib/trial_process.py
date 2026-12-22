"""Child processes of `harness trial` that never outlive it: an agent left running goes on spending.

Each child gets its own process group. A timeout, a Ctrl-C or a request to stop kills the whole group."""
from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import threading
from typing import Any, Iterator

STOPPING = threading.Event()
STOP_SIGNALS = [getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGQUIT") if hasattr(signal, name)]
_children: set[subprocess.Popen] = set()
_lock = threading.Lock()


def _kill(child: subprocess.Popen) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(child.pid, signal.SIGKILL)


def stop_all(*_: Any) -> None:
    """No new child, and none left. Also a signal handler: the lock may be held by the thread it interrupts,
    so the set is copied without it."""
    STOPPING.set()
    for child in list(_children):
        _kill(child)


def run(args: list[str] | str, cwd: str, timeout: float, **options: Any) -> tuple[int, str, str]:
    """(exit code, output, errors). Raises `subprocess.TimeoutExpired` once the group is dead."""
    child = subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8", errors="replace", start_new_session=True, **options)
    with _lock:
        _children.add(child)
    try:
        if STOPPING.is_set():                    # the stop came between the start and the line above
            _kill(child)
        out, err = child.communicate(timeout=timeout)
        return child.returncode, out, err
    finally:
        _kill(child)                             # what it left in the background too
        with _lock:
            _children.discard(child)
        child.communicate()


@contextlib.contextmanager
def stoppable() -> Iterator[None]:
    """While it lasts, Ctrl-C, a closed terminal and a request to stop end the children, and the caller ends in good order. Outside the
    main thread Python takes no signal handler: nothing is installed."""
    STOPPING.clear()
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    old = {number: signal.signal(number, stop_all) for number in STOP_SIGNALS}
    try:
        yield
    finally:
        for number, handler in old.items():
            signal.signal(number, handler)
