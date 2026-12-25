# Changelog

## 3.31.13

- **An audio trigger that also drives other modules no longer gives those modules a media player.** The address of an audio trigger (a "Zone 3 On", say) can be linked in switch, dimmer or roller modules too. Each of those links was read as a zone of that module, so every such module got a media player of its own. Only the trigger's own Audio Distribution module counts now (#601: five extra "Zone 3" players on five output modules, next to the four real zones of `8334`). Not run on that installation yet; the reporter's own check of the changed condition against his store gave the four real zones.
- **No more deprecation warning for `device_registry.async_get_device`** (Home Assistant 2026.12, removal announced for 2027.8). The three lookups, two of them added in 3.31.12, use `async_get_device_by_identifier`, which exists from Home Assistant 2026.8.0, this integration's minimum.

## 3.31.12

**Requires `nikobus-connect` 0.57.13.**

- **The inputs of a Modular Interface (05-206) are at the right addresses on every unit.** They were created at an address computed with a fixed high byte, right for the one unit seen until now (#485) and wrong for others. On a 05-206 at `5278` a contact fired `nikobus_button_pressed` with no module and channel, the modules it drives were not read (four shutters opened by a contact stayed "closed"), and the links of its inputs were dropped by *2. Load Existing Installation* (#601, 2026-12-24).
- The PC-Link holds the module's address with a third byte; the library now reads it. On the reporting installation that gives `19527x`, which matches the frames captured for inputs 2 to 6 and the link records for inputs 2 and 5 in two roller modules. Input 1 is not wired there and follows from the same computation.
- **If you have a 05-206, run *1. Load Project Overview* and then *2. Load Existing Installation* again** after updating. Where the inputs move, their entities and devices move with them and keep their names, areas and automations. An installation whose inputs were already right (#485) sees no change.
- Confirmed on the reporting installation with 3.31.12 (2026-12-25): the six inputs moved to `19527x` and their entities kept their names, the stores hold 40 and 28 link records for `4F91` and `7B05`, and a contact on inputs 5 and 2 fires the event with its module and channel and the covers follow within 1 to 2 seconds.

## 3.31.11

**Requires `nikobus-connect` 0.57.12.**

- **A module whose address has `FF` as its high byte is found by *1. Load Project Overview*.** The inventory dropped such a record as "deleted or empty", on the strength of the addresses seen until then, and the module got no device and no entities. A module's address is any sixteen-bit value (#598: a compact dim controller 05-008-02 at `FFD9`, in the PC-Link's registry and working; its record is built like that of the dimmer next to it, while an empty slot in the same registry holds `FF` in every address byte). Fixed in the library: a module record is empty only at `FFFF`.
- **If one of your modules was missing, run *1. Load Project Overview* and then *2. Load Existing Installation* again** after updating, then name its outputs under *Configure → Customize a module* (or import the names from a `.nkb` file). The outputs of a module that is new to the integration are placeholders until they have a name, and a module with no named output has no device and no entities.
- On the reporting installation with 3.31.11 (2026-12-21) the module is inventoried, answers the presence probe, has its 20 link records read and is polled like the other dimmers. That its outputs switch has not been seen yet.

## 3.31.10

- **A scene that moves several shutters stops every one of them.** A scene made under *Manage scenes* writes each roller output directly and stopped them all at once, at the longest travel time among them. Every shutter faster than the slowest was left with its output on: its cover entity, which had not started the run, marked it as stopped when its own travel time was over without sending anything, as is right for a run started at the wall, and the scene's stop then took that mark for a redirection and skipped the output. A module keeps an output written that way on until it is written off, so it stayed on for hours.
- Each shutter's cover entity now ends a run a scene started, at the end of its own travel time and end-stop margin, as it does for a run started from the entity. The scene's own stop stays as a backstop for an output without a cover entity.
- Reported from an installation with two roller modules (2026-12-09): after a scene, `8CF5` read `000001000101` and `8B9C` read `010000000000` for three hours, and a `cover.open_cover` on the same entities ended with both at `000000000000`. Confirmed on that installation with 3.31.10, both directions (2026-12-09 and 2026-12-10): the faster shutters released by their own cover, the slowest of each scene by the scene's stop, and both modules at `000000000000` afterwards.
- Scenes read from the bus (central functions) are not affected: they send the key's telegram, and the module's own links end the run.

## 3.31.9

**Requires `nikobus-connect` 0.57.11.**

- **A hint for an LED key on a plate without LEDs.** A channel with an LED key is switched by pressing that key, so that the key's LED follows; it costs a read, a press, a wait and a second read for every command. A plate's LED follows the telegrams of its own key only, so that is wasted when the key sits on a plate without feedback LEDs. *Customize a module* now says so when such a key is entered, and keeps it only when **Use this key anyway** is ticked.
- **A repair lists the channels already set up that way**, and removes those keys in one step; the channels are then written directly to their module. A key kept with **Use this key anyway** is remembered as kept and not listed. Asked for after a report from an installation where a 05-060, a two-key plate without LEDs, was the LED key of a hall light (2026-12-07): with the key removed the light switched correctly by set-output, four times on and off.
- The guide said a press updates the LEDs "on every plate whose key drives the same output". It does not: a plate updates its LED when the address of its own key appears on the bus. Corrected.
- Which plates have feedback LEDs comes from the library, by the names the PC-Link gives the types: 05-061, 05-060-02, 05-064-02 and 05-078-02 have them; 05-060, 05-064, 4*-078, 4*-082 and 4*-084 do not. A key on a plate of another type, the 05-09x with IR receiver among them, or on a plate that is not in the inventory, is left alone. Not checked on a plate of each type: a key can always be kept.

## 3.31.8

- **No deprecation warning on Home Assistant 2026.12.** From 2026.12 a device's info is no longer a dictionary, and using it as one logs "This will stop working in Home Assistant 2027.12". The integration did so in two places: it unpacked the bridge's device info into the device registry, and it set an entity's parent device by key. Both now gather the fields in a dictionary first and make the device info from it, which works on every supported Home Assistant. Reported from a 2026.12.0 installation (2026-12-05); nothing changes in what is registered.

## 3.31.7

**Requires `nikobus-connect` 0.57.10.**

- **The inputs of a PC-Logic at an odd address work.** The addresses of a PC-Logic's six inputs are computed from the module's own address, and the computation dropped the address's lowest bit. A PC-Logic at an even address was not affected. At an odd address a contact fired `nikobus_button_pressed` with no module and channel, and the LM-INPUT sensors and the A/B switch never reacted (#592, a 05-201 at `8F71`: contacts on inputs 1 and 2 send `24778B` / `64778B` and `14778B` / `54778B`, where `20778B` / `60778B` and `10778B` / `50778B` were expected). Fixed in the library. One module, two of its six inputs captured; the other four follow from the same computation.
- **If your PC-Logic has an odd address, run *1. Load Project Overview* again** after updating. It replaces the six inputs stored at the wrong addresses. Their entities are new ones, because an entity is identified by its bus address; the old ones, which never reacted, are removed.

## 3.31.6

**Requires `nikobus-connect` 0.57.5.**

- **Relays click sooner again.** Since 3.30.5 nearly every command read the module group first, about half a second before the relay clicked, so that a light switched at the wall was not switched back (#557). The read is now skipped where nothing can have changed unseen: the groups of a switch module whose links were read in full by *2. Load Existing Installation* and none of which runs a timer or comes from a PC-Link calendar channel. On those the relay clicks about 0.45 s after the command instead of 0.9 s. A group with a timed link (delayed off, an operating time other than zero, flashing), every dimmer group and every shutter group is read first as before.
- **Every press makes the next command read first** on the groups it drives, whether seen on the bus or sent by Home Assistant; a press of a key with no known link does so for every group. This is what #557 needed, and it also covers an automation that reacts to a press by switching another output of the same module.
- **PC-Link older than Gen 3**: no read before a command. Such an interface does not answer state queries, so the read was a timeout of up to five seconds before every command.
- After a reconnection, the first command to each group reads it: presses made meanwhile were not seen.
- The diagnostics download lists the groups written without a read (`written_without_a_read_first`).

## 3.31.5

**Requires `nikobus-connect` 0.57.4.**

- **The 05-315 RF box, 4 channels, is discovered** (#575). Its device type was not known to the library, so the inventory dropped it and its presses showed up as *Press from unknown button*. After updating, run **1. Load Project Overview** and **2. Load Existing Installation** once: the RF box appears as a device with four keys, under the *Remotes and IR codes* press-entity class. Keys 1C and 1D are confirmed from the report; 1A and 1B follow from the same key layout. The 2-channel version is not recognised yet, since which two keys it uses is not known.
- README: the RF box in the supported hardware table.
- The bug and discovery issue templates name the bridge buttons as they are today (*1. Load Project Overview*, *2. Load Existing Installation*).

## 3.31.4

- **A dimmer with an LED key no longer jumps back to its old state.** Since 3.31.3 (with nikobus-connect 0.57.3) the module is read before the LED key is pressed, so a press that is not needed is never sent. The answer to that read, still the old state, replaced the state Home Assistant had just shown, about 0.4 s after the command; the lamp and the LED switched correctly, but the entity showed the old state until the next poll or Feedback Module read, 30 s to several minutes later. The dimmer now keeps the state it was asked for while the command runs, as the relay lights and switches with a key already did. Reported on a 05-008-02 with its LED key in mode M14, November 2026.
- Docs: what a dimmer with an LED key sends (a key press only when it switches on or off, then the brightness directly).

## 3.31.3

**Requires `nikobus-connect` 0.57.3.**

Fixes from the third audit (`documentation/audit-2026-10-31/`) and from what a Feedback Module's LEDs turned out to do; the library's own fixes are in 0.57.3.

- **Two manual-file wipes closed.** A `nikobus_module_config.json` copied straight from `.storage/nikobus.modules`, with its `version` / `key` / `data` wrapper, replaced the module store with one bogus module; the wrapper is now unwrapped, and a file with no module of a known type leaves the store alone. The button file had no guard at all: an empty list emptied the button store, and a copy of `.storage/nikobus.buttons` collapsed every plate to one fallback key; both are handled, the store copy taken as it is.
- **A failed setup no longer leaves the entry stuck.** When anything failed after the platforms had been set up (the first refresh, the restore of names, the cleanup), the platforms stayed loaded and every retry failed with "has already been setup". They are unloaded before the error is raised.
- **Reconfigure.** It no longer reloads twice on a loaded entry (Home Assistant's warning about the update listener), cancels a pending setup retry before testing the port, checks that the unload succeeded, puts the old connection back if the test is cancelled, and updates the entry title with the new connection.
- **"No Nikobus buttons configured" repair:** refused while a discovery runs instead of closing and vanishing.
- **One mistyped motion-detector address** in a manual file took the whole binary-sensor platform down with it; that detector now gets no sensors and a warning, the rest is unaffected.
- **An LED key must drive its own channel only.** Pressing a key applies every link the key has, so a key that also drives other outputs would switch them along. *Customize a module* refuses such a key, and a key already stored that way is reported in the log at startup.
- The integration imports the library's public API (`nikobus_connect.discovery`, `nikobus_connect.nkb`) instead of module internals, and compares the key-layout tables by value.
- `manifest.json`: `single_config_entry` (the stores are global, so a second entry was never supported), and the unused `pyserial-asyncio-fast` requirement dropped (the library depends on `pyserial-asyncio`).
- README: what the Feedback Module does with the LEDs, corrected for an output switched off (never picked up by its reads) and for an inverted LED, from the tests on an installation with a 05-207 (October 2026); `nikobus_scene_activated` is not fired for a scene Home Assistant activates itself; `nikobus_button_operation` fires when the module read is scheduled and carries two more keys; eight services, not seven; a module type set under *Customize a module* is written back by the next inventory. The module dialog named the inventory button by an old name.
- CI also runs the tests against the manifest's minimum `nikobus-connect`, not only the newest release.
- **The README is split.** It keeps the quick start, prerequisites, supported hardware, installation and known limitations; the guides moved to `docs/` (discovery, the manual files, maintenance, `.nkb` import, buttons and entities, commands on the bus, events, scenes, connectivity, services, troubleshooting, how it works), with a test that every link between them resolves.

## 3.31.2

**Requires `nikobus-connect` 0.57.2.** Fixes a regression in 3.31.1.

### Two-button plates: each plate gets its own key layout

3.31.1 moved the keys of every 05-060, 05-061 and 05-060-02 to the layout one install's plates use. The same plate model exists in a second layout, with the same type and model reported on the bus, and on an install with those plates the keys stopped matching what the plates send once discovery was run again: their links disappeared and their presses were no longer recognised.

- The library now reads each plate's layout from the links its modules hold for it, during **2. Load Existing Installation**. Plates of both kinds can live in the same installation.
- The keys' button and press-sensor entities follow their key in either direction and keep their entity id, name, area and automations.
- **If you ran discovery on 3.31.1** and a two-button plate stopped working: update, then run **1. Load Project Overview** and **2. Load Existing Installation** once.
- A plate whose keys have no link in any module stays in the generic layout, as before 3.31.1.

## 3.31.1

**Requires `nikobus-connect` 0.57.1.**

### Two-button wall plates work (nikobus-connect #184)

The keys of the 05-060 two-button plate were created at the wrong bus addresses: the library used the generic two-key layout, while the plate sends its keys where a four-button plate has its right-hand pair. A press matched no module (`module_address` and `channel` empty in `nikobus_button_pressed`), no link landed on the keys, and pressing the key from Home Assistant sent a frame nothing listens to. An install with 14 of them showed it on the bus and in its output modules.

- The 05-060 (and 4\*-072), and the same plate with feedback LEDs, 05-061 and 05-060-02, now get their keys at the addresses they send, like the 4\*-082 already did. Push-button and switch interfaces are unchanged.
- Run **1. Load Project Overview**, then **2. Load Existing Installation**, once after updating: the keys move to the right addresses and their links are read.
- The keys' button and press-sensor entities move with them: they keep their entity id, name, area and the automations built on them.
- A manual config generated from a `.nkb` project file gets the right addresses too.

## 3.31.0

**Requires `nikobus-connect` 0.57.0.**

### Motion detectors: occupancy and light-level sensors

A user logged two motion detectors with Nikobus interface (`05-7*5` / `430-00500`) for three days. Each sends four frames: its output on and off, and the light level at the sensor above and below the threshold set on its potentiometer. The integration knew only the output pair, as two push buttons; the light pair was logged as a press from an unknown button.

- Each detector now has an **Occupancy** sensor (on when its output switches on, off when the run time has elapsed) and a **Light level** sensor (on above the threshold, off below), on the detector's device. Both keep their last state across a restart, since the detector cannot be asked for it, and exist whatever press-entity classes are selected.
- The library inventories all four frames as keys 1A (on), 1B (off), 1C (light) and 1D (dark), with their press entities and events. Run **1. Load Project Overview** once to add 1C and 1D to a detector inventoried before; the two sensors work without it.
- A link programmed on the light or dark event now resolves to its key.

## 3.30.7

**Requires `nikobus-connect` 0.56.3.**

Fixes from a second audit of 3.30.6; the library's own fixes (a cancelled scan poisoning the next one, the inventory ending while identity reads were still queued, a Feedback Module answer filed under the wrong output group) are in 0.56.3.

- **Module, channel and scene edits take effect when you close the dialog.** Customize a module, edit a channel, and create, change or delete a scene saved to the integration's stores but left the options unchanged, and Home Assistant reloads an entry only when its options change. Entity types, cover travel times and new or deleted scenes only appeared after a manual reload. The dialog now reloads the integration itself.
- **Reconfigure works while the integration is running.** It tested the new connection on the port the running integration holds, so it always failed with "cannot connect". An unchanged connection is no longer tested; a changed one is tested after the integration is stopped, and the old connection is set up again if the test fails. The entry's identity follows the new connection, and a connection another Nikobus entry already uses is refused.
- **The options dialog refuses to run while the integration is not loaded.** During a setup retry (PC-Link unplugged at boot) the scene list was empty, and saving a scene rewrote the scene file with that one scene.
- **The manual module file can no longer empty the module store.** A file with no readable module (an empty group, a wrong shape) replaced every module with nothing; it is now ignored with a warning. A file copied from the `.storage` store, whose single group is `nikobus_module`, keeps each module's own type instead of giving every module that group name. Duplicate addresses and unknown module types are reported, and a button file's channel count written as text (`"4"`) is accepted.
- **Generated manual files and the uploaded `.nkb` are written atomically.** A write cut short no longer leaves a truncated file behind.
- **The "No buttons configured" repair starts the inventory in the background.** It ran the whole inventory inside the dialog, and any refusal came back as "Unknown error".
- **A setup failure of any kind releases the port.** Only Nikobus errors from the connection step stopped the coordinator; anything else left the serial port or bridge socket open until a restart.
- **`nikobus.query_module_inventory` goes through the same path as the bridge buttons.** Without fields it runs the inventory with the manual-file fallback, with an address the module scan; progress and phase are tracked as for the buttons. The register-range mode is unchanged.
- **Covers.** A motion started at the wall during the end-stop margin of a full travel is no longer stopped by that travel's deferred stop frame. A position move whose new direction was pushed on the bus before the module acknowledged it now still gets its stop frame at the target.
- **`nikobus_button_operation` on the initial press says `pressed`,** with no duration, as documented; only the release carries `released` and how long the key was held.
- **The PC-Link clock is not set while a scan or a maintenance run is reading the bus.**
- Missing translations added for "no modules known", the repair's "not loaded" and the reconfigure success message, in English, French and Dutch.
- **Tests and CI.** The tests use the real `voluptuous` when it is installed, so form and service schemas are actually validated, and CI installs exactly the requirements in the manifest instead of a years-old library.

## 3.30.6

**Requires `nikobus-connect` 0.56.2.**

Fixes from an audit of 3.30.5 and the library; the library's own fixes are in 0.56.2.

- **A setup failure no longer leaks the serial port.** When platform setup or the first refresh failed after the connection was opened, the coordinator was left running; the next attempt then failed to lock the port. Any failure after the port is open now stops the coordinator first.
- **Outputs enabled by a `.nkb` import appear at once.** The import unlocked `not_in_use` channels and scheduled a reload, but the reload rebuilt the entities from a cached routing; the new entities only appeared after the next discovery or a restart. The cache is dropped by the import, and by an unload, so a reload never reuses the previous run's.
- **Scenes and grouped covers go through the normal write path.** They wrote a whole module image from the buffer, bypassing the read a stale group gets before a write (3.30.5), the merging of requests, and the failure handler: an output switched at the wall since the last poll was switched back by a scene, and a lost frame was silent. They now queue one request per channel they name; the library merges them into one frame per group as before.
- **A reconnect can no longer start twice.** The guard against a second connection-lost notification was checked before two awaits, so a notification arriving during them started a second reconnect on the same connection. Noted before any await now.
- **In Feedback-Module mode, one failed read is not a silent bus.** The safety poll often reads a single group; one timeout then counted as "every read failed" and dropped a healthy connection. The reconnect now also needs that nothing else on the bus was heard in the last fifteen minutes.
- **A key-driven switch marks a module heard only when it answered.** The library falls back to a direct write when the module does not answer its read; the entity still marked the module heard, clearing its Repair issue and back-off while it stayed silent.
- **Central-function scenes no longer render on every poll.** Each render rebuilt the scene's attributes from the whole entity registry; the scene is event-driven and ignores general coordinator updates now.
- **Translations:** French and Dutch gain the `nikobus.refresh_module` service and its two error messages; the error for `nikobus.send_button_press` without an address exists in all three languages; the service has an icon. A test now keeps the three languages' keys identical and checks every raised translation key.

## 3.30.5

**Requires `nikobus-connect` 0.56.1.**

- **Switching one output no longer switches others back** (#557). A switch or dimmer module is written six outputs at a time, from the state Home Assistant last knew. A light switched off at the wall seconds before, not yet seen by Home Assistant, came back on when an automation switched on another output of the same group. The library now reads a group first when its state is older than three seconds or unknown; a state heard recently (a pushed frame, a poll, a write of our own) costs no read. Answers and pushed frames are stored with any write still on its way laid back on top, so a frame arriving just before a command cannot undo it.
- **A light or switch driven by its feedback key changes state once.** Since 3.30.0 the library reads the module before pressing the key and after it; the answer to the first read still showed the old state, so the entity went ON → OFF → ON on every switch (three recorder entries, and automations on the entity's state fired on the intermediate ones), while the lamp switched once. The entity now keeps the state it was asked for until the command is complete, then shows what the module reported once. A toggle goes straight from the old state to the new one the same way.

## 3.30.4

**Requires `nikobus-connect` 0.56.0.**

- **Keys listed by their address alone get their links.** Without a PC-Link, `nikobus_button_config.json` often lists keys by the address seen when pressing them, without the button's own address — which is what the modules' link records name. Those keys got no links: `controlled_by` stayed empty, a wall press did not refresh the outputs it drives, and they were flagged as legacy. *2. Load Existing Installation* now attaches each record to the key by the exact frame the module listens for. Run step 2 once after updating.
- README (*Installs without a PC-Link*): the single-key form now gets its links; entries named `DISCOVERED …` without `linked_button` are skipped, which hits files written by releases before 3.0, and how to tell their real keys from bus noise.

## 3.30.3

**Requires `nikobus-connect` 0.55.1.**

- **Compact 05-008-02 dimmers are recognised in *Verify module programming*.** They report family byte 0x80 instead of the 0x30 of the full-size dimmer; 3.30.1 stopped calling that a type mismatch, and with the library now knowing the byte they show as dimmers with their family check passed.

## 3.30.2

- **Upgrading from 0.6.x keeps your entities** (#552). Releases 0.6.x / 0.7.x keyed entities `nikobus_<addr>_<ch>`, `nikobus_switch_<addr>_<ch>` and `nikobus_button_sensor_<addr>`; 0.8.0 moved to the current format and nothing ever re-keyed the old entries, so an upgrade replaced every light, switch, cover and button sensor — entity ids, names, areas gone, and helpers built on them (*Change device type of a switch*) deleted by Home Assistant. The one-time config-entry migration now re-keys them first (the platform tells a dimmer light from a relay switch or a cover), so the entities created after discovery reuse their registry entries. Only exactly those old shapes are touched; an entity whose new id already exists is left alone. Installs that already upgraded cannot be repaired this way: their old entries are among Home Assistant's deleted entities.

## 3.30.1

**Requires `nikobus-connect` 0.55.0.**

- **A power cut no longer reads as a reprogrammed dimmer.** A 05-008-02 dimmer writes state into its memory when power drops, inside the part its checksum covers, so the daily programming-change check raised "Nikobus module … was reprogrammed" after a power cut that caught a channel in a new state, although nothing was programmed. The baseline now also keeps those bytes (four read-only block reads); when the checksum moves, they are read again, and if they alone explain the new checksum exactly, the baseline is updated silently with an info line in the log. Any other change still raises the issue. Baselines recorded before this version have no such bytes yet: run *2. Load Existing Installation* once to record them (it also clears a warning raised by a power cut).
- **A family byte the integration does not know is no longer a "problem".** *Verify module programming* marked a module whose status byte it did not recognise as stored under the wrong type, and the programming health as a problem (seen on 05-008-02 dimmers). An unknown byte is now reported as unknown, with an info line in the log asking to report it; only a byte of another known family is a mismatch.
- **Load Project Overview falls back to the manual files whenever no PC-Link inventory comes of it** (#550). A Feedback Module or a PC-Logic answers the PC-Link probe too; step 1 took that answer for a PC-Link, the inventory came back empty and `nikobus_module_config.json` / `nikobus_button_config.json` were never read. The same happened with a PC-Link the Nikobus software never stored the project in. Step 1 now skips the probe when the gateway identified itself as a Feedback Module or PC-Logic at connect time, and falls back to the files (or a `.nkb` in `/config`) whenever the probe ends without any output module.
- **No entity is removed while no output module is known** (#550). On a first start after an upgrade from a much older version the module store is still empty; the orphan cleanup then removed every entity, and Home Assistant deleted the helpers built on them (*Change device type of a switch* and the like). The cleanup now waits until the inventory is loaded.
- **A module that never answers no longer drops the connection.** A stored module absent from the bus (a test module created in the Nikobus software, at 1234 on a real install) was the only silent group in many Feedback-Module safety polls; its read failed, the cycle counted as "every read failed", and the integration reconnected a healthy bus, while each failed read held the bus for some fifteen seconds. The bus now counts as silent only when a module that has answered before goes quiet. A module that has never answered, while others do, is read once an hour after three failed cycles and named in a Repair issue (*Nikobus module … does not answer*) that says how to remove it; it returns to normal polling as soon as it answers.

## 3.30.0

**Requires `nikobus-connect` 0.54.0.**

- **Links that were never there are cleaned up.** The button store only ever added links, so it kept what older versions had filed: on an 8-key feedback button, every first-row link appeared a second time on the key below it, some links twice under an older mode label or timer, and a link the PC-Link still remembers but no module executes. They showed in `controlled_by`, and a press read module groups it does not drive. Discovery now replaces the stored links of every output module whose own table it reads in full with what that table holds; modules it cannot read in full keep theirs. Run *2. Load Existing Installation* once after updating.
- **A light or switch driven by its feedback key is read before and after the press.** With an address in the *LED on / off key* fields, Home Assistant pressed that key blindly: with a toggle key (impulse mode), `light.turn_off` on a light already off switched it on, and a lost press left the entity showing the requested state until the next poll. The channel is now read first and the key left alone when nothing needs to change; after the press it is read again, an output that did not move is set directly with a warning in the log, and the entity shows what the module reported. `light.toggle` and `switch.toggle` decide from the module's state.
- *Simulated press repeats* applies to every press from startup, the feedback keys included; it used to take effect from the first press Home Assistant sent itself.

## 3.29.0

**Requires `nikobus-connect` 0.53.0.**

- **PC-Logic logic outputs, take two.** 3.28.0 looked for them in the vendor's spelling of the address and lost them to the Central Function classifier, so a logic function became a scene and its frames stayed unknown presses. The library now reads the PC-Logic's own table of the frames it can emit, and files each logic output under the PC-Logic with the software's number: *PC-Logic 8DC8 L01*. The two frames of a function (on, and the plate's second key for off) are known presses that refresh the outputs they drive, and the links show in `controlled_by`. What no PC-Logic lists stays a Central Function.
- **The safety poll judges silence per module group.** A Feedback Module pushes one group of six outputs at a time, so a module heard on channels 7–12 can still be silent on 1–6. The five-minute safety poll in Feedback-Module mode now reads the silent groups, not whole modules.
- **Reading a module on demand.** `homeassistant.update_entity` on an output entity reads that entity's module group whatever the mode (3.28.0 had reduced it to the safety-poll filter), and the new `nikobus.refresh_module` service reads one module, one group or both, by address. An address that is not an output module is a validation error.
- **A broadcast Central Function fires the frame the modules listen for.** A scene of the PC-Logic / PC-Link address class is stored by the canonical address its link records decode to; activating it sent that address as the frame, which no module listens for. It now sends the conversion (`384100` fires as `#N002087`) and watches it for `nikobus_scene_activated` too. Light-scene CFs on real buttons are unchanged. Reported against a PC-Logic output; the PC-Link case follows the same arithmetic and still wants a confirmation.

## 3.28.0

**Requires `nikobus-connect` 0.52.0.**

- **An output switched by a PC-Logic logic function is refreshed.** A logic output fires like a key — PC-Logic `8DC8` puts `#N002087` / `#N402087` on the bus for L01 on / off, 0.6 s after the key that triggered it — but no plate owns that address, so the link the switch module held on it was dropped at discovery, the frame was logged as `Press from unknown button`, and in Feedback-Module mode the output it switched was never read again. The library now inventories such buttons from the output modules' link tables (PC-Logic logic outputs, and the software's virtual input banks); the integration shows a logic output as *PC-Logic virtual output 684100* under the PC-Logic's device, next to its inputs, and a bank key as *Virtual button 3CF006* under a new *Virtual buttons* category. Their links appear in `controlled_by`, the frame is a known press that refreshes the outputs it drives, and the *Virtual buttons* class, empty until now, gives them press entities when ticked.
- **A safety poll in Feedback-Module mode.** With the Feedback Module option on, the integration ran no poll timer at all: a module the Feedback Module does not track, or one switched without a press the integration could attribute, kept the state of the initial sync. It now reads, every five minutes, the modules it has heard nothing from in that long — pushed, polled or read after a press — and only those, so a tracked module costs nothing on the bus and a fully tracked install sees no query. Old PC-Links (`prior_gen3`) stay push-only.

## 3.27.0

**Requires `nikobus-connect` 0.51.0.**

- **The cover travel model moved to the library.** The arithmetic that turns run times and elapsed time into a shutter position — backdated starts, re-targets in flight, the clamp at both ends — is `nikobus_connect.travel.TravelCalculator` now; `nkbtravelcalculator.py` keeps the integration's name for it on the integration's clock. No behaviour change. Last of the four moves that started with 3.24.0: the press state machine, the store helpers, the discovery arithmetic and the travel model are the library's, and what the integration keeps is Home Assistant's.

## 3.26.0

**Requires `nikobus-connect` 0.50.0.**

- **The discovery arithmetic moved to the library.** The progress percentage — stage weights, response-driven identity, the probe sitting near the end, the rescaling of a partial run — is `nikobus_connect.discovery.progress` now; the coordinator hands it its counters. The post-scan reconciliation — eviction of the modules the probe found silent after a full sweep, the status of every button, the clearing of a keep on a button that gained links — is `discovery.store.reconcile_inventory()`. What stays here is what is Home Assistant's: the probe call, the status messages, the Repairs issues, the saves. The sub-phase names, the weights and the legacy-keep flag in `const.py` are the library's values now. No behaviour change. Third step of moving protocol knowledge down to the library.

## 3.25.0

**Requires `nikobus-connect` 0.49.0.**

- **The store helpers moved to the library.** Member sets, the `controlled_by` index, the button status after a scan (active, residue, input-only), whether a central function is a shutter group or a light scene, the routing graph, and the project file's colour-controller links are questions about the shape of the library's own records; they are answered in `nikobus_connect.discovery.store` now. `nkbreconcile.py` keeps one rule, which central functions become scene entities, and re-exports the rest, so every platform keeps its imports. `INPUT_ONLY_BUTTON_TYPES` is built from the library's catalogue names instead of being spelled out here. No behaviour change. Second step of moving protocol knowledge down to the library.

## 3.24.0

**Requires `nikobus-connect` 0.48.0.**

- **The press state machine moved to the library.** How a key press is inferred from its frames — wire-time duration, the 1/2/3 s hold milestones, the burst-tolerant release patience — is bus knowledge, and it now lives in `nikobus_connect.press`. The integration keeps what is Home Assistant's: the `nikobus_button_*` events and their payload, the per-address signals, the release watcher on the event loop, and the reads of the modules a key drives. No behaviour changes: every event, payload field, threshold and delay is the same; `SHORT_PRESS` and `BUTTON_TIMER_THRESHOLDS` in `const.py` now re-export the library's values. First step of moving protocol knowledge down to the library.

## 3.23.5

- **Fixed: the legacy-buttons repair closed itself without showing anything.** Clicking *N Nikobus button(s) flagged as legacy* went straight to "The issue is repaired!": Home Assistant starts a repair flow by passing `{"issue_id": …}` to its first step, and the flow read that as a submission with nothing selected — so it purged nothing, Home Assistant deleted the issue, and the next full scan raised it again. The review form now lives in a step of its own, which the first step opens without input. Diagnosed to the line by @roswennen (#540).
- **You can keep a legacy button for good.** The review has a second list, *Buttons to keep*, next to *Buttons to remove*. A key used only for Home Assistant automations, or an interface you have not wired, is meant to have no links; ticking it there stops later scans from flagging it. Kept buttons stay in the review, pre-ticked, so unticking one undoes it, and a kept button that later gains links loses the keep by itself, so a relapse is asked about again. A button in neither list is left as it is, as before. Ticking the same button in both lists is refused with a message, and nothing changes.

## 3.23.4

**Requires `nikobus-connect` 0.47.0.**

- **A command the module never acknowledges is reported, and the entity stops pretending.** A switch, light, fan or cover command returned as soon as the library queued it; when the exchange then failed after its last attempt, the only trace was a library log line and the entity kept the state it had asked for until the next poll — forever in push-only mode. Every output command now passes the library a failure handler: the optimistic state is dropped so the entity shows what the module last reported, and a warning names the entity and the error. The cover also drops the target position it was heading for.
- **Stopping a cover-as-light presses the key of the running direction** (the entity is "on" while the cover opens), as the cover-as-switch does since 3.23.2.
- **Discovery and maintenance runs started from a button end with the config entry.** They lived on the hass-wide task list, which an entry unload does not cancel; a run finishing after the unload saved storage and reloaded an entry that was gone. They are created on the config entry's own task list now.
- From the library floor: one attempt on the bus fits the caller's wait (a dead module no longer holds the bus lock for 45 s and fails a whole poll cycle), and switch and roller records report their hash-chain byte as such.

## 3.23.3

**Requires `nikobus-connect` 0.46.0.**

- **The RGB plinth light (340-00111) and the mono RGB controller are lights.** 3.23.2 left them as devices with no entity; the library now routes device types 0x45 and 0x47 to the RGB module bucket, so each gets the same light as the 340-00112 controller: on and off by pressing the keys the `.nkb` import links to it, state from the same query the controller answers. The plinth light's state image has not been captured yet — the entity shows the on flag of byte 1, and its colour flags may read differently; the first install with one (reported 2026-10-01) is where that gets confirmed. No change in the integration itself.

## 3.23.2

**Requires `nikobus-connect` 0.45.0.** The library floor moves so existing installs pick up its audit fixes on the next restart: a set-output command can no longer be lost to a state read landing on the shared buffer, a deduplicated state read is answered instead of timing out (and no longer triggers a spurious reconnect on one-module installs), a reconnect closes the previous transport first, the PC-Logic input table is actually read, the audio count header is read where the vendor writes it, and a wall key programmed to drive an audio zone stays a wall key.

- **Fixes from the 2026-10-01 code audit.** A module scan no longer waits forever on an install whose only modules are an interface or an RGB controller: the scan's "is there anything to scan" filter is the library's own set. The RGB light's on/off guard reads the state the entity shows instead of a polled image that can be stale for as long as nothing refreshes it (push mode, a linked plate the store does not know), where turn-off had become a no-op and turn-on a toggle to off; a dedicated on or off key is pressed regardless. `verify_modules` and `backup_modules` persist the CRC baseline they record, so a cleared Repair issue stays cleared across a restart; their report lists only the modules of that run and names the addresses asked for that are not output modules; a backup that cannot be written raises a translated error and writes each file through a temporary name. Reconfigure writes the hardware and polling settings to options, where the coordinator reads them first and where the Options flow writes them, and keeps the settings it does not show (`press_repeat`). `sync_pc_link_clock` reports a silent PC-Link as a translated error instead of "Unknown error". The `.nkb` lookup no longer scans the config directory on the event loop. Device names honour the imported `.nkb` name on every registration path (audio, PC-Logic, interface and RGB modules reverted to the discovery description on each restart), the RGB controller's two registrations agree on its model, and modules filed as `other_module` — the RGB plinth light, the mono controller, any catalogued type nothing drives yet — get a device-registry entry under their name. Audio zones are built from every record of a trigger, so a key driving several zones keeps them all, and a wall key programmed to drive a zone (nikobus-connect 0.45.0 files it on the key) is found there too. Purging a stale module removes its Repair issues. Stopping a cover-as-switch presses the key of the running direction, not the close key. Diagnostics count a module's channels from the list the store keeps.

## 3.23.1

**Requires `nikobus-connect` 0.44.0.**

- **The library floor moves to 0.44.0** so existing installs pick up its two discovery reads on their next restart: the Audio Distribution module's link table is read to its record count instead of a fixed band of about 105 records (the vendor allows 1864), and the PC-Logic's own input table — the keys that feed its logic — is read in full and reported in the log for validation, not yet turned into entities. No change in the integration itself.

## 3.23.0

**Requires `nikobus-connect` 0.41.0.**

- **The RGB controller (340-00112) is a light.** One `light` per controller, on the controller's device: on or off from the state the module answers, and the colour its lit outputs mix to (`colour`, `red`, `green`, `blue` attributes — the controller reports each output as lit or not, never a level, so the readout is coarse by nature). The module is now polled like the output modules, one group per cycle, and re-read after a press on a key that drives it.
- **Switched by its keys, because that is all the bus offers.** The controller accepts no set-output command; every one of its fifteen modes is a key behaviour. Turning the light on or off presses the linked key whose role fits — the on or off key of a two-key mode, a toggle, the start/stop key of a colour scenario, a preset — chosen best first from the library's table of what each key of each mode does. Nothing is pressed when the light already is what you asked for, so a start/stop key never stops a loop you wanted running. Colour and brightness cannot be set: the bus has no way, and the entity does not pretend otherwise.
- **The keys come from your `.nkb`.** The controller's link table cannot be read from the bus — not by the integration, and not by the Nikobus software, which only status-polls it and writes a project file with its settings but no link. Your original project file is the only record, so the `.nkb` import now applies the keys it finds linked to a controller: onto the controller (what the light presses) and onto the plate's key (so `controlled_by` lists it and a wall press refreshes the light). Without an import, or without a key of a usable role, the light is a readout and switching it says so, in your language.
- **Audio media players no longer lose their settings on every restart.** Their unique ids were missing from the set the orphan cleanup keeps, so each setup removed and recreated them — with the entity id, name and area you had given them. They are known now, as is the new light.
- Reported, calibrated and tested against a real controller by @roswennen on #519: the state image, the vendor software's own behaviour on the bus, and the keys.

## 3.22.1

- **A press on an audio trigger no longer tries to read the Audio Distribution module.** Every trigger's op point links to the 05-205 that listens for it, so a press — from a media player, a trigger button, or a wall key relayed by the PC-Link — scheduled the same "refresh the impacted module" read that a wall key gets, on a module that never answers a state query: three attempts of five seconds and an error line per press. The refresh now skips any linked module whose stored type is not one whose state is read (switch, dimmer, roller); a module the store has not classified is still read. Reported by @roswennen on #310.

## 3.22.0

- **You choose which press entities exist.** Options → *Press entities* lists six classes — wall buttons, interfaces, remotes and IR codes, input modules, audio triggers, virtual buttons — and creates press buttons and press sensors only for the ones you tick. An unticked class gets no entities and **no devices**: what it had is removed on the reload that follows, so the device list shows only what you use. Nothing else changes — the `nikobus_button_pressed` events still fire for every key, `controlled by` and shutter travel times still come from the modules, and `nikobus.send_button_press` still works on any address. Most installations run on outputs and their feedback; this makes the entity and device lists look like it.
- **Nothing disappears on upgrade.** An existing installation keeps every class ticked. A fresh installation starts with none.
- **Switching a class off and on again loses nothing.** Before an entity or device of an unticked class is removed, its entity id, name, icon and area are kept in the button store, and put back when the class is ticked again and it exists once more. Renamed 108 press sensors by hand? They come back as you named them.
- **Fixed: saving hardware or polling options no longer discards the others.** The hardware form replaced the options wholesale, so saving it dropped the .nkb import choices; it now saves over the current options.

## 3.21.1

- **The audio trigger buttons and sensors are created.** 3.21.0 filed the triggers in the store and then lost every entity on them, logging *A device can not be its own via device* 70 times per start — 35 buttons and 35 press sensors on the validating install. The entity platforms hang an op point's device under the store entry's address, which is right for a wall key (the key's device under the plate's) and wrong for an audio trigger, whose op point *is* the store entry: its device was told to hang under itself, and Home Assistant refuses that. A trigger's entities now hang under the audio module that drives them, and carry the *Audio Trigger* model. The media players were never affected. Reported by @roswennen within hours, again.

## 3.21.0

**Requires `nikobus-connect` 0.40.0.**

- **An RGB controller (340-00112) shows up instead of being dropped.** Its device type, `0x46`, sat in the library as *Reserved* pending evidence, so an install with one lost it from every inventory. A user's project file supplied the evidence — the component at the exact address his PC-Link registry reported the type for — and the module is now recognised, named and registered as a device.
- **No entities for it yet, on purpose.** Nobody has read the module's registers, so how its output is driven is unknown; creating a light for it would give you a control that does nothing. The device makes the module visible while that is settled. Same treatment the Audio Distribution module had until its link table was decoded.

## 3.20.1

**Requires `nikobus-connect` 0.39.1.**

- **The audio media players actually appear.** 3.20.0 read a real 05-205's link table correctly — all 35 records, every zone and function — and then created nothing at all. The triggers never reached the button store: the library dropped each one on the step between decoding it and filing it, because a record with no key is discarded there and an audio trigger, belonging to no keypad, had none. Fixed in `nikobus-connect` 0.39.1; the zones now turn into media players as 3.20.0 intended.
- **An audio module keeps its device.** Its triggers are filed under the module they drive instead of among the wall buttons, which is where they belong and also what stops Home Assistant pruning the module's own device for having no entities — the "no device for 8334" in the field report.
- **The module's power key is named correctly.** The fifth byte of a record is the object the function acts on, not a zone, and `0x08` is the module's own Power object rather than "every zone at once". Power keys were showing up as *All zones source toggle*; they now read *Audio Power*, and appear as buttons rather than being counted as a zone.
- Thanks again to @roswennen, who tested 3.20.0 on his install within hours, and settled both points against his project file.

## 3.20.0

**Requires `nikobus-connect` 0.39.0.**

- **An Audio Distribution module (05-205) becomes one media player per zone.** The module was registered for visibility only, with no entities, because nobody knew where it kept its programming. A user with one captured its memory, and it turned out to hold a full link table: per zone, the bus address that switches it on, switches it off, steps the volume up or down, and selects each source. The library decodes that table (`nikobus-connect` 0.39.0) and each zone now appears as a media player with on/off, volume steps and a source list. The trigger addresses are in the entity's attributes.
- **A wall key keeps the entity in step.** The module answers no state query, so a zone's state is what was last commanded — but the PC-Link relays the wall press as well, so pressing *Zone 2 on* at the wall updates Home Assistant too. State survives a restart.
- Thanks to @roswennen, who ran the forensic scans, cross-checked all 35 records against his programmed virtual buttons and confirmed the function map.

## 3.19.3

- **Repair issues and the legacy-button repair flow now name the bridge buttons exactly as they are labelled**, in English, French and Dutch. Several texts still carried the names these actions had in earlier releases: the reprogrammed-module warning asked for *Scan all module links* while the button reads *2. Load Existing Installation*, the legacy-button flow named *Discover modules & buttons*, the corrupt-module and wrong-type issues dropped the *1.* / *2.* prefixes so the text did not point at one specific button, the French *no PC-Link known* error named a wording that does not exist, and the Dutch backup reference was a bare fragment. Eighteen references realigned across the three languages. The *Reason* column labels in the legacy-button table stay in English, because the repair flow renders them literally. Reported by a user following the Dutch wording.

## 3.19.2

**Requires `nikobus-connect` 0.38.5.**

- **Covers run on the travel time programmed into the module, instead of a flat 30 s.** Discovery wrote `30` into every roller channel it created, and the per-channel cover entity used that number as-is — so every shutter of an installation opened and closed on the same invented 30 s until each one was typed in by hand. The run times are on the bus already: each roller link carries the time the module keeps its relay engaged, per channel and per direction, and the integration has been reading them for scene and grouped-cover timing. Every cover now resolves its travel time the same way: a value you set in *Customize a module* wins, otherwise the module's own roller links decide, and 30 s applies only when neither knows. A missing down time still follows the up time. Reported by @roswennen (28 roller outputs, real times 21–120 s).
- **New roller channels no longer carry the `30` placeholder** (`nikobus-connect 0.38.5`), which could not be told apart from a travel time someone had really chosen. Channels that already hold `30` keep it and are treated as unset, so they pick up their link time too; anything else you set is untouched.
- **The travel-time fields show the value actually in use.** *Customize a module* pre-fills them with the resolved time rather than a bare 30, so saving the form writes the real value out.

## 3.19.1

**Requires `nikobus-connect` 0.38.4.** No code change in the integration.

- **A scene that switches every channel of a 12-channel module off now reaches the relays.** The library decided whether to send the second output group (channels 7-12) by looking for a non-zero byte in the state it was about to write — and six zero bytes look the same as "this module has no second group". Switching channels 7-12 off in one scene left the relays on while Home Assistant showed them off, until the next poll flipped the entities back on, looking like lights that turned themselves back on. The library now takes the module's channel count from the inventory (fdebrus/nikobus-connect#148, reported with a full diagnosis by @roswennen); scenes and grouped cover commands are fixed by the library update alone.

## 3.19.0

- **Documentation overhaul.** The README gains a *Commands on the bus* section (when Home Assistant switches an output directly and when it presses the key instead, what that means for plate LEDs and impulse keys, and the verify-and-retry pattern), a *Which port is Home Assistant connected to?* comparison of the PC-Link / Feedback Module / PC-Logic gateways, a table of every Repair issue with its cause and fix, the Bridge device's entities at a glance, and troubleshooting entries for impulse keys, plate LEDs and relay chatter.
- **A dimmer output can be shown as a fan.** *Customize a module* offers **Fan (variable speed)** as entity type for a dimmer-module channel; the channel then appears as a `fan` entity with a speed slider (0–100 % mapped onto the channel's 0–255 level) instead of a `light`, and HomeKit exposes it as a fan with speed. Same bus commands, same state buffer and the same optimistic behaviour as the dimmer light; nothing changes for channels left at the default. For dimmer outputs driving PWM extractor fans (#512), which no longer need a template fan wrapped around a hidden light.

## 3.18.3

**Requires `nikobus-connect` 0.38.3.** No code change in the integration.

- **Several lights or switches of one module switched together are one bus frame.** Each entity used to send its own group write: six lights on one module were six frames 150 ms apart and six relay clicks, the last five redundant. The library now builds the frame when the request reaches the head of its queue, after a 50 ms window in which requests for the same module group join it, so a service call on six lights of one module is one frame, one acknowledgement, one click. Entities on different groups or modules keep their own frames; a single entity is unchanged apart from the 50 ms.

## 3.18.2

**Requires `nikobus-connect` 0.38.2.**

- **A key press from Home Assistant is one write.** The three repeats of a `button.press` (or of an LED trigger, or of a scene) left the PC-Link 150 ms apart, one queued command each, with a poll or a cover command able to slip in between. An impulse/toggle link (switch mode M05) can count that spread as two presses: the lamps go on and immediately off again, or nothing visible happens, while the automation trace is green. The repeats now go out back to back in a single write, at line speed. Reported with measurements by a user driving six driveway spots on one M05 key.
- **The modules a Home Assistant press impacts are refreshed.** The PC-Link never relays the host's own `#N`, so nothing read those modules after a software press and their entities waited for the next poll or feedback push — 7 to 18 minutes on a pushed installation, against seconds after a wall press. The coordinator now runs the same delayed reads an inbound press triggers, once the burst is on the wire; no `nikobus_button_operation` event is fired for it, since nobody pressed a key. An automation can therefore check the state a few seconds after a press and press again only if the impulse was lost.
- **LED key fields explained.** *Customize a module* and the README now say what the LED-on / LED-off address does: Home Assistant presses that key instead of switching the output, so the plate LED follows; empty means the output is switched directly and no LED is updated.

## 3.18.1

**Requires `nikobus-connect` 0.38.1.**

- **The start-up presence probe no longer warns falsely on a quiet bus.** The previous probe only earned an acknowledgement that the PC-Link holds back until it has something else to send, so installations without Feedback Module traffic logged *no Nikobus device answered* on every start (withdrawn a fraction of a second later by the first real command, but logged all the same). The probe is now the `#A` identity broadcast, which the PC-Link answers itself within tens of milliseconds with its own status frame; that frame is also what fills `gateway_address` / `gateway_type` on the Connection sensor. README and Repair text updated.

## 3.18.0

**Requires `nikobus-connect` 0.38.0.**

- **Connected to the Feedback Module's port with the Feedback Module option on: a Repair issue now says so.** Only a PC-Link relays the Feedback Module's state queries; the module's own serial port relays the answers alone, and without the query an answer cannot be attributed to an output group. The result was the two halves of every 12-channel module swapped at the module's polling rhythm — a dimmer shown at 100% that never moved, a light toggling on and off every 66 s. The integration now counts pushed answers against relayed queries and raises *Home Assistant is connected to the Feedback Module's port* (en/fr/nl) after six answers without a single query, asking to turn the option off; polling is the correct mode there. The option's label and description say it too, and the README has a section on it.
- **A state answer that arrives before our own ack is no longer taken as ours** (`nikobus-connect 0.38.0`). While polling, a `$1C` pushed by the Feedback Module for the other group of the same module could be filed as the answer to Home Assistant's query and shown until the next poll. The library holds such an early frame and uses it only when nothing fresher follows the ack.
- **Verify cross-checks the module family.** The status reply carries the family byte (switch 0x10 / compact 0x90, roller 0x20, dimmer 0x30); a module that answers as a family other than the type it is stored as is a *problem* in the *Programming health* sensor (`family_ok`), with a Repair issue *Nikobus module … is not a …* naming both. Its entities and link decoding follow the stored type, so this catches an inventory that is wrong.
- **The Connection sensor names the gateway.** `gateway_address` and `gateway_type` (`pc_link`, `feedback_module`, `pc_logic`) from the status frame the gateway sends behind the probe's ack; `None` when it sends none.
- Housekeeping: the device-registration helpers moved from `button.py` to a new `devices.py` (same names, re-exported from `button.py`); no behaviour change.
- **PC-Link calendar channels show up as what they are.** A link whose trigger is one of the PC-Link's 100 calendar channels (CH001 … CH100, A/B — fired by calendar programs and scenes) used to be dropped as an unknown button. It now appears in an output's `controlled_by` as `Calendar channel CH001A (PC-Link)`, with a device *PC-Link calendar CH001A* under the bridge, no press entity (what the PC-Link emits for it is unknown), and treated as input-only by the reconciliation so it never counts as an orphan. Visible after the next *Scan all module links*.

## 3.17.4

- **Minimum Home Assistant version declared: 2026.8.0.** Since 3.15.5 the integration registers device parents with the device registry's `via_device_id` argument, introduced in Home Assistant 2026.8 when `via_device` was deprecated. Nothing declared that requirement, so HACS let the integration install on an older core, where set-up failed with `TypeError: DeviceRegistry.async_get_or_create() got an unexpected keyword argument 'via_device_id'` (#507). `hacs.json` now carries the minimum, so HACS refuses the installation or update on an older core with a clear message instead, and the README says it. No functional change.

## 3.17.3

- **The "No Nikobus device answered" Repair issue withdraws itself as soon as the bus answers** (`nikobus-connect 0.37.3`, required). The verdict of the start-up probe was only re-evaluated at the next reload: a probe missed on a cold boot — host restart, USB re-enumeration, the PC-Link still resetting when the probe went out — left the warning up for days while every command worked. The library now overturns a silent verdict on the first well-formed frame it receives (a button press, the answer to a command) and tells the integration, which deletes the issue on the spot. The probe also waits a second after the handshake before its first attempt, so a cold boot passes it in the first place. The issue is re-evaluated after an automatic reconnect as well.

## 3.17.2

- **Reprogrammed modules are noticed.** Every output module keeps a checksum of its own programming (function `0x13`, one read-only frame). Home Assistant now records it whenever it reads a module's programming — after *Scan all module links*, *Verify* or *Backup* — and re-reads it ten minutes after start-up and then once a day. A module whose checksum moved was reprogrammed with the Nikobus PC software since its links were last read: a Repair issue names it and asks for a link rescan, the *Programming health* sensor lists it under `programming_changed`, and the issue clears by itself once the module is read again. Nothing is written to any module.
- **Corrupted bus frames are dropped** (`nikobus-connect 0.37.2`, required): a byte flipped between a module and the PC-Link used to pass the PC-Link's checksum and could file an output state under a phantom module address; the module's own checksum inside the frame is now verified as well.
- **Dimmer link labels read as the Nikobus software shows them** (`nikobus-connect 0.37.2`): the M11 / M12 preset in a button's link attributes is the level on the dim controller's 1–10 V scale, `1,0 V … 10,0 V`, where it used to say `1% … 10%`; the M01–M03 dimming-speed setting carries the vendor's wording. Roller *Stop* links (M04) no longer show an operating time. Visible after the next *Scan all module links*.
- A feedback frame pushed by a Feedback Module is now logged at DEBUG (`Feedback frame for module 4707 group 2 — outputs 000000000000`), so the push path can be seen working instead of inferred from the raw bus frames.
- **A start-up where nothing answers on the port is said out loud** (`nikobus-connect 0.37.2`): the library now follows the handshake with a presence probe that the PC-Link or a feedback module used as gateway acknowledges, and any other Nikobus frame relayed meanwhile counts as well. When the port opens but nothing answers — wrong port, PC-Link unpowered, serial handle left dead by the Nikobus PC software — the integration still starts, but a Repair issue names the port and what to check, instead of every command timing out silently. Installations that use a PC-Logic as gateway are not blocked: if the probe stays unanswered there while everything works, the warning can be ignored and clears on the next connection that is answered.
- *Load Existing Installation* now greys out while *Verify*, *Backup* or *Sync PC-Link clock* runs, like the other bridge buttons; it kept its own discovery-only availability check and stayed pressable during a verify.

## 3.17.1

- **Scan all module links no longer collides with polling** (`nikobus-connect 0.37.1`, required). On installations that poll (no Feedback Module), a poll already under way when the scan started — the initial sync after a reload, a running 120 s cycle, a button-triggered refresh — was sent on the bus in the middle of a register read. The two replies garbled each other, the scan saw the module's link table start one block late and discarded the whole module as corrupt, leaving every button on it without links (#502: a switch module with 33 records, all its buttons empty, and the modules probed as absent afterwards). The library now serialises every bus exchange, so a queued command goes out between two register reads, never on top of one. Run *Scan all module links* again after updating.

## 3.17.0

- **Removed: Import LED links from feedback module, and the block-read diagnostic.** Reading a feedback module (05-207) required putting it into link mode — the mode that gates erasing and writing a module — and never became reliable on real hardware. The risk of using the write-enable mode for a read was not worth it, so the **Import LED links** bridge button, the `nikobus.import_feedback_leds` action and the `nikobus.read_module_blocks` diagnostic are gone, and the integration no longer puts any module into link mode. Fill the LED-on / LED-off trigger addresses by hand under *Customize a module* as before. Backup and Verify continue to cover switch, dimmer and roller modules. Requires `nikobus-connect >= 0.37.0`. The real-time state push from a Feedback Module is unaffected.


## 3.16.4

- **Feedback module read completes when the module goes quiet mid-way** (`nikobus-connect 0.36.3`, required). On a real 05-207 the LED import read the output table, the plate table, the LED list and the LED modes, then the module stopped answering; the read now re-enters link mode and carries on, and the last two tables are optional.
- A maintenance button whose run fails now logs the error instead of leaving an unretrieved task exception.


## 3.16.3

- **Feedback module read validated on a real 05-207 and made resilient** (`nikobus-connect 0.36.2`, required). The module serves block reads only in link mode, needs a moment after entering and leaving it, and drops an occasional block while it pushes feedback frames; the read now goes straight to link mode, pauses, retries each block and treats an unreadable LED-mode table as unknown modes. Backup of the feedback module and the LED import work end to end. The LED import now follows the corrected decoder (group table placement per software build, key order A, B, C, D inside a plate).


## 3.16.2

- **New diagnostic action `nikobus.read_module_blocks`.** Sends raw 16-byte (0x10) or 8-byte (0x22) block reads to one module, optionally inside link mode, and returns each block as hex, with unanswered blocks reported as timeouts. Meant for working out the memory access of module types that are not settled yet, such as the feedback module, which so far accepts link mode and the status query but ignores 16-byte reads at blocks 0 and 0x600.


## 3.16.1

- **Feedback module read works through link mode.** On a real 05-207 the status query is answered but block reads are ignored, so 3.16.0's Backup and LED import stopped at the first block. `nikobus-connect 0.36.1` (required) retries the read in link mode, the mode the module is programmed in, and leaves it again in every case. Link mode changes no programming.


## 3.16.0

- **New: Import LED links from feedback module.** A bridge button (and `nikobus.import_feedback_leds` action, with an *Overwrite* option) reads the programming of the feedback module (05-207) and fills the LED-on / LED-off trigger address of every output channel with the wall key whose feedback LED tracks it — the addresses you had to look up and type by hand under *Customize a module*. The key is identified from the plate the feedback module names and from the links discovery already knows; a report of the assignments is returned by the action. Typed addresses stay unless Overwrite is on; imported ones are refreshed on every run. Requires `nikobus-connect >= 0.36.0`.
- **Backup and Verify include the feedback module.** Its image lands in the backup as `<address>_feedback_module.nkm`; the checksum comparison is skipped for it because its coverage is not known yet, and a missing status reply is tolerated.
- **Fix: cover run times from the module links never matched the stored links.** The lookup expected a flat link shape while discovery stores links as per-module output lists, so every cover fell back to the configured or default time. Now read from the stored shape.
- **Fix: the PC-Link clock reply appeared as a phantom module** (`F5FF`, carrying the date as its output state) on installs with a feedback module. Fixed in `nikobus-connect 0.36.0`.


## 3.15.6

- **Fix: discovery scans failed on every module since 3.15.0.** The count-driven scan asks each module for its status first. The module's reply is a `$18` frame, and during the module stage the integration still treated any `$18` frame as "a module button was pressed, discover it" — using the byte-swapped wire address. Each real scan therefore spawned a phantom scan of a module that does not exist, whose status query held the command queue for 15 s while the real scan's register reads timed out one after another. Status replies are now ignored in the module stage; the engine already consumes them from its response queue.
- Ruff findings in the 3.15.5 tests (import order, unused variable).


## 3.15.5

- **Covers: the stop frame at fully open/closed is back, sent after an end-stop margin.** Since 3.14.0 a motion started from Home Assistant that ended at 0 or 100 sent no stop at all and left the relay to the module's own run time. Where that run time is longer than the real travel (a common installer setting) the relay stayed engaged well after the shutter had arrived, and a wall button pressed in that window only stopped the relay — a second press was needed to move the shutter. The stop frame is now sent **End-stop margin** seconds after the estimated arrival (new per-channel setting under *Customize a module*, default 3 s, same as before 3.14.0): the motor still runs into the end stop during the margin, which keeps erasing the position drift, and the relay is released right after, so the wall button acts on the first press. A large margin restores the 3.14.0 behaviour for installs that prefer it.
- The cover's `end_stop_margin` is exposed as a state attribute next to the travel times.


## 3.15.4

- **All bridge buttons grey out while any bridge action runs** — discovery, a programming check or a backup — one bus action at a time, and no more "referenced entity not available" surprises from pressing a second one.
- **Home Assistant 2027.8 / 2027.9 deprecations resolved.** Device parents are now registered with `via_device_id`, device lookups use `async_get_device_by_identifier`, and the orphan cleanup enumerates the config entry's devices instead of the registry mapping — the "deprecated `via_device` parameter" / "uses `device_registry.devices` as a mapping" warnings (24 per start-up) are gone.


## 3.15.3

- **Fix: dimmer modules no longer fail the programming check.** A dimmer's own checksum skips the six bytes between its two link banks; the check computed it over the whole image, so every healthy dimmer was flagged with a false "checksum mismatch" Repair issue. Fixed in `nikobus-connect 0.35.1` (required). Re-run **Verify module programming** once to clear the issue.
- The programming report shows *no second table* as empty instead of 255 on switch and roller modules.


## 3.15.2

- **Fix: "Listener loop failed: 'NikobusDiscovery' object has no attribute 'process_mode_button_press'"** logged on every module-status reply. Status frames arriving outside a discovery run were routed to a discovery method that no longer exists; they are now ignored there (the query layer already consumes them). The backup / verify results were unaffected, only the log was.
- **Sync PC-Link clock stays available during a backup or check.** It only needs two queued commands, so it no longer greys out (and no longer triggers "referenced entity not available" when pressed) while a longer maintenance run is in progress. Discovery still blocks it.
- The PC-Link clock sensor reads the clock as soon as it is added instead of waiting for the first hourly poll (it stayed "unknown" for an hour after every restart).
- Bus frames are logged as "Bus event frame" instead of "Press frame" at debug level.


## 3.15.1

- **Fix: the 3.15.0 buttons and sensors never appeared.** The new hub entities (Sync PC-Link clock, Verify / Backup module programming, PC-Link clock, Programming health) were created at startup and immediately deleted by the integration's orphan cleanup, which only keeps entities whose ids it knows. They are now registered as known; after updating they show up on the Nikobus Bridge device without any further action.


## 3.15.0

- **New: Backup module programming.** A bridge button (and `nikobus.backup_modules` action) reads the complete programming image of every switch, dimmer and roller module — the button links, timers and hash tables the module runs on — into `config/nikobus_backup/<timestamp>/` as one `.nkm` file per module plus a `summary.json`. A lifeline for installs whose Nikobus PC software and project file are long gone. Read-only on the bus.
- **New: Verify module programming.** Asks every output module for its own status (EEPROM-error flag, number of links) and checks the checksum it computes over its memory against the image read back. Results land on the new **Programming health** diagnostic sensor (per-module detail in its attributes) and any faulty module raises a Repair issue naming it. Also available as `nikobus.verify_modules`.
- **New: PC-Link clock.** A diagnostic timestamp sensor shows the controller's own clock (re-read hourly, drift against Home Assistant in an attribute) and a **Sync PC-Link clock** button / `nikobus.sync_pc_link_clock` action sets it from Home Assistant's local time — the controller's calendar functions never knew about daylight-saving changes until now.
- **Covers use the run time programmed into the module.** When a roller channel still carries the discovery placeholder (30 s), its travel time now comes from the roller links programmed into that module (the time the module itself keeps the relay engaged), so the position model and the 3.14.0 end-stop behaviour match the hardware. A value you set on the channel yourself still wins.
- Discovery reads exactly the links each module reports instead of a fixed band, and decodes dimmer ramp times — via `nikobus-connect >= 0.35.0` (required).


## 3.14.0

- **Covers self-recalibrate on every full open/close.** The position
  model dead-reckons from configured operation times, so the estimate
  slowly drifts from the physical shutter (motor ageing, temperature,
  tick rounding). Previously a stop frame was sent the moment the
  *estimate* said the travel was done — freezing that drift in place,
  and `set position 0/100` stopped with no margin at all. Now any
  HA-commanded motion ending at 0 or 100 sends no stop frame: the motor
  runs into its mechanical end stop (erasing the drift), and the roller
  module's own per-channel run time releases the relay — exactly what
  already happens after a physical wall-button full travel.
  Intermediate positions and explicit Stop are unchanged.

## 3.13.2

- **Fix: the A/B latch switch of Modular Interface inputs stayed frozen
  even after 3.13.1** (#485 follow-up). 3.13.1 fixed the input
  *addresses*, and the A/B press sensors started pulsing — but the
  latch switch computed its own addresses instead of reading them from
  storage, still using the old Logic-Module formula. It now uses the
  exact same addresses the sensors listen on (and falls back to a
  type-aware derivation only for malformed entries), so it latches on
  the A signal and clears on the B signal as designed. Its on/off
  commands also transmit the correct addresses now. Logic-Module
  latches were unaffected.

## 3.13.1

- **Fix: Modular Interface (05-206) inputs never updated their A/B
  sensors and latch switch** (#485). The 05-206 computes its input bus
  addresses with a different firmware scheme than the Logic Module
  (05-201), but discovery applied the Logic-Module formula to both —
  so the integration listened on addresses the hardware never emits.
  Hardware captures from the reporter's install pinned the real 05-206
  scheme (and re-validated the 05-201 one on a third unit). Requires
  `nikobus-connect >= 0.34.0`. After updating, press **1. Load Project
  Overview** once — the corrected input entries replace the stale ones
  automatically.
- CI: skip the HACS license check — the repository's PolyForm
  Noncommercial license is real but not in GitHub's detection dataset
  (which contains no noncommercial license at all), so the check can
  never pass by design.

## 3.13.0

- **Key and IR child devices now inherit their plate's Area.** Every key
  of a plate is its own HA device, and none of them ever got an Area
  from the `.nkb` import — on a real install that left ~150 of ~215
  Nikobus devices invisible to Area views and the auto-generated
  dashboard. The Areas import now propagates the plate's room to all
  its children (IR op-points included). Manually-assigned Areas are
  preserved unless Overwrite is ticked.
- **Press-simulation buttons and press sensors are now *diagnostic*
  entities.** They're automation signals and tools, not day-to-day room
  controls — the lights, covers, and switches are. On device pages they
  move to the collapsed Diagnostic section, and auto-generated
  dashboards stop listing ~150 of them as controls. Automations,
  scripts, and manual dashboard cards that use them are unaffected.
- **New import category: Labels.** The `.nkb` import can now apply
  entity-class labels — `Nikobus Output`, `Nikobus Button`,
  `Nikobus Scene` — for one-click filtering in HA's tables and target
  pickers. Additive only: your own labels are never touched, and
  removing one of ours sticks until you re-run the labels import.

## 3.12.0

- **Button plates get the Nikobus application's numbering straight from
  the bus.** The PC-Link registry records carry the same component index
  the Niko software shows (`BP7`), and discovery now reads it (requires
  `nikobus-connect >= 0.33.0`). Plates without an imported name are
  labelled `7: Bus push button, … (1843B4)` instead of the bare generic
  name, so the HA device list cross-references with the Nikobus
  application even on installs without an `.nkb` project file. An
  imported `.nkb` name still takes precedence, and PC-Links that don't
  expose the registry header keep the plain names.
- **Fix: `.nkb` name import now survives restarts without Overwrite.** The
  default (non-destructive) import wrote names into the device registry's
  integration-owned field, which every restart overwrote with the generated
  defaults — the imported names silently disappeared unless the buried
  Overwrite toggle was used. Imported names are now persisted in the
  integration's own storage and re-asserted on every start, so the
  prominent "3. Import Names from .nkb" bridge button finally sticks. This
  also puts the imported name on the device page ("Device info" card), not
  just on entities. Overwrite is back to meaning only "also replace names
  I set myself".
- **Bridge buttons grey out while a scan is running.** All three bridge
  action buttons (inventory discovery, module scan, `.nkb` import) now
  show as unavailable for the duration of a discovery scan — no more
  wondering whether the press registered, no more accidental
  double-triggers (the double-press race window is also closed
  coordinator-side).
- **The two import paths now behave identically.** The
  Configure → "Import from .nkb" form remembers your last-applied
  choices (categories + Overwrite) and pre-fills them on the next visit,
  and the bridge button replays those same settings instead of always
  running its own defaults.

## 3.11.0

- **Discovery: 05-061 button plates (2 buttons with feedback LEDs) are now
  recognised.** PC-Link registry device type `0x05` sat unidentified for
  years, so these plates were silently dropped from every inventory. A full
  discovery log plus the matching `.nkb` pinned the type to the 05-061 —
  three registry records matched the install's 05-061 components on both
  bus address and plate index.
- **Discovery: no more phantom buttons or "Unknown device type 14/24/34"
  warnings from PC-Link filler pages.** The PC-Link's registry starts with
  a header page (a diagnostic byte-ramp ending in a magic marker plus the
  record count), and reads past the last record wrap back into ramp pages.
  The scan now reads the header's record count to bound the sweep and
  skips ramp filler outright — previously a ramp page decoded as a phantom
  05-060 button at a nonsense address and later ramps fired spurious
  unknown-device warnings. Units that don't expose the header page behave
  exactly as before.
- **`.nkb` import: button plates now carry the same index as the Nikobus
  application.** The Niko PC software labels each plate `BP7: Porte
  buanderie`; the import now applies the index too (`7: Porte buanderie
  (Room)` — the locale-specific `BP` prefix is dropped, the number is the
  data), so the HA device list cross-references one-to-one with the Nikobus
  application. Modules keep their plain names.
- **`.nkb` import: unnamed plates fall back to their room.** A plate the
  installer never named (empty label in the Nikobus software) previously
  kept its generic bus-address name; it now gets its room name so the
  device stays identifiable.
- **`.nkb` import: per-key devices renamed from the plate.** Each key of a
  wall plate is its own HA device, previously stuck with the generated
  `Push button 1A #N9A43A2` label. Once the parent plate is matched to its
  `.nkb` name, its keys become `Porte buanderie Key 1A` etc. (the raw bus
  address stays available in the entity attributes). IR op-points,
  PC-Logic input keys and your own renames are never touched.
- As always, import names are **suggested defaults** — any name you set
  yourself wins, unless you explicitly run the import in overwrite mode.
  Requires `nikobus-connect >= 0.32.0`.

## 3.10.3

- **Fix: spurious "Unknown device detected" warnings from corrupted discovery
  frames.** Discovery/inventory frames (`$18`/`$2E`/`$1E`) were forwarded to
  the device classifier without a CRC check, unlike every other frame class
  the library handles. A bit error on the wire — cable, connector, USB-serial
  adapter noise — could sail through and be logged as a new "unknown device
  type" (sometimes seeding a phantom module/button), even though the bus
  data itself was fine. Requires `nikobus-connect >= 0.30.2`.
- **Fix: `.nkb` import can now enable output channels the bus scan left
  hidden, not just rename ones that already have an entity.** The register
  scan reads link records, never channel names — Nikobus modules don't store
  per-channel text on the bus — so every output channel starts as the
  internal `"not_in_use output_N"` placeholder, and no entity is created for
  it. Previously the `.nkb` import could only **rename an entity that
  already existed**, so a channel with none stayed hidden forever with no
  way out except manually using **"Customize a module."** The import now
  writes the `.nkb`'s real output name straight into the channel (when no
  entity exists for it yet) and reloads, so the entity is created directly.
  A user's own "Customize a module" changes (including explicitly disabled
  channels) are never touched. The import button's log line now reports how
  many outputs were newly enabled.

## 3.10.2

- **Fix: wrong bus addresses on `.nkb`-bootstrapped multi-key buttons.** The
  per-key addresses generated in 3.10.1 didn't match what the bus actually
  emits on a press, so the keys appeared but automations/press-events never
  fired. They're now derived exactly as a PC-Link inventory would
  (`convert_nikobus_address` + key offset). Requires
  `nikobus-connect >= 0.30.1`. Re-run **"Bestaande installatie laden"** after
  updating to regenerate the button file with the correct addresses.

## 3.10.1

- **`.nkb` bootstrap: multi-key wall plates are expanded to all their keys.**
  A 2/4/8-button plate now becomes a single button with an op-point per key
  (`1A`/`1B`/`1C`/`1D`…) instead of collapsing to `1A`. Without this the
  module scan dropped every non-`A` key (a 4-button kept only one key's
  links; many 2-button plates came back empty). Requires
  `nikobus-connect >= 0.30.0`.

## 3.10.0

- **Bootstrap from a `.nkb` when there's no PC-Link (and no config files).**
  Discovery now has a third inventory fallback: after (1) probing for a
  PC-Link and (2) reading `nikobus_module_config.json` /
  `nikobus_button_config.json`, it will (3) generate those two files from a
  Nikobus **`.nkb`** project export dropped in your config dir. Every module
  (address, model, channel names) and every button (address, name) is read
  straight from the `.nkb` and written to disk **as a backup**, then loaded
  normally. Existing config files are never overwritten. Roller run-times
  default to `40` (the `.nkb` doesn't store the per-shutter value) and
  button→output links still come from **"Scan all modules"**. Requires
  `nikobus-connect >= 0.29.0`.

## 3.9.3

- **Fix: named scenes disappeared after a module re-scan (regression in
  3.9.2).** A plain module re-scan overwrites the stored Central Functions
  with the freshly discovered ones, which carry no name — the `.nkb` names
  live only on the stored records. Since 3.9.2 stopped surfacing *unnamed*
  button-driven scenes, that name wipe silently dropped every named scene on
  the next re-scan. Re-scan now **carries the `.nkb` names over** to the
  matching CF (by address, then by member set), so named scenes survive a
  re-scan. Re-importing the `.nkb` also now reloads immediately, so scenes
  reappear without a restart. **If your scenes vanished: re-import the
  `.nkb` once to restore the names.**

## 3.9.2

- **Unnamed "phantom" scenes are no longer surfaced.** A button-driven
  light-scene (fired by a real wall button or IR input, e.g. addresses such
  as `829201` / `AA2481` / `84DFFC`) is only surfaced as a Home Assistant
  scene once the `.nkb` import has matched and **named** it. An unnamed one
  is just a button you already have on the bus — surfacing it as a nameless
  scene only duplicated that button. Named scenes from your Nikobus project
  (e.g. *Scene - TV*, *CloseHouse - Leave*) are unaffected and still appear,
  and the bare `38xx` central functions always appear. Any phantom scene
  entities a previous version created are cleaned up on the next
  scan / restart. A plain module re-scan is enough to apply this.

## 3.9.1

- **Fix: output state stuck after a physical button press (issue #469).**
  An output toggled from Home Assistant and then changed at the physical
  wall button could stay frozen on the Home-Assistant value — the module
  was read correctly (e.g. `000000000000`), but the entity never updated,
  on the button-driven refresh *or* the poll. The write-diff cache that
  skips redundant re-renders only tracked coordinator-driven writes, so an
  optimistic write (turn on/off, button-operation) left it stale; a later
  update that rendered the same value as the stale cache was wrongly
  suppressed. The cache now refreshes on every state write regardless of
  source, so the corrected state always lands. Most visible on serial /
  PC-Link installs without a feedback module (polling mode).

## 3.9.0

- **Roller central functions are now grouped covers, not scenes.** A
  Nikobus Central Function whose members are *all* roller (shutter)
  channels — including `M01` "open-stop-close" toggle groups — is now
  surfaced as a single member-driving **cover** (open / close / stop)
  instead of a broadcast or directional scene. The cover drives every
  member channel atomically through the per-module commit path (one bus
  frame per module) with a timed stop from the channels' operation times,
  so it is deterministic even for `M01` toggle groups, which a broadcast
  could not be. These covers live under a new **"Central functions"**
  device category. Mixed (light + roller) and light-only CFs are
  unchanged — they stay scenes/broadcasts.

## 3.8.8

- **Scene `outputs` attribute now shows channel names.** Each member of a
  CF scene's `outputs` attribute shows its channel as `Name (N)` — the
  output channel's imported / user name with the channel number in
  parentheses, e.g. `Boudoir - Plafonnier (8)` — so you can read what a
  scene drives without mapping channel numbers by hand. The name reflects
  the `.nkb` channel-name import and any manual rename; channels with no
  name keep the bare number.

## 3.8.7

- **Fix: `nikobus_scene_activated` event carried `name: null`.** Since
  3.8.5 the scene's name lives on its device (the entity name is `None`
  to avoid a doubled friendly name), so the event payload now reads the
  scene name from the device — automations matching on the scene name
  work again.

## 3.8.6

- **`.nkb` name import now renames the scene's own device.** 3.8.5 moved
  CF scenes onto their own ``cf_<address>`` device, but HA never repaints
  a device's name once it exists — so a scene whose name was matched on a
  *later* import (e.g. *Scene - TV* / *Dinner* / *CosiDinner*) kept its
  generic ``Nikobus scene <addr>`` device name even though the name was
  correctly stored on the CF. The import's device-rename pass now
  recognises the ``cf_<addr>`` scene devices and force-applies the CF /
  scene name (taking the scene name, never the trigger button's). Re-run
  **Import Names from .nkb** once and the matched scenes pick up their
  real names. (CFs created directly from the ``.nkb``, like
  *CloseHouse - Leave*, were already correct because their device is
  created with the name in place.)

## 3.8.5

- **Central Function scenes now get their own device, named after the
  scene.** A CF scene whose bus address is also a physical button (e.g.
  *CloseHouse - Leave*, triggered by a *Corridor Master DOWN* wall button)
  was being merged into that button's HA device and shown under the
  button's name — the scene was buried as a sub-entity. CF scenes now
  register a distinct ``cf_<address>`` device under the Scenes hub, named
  by the CF (the directional roller Open/Close scenes share one device per
  CF). The physical button keeps its own device. Entity IDs are unchanged,
  so dashboards and history referencing the scene survive. The matched
  ``.nkb`` scene name is also persisted onto the CF record so the scene
  device keeps the right name on its own device.

## 3.8.4

- **Roller central functions are now actionable from HA.** An imported
  roller central function (a *roller_pair* CF) used to appear as a one-shot
  scene that couldn't move anything: a single broadcast carries both the
  open and close links for its channels, so there was no "direction" to
  trigger. These now surface as **member-driving scenes** that fire the
  shutters directly through the atomic, per-module bus commit — every
  member channel on a module moves **in one frame** (all-at-once, like the
  native Nikobus scene), with a timed stop from the channels' run times:
  - a **2-button** (open+close) function becomes **two scenes** — one
    "… Open" and one "… Close";
  - a **single-direction** function (close-only / open-only) becomes one
    scene for that direction.

  1-button "open-stop-close" (M01) toggles and the other CF patterns
  (light scenes, switch pairs) keep their existing single-broadcast
  activation.

## 3.8.2

Robustness, i18n & cleanup pass — a few user-facing fixes, otherwise internal.

- **Friendlier errors when a command can't reach the bus.** Turning a
  switch / light / cover on or off — or activating a scene — now surfaces a
  clean, translated "communication failed" message when the bus is
  unreachable, instead of the raw library exception. The optimistic UI
  state still rolls back on failure.
- **Complete French & Dutch translations.** Filled in 29 strings that were
  English-only (error messages, the reconfigure form, and the diagnostic
  service descriptions), corrected a stale service field, and added the
  missing translations for the *Send button press* action.
- **Icons for the last bridge button and the services.** The *Import Names
  from .nkb* button and the three inventory services now show their own
  icons instead of the generic fallback glyph.
- **Lighter button handling.** A latch-switch toggle or a simulated button
  press no longer wakes *every* entity on the bus to filter itself out;
  only the affected addresses are notified.
- **Internal tidy — no behaviour or configuration changes.** Removed a few
  unreachable code paths, de-duplicated the storage wrappers and the
  command-error helper, modernised imports / typing across the platforms
  and helpers, refreshed stale in-code / README references, and tidied the
  test suite (closed leaked event loops, strengthened a few weak tests).
  The full test suite stays green.
- **Type-checks against the `nikobus-connect` library directly.** The
  library now ships a `py.typed` marker (0.25.0), so the integration's
  use of its API is type-checked for real — the `ignore_missing_imports`
  override for it has been dropped and the dependency pinned to
  `nikobus-connect>=0.25.0`.

## 3.8.1

- **Fix: don't leak the bus connection when setup fails partway.** If the
  connection opened but a later setup step failed, the bus was left open;
  because only one client may hold the bus, every retry then failed. Setup
  now tears the connection back down before retrying.
- **Cleaner unload.** Platforms are unloaded before the connection stack is
  stopped, and the coordinator is only stopped if the unload succeeded.
- Setup failures now surface translated messages instead of raw text.

## 3.8.0

Performance & logging pass — no behaviour or configuration changes.

- **Per-address wakeups.** A button press used to wake *every* output/button
  entity on a shared bus event, each filtering itself out by address — O(N)
  per press. Presses (and per-module poll refreshes) are now routed by
  address so only the impacted module's / button's entities are notified.
  On a large install that's a handful of callbacks per press instead of one
  per entity.
- **Skip redundant state writes.** Switch, light and cover now diff their
  resolved state before writing, so an unchanged poll cycle is a cheap
  comparison instead of a full re-render. Availability changes and real
  state changes still write.
- **Quieter polling.** A module is only re-broadcast to its entities when its
  bytes actually changed; the coordinator's own post-poll refresh still
  covers everything.
- **Cleaner discovery history.** The discovery-status sensor's state is now
  the coarse phase (`idle` / `pc_link` / `module_scan` / `finished` /
  `error`); the live per-register line moved to a `message` attribute and the
  volatile detail is kept out of the recorder.
- **Standardised log messages** across the integration (one consistent style;
  levels unchanged).

## 3.7.0

- **Import per-channel output names.** The `.nkb` import now also reads the
  name of each output you actually toggle — the light / cover / switch
  behind a channel (e.g. `Appliques Salon`, `Terrasse`) — and applies it to
  the matching entity, not just the module/button device names.
- **Choose what to import.** Settings → Devices & Services → Nikobus →
  **Configure → Import Names from .nkb** is now a form: tick which
  categories to apply — **device names**, **channel names**, **Areas**,
  **scenes** — so you can, say, import channel names without touching the
  Areas you've already organised.
- **Overwrite toggle.** Off by default (suggested names only, a manual
  rename always wins). Turn it on to force the `.nkb` names / Areas onto
  entries you've previously set yourself.
- The **Import Names from .nkb** button stays the one-press path: it imports
  everything, non-destructively.

## 3.6.0

- **Upload your `.nkb` from the UI.** Settings → Devices & Services →
  Nikobus → **Configure → Upload .nkb project file**: pick the export (any
  filename), it's validated (must parse as a real `.nkb`) and saved as
  `nikobus.nkb` in the config directory. Then press **Import Names from
  .nkb**. No more copying files over Samba/SSH.
- **Fix: shutter / roller scenes from the `.nkb` are now created.** The
  scene member channel was read from the wrong field — roller outputs sit
  in output *pairs*, so a roller module's `ObjectAddress` runs `0,2,4,…`
  while Home Assistant numbers the rollers `1,2,3,…`. That made every
  roller-containing group (e.g. `ShuttersSalonCuisine`, `CloseHouse -
  Leave`) fail the member-set match, so 0 were created. The channel is now
  taken from the output's `Prefix` (`O02` → 2), which matches HA's
  numbering for every module type. Re-run **Import Names from .nkb**.
- **CI** (repo): ruff + pytest (py3.12/3.13) + hassfest + HACS validation
  run on every PR.

## 3.5.1

- **Imported device names keep their room** — `Entree (Living)` — *and* still
  get the Area. Nikobus names are often generic and repeated per room (an
  `Entree` in every room); 3.4.0/3.5.0 dropped the room from the name, leaving
  a wall of identical names in entity pickers / automations where the Area
  isn't shown. The room now stays in the name to disambiguate (scenes, which
  have no room, keep their bare name). Re-run **Import Names from .nkb** to
  apply.

## 3.5.0

**`.nkb`-sourced scenes — shutter & master scenes now import as real scenes.**

Light scenes self-identify on the bus (their preset-recall modes), so they
were already surfaced. Shutter / "all-off" / master scenes have no such
fingerprint — they're indistinguishable from an ordinary multi-output
button — so discovery can't tell they're scenes. But the `.nkb` *does* mark
them (the Central-Function grouping). "Import Names from .nkb" now uses that:

- For every named CF group that **isn't** already a discovered light-scene,
  it finds the on-bus address that fires the group by matching the group's
  **member set** against the full routing graph (every button/IR op-point's
  linked outputs), then creates a `scene.*` entity with the group's real
  name (e.g. `ShuttersSalonCuisine`, `CloseHouse - Leave`).
- Activation **fires the trigger address** — so the modules handle roller
  run-times themselves (no HA-side timed stops), exactly like pressing the
  physical button.
- Authoritative, not heuristic: a group is imported only because the `.nkb`
  designates it a Central Function. Multi-output buttons are never promoted
  on their own, and you're never asked to classify anything.
- A group with no on-bus trigger (e.g. `ShuttersUp`/`Down` with no button)
  can't be fired from HA, so it's skipped.
- `.nkb`-sourced scenes are preserved across re-discovery (a re-scan only
  refreshes the auto-detected CFs).

After an import that creates scenes, the integration reloads so the new
`scene.*` entities appear.

## 3.4.0

`.nkb` import v2 — rooms become Areas, and scenes get their real names.

- **Rooms → Home Assistant Areas.** "Import Names from .nkb" now places each
  device in an **Area** matching its `.nkb` room (`Living`, `Cuisine`,
  `Chambre Parents`…), and the device name no longer carries the `(Room)`
  suffix — the Area provides that context. An Area you've already assigned
  by hand is never changed.
- **Scene names.** A named Central Function group in the `.nkb`
  (`Scene - Dinner`, `Scene - TV`…) is matched to a discovered CF entity by
  **member set** — the group has no bus address, but its trigger's output
  links spell out the exact `(module, channel, mode)` set discovery reads,
  so the match is unambiguous (an on-scene and an off-scene on the same
  channels stay distinct because the mode differs). The matched CF's
  device/entity is then named.
- Fixed a latent address-format bug: 16-bit **module** addresses are keyed
  as 4-hex (`0E6C`), 24-bit button/IR addresses as 6-hex (`1843B4`) — so
  module names now match (previously they'd have been missed).

## 3.3.2

- **Fix: the "Import Names from .nkb" button never appeared.** Its
  unique_id was missing from the known-entity allowlist, so the startup
  orphan-cleanup evicted it immediately after the button platform created
  it (visible as the entity flashing in, then vanishing). Added it to the
  allowlist alongside the other two bridge buttons, with a regression test
  covering all three.

## 3.3.1

- Numbered the three bridge config buttons so they show in the intended
  order (**1. Load Project Overview**, **2. Load Existing Installation**,
  **3. Import Names from .nkb**) — HA sorts them alphabetically, which
  otherwise put "Load Existing Installation" first. Display name only
  (EN/FR/NL); entity ids unchanged.

## 3.3.0

**Import device & entity names from your Nikobus `.nkb` project file.**

The Nikobus PC software stores every module / button / IR receiver under a
user-given name (with its room). A `.nkb` is a ZIP holding an MS Access
database; this release reads it directly in HA and applies those names.

- **New bridge button "Import Names from .nkb".** Put your `.nkb` export in
  the Home Assistant config directory (ideally named `nikobus.nkb`) and
  press the button. Names are applied as `Name (Room)` — e.g. the dimmer
  becomes `Dimcontroller (Centrale)`, a wall button `Entree (Living)`.
- **Non-destructive / suggested.** A device or entity you've already renamed
  by hand is never overwritten. Multi-channel modules are named at the
  device level (channels inherit it) so the same name isn't stamped onto
  every channel; single-entity devices get their entity row named too.
- **No external services.** Parsing is pure-Python (vendored Apache-2.0
  `access_parser` + the `construct` dependency); the file never leaves your
  machine.
- Scenes (Central Functions) in the `.nkb` have no bus address, so their
  names aren't auto-applied yet — that mapping is a later step.

## 3.2.1

- **Progress bar now spans 0→100 % per button.** *Load Existing
  Installation* previously opened at 30 % (the combined-pipeline weight of
  the inventory+identity phases it doesn't run); each standalone scan now
  rescales to fill the whole bar.
- Renamed the two discovery buttons to match Nikobus software terminology:
  **Discover modules & buttons → Load Project Overview** (the PC-Link
  inventory read) and **Scan all module links → Load Existing Installation**
  (reading each module's existing programming, Niko's "upload"). Updated for
  EN/FR/NL. Entity ids are unchanged.

## 3.2.0

Requires **`nikobus-connect >= 0.24.0`**.

Scene-centric Central Functions: **one scene, many triggers** — aligned to
Niko's own model (Nikobus software manual §15.6: a "Light scene / Central
function" is a single named output group activated from any number of
inputs via the `MCF` connection mode).

- **Duplicate scenes collapse.** Two buttons / IR codes wired to the
  identical outputs now surface as a **single** `scene.*` entity instead of
  two. Its `triggered_by` attribute lists **every** address that fires it
  (each as `Name (ADDRESS)`), not just one.
- **Cross-references follow every trigger.** A button/binary_sensor on any
  of a scene's trigger addresses shows the `triggers_scene` attribute, and
  the `nikobus_scene_activated` event fires no matter which trigger is
  pressed (the event's `address` is the one actually seen on the bus).
- An on-scene and its separate off-trigger stay distinct (their member
  modes differ), and per-key scenes with different members still split.
- ⚠️ On the first discovery after upgrade, a scene that previously appeared
  under a non-canonical trigger address may move to its canonical
  (sorted-first) trigger address — its `unique_id`/entity id changes once.
  Re-point any automation/dashboard that referenced the old entity.

## 3.1.0

Scene presentation & cross-references (HA-side only, no new dependency).

- **Scenes cross-link with their trigger.** A CF / light scene now exposes
  a `triggered_by` attribute — the wall button / IR code that fires it,
  as `Name (ADDRESS)` — and the triggering button / binary_sensor exposes
  a `triggers_scene` attribute. You can find one from the other at a glance.
- **Human-readable attributes.** Scene members and button "linked outputs"
  now show the module's friendly name with the address in brackets
  (e.g. `dimmer_module_d1 (0E6C)`) plus the level, instead of bare
  addresses.
- **New event `nikobus_scene_activated`** fires whenever a scene's trigger
  address is seen on the bus (physical press *or* HA activation), carrying
  the scene's `address` / `name` / `entity_id` / `member_count` — so
  automations can react to a *scene* firing, not just a raw button press.
- Scenes remain standard `scene.*` entities — activate with `scene.turn_on`.

## 3.0.1

Requires **`nikobus-connect >= 0.23.0`**.

- **Light-scene CFs now surface one scene per trigger / IR code**, keyed on
  the address that actually fires it (e.g. IR `30A` → `9E4E2C`, `30B` →
  `DE4E2C`). Previously every preset/light-scene IR code on a receiver
  collapsed into one mega-scene keyed on the receiver base (e.g. `0D1C80`),
  whose activation frame the bus ignored — so those scenes did nothing from
  HA. Each scene is now individually activatable via `scene.turn_on`
  (including scenes with no physical trigger button). 38xx PC-Logic
  broadcast CFs are unaffected.
- ⚠️ On the first discovery after upgrade the affected CF scene
  `unique_id`s change (receiver-base → per-code wire form), so the old
  merged `scene.nikobus_*` entity is replaced by the per-code ones —
  re-point any automation/dashboard that referenced it.

## 3.0.0

Major release — **please read the breaking changes before upgrading.**

### ⚠️ Breaking changes

- **Legacy friendly-name import removed.** The `nikobus_module_config.json` /
  `nikobus_button_config.json` files are no longer imported to set entity
  names. Entity names now live in Home Assistant's registry and are preserved
  across reloads and re-discovery — set them in HA. The files remain **only**
  as the inventory fallback for installs without a PC-Link; the integration
  logs a warning when it finds them so you know they're otherwise unused. If
  you only kept them for names and you have a PC-Link/bridge, you can delete
  them.
- **Light-scene CF entity ids change.** Light-scene Central Functions are now
  keyed on the address the bus actually emits (the keyed "wire" form, e.g.
  `0D1C9E` → `DE4E2C`). This **fixes activation that previously did nothing**
  and splits a multi-key trigger into one scene per key. Consequently, on the
  **first discovery after upgrade** a light-scene's `unique_id`/entity id
  changes: the old `scene.nikobus_cf_…` entity is replaced by one or more new
  ones. **Re-point any automation or dashboard that referenced the old
  entity.** CF *switch/roller* scenes are unaffected.
- Requires **`nikobus-connect >= 0.22.0`**.

### Added

- **Input A/B latch switch** for PC-Logic (05-201) and Modular Interface
  (05-206) inputs — a persistent on/off mirror alongside the existing
  momentary buttons. The **A** signal latches it on, **B** latches it off, and
  `turn_on` / `turn_off` drive the matching bus frame. Tracks physical presses
  and other controllers, and survives restarts. (Assumes the input emits both
  its A and B telegrams — the normal case.)
- **Reliable simulated presses.** HA-originated presses (buttons, scenes,
  CF/light-scene activation, the latch switch) are sent as a short repeated
  burst instead of a single frame — matching how a real button behaves on the
  bus and fixing presses that "sometimes" did nothing under bus contention.
  Repeat count is configurable (Options → hardware settings; default 3).
- Light-scene Central Functions are surfaced as scene entities.
- Unrecognised button presses are logged at **INFO** ("run discovery to
  populate it") instead of DEBUG, so a newly-seen button is easy to notice.

### Fixed

- Light-scene CF activation now actually fires its linked outputs.
- Modular Interface (05-206) inputs are labelled `MI-INPUT N`, not
  `LM-INPUT N`.

### Internal

- Substantial dead-code removal, de-duplication (shared hub-device,
  routing-cache, input-naming/identity and operation-point helpers), and a
  full correctness review across the integration — no behaviour change.
