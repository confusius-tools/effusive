"""Tests for the worker's check of a stop pressed before VSX starts."""

import uuid
from multiprocessing import shared_memory

from effusive import matlab_worker
from effusive.shared_memory import CMD_SIZE


def test_stop_requested_reads_the_vsexit_flag() -> None:
    """The flag the viewer sets on Stop is the one the worker reads."""
    name = f"effusive_test_cmd_{uuid.uuid4().hex[:8]}"
    segment = shared_memory.SharedMemory(name=name, create=True, size=CMD_SIZE)
    try:
        assert not matlab_worker.stop_requested(name)
        segment.buf[0] = 1
        assert matlab_worker.stop_requested(name)
    finally:
        segment.close()
        segment.unlink()


def test_stop_requested_without_a_segment() -> None:
    """A missing segment does not stop the worker."""
    assert not matlab_worker.stop_requested(f"effusive_missing_{uuid.uuid4().hex}")
