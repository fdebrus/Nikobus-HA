"""The Nikobus integration."""
from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import timedelta
from typing import Any, Final

import voluptuous as vol
from homeassistant.components import (
    binary_sensor,
    button,
    cover,
    fan,
    light,
    media_player,
    scene,
    sensor,
    switch,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import ConfigEntryNotReady, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.typing import ConfigType

from .const import (
    BUTTON_CLASSES,
    CONF_BUTTON_CLASSES,
    CONFIG_ENTRY_VERSION,
    DOMAIN,
    HUB_IDENTIFIER,
    PROGRAMMING_CHANGE_CHECK_DELAY_S,
    PROGRAMMING_CHANGE_CHECK_INTERVAL_S,
)
from .coordinator import NikobusConfigEntry, NikobusDataCoordinator
from .entity import hub_device_fields
from .exceptions import NikobusConnectionError, NikobusDataError, NikobusError
from .nkbdevices import parent_device_id
from .nkbsnapshot import (
    restore_devices,
    restore_entities,
    snapshot_device,
    snapshot_entity,
    unique_id_index,
)
from .router import (
    enabled_button_classes,
    input_latch_switch_unique_id,
    legacy_unique_id_replacement,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS: Final[list[str]] = [
    cover.DOMAIN,
    switch.DOMAIN,
    light.DOMAIN,
    fan.DOMAIN,
    media_player.DOMAIN,
    binary_sensor.DOMAIN,
    button.DOMAIN,
    scene.DOMAIN,
    sensor.DOMAIN,
]

SERVICE_QUERY_MODULE_INVENTORY: Final = "query_module_inventory"
SERVICE_SEND_BUTTON_PRESS: Final = "send_button_press"
SERVICE_REFRESH_MODULE: Final = "refresh_module"
SERVICE_DETECT_STALE_INVENTORY: Final = "detect_stale_inventory"
SERVICE_PURGE_STALE_INVENTORY: Final = "purge_stale_inventory"
SERVICE_SYNC_PC_LINK_CLOCK: Final = "sync_pc_link_clock"
SERVICE_VERIFY_MODULES: Final = "verify_modules"
SERVICE_BACKUP_MODULES: Final = "backup_modules"

# Optional module-address list shared by the programming actions; empty
# means every output module.
MODULE_LIST_SCHEMA: Final = vol.Schema(
    {
        vol.Optional("addresses", default=list): vol.All(
            cv.ensure_list, [vol.All(cv.string, str.upper)]
        ),
    }
)

# Default per-module probe budget. The library's
# ``NikobusDiscovery.detect_stale_inventory`` polls each candidate module
# with a $1012/$1017 read and waits this long for an ACK before flagging
# the module absent. Worst-case wall-clock budget is roughly
# ``len(switch+dimmer+roller modules) * timeout`` — at the default 0.6 s
# an 8-module install needs about five seconds.
DEFAULT_DETECT_OUTER_ATTEMPTS: Final[int] = 1
DEFAULT_DETECT_OUTER_DELAY: Final[float] = 0.0

def _parse_register_byte(value: Any) -> int:
    """Accept an int 0..255 or a hex string (``"FF"``, ``"0xFF"``)."""
    if isinstance(value, bool):
        raise vol.Invalid("Register must be an integer or hex string, not a bool")
    if isinstance(value, int):
        n = value
    else:
        text = str(value).strip()
        if not text:
            raise vol.Invalid("Register cannot be empty")
        if text.lower().startswith("0x"):
            text = text[2:]
        try:
            n = int(text, 16)
        except ValueError:
            raise vol.Invalid(f"Cannot parse '{value}' as a hex register byte") from None
    if not (0 <= n <= 0xFF):
        raise vol.Invalid(f"Register {n:#x} out of range 0x00..0xFF")
    return n


def _parse_sub_byte(value: Any) -> str:
    """Accept a 2-char hex string and return the canonical uppercase form."""
    text = str(value or "").strip()
    if text.lower().startswith("0x"):
        text = text[2:]
    if len(text) not in (1, 2) or not all(c in "0123456789abcdefABCDEF" for c in text):
        raise vol.Invalid(f"sub_byte must be a hex byte (e.g. '04'), got: {value!r}")
    return text.upper().zfill(2)


SCAN_MODULE_SCHEMA = vol.Schema({
    vol.Optional("module_address", default=""): cv.string,
    # Forensic-mode trio: when register_start AND register_end are both
    # provided, the scan walks only that range with the given sub_byte
    # (default "04") and skips the library's extra-pass / non-output-
    # module guard logic. Used for reverse-engineering storage layouts
    # of modules the production scan declines or doesn't fully cover.
    # Requires a specific module_address — not compatible with ALL mode.
    vol.Optional("register_start"): _parse_register_byte,
    vol.Optional("register_end"): _parse_register_byte,
    vol.Optional("sub_byte"): _parse_sub_byte,
})
SEND_BUTTON_PRESS_SCHEMA = vol.Schema({
    vol.Required("address"): cv.string,
})
REFRESH_MODULE_SCHEMA = vol.Schema({
    vol.Required("address"): cv.string,
    vol.Optional("group"): vol.All(vol.Coerce(int), vol.In((1, 2))),
})
DETECT_STALE_INVENTORY_SCHEMA = vol.Schema({
    # nikobus-connect 0.5.21 removed the per-probe ``timeout`` kwarg in
    # favour of letting each probe run its natural ~15 s budget (3 inner
    # attempts × 5 s). Tunable knobs are now the outer-loop pair:
    #  * ``outer_attempts`` — how many full sweep passes (default 1)
    #  * ``outer_delay``    — bus-quiet wait between passes (default 0)
    # Slow installs (IKIKN-class) opt into 2-pass with a 3 s gap.
    vol.Optional("outer_attempts", default=DEFAULT_DETECT_OUTER_ATTEMPTS): vol.All(
        vol.Coerce(int), vol.Range(min=1, max=3)
    ),
    vol.Optional("outer_delay", default=DEFAULT_DETECT_OUTER_DELAY): vol.All(
        vol.Coerce(float), vol.Range(min=0.0, max=10.0)
    ),
})
PURGE_STALE_INVENTORY_SCHEMA = vol.Schema({
    vol.Required("addresses"): vol.All(cv.ensure_list, [cv.string], vol.Length(min=1)),
})

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register integration-wide services."""

    async def handle_module_discovery(call: ServiceCall) -> None:
        """Trigger a Nikobus inventory scan via the coordinator's discovery engine."""
        module_address = (call.data.get("module_address", "") or "").strip().upper()
        register_start = call.data.get("register_start")
        register_end = call.data.get("register_end")
        sub_byte = call.data.get("sub_byte")

        # Forensic mode validation surfaces here so the user gets a
        # ServiceValidationError instead of the library's bare
        # ValueError, with a more actionable translation message.
        custom_range = register_start is not None or register_end is not None
        if custom_range:
            if not module_address:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="forensic_requires_module_address",
                )
            if register_start is None or register_end is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="forensic_range_incomplete",
                )

        coordinator = _loaded_coordinator(hass)
        if coordinator is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="no_loaded_entry",
            )
        if coordinator.nikobus_discovery is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="discovery_not_initialized",
            )
        if coordinator.discovery_running:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="discovery_already_running",
            )

        # The inventory and the module scan go through the coordinator,
        # like the bridge buttons: it tracks the scope and phase for the
        # progress sensor, falls back to the manual files without a
        # PC-Link, and knows whether a scan covered every module. Only
        # the forensic register range talks to the library directly.
        from .button import _entry_background_task

        if not module_address:
            _LOGGER.info("Starting manual Nikobus PC-Link inventory discovery")
            _entry_background_task(
                hass,
                coordinator,
                coordinator.start_pc_link_inventory(),
                "nikobus_service_pc_link_inventory",
            )
        elif custom_range:
            _LOGGER.info(
                "Forensic scan of module %s — registers 0x%02X..0x%02X, sub=%s",
                module_address,
                register_start,
                register_end,
                sub_byte or "04",
            )
            await coordinator.nikobus_discovery.query_module_inventory(
                module_address,
                register_start=register_start,
                register_end=register_end,
                sub_byte=sub_byte,
            )
        else:
            _LOGGER.info("Starting discovery for module %s", module_address)
            _entry_background_task(
                hass,
                coordinator,
                coordinator.start_module_scan(module_address),
                "nikobus_service_module_scan",
            )

    hass.services.async_register(
        DOMAIN,
        SERVICE_QUERY_MODULE_INVENTORY,
        handle_module_discovery,
        SCAN_MODULE_SCHEMA,
    )

    async def handle_send_button_press(call: ServiceCall) -> None:
        """Fire a Nikobus button-press command on the bus for the given address.

        Useful for virtual / IR-scene entries that are not part of discovery —
        define them as scripts/automations calling this service.
        """
        address = (call.data.get("address", "") or "").strip().upper()
        if not address:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="missing_button_address",
            )

        coordinator = _loaded_coordinator(hass)
        if coordinator is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="no_loaded_entry",
            )
        await coordinator.async_event_handler("ha_button_pressed", {"address": address})

    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_BUTTON_PRESS,
        handle_send_button_press,
        SEND_BUTTON_PRESS_SCHEMA,
    )

    async def handle_refresh_module(call: ServiceCall) -> None:
        """Read one output module's state from the bus now.

        One group when ``group`` is given, every group otherwise. The
        way to re-read an output nothing else refreshes: one a
        Feedback Module does not track, or one switched by a PC-Logic
        logic function the integration cannot attribute.
        """
        address = (call.data.get("address", "") or "").strip().upper()
        if not address:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="missing_module_address",
            )
        coordinator = _loaded_coordinator(hass)
        if coordinator is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="no_loaded_entry",
            )
        group = call.data.get("group")
        if not await coordinator.async_refresh_module(
            address, int(group) if group is not None else None
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_output_module",
                translation_placeholders={"address": address},
            )

    hass.services.async_register(
        DOMAIN,
        SERVICE_REFRESH_MODULE,
        handle_refresh_module,
        REFRESH_MODULE_SCHEMA,
    )

    async def handle_detect_stale_inventory(call: ServiceCall) -> ServiceResponse:
        """Probe known output modules for liveness; return the manifest.

        Wraps ``NikobusDiscovery.detect_stale_inventory`` (nikobus-connect
        0.5.16+). The library deliberately doesn't mutate storage —
        ``purge_stale_inventory`` consumes this manifest after the user
        confirms which addresses to remove.
        """
        coordinator = _loaded_coordinator(hass)
        if coordinator is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="no_loaded_entry",
            )
        if coordinator.nikobus_discovery is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="discovery_not_initialized",
            )
        if coordinator.discovery_running:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="discovery_already_running",
            )

        outer_attempts = int(call.data.get("outer_attempts", DEFAULT_DETECT_OUTER_ATTEMPTS))
        outer_delay = float(call.data.get("outer_delay", DEFAULT_DETECT_OUTER_DELAY))
        _LOGGER.info(
            "Detecting stale Nikobus inventory (outer_attempts=%d outer_delay=%.1fs)",
            outer_attempts,
            outer_delay,
        )
        manifest: dict[str, Any] = await coordinator.nikobus_discovery.detect_stale_inventory(
            outer_attempts=outer_attempts,
            outer_delay=outer_delay,
        )
        absent = manifest.get("absent_modules") or []
        orphaned = manifest.get("orphaned_buttons") or []
        _LOGGER.info(
            "Stale-inventory probe done: checked=%d present=%d absent=%d orphaned_buttons=%d",
            len(manifest.get("checked") or []),
            len(manifest.get("present_modules") or []),
            len(absent),
            len(orphaned),
        )
        return manifest

    hass.services.async_register(
        DOMAIN,
        SERVICE_DETECT_STALE_INVENTORY,
        handle_detect_stale_inventory,
        DETECT_STALE_INVENTORY_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )

    async def handle_purge_stale_inventory(call: ServiceCall) -> ServiceResponse:
        """Remove the given addresses from the persisted module + button stores.

        Delegates to ``coordinator.purge_inventory_addresses`` so the
        storage write path lives next to the storage objects themselves.
        Trust-the-input: the user (or a UI flow built on top of
        ``detect_stale_inventory``) supplies the address list.
        """
        coordinator = _loaded_coordinator(hass)
        if coordinator is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="no_loaded_entry",
            )

        result = await coordinator.purge_inventory_addresses(
            call.data.get("addresses") or []
        )
        _LOGGER.info(
            "Purged stale Nikobus inventory: modules=%s buttons=%s not_found=%s",
            result["removed_modules"],
            result["removed_buttons"],
            result["not_found"],
        )
        return result

    hass.services.async_register(
        DOMAIN,
        SERVICE_PURGE_STALE_INVENTORY,
        handle_purge_stale_inventory,
        PURGE_STALE_INVENTORY_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )

    def _programming(call: ServiceCall) -> Any:
        coordinator = _loaded_coordinator(hass)
        if coordinator is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="no_loaded_entry",
            )
        return coordinator.programming

    async def handle_sync_pc_link_clock(call: ServiceCall) -> dict[str, Any]:
        """Set the PC-Link clock from Home Assistant's local time."""
        clock = await _programming(call).async_sync_clock()
        return {"pc_link_time": clock.isoformat()}

    hass.services.async_register(
        DOMAIN,
        SERVICE_SYNC_PC_LINK_CLOCK,
        handle_sync_pc_link_clock,
        vol.Schema({}),
        supports_response=SupportsResponse.OPTIONAL,
    )

    async def handle_verify_modules(call: ServiceCall) -> dict[str, Any]:
        """Check module status and memory CRC; returns the per-module report."""
        return await _programming(call).async_verify_modules(
            call.data.get("addresses") or None
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_VERIFY_MODULES,
        handle_verify_modules,
        MODULE_LIST_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )

    async def handle_backup_modules(call: ServiceCall) -> dict[str, Any]:
        """Read every output module's programming image into a backup folder."""
        return await _programming(call).async_backup_modules(
            call.data.get("addresses") or None
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_BACKUP_MODULES,
        handle_backup_modules,
        MODULE_LIST_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )

    return True


