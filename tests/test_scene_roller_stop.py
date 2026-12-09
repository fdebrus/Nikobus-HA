"""A software scene that opens several shutters: every one of them is stopped.

A scene writes a roller output directly. The module keeps such an
output on until it is written off: a set-output has no run time, unlike
a key's link. Reported from an installation (2026-12-09): roller
outputs left at 01 for three hours after a scene, on every shutter
faster than the scene's slowest.

The cover entity ended a run it had not started by marking the output
stopped in the shared state without sending anything, as is right for a
run started at the wall. The scene's own timed stop then took that mark
for a redirection and left the output alone.

The motion loop's half-second pace and the bus are not modelled: the
loop is run once at its limit, and the library's API is a mock.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.nikobus.coordinator import NikobusDataCoordinator
from custom_components.nikobus.cover import (
    STATE_OPENING,
    STATE_STOPPED,
    NikobusCoverEntity,
)
from custom_components.nikobus.scene import NikobusSceneEntity


def _coordinator() -> NikobusDataCoordinator:
    coord = NikobusDataCoordinator.__new__(NikobusDataCoordinator)
    coord._host_roller_writes = {}
    return coord


def test_a_roller_write_by_the_host_is_claimed_once_by_its_cover() -> None:
    coord = _coordinator()
    coord.note_host_roller_write("8cf5", 3)
    assert coord.take_host_roller_write("8CF5", 4) is False
    assert coord.take_host_roller_write("8CF5", 3) is True
    assert coord.take_host_roller_write("8CF5", 3) is False


def test_a_roller_write_nobody_claimed_in_time_is_forgotten() -> None:
    """A motor seen starting long after the write was started by something else."""
    coord = _coordinator()
    clock = {"now": 100.0}
    with patch("custom_components.nikobus.coordinator.time.monotonic", lambda: clock["now"]):
        coord.note_host_roller_write("8CF5", 3)
        clock["now"] += 60
        assert coord.take_host_roller_write("8CF5", 3) is False


def test_a_scene_says_which_roller_outputs_it_starts() -> None:
    coord = MagicMock()
    coord.get_module_type.side_effect = lambda module: "roller_module" if module == "8CF5" else "switch_module"
    coord.nikobus_module_states = {"8CF5": bytearray(6), "C7C1": bytearray(12)}
    coord.get_module_channel_count.return_value = 6
    coord.get_cover_operation_time.return_value = 0
    coord.async_event_handler = AsyncMock()
    coord.nikobus_command.set_output_state = AsyncMock()
    scene = NikobusSceneEntity(
        coord,
        {
            "id": "s1",
            "channels": [
                {"module_id": "8CF5", "channel": 1, "state": "open"},
                {"module_id": "8CF5", "channel": "3", "state": "close"},
                {"module_id": "8CF5", "channel": 4, "state": "stop"},
                {"module_id": "C7C1", "channel": 2, "state": "on"},
            ],
            "feedback_led": None,
        },
    )
    scene.hass = MagicMock()
    scene.name = "Scene"  # the stub of Home Assistant gives an entity no name
    asyncio.run(scene.async_activate())
    assert [call.args for call in coord.note_host_roller_write.call_args_list] == [("8CF5", 1), ("8CF5", 3)]


def _cover(started_by_host: bool) -> tuple[NikobusCoverEntity, Any]:
    coord = MagicMock()
    coord.api.stop_cover = AsyncMock()
    coord.get_cover_state.return_value = STATE_OPENING
    coord.take_host_roller_write.return_value = started_by_host
    # No margin: the stop frame goes out when the run ends, not a few seconds later.
    cover = NikobusCoverEntity(coord, "8CF5", 3, "Shutter 3", "Roller module", "05-001", 28.0, 28.0, 0.0)
    cover.hass = MagicMock()
    cover.hass.async_create_task = MagicMock(side_effect=lambda coro: coro.close())
    cover.async_write_ha_state = MagicMock()
    return cover, coord


def _run_to_the_end(cover: NikobusCoverEntity) -> None:
    """The module reports the output running, and the run reaches its limit."""
    cover._handle_coordinator_update()
    assert cover._state == STATE_OPENING
    cover._current_run_limit = 0.0
    asyncio.run(cover._motion_loop())
    assert cover._state == STATE_STOPPED


def test_a_shutter_started_by_a_scene_is_stopped_by_its_own_cover() -> None:
    cover, coord = _cover(started_by_host=True)
    _run_to_the_end(cover)
    coord.take_host_roller_write.assert_called_once_with("8CF5", 3)
    assert cover._movement_source == "ha"
    assert coord.api.stop_cover.await_args.args == ("8CF5", 3, "opening")


def test_a_shutter_started_at_the_wall_is_left_to_its_module() -> None:
    """As before: a key's link has its run time in the module."""
    cover, coord = _cover(started_by_host=False)
    _run_to_the_end(cover)
    assert cover._movement_source == "nikobus"
    coord.api.stop_cover.assert_not_awaited()
