"""Constants for the Nikobus integration."""

from __future__ import annotations

from typing import Final

from nikobus_connect.discovery import progress, store
from nikobus_connect.discovery.store import (
    INPUT_ONLY_BUTTON_TYPES as _INPUT_ONLY_BUTTON_TYPES,
)
from nikobus_connect.press import SHORT_PRESS_S, TIMER_THRESHOLDS_S

# =============================================================================
# General
# =============================================================================
DOMAIN: Final[str] = "nikobus"
BRAND: Final[str] = "Niko"
HUB_IDENTIFIER: Final[str] = "nikobus_hub"

# Config-entry schema version (single source for the flow's VERSION and
# ``async_migrate_entry``). Bump on any breaking change to the entry's
# ``data`` / ``options`` shape, and add the migration step in
# ``__init__.async_migrate_entry``.
CONFIG_ENTRY_VERSION: Final[int] = 2

# Which classes of press entities (a button that sends a press, a sensor
# that shows one) the integration creates, stored as a list in the
# entry's options. A class that is not selected gets no entities and no
# devices, and any it had are removed on the next reload. Absent from an
# entry's options means every class — the behaviour of every release
# before 3.22.0, which the config-entry migration pins for existing
# installs. A fresh install starts with none: outputs and their feedback
# are what most people use, and a press entity is one click away in
# Options for whoever wants it.
CONF_BUTTON_CLASSES: Final[str] = "button_classes"
BUTTON_CLASS_WALL_BUTTONS: Final[str] = "wall_buttons"
BUTTON_CLASS_INTERFACES: Final[str] = "interfaces"
BUTTON_CLASS_REMOTES: Final[str] = "remotes"
BUTTON_CLASS_INPUT_MODULES: Final[str] = "input_modules"
BUTTON_CLASS_AUDIO_TRIGGERS: Final[str] = "audio_triggers"
BUTTON_CLASS_VIRTUAL_BUTTONS: Final[str] = "virtual_buttons"
BUTTON_CLASSES: Final[tuple[str, ...]] = (
    BUTTON_CLASS_WALL_BUTTONS,
    BUTTON_CLASS_INTERFACES,
    BUTTON_CLASS_REMOTES,
    BUTTON_CLASS_INPUT_MODULES,
    BUTTON_CLASS_AUDIO_TRIGGERS,
    BUTTON_CLASS_VIRTUAL_BUTTONS,
)

# =============================================================================
# Device-registry category groupings
# =============================================================================
# Intermediate "category" devices inserted between the hub and real devices
# so the integration's device list nests by type instead of dumping everything
# under one Hub node. Each category device:
#   * has no entities of its own
#   * uses ``via_device=hub`` so it appears under the bridge
#   * is itself the ``via_device`` of every real device in that category
#
# Categories with no real children are auto-removed by
# ``_async_cleanup_orphan_entities`` (the "kept when it has children" rule).
CATEGORY_OUTPUT_MODULES: Final[str] = "category_output_modules"
CATEGORY_SYSTEM_MODULES: Final[str] = "category_system_modules"
CATEGORY_WALL_BUTTONS: Final[str] = "category_wall_buttons"
CATEGORY_REMOTES: Final[str] = "category_remotes"
CATEGORY_INTERFACES: Final[str] = "category_interfaces"
CATEGORY_SCENES: Final[str] = "category_scenes"
CATEGORY_CENTRAL_FUNCTIONS: Final[str] = "category_central_functions"
CATEGORY_VIRTUAL_BUTTONS: Final[str] = "category_virtual_buttons"

