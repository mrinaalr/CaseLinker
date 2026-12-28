"""Run one function over many items in several processes, for the graph build."""

from __future__ import annotations

import multiprocessing
import os
import signal
import threading
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from typing import Any, Callable, Iterable, Iterator, Optional, Tuple

# Items handed out per process. Enough that one slow case does not leave the others idle.
_AHEAD = 8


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
) -> Iterator[Any]:
    """Yield ``function(item)`` for every item, in the order of ``items``.

    Each process runs ``setup`` once. Processes are spawned, not forked, so none
    inherits a database connection. Only a few items per process are handed out
    ahead of the caller, so results do not pile up in memory. A process that
    dies raises ``BrokenProcessPool``. Closing the iterator early drops the
    items that have not started.
    """
    pool = ProcessPoolExecutor(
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
    finally:
        pool.shutdown(cancel_futures=True)
