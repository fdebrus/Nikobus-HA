"""Shared entity helpers for the Nikobus integration."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import BRAND, DOMAIN, HUB_IDENTIFIER
from .coordinator import NikobusDataCoordinator
from .nkbdevices import parent_device_id

# Sentinel return for ``_render_state``: this entity opts out of
# write-diffing and writes on every coordinator update (the default).
_LOGGER = logging.getLogger(__name__)
_NO_DIFF = object()


def command_error(err: Exception) -> HomeAssistantError:
    """A failed bus command as a translated HA error.

    Shared by the output platforms (switch / light / cover / scene): each
    entity action wraps a failed bus command with
    ``raise command_error(err) from err`` so the user sees a clean message
    instead of the raw library exception.
    """
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="communication_error",
        translation_placeholders={"error": str(err)},
    )


def hub_device_fields() -> dict[str, Any]:
    """The fields of the Nikobus bridge (hub) device.

    As a dictionary, for the device registry: a ``DeviceInfo`` is no
    mapping from Home Assistant 2026.12 on, and unpacking one stops
    working in 2027.12.
    """
    return {
        "identifiers": {(DOMAIN, HUB_IDENTIFIER)},
        "name": "Nikobus Bridge",
        "manufacturer": BRAND,
        "model": "PC-Link Bridge",
    }


def hub_device_info() -> dr.DeviceInfo:
    """DeviceInfo for the Nikobus bridge (hub).

    Single source of truth for the bridge device — the ``via_device``
    parent of the category devices and the device the bridge-level
    entities (connection/discovery status, action buttons) attach to.
    Shared by the button and sensor platforms and the hub registration
    in ``__init__`` so they can't drift.
    """
    return dr.DeviceInfo(**hub_device_fields())


class NikobusEntity(CoordinatorEntity[NikobusDataCoordinator]):
    """Base entity for Nikobus devices with targeted refresh support."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: NikobusDataCoordinator,
        address: str,
        name: str,
        model: str,
        via_device: tuple[str, str] | None = None,
        device_identifier: str | None = None,
    ) -> None:
        """Initialize the entity with shared device information.

        ``address`` is the bus address used for state-refresh signal
        routing and the module-address attribute. ``device_identifier``
        overrides the HA *device* this entity belongs to; it defaults to
        ``address`` (one device per module). Pass a distinct value to
        give an entity its own device even though it shares a bus address
        with another — e.g. a Central Function scene whose ``address`` is
        also a physical button, so the scene gets its own device named by
        the CF rather than being merged into the button's device.
        """
        super().__init__(coordinator)
        self._address = address
        self._device_name = name
        self._device_model = model

        # Group every channel of a module under one physical device.
        # Gathered first: a DeviceInfo takes no field by key from Home Assistant 2026.12 on.
        device_fields: dict[str, Any] = {
            "identifiers": {(DOMAIN, device_identifier or self._address)},
            "name": self._device_name,
            "manufacturer": BRAND,
            "model": self._device_model,
        }
        #: Identifier of the parent device (category / plate), if any.
        self._via_device = via_device
        if via_device is not None:
            hass = getattr(coordinator, "hass", None)
            entry = getattr(coordinator, "config_entry", None)
            parent_id = parent_device_id(
                dr.async_get(hass) if hass is not None else None,
                str(getattr(entry, "entry_id", "") or ""),
                via_device,
            )
            if parent_id is not None:
                device_fields["via_device_id"] = parent_id
        self._attr_device_info = dr.DeviceInfo(**device_fields)

        #: Last ``(available, render_state)`` actually written, for diffing.
        self._last_render: tuple[bool, Any] | None = None

    async def async_update(self) -> None:
        """``homeassistant.update_entity``: read this entity's module group now.

        The coordinator's own refresh is the poll cycle, which in
        Feedback-Module mode reads only what has been silent; a request
        aimed at one entity reads that entity's module group whatever
        the mode. An entity that is not an output (a button, a scene)
        falls back to the coordinator refresh.
        """
        channel = getattr(self, "_channel", None)
        refreshed = await self.coordinator.async_refresh_module(
            self._address, channel=channel if isinstance(channel, int) else None
        )
        if not refreshed:
            await self.coordinator.async_request_refresh()

    def _invalidate_optimistic(self) -> None:
        """Drop optimistic caches before the real state is read (override)."""

    def _command_failed(self, err: BaseException) -> None:
        """A set-output the module never acknowledged.

        The library reports it through the ``failure_handler`` the
        entity passed with the command, after the call itself returned
        (the request was queued, the exchange failed later). The
        optimistic state is dropped so the entity shows what the module
        last reported, and the failure is logged where the user looks.
        """
        _LOGGER.warning(
            "Nikobus command for %s was not acknowledged by the module: %s",
            self.entity_id or self.name,
            err,
        )
        self._invalidate_optimistic()
        self.async_write_ha_state()

    def _render_state(self) -> Any:
        """Return the displayed state used to skip redundant writes.

        Override to opt this entity into write-diffing (returning a
        hashable that captures what the user sees). The default opts out
        — the entity writes on every coordinator update.
        """
        return _NO_DIFF

    @callback
    def _handle_coordinator_update(self) -> None:
        """Write HA state on a coordinator update, skipping the write when
        nothing the user sees has changed.

        Each output module is polled every cycle and entities are woken
        per module; without this, every channel re-rendered (and recom-
        puted its attributes) every cycle even when its byte was
        unchanged. Diffing on ``(available, render_state)`` collapses an
        unchanged cycle to a cheap comparison.
        """
        self._invalidate_optimistic()
        state = self._render_state()
        if state is not _NO_DIFF:
            signature = (self.available, state)
            if signature == self._last_render:
                return
            self._last_render = signature
        super()._handle_coordinator_update()

    @callback
    def async_write_ha_state(self) -> None:
        """Write state to HA and keep the write-diff cache in sync.

        ``_last_render`` gates ``_handle_coordinator_update`` so a poll
        that re-reads an unchanged byte doesn't re-render. But the
        displayed state is *also* moved by optimistic writes
        (``async_turn_on`` / ``async_turn_off``) and the button-operation
        handler, which call this method directly. Those paths previously
        left ``_last_render`` untouched, so it tracked "last
        coordinator-rendered value" rather than "what's actually on
        screen". When a later coordinator update happened to render the
        same value as that stale cache — e.g. the real OFF state after an
        optimistic ON — the write was suppressed and the entity stayed
        stuck on the optimistic value (issue #469).

        Refreshing the cache on every write, whatever its source, keeps
        the diff honest while preserving the redundant-poll optimization.
        """
        state = self._render_state()
        if state is not _NO_DIFF:
            self._last_render = (self.available, state)
        super().async_write_ha_state()

    @property
    def available(self) -> bool:
        """Return True only when the coordinator is healthy and the connection is live."""
        return super().available and self.coordinator.nikobus_connection.is_connected

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return shared state attributes safely."""
        return {
            "nikobus_module_address": self._address,
            "nikobus_module_model": self._device_model,
        }

    async def async_added_to_hass(self) -> None:
        """Register targeted signal listener for this specific module address."""
        await super().async_added_to_hass()

        signal = f"{DOMAIN}_update_{self._address}"
        self.async_on_remove(
            async_dispatcher_connect(self.hass, signal, self._handle_coordinator_update)
        )


def device_entry_diagnostics(device: dr.DeviceEntry) -> dict[str, Any]:
    """Return diagnostics data for a Nikobus device entry."""
    return {
        "id": device.id,
        "name": device.name,
        "model": device.model,
        "manufacturer": device.manufacturer,
        "identifiers": sorted(device.identifiers),
    }


async def write_module_channels(
    coordinator: NikobusDataCoordinator,
    module_id: str,
    state: bytearray,
    channels: set[int] | None,
    failure_handler: Any,
) -> None:
    """Queue one set-output per channel of ``state`` to write.

    ``channels`` (1-based) are written whatever the buffer holds; with
    ``None`` every channel whose byte differs from the buffer is. The
    library merges the requests of one group into a single frame and
    reads the group first when its state is not recent.
    """
    command = coordinator.nikobus_command
    if command is None:
        return
    count = coordinator.get_module_channel_count(module_id) or len(state)
    for index in range(min(count, len(state))):
        channel = index + 1
        value = state[index]
        if channels is not None:
            if channel not in channels:
                continue
        elif coordinator.get_bytearray_state(module_id, channel) == value:
            continue
        await command.set_output_state(module_id, channel, int(value), failure_handler=failure_handler)


class FeedbackKeySwitchMixin:
    """On/off of a switch channel that may be driven by its feedback key.

    With a key configured the library reads the channel, presses the key
    only when the output must change, and reads it again (nikobus-connect
    0.54.0); the entity then shows what the module reported. A toggle is
    decided from the module's state, not from what Home Assistant shows,
    which is exactly what can be stale here. Without a key nothing
    changes. Mixed into the relay light and the relay switch, ahead of
    the Home Assistant entity class.
    """

    coordinator: NikobusDataCoordinator
    _address: str
    _channel: int
    _is_on: bool | None

    #: A key-driven switch is in progress: the library reads the module
    #: before pressing the key and again after it, and both answers wake
    #: this module's entities. Until the command is complete, this entity
    #: keeps the state it was asked for — the answer to the read *before*
    #: the press still shows the old state, and showing it made the
    #: entity flip three times per switch (reported on a real install).
    _switching: bool = False

    def _begin_switch(self) -> None:
        self._switching = self.coordinator.has_feedback_key(self._address, self._channel)

    def _after_switch_command(self) -> None:
        """Show the read state once a key-driven command has completed."""
        if not self._switching:
            return
        self._switching = False
        self.coordinator.async_module_state_read(self._address, self._channel)

    def _end_switch(self) -> None:
        """A command that failed or was cancelled: show what is known."""
        self._switching = False

    @callback
    def _handle_coordinator_update(self) -> None:
        if self._switching:
            return
        super()._handle_coordinator_update()  # type: ignore[misc]

    @callback
    def _handle_button_operation(self) -> None:
        if self._switching:
            return
        super()._handle_button_operation()  # type: ignore[misc]

    async def async_toggle(self, **kwargs: Any) -> None:
        """Toggle from the module's state when the channel has a feedback key."""
        if not self.coordinator.has_feedback_key(self._address, self._channel):
            await super().async_toggle(**kwargs)  # type: ignore[misc]
            return
        self._switching = True
        try:
            await self.coordinator.api.toggle_switch(
                self._address,
                self._channel,
                failure_handler=getattr(self, "_command_failed", None),
            )
        except asyncio.CancelledError:
            self._end_switch()
            raise
        except Exception as err:
            self._end_switch()
            raise command_error(err) from err
        self._after_switch_command()
