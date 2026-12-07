"""An LED key on a plate that has no feedback LEDs.

An output is switched through its LED key so that the Feedback Module
keeps the LEDs in step, on every plate whose key drives the output. A
key no LED can follow is one on a plate without LEDs, on an output no
plate with LEDs drives.

A plate's entry here is the one the library writes for an inventoried
device, so its type is the store's own; which types have LEDs is the
library's ``plate_has_feedback_leds``.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from nikobus_connect.discovery.fileio import merge_discovered_buttons
from nikobus_connect.discovery.mapping import DEVICE_TYPES, KEY_MAPPING
from nikobus_connect.discovery.protocol import convert_nikobus_address

from custom_components.nikobus.config_flow import NikobusOptionsFlow
from custom_components.nikobus.const import DOMAIN, ISSUE_LED_KEYS_WITHOUT_LEDS
from custom_components.nikobus.coordinator import NikobusDataCoordinator
from custom_components.nikobus.repairs import (
    LedKeysWithoutLedsRepairFlow,
    async_create_fix_flow,
)

#: A two-key plate without LEDs (05-060) and one with (05-061), and the frame of key 1A of each.
PLAIN, WITH_LEDS = "1C4AA0", "1C4AA2"


def _plates() -> tuple[dict[str, Any], str, str]:
    buttons: dict[str, Any] = {"nikobus_button": {}}
    discovered = {
        address: {
            "category": "Button",
            "device_type": device_type,
            "model": DEVICE_TYPES[device_type]["Model"],
            "channels": DEVICE_TYPES[device_type]["Channels"],
            "description": DEVICE_TYPES[device_type]["Name"],
        }
        for address, device_type in ((PLAIN, "04"), (WITH_LEDS, "05"))
    }
    merge_discovered_buttons(buttons, discovered, KEY_MAPPING, convert_nikobus_address)
    plates = buttons["nikobus_button"]
    return (
        buttons,
        plates[PLAIN]["operation_points"]["1A"]["bus_address"],
        plates[WITH_LEDS]["operation_points"]["1A"]["bus_address"],
    )


def _coordinator(channels: list[dict[str, Any]]) -> tuple[NikobusDataCoordinator, str, str]:
    buttons, plain_key, led_key = _plates()
    coord = NikobusDataCoordinator.__new__(NikobusDataCoordinator)
    coord.hass = MagicMock()
    coord.config_entry = MagicMock(entry_id="entry")
    coord.dict_button_data = buttons
    coord.module_storage = MagicMock()
    coord.module_storage.data = {"nikobus_module": {"C7C1": {"module_type": "switch_module", "channels": channels}}}
    coord.dict_module_data = {"switch_module": coord.module_storage.data["nikobus_module"]}
    coord.async_on_module_save = AsyncMock()
    coord._controlled_by_index = None
    return coord, plain_key, led_key


def _link(coord: NikobusDataCoordinator, plate: str, channel: int) -> None:
    """Key 1A of a plate drives a channel of C7C1, as a link read from the module files it."""
    point = coord.dict_button_data["nikobus_button"][plate]["operation_points"]["1A"]
    point.setdefault("linked_modules", []).append(
        {"module_address": "C7C1", "outputs": [{"channel": channel, "mode": "M05 (Impulse)"}]}
    )
    coord._controlled_by_index = None


def test_a_key_on_a_plate_without_leds_is_found_and_one_on_a_plate_with_leds_is_not() -> None:
    coord, plain_key, led_key = _coordinator([{}, {}])
    channels = coord.module_storage.data["nikobus_module"]["C7C1"]["channels"]
    channels[0].update(led_on=plain_key.lower(), led_off=plain_key)
    channels[1].update(led_on=led_key)
    _link(coord, PLAIN, 1)
    _link(coord, WITH_LEDS, 2)
    assert coord.led_key_without_led(plain_key, "C7C1", 1) == PLAIN
    assert coord.led_key_without_led(led_key, "C7C1", 2) is None
    assert coord.led_key_without_led("FFFFFF", "C7C1", 1) is None
    assert coord.led_keys_without_leds() == [("C7C1", 1, plain_key, PLAIN)]


def test_a_key_without_leds_is_left_alone_when_a_plate_with_leds_drives_the_same_output() -> None:
    """The press keeps that other plate's LED in step, which a set-output would not."""
    coord, plain_key, _ = _coordinator([{}])
    coord.module_storage.data["nikobus_module"]["C7C1"]["channels"][0]["led_on"] = plain_key
    _link(coord, PLAIN, 1)
    assert coord.led_keys_without_leds() == [("C7C1", 1, plain_key, PLAIN)]
    _link(coord, WITH_LEDS, 1)
    assert coord.led_keys_without_leds() == []


