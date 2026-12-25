"""Entities of a Modular Interface's inputs follow them to their address.

Library 0.57.13 stores the inputs of a 05-206 at the module's own
24-bit address (#601: a unit at ``5278`` whose inputs send from
``19527x``, stored at ``18527x`` until then). The store is built by the
library from that install's inventory record. The registries are mocks:
they do not model Home Assistant's own refusal of a duplicate unique id
or identifier, which the code avoids by looking first.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from nikobus_connect.discovery.discovery import NikobusDiscovery
from nikobus_connect.discovery.fileio import merge_discovered_buttons
from nikobus_connect.discovery.mapping import KEY_MAPPING
from nikobus_connect.discovery.protocol import convert_nikobus_address

from custom_components.nikobus import _rekey_moved_interface_inputs

ENTRY_ID = "entry-1"
INTERFACE_5278 = "2E6F8404000000370000007852190022000000845A1E"
INTERFACE_5278_NO_HIGH_BYTE = "2E6F8404000000370000007852000022000000845A1E"


async def _store(tmp_path: Any, frame: str) -> dict[str, Any]:
    coordinator = MagicMock()
    coordinator.dict_module_data = {}
    coordinator.discovery_running = False
    coordinator.discovery_module = False
    coordinator.discovery_module_address = None
    coordinator.inventory_query_type = None
    data: dict[str, Any] = {"nikobus_button": {}}
    discovery = NikobusDiscovery(
        coordinator,
        config_dir=str(tmp_path),
        create_task=lambda coro: coro.close(),
        button_data=data,
        on_button_save=None,
    )
    await discovery.parse_inventory_response(frame)
    discovery._synthesize_pc_logic_inputs()
    merge_discovered_buttons(data, discovery.discovered_devices, KEY_MAPPING, convert_nikobus_address)
    return data["nikobus_button"]


def _run(
    store: dict[str, Any],
    entities: dict[tuple[str, str], str],
    devices: dict[str, str],
) -> tuple[int, list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    ent_reg = MagicMock()
    ent_reg.async_get_entity_id = lambda domain, platform, unique_id: entities.get((domain, unique_id))
    dev_reg = MagicMock()

    def _device(identifier: tuple[str, str], config_entry_id: str) -> SimpleNamespace | None:
        device_id = devices.get(identifier[1]) if config_entry_id == ENTRY_ID else None
        return SimpleNamespace(id=device_id) if device_id else None

    dev_reg.async_get_device_by_identifier = _device
    with (
        patch("custom_components.nikobus.er.async_get", return_value=ent_reg),
        patch("custom_components.nikobus.dr.async_get", return_value=dev_reg),
    ):
        moved = _rekey_moved_interface_inputs(MagicMock(), SimpleNamespace(entry_id=ENTRY_ID), store)
    return (
        moved,
        sorted(c.args + tuple(sorted(c.kwargs.items())) for c in ent_reg.async_update_entity.call_args_list),
        [c.args + tuple(sorted(c.kwargs.items())) for c in dev_reg.async_update_device.call_args_list],
    )


@pytest.mark.asyncio
async def test_entities_and_device_of_a_moved_input_follow_it(tmp_path: Any) -> None:
    store = await _store(tmp_path, INTERFACE_5278)
    entities = {
        ("binary_sensor", "nikobus_button_2F9286"): "binary_sensor.gate_contact",
        ("button", "nikobus_push_button_6F9286"): "button.gate_contact_b",
        ("switch", "nikobus_input_switch_18527d"): "switch.gate_contact",
    }
    moved, entity_calls, device_calls = _run(store, entities, {"18527D": "dev-5"})
    assert moved == 4
    assert entity_calls == [
        ("binary_sensor.gate_contact", ("new_unique_id", "nikobus_button_2F92A6")),
        ("button.gate_contact_b", ("new_unique_id", "nikobus_push_button_6F92A6")),
        ("switch.gate_contact", ("new_unique_id", "nikobus_input_switch_19527d")),
    ]
    assert device_calls == [("dev-5", ("new_identifiers", {("nikobus", "19527D")}))]


@pytest.mark.asyncio
async def test_nothing_moves_for_inputs_that_stayed(tmp_path: Any) -> None:
    store = await _store(tmp_path, INTERFACE_5278_NO_HIGH_BYTE)
    entities = {("binary_sensor", "nikobus_button_2F9286"): "binary_sensor.gate_contact"}
    assert _run(store, entities, {"18527D": "dev-5"}) == (0, [], [])


@pytest.mark.asyncio
async def test_a_taken_new_id_is_left_alone(tmp_path: Any) -> None:
    store = await _store(tmp_path, INTERFACE_5278)
    entities = {
        ("binary_sensor", "nikobus_button_2F9286"): "binary_sensor.old",
        ("binary_sensor", "nikobus_button_2F92A6"): "binary_sensor.new",
    }
    assert _run(store, entities, {"18527D": "dev-old", "19527D": "dev-new"}) == (0, [], [])


@pytest.mark.asyncio
async def test_an_old_address_the_store_still_holds_is_never_touched(tmp_path: Any) -> None:
    store = await _store(tmp_path, INTERFACE_5278)
    store["0A0908"] = {
        "model": "05-056",
        "channels": 2,
        "operation_points": {"1A": {"bus_address": "2F9286"}},
    }
    store["18527D"] = {"model": "05-060", "channels": 2, "operation_points": {}}
    entities = {
        ("binary_sensor", "nikobus_button_2F9286"): "binary_sensor.other_key",
        ("switch", "nikobus_input_switch_18527d"): "switch.other",
    }
    assert _run(store, entities, {"18527D": "dev-other"}) == (0, [], [])
