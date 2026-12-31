# Grafana — production analytics for the colour sorter

A historical analytics layer over the line's existing record. **Node-RED is
the SCADA**: it owns the PLC connection, it is the only thing that writes
production data, and nothing here talks to the S7 or to Factory I/O. Grafana
reads its store, read-only.

    Node-RED  --(DAQ, SQLite)-->  nodered/data/colour_sorter.db
                                                |   (read-only)
                                           Grafana 12.4.13
                                       "Colour Sorter |
                                     Production Analytics"

Until 2026-10-16 the SCADA was FUXA and this read a mirror of its DAQ files,
rebuilt every 20 s by `daq_mirror.py`. Node-RED writes the mirror's own
schema directly, so the adapter is retired and the dashboard's 24 queries
did not change by a character. FUXA's 6,518 recorded rows were copied into
the Node-RED store once, by `../nodered/seed_from_fuxa.py`, so the history
from 13-16 October 2026 is still here.

## Start it

```powershell
# Grafana. There is no second process to run any more -- the mirror adapter
# that used to be started beside it is retired.
powershell -ExecutionPolicy Bypass -File .\start-grafana.ps1
```

| | |
|---|---|
| Grafana | <http://localhost:3000> (loopback only) |
| Dashboard | <http://localhost:3000/d/colour-sorter-analytics> |
| First login | `admin` / `admin`, which Grafana makes you change. Anonymous visitors get Viewer access, so the board itself needs no login |
| Node-RED | <http://127.0.0.1:1880/ui>, started by `../nodered/start-nodered.ps1` |

Nothing is installed: no service, no registry entry, no admin rights. Grafana
lives in `dist/`, writes to `data/`, and deleting the `grafana/` folder
removes it completely. The Node-RED runtime is not touched by any of it, and
the datasource is pinned `query_only`.

## Why there WAS a mirror, and why there is not one now

The adapter is retired. Everything in this section is history, kept
because `daq_mirror.py` is still in the repository and because the three
reasons below are the reasons the Node-RED port paid for itself.

`daq_mirror.py` opens every one of FUXA's DAQ stores **read-only** and writes
a flattened copy to `mirror/daq_mirror.db`. The three reasons, all of them
properties of FUXA's own storage:

1. **The schema has no tag names in it.** A row is `data(dt INTEGER, id
   INTEGER, value TEXT)`; the names live in a second database,
   `daq-map_<device>.db`. Reading a named series straight from the store
   needs an ATTACH, which the SQLite plugin does not offer.
2. **The history is not one file.** FUXA tokenises the store: every restart
   or day boundary closes the current file and moves it to `_db/archive/`
   with its window in the filename. There are twenty-odd already and the
   names change. A dashboard query cannot chase that.
3. **The live file is being written while Grafana reads.** FUXA's SQLite
   writer drops a sample silently when an insert collides — no counter, no
   log line. The mirror keeps a reader away from the file the collector is
   using.

Archived stores are opened `mode=ro&immutable=1`; the live store, which does
change under the reader, gets `mode=ro` without that promise. The plugin is
additionally pinned with `_pragma=query_only(1)` and `attachLimit: 0`, and
`grafana.ini` blocks it from opening anything in `_db` at all.

**Nothing writes to the evidence.** The archived 645-row store from
2026-10-15 — `daq-data_d_s71500_20261015120328_20261015171810.db` — is read
like all the others and never modified.

**None of the three survived the change of SCADA.** Node-RED writes one
file, with the tag name in every row, from the process that owns the
connection -- so the dashboard reads the collector's store directly. With
the adapter went its 20 s staleness and the `SQLITE_BUSY` errors that once
blanked half the board. `daq_mirror.py` and `start-mirror.ps1` are kept
because the mirror is how FUXA's history was flattened in the first place,
and `seed_from_fuxa.py` reads that flattened copy.

The mirror is disposable. It is rebuilt whole on every pass, so deleting it
costs one cycle, and it is in `.gitignore` along with `dist/`, `data/` and
`plugins/`.

