"""Run one function over many items in several processes. The ingest and the graph build use it."""

from __future__ import annotations

import multiprocessing
import os
import signal
import threading
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from typing import Any, Callable, Dict, Iterable, Iterator, Optional, Tuple

# Items handed out per process. Enough that one slow case does not leave the others idle.
_AHEAD = 8

# Processes left running for the next call, by worker count and setup.
_kept: Dict[Tuple[Any, ...], ProcessPoolExecutor] = {}


def default_workers(gigabytes: float = 1.0) -> int:
    """How many processes suit this machine: its cores less one, or as many as fit in half
    of its memory when each needs ``gigabytes``."""
    cores = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
    fit = cores
    if hasattr(os, "sysconf"):
        memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
        fit = int(memory / 2 / gigabytes)
    return max(1, min(cores - 1, fit))


def ingest_workers() -> int:
    """``INGEST_WORKERS`` when it is set, else ``default_workers()``."""
    return int(os.environ.get("INGEST_WORKERS") or 0) or default_workers()


def _follow_parent() -> None:
    """Leave when the main process is gone, even if it was killed."""
    multiprocessing.parent_process().join()
    os._exit(1)


def _start_worker(setup: Optional[Callable[..., None]], args: Tuple[Any, ...]) -> None:
    # Ctrl-C reaches every process. The main one stops the run; a worker finishes its item.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    threading.Thread(target=_follow_parent, daemon=True).start()
    if setup is not None:
        setup(*args)


def map_in_order(
    function: Callable[[Any], Any],
    items: Iterable[Any],
    workers: int,
    *,
    setup: Optional[Callable[..., None]] = None,
    setup_args: Tuple[Any, ...] = (),
    keep: bool = False,
) -> Iterator[Any]:
    """Yield ``function(item)`` for every item, in the order of ``items``.

    Each process runs ``setup`` once. Processes are spawned, not forked, so none
    inherits a database connection. Only a few items per process are handed out
    ahead of the caller, so results do not pile up in memory. A process that
    dies raises ``BrokenProcessPool``. Closing the iterator early drops the
    items that have not started. With ``keep``, the processes stay for the next
    call with the same setup, unless this one was stopped or failed.
    """
    kind = (workers, setup, setup_args) if keep else None
    pool = _kept.pop(kind, None) or ProcessPoolExecutor(
        workers,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=_start_worker,
        initargs=(setup, setup_args),
    )
    try:
        waiting = deque()
        for item in items:
            waiting.append(pool.submit(function, item))
            if len(waiting) >= workers * _AHEAD:
                yield waiting.popleft().result()
        while waiting:
            yield waiting.popleft().result()
        if keep:
            _kept[kind] = pool
    finally:
        if _kept.get(kind) is not pool:
            pool.shutdown(cancel_futures=True)
