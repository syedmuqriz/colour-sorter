# FUXA web SCADA

> **SUPERSEDED, 2026-10-16.** Node-RED is the SCADA now: it owns the PLC
> connection, the operator board and the historical record. See
> `../nodered/README.md`. The reason is the syllabus this project is studied
> under, not a defect in what is described below.
>
> Nothing here is deleted and nothing here is a lie: the five SVG views, the
> generator that draws them, the analysis and the test suites are the record
> of that work, and the Node-RED generator **imports this project's tag map
> rather than re-transcribing it**, so this file remains the single source of
> truth for the DB1 layout, the writable set and what gets recorded. The DAQ
> history FUXA collected was copied into the Node-RED store, not abandoned.
>
> What was not ported: the plant mimic and the other SVG views, the derived
> event log in `data_log.html`, and alarm acknowledgement.

A browser-based SCADA for the colour sorting line, built on [FUXA](https://github.com/frangoteam/FUXA)
and talking to the S7-1500 over S7comm (ISO-on-TCP, port 102).

This is a **second** operator interface, not a replacement. The KTP700 Basic
panel in the TIA project remains the real HMI. FUXA exists to put the same plant
on a screen that is not a 7-inch panel, and to give the project something a
hiring manager can look at without TIA Portal installed.

## What is in here

| File | What it is |
|---|---|
| `generate_fuxa_project.py` | Builds the entire FUXA project — device, 64 tags, five views, the DAQ configuration and every binding |
| `TIA_PRO1_FUXA.json` | Generated project. A build artefact. **Never hand-edit it** |
| `alarm_history.html` | Source of the alarm-record page. Installed into `runtime/_widgets/` by the generator |
| `data_log.html` | Source of the Data Log page. Installed the same way, with its tag manifest substituted in |
| `fake_plc.js` | A fake S7 server with a crude plant simulation, for testing without PLCSIM Advanced |
| `check_layout.py` | Contrast, size, bounds and overlap check over the generated views |
| `test_daq_config.py` | Checks the logged tag set, the Data Log view and that two builds are byte-identical |
| `test_data_log.js` | Checks the Data Log widget's pure half: ranges, CSV, pagination, coverage |
| `runtime/_widgets/tokens.css` | Generated design tokens, linked by both pages. A build artefact |
| `runtime/` | The FUXA install and its `node_modules`. Gitignored — regenerable |
| `_screens/` | Throwaway preview HTML. Gitignored |

## Run

```bash
cd runtime
node node_modules/@frangoteam/fuxa/main.js --userDir "D:\Project\colour-sorter\fuxa\runtime"
```

`--userDir` is not optional in practice. `main.js` takes `workDir` — where the
project and settings live — from the current directory, but `rootDir` from its
own `__dirname` (`main.js:60-71`), and `_db`, `_logs` and `_widgets` hang off
`rootDir`. Started without the flag it loads the correct project and then
records DAQ into `node_modules/@frangoteam/fuxa/_db`, logs into that package's
`_logs`, and serves `_widgets` from there — where only a README exists, so the
embedded Data Log and Alarm History pages return 404 inside their iframes. The
server answers, the PLC link comes up, and the two pages are empty: a failure
that looks like a widget bug and is not one.

## Build

```bash
python generate_fuxa_project.py 192.168.0.30 TIA_PRO1_FUXA.json
```

The argument is the **PLCSIM Advanced instance IP**, not the host's virtual
Ethernet adapter address. On this machine the instance is `192.168.0.30` and the
adapter is `192.168.0.200`; FUXA runs on the host and dials the instance.

Load the result into a running FUXA:

```bash
curl -X POST http://localhost:1881/api/project -H "Content-Type: application/json" -d @TIA_PRO1_FUXA.json
```

Viewer: <http://localhost:1881/home>

## The write rule

FUXA writes exactly seven tags and nothing else:

```
hmiStart  hmiStop  hmiReset  hmiResetGreen  hmiResetBlue  hmiResetMetal  resetStats
```

The PLC ORs the `hmi*` bits with the physical switches, so each tag has exactly
one writer. Writing `start`, `stop`, `reset` or any output or status tag from
FUXA would make it a second writer and the two would fight. The generator
enforces this — `View.bind()` raises if a write event is attached to a tag
outside the `WRITABLE` set, so the rule cannot be broken by editing the layout.

All buttons are momentary: `mousedown` sets 1, `mouseup` sets 0.

## FUXA format facts, verified against 1.3.4

Checked against the shipped front end and the demo project, not guessed. Two of
these contradict notes this project started from.

- **An item's `type` for a plain bound shape is `svg-ext-shapes-<svg element>`**
  — `rect`, `line`, `path`, `circle`, `ellipse` or `text`. The suffix is the
  SVG element name, **not** the PLC tag name. The front end derives it as
  `"svg-ext-shapes-" + element.tagName.toLowerCase()` and matches gauges with
  `type.startsWith(TypeTag)`.

  Getting this wrong fails *quietly and asymmetrically*: `ranges` are applied
  by element id regardless, so the screen colours itself correctly and looks
  completely healthy, while `getBindMouseEvent` never matches and every button
  silently does nothing.

- **`mousedown` and `mouseup` do work on plain shapes.** The supported trigger
  types are `click`, `dblclick`, `mousedown`, `mouseup`, `mouseover`,
  `mouseout`, `enter`, `select`, `onLoad`.

  A momentary press is invisible to a polling observer — FUXA sends the 1 and
  the 0 within a few milliseconds of each other, so a 30 ms poll of the command
  byte will usually see neither. Test the *effect* (did the machine start?),
  not the bit.

- **`variableId` is the tag's own id**, so `t_<name>` works. The demo project
  uses `"<device>^~^<tag>"` only because that is how its tag ids are spelled.

- Device: `{id, name, type: "SiemensS7", enabled, polling, property {address,
  port 102, rack 0, slot 1}, tags {id: tag}}`.
- `project.demo.fuxap` is UTF-8 **with BOM** — read it with `utf-8-sig`.
- A project is loaded with `POST /api/project` and the viewer is `/home`.
- FUXA does **not** reconnect to a PLC that went away and came back. Re-POST
  the project to restart the device.

## Making the lane bars follow targetCount

The bars cannot scale themselves. A FUXA range's `min` and `max` are static
numbers in the project JSON, and `svg-ext-gauge_progress` takes its own bounds
from `ranges` the same way — both confirmed by reading the 1.3.4 front end. The
division has to happen in the PLC, which is also where it belongs: the PLC
already owns every other derived statistic, and the KTP700 can read the same
three tags.

**In TIA (you, not me):**

1. Add three members to the **end** of DB1 `Machine`, type `DInt`:

   ```
   greenPct : DInt
   bluePct  : DInt
   metalPct : DInt
   ```

2. Add one network, wherever the other statistics are computed. Per lane:

   ```
   MAX (DInt)        IN1 := "Machine".targetCount
                     IN2 := 1
                     OUT := #safeTarget          // Temp, DInt

   CALCULATE (DInt)  OUT := IN1 * 100 / IN2      // -> "Machine".greenPct
                     IN1 := "Machine".greenCount
                     IN2 := #safeTarget
   ```

   The `MAX` against 1 is the point of the whole thing: a bare
   `greenCount * 100 / targetCount` faults the CPU the moment an operator sets
   the target to zero. This is the same guard the existing `LaneTransit` period
   already uses.

   No clamp at 100 is needed. If a count overruns its target the percentage
   goes above 100 and the top segment simply stays lit.

3. Download, then **read the three offsets off the TIA DB editor** and put them
   into `PCT` at the top of `generate_fuxa_project.py`.

**Confirm the offsets rather than assuming them.** Measured against the real
PLC on 2026-10-13, DB1 is **162 bytes**, not the 170 this project's notes
claimed. The recorded map accounts for everything to byte 157, and bytes
158–161 hold two unrecorded `Int` members, both reading 1. Appending three
`DInt`s should land them at `DBD162`, `DBD166`, `DBD170` — but that arithmetic
assumes nothing else is added in the same edit, so read the editor.

Until all three offsets are filled in, the generator keeps the old fixed scale
of 50 and says so on every build:

```
  lane bars      FIXED SCALE OF 50 -- they do NOT follow targetCount.
```

## The production panel

`PANEL_MODE` at the top of the generator chooses what the headline band shows.

### `"simple"` (default)

Four figures, and **every input is a real PLC tag**. No invented constants.

| Tile | Arithmetic | Reads from |
|---|---|---|
| TARGET PROGRESS | `totalCount * 100 / (targetCount * 3)` | `DBD56`, `DBD28` |
| GOOD PARTS | `(totalCount - totalFaultCount) * 100 / totalCount` | `DBD56`, `DBD72` |
| UPTIME WHILE WATCHED | `runMinute * 100 / elapsed` | `DBD86` + FUXA's own clock |
| RATE (PARTS/MIN) | none -- shown as reported | `DBD82` |

`targetCount` is per lane, so the line's goal is three times it. RATE has no
bar because no full-scale value has been defined; inventing one
to make the tile look complete would be the same mistake OEE made.

UPTIME is the only figure here with a caveat, and its label carries it: the
denominator is how long FUXA has been watching, not a planned shift, and it
resets when FUXA restarts.

## OEE

The screen has an OEE panel. It reads `- -` until the PLC supplies the figures,
and it will keep reading `- -` rather than showing an invented number.

**FUXA cannot compute OEE.** A range has a static `min`/`max`, there is no
expression support, and nothing on the display side can divide. All four
figures are therefore PLC-side `Int` tags holding whole percentages, 0–100.

**Two of the inputs are production decisions, not engineering ones**, and must
be DB members an operator can set:

| Member | Type | Meaning |
|---|---|---|
| `plannedMinutes` | `DInt` | Planned production time for the shift |
| `idealCycleSeconds` | `Int` | Seconds per part at the machine's rated rate |

An OEE quoted without stating these two numbers is meaningless. Record whatever
you set them to, because every OEE figure the line ever reports is relative to
them.

**The arithmetic**, all integer, each guarded against a zero divisor the same
way the lane percentages are:

```
availability = runMinute * 100 / MAX(plannedMinutes, 1)

performance  = idealCycleSeconds * totalCount * 100
               / MAX(runMinute * 60, 1)

quality      = (totalCount - totalFaultCount) * 100
               / MAX(totalCount, 1)

overall      = availability * performance * quality / 10000
```

Watch the intermediate width on `performance` and `overall`: both multiply
three terms before dividing, so compute them in `DInt` even though the result
is stored as an `Int`, or a long shift will overflow.

**`totalFaultCount` is standing in for the reject count.** That is an
assumption, and it is the weakest part of this: Quality properly means parts
made right first time, and a transit-timeout fault is not the same thing as a
mis-sorted part. The line also cannot detect a part that slipped past a rod and
was counted in the wrong lane — a known limitation of the machine, documented
in the project README — so the true reject rate is higher than any number this
panel can show. Treat Quality here as an upper bound.

Add the four results to DB1, then put their offsets into `OEE` at the top of
`generate_fuxa_project.py` and regenerate.

## The performance board

A fifth view, **Performance** (`PERF` in the band, *Production Performance* in
the slide-over menu). Four figures, nothing else — no Performance factor, no
Quality, no OEE, because those depend on `IDEAL_CYCLE_SECONDS` and this board
was asked for as a monitoring screen, not an OEE screen. Native SVG bound to
tags, like Root and Mimic; no embedded HTML page.

It is the one dark view. The two operator views are ISA-101 light grey and
stay that way; the board has its own palette (`PF_*`) the way the mimic has
`TR_*`, and `check_layout.py` checks it against its own three grounds.

| Card | Tag | Where the number comes from |
|---|---|---|
| TOTAL TIME (MIN) | `t_totalTimeMin` | FUXA. The OEE script's elapsed-time accumulator, ticked every `OEE_INTERVAL` seconds, rounded to one decimal for display |
| AVAILABILITY (%) | `t_uptimePct` | FUXA. Run time over that elapsed time |
| ACTUAL PRODUCTION RATE (UNIT/MIN) | `t_ratePerMin` | **The PLC**, `DB1.DBD82`. The only PLC-measured figure of the four |
| MACHINE RUN TIME (MIN) | `t_runTimeMin` | FUXA. The script's own accumulation of the PLC run bit, rounded the same way |

**Two of the four are FUXA's own arithmetic, not plant measurements**, and the
view says so on itself rather than only here: both accumulators start at zero
when FUXA starts, so a restart reads as a line that has just begun, and
availability has elapsed time as its denominator because FUXA has no shift
calendar.

`t_totalTimeMin` and `t_runTimeMin` exist only because a FUXA binding prints
the number it is handed: the accumulators behind them carry full float
precision and would reach the screen as `27.333333333333332`. They are those
two values rounded, nothing else, and they are internal tags — no PLC address
was invented for them.

**Availability is not `t_oeeAvailability`.** That one divides the PLC's
`runMinute` by elapsed time, and `runMinute` was observed resetting
mid-session (14 → 1 → 9 → 1), which understates availability after the first
stop. The board uses the run bit sampled every tick instead. Both tags still
exist; only this view's choice is stated here.

**The rate card carries its own warning.** `ratePerMin` read 0 through a
30 parts/min batch on 2026-10-15 and then held 34 for five hours after the
line stopped. Measured again on 2026-10-16 during a steady run it read 36
against 34.7 parts/min counted from `totalCount` — right that minute, and 18
the minute before it. It is shown because it is the only rate the PLC
publishes, and it is labelled on the card.

The LINK field in the shared band is the connection indicator: it reads the
`plcLink` tag, which is `sysType 1` and maintained by the runtime from the
device's own connection status, so it is FUXA's state and not a guess.

Making room for a fifth navigation button cost two labels their full words:
`HISTORY` and `DATA LOG` are `HIST` and `LOG` in the band. The views keep
their names everywhere else. Root's stack-and-siren block is the widest
extras any view draws and the navigation is placed clear of it.

## PLC side

Three settings in TIA, without which the connection either refuses or reads
zeros:

1. DB1 `Machine` properties → **Optimized block access unticked**
2. CPU properties → Protection & Security → **Permit access with PUT/GET
   communication from remote partner**
3. PLCSIM Advanced in **TCP/IP (Virtual Eth. Adapter)** mode, not Softbus

Rack 0, slot 1. Port 102 must be open on the Windows firewall.

## Testing without the PLC

```bash
node fake_plc.js 127.0.0.1 50
python generate_fuxa_project.py 127.0.0.1 TIA_PRO1_FUXA.json
```

`fake_plc.js` serves DB1 (170 bytes) and runs a simulation crude enough to make
every bound element on the screen move. Byte 116 — the `hmi*` command bits — is
the one byte it never writes, so a button press from the browser is not
overwritten on the next scan.

## Known gaps

Stated deliberately, because a page that names its own defects is worth
trusting on everything else.

- **The DB1 address map is unverified.** It was transcribed from a screen
  recording of the TIA project, not from a tag-table export or a `.zap16`
  archive. The generator's self-check confirms no two members overlap and every
  `Int`/`DInt` lands on an even byte, which is evidence of careful
  transcription and of nothing else. Until a tag export exists in
  `../tia/`, treat every address here as a claim, not a fact.
- **The lane bars do not follow `targetCount` yet.** The generator supports it
  in full and switches over the moment `PCT` is filled in, but the three PLC
  members do not exist yet, so the shipped project still uses a fixed scale of
  50. The scale label under each bar reads `targetCount` live, so whenever the
  target is not 50 the screen shows the mismatch rather than hiding it. See
  "Making the lane bars follow targetCount" above.
- **No trend chart.** The Data Log is a table. Nothing on any view plots a
  value against time, so a drift a chart would make obvious has to be read out
  of rows, or out of an exported CSV.
- **On-change logging is per byte for Bools, not per bit.** The S7 driver
  reads a whole byte for a Bool and marks every tag in it changed when the
  byte moves (`runtime/devices/s7/index.js`). `materialEmpty` shares byte 136
  with the three stack lamps and the siren, and `anyFault` shares byte 46 with
  the three lane faults, so both log repeat rows carrying an unchanged value
  whenever a neighbour toggles. The rows are not wrong, just redundant.
- **DAQ drops samples under load.** `runtime/storage/sqlite/index.js` guards
  its insert with a "data working" flag and silently discards a value that
  arrives while the previous insert is still in flight. Nothing counts the
  discards. At the rates this line produces it is unlikely to bite; it is not
  impossible.
- **OEE reads `- -`** until the PLC supplies it. See OEE above.
- **`eStopActive` is unexplained.** On an idle machine it read TRUE while
  `machineStatus` read 0 (IDLE) rather than 3 (E-STOP). Either the bit is not
  what its name says, or it is an active-low healthy signal, or the status logic
  ignores it. Not resolved, and not quietly renamed.
- **The simulation in `fake_plc.js` is not a model of the PLC.** It reproduces
  neither the real logic nor the real timings, and none of the three known
  limitations of the real machine (level-based colour comparison, unconfirmed
  diversion, queue depth of one). A screen that looks correct against it proves
  the bindings resolve. It proves nothing about the PLC program.
- **`hmi.layout` key names are a guess** at FUXA's schema. If the view loads but
  the navigation misbehaves, that dict is the first suspect.

## The shared status band

All four views carry the same band, specified once in `status_band()` and
drawn at scale 1.0 on the two operator views (whose wrapper scales them 1.6)
and at 1.6 on the two full-size views. Same fields, same order, same
rendered height of 35 px:

    TITLE | LINK <dot> <word> | STATE <word> | MODE <word> |
    TARGET <n> | <view extras> | HI-PERF MIMIC HISTORY DATA LOG

Only the extras slot differs — stack and siren on Root, link recoveries on
Alarm History, recorded-tag count on Data Log — and only Root carries an
alarm strip above the band.

`test_daq_config.py` asserts that every view has all four fields and puts
the navigation at the same x, so a fifth view cannot ship with a header of
its own invention.

## Design tokens

`TOKENS` in the generator is the single source for the colours, type scale,
spacing and control sizes the embedded pages use. The generator writes
`runtime/_widgets/tokens.css` from it and both pages link that file.

This replaced a `:root` block in each page, which had already drifted: the
same `--red` was the saturated fill in one page and the darkened ink in the
other, and the alarm record was painting ACTIVE at **3.74:1** on its own
table ground. The SVG views have always been held to 4.5:1; the pages were
held to nothing, because `check_layout.py` reads generated SVG and stops at
the iframe boundary.

Two rules now enforced by `test_daq_config.py`:

- every pair in `WIDGET_CONTRAST_PAIRS` clears 4.5:1;
- neither page contains a raw hex colour outside a comment.

Page type runs 13 / 17 / 22 px with a 13 px floor — the unscaled equivalent
of the 12.8 px floor the views keep. Pages previously ran 11–14 px.

## One scale for one quantity

TARGET PROGRESS is computed from the live `targetCount` (×3, the line's
goal). The three lane bars used to be hard-scaled to 50 parts, because the
PLC publishes no per-lane percentage. With `targetCount` at 5 — what the CPU
actually held on 2026-10-14 — the tile reached 100 % at 15 parts while each
bar sat at 10 %.

FUXA cannot divide inside a binding, but the script engine already running
for OEE can, so it now publishes `greenPct` / `bluePct` / `metalPct` as
internal tags against the live target, and both the lane bars and the mimic's
hoppers bind to those. If the PLC ever supplies the same three members, the
PLC's version wins and the script stops computing them.

### The held-over rate

`resetStats` clears the counters but not `ratePerMin` or `runMinute`, so the
screen can read a rate with every counter at zero. That is a PLC-side defect
and is not fixed here. What is fixed is the claim: the script publishes
`rateStale`, true when the line is stopped, nothing has been counted and the
rate is still non-zero, and the Root view then marks the tile **HELD OVER**
instead of presenting a stale figure as live. Observed true on the idle rig
on 2026-10-14 with `ratePerMin` at 50 and `totalCount` at 0.

## The Data Log

A fourth view, `Data Log`, reading FUXA's own DAQ store: pick a date range,
see every recorded value, export it as CSV.

### What is recorded

Thirteen of the eighty-two tags. Logging all of them would be worthless —
the six `*Anim` counters and the sensor bits move on nearly every 500 ms poll,
which is tens of thousands of rows an hour of noise around the handful of
numbers anyone would ever ask about.

| Tag | Mode | Why |
|---|---|---|
| `greenCount` `blueCount` `metalCount` `totalCount` `totalFaultCount` | on change | the production record |
| `machineStatus` `anyFault` `materialEmpty` `eStopActive` | on change | what the line was doing, and what stopped it |
| `targetCount` | on change | the batch goal, so a recorded count can be read against it |
| `sortingDone` | on change | the only batch-complete signal in DB1 |
| `resetStats` | on change | makes a counter reset visible instead of unexplained |
| `ratePerMin` | every 60 s | throughput, and the coverage heartbeat |

The set is declared once, in `DAQ_ONCHANGE` and `DAQ_SAMPLED` at the top of
the generator. Every other tag carries `daq.enabled: false`.

All three tags are **read** here. `resetStats` is in `WRITABLE` because the
CLEAR TOTALS button pulses it; logging a tag does not write it, and
`test_daq_config.py` asserts that `targetCount` and `sortingDone` did not
become writable and that `resetStats` still has exactly one writer.

#### `oeeOverall` is shown live and not recorded

It used to be sampled every 60 s. It was **290 of the store's 1295 rows —
22%** — and its Performance factor is computed from `IDEAL_CYCLE_SECONDS`,
which this project has always declared an assumption and which nobody has
measured; its Availability runs over elapsed time since the script started
rather than a planned shift, and resets when FUXA restarts. A 60 s permanent
history of that invites it to be read as a measurement.

The figure is still computed and still on the screen. Its formula was **not**
silently replaced. What stopped is writing it to permanent history. Put it
back in `DAQ_SAMPLED` the day `IDEAL_CYCLE_SECONDS` and a planned shift
length are real measurements.

### The two modes, exactly as FUXA implements them

From `runtime/devices/device-utils.js`:

```js
if (tag.changed && (daq.changed || daq.restored))                   // save
else if (!daq.lastDaqSaved ||
         (daq.interval && ts - interval*1000 > daq.lastDaqSaved))   // save
```

The second branch runs whenever the tag did **not** change, so `changed: true`
together with a non-zero interval gives on-change logging *and* a heartbeat.
That is not what was wanted here, so the twelve on-change tags carry
`interval: 0`: they record when the value moves, plus one row the first time
they are seen after a restart, and nothing else.

### Coverage, and what an empty day means

`ratePerMin` is sampled every 60 s and that sampling is the only thing that
makes coverage provable. The on-change tags cannot tell "nothing happened"
from "FUXA was not running"; a minute with no `ratePerMin` row says the
collector was absent. The page reports coverage as a percentage of the minutes
in the chosen range and says plainly that a gap is not evidence of an idle
machine. Nothing is interpolated.

`ratePerMin` is the heartbeat rather than `oeeOverall` because it comes from
the PLC: a sample proves the whole chain was alive, where a FUXA-internal tag
would keep ticking with the PLC link dead. The generator marks the choice with
`DAQ_HEARTBEAT` and the widget reads the mark rather than guessing.

### Where the data lives, and what survives

SQLite under `runtime/_db`, one file per device per 24 h (`daqTokenizer: 24`),
retention `year1`. On every restart a non-empty file is moved to
`_db/archive/` with its date range in the name and an empty one is deleted; a
query reads the live file plus every archive overlapping the range. So
**history survives both a restart and a regeneration of the project** — the
store is keyed by device id and tag id, neither of which the generator
changes. Nothing prunes the archive except FUXA's own retention sweep.

### The page

`data_log.html` is the source; `runtime/_widgets/data_log.html` is a build
artefact with the tag manifest substituted in, mounted in the view through a
`foreignObject` — the same construction as the alarm record, and for the same
reason: FUXA 1.3.4's own history table needs a fixed tag list and a fixed
range baked into project JSON, and it cannot export.

It reads `GET /api/daq?query={"sids":[...],"from":<ms>,"to":<ms>}`, one request
per day of the range, sequentially, stopping at 25,000 rows. Facts about that
endpoint worth keeping, all read out of the 1.3.4 runtime rather than assumed:

- the reply is one array per sid, in the order sent, of `{dt, value}`;
- `value` is TEXT, except Bools, which the storage layer maps back to real
  `true`/`false`;
- a sid with no history resolves to `[]`, not an error, so a tag that has
  never been logged cannot break the batch;
- **`from === to` is not an empty range** — it switches the endpoint into
  current-value mode and answers `{id, value, ts}` instead. The page refuses
  to send one, and that refusal now holds for ranges the page builds for
  itself as well as the ones an operator types. `chunkRange()` used to end a
  span that was an exact multiple of a day on a zero-length chunk, which went
  out as a current-value request; the reply carries no `dt`, so `normalize()`
  counted one malformed row per logged tag and the page reported
  "13 malformed rows skipped" against a clean store. A degenerate final chunk
  is now absorbed by the one before it;
- rows from the archives and from the live file are concatenated, not merged,
  so the reply is not globally sorted. The page sorts.

CSV export writes every loaded row, not the visible page, with the raw
recorded value — an export that writes `RUNNING` where the PLC wrote `1`
cannot be checked against the PLC. The decoded word appears in the table only.
If the row ceiling was hit, the filename is marked `_PARTIAL` and the page
says so above the table.

### Two views and four filters

`VIEW` chooses between **RECORDS**, the tag-by-tag table described above, and
**EVENTS**, which derives events from the same rows. `SHOW` filters either one
to **Production Events**, **Machine Events**, **Faults & E-stop** or **KPI
Trends**. Both selects re-render from rows already in hand; neither re-queries,
so the two views can never disagree with each other.

`TAG` is disabled in EVENTS, rather than silently ignored: a production event
needs its lane counter, the total, the target and `sortingDone` together, so a
single-tag query cannot serve it.

### How a production event is derived

The DAQ schema is `data(dt INTEGER, id INTEGER, value TEXT)`. There is nowhere
to put an event type, a lane or a counter snapshot, so an event is **derived
on read**. No second database, no schema change, no custom PLC writes.

A production event is an **increase in one of the three lane counters**.
Which counter moved gives both the product and the lane, from `DAQ_PRODUCTION`
in the generator. `totalCount` is deliberately *not* an event source — it
moves on every part alongside its lane counter, so deriving from both would
double every part — it is carried in the snapshot as the cross-check that the
three lanes sum to it.

A counter rather than a sensor, on purpose: the link is polled at 500 ms, so a
`final1`/`final2`/`final3` pulse that opens and closes between two polls is
lost with no trace. A counter cannot lose the event — two parts completing
inside one poll arrive as a step of **+2** and the magnitude survives. What is
not recoverable is the two individual timestamps, so the event carries its
delta, the table marks it `IN ONE POLL`, and no per-part row is invented.

Rows are walked one **poll** at a time, not one row at a time. `sortRows()`
orders by timestamp then by tag name, so rows the driver read in the same poll
arrive alphabetically — `greenCount` before `totalCount`. Walking row by row
built a lane event whose total snapshot was a poll out of date and reported an
age of 500 ms for two values read at the same instant.

What the derivation refuses to do:

- **It does not infer a batch completion.** Completion comes from
  `sortingDone` alone. A count reaching its target is not treated as done,
  because the PLC owns that decision.
- **A missing target is unknown, not not-met.** With no `targetCount` recorded
  at or before an event, the batch cell reads `UNKNOWN` and the strip says how
  many events are in that state.
- **The first record of a tag is a baseline, not an event.** A counter's
  opening value is a level; parts counted before the range are outside it. A
  leading `0` on a fault or E-stop emits nothing, because calling it a
  clearance would be a fabricated transition. A leading `1` *does* emit,
  marked `atRangeStart` — an E-stop already asserted when the range opened is
  a safety fact, and silence about it would be the worse error.
- **A decrease is a reset, never negative production.** It becomes its own
  `COUNTER_RESET` event, and `resetStats` going true becomes `RESET_PULSE`.
- **A snapshot states its own age**, and reads `STALE` only on a provable
  inconsistency: its source row predates a reset that happened before the
  event, so it describes a run that has already been cleared. No
  how-old-is-too-old threshold is invented.

### Why Boolean rows are de-duplicated on read

`devices/s7/index.js` computes `changed` **once per block read** and copies it
to every tag in that block, extracting the bit afterwards:

```js
const changed = items[itemidx].changed;        // whole item
tags.forEach(tag => {
    tempTags[tag.id] = { ..., changed: changed };   // every tag in it
    if (type === 'BOOL') { ...bit extracted here... }
});
```

So a bool records a row whenever **any bit sharing its byte** moves.
`materialEmpty` (`DBX136.5`) shares byte 136 with the three stack lamps and
the siren; `anyFault` (`DBX46.3`) shares byte 46 with the three lane faults;
`sortingDone` (`DBX26.3`) shares byte 26 with the three `*Full` flags. Measured
over the recorded history: 79 of `materialEmpty`'s rows carried the value of
the row before it.

No setting changes this, and a deadband is meaningless on a bool, so it is
corrected on **read** and only on read — the store keeps every row it ever
wrote, and that is the audit trail. A row is dropped only when its value
equals the last **accepted** value for the **same** tag, so every genuine
transition survives and the first row of any tag is always kept. The strip
reports how many were hidden and on which tags.

### Known limits of the Data Log

- **25,000 rows per query.** A busy month exceeds it. The page stops fetching,
  marks the export `_PARTIAL` and says to narrow the range. It does not page
  the export through the API, because the API has no cursor — only a time
  range — and a second pass over the same range can return different rows
  while logging is still running.
- **92 days is the longest range it will query at all.**
- **Per-byte Bool change detection** produces repeat rows, as above. They are
  hidden on read and counted; they are still in the store.
- **No chart and no aggregation.** This is the record, not a report.
- **Event resolution is bounded by the 500 ms poll.** Two parts completing
  inside one poll are one event of magnitude two. The individual timestamps do
  not exist in the record.
- **There is no production-complete pulse in DB1.** A lane-counter increase is
  the authoritative signal available, and `final1`/`final2`/`final3` are
  unsuitable because a polled link can miss a sensor pulse entirely.
- **Lane 3 means "was not diverted".** Green and blue are pushed out; metal is
  the straight-through path, so a vision misread lands in lane 3 and is counted
  as metal. The event table cannot tell the two apart.
- **Events before 2026-10-15 carry no batch status.** `targetCount` and
  `sortingDone` were not logged until then, so every production event in the
  history recorded before that reads `UNKNOWN`, which is what it is.

## Alarms

Nine alarms are defined in FUXA's own alarm engine (`project.alarms`), not just
as the coloured chip strip on the screen. The engine supplies what a chip
cannot: an on-time and an off-time per alarm, an acknowledge state, priority
classes, and history. The strip remains the at-a-glance indicator; this is the
record behind it.

| Class | Alarms |
|---|---|
| `highhigh` | E-STOP ACTIVE |
| `high` | LANE 1/2/3 FAULT, NO MATERIAL |
| `low` | LANE 1/2/3 FULL |
| `info` | TARGET MET |

All use `ackmode: "ackactive"` — the operator must acknowledge while the
condition is still present, so an alarm that clears itself unacknowledged
leaves a trace that nobody saw it. `checkdelay` and `timedelay` are in seconds
(`TimeMultiplier = 1000` in the runtime).

Verified against the live PLC:

```
GET /api/alarms          -> active alarms with ontime, status, toack
GET /api/alarmshistory   -> on/off history
  NO MATERIAL  on=23:26:17 off=23:26:53 status=NF
  NO MATERIAL  on=23:26:08 off=-        status=N
```

### Alarm history

A third view, **Alarm History**, shows every alarm ever raised, including ones
already acknowledged and cleared. Reachable from the HISTORY toggle on both
operator screens, or from the navigation menu.

It is **not** FUXA's table widget. That widget accepts `type: "alarmsHistory"`,
but the component only calls `startPollingAlarms()` when the type is
`"alarms"` — so an `alarmsHistory` table renders its header and then never
issues a request. Confirmed by watching the network: zero calls. The symptom is
an empty table that looks correctly configured.

Instead the view embeds `alarm_history.html`, which the generator copies into
`runtime/_widgets/` (FUXA serves that directory with `express.static`). The
page reads `/api/alarmsHistory` — the same endpoint FUXA's own panel uses — so
the data is FUXA's `chronicle` table, not a copy.

**Retention: nothing is ever deleted.** `checkRetention()` prunes only when
`settings.alarms && settings.alarms.retention !== 'none'`, and `settings.alarms`
is not defined in `settings.default.js` or in `_appdata/settings.js`. So the
record grows without limit. That is what makes it a record — and it is also a
disk-growth risk nobody is currently watching. The file is
`_appdata/alarms.fuxap.db`.

**An acknowledgement does not remove a row.** `acktime` and `userack` are
written onto the existing `chronicle` row beside `ontime` and `offtime`, so the
entry survives both the acknowledgement and a restart of FUXA.

**The BY column is usually empty.** `userack` is only populated when a user is
signed in; with security disabled FUXA has no name to record. The acknowledge
*time* is always recorded.

### Reaching the alarm page

`/alarms` is **not** one of FUXA's served shell routes (`SHELL_ROUTES` in
`main.js` lists `/`, `/home`, `/home/:viewName`, `/lab`, `/editor`, `/device`,
`/plugins`, `/rodevice`, `/users`, `/view`, `/ar`), so it cannot be linked
directly — a direct request returns `Cannot GET /alarms`. The page is reachable
only through FUXA's own navigation menu, which is why `hidenavigation` is now
false and `navigation.items` carries three entries.

