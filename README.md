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

## Install

1. `./build.sh`, or take `rollerprimer.whl` from a release. Keep that file name: OrcaSlicer names the plugin after its file, so a version number in it would install a second plugin, and saved process settings would still point to the old one.
2. OrcaSlicer (tested in 2.5.4): main menu, Plugins, the arrow next to Install plugin, Install local plugin, press the button, choose `rollerprimer.whl`.
3. For the calibration, set the printer's address in OrcaSlicer (connection button next to Printer).
4. Tick Activate in the Plugins window. Answer Yes to its one question: network access to the printer, and a thread for the printer jobs. No leaves the plugin off.
5. In the process settings, turn the prime tower off (Multimaterial) and add RollerPrimer (Others, Slicing Pipeline Plugin).

Another printer address later: switch RollerPrimer off and on in the Plugins window, so that OrcaSlicer can ask about it.

Update: install the new `rollerprimer.whl` the same way, choose Overwrite, tick Activate and answer Yes again. Roller positions and push lengths are kept.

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
