# RollerPrimer

An OrcaSlicer plugin for the Snapmaker U1. After each tool change it primes the new nozzle on the printer's own roller, instead of on a prime tower. No new hardware and no change to the printer's configuration.

**State: in development.** The numbers are still being tuned, and the result is not yet as good as a prime tower.

Tested on one real U1: the roller scan. Push calibration and the settings test have so far run only on a simulated printer.

## What it does

It works like the prime tower: switch it on in the process settings, slice, and the G-code is primed. It never starts a print.

| Part | Where in OrcaSlicer | What |
|---|---|---|
| RollerPrimer | Process, Others, Slicing Pipeline Plugin | Adds the roller blocks when you slice, updates time and filament, and checks the finished file. If the check fails, slicing stops |
| Priming settings | Process, Others, Plugin Configuration, Configure | Wipes, push, pauses. Saved with the process preset |
| RollerPrimer calibration | Plugins window, Run, or the Speed Dial | One window: finds the middle of the roller for each tool, measures the push length per tool and filament, and tests the current settings |

Filament names and the printer's address are read from OrcaSlicer. In the calibration window nothing moves until you confirm that the bed is empty, the nozzle and roller are clean, and you are next to the printer.

## Calibration window

**Roller**, once per tool, cold nozzle:

1. **Scan** crosses the roller slowly, twice, and shows the middle: halfway between where contact begins and ends. Nothing is stored.
2. **Move there** puts the nozzle on the roller at the value in the field, so you can look. Not in the middle, or no result from the scan: type another value and press it again. The tool docks first, then goes to the new position.
3. **Accept** stores the position the nozzle is at and parks the tool.

**Push length**, once per tool and filament, about 2 minutes per round. The tool is heated in its dock, picked up and put on the roller as in a print. It then pushes 1 mm at a time until the pressure stops rising. The length is the last step before that. No camera stream may be open meanwhile: it slows the sensor.

## Connect the printer

Needed for the calibration window.

1. Enable LAN Mode on the U1: [Snapmaker's guide](https://wiki.snapmaker.com/en/snapmaker_orca/qsg), sections 2.2.2 and 2.2.3, first step only. The binding steps after it are for Snapmaker Orca.
2. Find the printer's IP address: [Snapmaker's guide](https://wiki.snapmaker.com/en/snapmaker_orca/unstable_connection), Scenario 2, step 3. The same page helps with connection problems.
3. In OrcaSlicer, select your Snapmaker U1, click the connection button next to Printer, enter the address in **Hostname, IP or URL** and press OK. Leave Host Type on Octo/Klipper. OrcaSlicer saves this as a copy of the printer: keep that copy selected.

![Connection button and address field](docs/images/1-connection.png)

## Install

1. Get `rollerprimer.whl`: run `./build.sh`, or take it from a release. Keep that file name: OrcaSlicer names the plugin after its file, so a version number in it would install a second plugin, and saved process settings would still point to the old one.
2. Install and activate it: [OrcaSlicer's guide to local plugins](https://www.orcaslicer.com/wiki/plugins/plugins_local). In OrcaSlicer 2.5.4 two names differ from that guide: Plugins is in the menu next to File, and the button is called Install plugin. After choosing Install local plugin, press the button.

   ![Plugins in the menu next to File](docs/images/2-plugins-menu.png)

   ![Install local plugin](docs/images/3-install-local.png)

3. Answer Yes to its one question: network access to the printer, and a thread for the printer jobs. No leaves the plugin off. If your printer's address is not in the question, do "Connect the printer" first, then switch RollerPrimer off and on.

   ![Permission question](docs/images/4-permission.png)

4. In the process settings, open Multimaterial and turn the prime tower off.

   ![Prime tower off](docs/images/5-prime-tower-off.png)

5. Set the switch next to Process to **Advanced settings**: Simple settings hides the plugin field. Open Others, scroll to Slicing Pipeline Plugin, click Add plugin and choose RollerPrimer. Save the process preset to keep both changes.

   ![Add RollerPrimer in Advanced settings](docs/images/6-add-rollerprimer.png)

6. In the Plugins window, open the rollerprimer row and press the triangle next to RollerPrimer calibration.

   ![Run the calibration](docs/images/7-run-calibration.png)

   Under Printer it should say **Ready**.

   ![Calibration window, connected](docs/images/8-calibration-ready.png)

If the printer's address changes: enter the new one, then switch RollerPrimer off and on in the Plugins window, so that OrcaSlicer can ask about it.

Update: install the new `rollerprimer.whl` the same way, choose Overwrite, then activate it and answer Yes again. Roller positions and push lengths are kept.

Plugin status and errors: [OrcaSlicer's guide to managing plugins](https://www.orcaslicer.com/wiki/plugins/plugins_management).

Pictures: OrcaSlicer 2.5.4 on Linux with RollerPrimer 0.3.2, an example address and a simulated printer.

## Limits

- Snapmaker U1 only, with the standard U1 tool-change G-code. Printing by object is refused.
- OrcaSlicer runs the plugin at export or upload, not while slicing. The preview and the suggested file name show the time without the blocks; the exported file has the full time.
- One stock wipe is counted as 3.0 s and the moves of a block as 1.0 s, from two prints of one model.

## Code

| File in `src/rollerprimer/` | Role |
|---|---|
| `params.py` | The one list of parameters: defaults, limits, combinations that are refused |
| `store.py` | What the calibration window remembers: its settings, roller positions, push lengths, results |
| `block.py` | The roller block, used for writing, checking and testing |
| `generate.py`, `figures.py` | Slice in, slice with blocks out; time and filament figures |
| `checker.py`, `motion.py` | Replays the finished file with a model of the U1's moves |
| `u1.py`, `bench.py`, `analyze.py` | Printer access, the jobs that move it, the sensor numbers |
| `app.py`, `page.html` | The calibration window |
| `config.html` | The priming settings page |
| `ui.py`, `style.css`, `common.js`, `font.py` | Shared by both pages; the font is read from the running OrcaSlicer |
| `plugin.py` | The link to OrcaSlicer |

- After replacing the `.whl` by hand, delete `__whl_extracted__` next to it, or OrcaSlicer keeps running the old code.
- Marks such as `D-48` in the G-code name the design decision behind each changed line, so a file can be compared with its slice.

## Licence

AGPL-3.0-or-later, see `LICENSE`.