Note on that config: `navigation.mode` and `navigation.type` take the enum
**keys** (`"over"`, `"inline"`), not the translation values
(`"item.navsmode-over"`). Using the value silently removes the menu button.

**Known gap:** the menu renders and its items are present, but clicking
*Alarm Log* did not navigate in testing. The alarms themselves are live and
correct — confirmed through the API above — so this is a navigation-chrome
problem, not an alarm problem. Until it is resolved, read the alarm record from
`/api/alarms` and `/api/alarmshistory`.

## Layout check

```bash
python check_layout.py TIA_PRO1_FUXA.json
```

Validates every text element in both views: contrast against its real ground,
minimum size (8 design units = 12.8 rendered px), the 800x480 grid bounds, and
overlap. Exits non-zero on failure, so it can gate a build.

It exists because the two obvious alternatives do not work here. The bundled
design detector reports `DEGRADED - HTML parser modules unavailable` on this
machine and does not evaluate contrast at all, so its exit code 0 means
nothing. And screenshots cannot catch the failure mode that actually shipped:
a label that only collides once its value reaches three digits looks perfect in
every screenshot taken while the value had two. The TARGET readout ran into the
STACK label and rendered `50ACK` on a live screen for exactly that reason.

Runtime values are therefore measured at their widest declared width, from
`MAX_CHARS` in the generator, rather than at the two characters the `##`
placeholder occupies.