# Display metadata for each category device (identifier → (name, model)).
# Order is the order they get registered in; HA preserves it in the device
# list (sort is alphabetical by display name though, so order is cosmetic).
CATEGORY_DEVICES: Final[tuple[tuple[str, str, str], ...]] = (
    (CATEGORY_OUTPUT_MODULES, "Output modules",
     "Switch / dimmer / roller modules"),
    (CATEGORY_SYSTEM_MODULES, "System modules",
     "PC-Logic, Feedback, Audio, Modular Interface"),
    (CATEGORY_WALL_BUTTONS, "Wall buttons",
     "Physical bus push buttons"),
    (CATEGORY_REMOTES, "Remotes",
     "RF transmitters"),
    (CATEGORY_INTERFACES, "Interfaces",
     "Push-button / switch / universal interfaces"),
    (CATEGORY_VIRTUAL_BUTTONS, "Virtual buttons",
     "Software input banks"),
    (CATEGORY_SCENES, "Scenes", "Software scenes"),
    (CATEGORY_CENTRAL_FUNCTIONS, "Central functions", "Roller / shutter groups"),
)

# =============================================================================
# Events
# =============================================================================
EVENT_BUTTON_OPERATION: Final[str] = "nikobus_button_operation"
EVENT_BUTTON_PRESSED: Final[str] = "nikobus_button_pressed"
# Fired when a discovered CF/light scene is activated on the bus (its
# trigger address is seen) — lets automations react to a scene firing,
# whether triggered physically or from HA.
EVENT_SCENE_ACTIVATED: Final[str] = "nikobus_scene_activated"


def operation_signal(address: str) -> str:
    """Per-address dispatcher signal for a button-operation notification.

    Sent when a press impacts a module so that module's output entities
    can invalidate their optimistic state. Routing by address means only
    the impacted module's entities wake — unlike a listener on the shared
    ``EVENT_BUTTON_OPERATION`` bus event, where every output entity is
    invoked and all but the matching channels filter themselves out.
    Mirrors the coordinator's per-address ``{DOMAIN}_update_{address}``.
    """
    return f"{DOMAIN}_operation_{address.upper()}"


def press_signal(address: str) -> str:
    """Per-address dispatcher signal for a button-press notification.

    Sent when a button frame is seen on the bus, keyed by both the button
    ``address`` and the impacted ``module_address``, so only the entities
    concerned with that address wake — instead of every binary sensor /
    cover / scene running a shared ``EVENT_BUTTON_PRESSED`` listener and
    filtering itself out. The payload mirrors the bus event's data dict.
    """
    return f"{DOMAIN}_press_{address.upper()}"


# =============================================================================
# Discovery
# =============================================================================
# Device-type / channel / key / mode / timer mapping tables live in
# ``nikobus_connect.discovery.mapping`` and are owned by the library —
# ``classify_device_type()`` writes the resolved name + model + channel
# count straight into the discovery output, which the HA-side platform
# code reads via ``phys.get("type")`` etc. Don't shadow them here: a
# stale local copy is what made the integration look like it was doing
# its own classification when it isn't.

SIGNAL_DISCOVERY_STATE: Final[str] = "nikobus_discovery_state"

DISCOVERY_PHASE_IDLE: Final[str] = "idle"
DISCOVERY_PHASE_PC_LINK: Final[str] = "pc_link"
DISCOVERY_PHASE_MODULE_SCAN: Final[str] = "module_scan"
DISCOVERY_PHASE_FINISHED: Final[str] = "finished"
DISCOVERY_PHASE_ERROR: Final[str] = "error"

# Fine-grained sub-phases exposed via ``discovery_sub_phase``. The high-level
# ``discovery_phase`` stays on the legacy enum so existing automations keep
# working: ``inventory`` + ``identity`` map back to ``pc_link``;
# ``register_scan`` + ``finalizing`` map back to ``module_scan``.
DISCOVERY_SUB_PHASE_IDLE: Final[str] = progress.STAGE_IDLE
DISCOVERY_SUB_PHASE_INVENTORY: Final[str] = progress.STAGE_INVENTORY
DISCOVERY_SUB_PHASE_IDENTITY: Final[str] = progress.STAGE_IDENTITY
DISCOVERY_SUB_PHASE_REGISTER_SCAN: Final[str] = progress.STAGE_REGISTER_SCAN
DISCOVERY_SUB_PHASE_FINALIZING: Final[str] = progress.STAGE_FINALIZING
# Post-discovery residue probe + eviction (HA-side, fires from
# ``_reconcile_post_discovery``). The library's discovery itself is
# done by this point, but the integration still has 5-15 s of work
# (bus probe + retries + eviction); a distinct sub-phase keeps the
# diagnostic status meaningful rather than freezing on the last
# inventory frame.
DISCOVERY_SUB_PHASE_PROBING: Final[str] = progress.STAGE_PROBING
DISCOVERY_SUB_PHASE_FINISHED: Final[str] = progress.STAGE_FINISHED
DISCOVERY_SUB_PHASE_ERROR: Final[str] = progress.STAGE_ERROR

