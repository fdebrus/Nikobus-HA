"""Coordinator for Nikobus integration."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from nikobus_connect import (
    CoordinatorProtocol,
    NikobusAPI,
    NikobusCommandHandler,
    NikobusConnect,
    NikobusEventListener,
)
from nikobus_connect.discovery import (
    NON_OUTPUT_MODULE_TYPES,
    InventoryQueryType,
    NikobusDiscovery,
    find_module,
    find_operation_point,
    plate_has_feedback_leds,
)
from nikobus_connect.discovery.store import steady_groups
from nikobus_connect.exceptions import (
    NikobusConnectionError,
    NikobusDataError,
    NikobusError,
)

from .const import (
    BUS_ALIVE_WINDOW_S,
    CONF_CONNECTION_STRING,
    CONF_HAS_FEEDBACK_MODULE,
    CONF_PRESS_REPEAT,
    CONF_PRIOR_GEN3,
    CONF_REFRESH_INTERVAL,
    DEFAULT_COVER_OPERATION_TIME,
    DEFAULT_PRESS_REPEAT,
    DEVICE_ADDRESS_INVENTORY,
    DEVICE_INVENTORY_ANSWER,
    DISCOVERY_PHASE_ERROR,
    DISCOVERY_PHASE_FINISHED,
    DISCOVERY_PHASE_IDLE,
    DISCOVERY_PHASE_MODULE_SCAN,
    DISCOVERY_PHASE_PC_LINK,
    DISCOVERY_SUB_PHASE_ERROR,
    DISCOVERY_SUB_PHASE_FINALIZING,
    DISCOVERY_SUB_PHASE_FINISHED,
    DISCOVERY_SUB_PHASE_IDENTITY,
    DISCOVERY_SUB_PHASE_IDLE,
    DISCOVERY_SUB_PHASE_INVENTORY,
    DISCOVERY_SUB_PHASE_PROBING,
    DISCOVERY_SUB_PHASE_REGISTER_SCAN,
    DOMAIN,
    FEEDBACK_PORT_ANSWERS_THRESHOLD,
    FEEDBACK_SAFETY_POLL_S,
    HOST_ROLLER_WRITE_WINDOW,
    ISSUE_FEEDBACK_MODULE_PORT,
    ISSUE_LED_KEYS_WITHOUT_LEDS,
    ISSUE_MODULE_CRC_MISMATCH,
    ISSUE_MODULE_EEPROM_ERROR,
    ISSUE_MODULE_NOT_ANSWERING,
    ISSUE_MODULE_PROGRAMMING_CHANGED,
    ISSUE_MODULE_TYPE_MISMATCH,
    ISSUE_NO_BUTTONS_CONFIGURED,
    ISSUE_NO_DEVICE_ANSWERED,
    NOT_ANSWERING_LIMIT,
    NOT_ANSWERING_RETRY_S,
    POLLED_MODULE_TYPES,
    RECENT_ANSWER_S,
    RECONNECT_DELAY_INITIAL,
    RECONNECT_DELAY_MAX,
    operation_signal,
)
from .discovery_mixin import NikobusDiscoveryMixin
from .nkbactuator import NikobusActuator
from .nkbconfig import NikobusConfig
from .nkbmanual import legacy_config_files_present
from .nkbprogramming import NikobusProgramming
from .nkbreconcile import (
    build_controlled_by_index,
)
from .nkbstorage import (
    NikobusButtonStorage,
    NikobusCFStorage,
    NikobusModuleStorage,
)

# Typed config entry alias used across the integration. A plain alias
# (instead of PEP 695 `type X = ...`) keeps compatibility with older
# HA Python versions.
NikobusConfigEntry = ConfigEntry["NikobusDataCoordinator"]

_LOGGER = logging.getLogger(__name__)

# Module types supported for polling
MODULE_TYPES = POLLED_MODULE_TYPES

# Outer-probe parameters passed to nikobus-connect 0.5.20's
# ``detect_stale_inventory(outer_attempts=N, outer_delay=S)``. The library
# handles the loop, dedup, and bus-quiet delay internally — these are just
# the tuning values our IKIKN forensic settled on (issue #319). Each outer
# attempt skips modules already classified ``present`` from a prior pass.
_PROBE_OUTER_ATTEMPTS = 2
_PROBE_OUTER_DELAY_S = 3.0

# nikobus-connect 0.5.22+ tags every decoded output record with a
# ``record_source`` field naming the scan source. ``output_module_table``
# means the link lives in the actual switch/dimmer/roller module's own
# table — current programming, authoritative. The two registry sources
# below are PC-Link / PC-Logic flash registry memory; their records may
# be residue from a previous owner's programming that was never cleared
# by the current owner's DIN-button learn-mode re-pairing.
#
# A button whose EVERY output record is registry-sourced means no output
# module currently knows about it — strong residue signal on installs
# without PC-Logic. On installs WITH PC-Logic, a registry-only button
# could be a legitimate PC-Logic scene trigger; the classifier gates the
# residue verdict on ``nkbreconcile.has_pc_logic_module`` to avoid that FP.
#
# The member-set / controlled-by / registry-residue compute helpers are
# pure (HA-free) and live in ``nkbreconcile`` — imported at the top.


class NikobusDataCoordinator(NikobusDiscoveryMixin, DataUpdateCoordinator[None]):
    """Coordinator for managing asynchronous updates and connections to Nikobus."""

    #: See ``_handle_connection_lost``; a class default so an instance built
    #: without ``__init__`` (tests) still has it.
    _reconnect_pending: bool = False

    config_entry: NikobusConfigEntry

    def __init__(self, hass: HomeAssistant, config_entry: NikobusConfigEntry) -> None:
        """Initialize the coordinator."""
        self.connection_string = config_entry.data.get(CONF_CONNECTION_STRING)
        _opts = config_entry.options
        self._refresh_interval = _opts.get(CONF_REFRESH_INTERVAL, config_entry.data.get(CONF_REFRESH_INTERVAL, 120))
        self._has_feedback_module = _opts.get(CONF_HAS_FEEDBACK_MODULE, config_entry.data.get(CONF_HAS_FEEDBACK_MODULE, False))
        self._prior_gen3 = _opts.get(CONF_PRIOR_GEN3, config_entry.data.get(CONF_PRIOR_GEN3, False))
        self._press_repeat = _opts.get(CONF_PRESS_REPEAT, config_entry.data.get(CONF_PRESS_REPEAT, DEFAULT_PRESS_REPEAT))

        super().__init__(
            hass,
            _LOGGER,
            name="Nikobus",
            update_method=self._async_update_data,
            update_interval=self._get_update_interval(),
            config_entry=config_entry,
        )

        self.nikobus_connection = NikobusConnect(self.connection_string)
        # A probe that found the port silent is overturned by the first
        # frame the listener receives (nikobus-connect 0.37.3): withdraw
        # the Repair issue as soon as that happens, not at the next reload.
        self.nikobus_connection.on_device_answered = self._surface_device_probe
        self._feedback_port_issue_open = False
        self.nikobus_config = NikobusConfig(hass)
        self.button_storage = NikobusButtonStorage(hass)
        self.module_storage = NikobusModuleStorage(hass)
        # CF broadcasts persisted across HA restarts. Populated by
        # ``_ingest_cf_broadcasts`` after each discovery completes from
        # the library's ``NikobusDiscovery.discovered_cf_broadcasts``.
        self.cf_storage = NikobusCFStorage(hass)
        self.api: NikobusAPI | None = None
        # Read-only maintenance over the modules' programming (PC-Link
        # clock, status / integrity checks, backups, link-derived run
        # times). Talks to the bus through ``self.api`` once connected.
        self.programming = NikobusProgramming(hass, self)

        # ``dict_module_data`` is a derived view of ``module_storage.data``,
        # grouped by ``module_type`` for the library's scan planner and for
        # the router/actuator/polling code. It is rebuilt after every load
        # or save via ``_rebuild_dict_module_data``.
        self.dict_module_data: dict[str, Any] = {}
        self.dict_button_data: dict[str, Any] = {"nikobus_button": {}}
        self.dict_scene_data: dict[str, Any] = {}

        # Lazy cache: (module_address_upper, channel) -> [button records that trigger it]
        self._controlled_by_index: dict[tuple[str, int], list[dict[str, Any]]] | None = None
        #: Roller outputs a scene has just written, by when: see ``note_host_roller_write``.
        self._host_roller_writes: dict[tuple[str, int], float] = {}

        self.nikobus_actuator: NikobusActuator | None = None
        self.nikobus_listener: NikobusEventListener | None = None
        self.nikobus_command: NikobusCommandHandler | None = None
        self.nikobus_discovery: NikobusDiscovery | None = None

        # Shared module state buffer — owned here, passed to NikobusCommandHandler
        self._module_states: dict[str, bytearray] = {}
        # When each module group's state was last heard — pushed, polled
        # or read after a press — on the monotonic clock, keyed
        # ``(address, group)``: a Feedback Module pushes one group at a
        # time, so a module can be heard on channels 7–12 and never on
        # 1–6. The safety poll reads only the groups this says are silent.
        self._state_seen_at: dict[tuple[str, int], float] = {}
        # Stored output modules that have never answered: failed cycles in
        # a row while the rest of the bus answered, and — once backed off
        # — when each was last tried.
        self._unanswered_cycles: dict[str, int] = {}
        self._not_answering: dict[str, float] = {}

        self._discovery_running = False
        # ``discovery_module`` / ``discovery_module_address`` /
        # ``inventory_query_type`` are part of the
        # ``nikobus_connect.CoordinatorProtocol`` contract: the library
        # holds this coordinator as ``self._coordinator`` and both writes
        # and reads them during discovery (per-module register-scan
        # target + the PC_LINK / MODULE phase marker that routes
        # $18 / $2E / $1E frames). The ``_implements_coordinator_protocol``
        # check at the bottom of this module makes mypy verify the full
        # surface, so a removal here is a type error, not a runtime
        # AttributeError mid-scan.
        self.discovery_module = None
        self.discovery_module_address: str | None = None
        self.inventory_query_type: InventoryQueryType | None = None
        self._reload_task = None
        # Was the most recent ``start_module_scan`` a scan-all (every
        # module's register table read)? Set by ``start_module_scan``;
        # read by ``_reconcile_post_discovery`` to decide whether to
        # surface the ``legacy_undecoded_buttons`` Repairs issue.
        # ``legacy_undecoded`` is only a meaningful signal after the
        # decoder has had a chance to read EVERY module's link table —
        # before that, almost every button reads as ``legacy_undecoded``
        # by default (no module's register table has been decoded yet).
        self._last_module_scan_was_full: bool = False

        # Which slice of the full discovery pipeline the running operation
        # covers, so the progress bar can rescale to 0–100 for each
        # standalone button. ``"inventory"`` = Load Project Overview
        # (inventory+identity); ``"module_scan"`` = Load Existing
        # Installation (register-scan+finalizing); ``"full"`` = the whole
        # pipeline (no rescale). See ``discovery_progress_percent``.
        self._discovery_scope: str = "full"

        # --- Discovery progress tracking (for UI) ---
        # `discovery_phase` stays on the legacy enum for backward-compat with
        # automations; `discovery_sub_phase` carries the fine-grained state
        # the library emits via its on_progress callback (0.3.5+).
        self.discovery_phase: str = DISCOVERY_PHASE_IDLE
        self.discovery_sub_phase: str = DISCOVERY_SUB_PHASE_IDLE
        self.discovery_status_message: str = "Idle"
        self.discovery_current_module: str | None = None
        self.discovery_modules_done: int = 0
        self.discovery_modules_total: int = 0
        self.discovery_registers_done: int = 0
        self.discovery_registers_total: int = 0
        self.discovery_register_current: int | None = None
        self.discovery_decoded_records: int = 0
        self.discovery_last_error: str | None = None
        # Identity phase is RESPONSE-driven (the library queues all
        # N×96 reads up front and emits progress per QUEUED command, so
        # its counters race to ~100% in <1s while the bus scan takes
        # ~25s). These track $2E answers as they actually arrive.
        self.discovery_identity_responses: int = 0
        self.discovery_identity_expected: int = 0
        self._discovery_finished_event: asyncio.Event = asyncio.Event()
        self._discovery_finished_event.set()  # idle = already set
        self._pclink_first_response_event: asyncio.Event = asyncio.Event()
        self._discovery_auto_reload: bool = True
        self._discovery_module_order: list[str] = []
        self._stopping: bool = False
        self._reconnect_task: asyncio.Task[None] | None = None
        # Set the moment a connection-lost notification is accepted, before
        # the command handler and listener are stopped: a second
        # notification arriving during those awaits must coalesce too.
        self._reconnect_pending = False
        self._last_connected: datetime | None = None
        self._reconnect_attempts: int = 0

    # ------------------------------------------------------------------
    # Backward-compat property so diagnostics.py and other readers work
    # ------------------------------------------------------------------

    @property
    def nikobus_module_states(self) -> dict[str, bytearray]:
        """Return the shared module state buffer."""
        return self._module_states

    def refresh_repair_issues(self) -> None:
        """Create / clear repair issues based on the current configuration."""
        self._refresh_led_key_issue()
        has_buttons = bool(
            self.dict_button_data.get("nikobus_button")
        )
        issue_id = f"{ISSUE_NO_BUTTONS_CONFIGURED}_{self.config_entry.entry_id}"
        if has_buttons:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return

        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_NO_BUTTONS_CONFIGURED,
            data={"entry_id": self.config_entry.entry_id},
        )

    def _refresh_led_key_issue(self) -> None:
        """Repair issue for channels switched through a key on a plate without LEDs."""
        issue_id = f"{ISSUE_LED_KEYS_WITHOUT_LEDS}_{self.config_entry.entry_id}"
        found = self.led_keys_without_leds()
        if not found:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_LED_KEYS_WITHOUT_LEDS,
            translation_placeholders={
                "count": str(len(found)),
                "channels": "\n".join(
                    f"- {module} channel {channel}: key {key}, on plate {plate}"
                    for module, channel, key, plate in found
                ),
            },
            data={"entry_id": self.config_entry.entry_id},
        )

    def _surface_device_probe(self) -> None:
        """Repair issue when the port opened but nothing answered the probe.

        ``NikobusConnect.device_answered`` (nikobus-connect 0.37.2) is the
        verdict of the presence probe run after the handshake. ``False``
        means a wrong port, an unpowered PC-Link, a bridge with nothing
        behind it or a serial handle left dead by the Nikobus PC software:
        the connection stays up, so say it here instead of letting every
        command time out silently. Re-evaluated on every (re)connect and
        again when the library overturns a silent verdict on the first
        frame received (``on_device_answered``); older libraries without
        the attribute clear the issue.
        """
        answered = getattr(self.nikobus_connection, "device_answered", None)
        issue_id = f"{ISSUE_NO_DEVICE_ANSWERED}_{self.config_entry.entry_id}"
        if answered is False:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_NO_DEVICE_ANSWERED,
                translation_placeholders={"port": str(self.connection_string)},
            )
            return
        ir.async_delete_issue(self.hass, DOMAIN, issue_id)

    def _surface_feedback_port(self) -> None:
        """Repair issue when pushed state arrives without the queries behind it.

        With the Feedback Module option on, the listener attributes each
        pushed ``$1C`` answer to the output group of the ``$1012`` /
        ``$1017`` query that preceded it. Only a PC-Link relays those
        queries; the Feedback Module's own serial port relays the
        answers alone, so the group is guessed and the two halves of a
        12-channel module end up swapped at the module's polling rhythm.
        Answers with no query echo at all mean exactly that port: say
        so and tell the user to turn the option off (state is polled
        then). Clears as soon as a query echo is seen.
        """
        listener = getattr(self, "nikobus_listener", None)
        queries = getattr(listener, "feedback_queries_seen", None)
        answers = getattr(listener, "feedback_answers_seen", None)
        if queries is None or answers is None:
            return
        issue_id = f"{ISSUE_FEEDBACK_MODULE_PORT}_{self.config_entry.entry_id}"
        if queries == 0 and answers >= FEEDBACK_PORT_ANSWERS_THRESHOLD:
            if not self._feedback_port_issue_open:
                self._feedback_port_issue_open = True
                _LOGGER.warning(
                    "%d state answers pushed by the Feedback Module and not one of its "
                    "queries relayed: the serial port is the Feedback Module's own, so "
                    "pushed state cannot be attributed to an output group. Turn the "
                    "Feedback Module option off; state is then polled.",
                    answers,
                )
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    issue_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key=ISSUE_FEEDBACK_MODULE_PORT,
                    translation_placeholders={"port": str(self.connection_string)},
                )
            return
        if queries > 0 and self._feedback_port_issue_open:
            self._feedback_port_issue_open = False
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)

    @property
    def gateway_identity(self) -> tuple[str | None, str | None]:
        """``(address, family)`` of the gateway, from the presence probe."""
        conn = self.nikobus_connection
        return (
            getattr(conn, "gateway_address", None),
            getattr(conn, "gateway_family", None),
        )

    @property
    def connection_status(self) -> str:
        """Return 'connected', 'reconnecting', or 'disconnected'."""
        if self.nikobus_connection.is_connected:
            return "connected"
        if self._reconnect_task and not self._reconnect_task.done():
            return "reconnecting"
        return "disconnected"

    @property
    def last_connected(self) -> datetime | None:
        """Timestamp of the last successful connect (UTC), or ``None``.

        Surfaced by the connection sensor's attributes and diagnostics.
        """
        return self._last_connected

    @property
    def reconnect_attempts(self) -> int:
        """Consecutive reconnect attempts since the last successful connect.

        Surfaced by the connection sensor's attributes and diagnostics.
        """
        return self._reconnect_attempts

    def _get_update_interval(self) -> timedelta | None:
        # Older PC-Links (prior_gen3) can't sustain a poll cadence, so
        # they run push-only (button presses + feedback frames drive
        # refreshes). With a Feedback Module, state is pushed unprompted
        # and the timer is only the safety poll: ``_async_update_data``
        # reads the modules nothing has been heard from in that long,
        # which on a fully tracked install is none of them. Everything
        # else polls on the interval.
        if self._prior_gen3:
            return None
        if self._has_feedback_module:
            return timedelta(seconds=FEEDBACK_SAFETY_POLL_S)
        return timedelta(seconds=self._refresh_interval)

    def _note_state_seen(self, address: str, group: int) -> None:
        """Record that ``address`` just reported the state of ``group``."""
        normalized = address.upper()
        self._state_seen_at[(normalized, int(group))] = time.monotonic()
        self._unanswered_cycles.pop(normalized, None)
        if self._not_answering.pop(normalized, None) is not None:
            _LOGGER.info("Nikobus module %s answers again — polled normally", normalized)
            ir.async_delete_issue(
                self.hass, DOMAIN, f"{ISSUE_MODULE_NOT_ANSWERING}_{normalized.lower()}"
            )

    def _module_heard(self, address: str) -> bool:
        """Whether ``address`` has reported a state since Home Assistant started."""
        normalized = address.upper()
        return any(key[0] == normalized for key in self._state_seen_at)

    def _bus_alive(self, besides: set[str]) -> bool:
        """Whether a module other than ``besides`` was heard recently."""
        since = time.monotonic() - BUS_ALIVE_WINDOW_S
        return any(
            seen >= since and key[0] not in besides
            for key, seen in self._state_seen_at.items()
        )

    def _skip_backed_off(self, modules: dict[str, Any]) -> dict[str, Any]:
        """Leave out the modules that never answer, unless their hourly try is due."""
        if not self._not_answering:
            return modules
        now = time.monotonic()
        kept: dict[str, Any] = {}
        for address, module_data in modules.items():
            normalized = str(address).upper()
            last_try = self._not_answering.get(normalized)
            if last_try is not None:
                if now - last_try < NOT_ANSWERING_RETRY_S:
                    continue
                self._not_answering[normalized] = now
            kept[address] = module_data
        return kept

    def _account_unanswered(self, failed: set[str]) -> None:
        """Back off a module that never answered while the rest of the bus did.

        A stored module that is not on the bus (a test module made in the
        Nikobus software, one that was removed) fails every read: three
        attempts holding the bus for some fifteen seconds, every cycle.
        After ``NOT_ANSWERING_LIMIT`` such cycles it is tried once an
        hour and named in a Repair issue. Only a module never heard
        since startup, and only while another module was heard, so a
        bus that went quiet as a whole is never mistaken for it.
        """
        for address in sorted(failed):
            if self._module_heard(address) or address in self._not_answering:
                continue
            if not self._bus_alive(failed):
                continue
            count = self._unanswered_cycles.get(address, 0) + 1
            self._unanswered_cycles[address] = count
            if count < NOT_ANSWERING_LIMIT:
                continue
            self._not_answering[address] = time.monotonic()
            description = self._module_description(address)
            _LOGGER.warning(
                "Nikobus module %s (%s) has not answered a state read since startup while "
                "the rest of the bus does — polled once an hour from now on",
                address,
                description,
            )
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                f"{ISSUE_MODULE_NOT_ANSWERING}_{address.lower()}",
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_MODULE_NOT_ANSWERING,
                translation_placeholders={"address": address, "description": description},
            )

    def _module_description(self, address: str) -> str:
        for modules in (self.dict_module_data or {}).values():
            if isinstance(modules, dict):
                for stored, data in modules.items():
                    if str(stored).upper() == address and isinstance(data, dict):
                        return str(data.get("description") or address)
        return address

    @staticmethod
    def _module_groups(module_data: Any) -> tuple[int, ...]:
        """The output groups a module answers for: 1, and 2 past six channels."""
        channels = module_data.get("channels", []) if isinstance(module_data, dict) else []
        return (1,) if len(channels) <= 6 else (1, 2)

    def _silent_groups(
        self, modules_dict: dict[str, Any], since: float
    ) -> dict[str, tuple[int, ...]]:
        """``address -> groups`` of ``modules_dict`` not heard from since ``since``."""
        silent: dict[str, tuple[int, ...]] = {}
        for address, module_data in modules_dict.items():
            normalized = str(address).upper()
            groups = tuple(
                g
                for g in self._module_groups(module_data)
                if self._state_seen_at.get((normalized, g), float("-inf")) <= since
            )
            if groups:
                silent[normalized] = groups
        return silent

    def has_feedback_key(self, address: str, channel: int, module_type: str = "switch_module") -> bool:
        """Whether a channel is driven by pressing its feedback key."""
        api = self.api
        return bool(api is not None and api.has_feedback_key(module_type, address, channel))

    @callback
    def async_module_state_read(self, address: str, channel: int) -> None:
        """The library has just read this channel's group into the buffer.

        Wakes the module's entities, which drop their optimistic state
        and show what the module reported, and marks the group heard
        (the safety poll then leaves it alone) — but only when the
        library actually got an answer: it falls back to a direct write
        when the module does not answer its read, and a module that is
        still silent must not clear its back-off or Repair issue.
        """
        group = 1 if int(channel) <= 6 else 2
        command = self.nikobus_command
        age = command.group_state_age(address, group) if command is not None else None
        if age is not None and age <= RECENT_ANSWER_S:
            self._note_state_seen(address, group)
        async_dispatcher_send(self.hass, operation_signal(address))

    async def async_refresh_module(
        self, address: str, group: int | None = None, *, channel: int | None = None
    ) -> bool:
        """Read one output module's state now: one group, or all of them.

        ``group`` names it directly; ``channel`` picks the group that
        channel is in. Returns ``False`` when ``address`` is not a polled
        output module (a button, an audio module), and nothing is sent.
        """
        normalized = str(address or "").upper()
        if not normalized or self.nikobus_command is None:
            return False
        for module_type in MODULE_TYPES:
            modules = self.dict_module_data.get(module_type) or {}
            for stored, module_data in modules.items():
                if str(stored).upper() != normalized:
                    continue
                groups = self._module_groups(module_data)
                wanted: int | None = None
                if group is not None:
                    wanted = int(group)
                elif channel is not None:
                    wanted = 1 if int(channel) <= 6 else 2
                if wanted is not None:
                    groups = tuple(g for g in groups if g == wanted) or groups[:1]
                _LOGGER.debug("Reading module %s group(s) %s on request", normalized, groups)
                await self._refresh_module_type(
                    {normalized: module_data}, groups_by_address={normalized: groups}
                )
                return True
        return False

    # ------------------------------------------------------------------
    # Connect / setup
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        """Establish connection and initialize all Nikobus components."""
        try:
            await self.nikobus_connection.connect()
        except NikobusConnectionError as err:
            _LOGGER.error("Failed to connect to Nikobus: %s", err)
            raise
        self._surface_device_probe()

        try:
            # Module data lives in .storage/nikobus.modules. Boot loads
            # the persisted store as-is; it does not import inventory
            # from the legacy ``nikobus_module_config.json`` /
            # ``nikobus_button_config.json`` files. Those are consulted
            # only by the explicit "Discover modules" action as the
            # PC-Link fallback (see ``start_pc_link_inventory``).
            await self.module_storage.async_load()
            self._rebuild_dict_module_data()

            self.dict_button_data = await self.button_storage.async_load()
            await self.cf_storage.async_load()
            await self.programming.async_load()

            # 3.0.0: the legacy friendly-name overlay (importing entity
            # names from nikobus_module_config.json / nikobus_button_config.json
            # on every boot) has been removed — entity names are managed in
            # Home Assistant and preserved across reloads. The files are still
            # consulted only as the inventory fallback for installs without a
            # PC-Link (start_pc_link_inventory → _apply_manual_inventory_as_fallback).
            # Warn if they're still present so users know the name-import no
            # longer happens.
            await self._warn_if_legacy_config_files_present()

            self.dict_scene_data = await self.nikobus_config.load_json_data(
                "nikobus_scene_config.json", "scene"
            )

            # 1. Create actuator and discovery (needed before listener)
            self.nikobus_actuator = NikobusActuator(
                self.hass, self, self.dict_button_data, self.module_storage.data
            )
            self.nikobus_discovery = NikobusDiscovery(
                self,
                config_dir=self.hass.config.config_dir,
                create_task=self.hass.async_create_task,
                button_data=self.dict_button_data,
                on_button_save=self.button_storage.async_save,
                module_data=self.module_storage.data,
                on_module_save=self.async_on_module_save,
                on_progress=self._handle_discovery_progress,
            )
            self.nikobus_discovery.on_discovery_finished = self._handle_discovery_finished

            # 2. Create listener with a single event_callback and feedback_callback
            self.nikobus_listener = NikobusEventListener(
                self.nikobus_connection,
                self._event_callback,
                feedback_callback=self._feedback_callback,
                has_feedback_module=self._has_feedback_module,
            )
            self.nikobus_listener.on_connection_lost = self._handle_connection_lost

            # 3. Create command handler — shares the coordinator's state buffer
            self.nikobus_command = NikobusCommandHandler(
                self.nikobus_connection,
                self.nikobus_listener,
                module_states=self._module_states,
            )
            self._initialize_module_states()

            # 4. Create the high-level API
            self.api = NikobusAPI(self.nikobus_command, self.dict_module_data)
            # The configured repeat count applies to every press the API
            # sends — a feedback key included — not only from the first
            # press Home Assistant sends itself.
            try:
                self.api.press_repeat = max(1, int(self._press_repeat))
            except (TypeError, ValueError):
                self.api.press_repeat = DEFAULT_PRESS_REPEAT

            self._apply_write_guard()
            await self.nikobus_command.start()
            await self.nikobus_listener.start()
            self._last_connected = datetime.now(UTC)

        except NikobusDataError:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as err:
            _LOGGER.exception("Failed to initialize Nikobus components")
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="initialization_error",
                translation_placeholders={"error": str(err)},
            ) from err

    def _initialize_module_states(self) -> None:
        """Pre-allocate state buffers for all configured modules."""
        for modules in self.dict_module_data.values():
            module_items = modules.items() if isinstance(modules, dict) else (
                (m.get("address"), m) for m in modules if isinstance(m, dict)
            )
            for address, info in module_items:
                if address:
                    addr_upper = str(address).upper()
                    if addr_upper not in self._module_states:
                        self._module_states[addr_upper] = bytearray(12)

    # ------------------------------------------------------------------
    # Listener callbacks
    # ------------------------------------------------------------------

    async def _event_callback(self, message: str) -> None:
        """Route non-feedback bus events (buttons, ACKs, discovery frames)."""
        _LOGGER.debug("Bus event frame %s", message)
        if message.startswith("#N"):
            # Extract the 6-char address after the "#N" prefix
            if self.nikobus_actuator and len(message) >= 8:
                await self.nikobus_actuator.handle_button_press(message[2:8])
        elif message.startswith(DEVICE_ADDRESS_INVENTORY):
            # $18 inventory frame — only reaches here if library forwards it
            await self._inventory_callback(message, self.discovery_running)
        elif any(message.startswith(p) for p in DEVICE_INVENTORY_ANSWER):
            # $2E/$1E discovery response — only reaches here if library forwards it
            await self._discovery_frame_callback(message)

    async def _feedback_callback(self, group: int, message: str) -> None:
        """Process a $1C feedback frame: update state buffer + fire HA event."""
        try:
            # $1C frame format: $1C<addr_lo><addr_hi><crc16_2bytes><state_12hex><crc8_2bytes>
            # address bytes at [3:7], byte-swapped; state at [9:21]
            addr_raw = message[3:7]
            address = (addr_raw[2:] + addr_raw[:2]).upper()

            if len(message) >= 21:
                state_hex = message[9:21]
                start = 0 if group == 1 else 6
                _LOGGER.debug(
                    "Feedback frame for module %s group %d — outputs %s",
                    address,
                    group,
                    state_hex,
                )
                # Stored through the command handler, which lays the
                # writes still waiting for their frame back on top: a
                # frame pushed just before a write must not undo it.
                # A group beyond the module's buffer (group 2 on a
                # six-output module) is dropped, not written.
                if self.nikobus_command is not None:
                    self.nikobus_command.apply_group_state(address, group, state_hex)
                else:
                    buf = self._module_states.setdefault(address, bytearray(12))
                    if start + 6 <= len(buf):
                        buf[start : start + 6] = bytes.fromhex(state_hex)
                self._note_state_seen(address, group)

                # Resolve any pending get_output_state future immediately
                if self.nikobus_command:
                    self.nikobus_command.resolve_pending_get(address, group, state_hex)
                self._surface_feedback_port()

            await self.async_event_handler(
                "nikobus_refreshed",
                {"impacted_module_address": address, "impacted_module_group": group},
            )
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - defensive: callback must never kill the listener
            _LOGGER.error("Feedback callback failed: %s", err)

    async def _inventory_callback(self, message: str, discovery_active: bool) -> None:
        """Route $18 frames.

        During discovery they are inventory answers for the engine.
        Outside discovery a $18 frame is a query reply (module status,
        EEPROM CRC) that the command layer already consumed from the
        response queue — nothing to route, so it is only logged.
        """
        if not self.nikobus_discovery or not discovery_active:
            _LOGGER.debug("Status frame outside discovery: %s", message)
            return
        if self.inventory_query_type == InventoryQueryType.PC_LINK:
            self.nikobus_discovery.handle_device_address_inventory(message)
            return
        # Module stage. The only $18 frames here are replies to the
        # engine's own module-status queries (already consumed from the
        # response queue) and all-FF trailers. Starting a module
        # discovery from one — as the legacy "module button pressed"
        # path did — re-scanned the module under its byte-swapped wire
        # address and blocked the command queue for the real scan.
        _LOGGER.debug("Status frame during module scan ignored: %s", message)

    async def _discovery_frame_callback(self, message: str) -> None:
        """Route $2E/$1E discovery response frames."""
        if not self.nikobus_discovery or not self.discovery_running:
            return
        if self.inventory_query_type == InventoryQueryType.MODULE:
            # Progress tracking is driven by the library's on_progress
            # callback (0.3.5+). Here we only forward the raw frame.
            await self.nikobus_discovery.parse_module_inventory_response(message)
            return

        # PC Link inventory response. nikobus-connect 0.5.13+ stops the
        # sweep itself on the first all-FF response (matching what Niko's
        # PC software does), so the previous HA-side
        # "3-consecutive-empty-blocks" early-stop is redundant and was
        # removed. The per-module Stage-2 register scan has its own
        # consecutive-give-up logic in the library and is unrelated.
        # Any PC-Link response proves PC-Link is alive — flag for the
        # step-1 probe so it can stop waiting and commit to the PC-Link
        # path instead of timing out and falling back to manual files.
        self._pclink_first_response_event.set()
        await self.nikobus_discovery.parse_inventory_response(message)

        # Count this frame toward the PC Link progress bar — but ONLY
        # while we're actually in the inventory sub-phase. The same
        # ``$2E`` frames keep flowing during the library's identity
        # phase (96 reads x N modules); counting them here would fight
        # the authoritative per-module counters the library's
        # on_progress emits write between frames.
        if self.discovery_sub_phase == DISCOVERY_SUB_PHASE_INVENTORY:
            self.discovery_registers_done = min(
                self.discovery_registers_total,
                self.discovery_registers_done + 1,
            )
        elif (
            self.discovery_sub_phase == DISCOVERY_SUB_PHASE_IDENTITY
            and self.discovery_identity_expected
        ):
            # Identity bar is driven from RESPONSES, not the library's
            # queued-command emits (which all fire in <1s). Each $2E
            # answer here is one completed register read; advancing the
            # bar as they arrive makes it track the real ~25s scan
            # instead of racing to 99% and freezing.
            self.discovery_identity_responses = min(
                self.discovery_identity_expected,
                self.discovery_identity_responses + 1,
            )
            self._update_discovery_state(
                phase=DISCOVERY_PHASE_PC_LINK,
                message=(
                    f"Identifying modules — {self.discovery_identity_responses}"
                    f"/{self.discovery_identity_expected} reads"
                ),
            )
        # Only own the status message while we're ACTUALLY in the
        # PC-Link inventory sub-phase. ``parse_inventory_response`` also
        # receives the per-register ``$2E`` frames during the library's
        # identity phase (96 reads × N modules), and writing the "PC
        # Link inventory: X/Y" message here would overwrite the
        # "Identifying modules (i/N)…" message that
        # ``_handle_discovery_progress`` just wrote — making the user
        # think discovery is still in inventory long after it's moved on.
        if self.discovery_sub_phase == DISCOVERY_SUB_PHASE_INVENTORY:
            devices_found = len(getattr(self.nikobus_discovery, "discovered_devices", {}) or {})
            self._update_discovery_state(
                phase=DISCOVERY_PHASE_PC_LINK,
                message=(
                    f"PC-Link inventory: {self.discovery_registers_done}/"
                    f"{self.discovery_registers_total} registers, "
                    f"{devices_found} device(s) found"
                ),
            )

    # ------------------------------------------------------------------
    # Phase-aware progress (consumes nikobus-connect 0.3.5+ on_progress)
    # ------------------------------------------------------------------

    _SUB_TO_LEGACY_PHASE: ClassVar[dict[str, str]] = {
        DISCOVERY_SUB_PHASE_IDLE: DISCOVERY_PHASE_IDLE,
        DISCOVERY_SUB_PHASE_INVENTORY: DISCOVERY_PHASE_PC_LINK,
        DISCOVERY_SUB_PHASE_IDENTITY: DISCOVERY_PHASE_PC_LINK,
        DISCOVERY_SUB_PHASE_REGISTER_SCAN: DISCOVERY_PHASE_MODULE_SCAN,
        DISCOVERY_SUB_PHASE_FINALIZING: DISCOVERY_PHASE_MODULE_SCAN,
        DISCOVERY_SUB_PHASE_PROBING: DISCOVERY_PHASE_PC_LINK,
        DISCOVERY_SUB_PHASE_FINISHED: DISCOVERY_PHASE_FINISHED,
        DISCOVERY_SUB_PHASE_ERROR: DISCOVERY_PHASE_ERROR,
    }

    async def _handle_discovery_progress(self, progress: Any) -> None:
        """Consume a ``DiscoveryProgress`` event emitted by nikobus-connect.

        ``progress`` is a ``nikobus_connect.discovery.DiscoveryProgress``
        dataclass. Fields used here:

        - ``phase``: one of ``"inventory"``, ``"identity"``,
          ``"register_scan"``, ``"finalizing"``.
        - ``module_address`` / ``module_index`` / ``module_total``:
          current module + queue position.
        - ``register_total``: cumulative target for the current module
          across all scan passes (0.16.1+). 48 for the vendor plan
          on output modules + PC-Logic; 93 for PC-Link.
        - ``registers_sent``: cumulative count already sent for the
          current module. The right value for the per-module
          progress numerator under the vendor scan plan, since the
          plan reads non-contiguous bytes across multiple passes and
          ``register`` jumps around (e.g. 0x09 → 0x3E → 0x70).
        - ``pass_index`` / ``pass_total``: 1-based pass position
          within the module's plan (e.g. 2/3 for the vendor plan
          link-table pass). 0 outside scans.
        - ``sub_byte``: wire sub-byte of the current pass.
        - ``register``: current byte being read; surfaced for
          diagnostic display but NOT used as the progress numerator.
        - ``decoded_records``: running cumulative across the run.

        Exceptions raised here are swallowed — the library treats this
        callback as fire-and-forget and must not be stalled by UI plumbing.
        """
        try:
            sub_phase = str(getattr(progress, "phase", "") or DISCOVERY_SUB_PHASE_IDLE)
            legacy_phase = self._SUB_TO_LEGACY_PHASE.get(
                sub_phase, self.discovery_phase
            )

            # On sub-phase transition, zero out the register counters
            # so the FIRST emit of the new phase doesn't display the
            # previous phase's totals (e.g. identity's 96/96 leaking
            # into the first register-scan emit). nikobus-connect
            # 0.19.1 also resets these library-side; this is a
            # defence-in-depth so older lib versions get the same
            # behaviour.
            if (
                sub_phase != self.discovery_sub_phase
                and sub_phase != DISCOVERY_SUB_PHASE_INVENTORY
            ):
                # Entering INVENTORY is excluded: start_pc_link_inventory
                # seeds registers_total (≈92) for the frame-callback's
                # per-frame counter, and zeroing the total here would
                # pin that counter at min(0, …) for the whole phase.
                self.discovery_registers_done = 0
                self.discovery_registers_total = 0

            module_address = getattr(progress, "module_address", None)
            module_index = int(getattr(progress, "module_index", 0) or 0)
            module_total = int(getattr(progress, "module_total", 0) or 0)
            register = getattr(progress, "register", None)
            register_total = int(getattr(progress, "register_total", 0) or 0)
            # New 0.16.1 fields — fall back to the legacy (register -
            # 0x10 + 1) calculation when the library doesn't supply
            # them (older lib versions, forensic-mode scans).
            registers_sent = int(getattr(progress, "registers_sent", 0) or 0)
            pass_index = int(getattr(progress, "pass_index", 0) or 0)
            pass_total = int(getattr(progress, "pass_total", 0) or 0)
            sub_byte = getattr(progress, "sub_byte", None)
            decoded_records = int(getattr(progress, "decoded_records", 0) or 0)

            if registers_sent:
                registers_done = registers_sent
            elif register is not None and register_total:
                # Pre-0.16.1 fallback: assume contiguous registers
                # from 0x10. Wrong under the vendor plan but harmless
                # for legacy callers that bypass the plan.
                try:
                    cur = int(register)
                    registers_done = max(0, cur - 0x10 + 1)
                except (TypeError, ValueError):
                    registers_done = 0
            else:
                registers_done = 0

            if sub_phase == DISCOVERY_SUB_PHASE_INVENTORY:
                message = "PC-Link inventory: enumerating bus addresses…"
            elif sub_phase == DISCOVERY_SUB_PHASE_IDENTITY:
                message = (
                    f"Identifying modules ({module_index}/{module_total})…"
                    if module_total
                    else "Identifying modules…"
                )
            elif sub_phase == DISCOVERY_SUB_PHASE_REGISTER_SCAN:
                if module_address:
                    base = (
                        f"Scanning module {module_address} "
                        f"({module_index}/{module_total})"
                    )
                    # 0.16.1+ surfaces the vendor scan plan's
                    # multi-pass structure — include the pass position
                    # so users see "we're in pass 2/3, not stuck on
                    # one band" during the ~1 s pause between passes.
                    if pass_total > 1 and pass_index:
                        sub_label = f" sub={sub_byte}" if sub_byte else ""
                        base += f" — pass {pass_index}/{pass_total}{sub_label}"
                    if register_total:
                        base += (
                            f" — {registers_done}/{register_total} regs "
                            f"({decoded_records} records)"
                        )
                    else:
                        base += f" ({decoded_records} records)"
                    message = base
                else:
                    message = f"Scanning modules ({module_index}/{module_total})"
            elif sub_phase == DISCOVERY_SUB_PHASE_FINALIZING:
                message = f"Merging {decoded_records} discovered records…"
            else:
                message = self.discovery_status_message

            self.discovery_sub_phase = sub_phase
            self.discovery_decoded_records = decoded_records
            self.discovery_register_current = (
                int(register) if register is not None else None
            )
            if sub_phase == DISCOVERY_SUB_PHASE_INVENTORY:
                # The library emits inventory progress ONCE, as a single
                # unit of work (register_total=1, registers_sent=1).
                # Writing that through would clobber the live 0..92
                # frame counter ``_discovery_frame_callback`` maintains —
                # the inventory bar then pinned at "1/1" for the whole
                # phase (and the frame counter froze on min(total=1, ..)).
                # The frame callback owns the counters for this phase;
                # only take the phase/message here.
                self._update_discovery_state(
                    phase=legacy_phase,
                    message=message,
                )
                return
            if sub_phase == DISCOVERY_SUB_PHASE_IDENTITY:
                # Same problem as inventory, worse: the library queues all
                # N×96 identity reads up front and emits progress per
                # QUEUED command, so module_index / registers_sent race to
                # the end in <1s while the bus scan takes ~25s. Don't let
                # those counters drive the bar — capture the expected
                # total (N×96) and let ``_discovery_frame_callback`` advance
                # it from real $2E answers. Keep modules_total for display.
                if module_total and register_total:
                    self.discovery_identity_expected = max(
                        self.discovery_identity_expected,
                        module_total * register_total,
                    )
                self.discovery_modules_total = module_total
                self._update_discovery_state(
                    phase=legacy_phase,
                    message="Identifying modules…",
                )
                return
            # The library's ``register_total`` is now the cumulative
            # per-module target under the vendor plan (48 for output
            # modules + PC-Logic, 93 for PC-Link, 112 with broad_scan).
            # No HA-side capping needed — the library reports the
            # real targets accurately. Keep the 240 fallback for
            # forensic / legacy paths where register_total is 0.
            effective_register_total = register_total or 240
            self._update_discovery_state(
                phase=legacy_phase,
                message=message,
                current_module=module_address if module_address else None,
                modules_done=max(0, module_index - 1),
                modules_total=module_total,
                registers_done=registers_done,
                registers_total=effective_register_total,
            )
        except Exception as err:  # noqa: BLE001 # pragma: no cover - defensive
            _LOGGER.debug("Discovery progress handler failed: %s", err)

    # ------------------------------------------------------------------
    # Data update
    # ------------------------------------------------------------------

    async def _async_update_data(self) -> None:
        """Refresh latest data from the Nikobus system via polling.

        Total-blackout auto-recovery: if every poll in a single cycle
        fails (every output module times out), the bus is silent —
        most likely PC-Link / FTDI idle sleep after the 120 s gap
        between polls (issue #337). Trigger the same reconnect path
        the user used to manually invoke (close + reopen + handshake)
        so the integration self-heals.
        """
        if self.discovery_running:
            return
        # With a Feedback Module this runs on the safety-poll timer and
        # reads only the module groups that have been silent for a whole
        # interval: an output the Feedback Module does not track, or one
        # a PC-Logic switched without a press the integration could
        # attribute. A tracked group reports on the Feedback Module's own
        # rhythm and is never asked — per group, since the module pushes
        # one group at a time. The first refresh, with nothing heard yet,
        # reads everything — the initial sync as before.
        silent_since: float | None = None
        if self._has_feedback_module:
            silent_since = time.monotonic() - FEEDBACK_SAFETY_POLL_S
        polled = 0
        failures = 0
        failed_modules: set[str] = set()
        try:
            for module_type in MODULE_TYPES:
                modules = self.dict_module_data.get(module_type)
                if not modules:
                    continue
                modules = self._skip_backed_off(modules)
                if not modules:
                    continue
                groups_by_address: dict[str, tuple[int, ...]] | None = None
                if silent_since is not None:
                    groups_by_address = self._silent_groups(modules, silent_since)
                    if not groups_by_address:
                        continue
                    _LOGGER.debug(
                        "Feedback-Module safety poll — %d %s silent for %ds: %s",
                        len(groups_by_address),
                        module_type,
                        FEEDBACK_SAFETY_POLL_S,
                        ", ".join(
                            f"{a} g{'+'.join(str(g) for g in gs)}"
                            for a, gs in sorted(groups_by_address.items())
                        ),
                    )
                polled_n, failed_n = await self._refresh_module_type(
                    modules,
                    groups_by_address=groups_by_address,
                    failed_modules=failed_modules,
                )
                polled += polled_n
                failures += failed_n
            return
        except NikobusDataError as err:
            _LOGGER.error("Failed to fetch Nikobus data: %s", err)
            raise UpdateFailed(f"Data refresh failed: {err}") from err
        finally:
            self._account_unanswered(failed_modules)
            # A cycle in which every read failed means the bus went quiet
            # only if a module that has answered before is among them: a
            # cycle made of modules that never answered (one absent module
            # alone in a Feedback-Module safety poll) says nothing about
            # the bus, and reconnecting for it dropped a healthy link.
            # And not while anything else on the bus was heard recently:
            # a Feedback-Module safety poll often reads a single group, so
            # one timeout there must not count as a silent bus.
            if (
                polled > 0
                and failures == polled
                and not self._stopping
                and any(self._module_heard(address) for address in failed_modules)
                and not self._bus_alive(failed_modules)
            ):
                _LOGGER.warning(
                    "Nikobus poll cycle: %d/%d commands timed out — "
                    "bus silent. Triggering reconnect (issue #337).",
                    failures,
                    polled,
                )
                # Background task — don't block the coordinator's
                # refresh-cycle slot. ``_handle_connection_lost`` is
                # idempotent (no-op if a reconnect task is already
                # running) so retry-storms are prevented.
                self.hass.async_create_background_task(
                    self._handle_connection_lost(),
                    name="nikobus_blackout_recovery",
                )

    async def _refresh_module_type(
        self,
        modules_dict: dict[str, Any],
        groups_by_address: dict[str, tuple[int, ...]] | None = None,
        failed_modules: set[str] | None = None,
    ) -> tuple[int, int]:
        """Poll each module, return (polled, failed) counts.

        ``groups_by_address`` restricts the read to those modules and
        those groups (the safety poll's silent ones); ``None`` reads
        every group of every module.

        Per-module / per-group timeouts are still swallowed (logged
        as ERROR) so a single transient failure doesn't block other
        modules from refreshing in the same cycle. The aggregate
        counts roll up to ``_async_update_data`` for blackout
        detection.
        """
        polled = 0
        failed = 0
        for address, module_data in modules_dict.items():
            normalized = str(address).upper()
            groups = self._module_groups(module_data)
            if groups_by_address is not None:
                wanted = groups_by_address.get(normalized)
                if not wanted:
                    continue
                groups = tuple(g for g in groups if g in wanted)

            changed = False
            for g in groups:
                polled += 1
                try:
                    state_hex = await self.nikobus_command.get_output_state(normalized, g) or ""
                    if state_hex and len(state_hex) >= 12:
                        before = bytes(self.nikobus_command.get_bytearray_group_state(normalized, g))
                        self.nikobus_command.apply_group_state(normalized, g, state_hex)
                        if bytes(self.nikobus_command.get_bytearray_group_state(normalized, g)) != before:
                            changed = True
                        self._note_state_seen(normalized, g)
                    else:
                        failed += 1
                        if failed_modules is not None:
                            failed_modules.add(normalized)
                except asyncio.CancelledError:
                    raise
                except Exception as err:  # noqa: BLE001 - defensive: per-group failures are counted, not fatal
                    failed += 1
                    if failed_modules is not None:
                        failed_modules.add(normalized)
                    # Per-group failures are noise on installs that
                    # hit periodic bus-silent windows (issue #337) —
                    # they show up as N separate ERROR entries in
                    # HA's System Log panel even though the aggregate
                    # WARNING "Nikobus poll cycle: N/N commands timed
                    # out — bus silent. Triggering reconnect." in
                    # ``_async_update_data`` already conveys the
                    # actionable signal. Keep individual failures at
                    # DEBUG for log-trace diagnostics; the WARNING +
                    # the subsequent "scheduling reconnect" line are
                    # what the user needs to see.
                    _LOGGER.debug(
                        "Error refreshing %s group %d: %s", normalized, g, err
                    )

            # Only wake this module's entities when its state actually
            # changed. The coordinator's own post-poll ``async_update_
            # listeners`` still re-renders everything (cheaply, since
            # entities diff before writing), so an unchanged module needs
            # no targeted dispatch — which on a quiet bus is every module.
            if changed:
                await self.async_event_handler(
                    "nikobus_refreshed",
                    {"impacted_module_address": normalized},
                )
        return polled, failed

    # ------------------------------------------------------------------
    # State buffer accessors (delegate to library or direct buffer access)
    # ------------------------------------------------------------------

    @callback
    def get_bytearray_state(self, address: str, channel: int) -> int:
        """Return raw byte state for a channel (1-based)."""
        buf = self._module_states.get(address.upper())
        if buf and 0 < channel <= len(buf):
            return buf[channel - 1]
        return 0

    @callback
    def get_bytearray_group_state(self, address: str, group: int) -> bytearray:
        """Return 6-byte group state.

        Callers expect a fixed-length 6-byte response. The library's
        ``get_bytearray_group_state`` returns the raw slice, which
        comes back empty for a group whose end position exceeds the
        module's buffer length (e.g. group 2 on a 6-output module).
        Pad to six zero bytes in that case so the caller always sees
        the same shape regardless of module size.
        """
        if self.nikobus_command:
            result = self.nikobus_command.get_bytearray_group_state(
                address, int(group)
            )
            if len(result) < 6:
                return bytearray(6)
            return result
        return bytearray(6)

    @callback
    def set_bytearray_state(self, address: str, channel: int, value: int) -> None:
        """Update a single channel in the state buffer."""
        if self.nikobus_command:
            self.nikobus_command.set_bytearray_state(address, channel, value)

    def set_bytearray_group_state(
        self, address: str, group: int | str, value: str
    ) -> None:
        """Update a group in the state buffer from a hex string.

        ``group`` accepts an int (1/2) or the string forms ("1"/"2") the
        actuator routes by; it is normalised with ``int(group)`` below.

        Out-of-range group writes are silently ignored. Without this
        guard, a slice assignment like ``buf[6:12] = ...`` against a
        6-byte buffer would extend it to 12 bytes — silently
        promoting a 6-output module to 12 outputs in the state
        store, which downstream consumers (channel iteration,
        diagnostics) interpret as real channels.
        """
        addr_upper = address.upper()
        buf = self._module_states.get(addr_upper)
        if buf is None:
            return
        start = 0 if int(group) == 1 else 6
        if start + 6 > len(buf):
            return
        padded = (value or "")[:12].ljust(12, "0")
        # Through the command handler when there is one: an answer read
        # after a press lands with any write still on its way laid back
        # on top (nikobus-connect 0.56.1), like a pushed frame does.
        if self.nikobus_command is not None:
            if not self.nikobus_command.apply_group_state(addr_upper, int(group), padded):
                return
        else:
            try:
                buf[start : start + 6] = bytes.fromhex(padded)[:6]
            except (ValueError, IndexError):
                return
        self._note_state_seen(addr_upper, int(group))

    # ------------------------------------------------------------------
    # Module metadata helpers
    # ------------------------------------------------------------------

    def get_module_channel_count(self, module_id: str) -> int:
        """Return the channel count for a module (from config)."""
        hit = find_module(self.module_storage.data, module_id)
        if hit is None:
            return 0
        channels = hit[1].get("channels")
        return len(channels) if isinstance(channels, list) else 0

    @property
    def has_known_output_modules(self) -> bool:
        """True if at least one output-capable module is known.

        Gates the full module scan: without any known output modules the
        scan has nothing to walk. A PC Link inventory (or a migration
        from the legacy config file) must run first to populate storage.
        """
        return any(
            isinstance(mods, dict) and mods
            for m_type, mods in self.dict_module_data.items()
            if m_type in MODULE_TYPES and m_type not in NON_OUTPUT_MODULE_TYPES
        )

    def get_module_type(self, module_id: str) -> str | None:
        """Return the hardware type of the specified module."""
        hit = find_module(self.module_storage.data, module_id)
        return hit[1].get("module_type") if hit else None

    def get_button_channels(self, button_address: str) -> int | None:
        """Return the operation-point count for a physical button address.

        Called by nikobus-connect decoders to derive the push-button (bus)
        address from the physical device address found in module firmware.
        Looks up the top-level ``channels`` field on the physical entry
        (schema v2).
        """
        normalized = (button_address or "").upper()
        phys = (self.dict_button_data or {}).get("nikobus_button", {}).get(normalized)
        if isinstance(phys, dict):
            ch = phys.get("channels")
            if isinstance(ch, int) and ch > 0:
                return ch
        return None

    # ------------------------------------------------------------------
    # Discovery link helpers (wall button parents + controlled_by index)
    # ------------------------------------------------------------------

    def get_wall_button_info(self, bus_address: str) -> dict[str, Any] | None:
        """Return the physical-button record a soft button (bus address) belongs to.

        Shape: ``{type, model, address, channels, key}``. Returns ``None`` when
        the bus address is not part of any discovered physical button.
        """
        hit = find_operation_point(self.dict_button_data, bus_address)
        if hit is None:
            return None
        physical_addr, key_label, _op_point = hit
        phys = (self.dict_button_data or {}).get("nikobus_button", {}).get(physical_addr)
        if not isinstance(phys, dict):
            return None
        return {
            "type": phys.get("type"),
            "model": phys.get("model"),
            "address": physical_addr,
            "channels": phys.get("channels"),
            "key": key_label,
            "status": phys.get("status"),
        }

    def get_button_context(
        self, bus_address: str
    ) -> tuple[str, str, dict[str, Any], dict[str, Any] | None] | None:
        """Return ``(physical_addr, key_label, op_point, phys)`` for the
        button op-point at ``bus_address``, or ``None``. Lets callers
        build the button's display name without re-walking the store."""
        hit = find_operation_point(self.dict_button_data, bus_address)
        if hit is None:
            return None
        physical_addr, key_label, op_point = hit
        phys = (self.dict_button_data or {}).get("nikobus_button", {}).get(physical_addr)
        return physical_addr, key_label, op_point, (phys if isinstance(phys, dict) else None)

    def get_button_linked_outputs(self, bus_address: str) -> list[dict[str, Any]]:
        """Return flattened output links for a soft button (bus address).

        Each item: ``{module_address, channel, mode, t1, t2}``.
        """
        hit = find_operation_point(self.dict_button_data, bus_address)
        if hit is None:
            return []
        _physical_addr, _key_label, op_point = hit
        flattened: list[dict[str, Any]] = []
        for link in op_point.get("linked_modules") or []:
            if not isinstance(link, dict):
                continue
            module_address = link.get("module_address")
            for out in link.get("outputs") or []:
                if not isinstance(out, dict):
                    continue
                flattened.append({
                    "module": self.address_label(module_address),
                    "module_address": module_address,
                    "channel": out.get("channel"),
                    "mode": out.get("mode"),
                    "t1": out.get("t1"),
                    "t2": out.get("t2"),
                })
        return flattened

    def address_label(self, address: Any) -> str:
        """Return ``"Friendly Name (ADDRESS)"`` for a module / button bus
        address, from the HA device registry (so user renames are
        reflected), falling back to the bare uppercase address. Lets
        attributes show a human name while keeping the address for
        reference."""
        if not address:
            return ""
        addr = str(address).upper()
        if self.hass is not None:
            entry = getattr(self, "config_entry", None)
            device = dr.async_get(self.hass).async_get_device_by_identifier(
                (DOMAIN, addr), str(getattr(entry, "entry_id", "") or "")
            )
            if device is not None:
                name = device.name_by_user or device.name
                if name and name.upper() != addr and addr not in name.upper():
                    return f"{name} ({addr})"
        return addr

    def get_scene_for_address(self, bus_address: Any) -> dict[str, Any] | None:
        """Return the classified CF/scene record an address triggers, or
        ``None`` — used to cross-reference a button with the scene it fires.

        A scene can have several trigger addresses (one Central Function,
        many inputs). The store is keyed on the canonical address, so we
        match the canonical key first and then any address listed in a
        scene's ``triggered_by``."""
        if self.cf_storage is None or not bus_address:
            return None
        addr = str(bus_address).upper()
        scenes = self.cf_storage.data.get("nikobus_cf", {})
        cf = scenes.get(addr)
        if isinstance(cf, dict):
            return cf
        for cf in scenes.values():
            if isinstance(cf, dict) and addr in (cf.get("triggered_by") or []):
                return cf
        return None

    def get_controlled_by(self, module_address: str, channel: int) -> list[dict[str, Any]]:
        """Return the buttons that trigger a given ``(module_address, channel)``."""
        if self._controlled_by_index is None:
            self._controlled_by_index = build_controlled_by_index(self.dict_button_data)
        return self._controlled_by_index.get(
            (str(module_address).upper(), int(channel)), []
        )

    def invalidate_controlled_by_index(self) -> None:
        """Drop the cached controlled-by index — call after discovery updates."""
        self._controlled_by_index = None

    def resolve_cover_operation_time(
        self, module_id: str, channel: int, direction: str
    ) -> float | None:
        """Travel time for a shutter channel, or ``None`` when unknown.

        A value the user set on the channel wins. When the channel
        carries nothing, or still carries the flat ``30`` that discovery
        used to write into every roller channel, the run time programmed
        into the module's own roller links is used — that is how long
        the module actually keeps the relay engaged, so it is the
        physical truth for the position model. ``None`` means neither
        source knows and the caller should apply its own fallback.
        """
        hit = find_module(self.module_storage.data, module_id)
        if hit is None or hit[1].get("module_type") != "roller_module":
            return None
        configured: float | None = None
        try:
            ch = hit[1].get("channels", [])[int(channel) - 1]
            ot = ch.get(f"operation_time_{direction}")
            if ot and float(ot) > 0:
                configured = float(ot)
        except (IndexError, ValueError, KeyError, TypeError):
            configured = None
        if configured is not None and configured != DEFAULT_COVER_OPERATION_TIME:
            return configured
        programming = getattr(self, "programming", None)
        programmed = (
            programming.link_run_time(module_id, int(channel), direction)
            if programming is not None
            else None
        )
        if programmed is not None:
            return programmed
        return configured

    def get_cover_operation_time(
        self, module_id: str, channel: int, direction: str = "up", default: float = 30.0
    ) -> float:
        """:meth:`resolve_cover_operation_time` with a caller's fallback."""
        resolved = self.resolve_cover_operation_time(module_id, channel, direction)
        return default if resolved is None else resolved

    # ------------------------------------------------------------------
    # Convenience state accessors used by entity platforms
    # ------------------------------------------------------------------

    def get_light_brightness(self, addr: str, ch: int) -> int:
        return self.get_bytearray_state(addr, ch)

    def get_switch_state(self, addr: str, ch: int) -> bool:
        return self.get_bytearray_state(addr, ch) == 0xFF

    def get_cover_state(self, addr: str, ch: int) -> int:
        return self.get_bytearray_state(addr, ch)

    def note_host_roller_write(self, address: str, channel: int) -> None:
        """Remember that Home Assistant is about to start a roller output itself.

        A scene writes the output directly. The module keeps it on until
        it is written off: a set-output has no run time, unlike a key's
        link. The output's cover entity therefore has to end the run, as
        it does for one it started, and learns here that the run is ours.
        """
        self._host_roller_writes[(address.upper(), int(channel))] = time.monotonic()

    def take_host_roller_write(self, address: str, channel: int) -> bool:
        """Whether a run now seen starting was started by Home Assistant; asked once per run."""
        noted = self._host_roller_writes.pop((address.upper(), int(channel)), None)
        return noted is not None and time.monotonic() - noted < HOST_ROLLER_WRITE_WINDOW

    # ------------------------------------------------------------------
    # Stale-inventory management
    # ------------------------------------------------------------------

    async def purge_inventory_addresses(self, addresses: list[str]) -> dict[str, list[str]]:
        """Remove the given addresses from the persisted module + button stores.

        Each address is tried as both a module-store key and a button-store
        key; whichever matches is removed. The library deliberately doesn't
        mutate storage in ``detect_stale_inventory`` — this is the
        HA-side companion that consumes the manifest after the user has
        confirmed which addresses to drop.

        Saves both stores when at least one address was removed and
        schedules a config-entry reload so platforms drop entities for
        the purged addresses and the routing cache is rebuilt. Returns a
        breakdown of what happened so the caller can report results.
        """
        normalised = [
            str(addr).strip().upper() for addr in addresses if str(addr).strip()
        ]
        modules = self.module_storage.data.setdefault("nikobus_module", {})
        buttons = self.dict_button_data.setdefault("nikobus_button", {})
        removed_modules: list[str] = []
        removed_buttons: list[str] = []
        not_found: list[str] = []

        for addr in normalised:
            hit = False
            if addr in modules:
                modules.pop(addr, None)
                removed_modules.append(addr)
                hit = True
            if addr in buttons:
                buttons.pop(addr, None)
                removed_buttons.append(addr)
                hit = True
            if not hit:
                not_found.append(addr)

        if removed_modules or removed_buttons:
            await self.module_storage.async_save()
            await self.button_storage.async_save()
            self._rebuild_dict_module_data()
            self._invalidate_routing_cache()
            # The programming checks raise per-module Repair issues and
            # clear them only for modules they still check; a purged
            # module would keep its issues until the next restart.
            for addr in removed_modules:
                for key in (
                    ISSUE_MODULE_EEPROM_ERROR,
                    ISSUE_MODULE_CRC_MISMATCH,
                    ISSUE_MODULE_TYPE_MISMATCH,
                    ISSUE_MODULE_PROGRAMMING_CHANGED,
                ):
                    ir.async_delete_issue(self.hass, DOMAIN, f"{key}_{addr.lower()}")
            # Reload so platforms drop entities for the purged addresses.
            # Schedule rather than await — matches ``_async_options_updated``.
            self.hass.async_create_task(
                self.hass.config_entries.async_reload(self.config_entry.entry_id)
            )

        return {
            "removed_modules": removed_modules,
            "removed_buttons": removed_buttons,
            "not_found": not_found,
        }

    # ------------------------------------------------------------------
    # Event / dispatcher
    # ------------------------------------------------------------------

    async def async_send_button_press(self, address: str) -> None:
        """Put a simulated button press on the bus as a short, spaced burst.

        A real Nikobus button emits its telegram repeatedly for as long
        as it's held, and modules only act on a command seen at least
        twice (the bus protocol's noise/collision guard). A single ``#N``
        frame is therefore unreliable under bus contention — the symptom
        being presses that "sometimes" do nothing. We mirror the
        reference firmware ("2 to register, 3 to be sure") by repeating
        the frame ``CONF_PRESS_REPEAT`` times (default 3) with a small
        inter-frame gap, kept short enough to read as a tap, not a hold.

        Shared by every HA-originated press: input buttons, the input
        A/B latch switch, software-scene feedback LEDs, and CF /
        light-scene activation.
        """
        if not address or self.nikobus_command is None or self.api is None:
            # No command pipeline before connect / during teardown —
            # nothing to send rather than an AttributeError.
            return
        try:
            repeats = max(1, int(self._press_repeat))
        except (TypeError, ValueError):
            repeats = DEFAULT_PRESS_REPEAT
        # One write: the repeats leave the interface back to back. Queued
        # one by one they went out 150 ms apart (the queue's pacing) with
        # other commands able to slip in between, which an impulse /
        # toggle link can count as two presses.
        self.api.press_repeat = repeats
        address = address.upper()
        actuator = self.nikobus_actuator
        if actuator is not None:
            actuator.note_press(address)

        async def _refresh_after_press() -> None:
            # The interface never relays the host's own #N, so nothing
            # would read the impacted modules: do what an inbound press
            # does, once the burst is actually on the wire.
            if actuator is not None:
                # Again: a poll answer may have landed since it was queued.
                actuator.note_press(address)
                await actuator.refresh_after_host_press(address)

        await self.api.press_button(address, completion_handler=_refresh_after_press)

    async def async_event_handler(self, event: str, data: dict[str, Any]) -> None:
        """Send an HA-originated press, or wake the impacted module's entities.

        ``ha_button_pressed`` queues the bus frame; the refresh of the
        impacted modules is scheduled by ``async_send_button_press`` once
        the frame is on the wire (the interface never relays the host's
        own press), so there's nothing to refresh here — returning avoids
        a pointless wake of every entity.
        """
        if event == "ha_button_pressed":
            await self.async_send_button_press(str(data.get("address") or ""))
            return

        if address := data.get("impacted_module_address"):
            async_dispatcher_send(self.hass, f"{DOMAIN}_update_{address}")

    # ------------------------------------------------------------------
    # Connection lost / reconnect
    # ------------------------------------------------------------------

    async def _handle_connection_lost(self) -> None:
        """Called by the listener when the connection drops, or by the
        blackout-recovery path in ``_async_update_data``.

        Coalesces concurrent calls. The current dedup check at the
        bottom (``_reconnect_task is None or done``) only prevents
        double-task-creation; it does NOT prevent ``nikobus_command.
        stop()`` from running twice mid-reconnect. That second stop
        races with the in-flight reconnect's ``connect()`` →
        ``_handshake()``, producing the visible
        ``Reconnect 1 failed: Cannot send: Not connected.`` error
        users see in HA's notification UI (issue #337).

        The race surfaces specifically when blackout-detection in
        ``_async_update_data`` triggers ``_handle_connection_lost``
        (call #1) → reconnect's fresh ``connect()`` opens a new FD →
        old listener's pending ``read()`` fails with
        ``IncompleteReadError`` → listener fires
        ``on_connection_lost`` → ``_handle_connection_lost`` (call #2)
        → second ``command.stop()`` corrupts the handshake. Coalescing
        at function entry collapses #2 into a no-op.
        """
        if self._stopping:
            return
        if self._reconnect_pending or (
            self._reconnect_task is not None and not self._reconnect_task.done()
        ):
            _LOGGER.debug(
                "Reconnect already in progress — coalescing duplicate "
                "connection-lost notification"
            )
            return
        self._reconnect_pending = True
        try:
            await self._stop_and_reconnect()
        finally:
            self._reconnect_pending = False

    async def _stop_and_reconnect(self) -> None:
        """Stop the protocol stack and start the reconnect loop."""
        _LOGGER.warning("Nikobus connection lost — scheduling reconnect")
        self.async_update_listeners()
        if self.nikobus_command:
            await self.nikobus_command.stop()
        if self.nikobus_listener:
            # Stop the listener BEFORE the reconnect runs. If we leave
            # it running, its pending ``read()`` on the old reader
            # will fire when ``connect()`` opens a new FD — the kernel
            # closes the supplanted reader and the read raises
            # ``IncompleteReadError``. The library's ``connection.read()``
            # catches that and calls ``self.disconnect()``, which sets
            # ``_is_connected = False`` on the SHARED connection object
            # mid-handshake. The handshake's next ``send()`` then
            # raises ``Cannot send: Not connected.`` and the reconnect
            # attempt fails (issue #337 follow-up to PR #341).
            #
            # In the listener-initiated path (real read error), the
            # listener has already exited via its own ``break`` and
            # ``stop()`` is a no-op. Safe in both paths.
            await self.nikobus_listener.stop()
        self._reconnect_task = self.hass.async_create_background_task(
            self._reconnect_loop(), name="nikobus_reconnect"
        )

    async def _reconnect_loop(self) -> None:
        """Reconnect via the library's backoff primitive, then restart
        the subsystems.

        nikobus-connect 0.27.0 owns the transport part (exponential
        capped backoff, handshake, cancellation) and the per-connection
        state clearing (``command.reset()`` / ``listener.reset()``) —
        this loop only orchestrates the HA side: availability updates,
        subsystem restart, and the first refresh.
        """

        def _on_attempt(attempt: int, _delay: float) -> None:
            self._reconnect_attempts += 1
            self.async_update_listeners()

        while not self._stopping:
            try:
                attempts = await self.nikobus_connection.reconnect_with_backoff(
                    initial_delay=RECONNECT_DELAY_INITIAL,
                    max_delay=RECONNECT_DELAY_MAX,
                    on_attempt=_on_attempt,
                )
            except asyncio.CancelledError:
                return  # stop() cancelled the reconnect task

            try:
                # Clear state queued against the dead connection, then
                # bring the pipeline back up on the new one.
                self.nikobus_command.reset()
                self.nikobus_listener.reset()
                await self.nikobus_command.start()
                self.nikobus_listener.on_connection_lost = self._handle_connection_lost
                await self.nikobus_listener.start()
                self._last_connected = datetime.now(UTC)
                self._reconnect_attempts = 0
                self._surface_device_probe()
                await self._async_update_data()
                self.async_update_listeners()
                _LOGGER.info("Nikobus reconnected after %d attempt(s)", attempts)
                return
            except asyncio.CancelledError:
                raise
            except Exception:
                _LOGGER.exception("Subsystem restart failed after reconnect — retrying")
                await self.nikobus_connection.disconnect()

    # ------------------------------------------------------------------
    # Stop
    # ------------------------------------------------------------------

    async def stop(self) -> None:
        """Shut down background tasks and disconnect.

        Cancels background tasks first so no in-flight handler can touch
        the listener, command handler, or connection while we tear them
        down. Then stops the protocol stack in the reverse of the order
        it was started.
        """
        self._stopping = True

        # 1. Cancel background tasks FIRST.
        for task_attr in ("_reconnect_task", "_reload_task"):
            task: asyncio.Task[None] | None = getattr(self, task_attr, None)
            if task and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            setattr(self, task_attr, None)

        # Cancel the actuator's in-flight press / refresh tasks too, so a
        # button press being processed during unload can't touch the
        # command handler / connection after we stop them below.
        actuator = getattr(self, "nikobus_actuator", None)
        if actuator:
            actuator.stop()

        # 2. Then stop subsystems in reverse start order.
        if self.nikobus_listener:
            try:
                await self.nikobus_listener.stop()
            except NikobusError as err:
                _LOGGER.error("Failed to stop listener: %s", err)
        if self.nikobus_command:
            try:
                await self.nikobus_command.stop()
            except NikobusError as err:
                _LOGGER.error("Failed to stop command handler: %s", err)
        try:
            await self.nikobus_connection.disconnect()
        except NikobusError as err:
            _LOGGER.error("Failed to disconnect: %s", err)

    # ------------------------------------------------------------------
    # Misc helpers
    # ------------------------------------------------------------------

    def led_key_conflicts(self) -> list[tuple[str, int, str, list[tuple[str, int]]]]:
        """LED keys that drive other outputs than the channel they are set on.

        ``(module_address, channel, key, [(module, channel), ...])`` per
        offending key, from the links the last scan read.
        """
        conflicts: list[tuple[str, int, str, list[tuple[str, int]]]] = []
        for module_type, modules in (self.dict_module_data or {}).items():
            if module_type not in MODULE_TYPES or not isinstance(modules, dict):
                continue
            for address, entry in modules.items():
                channels = entry.get("channels") if isinstance(entry, dict) else None
                if not isinstance(channels, list):
                    continue
                for index, channel in enumerate(channels, start=1):
                    if not isinstance(channel, dict):
                        continue
                    for key in {channel.get("led_on"), channel.get("led_off")} - {None, ""}:
                        others = self.outputs_driven_besides(str(key), str(address), index)
                        if others:
                            conflicts.append((str(address).upper(), index, str(key).upper(), others))
        return conflicts

    def led_key_without_led(self, key: str) -> str | None:
        """The plate an LED key sits on, when that plate has no feedback LEDs by its type.

        A plate watches the bus for the address of its own key and
        updates its LED when it appears: a press of a key reaches the
        LED of that key's plate and no other. On a plate without LEDs
        nothing follows. ``None`` for a plate that has LEDs or whose
        type does not say, and for a key that is not in the inventory.
        """
        hit = find_operation_point(self.dict_button_data, key.upper())
        if hit is None:
            return None
        entry = (self.dict_button_data.get("nikobus_button") or {}).get(hit[0])
        return str(hit[0]).upper() if plate_has_feedback_leds(entry) is False else None

    def led_keys_without_leds(self) -> list[tuple[str, int, str, str]]:
        """LED keys on a plate without feedback LEDs: ``(module, channel, key, plate)``.

        Pressing such a key costs a read before, a wait and a read after,
        and keeps no LED in step.
        """
        found: list[tuple[str, int, str, str]] = []
        for module_type, modules in (self.dict_module_data or {}).items():
            if module_type not in MODULE_TYPES or not isinstance(modules, dict):
                continue
            for address, entry in modules.items():
                channels = entry.get("channels") if isinstance(entry, dict) else None
                if not isinstance(channels, list):
                    continue
                for index, channel in enumerate(channels, start=1):
                    # Kept on purpose in the channel's form: not to be asked again.
                    if not isinstance(channel, dict) or channel.get("led_keys_kept"):
                        continue
                    for key in sorted({str(k).upper() for k in (channel.get("led_on"), channel.get("led_off")) if k}):
                        if plate := self.led_key_without_led(key):
                            found.append((str(address).upper(), index, key, plate))
        return found

    async def async_clear_led_keys_without_leds(self) -> int:
        """Drop the LED keys no LED can follow. Returns how many channels changed."""
        modules = self.module_storage.data.get("nikobus_module") or {}
        changed = 0
        for address, channel_number, key, _plate in self.led_keys_without_leds():
            entry = modules.get(address)
            channels = entry.get("channels") if isinstance(entry, dict) else None
            if not isinstance(channels, list) or channel_number > len(channels):
                continue
            channel = channels[channel_number - 1]
            fields = [f for f in ("led_on", "led_off") if str(channel.get(f) or "").upper() == key]
            for field in fields:
                del channel[field]
            changed += bool(fields)
        if changed:
            await self.async_on_module_save()
        self.refresh_repair_issues()
        return changed

    def outputs_driven_besides(self, key: str, module_address: str, channel: int) -> list[tuple[str, int]]:
        """Outputs a key's links drive other than ``module_address`` / ``channel``."""
        others: list[tuple[str, int]] = []
        for link in self.get_button_linked_outputs(key.upper()):
            module = str(link.get("module_address") or "").upper()
            try:
                linked_channel = int(link.get("channel"))
            except (TypeError, ValueError):
                continue
            if (module, linked_channel) != (module_address.upper(), channel):
                others.append((module, linked_channel))
        return sorted(set(others))

    def get_known_entity_unique_ids(self) -> set[str]:
        """Return the set of valid unique_ids for all Nikobus entities."""
        from .router import (
            MOTION_SENSOR_KINDS,
            audio_zones,
            build_routing,
            build_unique_id,
            enabled_button_classes,
            input_latch_switch_unique_id,
            iter_input_module_children,
            iter_motion_detectors,
            iter_operation_points,
            motion_sensor_unique_id,
            rgb_light_unique_id,
        )
        known: set[str] = set()
        # A press-entity class the user switched off is not "known", so
        # the orphan cleanup removes what it had created.
        classes = enabled_button_classes(
            getattr(getattr(self, "config_entry", None), "options", None)
        )
        routing = build_routing(self.dict_module_data)
        for specs in routing.values():
            for spec in specs:
                known.add(build_unique_id(spec.domain, spec.kind, spec.address, spec.channel))
        # The RGB controller's light: one per module, outside the routing
        # (the router skips opaque modules).
        rgb_bucket = self.dict_module_data.get("rgb_module") or {}
        if isinstance(rgb_bucket, dict):
            for address in rgb_bucket:
                known.add(rgb_light_unique_id(str(address)))
        buttons = self.dict_button_data.get("nikobus_button", {})
        # The audio zones' media players, keyed like media_player.py keys them.
        for (module, zone) in audio_zones(buttons):
            if zone:
                known.add(f"{DOMAIN}_audio_{str(module).lower()}_zone{zone}")
        # Button + push-button ids, via the shared op-point enumerator
        # (same guard ladder the button/binary-sensor platforms use).
        for _addr, _key, op_point, _phys in iter_operation_points(buttons, classes):
            bus_addr = op_point["bus_address"]
            known.add(f"{DOMAIN}_button_{bus_addr}")
            known.add(f"{DOMAIN}_push_button_{bus_addr}")
        # Stateful A/B latch switch ids for PC-Logic / Modular-Interface
        # inputs — same enumerator the switch platform creates from.
        for in_addr, _phys in iter_input_module_children(buttons, classes):
            known.add(input_latch_switch_unique_id(in_addr))
        # A motion detector's occupancy and light sensors (binary_sensor
        # platform), whatever press-entity classes are selected.
        for md_addr, _phys in iter_motion_detectors(buttons):
            for kind, _on, _off in MOTION_SENSOR_KINDS:
                known.add(motion_sensor_unique_id(md_addr, kind))
        for scene in self.dict_scene_data.get("scene", []):
            if sid := scene.get("id"):
                known.add(f"{DOMAIN}_scene_{sid}")
        # CF entities classified by the library during discovery. Most
        # surface as a single ``NikobusCFSceneEntity`` (unique_id
        # ``nikobus_cf_<addr>``). A pure-roller CF (every member a shutter
        # channel, incl. ``M01`` toggle groups) instead surfaces as a
        # grouped ``NikobusCFCoverEntity`` (unique_id
        # ``nikobus_cf_cover_<addr>``). The split must match what the cover /
        # scene platforms create (``is_pure_roller_cf`` is the single source
        # of truth), else ``_async_cleanup_orphan_entities`` evicts the
        # entity right after its platform creates it.
        if self.cf_storage is not None:
            cf_entries = self.cf_storage.data.get("nikobus_cf", {})
            if isinstance(cf_entries, dict):
                from .nkbreconcile import is_pure_roller_cf, is_surfaced_cf_scene
                for cf_addr, cf in cf_entries.items():
                    if not isinstance(cf, dict):
                        continue
                    addr_lower = str(cf_addr).lower()
                    if is_pure_roller_cf(cf):
                        known.add(f"nikobus_cf_cover_{addr_lower}")
                    elif is_surfaced_cf_scene(cf):
                        # An unnamed button-backed light-scene is not
                        # surfaced (see is_surfaced_cf_scene); leaving its
                        # id out of the known set lets orphan cleanup evict
                        # any entity a prior version created for it.
                        known.add(f"nikobus_cf_{addr_lower}")
        known.add(f"{DOMAIN}_connection_status")
        known.add(f"{DOMAIN}_discovery_status")
        known.add(f"{DOMAIN}_discovery_progress")
        known.add(f"{DOMAIN}_pc_link_inventory_button")
        known.add(f"{DOMAIN}_module_scan_button")
        known.add(f"{DOMAIN}_import_nkb_names_button")
        # 3.15.0 programming maintenance entities (sensor.py / button.py).
        # Every hub entity must be listed here — anything missing is
        # evicted by the orphan cleanup right after the platform adds it.
        known.add(f"{DOMAIN}_pc_link_clock")
        known.add(f"{DOMAIN}_programming_health")
        known.add(f"{DOMAIN}_sync_pc_link_clock_button")
        known.add(f"{DOMAIN}_verify_programming_button")
        known.add(f"{DOMAIN}_backup_programming_button")
        return known

    def _rebuild_dict_module_data(self) -> None:
        """Regenerate the grouped ``dict_module_data`` view from the Store.

        The Store holds the authoritative flat ``{address: entry}`` dict
        (nikobus-connect 0.4.0 Option-A shape). Many call sites — the
        library's scan planner, ``router.build_routing``, the actuator's
        dimmer check, the polling loop, and ``NikobusAPI._module_data`` —
        still expect the old nested ``{module_type: {address: entry}}``
        shape. Deriving it from the Store keeps a single source of truth.

        Mutates ``self.dict_module_data`` in place so captured references
        (``NikobusAPI``, ``NikobusActuator``) stay valid.
        """
        grouped: dict[str, dict[str, Any]] = {}
        modules = self.module_storage.data.get("nikobus_module") or {}
        if isinstance(modules, dict):
            for address, entry in modules.items():
                if not isinstance(entry, dict):
                    continue
                module_type = entry.get("module_type") or "other_module"
                addr_upper = str(address).upper()
                bucket = grouped.setdefault(module_type, {})
                merged = dict(entry)
                merged.setdefault("address", addr_upper)
                bucket[addr_upper] = merged

        self.dict_module_data.clear()
        self.dict_module_data.update(grouped)

    async def _warn_if_legacy_config_files_present(self) -> None:
        """Warn if the deprecated manual-config files are still on disk.

        As of 3.0.0 these files are no longer imported for entity names;
        they're only consulted as the no-PC-Link inventory fallback.
        """
        present = await legacy_config_files_present(self.hass)
        if present:
            _LOGGER.warning(
                "Legacy Nikobus config file(s) found: %s. As of 3.0.0 these "
                "are no longer imported for entity names — names are managed "
                "in Home Assistant and preserved across reloads. They are "
                "only consulted as the inventory fallback for installs "
                "without a PC-Link; if you use a PC-Link/bridge you can "
                "delete them.",
                ", ".join(present),
            )

    def _invalidate_routing_cache(self) -> None:
        """Drop the cached router spec so the next access rebuilds it
        (e.g. after modules are discovered, purged, or edited)."""
        domain_data = self.hass.data.get(DOMAIN, {})
        entry_data = domain_data.get(self.config_entry.entry_id, {})
        entry_data.pop("routing", None)

    @property
    def discovery_running(self) -> bool:
        """Whether an inventory or a link scan is in progress."""
        return self._discovery_running

    @discovery_running.setter
    def discovery_running(self, value: bool) -> None:
        self._discovery_running = bool(value)
        self._apply_write_guard()

    def steady_group_labels(self) -> list[str]:
        """The groups written without a read first, for the diagnostics."""
        command = self.nikobus_command
        if command is None:
            return []
        return [f"{address} g{group}" for address, group in sorted(command.steady_groups)]

    def _apply_write_guard(self) -> None:
        """Tell the command handler which groups need no read before a write.

        A write carries a group's six outputs from the state buffer, so
        the library reads the group first unless it is told the buffer
        can be trusted: the groups nothing but a key telegram changes
        (``steady_groups``), for as long as two refresh periods. Every
        press forgets the groups it reaches (``NikobusActuator.note_press``).
        None while a scan rewrites the links those groups are judged by.
        """
        command = self.nikobus_command
        if command is None:
            return
        if self._prior_gen3:
            # The interface does not answer state queries: a read before
            # the write would only be a timeout before every command.
            command.read_before_write_s = None
            return
        groups = (
            set()
            if self._discovery_running
            else steady_groups(self.dict_button_data, self.module_storage.data)
        )
        cadence = FEEDBACK_SAFETY_POLL_S if self._has_feedback_module else self._refresh_interval
        command.set_steady_groups(groups, max_age=2 * float(cadence))
        _LOGGER.debug(
            "Write guard: %d group(s) written without a read first — %s",
            len(groups),
            ", ".join(f"{address} g{group}" for address, group in sorted(groups)) or "none",
        )

    async def async_on_module_save(self) -> None:
        """Persist the Store after discovery/user edits, then refresh derived views.

        Public hook: called by the library (registered as ``on_module_save``)
        and by the options flow after a module/channel edit.
        """
        await self.module_storage.async_save()
        self._rebuild_dict_module_data()
        # Clear the cached router spec so newly-discovered modules show up.
        self._invalidate_routing_cache()
        self._apply_write_guard()



def _implements_coordinator_protocol(
    coordinator: NikobusDataCoordinator,
) -> CoordinatorProtocol:
    """mypy-time structural check: the coordinator satisfies the library's
    ``CoordinatorProtocol`` (nikobus-connect 0.27.0+). Never called at
    runtime — if a contract member is removed from this class, this
    function stops type-checking instead of discovery failing with an
    AttributeError mid-scan."""
    return coordinator