## Visual QA, 2026-10-14

Captured from the running system with headless Chrome at 1280x768 and kept
in `../docs/img/`. Everything below was seen on screen, not inferred.

| Screenshot | What it shows |
|---|---|
| `fuxa-hiperf-running-before.png` | STATE's value touching the MODE label — the defect that started this pass |
| `fuxa-hiperf-lane-bars-live-target.png` | lane bars at 3/5 and 4/5 reading 6 and 8 segments of 10, against a live target of 5 |
| `fuxa-hiperf-target-met.png` | auto-stop at target: all three lanes FULL, TARGET MET, progress clamped at 100 % with lane 1 at 6/5 |
| `fuxa-hiperf-after.png` | the band after re-spacing |
| `fuxa-mimic-running.png` | the mimic mid-batch: belts and motors running, DIVERTER 1 MOVING |
| `fuxa-mimic-after.png` | hoppers filled to level, FULL lamps lit, GRAND TOTAL inside its card |
| `fuxa-alarm-history-before.png` / `-after.png` | column widths: 9 rows visible before, 12 after, descriptions on two lines instead of five |
| `fuxa-data-log.png` | 264 records including the batch, one scrollbar, coverage stated |
| `fuxa-home-clipped.png` | the shell's menu bar costing the bottom 44 px of every view |

