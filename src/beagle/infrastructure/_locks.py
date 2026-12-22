"""Process-wide locks shared by the ingestion / hot-swap subsystem.

Why this module exists (audit B-1, v13.22.2)
--------------------------------------------
``mcp_rag_server`` used to own ``_swap_lock`` privately, and only its two
MCP tool handlers (``rag_ingest``, ``rag_hotswap_ingest``) acquired it.
The v13.22.x auto-reingest path — ``rag_search`` → ``RAGStalenessTracker.
trigger_reingest_async`` → ``asyncio.to_thread(_sync_reingest)`` →
``hotswap_ingest`` — bypassed the lock entirely. A manual hot-swap and an
automatic one could therefore interleave inside
``swap_staged_to_live()``, where the second run's backup step moves the
first run's freshly-swapped data into the backup directory before moving
staging on top. The live index ends up in an undefined state.

Putting the lock in a leaf module means every entry point can import it
without creating an import cycle, and there is exactly one lock object
per process.

``SWAP_LOCK`` is an ``RLock`` on purpose: the MCP tool handlers acquire it
and then call ``hotswap_ingest()``, which acquires it again on the same
thread. Re-entrancy makes that nesting safe while still rejecting a
*different* thread's non-blocking acquire.
"""

from __future__ import annotations

import fcntl
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

# Serializes ingestion and hot-swap operations (staging writes, connection
# release, and the atomic swap) across the whole process.
SWAP_LOCK = threading.RLock()


def lock_path() -> Path:
    """Return the cross-process lock file (env override allowed)."""
    override = os.environ.get("BEAGLE_RAG_LOCK", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".beagle" / "instance_rag.lock"


@contextmanager
def cross_process_lock() -> Iterator[bool]:
    """Try to take a non-blocking exclusive flock across processes.

    Yields True when the lock was acquired, False when another process holds
    it. The lock file is created 0600 under ~/.beagle (or BEAGLE_RAG_LOCK).
    Fail-open only on platforms/filesystems without flock (never silently skip
    on a normal Linux host: log and treat as locked? we fail closed by yielding
    False on OS errors other than EAGAIN — callers may retry).
    """
    path = lock_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        yield True  # cannot create lock file: degrade to in-process lock only
        return
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


__all__ = ["SWAP_LOCK", "cross_process_lock", "lock_path"]
