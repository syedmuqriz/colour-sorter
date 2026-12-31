#!/usr/bin/env python3
"""Generator-side checks for the Data Log feature.

    python test_daq_config.py

Exits non-zero on the first failure, so it can gate a build alongside
check_layout.py.

These are the checks a screenshot cannot make. The logged set is eleven tags
out of seventy-seven, and the difference between a tag that is logged and one
that is not is two fields buried in half a megabyte of generated JSON. Nobody
is going to read that diff accurately twice.
"""

import json
import os
import re
import subprocess
import sys
import tempfile

import check_layout
import generate_fuxa_project as g

PLC_IP = "192.168.0.30"

failures = []


def check(name, condition, detail=""):
    if condition:
        print("  ok    %s" % name)
    else:
        print("  FAIL  %s%s" % (name, (" -- " + detail) if detail else ""))
        failures.append(name)


def tags_of(project):
    out = {}
    for device in project["devices"].values():
        for tag in device["tags"].values():
            out[tag["name"]] = tag
    return out


def main():
    project = g.build_project(PLC_IP)
    tags = tags_of(project)

    print("DAQ configuration")

    # Twelve on change since the 2026-10-15 DAQ audit. targetCount,
    # sortingDone and resetStats were added so a recorded count can be read
    # against its goal, a batch completion comes from the PLC's own signal,
    # and a counter reset is visible instead of showing up as an unexplained
    # decrease.
    expected_onchange = {
        "greenCount", "blueCount", "metalCount", "totalCount",
        "totalFaultCount", "machineStatus", "anyFault", "materialEmpty",
        "eStopActive", "targetCount", "sortingDone", "resetStats",
    }
    # oeeOverall is deliberately absent: its Performance factor rests on
    # IDEAL_CYCLE_SECONDS, which the generator declares an assumption, so it
    # is shown live and not written to permanent history.
    # ratePerMin is the PLC's own rate and the coverage heartbeat. The
    # other three are the performance board's figures, logged from
    # 2026-10-16 so the Grafana analytics layer has a history to read --
    # before that, three of the four KPIs existed only as live values.
    expected_sampled = {"ratePerMin": 60, "uptimePct": 60,
                        "totalTimeMin": 60, "runTimeMin": 60}

    onchange = {n for n, t in tags.items()
                if t["daq"]["enabled"] and t["daq"]["changed"]}
    sampled = {n: t["daq"]["interval"] for n, t in tags.items()
               if t["daq"]["enabled"] and not t["daq"]["changed"]}
    disabled = {n for n, t in tags.items() if not t["daq"]["enabled"]}

    check("exactly the twelve specified tags log on change",
          onchange == expected_onchange,
          "unexpected %s, missing %s" % (sorted(onchange - expected_onchange),
                                         sorted(expected_onchange - onchange)))
    check("on-change tags carry interval 0, so they do not also heartbeat",
          all(tags[n]["daq"]["interval"] == 0 for n in onchange),
          "non-zero: %s" % sorted(n for n in onchange
                                  if tags[n]["daq"]["interval"]))
    check("the four sampled tags are sampled at 60 s and nothing else is",
          sampled == expected_sampled, repr(sampled))
    check("the three KPI histories are FUXA's own tags, not PLC addresses",
          all(n not in g.TAGS and n in g.INTERNAL
              for n in ("uptimePct", "totalTimeMin", "runTimeMin")),
          "logging these must not have invented a DB1 address")
    check("oeeOverall is NOT recorded to history",
          "oeeOverall" not in onchange and "oeeOverall" not in sampled,
          "its definition depends on IDEAL_CYCLE_SECONDS, an assumption")
    check("oeeOverall still exists as a live tag",
          "oeeOverall" in tags,
          "dropping it from DAQ must not remove it from the screen")
    # The logged count is derived from the expected sets rather than written
    # down. A hard-coded number has already failed here for the wrong reason
    # once, the day the lane-percentage and held-over-rate tags were added.
    n_logged = len(expected_onchange) + len(expected_sampled)
    check("every tag outside the logged set has DAQ disabled",
          len(disabled) == len(tags) - n_logged,
          "%d disabled, %d total, %d logged, %d expected"
          % (len(disabled), len(tags), len(tags) - len(disabled), n_logged))
    # The three tags added by the audit are read-only here. resetStats is in
    # WRITABLE because CLEAR TOTALS pulses it; logging it must not add a
    # second writer, and targetCount and sortingDone must not become
    # writable at all.
    check("logging targetCount and sortingDone did not make them writable",
          "targetCount" not in g.WRITABLE and "sortingDone" not in g.WRITABLE)
    check("resetStats has exactly one writer, the CLEAR TOTALS button",
          sum(1 for it in project["hmi"]["views"][0]["items"].values()
              if it["property"].get("events") and
              any(e.get("actparam") == "t_resetStats" or
                  e.get("variableId") == "t_resetStats"
                  for e in it["property"]["events"])) <= 1)
    check("every tag carries a daq block",
          all("daq" in t for t in tags.values()))
    check("no logged tag is both on-change and sampled",
          not (onchange & set(sampled)))
    check("the heartbeat tag is sampled and comes from the PLC",
          g.DAQ_HEARTBEAT in sampled and g.DAQ_HEARTBEAT in g.TAGS)

    print("Data Log view")
    views = {v["name"]: v for v in project["hmi"]["views"]}
    check("a Data Log view exists", "Data Log" in views)
    check("it is reachable from the slide-over menu",
          any(i["view"] == g.LOG_ID
              for i in project["hmi"]["layout"]["navigation"]["items"]))
    check("every other view links to it",
          all(any(it["property"]["events"] and
                  it["property"]["events"][0].get("actparam") == g.LOG_ID
                  for it in v["items"].values())
              for name, v in views.items() if name != "Data Log"),
          "a view with no route to the log is a dead end")
    check("the three pre-existing views survived",
          {"Root", "Mimic", "Alarm History"} <= set(views))
    check("the Data Log view mounts the widget",
          "/_widgets/data_log.html" in views["Data Log"]["svgcontent"])

    print("widget manifest")
    manifest = g.daq_manifest()
    check("the manifest lists exactly the logged tags",
          {m["name"] for m in manifest} == expected_onchange |
          set(expected_sampled))
    check("every manifest entry carries a filter group",
          all(m["group"] in g.DAQ_GROUPS for m in manifest),
          "ungrouped: %s" % sorted(m["name"] for m in manifest
                                   if m["group"] not in g.DAQ_GROUPS))
    check("all four filter groups are populated",
          {m["group"] for m in manifest} == set(g.DAQ_GROUPS),
          "empty: %s" % sorted(set(g.DAQ_GROUPS) -
                               {m["group"] for m in manifest}))

    print("event derivation manifest")
    ev = g.daq_event_manifest()
    check("the four groups are declared in order",
          [x["key"] for x in ev["groups"]] == list(g.DAQ_GROUPS))
    check("three lane counters carry a product and a lane",
          len(ev["production"]) == 3 and
          all(p["product"] and p["lane"] in (1, 2, 3)
              for p in ev["production"]))
    check("every production counter is actually logged",
          all(p["logged"] for p in ev["production"]),
          "an unlogged counter cannot derive an event")
    check("lanes are distinct",
          len({p["lane"] for p in ev["production"]}) == 3)
    check("totalCount is a role, never a production event source",
          ev["roleNames"]["total"] == "totalCount" and
          "totalCount" not in {p["name"] for p in ev["production"]},
          "deriving from the total as well would double every part")
    check("the target and done roles resolve now that both are logged",
          ev["roles"]["target"] == "t_targetCount" and
          ev["roles"]["done"] == "t_sortingDone")
    check("the reset role resolves",
          ev["roles"]["reset"] == "t_resetStats")
    check("every resolved role points at a tag the project uses",
          all(v in {t["id"] for t in tags.values()}
              for v in ev["roles"].values() if v))
    check("the poll period is stated, so a multi-step delta can be explained",
          ev["pollMs"] > 0)
    check("every manifest entry carries id, category and mode",
          all(m["id"] and m["mode"] and
              (m["category"] or m["name"] not in g.DAQ_CATEGORY)
              for m in manifest))
    check("exactly one tag is marked as the coverage heartbeat",
          sum(1 for m in manifest if m["heartbeat"]) == 1)
    check("tag ids match the ids the project actually uses",
          all(m["id"] in {t["id"] for t in tags.values()} for m in manifest))

    installed = os.path.join(g.WIDGET_DIR, "data_log.html")
    if os.path.isfile(installed):
        with open(installed, encoding="utf-8") as fh:
            body = fh.read()
        check("the installed widget has both placeholders substituted",
              "__DAQ_TAGS__" not in body and "__DAQ_EVENTS__" not in body and
              '"heartbeat"' in body and '"roleNames"' in body)
    else:
        check("the installed widget exists", False,
              "run the generator first: %s" % installed)

    print("design tokens")
    css_path = os.path.join(g.WIDGET_DIR, "tokens.css")
    check("the shared stylesheet is installed", os.path.isfile(css_path))
    css = ""
    if os.path.isfile(css_path):
        with open(css_path, encoding="utf-8") as fh:
            css = fh.read()
        check("every token is declared in it",
              all(("--%s:" % name) in css for name in g.TOKENS))

    # Every text/ground pair the pages use, at the 4.5:1 this project holds
    # its SVG views to. The pages were outside that discipline until now:
    # the alarm record painted ACTIVE in the saturated fill red, which
    # measures 3.74:1 on the table ground.
    bad_pairs = [(fg, bg, check_layout.contrast(g.token_value(fg),
                                                g.token_value(bg)))
                 for fg, bg in g.WIDGET_CONTRAST_PAIRS
                 if check_layout.contrast(g.token_value(fg),
                                          g.token_value(bg)) < 4.5]
    check("every widget colour pair clears 4.5:1", not bad_pairs,
          "; ".join("%s on %s = %.2f:1" % b for b in bad_pairs))

    check("the type scale has a real hierarchy",
          float(g.token_value("fs-body")[:-2]) /
          float(g.token_value("fs-label")[:-2]) >= 1.25 and
          float(g.token_value("fs-head")[:-2]) /
          float(g.token_value("fs-body")[:-2]) >= 1.25)
    check("nothing in the pages is below the 12.8 px floor the views keep",
          all(float(g.token_value(t)[:-2]) >= 12.8
              for t in ("fs-label", "fs-body", "fs-head")))

    # A page that reintroduces its own palette reintroduces the drift the
    # tokens were created to kill, so raw hex outside a comment fails here.
    for name, _ in g.WIDGETS:
        with open(name, encoding="utf-8") as fh:
            body = fh.read()
        stripped = re.sub(r"<!--.*?-->", "", body, flags=re.S)
        stray = re.findall(r"[^&]#[0-9a-fA-F]{3,8}\b", stripped)
        check("%s uses tokens, not raw colours" % name, not stray,
              ", ".join(stray[:4]))
        check("%s links the shared stylesheet" % name,
              'href="tokens.css"' in body)

    print("shared status band")
    band_views = {v["id"]: v for v in project["hmi"]["views"]}
    for vid, view in band_views.items():
        svg = view["svgcontent"]
        scale = 1.0 if 'transform="scale(' in svg else g.SCALE
        # Every view carries the same fields, in the same order, at the same
        # rendered geometry. Before this existed, History and Data Log told a
        # reader neither the machine state nor the mode nor the target.
        for field in ("LINK", "STATE", "MODE", "TARGET"):
            check("%s carries %s in the band" % (view["name"], field),
                  ">%s<" % field in svg)
        nav_x = g.BAND_FIELDS["nav"] * scale
        check("%s puts the navigation at the shared x" % view["name"],
              ('x="%g"' % nav_x) in svg or ('x="%d"' % nav_x) in svg)
    check("every view offers all five destinations",
          all(sum(1 for it in v["items"].values()
                  for e in it["property"]["events"]
                  if e.get("action") == "onpage") == 4
              for v in band_views.values()),
          "each view links to the other four and not to itself")

    print("production performance view")
    perf = views.get("Performance")
    check("a Performance view exists", perf is not None)
    if perf:
        # Four figures, each bound to the tag the view says it is bound to.
        # The point of naming them here is that a card can be relabelled
        # without its binding following, and the label is what an operator
        # reads.
        bound = {it["property"]["variableId"] for it in perf["items"].values()}
        for tag in ("t_totalTimeMin", "t_uptimePct", "t_ratePerMin",
                    "t_runTimeMin"):
            check("the board binds %s" % tag, tag in bound)
        check("it is reachable from the slide-over menu",
              any(i["view"] == g.PERF_ID
                  for i in project["hmi"]["layout"]["navigation"]["items"]))
        check("every other view links to it",
              all(any(e.get("actparam") == g.PERF_ID
                      for it in v["items"].values()
                      for e in it["property"]["events"])
                  for name, v in views.items() if name != "Performance"))
        # The brief for this view was four parameters. OEE, Performance and
        # Quality are on Root and depend on IDEAL_CYCLE_SECONDS; letting one
        # of them onto this board would put an assumption beside three
        # measurements.
        for tag in ("t_oeeOverall", "t_oeePerformance", "t_oeeQuality",
                    "t_goodPct", "t_targetPct"):
            check("the board stays out of %s" % tag, tag not in bound)
        check("it is a native view, not an embedded page",
              "foreignObject" not in perf["svgcontent"] and
              "iframe" not in perf["svgcontent"])
        check("the two minute figures are rounded for display",
              "t_totalTimeMin', Math.round(elapsed * 10) / 10"
              in project["scripts"][0]["code"] and
              "t_runTimeMin', Math.round(runAcc * 10) / 10"
              in project["scripts"][0]["code"],
              "a raw accumulator prints 27.333333333333332 on the screen")
        check("the two display mirrors are internal tags, not invented PLC "
              "addresses",
              all(name not in g.TAGS
                  for name in ("totalTimeMin", "runTimeMin")) and
              all(name in g.INTERNAL
                  for name in ("totalTimeMin", "runTimeMin")))

    print("one scale for one quantity")
    # The lane bars and the TARGET PROGRESS tile both have to be driven from
    # the live target. They were not: the tile used targetCount*3 while the
    # bars were hard-scaled to 50 parts.
    all_tags = {t["name"] for d in project["devices"].values()
                for t in d["tags"].values()}
    if g.OEE_SOURCE == "fuxa" and not g.pct_ready():
        for name in ("greenPct", "bluePct", "metalPct"):
            check("%s exists for the lane bars to scale against" % name,
                  name in all_tags)
        script = project["scripts"][0]["code"]
        check("the script computes the lane percentages from targetCount",
              "lanePct" in script and "t_targetCount" in script)
        check("the script publishes a held-over-rate flag",
              "t_rateStale" in script)
        check("the script has no duplicated statements",
              script.count("$setTag('t_targetPct'") == 1 and
              script.count("$setTag('t_uptimePct'") == 1)

    print("determinism")
    outs = []
    for _ in range(2):
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        subprocess.check_call(
            [sys.executable, "generate_fuxa_project.py", PLC_IP, path],
            stdout=subprocess.DEVNULL)
        with open(path, "rb") as fh:
            outs.append(fh.read())
        os.unlink(path)
    check("two runs produce byte-identical JSON", outs[0] == outs[1])
    check("the generated JSON parses", json.loads(outs[0].decode("utf-8")))

    print()
    if failures:
        print("%d FAILURE(S): %s" % (len(failures), ", ".join(failures)))
        return 1
    print("All generator checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