### The one defect not fixed: 44 px lost in the shell

At `/home` FUXA puts its own menu bar above the view, so a 1280x768 view
loses its bottom row — on Root that is the pushers, the alarm-strip legend
and CLEAR TOTALS. The view itself is fine: at `/view?name=Root` it renders
whole.

Three ways out, each with a cost, none chosen here because the cost is an
operational decision:

1. **`/view?name=<View>` as the operator URL.** Full bleed, and the in-view
   navigation still reaches all four views. Loses FUXA's own slide-over menu,
   and with it the built-in alarm page where alarms are acknowledged.
2. **`hidenavigation: true` in the layout.** Same gain at `/home`; verified by
   building and deploying a variant, screenshotting, and reverting. Same loss.
3. **Leave it.** The bottom row stays out of reach at exactly 1280x768.

FUXA scales a view only through an item's own `scaleMode`, not as a viewer
setting, so there is no "fit the window" option to reach for.

### Fixed in this pass

- **STATE's value ran into the MODE label.** `check_layout.py` measured Arial
  Bold at 0.60 em per character; the font's own advance widths make
  "RUNNING" 0.667 em per character. The check reported 3 units of clearance
  where there were none. CHAR_W is now 0.67 and the band slots were re-spaced
  around the honest measurement.
- **GOOD PARTS read 0 % with nothing produced.** Quality is undefined before
  the first part, not zero. The tile is now gated on `hasOutput` and shows
  `- -` until something has been made.
