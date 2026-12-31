# Node-RED — SCADA for the colour sorter

Node-RED owns the S7 connection, the operator screen, the alarm list and the
historical record for the TIA-PRO1 three-lane colour sorting line. It
replaced FUXA on 2026-10-16.

    Factory I/O  <--S7-PLCSIM-->  PLCSIM Advanced (S7-1500)  <--ISO-TCP-->  Node-RED
                                       192.168.0.30:102                        |
                                                                   data/colour_sorter.db
                                                                               |
                                                                    Grafana 12.4.13
                                                           "Colour Sorter | Production Analytics"

Three things talk to the PLC and only one of them is new. Factory I/O drives
the simulated plant through its own S7-PLCSIM driver and never knew FUXA
existed; TIA Portal and PLCSIM Advanced are unchanged; Node-RED reads DB1
over ISO-TCP the way FUXA did, on the same 500 ms period.

## Start it

```powershell
powershell -ExecutionPolicy Bypass -File .\start-nodered.ps1
```

| | |
|---|---|
| Dashboard | <http://127.0.0.1:1880/ui> |
| Editor | <http://127.0.0.1:1880/> |
| Store | `data/colour_sorter.db` |
| Grafana | <http://localhost:3000/d/colour-sorter-analytics> (started separately) |

**`-u` is not optional, and the start script exists so it cannot be
forgotten.** The default user directory, `~/.node-red`, holds the **Festo
MPS 203** flow. Starting Node-RED here without `-u` loads that project
instead, and the first deploy would write this flow over it.

This is the same class of trap FUXA had: its `main.js` took `workDir` from
the current directory but `rootDir` from its own `__dirname`, so starting it
from the wrong place loaded the right project while writing its database
into the package. Both are solved by never typing the command by hand.

## The flow is generated

```powershell
python generate_flows.py                # 192.168.0.30, flows.json
python generate_flows.py 192.168.0.42   # a different CPU
python test_flows.py                    # 445 assertions over the artefact
```

`flows.json` is a **build artefact**. Editing the flow in the browser and
pressing Deploy overwrites it, and the next generator run overwrites that.
Change `generate_flows.py`.

`test_flows.py` refuses a `flows.json` that a second generation does not
reproduce exactly, so a hand-edit is caught rather than inherited.

**A deploy rewrites the file.** Node-RED serialises its live flow back to
`flows.json` whether the deploy came from the editor or from
`POST /flows` — so after pushing a generated flow that way, run
`python generate_flows.py` again to put the artefact back. Restarting
Node-RED instead loads the file without rewriting it. The test is what
catches the difference.

**The DB1 address map is not transcribed here.** `generate_flows.py` imports
it from `../fuxa/generate_fuxa_project.py`, which stays the single source of
truth for the 64 addresses, for the seven tags that may be written, and for
what gets recorded. A second copy would be a second thing to get wrong. The
translation from FUXA's `DB1.DBX0.0` to nodes7's `DB1,X0.0` is done in one
function and re-implemented independently in the test.

## What the PLC link is

| | |
|---|---|
| Node | `node-red-contrib-s7` 3.1.3 (`@st-one-io/nodes7`, pure JavaScript) |
| Endpoint | 192.168.0.30:102, rack 0, slot 1, ISO-on-TCP |
| Period | 500 ms, `mode: all`, `diff: false` |
| Read | 64 tags, all of DB1 |
| Written | 7 tags, all of them `hmi*` command bits plus `resetStats` |

`diff` is off at the node and change detection is done per tag in the DAQ
function instead. That is a **fix, not a port**: FUXA computed `changed`
once per block read and copied it to every tag in the block, so
`materialEmpty` — which shares byte 26 with three other bits — wrote 80 rows
for 4 real transitions, 94% waste (measured 2026-10-15,
`devices/s7/index.js:320-337`). A per-tag compare cannot do that.

Every write is a pulse: button → `trigger` (true, then false after 300 ms) →
`s7 out`. The PLC ORs the `hmi*` bits with the physical switches, so a bit
left true would hold the line in that command. The generator refuses to emit
a write node for any tag outside FUXA's `WRITABLE` set, and the test asserts
`targetCount`, `sortingDone`, `totalCount`, `greenCount`, `ratePerMin` and
`machineStatus` never acquired a writer.

### No auto-recovery, deliberately

The link indicator reports what the S7 node reports and nothing else.

