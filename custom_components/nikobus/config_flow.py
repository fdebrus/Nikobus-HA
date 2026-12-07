"""Config flow for Nikobus integration."""

from __future__ import annotations

import asyncio
import contextlib
import copy
import logging
import re
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import (
    BooleanSelector,
    FileSelector,
    FileSelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)
from nikobus_connect import NikobusConnect
from nikobus_connect.discovery import find_module

from .const import (
    BUTTON_CLASSES,
    CONF_BUTTON_CLASSES,
    CONF_CONNECTION_STRING,
    CONF_HAS_FEEDBACK_MODULE,
    CONF_NKB_IMPORT_CATEGORIES,
    CONF_NKB_IMPORT_OVERWRITE,
    CONF_PRESS_REPEAT,
    CONF_PRIOR_GEN3,
    CONF_REFRESH_INTERVAL,
    CONFIG_ENTRY_VERSION,
    DEFAULT_COVER_END_STOP_MARGIN,
    DEFAULT_COVER_OPERATION_TIME,
    DEFAULT_PRESS_REPEAT,
    DOMAIN,
    NKB_IMPORT_CATEGORIES,
)
from .coordinator import (
    NikobusConfigEntry,
    NikobusDataCoordinator,
)
from .exceptions import NikobusConnectionError
from .router import enabled_button_classes

_LOGGER = logging.getLogger(__name__)


class _NkbUploadError(Exception):
    """A `.nkb` upload failed; ``key`` is the translation/error key."""

    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


# Module hardware capabilities: which HA entity types each module type can back.
#
# Per-module dropdown choices in the "Customize a module" options flow:
#
#   - "default"  — use the module's natural entity type (switch, light, or
#                  cover depending on the module). Stored as absent
#                  ``entity_type`` on the channel; the router's
#                  ``_resolve_entity_type`` falls through to the hardware
#                  default.
#   - a concrete override (``switch`` / ``light`` / ``cover``) — only listed
#     when the hardware can actually back that entity type.
#   - "disabled" — skip the channel entirely (no HA entity created). Checked
#                  in ``router.py`` alongside the legacy ``not_in_use``
#                  description-prefix convention.
_MODULE_ENTITY_TYPES: dict[str, list[str]] = {
    "switch_module": ["default", "light", "disabled"],
    "dimmer_module": ["default", "fan", "disabled"],
    "roller_module": ["default", "switch", "light", "disabled"],
}

# The implicit default entity type a channel resolves to when no explicit
# override is stored — declared in router._resolve_entity_type. The
# translations/*.json selector.entity_type_<module_type>.options.default
# labels ("Default (switch)" / …) document the mapping to the user.

_HEX_RE = re.compile(r"^[0-9A-Fa-f]{6}$")


def _validate_optional_hex6(value: Any) -> str:
    """Accept an empty string or a 6-char hex bus address."""
    if value is None:
        return ""
    text = str(value).strip().upper()
    if text == "":
        return ""
    if not _HEX_RE.match(text):
        raise vol.Invalid("invalid_hex_address")
    return text


_MODULE_TYPE_ORDER: dict[str, int] = {
    "switch_module": 0,
    "dimmer_module": 1,
    "roller_module": 2,
}


def _module_type_order(module_type: str | None) -> int:
    return _MODULE_TYPE_ORDER.get(module_type or "", 99)


# User-overridable module classifications shown in the
# Customize-a-module step. Mirrors the buckets the router
# recognises (switch / dimmer / roller). ``other_module`` is
# included so users with a misclassified non-output module
# (PC Logic, Feedback, etc.) can park it there until library
# discovery learns its real type.
_OVERRIDABLE_MODULE_TYPES: tuple[str, ...] = (
    "switch_module",
    "dimmer_module",
    "roller_module",
    "other_module",
)

# Default channel count by module_type — matches the library's
# inventory defaults (mapping.DEVICE_TYPES). Only used when the
# user changes ``module_type`` and the existing ``channels`` list
# is shorter than the new type's expected count: we extend it to
# the right length with ``not_in_use`` placeholders so the router
# can build the full set of entities for the new classification.
# Existing channel entries are preserved verbatim — never
# truncated, never overwritten.
_DEFAULT_CHANNELS_BY_TYPE: dict[str, int] = {
    "switch_module": 12,
    "dimmer_module": 12,
    "roller_module": 6,
    "other_module": 0,
}


# Module types whose "channels" are bus-event sources, not output loads —
# PC-Logic exposes 6 logical inputs, the 05-206 modular interface exposes
# 6 wired inputs. The placeholder description reads "input_N" instead of
# the generic "output_N" used for switch / dimmer / roller. Mirrors the
# library's ``_INPUT_MODULE_TYPES`` in ``fileio.py``.
_INPUT_MODULE_TYPES: frozenset[str] = frozenset({"pc_logic", "interface_module"})


def _make_default_channel(module_type: str, index: int) -> dict[str, Any]:
    """Build a placeholder channel entry for a freshly-padded slot.

    Mirrors ``nikobus_connect.discovery.fileio._default_channel`` so a
    re-discovery merge doesn't see drift between user-padded entries
    and library-padded ones.
    """
    # A roller channel gets no travel time: a flat "30" here could not be
    # told apart from a value the user chose, so a 21 s and a 120 s
    # shutter both read as 30 s. Absent means "nobody set one", and the
    # cover then takes the run time from the module's own roller links.
    label = "input" if module_type in _INPUT_MODULE_TYPES else "output"
    return {"description": f"not_in_use {label}_{index}"}


