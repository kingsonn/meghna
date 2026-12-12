"""A reloaded page takes the shop's voice slot over instead of being refused for it.

A phone reloads before the page it replaced has let go of its socket. Refusing the new socket left
the counter deaf until the stale one timed out, so the newest socket for a session replaces the
older one; MAX_PER_SHOP only guards against genuinely different devices, and a replaced pipeline
must not release the slot its session now hands to the newer socket.
"""

from app.voice.serializer import Connections


def test_a_reload_takes_the_slot_over_and_is_told_what_it_replaced():
    connections = Connections()
    first = object()
    second = object()
    assert connections.acquire(7, "session-a", first) == (True, None)
    assert connections.acquire(7, "session-a", second) == (True, first)
    assert connections.count(7) == 1


def test_the_replaced_pipeline_releases_nothing():
    connections = Connections()
    first = object()
    second = object()
    connections.acquire(7, "session-a", first)
    connections.acquire(7, "session-a", second)
    connections.release(7, "session-a", first)
    assert connections.count(7) == 1
    connections.release(7, "session-a", second)
    assert connections.count(7) == 0


def test_a_second_device_is_counted_and_the_runaway_guard_still_refuses():
    connections = Connections()
    for index in range(Connections.MAX_PER_SHOP):
        assert connections.acquire(7, f"session-{index}", object())[0] is True
    assert connections.acquire(7, "one-too-many", object()) == (False, None)
    assert connections.count(7) == Connections.MAX_PER_SHOP


def test_the_same_session_on_another_shop_is_its_own_slot():
    connections = Connections()
    assert connections.acquire(7, "session-a", object())[0] is True
    assert connections.acquire(8, "session-a", object())[0] is True
    assert connections.count(7) == 1
    assert connections.count(8) == 1