FUXA grew a watchdog that cycled the device after three failed checks. It
fired correctly and made the system worse: after the cycle the driver
stopped polling instead of reconnecting, nothing updated the link tag, and
the screen read **LINK = LIVE, IDLE, every counter zero** while the PLC was
running with 30 parts sorted. An indicator that can freeze on LIVE is the
exact failure the indicator exists to catch. `node-red-contrib-s7`
reconnects on its own; this flow only reports, and when it cannot it says
`LOST`.

## The screen

Dashboard 1.x, three tabs. Chosen deliberately over a ported SVG mimic: it
is the syllabus toolset, and it looks like what it is rather than like a
tracing of FUXA.

**Overview** — LINK, STATE, MODE, TARGET; RUNNING / E-STOP / FAULT / NO
MATERIAL lamps; six counters; three lane gauges against the live target;
lane-full and target-met lamps; the seven operator buttons.

**Performance** — the four figures from FUXA's performance board: total
time, availability, actual rate, machine run time, with two trends. The
panel under them states what each figure is and is not; see below.

**Alarms** — the nine conditions from `ALARM_DEFS`, severity first then
oldest first, with a note saying what the list cannot do.

## What gets recorded

`data/colour_sorter.db`:

```
samples(ts INTEGER ms, tag TEXT, device TEXT, value REAL, raw TEXT)
alarms (ts INTEGER ms, tag, name, klass, grp, active INTEGER)
build  (built_at INTEGER ms, rows, sources, ok, note)
```

`samples` is **the mirror's schema, unchanged**, which is why switching
SCADA cost the Grafana dashboard nothing: 21 panels, 24 queries, not one
character edited. Only the datasource path moved.

| | Tags |
|---|---|
| On change (12) | `greenCount` `blueCount` `metalCount` `totalCount` `totalFaultCount` `machineStatus` `anyFault` `materialEmpty` `eStopActive` `targetCount` `sortingDone` `resetStats` |
| Sampled, 60 s (4) | `ratePerMin` (PLC) · `uptimePct` `totalTimeMin` `runTimeMin` (computed here) |

`device` is `d_s71500` for a PLC tag and `nodered` for one this flow
computes, so which collector wrote a row stays recoverable. FUXA's rows kept
`d_s71500` and `0`.

`oeeOverall` is **not** recorded, and must not be re-enabled: it was 22% of
the store and its Performance factor rests on `IDEAL_CYCLE_SECONDS`, which
nobody has measured. The generator refuses it by name.

The `build` row every 60 s is the collector's own heartbeat. A dead
collector looks exactly like an idle line on every other panel.

### Testing without PLCSIM Advanced

`../fuxa/fake_plc.js` serves a DB1 of 170 bytes on 127.0.0.1:102 and runs a
crude simulation of the line, so the whole chain can be exercised with no
PLCSIM and no Factory I/O:

```powershell
node ..uxaake_plc.js 127.0.0.1 25     # target 25 per lane
python generate_flows.py 127.0.0.1
```

It is a **test fixture, not a model of the PLC**. A board that works against
it proves the address translation is self-consistent and the chain is wired;
it proves nothing about the real program, its timings or its three known
limitations.

A loopback endpoint makes the collector write `fixture` and `fixture-calc`
in the `device` column instead of `d_s71500` and `nodered`, because
otherwise simulated production would sit in the same table as the plant's
own history with nothing in the row to say so. The generator prints which
names it used and `test_flows.py` asserts them.

### FUXA's history

```powershell
python seed_from_fuxa.py --dry-run
python seed_from_fuxa.py
```

Copies the 6,518 rows the mirror held — the production runs of 13–16 October
2026, including the three noon batches the snapshot correction was validated
against — into this store, once. It refuses to run twice, because a doubled
history is worse than none. It reads `grafana/mirror/daq_mirror.db`, never
FUXA's own stores, and modifies nothing it reads.

## Known gaps

Stated deliberately. Most of them are the FUXA build's gaps, because they
are PLC-side and a new HMI does not touch them.

**Not ported from FUXA, and no replacement here:**

- The five SVG views, including the plant mimic. They remain in `../fuxa/`
  as the record of that work.
- The derived event log — `data_log.html`, 52 KB, which turned raw DAQ rows
  into production, machine, fault and KPI events with batch snapshots. The
  rows it derived from are still being recorded, so it could be rebuilt, but
  nothing here reads them that way today.