def test_the_repair_names_the_channels_and_goes_when_none_is_left() -> None:
    coord, plain_key, _ = _coordinator([{}])
    coord.module_storage.data["nikobus_module"]["C7C1"]["channels"][0]["led_on"] = plain_key
    with patch("custom_components.nikobus.coordinator.ir") as issues:
        coord._refresh_led_key_issue()
        created = issues.async_create_issue.call_args
        assert created.args[1:] == (DOMAIN, f"{ISSUE_LED_KEYS_WITHOUT_LEDS}_entry")
        assert created.kwargs["is_fixable"] is True
        assert created.kwargs["translation_placeholders"] == {
            "count": "1",
            "channels": f"- C7C1 channel 1: key {plain_key}, on plate {PLAIN}",
        }
        coord.module_storage.data["nikobus_module"]["C7C1"]["channels"][0].clear()
        coord._refresh_led_key_issue()
        issues.async_delete_issue.assert_called_once_with(coord.hass, DOMAIN, f"{ISSUE_LED_KEYS_WITHOUT_LEDS}_entry")


def test_the_fix_removes_those_keys_and_leaves_the_others() -> None:
    coord, plain_key, led_key = _coordinator([{}, {}])
    channels = coord.module_storage.data["nikobus_module"]["C7C1"]["channels"]
    channels[0].update(led_on=plain_key, led_off=plain_key)
    channels[1].update(led_on=led_key)
    coord.refresh_repair_issues = MagicMock()
    entry = MagicMock(state=ConfigEntryState.LOADED, runtime_data=coord)
    hass = MagicMock()
    hass.config_entries.async_get_entry.return_value = entry
    flow = asyncio.run(async_create_fix_flow(hass, f"{ISSUE_LED_KEYS_WITHOUT_LEDS}_entry", {"entry_id": "entry"}))
    assert isinstance(flow, LedKeysWithoutLedsRepairFlow)
    flow.hass = hass
    asyncio.run(flow.async_step_confirm({}))
    assert channels == [{}, {"led_on": led_key}]
    coord.async_on_module_save.assert_awaited_once()
    coord.refresh_repair_issues.assert_called_once()


def _form(coordinator_channel: dict[str, Any]) -> tuple[NikobusOptionsFlow, Any]:
    flow = NikobusOptionsFlow()
    entry = MagicMock()
    entry.state = ConfigEntryState.LOADED
    entry.options = {}
    coordinator = entry.runtime_data
    coordinator.module_storage.data = {
        "nikobus_module": {"C7C1": {"module_type": "switch_module", "channels": [coordinator_channel]}}
    }
    coordinator.async_on_module_save = AsyncMock()
    coordinator.outputs_driven_besides.return_value = []
    coordinator.led_key_without_led.side_effect = lambda key, module, channel: PLAIN if key == "81548E" else None
    flow.config_entry = entry
    flow.hass = MagicMock()
    flow._edit_module_address = "C7C1"
    flow._edit_channel_index = 1
    flow.async_step_edit_module = AsyncMock(return_value={"type": "form", "step_id": "edit_module"})
    return flow, coordinator


def test_the_form_says_so_once_and_offers_to_keep_the_key() -> None:
    channel: dict[str, Any] = {}
    flow, coordinator = _form(channel)
    result = asyncio.run(flow.async_step_edit_channel({"entity_type": "default", "led_on": "81548e"}))
    assert (result["type"], result["errors"]) == ("form", {"base": "led_key_plate_has_no_leds"})
    assert "keep_led_keys" in {str(field) for field in result["data_schema"].schema}
    assert channel == {}
    coordinator.async_on_module_save.assert_not_awaited()

    result = asyncio.run(
        flow.async_step_edit_channel({"entity_type": "default", "led_on": "81548e", "keep_led_keys": True})
    )
    assert result["step_id"] == "edit_module"
    assert channel == {"description": "", "led_on": "81548E", "led_keys_kept": True}
    coordinator.refresh_repair_issues.assert_called_once()


def test_a_key_kept_on_purpose_is_not_listed_for_repair() -> None:
    coord, plain_key, _ = _coordinator([{}])
    channel = coord.module_storage.data["nikobus_module"]["C7C1"]["channels"][0]
    channel["led_on"] = plain_key
    assert coord.led_keys_without_leds() == [("C7C1", 1, plain_key, PLAIN)]
    channel["led_keys_kept"] = True
    assert coord.led_keys_without_leds() == []


@pytest.mark.parametrize("key", [pytest.param("461182", id="a-plate-with-leds-or-unknown"), pytest.param("", id="none")])
def test_the_form_says_nothing_for_any_other_key(key: str) -> None:
    flow, coordinator = _form({})
    result = asyncio.run(flow.async_step_edit_channel({"entity_type": "default", "led_on": key}))
    assert result["step_id"] == "edit_module"
    coordinator.async_on_module_save.assert_awaited_once()
