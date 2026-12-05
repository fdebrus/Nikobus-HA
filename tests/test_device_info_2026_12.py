"""A device's info as Home Assistant 2026.12 has it.

Up to 2026.11 a ``DeviceInfo`` is a dictionary. From 2026.12 its fields
are attributes, and using it as a mapping (unpacking it, reading or
setting a field by key) logs a deprecation that becomes an error in
2027.12. The integration supports both, so it never uses one as a
mapping.

``_DeviceInfo2026_12`` stands in for the new class: it refuses what
Home Assistant deprecates. It does not model the validation of fields
or their unset marker.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.helpers import device_registry as dr

from custom_components.nikobus import _register_hub_device
from custom_components.nikobus.const import DOMAIN, HUB_IDENTIFIER
from custom_components.nikobus.entity import NikobusEntity


class _DeviceInfo2026_12:
    def __init__(self, **fields: Any) -> None:
        self.__dict__.update(fields)

    def _deprecated(self, *_: Any) -> Any:
        raise AssertionError("a DeviceInfo used as a mapping stops working in Home Assistant 2027.12")

    keys = __getitem__ = __setitem__ = items = _deprecated


class _Registry:
    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []

    def async_get_or_create(self, **fields: Any) -> None:
        self.created.append(fields)

    def async_get_device_by_identifier(self, identifier: tuple[str, str], entry_id: str) -> Any:
        return MagicMock(id=f"id-of-{identifier[1]}")


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> _Registry:
    registry = _Registry()
    monkeypatch.setattr(dr, "DeviceInfo", _DeviceInfo2026_12)
    monkeypatch.setattr(dr, "async_get", lambda hass: registry)
    # The groups registered after the bridge name a type the stub of Home Assistant does not have.
    monkeypatch.setattr(dr, "DeviceEntryType", MagicMock(), raising=False)
    return registry


def test_the_bridge_is_registered_without_unpacking_a_device_info(registry: _Registry) -> None:
    _register_hub_device(MagicMock(), MagicMock(entry_id="entry"))
    assert registry.created[0] == {
        "config_entry_id": "entry",
        "identifiers": {(DOMAIN, HUB_IDENTIFIER)},
        "name": "Nikobus Bridge",
        "manufacturer": "Niko",
        "model": "PC-Link Bridge",
    }


@pytest.mark.usefixtures("registry")
def test_an_entity_is_given_its_parent_device_without_setting_a_key() -> None:
    coordinator = MagicMock()
    coordinator.config_entry.entry_id = "entry"
    entity = NikobusEntity(coordinator, "C9A5", "Switch module", "05-000-02", via_device=(DOMAIN, "category"))
    info = entity._attr_device_info
    assert (info.identifiers, info.name, info.via_device_id) == ({(DOMAIN, "C9A5")}, "Switch module", "id-of-category")