## What the dashboard reads

`samples(ts INTEGER ms, tag TEXT, device TEXT, value REAL, raw TEXT)`, plus
`sources` (one row per DAQ file) and `build` (the adapter's own heartbeat,
which the MIRROR AGE panel shows so a dead adapter cannot be mistaken for an
idle line).

| KPI | Tag | Device | Origin |
|---|---|---|---|
| TOTAL TIME (min) | `totalTimeMin` | nodered | the collector's elapsed accumulator, 60 s samples |
| AVAILABILITY (%) | `uptimePct` | nodered | run time / elapsed time, computed by the collector |
| ACTUAL PRODUCTION RATE (unit/min) | `ratePerMin` | S7-1500 | **the PLC**, `DB1.DBD82`, 60 s samples |
| MACHINE RUN TIME (min) | `runTimeMin` | nodered | the PLC run bit, accumulated by the collector |

Supporting series, all already recorded before this work: `greenCount`,
`blueCount`, `metalCount`, `totalCount`, `totalFaultCount`, `targetCount`,
`sortingDone`, `machineStatus`, `materialEmpty`, `anyFault`, `eStopActive`,
`resetStats`.

**`uptimePct`, `totalTimeMin` and `runTimeMin` were not recorded before
2026-10-16.** They were FUXA-internal tags and nothing had ever logged them,
so three of the four KPIs existed only as live values on a screen. They are
now computed and sampled every 60 s by Node-RED under the same names — see
`DAQ_SAMPLED` in `../fuxa/generate_fuxa_project.py`, which the Node-RED
generator imports. **There is no history of them before that date and the
dashboard does not pretend otherwise.**

The `device` column says which collector wrote a row: `d_s71500` for a PLC
tag under either SCADA, `0` for FUXA's own computed tags, `nodered` for this
collector's. No panel filters on it.

Timestamps are epoch milliseconds, UTC; the dashboard renders in the
browser's timezone. Update rate: the collector samples every 60 s (counters
on change) and the dashboard refreshes every 30 s — the 20 s mirror lag in
between is gone. Retention: everything ever written is kept and this adds no
retention policy of its own.

## Editing the dashboard

`dashboards/colour-sorter-production-analytics.json` is a build artefact, the
way `TIA_PRO1_FUXA.json` is for FUXA. Edit `make_dashboard.py` and run it:

```bash
python make_dashboard.py
```

Provisioning re-reads the folder every 30 s and `allowUiUpdates` is false, so
a change made in the browser is overwritten rather than kept. That is
deliberate: the file in the repository is the dashboard.

## Known gaps

- **This is not an OEE dashboard and must not be read as one.** OEE needs
  Availability, Performance and Quality. Performance would rest on
  `IDEAL_CYCLE_SECONDS = 1.0`, which nobody has measured, and Quality on a
  reject count this line cannot produce — a part that slips past a rod is
  counted in the wrong lane, not as a reject.
- **Availability here is run time over elapsed time since the collector
  started.** Not against a planned shift: there is no shift calendar in this
  system. Both accumulators reset to zero when Node-RED restarts, which
  shows on the trend as a vertical drop. Persistence across a restart has
  not been implemented or verified. This was true of FUXA too.
- **`ratePerMin` is a known-bad signal** and is shown with a measured
  estimate beside it rather than being smoothed or hidden. It is PLC-side
  and the change of SCADA did nothing to it. See `../nodered/README.md`.
- **The machine status timeline is drawn from on-change rows.** A period
  when the collector was not running looks like a continuation of the last
  state.
  The collector heartbeat panel is the one that says whether to believe it.
- **Batch boundaries are derived, not recorded.** Nothing in DB1 publishes a
  batch id or a start time, so a batch is taken to begin at the last counter
  clear, which is visible as a decrease in `totalCount`.
- The dashboard has not been watched over a long run; the longest window it
  has been verified against is a few hours.
