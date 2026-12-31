#!/usr/bin/env python3
"""Assertions over the generated Node-RED flow.

Usage:
    python test_flows.py [flows.json]

Written the way test_daq_config.py is written for the FUXA build: it reads
the artefact, not the generator, so a generator that produces something
other than what it claims fails here rather than on the rig.

The address translation is implemented a SECOND time in this file,
deliberately. A test that imports the function it is testing proves the
function is consistent with itself and nothing else; 64 PLC addresses are
worth a second opinion.

What this file cannot check, and does not pretend to:

  * whether an address is the right address. The DB1 map was transcribed
    from a screen recording, not a tag export. Only the PLC can settle that,
    and the FUXA build's measurements against the live CPU are the only
    corroboration this project has.
  * whether the flow runs. Node-RED has to load it for that, and the PLC has
    to answer for the values to mean anything.
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
GEN = os.path.join(HERE, "generate_flows.py")
FUXA_GEN = os.path.join(HERE, os.pardir, "fuxa", "generate_fuxa_project.py")

PASS = 0
FAIL = []


def ok(cond, what):
    global PASS
    if cond:
        PASS += 1
    else:
        FAIL.append(what)


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def translate(addr, ttype):
    """Second implementation. Must agree with the generator's."""
    db, rest = addr.split(".", 1)
    kind = rest[:3]
    body = rest[3:]
    want = {"DBX": ("Bool", "X"), "DBD": ("DInt", "DINT"),
            "DBW": ("Int", "INT")}
    if kind not in want:
        return None
    expect_type, prefix = want[kind]
    if ttype != expect_type:
        return None
    return "%s,%s%s" % (db, prefix, body)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE,
                                                              "flows.json")
    flows = json.load(open(path, encoding="utf-8"))
    src = load(FUXA_GEN, "fuxa_gen")
    gen = load(GEN, "flow_gen")

    by_id = {n["id"]: n for n in flows}
    by_type = {}
    for n in flows:
        by_type.setdefault(n["type"], []).append(n)

    ok(len(by_id) == len(flows), "two nodes share an id")

    # ---- every wire points at a node that exists -------------------------
    dangling = []
    for n in flows:
        for port in n.get("wires", []) or []:
            for target in port:
                if target not in by_id:
                    dangling.append("%s -> %s" % (n.get("name") or n["id"],
                                                  target))
    ok(not dangling, "dangling wires: %s" % dangling)

    for n in flows:
        for key in ("group", "tab", "endpoint", "mydb"):
            ref = n.get(key)
            if isinstance(ref, str) and ref and key in n:
                ok(ref in by_id,
                   "%s %s references missing %s %s"
                   % (n["type"], n.get("name", ""), key, ref))

    # ---- the PLC endpoint ------------------------------------------------
    eps = by_type.get("s7 endpoint", [])
    ok(len(eps) == 1, "expected exactly one s7 endpoint, got %d" % len(eps))
    ep = eps[0]
    ok(ep["port"] == "102", "port is %s, not 102" % ep["port"])
    ok(ep["rack"] == "0" and ep["slot"] == "1",
       "rack/slot is %s/%s, not 0/1" % (ep["rack"], ep["slot"]))
    ok(ep["transport"] == "iso-on-tcp", "transport is %s" % ep["transport"])
    ok(ep["cycletime"] == gen.POLL_MS,
       "cycletime %s, expected %s" % (ep["cycletime"], gen.POLL_MS))

    # ---- the tag table, against the FUXA source --------------------------
    vt = {v["name"]: v["addr"] for v in ep["vartable"]}
    ok(len(ep["vartable"]) == len(vt), "a tag name appears twice")
    ok(set(vt) == set(src.TAGS),
       "tag set differs from the FUXA map: missing %s, extra %s"
       % (sorted(set(src.TAGS) - set(vt)), sorted(set(vt) - set(src.TAGS))))
    for name, (ttype, addr) in src.TAGS.items():
        want = translate(addr, ttype)
        ok(want is not None, "%s: %s is not a translatable %s"
           % (name, addr, ttype))
        ok(vt.get(name) == want,
           "%s is %s, expected %s (from %s %s)"
           % (name, vt.get(name), want, ttype, addr))
    ok(len(set(vt.values())) == len(vt), "two tags share a nodes7 address")

    # Non-optimized DB access: a word or doubleword on an odd byte is
    # illegal and would read garbage rather than fail.
    for name, addr in vt.items():
        body = addr.split(",", 1)[1]
        if body.startswith("DINT") or body.startswith("INT"):
            digits = body[4:] if body.startswith("DINT") else body[3:]
            ok(int(digits) % 2 == 0, "%s at %s is on an odd byte"
               % (name, addr))

    # ---- exactly one writer per writable tag, and nothing else written ---
    outs = by_type.get("s7 out", [])
    written = [n["variable"] for n in outs]
    ok(len(written) == len(set(written)),
       "a tag has two s7 out nodes: %s" % written)
    ok(set(written) == {t for t, _ in gen.BUTTONS},
       "written set %s does not match the buttons" % sorted(written))
    for tag in written:
        ok(tag in src.WRITABLE,
           "%s is written but is not in the FUXA WRITABLE set. The PLC ORs "
           "the hmi* bits with the physical switches; each tag keeps one "
           "writer." % tag)
        ok(tag in src.TAGS, "%s is written but is not a PLC tag" % tag)
    ok(len(outs) == 7, "expected 7 write nodes, got %d" % len(outs))

    # A read-only tag must never acquire a writer. These three were enabled
    # for DAQ on 2026-10-15 and the FUXA suite asserted the same thing.
    for tag in ("targetCount", "sortingDone", "totalCount", "greenCount",
                "ratePerMin", "machineStatus"):
        ok(tag not in written, "%s became writable" % tag)

    # ---- every button pulses, and pulses its own tag ---------------------
    buttons = by_type.get("ui_button", [])
    ok(len(buttons) == len(gen.BUTTONS),
       "%d buttons, expected %d" % (len(buttons), len(gen.BUTTONS)))
    for btn in buttons:
        tag = btn["topic"]
        ok(len(btn["wires"][0]) == 1, "%s does not feed exactly one node" % tag)
        trg = by_id[btn["wires"][0][0]]
        ok(trg["type"] == "trigger", "%s does not feed a trigger" % tag)
        ok(trg["op1"] == "true" and trg["op2"] == "false",
           "%s trigger does not go true then false" % tag)
        ok(trg["units"] == "ms" and trg["duration"] == str(gen.PULSE_MS),
           "%s pulse is %s%s, expected %sms"
           % (tag, trg["duration"], trg["units"], gen.PULSE_MS))
        sink = by_id[trg["wires"][0][0]]
        ok(sink["type"] == "s7 out" and sink["variable"] == tag,
           "%s pulse does not reach its own tag" % tag)

    # ---- the poll feeds the three readers --------------------------------
    polls = by_type.get("s7 in", [])
    ok(len(polls) == 1, "expected one s7 in, got %d" % len(polls))
    poll = polls[0]
    ok(poll["mode"] == "all", "poll mode is %s, not all" % poll["mode"])
    ok(poll["diff"] is False,
       "poll has diff on. Change detection is done per tag in the DAQ "
       "function; nodes7's own diff is block-shaped, which is the bug that "
       "made materialEmpty 94%% waste under FUXA.")
    fed = [by_id[t]["name"] for t in poll["wires"][0]]
    for want in ("decode -> widgets", "DAQ", "alarm engine"):
        ok(want in fed, "the poll does not feed %r" % want)

    # ---- widgets ---------------------------------------------------------
    fns = {n["name"]: n for n in by_type.get("function", [])}
    live = fns["decode -> widgets"]
    ok(live["outputs"] == len(gen.LIVE),
       "fn live has %d outputs for %d widgets"
       % (live["outputs"], len(gen.LIVE)))
    ok(len(live["wires"]) == len(gen.LIVE), "fn live wire count is wrong")
    for i, (key, kind, group, label, _w, _h, _x) in enumerate(gen.LIVE):
        ok(len(live["wires"][i]) == 1,
           "live output %d (%s) is not wired to one widget" % (i, key))
        w = by_id[live["wires"][i][0]]
        ok(w["name"] == key or w.get("title") == label,
           "live output %d goes to %s, expected %s"
           % (i, w.get("name"), key))

    kpi = fns["availability / run time"]
    ok(kpi["outputs"] == len(gen.KPI),
       "fn kpi has %d outputs for %d widgets"
       % (kpi["outputs"], len(gen.KPI)))
    for i, (key, _k, _g, _l, _w, _h, _x) in enumerate(gen.KPI):
        w = by_id[kpi["wires"][i][0]]
        ok(w["name"] == key, "kpi output %d goes to %s, expected %s"
           % (i, w.get("name"), key))

    groups = {n["id"]: n for n in by_type.get("ui_group", [])}
    tabs = {n["id"]: n for n in by_type.get("ui_tab", [])}
    ok(len(tabs) == len(gen.TABS), "tab count")
    ok(len(groups) == len(gen.GROUPS), "group count")
    for g in groups.values():
        ok(g["tab"] in tabs, "group %s is on no tab" % g["name"])
    for kind in ("ui_text", "ui_gauge", "ui_led", "ui_chart", "ui_template"):
        for w in by_type.get(kind, []):
            ok(w["group"] in groups,
               "%s %s is in no group" % (kind, w.get("name")))

    # ---- what gets recorded ----------------------------------------------
    daq = fns["DAQ"]
    body = daq["func"]
    for tag in src.DAQ_ONCHANGE:
        ok('"%s"' % tag in body, "%s is not logged on change" % tag)
    for tag, period in src.DAQ_SAMPLED.items():
        ok('"%s": %d' % (tag, period) in body,
           "%s is not sampled every %ds" % (tag, period))
    ok("oeeOverall" not in body,
       "oeeOverall is back in the recorded set. It was dropped on "
       "2026-10-15 because its Performance factor rests on "
       "IDEAL_CYCLE_SECONDS, which nobody has measured.")
    ok(len(src.DAQ_ONCHANGE) == 12,
       "%d on-change tags, expected 12" % len(src.DAQ_ONCHANGE))
    ok(set(src.DAQ_SAMPLED) == {"ratePerMin", "uptimePct", "totalTimeMin",
                                "runTimeMin"},
       "sampled set changed: %s" % sorted(src.DAQ_SAMPLED))
    ok("insert into samples(ts,tag,device,value,raw)" in body,
       "the DAQ writer does not write the mirror's own schema, so the "
       "existing Grafana dashboard would stop reading it")
    ok("replace(/'/g" in body, "the DAQ writer does not escape its values")

    # Fixture rows must be labelled. A run against fake_plc.js writes
    # simulated production into the same table as the plant's own history.
    dev_plc, dev_calc = gen.device_names(ep["address"])
    ok('"%s"' % dev_plc in body,
       "the DAQ writer does not record the device name %r this endpoint "
       "implies" % dev_plc)
    if ep["address"] in ("127.0.0.1", "localhost", "::1", "[::1]"):
        ok(dev_plc == "fixture",
           "this flow points at loopback but records rows as plant data")
    else:
        ok(dev_plc == "d_s71500",
           "a non-loopback endpoint should record the device id")

    # Two earlier shapes of this failed quietly: a flat array out of a
    # one-output function (only `samples` created), and one message per
    # statement into a msg.topic node (the index for `alarms` reached the
    # database before the table). One message, batch mode, db.exec.
    schema = fns["create tables"]
    ok(schema["outputs"] == 1, "the schema node should have one output")
    ok("join(';')" in schema["func"],
       "the schema function does not send its statements as one batch, so "
       "their order is not guaranteed")
    for table in ("samples", "alarms", "build"):
        ok("create table if not exists %s " % table in schema["func"],
           "the schema does not create %s" % table)
    schema_sink = by_id[schema["wires"][0][0]]
    ok(schema_sink["sqlquery"] == "batch",
       "the schema statements go to a node in %s mode, which runs one "
       "statement per message with no ordering between them"
       % schema_sink["sqlquery"])

    sqlites = by_type.get("sqlite", [])
    ok(len(sqlites) == 4, "%d sqlite nodes, expected 4" % len(sqlites))
    for s in sqlites:
        ok(s["sqlquery"] in ("msg.topic", "batch"),
           "sqlite node %s does not take its SQL from the message" % s["name"])
        ok(s["mydb"] in by_id, "sqlite node %s has no database" % s["name"])
    dbs = by_type.get("sqlitedb", [])
    ok(len(dbs) == 1, "expected one database config node")
    ok(dbs[0]["db"] == gen.DB_REL, "database path is %s" % dbs[0]["db"])

    # ---- the KPI maths ---------------------------------------------------
    kbody = kpi["func"]
    code = "\n".join(ln for ln in kbody.splitlines()
                     if not ln.lstrip().startswith("//"))
    ok("runMinute" not in code,
       "availability is computed from the PLC's runMinute. That tag was "
       "observed falling mid-session (14 -> 1 -> 9 -> 1); the run bit is "
       "sampled instead.")
    ok("flow.get('elapsedMin')" in kbody, "elapsed time is not accumulated")
    ok("flow.get('runAccumMin')" in kbody, "run time is not accumulated")
    ok("IDEAL" not in kbody and "idealCycle" not in kbody,
       "the KPI tick computes something from an ideal cycle time. There is "
       "no measured value for it; that is why there is no OEE here.")
    ok("Math.min(100" in kbody, "availability is not clamped")

    # ---- alarms ----------------------------------------------------------
    al = fns["alarm engine"]
    for tag, klass, name, text, group, _col in src.ALARM_DEFS:
        ok('"tag": "%s"' % tag in al["func"], "no alarm on %s" % tag)
        ok('"name": "%s"' % name in al["func"], "alarm %s lost its name" % name)
    ok(al["func"].count('"klass"') == len(src.ALARM_DEFS),
       "alarm count differs from ALARM_DEFS")
    ok(al["outputs"] == 2, "the alarm engine should feed the list and the log")

    # ---- the link indicator does not lie ---------------------------------
    link = fns["link state"]
    ok("enableDevice" not in link["func"] and "reconnect(" not in link["func"],
       "something in the link path tries to recover the device. FUXA's "
       "watchdog did and froze the indicator on LIVE while the line ran "
       "unwatched.")
    ok("'LOST'" in link["func"], "the link indicator cannot report LOST")
    sts = by_type.get("status", [])
    ok(len(sts) == 1 and sts[0]["scope"] == [poll["id"]],
       "the status node does not watch the poll node")

    # ---- the artefact is reproducible ------------------------------------
    with tempfile.TemporaryDirectory() as td:
        dest = os.path.join(td, "again.json")
        r = subprocess.run([sys.executable, GEN, ep["address"], dest],
                           capture_output=True, text=True)
        ok(r.returncode == 0, "regeneration failed: %s" % r.stderr.strip())
        if r.returncode == 0:
            a = open(path, encoding="utf-8").read()
            b = open(dest, encoding="utf-8").read()
            ok(a == b, "a second generation differs from the committed "
                       "artefact -- flows.json has been hand-edited, or the "
                       "generator is not deterministic")

    print("%d assertions, %d failures" % (PASS + len(FAIL), len(FAIL)))
    for f in FAIL:
        print("  FAIL  %s" % f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