# Weighting for the 0-100 progress sensor: the library's, so every host
# draws the same bar (``nikobus_connect.discovery.progress``).
DISCOVERY_WEIGHT_INVENTORY: Final[int] = progress.WEIGHT_INVENTORY
DISCOVERY_WEIGHT_IDENTITY: Final[int] = progress.WEIGHT_IDENTITY
DISCOVERY_WEIGHT_REGISTER_SCAN: Final[int] = progress.WEIGHT_REGISTER_SCAN
DISCOVERY_WEIGHT_FINALIZING: Final[int] = progress.WEIGHT_FINALIZING

#: The selectable ``.nkb`` import categories (all applied by default).
#: ``labels`` isn't .nkb data — it applies the integration's own
#: entity-class labels (Nikobus Output / Button / Scene) — but the
#: import flow is the one "organise my install" entry point, so it
#: lives here alongside the other organisational passes.
NKB_IMPORT_CATEGORIES: Final[tuple[str, ...]] = (
    "device_names",
    "channel_names",
    "areas",
    "scenes",
    "labels",
)

#: Config-entry options remembering the last-used ``.nkb`` import
#: choices. The options flow pre-fills its form from these and the
#: bridge button replays them, so the two import paths stay in step
#: instead of the button silently using different settings.
CONF_NKB_IMPORT_CATEGORIES: Final[str] = "nkb_import_categories"
CONF_NKB_IMPORT_OVERWRITE: Final[str] = "nkb_import_overwrite"