def _loaded_coordinator(hass: HomeAssistant) -> NikobusDataCoordinator | None:
    """Return the coordinator of the first loaded Nikobus entry, or None."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry.runtime_data
    return None


#: Press entities keyed by a key's bus address: ``(entity domain, unique_id prefix)``.
_PRESS_ENTITY_IDS: tuple[tuple[str, str], ...] = (
    ("binary_sensor", f"{DOMAIN}_button_"),
    ("button", f"{DOMAIN}_push_button_"),
)


def _rekey_moved_plate_keys(
    hass: HomeAssistant, entry: NikobusConfigEntry, buttons: Mapping[str, Any]
) -> int:
    """Move the press entities of two-button plate keys whose address changed.

    A two-button plate sends its keys in one of two layouts (generic
    8 / C, or the four-button's right pair 0 / 4). Library 0.57.1 put
    every 05-060 / 05-061 / 05-060-02 at 0 / 4; 0.57.2 reads each
    plate's layout from its links, so keys move either way. Press
    entities are keyed by the key's bus address: without this, the
    platforms would create new entities and the orphan cleanup delete
    the old ones with their names, areas and automations.

    Run before the platforms: an entity still keyed by the key's address
    in the other layout is re-keyed to its current one. Nothing moves
    while the store's keys have not changed; an address that is any
    key's current one is never touched; a taken new id is left alone.
    Returns the number re-keyed.
    """
    from nikobus_connect.discovery import (
        DEVICE_TYPE_KEY_MAPPING,
        TWO_BUTTON_LAYOUTS,
        TWO_BUTTON_PLATE_KEYS,
        has_per_plate_key_layout,
        two_button_bus_addresses,
    )
    from nikobus_connect.nkb import key_layout_for_model

    current = {
        str(op.get("bus_address") or "").upper()
        for phys in buttons.values()
        if isinstance(phys, Mapping)
        for op in (phys.get("operation_points") or {}).values()
        if isinstance(op, Mapping)
    }
    ent_reg = er.async_get(hass)
    moved = 0
    for physical, phys in buttons.items():
        if not isinstance(phys, Mapping) or phys.get("channels") != 2:
            continue
        fixed_right_pair = (
            DEVICE_TYPE_KEY_MAPPING.get(str(phys.get("device_type") or "").upper())
            == TWO_BUTTON_PLATE_KEYS
            or key_layout_for_model(str(phys.get("model") or "")) == TWO_BUTTON_PLATE_KEYS
        )
        if not fixed_right_pair and not has_per_plate_key_layout(dict(phys)):
            continue
        try:
            layouts = [
                two_button_bus_addresses(str(physical), name) for name in TWO_BUTTON_LAYOUTS
            ]
        except (TypeError, ValueError, IndexError):
            continue
        for label, op in (phys.get("operation_points") or {}).items():
            if not isinstance(op, Mapping):
                continue
            new_bus = str(op.get("bus_address") or "").upper()
            if not new_bus:
                continue
            for addresses in layouts:
                old_bus = addresses.get(label)
                if not old_bus or old_bus == new_bus or old_bus in current:
                    continue
                for domain, prefix in _PRESS_ENTITY_IDS:
                    entity_id = ent_reg.async_get_entity_id(domain, DOMAIN, prefix + old_bus)
                    if entity_id is None:
                        continue
                    if ent_reg.async_get_entity_id(domain, DOMAIN, prefix + new_bus) is not None:
                        continue
                    ent_reg.async_update_entity(entity_id, new_unique_id=prefix + new_bus)
                    moved += 1
    if moved:
        _LOGGER.info(
            "Moved %d Nikobus press entities to the current key addresses of "
            "two-button plates; they keep their names and areas",
            moved,
        )
    return moved


def _rekey_moved_interface_inputs(
    hass: HomeAssistant, entry: NikobusConfigEntry, buttons: Mapping[str, Any]
) -> int:
    """Move the entities and devices of Modular Interface inputs whose address changed.

    Library 0.57.13 stores the inputs of a 05-206 at the module's own
    24-bit address instead of a fixed high byte (#601). Their press
    entities are keyed by bus address, their latch switch and device by
    the input's address: without this the platforms would create new
    ones and the orphan cleanup delete the old ones with their names,
    areas and automations.

    Run before the platforms. Nothing moves while the store still holds
    the old addresses; an address the store holds now is never touched;
    a taken new id is left alone. Returns the number moved.
    """
    from nikobus_connect.discovery.store import moved_interface_inputs

    moved_inputs = moved_interface_inputs(buttons)
    if not moved_inputs:
        return 0
    current_bus = {
        str(op.get("bus_address") or "").upper()
        for phys in buttons.values()
        if isinstance(phys, Mapping)
        for op in (phys.get("operation_points") or {}).values()
        if isinstance(op, Mapping)
    }
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)
    moved = 0

    def _move_entity(domain: str, old_id: str, new_id: str) -> None:
        nonlocal moved
        entity_id = ent_reg.async_get_entity_id(domain, DOMAIN, old_id)
        if entity_id is None:
            return
        if ent_reg.async_get_entity_id(domain, DOMAIN, new_id) is not None:
            return
        ent_reg.async_update_entity(entity_id, new_unique_id=new_id)
        moved += 1

    for item in moved_inputs:
        if item.old_physical in buttons:
            continue
        for old_bus, new_bus in item.bus_addresses.items():
            if old_bus in current_bus:
                continue
            for domain, prefix in _PRESS_ENTITY_IDS:
                _move_entity(domain, prefix + old_bus, prefix + new_bus)
        _move_entity(
            "switch",
            input_latch_switch_unique_id(item.old_physical),
            input_latch_switch_unique_id(item.new_physical),
        )
        device = dev_reg.async_get_device_by_identifier(
            (DOMAIN, item.old_physical), entry.entry_id
        )
        if device is not None and dev_reg.async_get_device_by_identifier(
            (DOMAIN, item.new_physical), entry.entry_id
        ) is None:
            dev_reg.async_update_device(
                device.id, new_identifiers={(DOMAIN, item.new_physical)}
            )
            moved += 1
    if moved:
        _LOGGER.info(
            "Moved %d Nikobus entities and devices of Modular Interface inputs "
            "to their current addresses; they keep their names and areas",
            moved,
        )
    return moved


def _warn_led_keys_driving_other_outputs(coordinator: NikobusDataCoordinator) -> None:
    """Log every LED key that would switch more than its own channel.

    Pressing a key makes every module apply every link the key has, so a
    key configured as a channel's LED key must drive that channel only.
    The dialog refuses such a key; a manual file or an older store can
    still hold one.
    """
    for module_address, channel, key, others in coordinator.led_key_conflicts():
        _LOGGER.warning(
            "Module %s channel %d: its LED key %s also drives %s — pressing it from "
            "Home Assistant switches those outputs too; clear the key under "
            "Customize a module or use the output's own key",
            module_address,
            channel,
            key,
            ", ".join(f"{m} ch {c}" for m, c in others),
        )


def _migrate_legacy_unique_ids(hass: HomeAssistant, entry: NikobusConfigEntry) -> int:
    """Re-key the entities 0.6.x / 0.7.x registered to today's unique_ids.

    Runs once, from the version-1 migration, before setup: the entities
    the platforms create later find their registry entries under the
    new ids. An entry whose new id is already taken is left alone
    rather than failing the migration. Returns the number re-keyed.
    """
    ent_reg = er.async_get(hass)
    migrated = 0
    for entity in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if entity.platform != DOMAIN or not entity.unique_id:
            continue
        new_id = legacy_unique_id_replacement(entity.domain, entity.unique_id)
        if new_id is None or new_id == entity.unique_id:
            continue
        if ent_reg.async_get_entity_id(entity.domain, DOMAIN, new_id) is not None:
            _LOGGER.info(
                "Not re-keying %s (%s): an entity with unique_id %s already exists",
                entity.entity_id,
                entity.unique_id,
                new_id,
            )
            continue
        ent_reg.async_update_entity(entity.entity_id, new_unique_id=new_id)
        migrated += 1
    if migrated:
        _LOGGER.info(
            "Re-keyed %d Nikobus entities from the 0.6.x unique_id format; "
            "their entity ids, names and areas are kept",
            migrated,
        )
    return migrated


async def async_migrate_entry(
    hass: HomeAssistant, entry: NikobusConfigEntry
) -> bool:
    """Migrate a config entry to the current schema version.

    The schema is at version 1 since the first release, so there is no
    transformation to perform yet — this handler exists so HA refuses to
    load entries from a *future* major version (downgrade protection)
    and so the next schema change only has to add its migration step
    here instead of wiring the whole mechanism.
    """
    if entry.version > CONFIG_ENTRY_VERSION:
        # Entry was created by a newer release of this integration —
        # downgrading data is unsupported, refuse to load it.
        _LOGGER.error(
            "Cannot migrate Nikobus config entry from version %s.%s "
            "(created by a newer release than installed %s)",
            entry.version,
            entry.minor_version,
            CONFIG_ENTRY_VERSION,
        )
        return False
    if entry.version == 1:
        # An entry from 0.6.x / 0.7.x still has its entities under the
        # unique_ids of those releases; re-key them before anything can
        # treat them as orphans, so they keep their entity id, name,
        # area and whatever was built on them.
        _migrate_legacy_unique_ids(hass, entry)
        # 3.22.0 made the press-entity classes a choice. An entry from
        # before then keeps everything it had: every class selected, so
        # nothing disappears on upgrade. A fresh entry starts with none.
        options = dict(entry.options)
        options.setdefault(CONF_BUTTON_CLASSES, list(BUTTON_CLASSES))
        hass.config_entries.async_update_entry(
            entry, options=options, version=CONFIG_ENTRY_VERSION
        )
        _LOGGER.info(
            "Migrated Nikobus config entry to version %s — press-entity "
            "classes kept as they were (all selected)",
            CONFIG_ENTRY_VERSION,
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: NikobusConfigEntry) -> bool:
    """Set up the Nikobus integration (single-instance) without redundant handshakes."""
    _LOGGER.debug("Starting setup of Nikobus (single-instance)")

    # 1. Initialize the coordinator
    # We create the object but ensure it doesn't broadcast data prematurely.
    coordinator = NikobusDataCoordinator(hass, entry)
    entry.runtime_data = coordinator

    # 2. Connect and prepare internal buffers.
    # ``connect`` opens the transport before initialising the listener /
    # command stack, so a failure mid-setup can leave the bus open. Tear
    # the coordinator back down before retrying — only one client may hold
    # the bus, so a leaked connection would make every retry fail.
    try:
        await coordinator.connect()
    except NikobusConnectionError as err:
        await coordinator.stop()
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="communication_error",
            translation_placeholders={"error": str(err)},
        ) from err
    except NikobusDataError as err:
        await coordinator.stop()
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="setup_data_error",
            translation_placeholders={"error": str(err)},
        ) from err
    except NikobusError as err:
        await coordinator.stop()
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="initialization_error",
            translation_placeholders={"error": str(err)},
        ) from err
    except BaseException:
        # Anything else (``connect`` wraps it in HomeAssistantError, a
        # store from a newer version raises NotImplementedError, a
        # cancel) also leaves the port open: release it before raising.
        await coordinator.stop()
        raise

    # Everything from here runs with the serial port / bridge socket open
    # and held exclusively. A failure in platform setup, the first refresh
    # or the post-setup passes used to raise straight through and orphan
    # the connection: the retry then found the port locked by the previous
    # attempt. Stop the coordinator before letting the error out.
    platforms_loaded = False
    try:
        _register_hub_device(hass, entry)

        # Press entities of two-button plate keys whose address changed
        # (the plate's key layout, read from its links) keep their
        # registry entries.
        _rekey_moved_plate_keys(
            hass, entry, coordinator.dict_button_data.get("nikobus_button", {})
        )
        _rekey_moved_interface_inputs(
            hass, entry, coordinator.dict_button_data.get("nikobus_button", {})
        )

        # 3. Forward setup to platforms FIRST
        # This allows entities to be created and register their dispatcher listeners.
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        platforms_loaded = True

        # 4. Reload when the user changes options via the OptionsFlow
        entry.async_on_unload(entry.add_update_listener(_async_options_updated))

        # 5. Trigger the first refresh
        # Since platforms are loaded, entities will correctly receive the "Targeted update signal".
        _LOGGER.debug("Performing initial Nikobus data synchronization")
        await coordinator.async_config_entry_first_refresh()

        # 6. Give back the names and areas a press-entity class had before
        #    it was switched off, now that it is back and its entities exist.
        await _async_restore_button_customisations(hass, entry, coordinator)

        # 7. Clean up stale entities
        await _async_cleanup_orphan_entities(hass, entry, coordinator)

        # 8. Surface repair issues for actionable misconfigurations.
        coordinator.refresh_repair_issues()
        _warn_led_keys_driving_other_outputs(coordinator)

        # 9. Programming-change watch: one read-only CRC frame per output
        # module, a few minutes after setup and then once a day. A module
        # reprogrammed with the Nikobus PC software raises a Repair issue
        # asking for a link rescan.
        entry.async_on_unload(
            async_call_later(
                hass,
                PROGRAMMING_CHANGE_CHECK_DELAY_S,
                coordinator.programming.async_scheduled_change_check,
            )
        )
        entry.async_on_unload(
            async_track_time_interval(
                hass,
                coordinator.programming.async_scheduled_change_check,
                timedelta(seconds=PROGRAMMING_CHANGE_CHECK_INTERVAL_S),
            )
        )

        _LOGGER.info("Nikobus integration setup complete")
    except BaseException:
        if platforms_loaded:
            # Home Assistant leaves forwarded platforms loaded when setup
            # raises, and a retry then fails on every platform with
            # "has already been setup"; the entry would stay stuck with
            # entities bound to a stopped coordinator.
            try:
                await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
            except Exception:
                _LOGGER.exception("Failed to unload the Nikobus platforms after a setup error")
        await coordinator.stop()
        raise

    return True


async def _async_options_updated(hass: HomeAssistant, entry: NikobusConfigEntry) -> None:
    """Reload the integration when the user changes options.

    Scheduled as a background task rather than awaited, because HA awaits
    update listeners before closing the options flow and responding to
    the frontend. A reload triggered by the discovery options flow is
    slow (unload + re-forward setup to every platform, rebuilding
    entities for every freshly-discovered module/button); awaiting it
    here causes the flow-close HTTP request to time out, which the UI
    renders as a generic "Invalid flow specified" error. Firing the
    reload as a task lets the flow finalize immediately; entities
    refresh when the reload completes in the background.
    """
    hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))


def _register_hub_device(hass: HomeAssistant, entry: NikobusConfigEntry) -> None:
    """Register the Nikobus bridge (hub) as a device."""
    device_registry = dr.async_get(hass)
    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id, **hub_device_fields()
    )
    _register_category_devices(hass, entry)


def _register_category_devices(
    hass: HomeAssistant, entry: NikobusConfigEntry
) -> None:
    """Register intermediate category devices for hierarchical UI grouping.

    Each category device sits between the hub and the real devices,
    parenting same-class devices into a collapsible group in HA's
    device list. Categories with no real children get cleaned up by
    ``_async_cleanup_orphan_entities`` (kept-when-has-children rule),
    so empty categories don't clutter the UI.
    """
    from .const import CATEGORY_DEVICES  # local import to avoid cycle

    device_registry = dr.async_get(hass)
    for category_id, display_name, model in CATEGORY_DEVICES:
        device_registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, category_id)},
            manufacturer="Niko",
            name=display_name,
            model=model,
            via_device_id=parent_device_id(device_registry, entry.entry_id, (DOMAIN, HUB_IDENTIFIER)),
            entry_type=dr.DeviceEntryType.SERVICE,
        )


async def _async_cleanup_orphan_entities(
    hass: HomeAssistant, entry: NikobusConfigEntry, coordinator: NikobusDataCoordinator
) -> None:
    """Remove entities and devices that no longer exist in the Nikobus configuration."""
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)

    valid_entity_ids = coordinator.get_known_entity_unique_ids()
    buttons = (coordinator.dict_button_data or {}).get("nikobus_button", {})
    index = unique_id_index(buttons)
    kept = 0

    # No output module known means the inventory was never loaded (a first
    # start after an upgrade, a step 1 that found nothing), not that every
    # device is gone. Removing entities then also makes Home Assistant
    # delete what was built on them (switch_as_x helpers and the like).
    if not coordinator.has_known_output_modules:
        _LOGGER.info(
            "No Nikobus output module known yet — orphan cleanup skipped until "
            "the inventory is loaded"
        )
        return

    # Remove orphan entities. One whose op point is still in the store is
    # a press-entity class the user switched off, not lost hardware: keep
    # its name, icon, area and entity id for the day the class comes back.
    entities = [
        entity for entity in ent_reg.entities.values()
        if entity.config_entry_id == entry.entry_id and entity.platform == DOMAIN
    ]
    for entity in entities:
        if entity.unique_id not in valid_entity_ids:
            kept += snapshot_entity(index, entity)
            ent_reg.async_remove(entity.entity_id)

    # Remove orphan devices (except the hub). A device is kept when it either
    # has at least one entity of its own OR acts as the ``via_device`` parent
    # of another device in this entry (e.g. a physical wall button that groups
    # its soft-button children but has no entity of its own).
    hub_identifier = (DOMAIN, HUB_IDENTIFIER)
    devices_with_entities = {
        entity.device_id for entity in ent_reg.entities.values()
        if entity.config_entry_id == entry.entry_id and entity.device_id
    }
    entry_devices = list(dr.async_entries_for_config_entry(dev_reg, entry.entry_id))
    via_parent_ids = {
        device.via_device_id for device in entry_devices if device.via_device_id
    }

    for device in entry_devices:
        if hub_identifier not in device.identifiers:
            if device.id in devices_with_entities or device.id in via_parent_ids:
                continue
            kept += snapshot_device(buttons, device)
            dev_reg.async_remove_device(device.id)

    if kept:
        await coordinator.button_storage.async_save()
        _LOGGER.debug("Kept the customisations of %d removed press entities / devices", kept)


async def _async_restore_button_customisations(
    hass: HomeAssistant, entry: NikobusConfigEntry, coordinator: NikobusDataCoordinator
) -> None:
    """Restore saved names, icons, areas and entity ids on a class that is back."""
    buttons = (coordinator.dict_button_data or {}).get("nikobus_button", {})
    if not buttons:
        return
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)
    if ent_reg is None or dev_reg is None:
        return
    classes = enabled_button_classes(entry.options)
    restored = restore_entities(ent_reg, buttons, classes) + restore_devices(
        dev_reg, entry.entry_id, buttons, classes
    )
    if restored:
        await coordinator.button_storage.async_save()
        _LOGGER.info("Restored the customisations of %d press entities / devices", restored)


async def async_unload_entry(hass: HomeAssistant, entry: NikobusConfigEntry) -> bool:
    """Unload the integration and stop background tasks.

    Unload the platforms first so entities are gone before the protocol
    stack is torn down, and only stop the coordinator if that succeeded —
    a refused unload must not leave a stopped coordinator behind a still
    loaded entry.
    """
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok and (coordinator := entry.runtime_data):
        await coordinator.stop()
        # Derived state (the cached entity routing) must not outlive the
        # entry: a reload rebuilt entities from the previous run's cache.
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unload_ok