- **The mimic's lifetime counter was labelled GRAND** and its card could not
  hold a six-figure number at 22 units — it would have run off the 800 grid.
  Label completed, card widened, value sized to its declared width.
- **The alarm table gave its only sentence column 276 px of 1256.**
  Re-proportioned from the live screenshot.

## Tests

```bash
python check_layout.py TIA_PRO1_FUXA.json   # contrast, size, bounds, overlap
python test_daq_config.py                   # logged set, views, determinism
node   test_data_log.js                     # the widget's pure half
```

`test_daq_config.py` builds the project in-process and asserts that exactly
twelve tags log on change with `interval: 0`, that `ratePerMin` alone samples
at 60 s, that `oeeOverall` is not recorded but still exists as a live tag,
that the rest are off, that all four filter groups are populated, that the
event-derivation manifest resolves every role to a tag the project really
uses, that `totalCount` is a role and never a production event source, that
logging `targetCount` and `sortingDone` did not make them writable, that
`resetStats` still has exactly one writer, that every view carries a route to
every other view, and that two consecutive builds are byte-identical.

`test_data_log.js` lifts the `datalog-lib` script block out of the widget and
runs it in a bare V8 context, which only works while every function in that
block stays free of the DOM and the network — that is the point of the split.
It covers the date presets and their boundaries, range validation (including
the `from === to` trap), day chunking (including the zero-length final chunk
that used to be asserted as correct), reply normalisation against malformed
input, value display, CSV quoting round-tripped through a parser, pagination,
and the coverage calculation.

On the event half it covers: one event per counter increase rather than per
row, the delta and count of a multi-step increase with no invented timestamps,
`totalCount` never producing an event of its own, a decrease becoming a reset
rather than negative production, a `resetStats` pulse, snapshot staleness
against a provable reset, a missing target reading unknown rather than
not-met, completion never inferred from a count reaching its target, an
unlogged role being named rather than skipped, Boolean de-duplication keeping
every transition and never touching a non-Boolean repeat, a leading `0` on a
safety tag being a baseline while a leading `1` still emits, poll grouping so
a same-poll total is not reported as stale, group filtering, and the event CSV
round-tripping through a parser.

What the tests do **not** cover, stated rather than implied: the fetch loop,
the table markup, the CSV download, and the view itself. Those need a browser.
The EVENTS view was driven in headless Chrome against the running FUXA on
2026-10-15 — see § 7c of `ANALYSIS.md` for what that established and what it
did not.