# =============================================================================
# Repair issues
# =============================================================================
ISSUE_NO_BUTTONS_CONFIGURED: Final[str] = "no_buttons_configured"
#: A channel switched through an LED key that sits on a plate without LEDs.
ISSUE_LED_KEYS_WITHOUT_LEDS: Final[str] = "led_keys_without_leds"
# Surfaced after Stage-2 scan-all when one or more buttons still have
# no decoded ``linked_modules``. We can't programmatically distinguish
# "intentionally unwired (HA automation trigger)" from "residue from a
# previous owner" — both look identical from the bus signal. Push the
# decision to the user via a Repairs flow.
ISSUE_LEGACY_UNDECODED_BUTTONS: Final[str] = "legacy_undecoded_buttons"
#: The button statuses the legacy-buttons Repairs issue reviews, and the
#: flag set on an entry the user chose to keep in that review. Both the
#: library's: its reconciliation drops the flag when the button stops
#: being legacy, so a later relapse asks again.
LEGACY_BUTTON_STATUSES: Final[tuple[str, ...]] = store.LEGACY_STATUSES
BUTTON_LEGACY_KEEP_KEY: Final[str] = store.LEGACY_KEEP_KEY
# A module whose link table the library could not align with the scanned
# register window — genuine flash corruption (the Nikobus PC software
# reports the same and asks for reprogramming). Informational only; the
# fix is reprogramming the module, not anything HA can do.
ISSUE_CORRUPT_MODULES: Final[str] = "corrupt_modules"
# Raised by the programming check (module status / CRC verification):
# the module itself flags an EEPROM error, or the CRC it computes over
# its memory image differs from the image we just read back.
ISSUE_MODULE_EEPROM_ERROR: Final[str] = "module_eeprom_error"
ISSUE_MODULE_CRC_MISMATCH: Final[str] = "module_crc_mismatch"
# Raised by the daily programming-change check: the CRC a module reports
# over its memory (function 0x13, one read-only frame) differs from the
# one recorded when its links were last scanned, verified or backed up —
# the module was reprogrammed behind Home Assistant's back.
ISSUE_MODULE_PROGRAMMING_CHANGED: Final[str] = "module_programming_changed"
# A stored output module that never answers a state read while the
# rest of the bus does: polled once an hour instead of every cycle.
ISSUE_MODULE_NOT_ANSWERING: Final[str] = "module_not_answering"
#: Failed cycles in a row before a never-heard module is backed off.
NOT_ANSWERING_LIMIT: Final[int] = 3
#: How often a backed-off module is still tried.
NOT_ANSWERING_RETRY_S: Final[int] = 3600
#: A module answer this recent counts as "the module just answered".
RECENT_ANSWER_S: Final[float] = 10.0
#: Another module heard this recently means the bus itself is alive.
BUS_ALIVE_WINDOW_S: Final[int] = 900
# The port opened but nothing acknowledged the presence probe the
# library sends after the handshake (nikobus-connect 0.37.2). The
# connection stays up — some gateways may not answer the probe — but
# the user should check what is on the other end.
ISSUE_NO_DEVICE_ANSWERED: Final[str] = "no_device_answered"
# The Feedback Module option is on but the gateway relays the module's
# pushed answers without its queries: the serial port is the Feedback
# Module's own, and pushed state cannot be attributed to an output group.
ISSUE_FEEDBACK_MODULE_PORT: Final[str] = "feedback_module_port"
# Pushed answers to see, with no query echo at all, before saying so.
FEEDBACK_PORT_ANSWERS_THRESHOLD: Final[int] = 6
# A module answers its status query with a family byte that is not the
# family of the type it is stored as.
ISSUE_MODULE_TYPE_MISMATCH: Final[str] = "module_type_mismatch"
# Programming-change check cadence: first pass a few minutes after setup
# (clear of the initial sync and any discovery), then once a day.
PROGRAMMING_CHANGE_CHECK_DELAY_S: Final[int] = 10 * 60
PROGRAMMING_CHANGE_CHECK_INTERVAL_S: Final[int] = 24 * 60 * 60
PROGRAMMING_STORAGE_KEY: Final[str] = "nikobus.programming"
PROGRAMMING_STORAGE_VERSION: Final[int] = 1

# Physical button types that are INPUT-ONLY by design — they generate
# bus press telegrams when their contacts change state but they don't
# write into output-module link tables (their inputs feed PC-Logic
# conditions instead). Discovery's per-module register scan therefore
# never finds link records pointing back at them, and they'd otherwise
# be tagged ``legacy_undecoded`` and trigger a false-positive Repairs
# alert.
#
# Tagged ``input_only`` instead so the Repairs flow and per-entity
# ``wall_button_status`` treat them like ``synthesized_input`` (already
# an exclusion for the same reason: PC-Logic Logical Inputs also have
# no link table by design).
#
# Match is by the human-readable ``type`` string discovery writes into
# each button entry, which already reflects device_type 0x43 vs 0x44
# for the two 05-058 modes. The set is the library's, built from its
# own catalogue names, so it cannot drift from what the inventory writes.
INPUT_ONLY_BUTTON_TYPES: Final[frozenset[str]] = _INPUT_ONLY_BUTTON_TYPES

# =============================================================================
# Configuration Keys
# =============================================================================
CONF_CONNECTION_STRING: Final[str] = "connection_string"
CONF_REFRESH_INTERVAL: Final[str] = "refresh_interval"
CONF_HAS_FEEDBACK_MODULE: Final[str] = "has_feedbackmodule"
CONF_PRIOR_GEN3: Final[str] = "prior_gen3"
CONF_PRESS_REPEAT: Final[str] = "press_repeat"