def _module_label(address: str, entry: dict[str, Any]) -> str:
    """Render a user-facing label for the module picker."""
    desc = entry.get("description") or f"Module {address}"
    module_type = entry.get("module_type") or "module"
    pretty_type = module_type.replace("_", " ").title()
    return f"{pretty_type} — {address} — {desc}"


def _set_or_drop(mapping: dict[str, Any], key: str, value: str) -> None:
    """Store ``value`` when non-empty; otherwise remove the key entirely."""
    if value:
        mapping[key] = value
    else:
        mapping.pop(key, None)


def _set_time_or_drop(mapping: dict[str, Any], key: str, value: Any) -> None:
    """Store an operation-time value (as a string, to match legacy shape)."""
    if value in (None, ""):
        mapping.pop(key, None)
        return
    try:
        as_int = int(float(value))
    except (TypeError, ValueError):
        mapping.pop(key, None)
        return
    if as_int <= 0:
        mapping.pop(key, None)
        return
    mapping[key] = str(as_int)


def _set_margin_or_drop(mapping: dict[str, Any], key: str, value: Any) -> None:
    """Store a non-negative seconds value (as a string); drop it otherwise."""
    if value in (None, ""):
        mapping.pop(key, None)
        return
    try:
        as_int = int(float(value))
    except (TypeError, ValueError):
        mapping.pop(key, None)
        return
    if as_int < 0:
        mapping.pop(key, None)
        return
    mapping[key] = str(as_int)


