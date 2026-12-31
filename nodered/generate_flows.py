#!/usr/bin/env python3
"""Generate the Node-RED flow for the TIA-PRO1 colour sorting line.

Usage:
    python generate_flows.py [PLC_IP] [output.json]

Defaults: 192.168.0.30 and flows.json beside this file.

This replaces FUXA. Node-RED now owns the S7 connection, the historical
record and the operator screen. Factory I/O is untouched -- it talks to
PLCSIM Advanced through its own S7-PLCSIM driver and never knew FUXA
existed. Grafana is untouched in shape: this writes the SAME
`samples(ts, tag, device, value, raw)` table the mirror adapter wrote, so
the existing dashboard's queries work unchanged.

flows.json is a BUILD ARTEFACT. Never hand-edit it, and never edit the flow
in the Node-RED editor and press Deploy expecting it to survive -- the next
regeneration discards both silently. Change this file and regenerate.

The address map is NOT transcribed here. It is imported from
`../fuxa/generate_fuxa_project.py`, which remains the single source of truth
for the DB1 layout, for which tags may be written, and for what gets logged.
A second copy of 64 addresses would be a second thing to get wrong.

Known limitations, stated deliberately:

  * Every defect the FUXA build documented is a PLC-side defect and survives
    this port unchanged. `ratePerMin` (DB1.DBD82) is unreliable in both
    directions -- measured against counted throughput it differed by 13.8
    parts/min on average and read 0 through 18 minutes of real production.
    `sortingDone` is a live comparison, not a latch. `resetStats` has never
    produced an observable pulse across eleven resets. The screen says so;
    it does not hide them.
  * Availability, total time and run time are accumulated by THIS process
    from the PLC run bit. They start at zero when Node-RED starts and they
    reset when it restarts. They are not a shift calendar. FUXA had exactly
    the same property.
  * There is no OEE on this screen. Performance needs IDEAL_CYCLE_SECONDS,
    which nobody has measured; a fabricated OEE is worse than an absent one.
  * The mimic diagram is NOT ported. This is a Dashboard 1.x widget board,
    chosen deliberately: it is the syllabus toolset and it looks like what it
    is. The FUXA SVG views remain in `../fuxa/` as the record of that work.
  * Alarm acknowledgement is not implemented. FUXA's engine had `ackactive`;
    this has an active list and a logged transition history, and says so.
"""

import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FUXA_GEN = os.path.join(HERE, os.pardir, "fuxa", "generate_fuxa_project.py")

PLC_IP_DEFAULT = "192.168.0.30"
POLL_MS = 500          # same period FUXA used; the event resolution bound
KPI_INTERVAL = 5       # seconds, same as FUXA's OEE_INTERVAL
BUILD_INTERVAL = 60    # seconds between collector heartbeat rows
PULSE_MS = 300         # how long an hmi* command bit is held true

DEVICE_PLC = "d_s71500"   # kept so seeded FUXA history and new rows agree
DEVICE_CALC = "nodered"   # this process's own computed tags

DB_REL = "data/colour_sorter.db"