- Alarm **acknowledgement**. FUXA's engine had `ackactive`; this has an
  active list and a logged transition history, and the screen says so rather
  than drawing a button that does nothing.
- Alarm history on screen. The transitions go to the `alarms` table and
  nothing displays them yet.

**Carried from the FUXA build, unchanged and PLC-side:**

- `ratePerMin` (DB1.DBD82) is unreliable in both directions. Measured
  against throughput counted off `totalCount` it differed by 13.8 parts/min
  on average and 95 at worst, read 0 through 18 minutes of real production,
  and once held 34 for 192 samples with the line stopped since 12:22. It is
  displayed because it is what the PLC says. The cause is unexplained.
- `sortingDone` is a live comparison against the current target, not a
  latched completion. Lowering the target after a starved stop made it true
  33 s after the line had stopped.
- `resetStats` has never produced an observable pulse: eleven resets across
  two windows, not one row showing it raised. Whether the pulse is shorter
  than the poll or the tag is not in that path cannot be told from the
  record.
- `eStopActive` (DB1.DBX13.0) has read TRUE with `machineStatus` at IDLE on
  an idle machine. Unresolved.
- `grandTotalCount` is read and displayed but not recorded, and whether
  CLEAR TOTALS destroys it has no verification record behind it.
- Lane 3 has no pusher, so METAL means "was not diverted" and a vision
  misread is counted as metal with nothing to separate the two.
- Event resolution is bounded by the 500 ms poll. Two parts down one lane
  inside a single poll are one event; the individual timestamps do not
  exist in the record. That path has still never been exercised against
  real production.
- The DB1 map was transcribed from a screen recording, not a tag export.

**New to this build:**

- Availability, total time and run time are accumulated in flow context and
  **reset when Node-RED restarts**. FUXA had exactly the same property and
  it is no better here. Persisting them across a restart is not done.
- There is no OEE anywhere, by choice.
- `credentialSecret` is unset, so Node-RED encrypts credentials with a
  system-generated key. There are no credentials in this flow — SQLite has
  none and the S7 endpoint has none — so nothing is at risk today. It would
  matter the moment one is added.
- Node-RED binds 127.0.0.1 only and has no authentication. The same stance
  the Grafana install took: unauthenticated means unreachable off this
  machine.
- **Nothing in this build has met the real PLC.** Everything was verified
  against the fixture on 127.0.0.1, because PLCSIM Advanced was not running
  and no 192.168.0.x adapter existed. Factory I/O was not exercised with it
  either: it connects to PLCSIM Advanced rather than to the SCADA, so
  nothing should change there, and nothing has confirmed that.

## What has been seen working

Against the fixture, not the PLC — see Known gaps.

| | |
|---|---|
| Flow load | no errors; `samples`, `alarms`, `build` and three indexes created |
| Read path | 64 tags, LINK LIVE, counters and lamps moving on screen |
| Write path | a START press became a 300 ms pulse on `DB1,X116.0`, watched at the fixture by a separate S7 client, and the line ran a batch of 25 per lane |
| Alarms | LANE 1/2/3 FULL and TARGET MET raised and cleared, every transition logged |
| Grafana | all 24 dashboard queries returned data through the query API, zero errors |
| Tests | `test_flows.py` 445 assertions, 0 failures, including a byte-identical regeneration |

![Node-RED overview](../docs/img/nodered-overview.png)
![Node-RED performance board](../docs/img/nodered-performance.png)
![Node-RED alarms](../docs/img/nodered-alarms.png)

The rows those screenshots were taken from were **deleted from the store
afterwards**, so the history holds the plant's record and not a simulation
of it.

## Why FUXA was replaced

The syllabus this project is studied under uses Node-RED. That is the whole
reason, and it is a good enough one — but the port paid for itself in one
place: the Grafana mirror adapter is gone. It existed because of three
properties of FUXA's storage (tag names in a second database needing an
ATTACH, a history spread over twenty-odd rotated files whose names change,
and a live file written by a collector that drops samples silently on
collision). Node-RED writes one file, in the schema the dashboard already
read. With the adapter went its 20 s staleness and the `SQLITE_BUSY` errors
that once blanked half the board.

The FUXA project is not deleted. `../fuxa/` keeps the generator, the five
views, the analysis and the tests, and its DAQ evidence is seeded into this
store rather than abandoned.
