"""Cross-process coordination for a persistent workstation simulator directory."""
import sqlite3
from contextlib import closing, contextmanager


@contextmanager
def desktop_lock(path, timeout):
    # Both POSIX and Windows release SQLite's OS lock when its owner exits.
    # No timestamp or stored PID is used to evict another desktop process.
    with closing(sqlite3.connect(path, timeout=timeout)) as owner:
        owner.execute("BEGIN EXCLUSIVE")
        yield