def load_source():
    """Import the FUXA generator for its tag map. It guards __main__."""
    spec = importlib.util.spec_from_file_location("fuxa_gen", FUXA_GEN)
    if spec is None or spec.loader is None:
        raise SystemExit("cannot import %s" % FUXA_GEN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SRC = load_source()
TAGS = SRC.TAGS
WRITABLE = SRC.WRITABLE
DAQ_ONCHANGE = SRC.DAQ_ONCHANGE
DAQ_SAMPLED = SRC.DAQ_SAMPLED
DAQ_DECODE = SRC.DAQ_DECODE
ALARM_DEFS = SRC.ALARM_DEFS

# The three KPIs this process computes and records. Names match FUXA's
# internal tags exactly so the Grafana dashboard keeps reading one series
# per KPI across the changeover instead of two.
CALC_TAGS = ("uptimePct", "totalTimeMin", "runTimeMin")


# --------------------------------------------------------------------------
# Address translation
#
# FUXA writes "DB1.DBX0.0" / "DB1.DBD14" / "DB1.DBW138".
# nodes7 (node-red-contrib-s7) wants "DB1,X0.0" / "DB1,DINT14" / "DB1,INT138".
# DB1 is a non-optimized global DB, which is what makes absolute addressing
# legal at all.
# --------------------------------------------------------------------------
def s7_address(fuxa_addr, ttype):
    if "." not in fuxa_addr:
        raise SystemExit("address %r has no DB prefix" % fuxa_addr)
    db, rest = fuxa_addr.split(".", 1)
    if not db.startswith("DB"):
        raise SystemExit("address %r is not in a DB" % fuxa_addr)
    if rest.startswith("DBX"):
        if ttype != "Bool":
            raise SystemExit("%s is a bit address but typed %s"
                             % (fuxa_addr, ttype))
        return "%s,X%s" % (db, rest[3:])
    if rest.startswith("DBD"):
        if ttype != "DInt":
            raise SystemExit("%s is a doubleword but typed %s"
                             % (fuxa_addr, ttype))
        return "%s,DINT%s" % (db, rest[3:])
    if rest.startswith("DBW"):
        if ttype != "Int":
            raise SystemExit("%s is a word but typed %s" % (fuxa_addr, ttype))
        return "%s,INT%s" % (db, rest[3:])
    raise SystemExit("unhandled address form %r" % fuxa_addr)


def vartable():
    return [{"addr": s7_address(addr, ttype), "name": name}
            for name, (ttype, addr) in TAGS.items()]


# --------------------------------------------------------------------------
# Ids. Stable and derived from a name, so two runs of this generator produce
# byte-identical JSON and a diff shows a real change.
# --------------------------------------------------------------------------
def nid(name):
    h = 0
    for ch in "colour-sorter/" + name:
        h = (h * 131 + ord(ch)) & 0xFFFFFFFFFFFFFFFF
    return "%016x" % h


FLOW = nid("flow/main")
EP = nid("cfg/s7")
DB = nid("cfg/sqlite")
BASE = nid("cfg/ui_base")


# --------------------------------------------------------------------------
# Screen layout
# --------------------------------------------------------------------------
TABS = [
    ("tab_over", "Overview", "dashboard", 1),
    ("tab_perf", "Performance", "trending_up", 2),
    ("tab_alarm", "Alarms", "warning", 3),
]

GROUPS = [
    ("g_status", "LINE STATUS", "tab_over", 1, 8),
    ("g_counts", "COUNTERS", "tab_over", 2, 8),
    ("g_lanes", "LANE PROGRESS", "tab_over", 3, 8),
    ("g_control", "OPERATOR CONTROLS", "tab_over", 4, 8),
    ("g_perf", "PRODUCTION PERFORMANCE", "tab_perf", 1, 12),
    ("g_trend", "TRENDS", "tab_perf", 2, 12),
    ("g_perfnote", "WHAT THESE FIGURES ARE", "tab_perf", 3, 12),
    ("g_alarm", "ACTIVE ALARMS", "tab_alarm", 1, 12),
    ("g_alarmnote", "WHAT THIS LIST IS", "tab_alarm", 2, 12),
]

# Widgets fed from the 500 ms poll. Each entry is one output of fn_live, in
# order, and the JS below builds the same list in the same order.
#   (key, kind, group, label, width, height, extra)
LIVE = [
    ("link",       "text", "g_status",  "LINK",          4, 1, {}),
    ("state",      "text", "g_status",  "STATE",         4, 1, {}),
    ("mode",       "text", "g_status",  "MODE",          4, 1, {}),
    ("target",     "text", "g_status",  "TARGET / LANE", 4, 1, {}),
    ("run",        "led",  "g_status",  "RUNNING",       4, 1, {"on": "#2f9e44"}),
    ("estop",      "led",  "g_status",  "E-STOP",        4, 1, {"on": "#d03a3a"}),
    ("fault",      "led",  "g_status",  "FAULT",         4, 1, {"on": "#d03a3a"}),
    ("material",   "led",  "g_status",  "NO MATERIAL",   4, 1, {"on": "#e0a030"}),
    # TARGET MET sits with the status lamps, not with the lane group. At the
    # 2-unit width the lane lamps use, its label wrapped to three lines and
    # overflowed the group -- the rendered board read "TARG ET MET" across
    # the card edge.
    ("done",       "led",  "g_status",  "TARGET MET",    4, 1, {"on": "#3a7fd0"}),

    ("greenCount", "text", "g_counts",  "GREEN",         4, 1, {}),
    ("blueCount",  "text", "g_counts",  "BLUE",          4, 1, {}),
    ("metalCount", "text", "g_counts",  "METAL",         4, 1, {}),
    ("totalCount", "text", "g_counts",  "TOTAL",         4, 1, {}),
    ("faults",     "text", "g_counts",  "FAULTS",        4, 1, {}),
    ("grand",      "text", "g_counts",  "GRAND TOTAL",   4, 1, {}),

    ("greenPct",   "gauge", "g_lanes",  "GREEN",         2, 3, {}),
    ("bluePct",    "gauge", "g_lanes",  "BLUE",          2, 3, {}),
    ("metalPct",   "gauge", "g_lanes",  "METAL",         2, 3, {}),
    ("greenFull",  "led",  "g_lanes",   "L1 FULL",       2, 1, {"on": "#d8c030"}),
    ("blueFull",   "led",  "g_lanes",   "L2 FULL",       2, 1, {"on": "#d8c030"}),
    ("metalFull",  "led",  "g_lanes",   "L3 FULL",       2, 1, {"on": "#d8c030"}),
]

# Widgets fed from the 5 s KPI tick.
KPI = [
    ("totalTimeMin", "text",  "g_perf",  "TOTAL TIME (MIN)",       3, 1, {}),
    ("uptimePct",    "gauge", "g_perf",  "AVAILABILITY (%)",       3, 3, {}),
    ("ratePerMin",   "text",  "g_perf",  "ACTUAL RATE (UNIT/MIN)", 3, 1, {}),
    ("runTimeMin",   "text",  "g_perf",  "MACHINE RUN TIME (MIN)", 3, 1, {}),
    ("chartRate",    "chart", "g_trend", "RATE (UNIT/MIN)",       12, 5, {}),
    ("chartAvail",   "chart", "g_trend", "AVAILABILITY (%)",      12, 5, {}),
]

# The seven command bits, in the order they appear on screen. Every one is in
# WRITABLE; assert_sane() refuses to emit a write node for anything else,
# which is what keeps one writer per tag.
BUTTONS = [
    ("hmiStart",      "START"),
    ("hmiStop",       "STOP"),
    ("hmiReset",      "RESET"),
    ("resetStats",    "CLEAR TOTALS"),
    ("hmiResetGreen", "RESET GREEN"),
    ("hmiResetBlue",  "RESET BLUE"),
    ("hmiResetMetal", "RESET METAL"),
]


def assert_sane():
    SRC.assert_tag_map_sane()
    seen = {}
    for name, (ttype, addr) in TAGS.items():
        a = s7_address(addr, ttype)
        if a in seen:
            raise SystemExit("nodes7 address %s used by both %s and %s"
                             % (a, seen[a], name))
        seen[a] = name
    for tag, _label in BUTTONS:
        if tag not in WRITABLE:
            raise SystemExit(
                "refusing to write %r -- not in WRITABLE. The PLC ORs the "
                "hmi* bits with the physical switches and each tag keeps "
                "exactly one writer." % tag)
        if tag not in TAGS:
            raise SystemExit("button %r is not a PLC tag" % tag)
    for tag in DAQ_ONCHANGE:
        if tag not in TAGS:
            raise SystemExit("%r logged on change but is not a PLC tag" % tag)
    for tag in DAQ_SAMPLED:
        if tag not in TAGS and tag not in CALC_TAGS:
            raise SystemExit(
                "%r is sampled but is neither a PLC tag nor computed here. "
                "oeeOverall was dropped from DAQ_SAMPLED on 2026-10-15 and "
                "must stay out: its Performance factor rests on "
                "IDEAL_CYCLE_SECONDS, which nobody has measured." % tag)
    overlap = set(DAQ_ONCHANGE) & set(DAQ_SAMPLED)
    if overlap:
        raise SystemExit("%s is both on-change and sampled"
                         % ", ".join(sorted(overlap)))
    for tag, _klass, _name, _text, _grp, _col in ALARM_DEFS:
        if tag not in TAGS:
            raise SystemExit("alarm on unknown tag %r" % tag)
    keys = [k for k, *_ in LIVE] + [k for k, *_ in KPI]
    if len(keys) != len(set(keys)):
        raise SystemExit("two widgets share a key")


# --------------------------------------------------------------------------
# Node constructors. Shapes follow the Festo MPS 203 flow already in this
# workspace, which is a working Dashboard 1.x + node-red-contrib-s7 project.
# --------------------------------------------------------------------------
def node(ntype, key, **kw):
    n = {"id": nid(key), "type": ntype, "z": FLOW}
    n.update(kw)
    return n


def ui_text(key, group, label, width, height, order):
    return node("ui_text", "ui/" + key, group=nid("ui/" + group), order=order,
                width=str(width), height=str(height), name=key, label=label,
                format="{{msg.payload}}", layout="row-spread", className="",
                wires=[])


def ui_led(key, group, label, width, height, order, on):
    return node("ui_led", "ui/" + key, order=order, group=nid("ui/" + group),
                width=str(width), height=str(height), label=label,
                labelPlacement="left", labelAlignment="left",
                colorForValue=[
                    {"color": "#3f4448", "value": "false", "valueType": "bool"},
                    {"color": on, "value": "true", "valueType": "bool"}],
                allowColorForValueInMessage=False, shape="circle",
                showGlow=True, name=key, wires=[])


def ui_gauge(key, group, label, width, height, order):
    return node("ui_gauge", "ui/" + key, name=key, group=nid("ui/" + group),
                order=order, width=str(width), height=str(height),
                gtype="gage", title=label, label="%", format="{{value}}",
                min=0, max="100",
                colors=["#3a7fd0", "#2f9e44", "#2f9e44"],
                seg1="", seg2="", diff=False, className="", wires=[])


def ui_chart(key, group, label, width, height, order):
    return node("ui_chart", "ui/" + key, name=key, group=nid("ui/" + group),
                order=order, width=str(width), height=str(height),
                label=label, chartType="line", legend="false",
                xformat="HH:mm:ss", interpolate="linear", nodata="no data",
                dot=False, ymin="", ymax="", removeOlder="4",
                removeOlderPoints="", removeOlderUnit="3600", cutout=0,
                useOneColor=False, useUTC=False,
                colors=["#3a7fd0", "#2f9e44", "#e0a030", "#d03a3a",
                        "#8f7ee6", "#5fb3b3", "#c97fa0", "#9aa5ad"],
                outputs=1, useDifferentColor=False, className="", wires=[[]])


def widget(key, kind, group, label, width, height, order, extra):
    if kind == "text":
        return ui_text(key, group, label, width, height, order)
    if kind == "led":
        return ui_led(key, group, label, width, height, order,
                      extra.get("on", "#2f9e44"))
    if kind == "gauge":
        return ui_gauge(key, group, label, width, height, order)
    if kind == "chart":
        return ui_chart(key, group, label, width, height, order)
    raise SystemExit("unknown widget kind %r" % kind)


def ui_template(key, group, order, width, height, html):
    return node("ui_template", "ui/" + key, group=nid("ui/" + group),
                name=key, order=order, width=str(width), height=str(height),
                format=html, storeOutMessages=True, fwdInMessages=True,
                resendOnRefresh=True, templateScope="local", className="",
                wires=[[]])


# --------------------------------------------------------------------------
# The function-node bodies.
#
# These are the port of FUXA's server-side script and of its DAQ collector.
# They are written here as text rather than loaded from .js files because
# Node-RED stores a function body inside flows.json and a second copy on
# disk would drift from the deployed one.
# --------------------------------------------------------------------------
STATE_WORDS = DAQ_DECODE["machineStatus"]


def js_live():
    """Decode the poll into one message per widget, in LIVE order."""
    keys = [k for k, *_ in LIVE]
    return "\n".join([
        "// Fan the 500 ms snapshot out to the Overview widgets.",
        "// One output per entry of LIVE in generate_flows.py, same order.",
        "const v = msg.payload || {};",
        "const n = x => { x = Number(x); return isFinite(x) ? x : 0; };",
        "const b = x => x === true || x === 1;",
        "const STATE = %s;" % json.dumps(STATE_WORDS),
        "const target = n(v.targetCount);",
        "// Lane progress against the SAME live target the tile shows, so a",
        "// bar and a number on this screen can never disagree. The PLC does",
        "// not publish a percentage (PCT in the FUXA generator is unfilled)",
        "// and a Dashboard gauge cannot take its maximum from a tag.",
        "const pct = c => target > 0"
        " ? Math.max(0, Math.min(100, Math.round((n(c) * 100) / target)))"
        " : 0;",
        "// Keep the newest snapshot where the KPI tick and the DAQ writer",
        "// can read it. flow context, not global: one line, one flow.",
        "flow.set('snapshot', v);",
        "flow.set('snapshotTs', Date.now());",
        "const out = {};",
        "out.link = flow.get('link') || 'UNKNOWN';",
        "out.state = STATE[String(n(v.machineStatus))] || "
        "('UNKNOWN (' + n(v.machineStatus) + ')');",
        "out.mode = b(v.modeAuto) ? 'AUTO' : 'MANUAL';",
        "out.target = String(target);",
        "out.run = b(v.run);",
        "out.estop = b(v.eStopActive);",
        "out.fault = b(v.anyFault);",
        "out.material = b(v.materialEmpty);",
        "out.greenCount = String(n(v.greenCount));",
        "out.blueCount = String(n(v.blueCount));",
        "out.metalCount = String(n(v.metalCount));",
        "out.totalCount = String(n(v.totalCount));",
        "out.faults = String(n(v.totalFaultCount));",
        "out.grand = String(n(v.grandTotalCount));",
        "out.greenPct = pct(v.greenCount);",
        "out.bluePct = pct(v.blueCount);",
        "out.metalPct = pct(v.metalCount);",
        "out.greenFull = b(v.greenFull);",
        "out.blueFull = b(v.blueFull);",
        "out.metalFull = b(v.metalFull);",
        "out.done = b(v.sortingDone);",
        "const order = %s;" % json.dumps(keys),
        "return order.map(k => ({ payload: out[k], topic: k }));",
    ])


def js_kpi():
    """Port of FUXA's computeOee, minus everything it could not defend."""
    step = KPI_INTERVAL / 60.0
    return "\n".join([
        "// Availability, elapsed time and run time, recomputed every %ds."
        % KPI_INTERVAL,
        "//",
        "// This is the port of FUXA's computeOee script, with the OEE taken",
        "// out. Availability here is run time over ELAPSED time since this",
        "// flow started, not over a planned shift: there is no shift",
        "// calendar anywhere in this system and elapsed time is the one",
        "// denominator the process can actually observe. It resets when",
        "// Node-RED restarts. Say so whenever the number is quoted.",
        "//",
        "// It deliberately does NOT divide the PLC's runMinute: that tag",
        "// was observed falling during a session (14 -> 1 -> 9 -> 1), so it",
        "// appears to count the current run and reset. Sampling the run bit",
        "// on every tick is correct whatever runMinute turns out to mean.",
        "const v = flow.get('snapshot') || {};",
        "const n = x => { x = Number(x); return isFinite(x) ? x : 0; };",
        "const clamp = x => Math.max(0, Math.min(100, isFinite(x) ? x : 0));",
        "const running = (v.run === true || v.run === 1) ? 1 : 0;",
        "const elapsed = n(flow.get('elapsedMin')) + %s;" % repr(step),
        "const runAcc = n(flow.get('runAccumMin')) + (running ? %s : 0);"
        % repr(step),
        "flow.set('elapsedMin', elapsed);",
        "flow.set('runAccumMin', runAcc);",
        "const uptimePct = Math.round("
        "clamp(elapsed > 0 ? (runAcc * 100) / elapsed : 0));",
        "// Rounded here, not at the widget: these are accumulators and the",
        "// raw value reaches a screen as 27.333333333333332.",
        "const totalTimeMin = Math.round(elapsed * 10) / 10;",
        "const runTimeMin = Math.round(runAcc * 10) / 10;",
        "const rate = n(v.ratePerMin);",
        "// Where the DAQ writer reads them from. Written as the same three",
        "// names FUXA used so Grafana keeps one series per KPI.",
        "flow.set('calc', { uptimePct: uptimePct,"
        " totalTimeMin: totalTimeMin, runTimeMin: runTimeMin });",
        "const stamp = new Date();",
        "return [",
        "  { payload: totalTimeMin.toFixed(1) },",
        "  { payload: uptimePct },",
        "  { payload: String(rate) },",
        "  { payload: runTimeMin.toFixed(1) },",
        "  { payload: rate, topic: 'rate', timestamp: stamp },",
        "  { payload: uptimePct, topic: 'availability', timestamp: stamp },",
        "];",
    ])


def device_names(plc_ip):
    """Who wrote a row.

    A run against `fuxa/fake_plc.js` on loopback writes simulated production
    into the same table the real line's history lives in, and nothing in a
    row would say so. So a loopback endpoint records `fixture` instead of
    the device id, and `fixture-calc` for the computed tags. Grafana filters
    on `tag` and shows every row, which is the point: fixture data stays
    visible AND labelled, rather than quietly indistinguishable from the
    plant.
    """
    if plc_ip in ("127.0.0.1", "localhost", "::1", "[::1]"):
        return "fixture", "fixture-calc"
    return DEVICE_PLC, DEVICE_CALC


def js_daq(dev_plc, dev_calc):
    """The DAQ collector. FUXA's two modes, reimplemented honestly."""
    return "\n".join([
        "// Historical logging.",
        "//",
        "// FUXA's own rule, from deviceUtils.tagDaqToSave():",
        "//   on-change tags  record when the value moves, plus exactly one",
        "//                   row the first time the tag is seen after a",
        "//                   restart, and nothing else.",
        "//   sampled tags    record every N seconds whatever they read.",
        "//",
        "// One difference, and it is a FIX rather than a port. FUXA computed",
        "// `changed` once per block read and copied it to every tag in the",
        "// block, so materialEmpty -- which shares byte 26 with three other",
        "// bits -- wrote 80 rows for 4 real transitions, 94% waste",
        "// (measured 2026-10-15, devices/s7/index.js:320-337). The compare",
        "// below is per tag, so a byte-sharing bit no longer logs its",
        "// neighbours' movement.",
        "const ONCHANGE = %s;" % json.dumps(list(DAQ_ONCHANGE)),
        "const SAMPLED = %s;" % json.dumps(DAQ_SAMPLED),
        "const CALC = %s;" % json.dumps(list(CALC_TAGS)),
        "const DEV_PLC = %s;" % json.dumps(dev_plc),
        "const DEV_CALC = %s;" % json.dumps(dev_calc),
        "const v = msg.payload || {};",
        "const calc = flow.get('calc') || {};",
        "const last = flow.get('daqLast') || {};",
        "const lastWrite = flow.get('daqLastWrite') || {};",
        "const now = Date.now();",
        "const num = x => {",
        "  if (x === true) return 1;",
        "  if (x === false) return 0;",
        "  const y = Number(x);",
        "  return isFinite(y) ? y : null;",
        "};",
        "const rows = [];",
        "const push = (tag, raw, dev) => {",
        "  const value = num(raw);",
        "  if (value === null) return;",
        "  rows.push('(' + now + ',' + q(tag) + ',' + q(dev) + ',' + value"
        " + ',' + q(String(value)) + ')');",
        "};",
        "// Every value written here is a number and every tag name comes",
        "// from this project's own table, but the quoting is real rather",
        "// than assumed -- a generated INSERT that trusts its inputs is a",
        "// habit worth not having.",
        "function q(s) { return \"'\" + String(s).replace(/'/g, \"''\") + \"'\"; }",
        "for (const tag of ONCHANGE) {",
        "  if (!(tag in v)) continue;",
        "  const cur = num(v[tag]);",
        "  if (cur === null) continue;",
        "  if (!(tag in last) || last[tag] !== cur) {",
        "    push(tag, cur, DEV_PLC);",
        "    last[tag] = cur;",
        "  }",
        "}",
        "for (const tag of Object.keys(SAMPLED)) {",
        "  const period = SAMPLED[tag] * 1000;",
        "  const isCalc = CALC.indexOf(tag) >= 0;",
        "  const src = isCalc ? calc : v;",
        "  if (!(tag in src)) continue;",
        "  if (lastWrite[tag] && now - lastWrite[tag] < period) continue;",
        "  push(tag, src[tag], isCalc ? DEV_CALC : DEV_PLC);",
        "  lastWrite[tag] = now;",
        "}",
        "flow.set('daqLast', last);",
        "flow.set('daqLastWrite', lastWrite);",
        "if (!rows.length) return null;",
        "flow.set('daqRows', (flow.get('daqRows') || 0) + rows.length);",
        "return { topic: 'insert into samples(ts,tag,device,value,raw)"
        " values ' + rows.join(',') };",
    ])


def js_alarms():
    """One alarm per condition, evaluated on the poll.

    FUXA had an alarm engine; Node-RED does not, so this is it. Each alarm
    is a bit being 1, which is exactly what ALARM_DEFS already said -- the
    FUXA definitions carried min and max of 1.
    """
    defs = [{"tag": t, "klass": k, "name": nm, "text": tx,
             "group": g, "colour": c}
            for t, k, nm, tx, g, c in ALARM_DEFS]
    return "\n".join([
        "// Active alarms, and a logged row on every transition.",
        "//",
        "// Ported from ALARM_DEFS in the FUXA generator -- same nine",
        "// conditions, same text, same grouping. What is NOT ported is",
        "// acknowledgement: FUXA's engine had ackactive and this does not.",
        "// An operator cannot acknowledge anything here, and the screen",
        "// says so rather than drawing a button that does nothing.",
        "const DEFS = %s;" % json.dumps(defs),
        "const v = msg.payload || {};",
        "const b = x => x === true || x === 1;",
        "const prev = flow.get('alarmState') || {};",
        "const since = flow.get('alarmSince') || {};",
        "const now = Date.now();",
        "const active = [];",
        "const rows = [];",
        "function q(s) { return \"'\" + String(s).replace(/'/g, \"''\") + \"'\"; }",
        "for (const d of DEFS) {",
        "  if (!(d.tag in v)) continue;",
        "  const on = b(v[d.tag]);",
        "  if (on && !prev[d.tag]) {",
        "    since[d.tag] = now;",
        "    rows.push('(' + now + ',' + q(d.tag) + ',' + q(d.name) + ','"
        " + q(d.klass) + ',' + q(d.group) + ',1)');",
        "  } else if (!on && prev[d.tag]) {",
        "    rows.push('(' + now + ',' + q(d.tag) + ',' + q(d.name) + ','"
        " + q(d.klass) + ',' + q(d.group) + ',0)');",
        "  }",
        "  prev[d.tag] = on;",
        "  if (on) {",
        "    active.push({ name: d.name, klass: d.klass, group: d.group,",
        "                  colour: d.colour, text: d.text,",
        "                  since: since[d.tag] || now });",
        "  }",
        "}",
        "flow.set('alarmState', prev);",
        "flow.set('alarmSince', since);",
        "// Severity first, then oldest first within a severity.",
        "const RANK = { highhigh: 0, high: 1, low: 2, info: 3 };",
        "active.sort((a, c) => (RANK[a.klass] - RANK[c.klass])"
        " || (a.since - c.since));",
        "const out = [{ payload: active }, null];",
        "if (rows.length) {",
        "  out[1] = { topic: 'insert into alarms(ts,tag,name,klass,grp,active)"
        " values ' + rows.join(',') };",
        "}",
        "return out;",
    ])


def js_link():
    """The link indicator. No watchdog, deliberately."""
    return "\n".join([
        "// What the S7 node itself reports, passed through unchanged.",
        "//",
        "// NO AUTO-RECOVERY HERE, DELIBERATELY. FUXA grew a watchdog that",
        "// cycled the device after three failed checks. It fired correctly",
        "// and made things worse: after the cycle the driver stopped polling",
        "// instead of reconnecting, nothing updated the link tag, and the",
        "// screen reported LINK = LIVE and IDLE with every counter at zero",
        "// while the PLC was running and sorting. An indicator that can",
        "// freeze on LIVE is the exact failure the indicator exists to",
        "// catch. node-red-contrib-s7 reconnects on its own; this node only",
        "// reports, and when it cannot it says so.",
        "const t = (msg.status && msg.status.text) || '';",
        "let link = 'UNKNOWN';",
        "if (/online|connected/i.test(t)) link = 'LIVE';",
        "else if (/offline|disconnect|error|not connected/i.test(t))"
        " link = 'LOST';",
        "else if (t) link = t.toUpperCase();",
        "flow.set('link', link);",
        "return { payload: link };",
    ])


def js_build():
    """Collector heartbeat, so a dead collector cannot read as an idle line."""
    return "\n".join([
        "// The freshness row the Grafana dashboard's MIRROR AGE panel reads.",
        "// Under FUXA that panel measured the mirror adapter. There is no",
        "// adapter now, so it measures this collector instead -- the same",
        "// question, one hop shorter.",
        "const now = Date.now();",
        "const rows = flow.get('daqRows') || 0;",
        "return [",
        "  { topic: 'delete from build where built_at < ' + (now - 3600000) },",
        "  { topic: 'insert into build(built_at,rows,sources,ok,note)"
        " values (' + now + ',' + rows + ',1,1,' + \"'node-red'\" + ')' },",
        "];",
    ])


SCHEMA = [
    # Identical to the mirror's schema. The columns are not negotiable: the
    # Grafana dashboard is generated against them and 6,518 rows of FUXA
    # history get seeded into this same table by seed_from_fuxa.py.
    "create table if not exists samples (ts integer not null,"
    " tag text not null, device text not null, value real, raw text)",
    "create index if not exists ix_samples_tag_ts on samples(tag, ts)",
    "create index if not exists ix_samples_ts on samples(ts)",
    "create table if not exists alarms (ts integer not null, tag text,"
    " name text, klass text, grp text, active integer)",
    "create index if not exists ix_alarms_ts on alarms(ts)",
    "create table if not exists build (built_at integer, rows integer,"
    " sources integer, ok integer, note text)",
]


def js_schema():
    return "\n".join([
        "// Runs once on deploy. `create table if not exists` so a restart",
        "// never touches the rows already there.",
        "//",
        "// ONE message carrying every statement, run by the sqlite node in",
        "// `batch` mode, which calls db.exec and therefore runs them in",
        "// order. Two earlier shapes were wrong and both failed quietly:",
        "//   - a flat array out of a one-output function sends element 0",
        "//     and DISCARDS the rest, so only `samples` was created and the",
        "//     heartbeat failed every 60 s on `no such table: build`;",
        "//   - six separate messages into a msg.topic-mode node raced, and",
        "//     `create index ix_alarms_ts` reached the database before the",
        "//     table it indexes: `no such table: main.alarms`.",
        "return { topic: %s.join(';') + ';' };" % json.dumps(SCHEMA),
    ])


# --------------------------------------------------------------------------
# The alarm and performance notes drawn on screen.
#
# Every one of these sentences is a measurement or an admitted absence. None
# of them is a guess, and nothing on this board claims more than the record
# behind it supports.
# --------------------------------------------------------------------------
PERF_NOTE = """<div style="font:12px/1.5 system-ui,sans-serif;opacity:.85">
<b>TOTAL TIME</b> and <b>MACHINE RUN TIME</b> are accumulated by Node-RED
from the PLC run bit, every 5&nbsp;s. They start at zero when this flow
starts and <b>reset when Node-RED restarts</b>. They are not a shift clock.
<br><b>AVAILABILITY</b> is run time / total time on those same two
accumulators. It is deliberately <i>not</i> computed from the PLC's
<code>runMinute</code>, which was observed falling mid-session
(14&rarr;1&rarr;9&rarr;1).
<br><b>ACTUAL RATE</b> is the PLC's own <code>DB1.DBD82</code> and is
<b>unreliable</b>. Measured against throughput counted off
<code>totalCount</code> it differed by 13.8&nbsp;parts/min on average and 95
at worst, read 0 through 18 minutes of real production, and once held 34 for
192 samples with the line stopped. It is shown because it is what the PLC
says, not because it is true. The cause is PLC-side and unresolved.
<br>There is <b>no OEE</b> on this board. Performance needs an ideal cycle
time nobody has measured.
</div>"""

ALARM_NOTE = """<div style="font:12px/1.5 system-ui,sans-serif;opacity:.85">
Nine conditions, ported from the FUXA project unchanged. An alarm here is a
DB1 bit reading 1 at the 500&nbsp;ms poll &mdash; a condition shorter than one
poll leaves no trace at all.
<br><b>There is no acknowledgement.</b> FUXA's engine had one and this does
not; the list shows what is true now, and every transition is written to the
<code>alarms</code> table for later reading.
<br><code>eStopActive</code> (DB1.DBX13.0) has been observed TRUE while
<code>machineStatus</code> read IDLE on an idle machine. Either the bit is
not what the name says, or it is active-low, or the status logic ignores it.
Unresolved, and not papered over here.
<br><b>TARGET MET</b> comes from <code>sortingDone</code>, which is a live
comparison and not a latch: lowering the target after a starved stop has
made it true 33&nbsp;s after the line stopped.
</div>"""

ALARM_TABLE = """<style>
.al-t{width:100%;border-collapse:collapse;font:12px/1.4 system-ui,sans-serif}
.al-t th{text-align:left;padding:4px 6px;opacity:.6;font-weight:600;
         border-bottom:1px solid rgba(128,128,128,.4)}
.al-t td{padding:4px 6px;border-bottom:1px solid rgba(128,128,128,.15)}
.al-c{display:inline-block;width:10px;height:10px;border-radius:2px}
.al-none{padding:10px 6px;opacity:.6;font:12px system-ui,sans-serif}
</style>
<div ng-if="!msg.payload || msg.payload.length === 0" class="al-none">
  No active alarm.
</div>
<table class="al-t" ng-if="msg.payload.length">
  <tr><th></th><th>ALARM</th><th>GROUP</th><th>CLASS</th><th>SINCE</th>
      <th>DESCRIPTION</th></tr>
  <tr ng-repeat="a in msg.payload">
    <td><span class="al-c" style="background:{{a.colour}}"></span></td>
    <td><b>{{a.name}}</b></td>
    <td>{{a.group}}</td>
    <td>{{a.klass}}</td>
    <td>{{a.since | date:'HH:mm:ss'}}</td>
    <td>{{a.text}}</td>
  </tr>
</table>"""


# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------
def build_flows(plc_ip):
    assert_sane()
    out = []

    out.append({"id": FLOW, "type": "tab", "label": "Colour Sorter",
                "disabled": False,
                "info": "Generated by generate_flows.py. Do not hand-edit:"
                        " the next regeneration discards the edit silently.",
                "env": []})

    out.append({"id": EP, "type": "s7 endpoint", "transport": "iso-on-tcp",
                "address": plc_ip, "port": "102", "rack": "0", "slot": "1",
                "localtsaphi": "01", "localtsaplo": "00",
                "remotetsaphi": "01", "remotetsaplo": "00",
                "connmode": "rack-slot", "adapter": "", "busaddr": 2,
                "cycletime": POLL_MS, "timeout": 2000,
                "name": "S7-1500 PLCSIM", "vartable": vartable()})

    out.append({"id": DB, "type": "sqlitedb", "db": DB_REL, "mode": "RWC"})

    out.append({"id": BASE, "type": "ui_base", "theme": {
        "name": "theme-dark",
        "lightTheme": {"default": "#0094CE", "baseColor": "#0094CE",
                       "baseFont": "-apple-system,BlinkMacSystemFont,"
                                   "Segoe UI,Roboto,sans-serif",
                       "edited": False, "reset": False},
        "darkTheme": {"default": "#097479", "baseColor": "#3a7fd0",
                      "baseFont": "-apple-system,BlinkMacSystemFont,"
                                  "Segoe UI,Roboto,sans-serif",
                      "edited": True, "reset": False},
        "customTheme": {"name": "Untitled Theme 1", "default": "#4B7930",
                        "baseColor": "#4B7930",
                        "baseFont": "-apple-system,BlinkMacSystemFont,"
                                    "Segoe UI,Roboto,sans-serif"},
        "themeState": {"base-color": {"default": "#3a7fd0",
                                      "value": "#3a7fd0", "edited": False},
                       "page-titlebar-backgroundColor": {
                           "value": "#3a7fd0", "edited": False},
                       "page-backgroundColor": {"value": "#16191b",
                                                "edited": False},
                       "page-sidebar-backgroundColor": {"value": "#1f2325",
                                                        "edited": False},
                       "group-textColor": {"value": "#e6e9ea",
                                           "edited": False},
                       "group-borderColor": {"value": "#2b3033",
                                             "edited": False},
                       "group-backgroundColor": {"value": "#1f2325",
                                                 "edited": False},
                       "widget-textColor": {"value": "#e6e9ea",
                                            "edited": False},
                       "widget-backgroundColor": {"value": "#3a7fd0",
                                                  "edited": False},
                       "widget-borderColor": {"value": "#1f2325",
                                              "edited": False},
                       "base-font": {
                           "value": "-apple-system,BlinkMacSystemFont,"
                                    "Segoe UI,Roboto,sans-serif"}},
        "angularTheme": {"primary": "indigo", "accents": "blue",
                         "warn": "red", "background": "grey",
                         "palette": "light"}},
        "site": {"name": "Colour Sorter", "hideToolbar": "false",
                 "allowSwipe": "false", "lockMenu": "false",
                 "allowTempTheme": "true", "dateFormat": "DD/MM/YYYY",
                 "sizes": {"sx": 48, "sy": 48, "gx": 6, "gy": 6, "cx": 6,
                           "cy": 6, "px": 0, "py": 0}}})

    for key, name, icon, order in TABS:
        out.append({"id": nid("ui/" + key), "type": "ui_tab", "name": name,
                    "icon": icon, "order": order, "disabled": False,
                    "hidden": False})

    for key, name, tab, order, width in GROUPS:
        out.append({"id": nid("ui/" + key), "type": "ui_group", "name": name,
                    "tab": nid("ui/" + tab), "order": order, "disp": True,
                    "width": str(width), "collapse": False, "className": ""})

    # ---- the poll, and the three readers hanging off it ------------------
    x0, y = 140, 80
    live_ids = [nid("ui/" + k) for k, *_ in LIVE]
    out.append(node("s7 in", "s7/poll", endpoint=EP, mode="all", diff=False,
                    name="poll %dms" % POLL_MS, x=x0, y=y,
                    wires=[[nid("fn/live"), nid("fn/daq"), nid("fn/alarms")]]))

    out.append(node("function", "fn/live", name="decode -> widgets",
                    func=js_live(), outputs=len(LIVE), timeout=0, noerr=0,
                    initialize="", finalize="", libs=[],
                    x=x0 + 220, y=y, wires=[[i] for i in live_ids]))

    order_in_group = {}
    for key, kind, group, label, w, h, extra in LIVE:
        order_in_group[group] = order_in_group.get(group, 0) + 1
        out.append(widget(key, kind, group, label, w, h,
                          order_in_group[group], extra))

    # ---- KPI tick --------------------------------------------------------
    y += 420
    kpi_ids = [nid("ui/" + k) for k, *_ in KPI]
    out.append(node("inject", "inj/kpi", name="%ds" % KPI_INTERVAL,
                    props=[{"p": "payload"}], repeat=str(KPI_INTERVAL),
                    crontab="", once=True, onceDelay="2", topic="",
                    payload="", payloadType="date", x=x0, y=y,
                    wires=[[nid("fn/kpi")]]))
    out.append(node("function", "fn/kpi", name="availability / run time",
                    func=js_kpi(), outputs=len(KPI), timeout=0, noerr=0,
                    initialize="", finalize="", libs=[],
                    x=x0 + 220, y=y, wires=[[i] for i in kpi_ids]))
    for key, kind, group, label, w, h, extra in KPI:
        order_in_group[group] = order_in_group.get(group, 0) + 1
        out.append(widget(key, kind, group, label, w, h,
                          order_in_group[group], extra))

    # ---- DAQ -------------------------------------------------------------
    y += 200
    dev_plc, dev_calc = device_names(plc_ip)
    out.append(node("function", "fn/daq", name="DAQ",
                    func=js_daq(dev_plc, dev_calc), outputs=1, timeout=0,
                    noerr=0,
                    initialize="", finalize="", libs=[],
                    x=x0 + 220, y=y, wires=[[nid("sql/daq")]]))
    out.append(node("sqlite", "sql/daq", mydb=DB, sqlquery="msg.topic",
                    sql="", name="samples", x=x0 + 450, y=y, wires=[[]]))

    # ---- alarms ----------------------------------------------------------
    y += 60
    out.append(node("function", "fn/alarms", name="alarm engine",
                    func=js_alarms(), outputs=2, timeout=0, noerr=0,
                    initialize="", finalize="", libs=[],
                    x=x0 + 220, y=y,
                    wires=[[nid("ui/alarmTable")], [nid("sql/alarms")]]))
    out.append(node("sqlite", "sql/alarms", mydb=DB, sqlquery="msg.topic",
                    sql="", name="alarms", x=x0 + 450, y=y + 40, wires=[[]]))
    out.append(ui_template("alarmTable", "g_alarm", 1, 12, 8, ALARM_TABLE))
    out.append(ui_template("alarmNote", "g_alarmnote", 1, 12, 5, ALARM_NOTE))
    out.append(ui_template("perfNote", "g_perfnote", 1, 12, 5, PERF_NOTE))

    # ---- link indicator --------------------------------------------------
    y += 120
    out.append(node("status", "st/link", name="s7 status",
                    scope=[nid("s7/poll")], x=x0, y=y,
                    wires=[[nid("fn/link")]]))
    out.append(node("function", "fn/link", name="link state",
                    func=js_link(), outputs=1, timeout=0, noerr=0,
                    initialize="", finalize="", libs=[],
                    x=x0 + 220, y=y, wires=[[nid("ui/link")]]))

    # ---- schema and collector heartbeat ----------------------------------
    y += 80
    out.append(node("inject", "inj/schema", name="on deploy",
                    props=[{"p": "payload"}], repeat="", crontab="",
                    once=True, onceDelay="0.5", topic="", payload="",
                    payloadType="date", x=x0, y=y,
                    wires=[[nid("fn/schema")]]))
    out.append(node("function", "fn/schema", name="create tables",
                    func=js_schema(), outputs=1, timeout=0, noerr=0,
                    initialize="", finalize="", libs=[],
                    x=x0 + 220, y=y, wires=[[nid("sql/schema")]]))
    # batch mode: db.exec, which runs several statements in the order given.
    # The other modes use db.all, which takes one statement per message and
    # gives no ordering between them.
    out.append(node("sqlite", "sql/schema", mydb=DB, sqlquery="batch",
                    sql="", name="schema", x=x0 + 450, y=y, wires=[[]]))

    y += 60
    out.append(node("inject", "inj/build", name="%ds" % BUILD_INTERVAL,
                    props=[{"p": "payload"}], repeat=str(BUILD_INTERVAL),
                    crontab="", once=True, onceDelay="5", topic="",
                    payload="", payloadType="date", x=x0, y=y,
                    wires=[[nid("fn/build")]]))
    out.append(node("function", "fn/build", name="collector heartbeat",
                    func=js_build(), outputs=2, timeout=0, noerr=0,
                    initialize="", finalize="", libs=[],
                    x=x0 + 220, y=y,
                    wires=[[nid("sql/build")], [nid("sql/build")]]))
    out.append(node("sqlite", "sql/build", mydb=DB, sqlquery="msg.topic",
                   sql="", name="build", x=x0 + 450, y=y, wires=[[]]))

    # ---- the seven command bits ------------------------------------------
    #
    # button -> trigger -> s7 out. The trigger holds the bit true for
    # PULSE_MS and then writes false, which is the same shape FUXA's write
    # action had: the PLC ORs these with the physical switches, so a bit left
    # true would hold the line in that command.
    y += 100
    for i, (tag, label) in enumerate(BUTTONS):
        by = y + i * 50
        order_in_group["g_control"] = order_in_group.get("g_control", 0) + 1
        out.append(node("ui_button", "ui/btn_" + tag, name=tag,
                        group=nid("ui/g_control"),
                        order=order_in_group["g_control"], width="4",
                        height="1", passthru=False, label=label, tooltip="",
                        color="", bgcolor="", className="", icon="",
                        payload="true", payloadType="bool", topic=tag,
                        topicType="str", x=x0, y=by,
                        wires=[[nid("trg/" + tag)]]))
        out.append(node("trigger", "trg/" + tag, name="%dms" % PULSE_MS,
                        op1="true", op2="false", op1type="bool",
                        op2type="bool", duration=str(PULSE_MS), extend=False,
                        overrideDelay=False, units="ms", reset="",
                        bytopic="all", topic="topic", outputs=1,
                        x=x0 + 220, y=by, wires=[[nid("s7out/" + tag)]]))
        out.append(node("s7 out", "s7out/" + tag, endpoint=EP, variable=tag,
                        name=tag, x=x0 + 420, y=by, wires=[]))

    return out


def main():
    plc_ip = sys.argv[1] if len(sys.argv) > 1 else PLC_IP_DEFAULT
    dest = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE,
                                                              "flows.json")
    flows = build_flows(plc_ip)
    with open(dest, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(flows, fh, indent=4, ensure_ascii=False, sort_keys=False)
        fh.write("\n")

    kinds = {}
    for n in flows:
        kinds[n["type"]] = kinds.get(n["type"], 0) + 1
    print("wrote %s" % dest)
    print("  PLC            %s:102 rack 0 slot 1, polled every %d ms"
          % (plc_ip, POLL_MS))
    print("  tags           %d read (%d writable: %s)"
          % (len(TAGS), len(BUTTONS),
             ", ".join(t for t, _ in BUTTONS)))
    print("  screens        %d tabs, %d groups, %d widgets"
          % (len(TABS), len(GROUPS), len(LIVE) + len(KPI) + 3))
    print("  recorded       %d on change, %d sampled (%s)"
          % (len(DAQ_ONCHANGE), len(DAQ_SAMPLED),
             ", ".join("%s/%ds" % (k, v)
                       for k, v in sorted(DAQ_SAMPLED.items()))))
    print("  alarms         %d conditions, no acknowledgement"
          % len(ALARM_DEFS))
    print("  database       %s (samples, alarms, build)" % DB_REL)
    dev_plc, dev_calc = device_names(plc_ip)
    print("  device column  %s / %s%s"
          % (dev_plc, dev_calc,
             "   <-- LOOPBACK: rows are labelled as fixture data"
             if dev_plc == "fixture" else ""))
    print("  nodes          %d total: %s"
          % (len(flows),
             ", ".join("%s x%d" % (k, v) for k, v in sorted(kinds.items()))))
    print("  NOT ported     the five FUXA SVG views, the derived event log,")
    print("                 alarm acknowledgement. See README.md.")


if __name__ == "__main__":
    main()