def _coerce_int(value: Any, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default

# ---------------------------------------------------------------------------
# Reusable schema fragments
# ---------------------------------------------------------------------------

def _hardware_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema({
        vol.Optional(
            CONF_HAS_FEEDBACK_MODULE,
            default=defaults.get(CONF_HAS_FEEDBACK_MODULE, False),
        ): bool,
        vol.Optional(
            CONF_PRIOR_GEN3,
            default=defaults.get(CONF_PRIOR_GEN3, False),
        ): bool,
        vol.Optional(
            CONF_PRESS_REPEAT,
            default=defaults.get(CONF_PRESS_REPEAT, DEFAULT_PRESS_REPEAT),
        ): vol.All(cv.positive_int, vol.Range(min=1, max=10)),
    })


def _polling_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema({
        vol.Optional(
            CONF_REFRESH_INTERVAL,
            default=defaults.get(CONF_REFRESH_INTERVAL, 120),
        ): vol.All(cv.positive_int, vol.Range(min=60, max=3600)),
    })


# Valid scene-member states per output module type. Dimmer accepts a
# 0-255 brightness level instead of a keyword (the README's documented
# scene format).
_SCENE_STATES_BY_TYPE: dict[str, tuple[str, ...]] = {
    "switch_module": ("on", "off"),
    "roller_module": ("open", "close", "stop"),
    "dimmer_module": (),  # numeric 0-255
}


def _validate_scene_member(
    module_type: str | None, module_entry: dict[str, Any], channel: int, state: str
) -> tuple[bool, int]:
    """Validate a scene member's state against its module type.

    Returns ``(state_is_valid, channel_count)`` — the caller range-checks
    the channel against the count separately for a distinct error message.
    """
    channels = module_entry.get("channels")
    channel_count = len(channels) if isinstance(channels, list) and channels else 12
    keywords = _SCENE_STATES_BY_TYPE.get(module_type or "")
    if keywords is None:
        return False, channel_count
    if keywords:
        return state in keywords, channel_count
    # Dimmer: numeric brightness 0-255.
    try:
        return 0 <= int(state) <= 255, channel_count
    except ValueError:
        return False, channel_count


def _unique_scene_id(description: str, existing_ids: set[Any]) -> str:
    """Derive a stable, unique scene id from the user's description."""
    slug = re.sub(r"[^a-z0-9]+", "_", description.lower()).strip("_") or "scene"
    candidate = f"scene_{slug}"
    suffix = 2
    while candidate in existing_ids:
        candidate = f"scene_{slug}_{suffix}"
        suffix += 1
    return candidate


def _needs_polling(user_input: dict[str, Any]) -> bool:
    """Return True when the selected hardware requires a polling interval."""
    return not (
        user_input.get(CONF_HAS_FEEDBACK_MODULE) or user_input.get(CONF_PRIOR_GEN3)
    )


# ---------------------------------------------------------------------------
# Connection helper
# ---------------------------------------------------------------------------

async def _test_connection(hass: HomeAssistant, connection_string: str) -> None:
    """Open a connection, complete the PC-Link handshake, then close it."""
    conn = NikobusConnect(connection_string)
    try:
        await conn.connect()
    except NikobusConnectionError as err:
        raise ValueError("cannot_connect") from err
    finally:
        await conn.disconnect()


# ---------------------------------------------------------------------------
# Config flow
# ---------------------------------------------------------------------------

class NikobusConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Multi-step config flow: connection → hardware type → (optional) polling."""

    VERSION = CONFIG_ENTRY_VERSION

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    # --- Options flow hook --------------------------------------------------

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: NikobusConfigEntry,
    ) -> NikobusOptionsFlow:
        return NikobusOptionsFlow()

    # --- Step 1: connection string ------------------------------------------

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Collect and validate the connection string."""
        errors: dict[str, str] = {}

        if user_input is not None:
            conn_str = user_input[CONF_CONNECTION_STRING].strip()
            await self.async_set_unique_id(conn_str.lower())
            self._abort_if_unique_id_configured()

            try:
                await _test_connection(self.hass, conn_str)
            except ValueError:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected error during Nikobus connection test")
                errors["base"] = "unknown"
            else:
                self._data[CONF_CONNECTION_STRING] = conn_str
                return await self.async_step_hardware()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(
                    CONF_CONNECTION_STRING,
                    default=self._data.get(CONF_CONNECTION_STRING, ""),
                ): str,
            }),
            errors=errors,
        )

    # --- Step 2: hardware capabilities -------------------------------------

    async def async_step_hardware(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Determine whether a Feedback Module or legacy PC-Link is present."""
        if user_input is not None:
            self._data.update(user_input)
            if _needs_polling(user_input):
                return await self.async_step_polling()
            self._data.setdefault(CONF_REFRESH_INTERVAL, 120)
            return self._finish()

        return self.async_show_form(
            step_id="hardware",
            data_schema=_hardware_schema(self._data),
        )

    # --- Step 3: polling interval (only without feedback module) -----------

    async def async_step_polling(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Choose how often to poll the bus when no Feedback Module is present."""
        if user_input is not None:
            self._data.update(user_input)
            return self._finish()

        return self.async_show_form(
            step_id="polling",
            data_schema=_polling_schema(self._data),
        )

    def _finish(self) -> config_entries.FlowResult:
        return self.async_create_entry(
            title=f"Nikobus ({self._data[CONF_CONNECTION_STRING]})",
            data=self._data,
            # A fresh install creates no press entities; outputs and their
            # feedback are what most people use. Options turns classes on.
            options={CONF_BUTTON_CLASSES: []},
        )

    # --- Reconfigure (single step, all fields) -----------------------------

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Re-test the connection and update all settings in one step."""
        entry = self._get_reconfigure_entry()
        defaults = {**entry.data, **entry.options}
        errors: dict[str, str] = {}

        if user_input is not None:
            connection = user_input[CONF_CONNECTION_STRING].strip()
            current = str(entry.data.get(CONF_CONNECTION_STRING) or "").strip()
            changed = connection.lower() != current.lower()
            loaded = entry.state is ConfigEntryState.LOADED
            if changed and any(
                other.entry_id != entry.entry_id and other.unique_id == connection.lower()
                for other in self._async_current_entries(include_ignore=False)
            ):
                errors["base"] = "already_configured"
            elif changed or not loaded:
                # The running integration holds the port (serial ports
                # are opened exclusively, and most TCP bridges take one
                # client), so a loaded entry is unloaded before a new
                # connection is tested, and set up again on the old one
                # if the test fails. An unchanged connection on a loaded
                # entry is known to work and is not tested. An entry
                # waiting to retry its setup would open the port under
                # the test: its retry is cancelled first (the update
                # below sets it up again).
                if entry.state is ConfigEntryState.SETUP_RETRY:
                    entry.async_cancel_retry_setup()
                unloaded = False
                if loaded:
                    unloaded = bool(await self.hass.config_entries.async_unload(entry.entry_id))
                    if not unloaded:
                        _LOGGER.error("Nikobus entry could not be unloaded for the connection test")
                        errors["base"] = "unknown"
                if not errors:
                    try:
                        await _test_connection(self.hass, connection)
                    except ValueError:
                        errors["base"] = "cannot_connect"
                    except asyncio.CancelledError:
                        if unloaded:
                            await self.hass.config_entries.async_setup(entry.entry_id)
                        raise
                    except Exception:
                        _LOGGER.exception("Unexpected error during Nikobus reconfigure test")
                        errors["base"] = "unknown"
                if errors and unloaded:
                    await self.hass.config_entries.async_setup(entry.entry_id)
            if not errors:
                # The coordinator reads the hardware and polling settings
                # from options first (Options writes them there), so the
                # reconfigure form writes them there too; only the
                # connection string belongs to the entry data. Keys the
                # form does not show (press_repeat) are left as they are.
                settings = {k: v for k, v in user_input.items() if k != CONF_CONNECTION_STRING}
                update = {
                    "unique_id": connection.lower(),
                    "title": f"Nikobus ({connection})",
                    "data": {**entry.data, CONF_CONNECTION_STRING: connection},
                    "options": {**entry.options, **settings},
                }
                if entry.update_listeners:
                    # A loaded entry reloads through its update listener
                    # when something changed; scheduling a second reload
                    # here is what Home Assistant warns about.
                    self.hass.config_entries.async_update_entry(entry, **update)
                    return self.async_abort(reason="reconfigure_successful")
                return self.async_update_reload_and_abort(entry, **update)

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema({
                vol.Required(
                    CONF_CONNECTION_STRING,
                    default=defaults.get(CONF_CONNECTION_STRING, ""),
                ): str,
                vol.Optional(
                    CONF_HAS_FEEDBACK_MODULE,
                    default=defaults.get(CONF_HAS_FEEDBACK_MODULE, False),
                ): bool,
                vol.Optional(
                    CONF_PRIOR_GEN3,
                    default=defaults.get(CONF_PRIOR_GEN3, False),
                ): bool,
                vol.Optional(
                    CONF_REFRESH_INTERVAL,
                    default=defaults.get(CONF_REFRESH_INTERVAL, 120),
                ): vol.All(cv.positive_int, vol.Range(min=60, max=3600)),
            }),
            errors=errors,
        )


# ---------------------------------------------------------------------------
# Options flow
# ---------------------------------------------------------------------------

class NikobusOptionsFlow(config_entries.OptionsFlow):
    """Change hardware/polling settings and customize discovered modules.

    Discovery itself (PC-Link inventory + module-link scan) is no
    longer reachable from this options flow; both actions live on the
    Nikobus Bridge device's button entities (`1. Load Project Overview`
    and `2. Load Existing Installation`). Routing scans through the
    options flow on top of the device buttons gave users two
    different entry points for the same operation, and the flow's
    progress-dialog → terminal-step plumbing was where the
    "Invalid flow specified" failure mode kept resurfacing.
    """

    def __init__(self) -> None:
        self._options: dict[str, Any] = {}
        self._edit_module_address: str | None = None
        self._edit_channel_index: int | None = None
        #: The plates without LEDs the keys last entered sit on; empty when none.
        self._led_hint_plates = ""
        # Scene-editor working copy (mutated across steps, persisted on save).
        self._scene_work: dict[str, Any] | None = None
        self._scene_is_new: bool = False

    def _current(self) -> dict[str, Any]:
        """Merge entry data + options so defaults reflect the live settings."""
        return {**self.config_entry.data, **self.config_entry.options}

    def _merged_options(self) -> dict[str, Any]:
        """What this flow saves: the current options with its changes on top.

        ``async_create_entry`` replaces the options wholesale, so a step
        that saved only its own fields used to drop every other option.
        """
        return {**self.config_entry.options, **self._options}

    def _coordinator(self) -> NikobusDataCoordinator | None:
        """The running coordinator, or ``None`` while the entry is not loaded.

        ``runtime_data`` is set before the bus connects, so an entry
        waiting to retry its setup has a coordinator whose stores were
        never loaded: a scene saved through it would rewrite the scene
        file with that one scene.
        """
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return None
        return self.config_entry.runtime_data

    def _finish_after_store_edit(self) -> config_entries.FlowResult:
        """Close the flow after an edit saved to the integration's own stores.

        Home Assistant calls the entry's update listener (which reloads
        it) only when the options changed. A module, channel or scene
        edit changes the stores, not the options, so the reload is
        scheduled here unless the options changed too.
        """
        merged = self._merged_options()
        if merged == dict(self.config_entry.options):
            self.hass.async_create_task(
                self.hass.config_entries.async_reload(self.config_entry.entry_id)
            )
        return self.async_create_entry(title="", data=merged)

    # --- Step 1: main menu --------------------------------------------------

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Entry point — let the user pick what to do.

        Discovery actions (PC-Link inventory, full module scan) live
        on the Nikobus Bridge device's button entities, not in this
        menu. Keeping a single entry point avoids the "two ways to do
        the same thing" UX and the progress-flow flakiness that
        accompanied the options-flow path.

        ``configure_modules`` is always offered. For installs running
        on manual-config files (no PC-Link), edits made through this
        UI will be overwritten on the next reload — the files remain
        the declarative source of truth. Users on manual-config should
        edit the JSON files directly to make customisations stick.
        """
        menu_options = [
            "hardware",
            "button_entities",
            "configure_modules",
            "manage_scenes",
            "upload_nkb",
            "import_nkb",
        ]
        return self.async_show_menu(
            step_id="init",
            menu_options=menu_options,
        )

    # --- Hardware settings (existing flow) ---------------------------------

    async def async_step_hardware(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        if user_input is not None:
            self._options.update(user_input)
            if _needs_polling(user_input):
                return await self.async_step_polling()
            return self.async_create_entry(data=self._merged_options())

        return self.async_show_form(
            step_id="hardware",
            data_schema=_hardware_schema(self._current()),
        )

    async def async_step_polling(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        if user_input is not None:
            self._options.update(user_input)
            return self.async_create_entry(data=self._merged_options())

        return self.async_show_form(
            step_id="polling",
            data_schema=_polling_schema(self._current()),
        )

    # --- Press entities ----------------------------------------------------

    async def async_step_button_entities(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Choose which classes of press buttons and press sensors exist.

        A class that is not selected gets no entities and no devices; the
        ones it had are removed on the reload that follows, with their
        names and areas kept in the store for a later re-selection.
        """
        if user_input is not None:
            chosen = [
                c for c in (user_input.get(CONF_BUTTON_CLASSES) or []) if c in BUTTON_CLASSES
            ]
            self._options[CONF_BUTTON_CLASSES] = chosen
            return self.async_create_entry(data=self._merged_options())

        current = sorted(enabled_button_classes(self.config_entry.options))
        return self.async_show_form(
            step_id="button_entities",
            data_schema=vol.Schema({
                vol.Optional(CONF_BUTTON_CLASSES, default=current): SelectSelector(
                    SelectSelectorConfig(
                        options=list(BUTTON_CLASSES),
                        multiple=True,
                        mode=SelectSelectorMode.LIST,
                        translation_key="button_classes",
                    )
                ),
            }),
        )

    # --- Upload the .nkb project file --------------------------------------

    async def async_step_upload_nkb(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Upload a Nikobus ``.nkb`` project file into the config dir.

        Prompts for a file (any name), validates it parses as a real
        ``.nkb`` (a ZIP holding the MS Access DB), and saves it as the
        canonical ``nikobus.nkb`` in the HA config directory so the
        **Import Names from .nkb** button can pick it up. Doesn't change
        any options; the file *is* the result.
        """
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await self._save_uploaded_nkb(user_input["file"])
            except _NkbUploadError as err:
                errors["base"] = err.key
            else:
                # No options change — just close the flow with success.
                return self.async_create_entry(
                    title="", data=dict(self.config_entry.options)
                )

        return self.async_show_form(
            step_id="upload_nkb",
            data_schema=vol.Schema(
                {vol.Required("file"): FileSelector(FileSelectorConfig(accept=".nkb"))}
            ),
            errors=errors,
        )

    async def _save_uploaded_nkb(self, file_id: str) -> None:
        """Validate the uploaded file is a real ``.nkb`` and save it as
        ``nikobus.nkb`` in the config dir. Runs the blocking file work in
        an executor; raises :class:`_NkbUploadError` on a bad file."""
        from homeassistant.components.file_upload import process_uploaded_file

        from .nkbnames import CANONICAL_NKB_FILENAME, parse_nkb

        hass = self.hass
        dest = hass.config.path(CANONICAL_NKB_FILENAME)

        def _validate_and_save() -> None:
            import os
            import shutil

            with process_uploaded_file(hass, file_id) as src:
                try:
                    parse_nkb(src)  # parses → it's a usable .nkb
                except Exception as err:
                    raise _NkbUploadError("invalid_nkb") from err
                # Copied next to the target and moved into place: a
                # failed copy never leaves a truncated nikobus.nkb.
                tmp = f"{dest}.tmp"
                try:
                    shutil.copyfile(src, tmp)
                    os.replace(tmp, dest)
                except BaseException:
                    with contextlib.suppress(OSError):
                        os.remove(tmp)
                    raise

        try:
            await hass.async_add_executor_job(_validate_and_save)
        except _NkbUploadError:
            raise
        except Exception as err:
            _LOGGER.exception("Failed to save uploaded .nkb file")
            raise _NkbUploadError("upload_failed") from err

    # --- Import names / channels / Areas / scenes from the .nkb ------------

    async def async_step_import_nkb(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Apply the `.nkb` selectively, with an optional overwrite.

        Lets the user choose which categories to import (device names,
        per-channel names, Areas, scenes) and whether to overwrite names /
        Areas they've already set. The ``Import Names from .nkb`` bridge
        button remains the quick "everything, non-destructive" path.
        """
        errors: dict[str, str] = {}
        if user_input is not None:
            cats = {c for c in NKB_IMPORT_CATEGORIES if user_input.get(c)}
            overwrite = bool(user_input.get("overwrite"))
            coordinator = self._coordinator()
            if coordinator is None:
                return self.async_abort(reason="not_loaded")
            if not cats:
                errors["base"] = "nkb_nothing_selected"
            else:
                try:
                    await coordinator.async_import_nkb_names(
                        categories=cats, overwrite=overwrite
                    )
                except HomeAssistantError as err:
                    errors["base"] = getattr(err, "translation_key", None) \
                        or "nkb_parse_failed"
                else:
                    # Remember the choices: the form pre-fills from them
                    # on the next visit and the bridge button replays
                    # them, so both import paths stay in step. (Storing
                    # changed options triggers the background reload —
                    # harmless now that imported names persist in the
                    # integration's own stores and are re-asserted on
                    # every setup.)
                    return self.async_create_entry(
                        title="",
                        data={
                            **dict(self.config_entry.options),
                            CONF_NKB_IMPORT_CATEGORIES: sorted(cats),
                            CONF_NKB_IMPORT_OVERWRITE: overwrite,
                        },
                    )

        # Pre-fill from the last-applied choices so the form reflects
        # what is currently in effect instead of resetting every time.
        options = self.config_entry.options
        stored_cats = options.get(CONF_NKB_IMPORT_CATEGORIES)
        last_cats = (
            set(stored_cats)
            if isinstance(stored_cats, (list, tuple, set)) and stored_cats
            else set(NKB_IMPORT_CATEGORIES)
        )
        last_overwrite = bool(options.get(CONF_NKB_IMPORT_OVERWRITE, False))
        schema: dict[Any, Any] = {
            vol.Optional(cat, default=cat in last_cats): bool
            for cat in NKB_IMPORT_CATEGORIES
        }
        schema[vol.Optional("overwrite", default=last_overwrite)] = bool
        return self.async_show_form(
            step_id="import_nkb",
            data_schema=vol.Schema(schema),
            errors=errors,
        )

    # --- Module customization ----------------------------------------------

    async def async_step_configure_modules(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Let the user pick a module to customize."""
        coordinator = self._coordinator()
        if coordinator is None:
            return self.async_abort(reason="not_loaded")

        modules = coordinator.module_storage.data.get("nikobus_module") or {}
        if not modules:
            return self.async_abort(reason="no_modules")

        if user_input is not None:
            self._edit_module_address = str(user_input["module"]).upper()
            return await self.async_step_edit_module()

        options = [
            {
                "value": addr,
                "label": _module_label(addr, entry),
            }
            for addr, entry in sorted(
                modules.items(),
                key=lambda kv: (
                    _module_type_order(kv[1].get("module_type")),
                    kv[0],
                ),
            )
        ]

        return self.async_show_form(
            step_id="configure_modules",
            data_schema=vol.Schema({
                vol.Required("module"): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                ),
            }),
        )

    async def async_step_edit_module(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Edit module-level description; pick a channel or finish."""
        coordinator = self._coordinator()
        if coordinator is None or self._edit_module_address is None:
            return self.async_abort(reason="not_loaded")

        module_data = coordinator.module_storage.data
        hit = find_module(module_data, self._edit_module_address)
        if hit is None:
            return self.async_abort(reason="module_not_found")
        address, entry = hit

        channels = entry.get("channels", [])

        if user_input is not None:
            # Persist the module-level description verbatim.
            new_desc = (user_input.get("description") or "").strip()
            if new_desc:
                entry["description"] = new_desc

            # Persist a manual module_type override.
            #
            # Discovery normally owns ``module_type`` and re-merges it
            # from the inventory's ``device_type`` byte every time the
            # user runs *1. Load Project Overview*. That round-trip
            # clobbers any UI override done here — by design today (see
            # ``nikobus_connect.discovery.fileio.merge_module_inventory``
            # at the line ``existing["module_type"] = module_type``). A
            # follow-up library change will respect non-`other_module`
            # values written by the integration; until that lands, this
            # override survives until the next inventory run, which is
            # enough to unblock users hitting a misreported device_type
            # byte (e.g. dimmer self-reported as roller).
            new_type = (user_input.get("module_type") or "").strip()
            if new_type and new_type != entry.get("module_type"):
                entry["module_type"] = new_type
                expected = _DEFAULT_CHANNELS_BY_TYPE.get(new_type, 0)
                channels_list = entry.get("channels")
                if not isinstance(channels_list, list):
                    channels_list = []
                # Extend (never truncate) to the new type's default
                # channel count. Preserves user-edited descriptions /
                # entity_type / LED triggers / travel times on every
                # existing slot.
                while len(channels_list) < expected:
                    channels_list.append(
                        _make_default_channel(new_type, len(channels_list) + 1)
                    )
                entry["channels"] = channels_list

            selected = user_input.get("channel")
            await coordinator.async_on_module_save()

            if selected and selected != "done":
                try:
                    self._edit_channel_index = int(selected)
                    self._led_hint_plates = ""
                except ValueError:
                    return await self.async_step_edit_module()
                return await self.async_step_edit_channel()

            # Done — close the flow and reload so the edits take effect.
            return self._finish_after_store_edit()

        channel_options = [
            {
                "value": str(idx),
                "label": (
                    f"Channel {idx}: "
                    f"{ch.get('description') or '(no description)'}"
                ),
            }
            for idx, ch in enumerate(channels, start=1)
            if isinstance(ch, dict)
        ]
        channel_options.append({"value": "done", "label": "Finish editing"})

        current_type = entry.get("module_type") or "other_module"
        if current_type not in _OVERRIDABLE_MODULE_TYPES:
            current_type = "other_module"

        return self.async_show_form(
            step_id="edit_module",
            data_schema=vol.Schema({
                vol.Optional(
                    "description",
                    default=entry.get("description") or "",
                ): TextSelector(TextSelectorConfig()),
                vol.Required(
                    "module_type",
                    default=current_type,
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=list(_OVERRIDABLE_MODULE_TYPES),
                        mode=SelectSelectorMode.DROPDOWN,
                        translation_key="module_type",
                    )
                ),
                vol.Required("channel", default="done"): SelectSelector(
                    SelectSelectorConfig(
                        options=channel_options,
                        mode=SelectSelectorMode.LIST,
                    )
                ),
            }),
            description_placeholders={
                "address": address,
                "module_type": entry.get("module_type", "unknown"),
                "model": entry.get("model") or "unknown",
            },
        )

    async def async_step_edit_channel(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Edit a single channel's user-owned fields."""
        coordinator = self._coordinator()
        if (
            coordinator is None
            or self._edit_module_address is None
            or self._edit_channel_index is None
        ):
            return self.async_abort(reason="not_loaded")

        hit = find_module(coordinator.module_storage.data, self._edit_module_address)
        if hit is None:
            return self.async_abort(reason="module_not_found")
        address, entry = hit
        module_type = entry.get("module_type", "switch_module")
        idx = self._edit_channel_index
        channels = entry.get("channels", [])
        if not (1 <= idx <= len(channels)) or not isinstance(channels[idx - 1], dict):
            return self.async_abort(reason="channel_not_found")
        channel = channels[idx - 1]

        errors: dict[str, str] = {}
        on_plates_without_leds: list[str] = []

        if user_input is not None:
            try:
                led_on = _validate_optional_hex6(user_input.get("led_on", ""))
                led_off = _validate_optional_hex6(user_input.get("led_off", ""))
            except vol.Invalid:
                errors["base"] = "invalid_hex_address"
            else:
                # Pressing a key applies every link the key has: a key that
                # also drives other outputs would switch them along.
                for key in {led_on, led_off} - {""}:
                    others = coordinator.outputs_driven_besides(key, address, idx)
                    if others:
                        _LOGGER.warning(
                            "LED key %s refused for %s channel %d: it also drives %s",
                            key, address, idx, ", ".join(f"{m} ch {c}" for m, c in others),
                        )
                        errors["base"] = "led_key_drives_other_outputs"
                        break
                # A key no LED can follow keeps nothing in step: say so once.
                on_plates_without_leds = sorted(
                    plate
                    for key in {led_on, led_off} - {""}
                    if (plate := coordinator.led_key_without_led(key, address, idx))
                )
                self._led_hint_plates = ", ".join(on_plates_without_leds)
                if on_plates_without_leds and not errors and not user_input.get("keep_led_keys"):
                    errors["base"] = "led_key_plate_has_no_leds"
            if not errors:
                entity_type = user_input.get("entity_type")
                if entity_type and entity_type != "default":
                    # "disabled" and concrete overrides ("switch" / "light" /
                    # "cover") are stored verbatim on the channel.
                    channel["entity_type"] = entity_type
                else:
                    # "default" — drop the override so the router falls
                    # through to the hardware default.
                    channel.pop("entity_type", None)

                channel["description"] = (
                    user_input.get("description") or channel.get("description", "")
                )
                _set_or_drop(channel, "led_on", led_on)
                _set_or_drop(channel, "led_off", led_off)
                # The answer to the hint is kept with the keys it was given for.
                if on_plates_without_leds:
                    channel["led_keys_kept"] = True
                else:
                    channel.pop("led_keys_kept", None)

                if module_type == "roller_module":
                    up = user_input.get("operation_time_up")
                    down = user_input.get("operation_time_down")
                    _set_time_or_drop(channel, "operation_time_up", up)
                    _set_time_or_drop(channel, "operation_time_down", down)
                    _set_margin_or_drop(
                        channel, "end_stop_margin", user_input.get("end_stop_margin")
                    )

                await coordinator.async_on_module_save()
                coordinator.refresh_repair_issues()
                # Return to the module step so the user can edit another
                # channel or finish.
                self._led_hint_plates = ""
                self._edit_channel_index = None
                return await self.async_step_edit_module()

        allowed = _MODULE_ENTITY_TYPES.get(module_type, ["default", "light", "disabled"])
        # Absent entity_type on the channel resolves to the default at runtime,
        # so present it that way in the dropdown too. Any pre-existing value
        # that no longer appears in the module's allowed list (e.g. a roller
        # channel stored as "switch" that is no longer offered) falls back to
        # "default" rather than silently sticking on an off-list value.
        current_entity_type = channel.get("entity_type") or "default"
        if current_entity_type not in allowed:
            current_entity_type = "default"

        schema_dict: dict[Any, Any] = {
            vol.Required(
                "entity_type",
                default=current_entity_type,
            ): SelectSelector(
                SelectSelectorConfig(
                    options=list(allowed),
                    mode=SelectSelectorMode.DROPDOWN,
                    # Labels come from translations/*.json under
                    # selector.entity_type_<module_type>.options.<value>.
                    # One key per module_type so the "Default (…)" suffix
                    # can name the module's hardware-default entity type.
                    translation_key=f"entity_type_{module_type}",
                )
            ),
            vol.Optional(
                "description",
                default=channel.get("description") or "",
            ): TextSelector(TextSelectorConfig()),
            vol.Optional(
                "led_on",
                default=channel.get("led_on") or "",
            ): TextSelector(TextSelectorConfig()),
            vol.Optional(
                "led_off",
                default=channel.get("led_off") or "",
            ): TextSelector(TextSelectorConfig()),
        }
        if self._led_hint_plates:
            schema_dict[vol.Optional("keep_led_keys", default=False)] = BooleanSelector()

        if module_type == "roller_module":
            # Show what the cover actually uses: the stored value, or the
            # run time read from the module's own roller links. Saving the
            # form then writes that value out, making it explicit.
            effective_up = (
                coordinator.resolve_cover_operation_time(address, idx, "up")
                or DEFAULT_COVER_OPERATION_TIME
            )
            effective_down = (
                coordinator.resolve_cover_operation_time(address, idx, "down")
                or effective_up
            )
            schema_dict[vol.Optional(
                "operation_time_up",
                default=_coerce_int(channel.get("operation_time_up"), round(effective_up)),
            )] = NumberSelector(
                NumberSelectorConfig(
                    min=1, max=600, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="s"
                )
            )
            schema_dict[vol.Optional(
                "operation_time_down",
                default=_coerce_int(channel.get("operation_time_down"), round(effective_down)),
            )] = NumberSelector(
                NumberSelectorConfig(
                    min=1, max=600, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="s"
                )
            )
            schema_dict[vol.Optional(
                "end_stop_margin",
                default=_coerce_int(
                    channel.get("end_stop_margin"), int(DEFAULT_COVER_END_STOP_MARGIN)
                ),
            )] = NumberSelector(
                NumberSelectorConfig(
                    min=0, max=120, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="s"
                )
            )

        return self.async_show_form(
            step_id="edit_channel",
            data_schema=vol.Schema(schema_dict),
            description_placeholders={
                "address": address,
                "channel": str(idx),
                "module_type": module_type,
            },
            errors=errors,
        )


    # --- Scene editor -------------------------------------------------------
    #
    # CRUD over the user-authored scenes in ``nikobus_scene_config.json``
    # (previously hand-edited JSON — see README "User-authored scenes").
    # The flow works on a deep copy (``self._scene_work``) and only writes
    # the file on the explicit save/delete actions; closing the flow midway
    # changes nothing. Saving ends the flow via ``async_create_entry`` so
    # the entry's update listener reloads the scene platform.

    async def async_step_manage_scenes(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Pick a scene to edit, or create a new one."""
        coordinator = self._coordinator()
        if coordinator is None:
            return self.async_abort(reason="not_loaded")

        scenes = coordinator.dict_scene_data.get("scene", []) or []

        if user_input is not None:
            selected = user_input["scene"]
            if selected == "__create__":
                self._scene_work = {"id": "", "description": "", "channels": []}
                self._scene_is_new = True
            else:
                hit = next(
                    (sc for sc in scenes if isinstance(sc, dict) and sc.get("id") == selected),
                    None,
                )
                if hit is None:
                    return self.async_abort(reason="scene_not_found")
                self._scene_work = copy.deepcopy(hit)
                self._scene_is_new = False
            return await self.async_step_scene_editor()

        options = [{"value": "__create__", "label": "+ Create a new scene"}]
        options += [
            {
                "value": str(sc.get("id")),
                "label": (
                    f"{sc.get('description') or sc.get('id')} "
                    f"({len(sc.get('channels') or [])} channel(s))"
                ),
            }
            for sc in scenes
            if isinstance(sc, dict) and sc.get("id")
        ]
        return self.async_show_form(
            step_id="manage_scenes",
            data_schema=vol.Schema({
                vol.Required("scene", default="__create__"): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                ),
            }),
        )

    async def async_step_scene_editor(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Edit the working scene: name + next action."""
        coordinator = self._coordinator()
        if coordinator is None or self._scene_work is None:
            return self.async_abort(reason="not_loaded")
        work = self._scene_work

        if user_input is not None:
            desc = (user_input.get("description") or "").strip()
            if desc:
                work["description"] = desc
            action = user_input["action"]
            if action == "add_member":
                return await self.async_step_scene_member()
            if action == "remove_member":
                return await self.async_step_scene_remove_member()
            if action == "delete":
                return await self._delete_scene()
            return await self._save_scene()

        members = work.get("channels") or []
        summary = ", ".join(
            f"{m.get('module_id')}/{m.get('channel')}={m.get('state')}"
            for m in members
            if isinstance(m, dict)
        ) or "none"
        actions = ["add_member"]
        if members:
            actions.append("remove_member")
        actions.append("save")
        if not self._scene_is_new:
            actions.append("delete")
        return self.async_show_form(
            step_id="scene_editor",
            data_schema=vol.Schema({
                vol.Optional(
                    "description", default=work.get("description") or ""
                ): TextSelector(TextSelectorConfig()),
                vol.Required("action", default="save"): SelectSelector(
                    SelectSelectorConfig(
                        options=actions,
                        mode=SelectSelectorMode.LIST,
                        translation_key="scene_action",
                    )
                ),
            }),
            description_placeholders={"members": summary},
        )

    async def async_step_scene_member(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Add one (module, channel, state) member to the working scene."""
        coordinator = self._coordinator()
        if coordinator is None or self._scene_work is None:
            return self.async_abort(reason="not_loaded")
        modules = coordinator.module_storage.data.get("nikobus_module") or {}
        # Scenes drive output channels only.
        output_modules = {
            addr: entry
            for addr, entry in modules.items()
            if isinstance(entry, dict)
            and entry.get("module_type") in _SCENE_STATES_BY_TYPE
        }
        if not output_modules:
            return self.async_abort(reason="no_modules")

        errors: dict[str, str] = {}
        if user_input is not None:
            address = str(user_input["module"]).upper()
            channel = int(user_input["channel"])
            state = str(user_input.get("state") or "").strip().lower()
            module_type = (output_modules.get(address) or {}).get("module_type")
            valid, channel_count = _validate_scene_member(
                module_type, output_modules.get(address) or {}, channel, state
            )
            if not (1 <= channel <= channel_count):
                errors["base"] = "invalid_scene_channel"
            elif not valid:
                errors["base"] = "invalid_scene_state"
            else:
                self._scene_work.setdefault("channels", []).append({
                    "module_id": address,
                    "channel": str(channel),
                    "state": state,
                })
                return await self.async_step_scene_editor()

        options = [
            {"value": addr, "label": _module_label(addr, entry)}
            for addr, entry in sorted(
                output_modules.items(),
                key=lambda kv: (_module_type_order(kv[1].get("module_type")), kv[0]),
            )
        ]
        return self.async_show_form(
            step_id="scene_member",
            data_schema=vol.Schema({
                vol.Required("module"): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                ),
                vol.Required("channel", default=1): NumberSelector(
                    NumberSelectorConfig(min=1, max=12, step=1, mode=NumberSelectorMode.BOX)
                ),
                vol.Required("state", default="on"): TextSelector(TextSelectorConfig()),
            }),
            errors=errors,
        )

    async def async_step_scene_remove_member(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Remove one member from the working scene."""
        if self._scene_work is None:
            return self.async_abort(reason="not_loaded")
        members = self._scene_work.get("channels") or []

        if user_input is not None:
            idx = int(user_input["member"])
            if 0 <= idx < len(members):
                members.pop(idx)
            return await self.async_step_scene_editor()

        options = [
            {
                "value": str(idx),
                "label": f"{m.get('module_id')} channel {m.get('channel')} -> {m.get('state')}",
            }
            for idx, m in enumerate(members)
            if isinstance(m, dict)
        ]
        return self.async_show_form(
            step_id="scene_remove_member",
            data_schema=vol.Schema({
                vol.Required("member"): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                ),
            }),
        )

    async def _save_scene(self) -> config_entries.FlowResult:
        """Persist the working scene to the store + JSON file and finish."""
        coordinator = self._coordinator()
        assert coordinator is not None and self._scene_work is not None
        work = self._scene_work
        scenes: list[dict[str, Any]] = coordinator.dict_scene_data.setdefault("scene", [])

        if self._scene_is_new:
            existing_ids = {sc.get("id") for sc in scenes if isinstance(sc, dict)}
            work["id"] = _unique_scene_id(work.get("description") or "scene", existing_ids)
            scenes.append(work)
        else:
            for pos, sc in enumerate(scenes):
                if isinstance(sc, dict) and sc.get("id") == work.get("id"):
                    scenes[pos] = work
                    break

        await coordinator.nikobus_config.save_json_data(
            "nikobus_scene_config.json", "scene", coordinator.dict_scene_data
        )
        # Close the flow and reload so the scene entities follow.
        return self._finish_after_store_edit()

    async def _delete_scene(self) -> config_entries.FlowResult:
        """Remove the working scene from the store + JSON file and finish."""
        coordinator = self._coordinator()
        assert coordinator is not None and self._scene_work is not None
        scene_id = self._scene_work.get("id")
        scenes = coordinator.dict_scene_data.get("scene", [])
        coordinator.dict_scene_data["scene"] = [
            sc for sc in scenes if not (isinstance(sc, dict) and sc.get("id") == scene_id)
        ]
        await coordinator.nikobus_config.save_json_data(
            "nikobus_scene_config.json", "scene", coordinator.dict_scene_data
        )
        return self._finish_after_store_edit()