# Filenames used by the manual-config import — the step-1 inventory
# source for installs without a PC-Link. Both are read on every
# coordinator setup when present. Canonical filenames only; the old
# ``.migrated`` fallback was dropped in 2.11.4.
MANUAL_MODULE_CONFIG_FILENAME: Final[str] = "nikobus_module_config.json"
MANUAL_BUTTON_CONFIG_FILENAME: Final[str] = "nikobus_button_config.json"

# =============================================================================
# Buttons
# =============================================================================
REFRESH_DELAY: Final[float] = 0.5  # Delay before retrieving status after button press
DIMMER_DELAY: Final[int] = 1  # Delay before retrieving dimmer status

# Simulated-button-press repetition. A real Nikobus button emits its
# telegram repeatedly for as long as it's held, and modules only act on
# a command seen at least twice (the bus protocol's noise/collision
# guard). A single #N frame is therefore unreliable under bus
# contention, so HA-originated presses (button, scene, CF, latch switch)
# are sent as a short, spaced burst. ``DEFAULT_PRESS_REPEAT`` mirrors
# the reference firmware's "2 to register, 3 to be sure"; the per-repeat
# gap keeps the burst short enough to read as a tap, not a hold.
DEFAULT_PRESS_REPEAT: Final[int] = 3
PRESS_REPEAT_DELAY: Final[float] = 0.05  # seconds between repeated #N frames
# What a press *is* on the wire — its frame cadence, the tap/hold
# threshold, the hold milestones and the burst patience of the release
# detector — is the library's knowledge (``nikobus_connect.press``).
# Re-exported under the names the integration has always used.
SHORT_PRESS: Final[float] = SHORT_PRESS_S
BUTTON_TIMER_THRESHOLDS: Final[tuple[int, ...]] = TIMER_THRESHOLDS_S

# =============================================================================
# Covers
# =============================================================================
DEFAULT_COVER_MOVEMENT_BUFFER: Final[float] = 3.0
#: How long a roller output written by a scene waits for its cover to see the motor start.
HOST_ROLLER_WRITE_WINDOW: Final[float] = 10.0
# Seconds after the estimated arrival at 0/100 before HA releases the
# relay of a motion it started (per-channel ``end_stop_margin`` override).
DEFAULT_COVER_END_STOP_MARGIN: Final[float] = 3.0
DEFAULT_COVER_DEBOUNCE_DELAY: Final[float] = 0.3
DEFAULT_COVER_OPERATION_TIME: Final[float] = 30.0

# =============================================================================
# Listener
# =============================================================================
DEVICE_ADDRESS_INVENTORY: Final[str] = "$18"
DEVICE_INVENTORY_ANSWER: Final[tuple[str, str]] = ("$2E", "$1E")

# =============================================================================
# Reconnect
# =============================================================================
RECONNECT_DELAY_INITIAL: Final[int] = 5   # First retry delay in seconds
RECONNECT_DELAY_MAX: Final[int] = 60      # Cap on exponential-backoff delay

# The module families whose output state is read with ``$1012`` /
# ``$1017``: polled on the interval, and re-read after a press on a key
# that drives them. The RGB controller answers the query with a six-byte
# image (one group; the second returns the same) and the light entity
# consumes it. Anything else in the store — the Audio Distribution
# module, input modules — either never answers a state query or has no
# entity that would consume the answer, so it is never asked.
POLLED_MODULE_TYPES: tuple[str, ...] = (
    "switch_module",
    "dimmer_module",
    "roller_module",
    "rgb_module",
)

# With a Feedback Module the module itself polls the outputs it was
# configured to track and the integration listens to the answers; an
# output it does not track, or one switched by a PC-Logic logic function
# the integration could not attribute, is never heard from. The safety
# poll reads any module that has not reported for this long — only
# those, so a tracked module costs nothing on the bus.
FEEDBACK_SAFETY_POLL_S: Final[int] = 300
