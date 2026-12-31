#!/usr/bin/env python3
"""Build the Grafana dashboard JSON for the colour sorter.

    python make_dashboard.py

Writes `dashboards/colour-sorter-production-analytics.json`, which Grafana
provisions from disk. The JSON is a build artefact like `TIA_PRO1_FUXA.json`
is for FUXA: committed, but never hand-edited -- `allowUiUpdates` is false in
the provisioning file, so a change made in the browser is overwritten within
thirty seconds. Change it here.

Every query runs against the collector's own store, whose only table of
interest is:

    samples(ts INTEGER ms, tag TEXT, device TEXT, value REAL, raw TEXT)

That used to be the mirror `daq_mirror.py` flattened out of FUXA's DAQ
files. Node-RED replaced FUXA as the SCADA on 2026-10-16 and writes this
schema directly, so the adapter is retired and the queries below did not
change by a character. The FUXA history was copied into the same table once,
by `../nodered/seed_from_fuxa.py`.

WHAT THIS DASHBOARD IS NOT. It is not an OEE board. OEE needs Availability,
Performance and Quality, and this system has one of the three: Performance
would rest on IDEAL_CYCLE_SECONDS, which nobody has measured, and Quality
would rest on a reject count the line cannot actually produce -- a part that
slips past a rod is counted in the wrong lane, not as a reject. Availability
here is run time over elapsed time since the collector started, which is
not a planned shift either. The panels say so on their faces.
"""

import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "dashboards",
                   "colour-sorter-production-analytics.json")

DS = {"type": "frser-sqlite-datasource", "uid": "daq_mirror"}

# How old the newest sample of a KPI may be before the panel reports no data
# instead of a number. The three FUXA figures and the PLC rate are all
# sampled every 60 s, so five minutes is five missed samples: by then the
# collector, the link or Node-RED itself is gone and the last value is a
# fossil.
STALE_MS = 300000

# Mapping verified against the generator's status band, which draws exactly
# these words from exactly these values.
STATE_SQL = ("CASE CAST(value AS INT) WHEN 0 THEN 'IDLE' WHEN 1 THEN "
             "'RUNNING' WHEN 2 THEN 'FAULT' WHEN 3 THEN 'E-STOP' "
             "ELSE 'UNKNOWN' END")


def target(sql, ref="A", time_cols=None, fmt="table", qtype=None):
    """One query.

    queryType "time series" asks the plugin to fold a long result into wide
    series, which it can only do for ONE value column of a numeric type. A
    query returning several value columns, or a text column for a state
    timeline, has to stay "table" -- Grafana's panels read a wide table
    frame perfectly well as long as the time column is declared. Getting
    this wrong fails at the datasource with "can not convert to wide series"
    and the panel shows an error, not a wrong number.
    """
    if qtype is None:
        qtype = "time series" if time_cols else "table"
    return {
        "refId": ref,
        "datasource": DS,
        "queryText": sql,
        "rawQueryText": sql,
        "queryType": qtype,
        "timeColumns": time_cols or [],
        "format": fmt,
    }


def panel(pid, title, ptype, x, y, w, h, targets, unit=None, decimals=None,
          desc="", thresholds=None, extra_fc=None, options=None,
          overrides=None, no_value="No data"):
    custom = {}
    if ptype == "timeseries":
        custom = {"drawStyle": "line", "lineWidth": 2, "fillOpacity": 8,
                  "showPoints": "never", "spanNulls": False,
                  "pointSize": 5, "lineInterpolation": "linear",
                  "axisLabel": "", "scaleDistribution": {"type": "linear"}}
    fc_defaults = {
        "custom": custom,
        "mappings": [],
        "noValue": no_value,
        "thresholds": thresholds or {"mode": "absolute",
                                     "steps": [{"color": "text",
                                                "value": None}]},
    }
    if unit:
        fc_defaults["unit"] = unit
    if decimals is not None:
        fc_defaults["decimals"] = decimals
    if extra_fc:
        fc_defaults.update(extra_fc)
    p = {
        "id": pid,
        "type": ptype,
        "title": title,
        "description": desc,
        "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": targets,
        "fieldConfig": {"defaults": fc_defaults,
                        "overrides": overrides or []},
    }
    if options:
        p["options"] = options
    return p


def row(pid, title, y):
    return {"id": pid, "type": "row", "title": title, "collapsed": False,
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}


STAT_OPTS = {
    "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
    "orientation": "auto", "textMode": "auto", "colorMode": "value",
    "graphMode": "none", "justifyMode": "auto",
}


def kpi_sql(tag, label):
    """Last value at or before the window end, or nothing if it is stale.

    A stale number on a control-room board is worse than a blank one: it
    looks live. If the newest sample of this tag is more than STALE_MS older
    than the end of the window, the query returns NULL and the panel reads
    its noValue text instead of a figure nobody should act on.
    """
    return (
        "SELECT CASE WHEN ($__to - ts) <= %d THEN value END AS \"%s\"\n"
        "FROM samples WHERE tag = '%s' AND ts <= $__to\n"
        "ORDER BY ts DESC LIMIT 1" % (STALE_MS, label, tag)
    )


def series_sql(tag, label):
    return ("SELECT ts / 1000.0 AS time, value AS \"%s\"\n"
            "FROM samples WHERE tag = '%s' AND ts BETWEEN $__from AND $__to\n"
            "ORDER BY ts" % (label, tag))


# -- the batch window ------------------------------------------------------
#
# A batch starts at the last counter clear, which is visible in the record as
# a DECREASE in totalCount. Nothing in DB1 publishes a batch id or a start
# time, so this is derived, and it is derived the same way in every panel
# that needs it.
BATCH_START = """
  resets AS (
    SELECT ts, value - LAG(value) OVER (ORDER BY ts) AS dv
    FROM samples WHERE tag = 'totalCount' AND ts <= $__to),
  batch AS (
    SELECT COALESCE(MAX(ts), 0) AS ts FROM resets WHERE dv < 0)
"""

LAST_OF = """
  last_of AS (
    SELECT s.tag, s.value, s.ts FROM samples s
    WHERE s.tag IN ('greenCount','blueCount','metalCount','totalCount',
                    'targetCount','runTimeMin','totalTimeMin')
      AND s.ts = (SELECT MAX(x.ts) FROM samples x
                  WHERE x.tag = s.tag AND x.ts <= $__to))
"""


def build():
    panels = []
    pid = [100]

    def nxt():
        pid[0] += 1
        return pid[0]

    # ---- row 1: the four KPIs, plus two panels about the data itself -----
    panels.append(row(nxt(), "PRODUCTION KPI", 0))
    y = 1
    panels.append(panel(
        nxt(), "TOTAL TIME", "stat", 0, y, 4, 5,
        [target(kpi_sql("totalTimeMin", "Total time"))],
        unit="m", decimals=1,
        desc="FUXA's elapsed-time accumulator (t_totalTimeMin), sampled every "
             "60 s. It starts at zero when FUXA starts and is NOT a planned "
             "shift. Blank means no sample inside the last 5 minutes.",
        options=STAT_OPTS))
    panels.append(panel(
        nxt(), "AVAILABILITY", "gauge", 4, y, 5, 5,
        [target(kpi_sql("uptimePct", "Availability"))],
        unit="percent", decimals=1,
        desc="t_uptimePct: run time over elapsed time since FUXA started. "
             "Not availability against a planned shift, and not an OEE "
             "factor on its own.",
        thresholds={"mode": "absolute",
                    "steps": [{"color": "red", "value": None},
                              {"color": "orange", "value": 50},
                              {"color": "green", "value": 80}]},
        extra_fc={"min": 0, "max": 100},
        options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "",
                                   "values": False},
                 "showThresholdLabels": False,
                 "showThresholdMarkers": True}))
    panels.append(panel(
        nxt(), "ACTUAL PRODUCTION RATE", "stat", 9, y, 5, 5,
        [target(kpi_sql("ratePerMin", "Rate"))],
        unit="suffix: parts/min", decimals=1,
        desc="t_ratePerMin, the PLC's own figure from DB1.DBD82. KNOWN BAD: "
             "it read 0 through a 30 parts/min batch on 2026-10-15 and then "
             "held 34 for five hours after the line stopped. Compare it with "
             "the measured estimate in the trend below before believing it.",
        no_value="NO RECENT SAMPLE",
        options=STAT_OPTS))
    panels.append(panel(
        nxt(), "MACHINE RUN TIME", "stat", 14, y, 4, 5,
        [target(kpi_sql("runTimeMin", "Run time"))],
        unit="m", decimals=1,
        desc="t_runTimeMin: FUXA's accumulation of the PLC run bit, sampled "
             "every tick. Resets with FUXA, like total time.",
        options=STAT_OPTS))
    panels.append(panel(
        nxt(), "NEWEST SAMPLE", "stat", 18, y, 3, 5,
        [target("SELECT MAX(0, strftime('%s','now') * 1000 - MAX(ts))"
                " / 1000.0 AS \"Age\" FROM samples")],
        unit="s", decimals=0,
        desc="Seconds since the newest row in the mirror, whatever tag it "
             "came from. If this climbs, FUXA has stopped collecting or the "
             "PLC link is down -- the KPIs above go blank shortly after.",
        thresholds={"mode": "absolute",
                    "steps": [{"color": "green", "value": None},
                              {"color": "orange", "value": 120},
                              {"color": "red", "value": 600}]},
        options=STAT_OPTS))
    panels.append(panel(
        nxt(), "COLLECTOR AGE", "stat", 21, y, 3, 5,
        [target("SELECT MAX(0, strftime('%s','now') * 1000 - MAX(built_at))"
                " / 1000.0 AS \"Age\" FROM build")],
        unit="s", decimals=0,
        desc="Seconds since Node-RED last wrote its heartbeat row, every "
             "60 s. A dead collector looks exactly like an idle machine on "
             "every other panel, so it reports its own liveness here. Under "
             "FUXA this measured the mirror adapter instead -- same "
             "question, one hop shorter.",
        thresholds={"mode": "absolute",
                    "steps": [{"color": "green", "value": None},
                              {"color": "orange", "value": 90},
                              {"color": "red", "value": 300}]},
        options=STAT_OPTS))

    # ---- row 2: trends ---------------------------------------------------
    y = 6
    panels.append(row(nxt(), "PRODUCTION TRENDS", y))
    y += 1
    panels.append(panel(
        nxt(), "Availability trend", "timeseries", 0, y, 8, 8,
        [target(series_sql("uptimePct", "Availability %"), "A", ["time"])],
        unit="percent", decimals=1,
        desc="Recorded every 60 s since 2026-10-16, when these three FUXA "
             "figures were first logged -- there is no availability history "
             "before that date because nothing recorded one. Gaps are gaps: "
             "nulls are not connected.",
        extra_fc={"min": 0, "max": 100},
        options={"legend": {"displayMode": "list", "placement": "bottom",
                            "showLegend": True},
                 "tooltip": {"mode": "multi", "sort": "none"}}))
    panels.append(panel(
        nxt(), "Actual production rate: PLC figure vs measured", "timeseries",
        8, y, 9, 8,
        [target(series_sql("ratePerMin", "PLC ratePerMin (DB1.DBD82)"),
                "A", ["time"]),
         target(
            "WITH d AS (\n"
            "  SELECT ts, value - LAG(value) OVER (ORDER BY ts) AS dv\n"
            "  FROM samples WHERE tag = 'totalCount'\n"
            "    AND ts BETWEEN $__from AND $__to)\n"
            "SELECT CAST(ts / 60000 AS INT) * 60 AS time,\n"
            "       SUM(CASE WHEN dv > 0 THEN dv END)\n"
            "         AS \"Measured from totalCount (estimate)\"\n"
            "FROM d GROUP BY CAST(ts / 60000 AS INT) ORDER BY time",
            "B", ["time"])],
        unit="suffix: parts/min", decimals=1,
        desc="Two rates, deliberately side by side. The PLC's own figure is "
             "the first series. The second is counted from totalCount -- the "
             "positive steps inside each minute -- and is an ESTIMATE: the "
             "store is polled at 500 ms and two parts in one poll arrive as "
             "one step of +2, so a minute with no recorded rows produces no "
             "point rather than a zero. Where the two disagree, the PLC "
             "figure is the one that has been wrong before.",
        options={"legend": {"displayMode": "table", "placement": "bottom",
                            "showLegend": True, "calcs": ["lastNotNull",
                                                          "max", "mean"]},
                 "tooltip": {"mode": "multi", "sort": "none"}}))
    panels.append(panel(
        nxt(), "Run time vs total time", "timeseries", 17, y, 7, 8,
        [target(
            "WITH t AS (SELECT CAST(ts / 60000 AS INT) m, MAX(value) v\n"
            "           FROM samples WHERE tag = 'totalTimeMin'\n"
            "             AND ts BETWEEN $__from AND $__to GROUP BY 1),\n"
            "     r AS (SELECT CAST(ts / 60000 AS INT) m, MAX(value) v\n"
            "           FROM samples WHERE tag = 'runTimeMin'\n"
            "             AND ts BETWEEN $__from AND $__to GROUP BY 1)\n"
            "SELECT t.m * 60 AS time,\n"
            "       t.v AS \"Total time (min)\",\n"
            "       r.v AS \"Run time (min)\",\n"
            "       (t.v - r.v) AS \"Not running (min)\"\n"
            "FROM t JOIN r ON r.m = t.m ORDER BY time", "A", ["time"],
            qtype="table")],
        unit="m", decimals=1,
        desc="Elapsed time since FUXA started against the run bit's own "
             "accumulation, and the difference between them. The difference "
             "is time the machine was NOT RUNNING. It is not fault downtime "
             "and it is not unplanned downtime -- nothing in this record "
             "says why the line was stopped. Both series reset to zero when "
             "FUXA restarts, which shows as a vertical drop.",
        options={"legend": {"displayMode": "table", "placement": "bottom",
                            "showLegend": True, "calcs": ["lastNotNull"]},
                 "tooltip": {"mode": "multi", "sort": "none"}}))

    # ---- row 3: production and machine ----------------------------------
    y = 15
    panels.append(row(nxt(), "PRODUCTION AND MACHINE ANALYSIS", y))
    y += 1
    panels.append(panel(
        nxt(), "Production count by lane", "timeseries", 0, y, 8, 8,
        [target(series_sql("greenCount", "LANE 1 GREEN"), "A", ["time"]),
         target(series_sql("blueCount", "LANE 2 BLUE"), "B", ["time"]),
         target(series_sql("metalCount", "LANE 3 METAL"), "C", ["time"])],
        unit="short", decimals=0,
        desc="The three lane counters as recorded, on change. A drop to zero "
             "is a counter clear, not negative production. LANE 3 METAL "
             "means 'was not diverted' -- that lane has no pusher, so a "
             "vision misread lands there and nothing in the record separates "
             "the two.",
        overrides=[
            {"matcher": {"id": "byName", "options": "LANE 1 GREEN"},
             "properties": [{"id": "color",
                             "value": {"mode": "fixed",
                                       "fixedColor": "green"}}]},
            {"matcher": {"id": "byName", "options": "LANE 2 BLUE"},
             "properties": [{"id": "color",
                             "value": {"mode": "fixed",
                                       "fixedColor": "blue"}}]},
            {"matcher": {"id": "byName", "options": "LANE 3 METAL"},
             "properties": [{"id": "color",
                             "value": {"mode": "fixed",
                                       "fixedColor": "text"}}]}],
        options={"legend": {"displayMode": "table", "placement": "bottom",
                            "showLegend": True, "calcs": ["lastNotNull",
                                                          "max"]},
                 "tooltip": {"mode": "multi", "sort": "none"}}))
    panels.append(panel(
        nxt(), "Batch target progress", "table", 8, y, 9, 8,
        [target(
            "WITH" + BATCH_START + ",\n" + LAST_OF.strip() + ",\n"
            "  tgt_start AS (\n"
            "    SELECT value FROM samples, batch\n"
            "    WHERE tag = 'targetCount' AND samples.ts <= batch.ts\n"
            "    ORDER BY samples.ts DESC LIMIT 1),\n"
            "  tgt_now AS (SELECT value FROM last_of WHERE tag='targetCount')\n"
            "SELECT CASE l.tag WHEN 'greenCount' THEN 'LANE 1 GREEN'\n"
            "                  WHEN 'blueCount'  THEN 'LANE 2 BLUE'\n"
            "                  ELSE 'LANE 3 METAL' END AS \"Lane\",\n"
            "       l.value AS \"Completed\",\n"
            "       (SELECT value FROM tgt_start) AS \"Target at start\",\n"
            "       (SELECT value FROM tgt_now) AS \"Target now\",\n"
            "       CASE WHEN (SELECT value FROM tgt_start) > 0\n"
            "            THEN ROUND(l.value * 100.0 /\n"
            "                       (SELECT value FROM tgt_start), 1) END\n"
            "         AS \"Completion %\",\n"
            "       CASE WHEN (SELECT value FROM tgt_start) IS NOT NULL\n"
            "            THEN (SELECT value FROM tgt_start) - l.value END\n"
            "         AS \"Gap\"\n"
            "FROM last_of l\n"
            "WHERE l.tag IN ('greenCount','blueCount','metalCount')\n"
            "ORDER BY l.tag")],
        decimals=1,
        desc="Completed against the target THAT APPLIED WHEN THE BATCH "
             "STARTED, read from the recorded targetCount at the last "
             "counter clear, with the live target shown beside it. The two "
             "are not the same fact: on 2026-10-15 a batch starved at 24 "
             "blue against a target of 25, the target was then lowered to 20 "
             "with the line already stopped, and sortingDone went true in "
             "that same poll. A live comparison said the batch was met. It "
             "was not. Where the two columns differ, the target moved during "
             "or after the run and no completion figure here is a statement "
             "about the batch as it was started.",
        # Fixed widths, because the point of this panel is the two target
        # columns side by side and Grafana's auto-sizing pushed "Target now"
        # off the right edge.
        overrides=[{"matcher": {"id": "byName", "options": name},
                    "properties": [{"id": "custom.width", "value": w}]}
                   for name, w in (("Lane", 120), ("Completed", 95),
                                   ("Target at start", 115),
                                   ("Target now", 95), ("Completion %", 110),
                                   ("Gap", 70))],
        options={"showHeader": True, "cellHeight": "sm",
                 "footer": {"show": False, "reducer": ["sum"],
                            "countRows": False, "fields": ""}}))
    panels.append(panel(
        nxt(), "Machine status timeline", "state-timeline", 17, y, 7, 8,
        [target("SELECT ts / 1000.0 AS time, %s AS \"Machine state\"\n"
                "FROM samples WHERE tag = 'machineStatus'\n"
                "  AND ts BETWEEN $__from AND $__to ORDER BY ts"
                % STATE_SQL, "A", ["time"], qtype="table")],
        desc="machineStatus as recorded, on change. The mapping is the one "
             "the SCADA views draw: 0 IDLE, 1 RUNNING, 2 FAULT, 3 E-STOP, "
             "4 UNKNOWN. Nothing here is inferred -- a zero production rate "
             "is NOT read as a fault. Because the tag is logged on change, a "
             "period when FUXA was not collecting is drawn as a continuation "
             "of the last state; check the collector heartbeat below before "
             "reading a long bar as a long state.",
        extra_fc={"mappings": [
            {"type": "value", "options": {
                "RUNNING": {"color": "green", "index": 0},
                "IDLE": {"color": "blue", "index": 1},
                "FAULT": {"color": "red", "index": 2},
                "E-STOP": {"color": "dark-red", "index": 3},
                "UNKNOWN": {"color": "orange", "index": 4}}}]},
        options={"mergeValues": True, "showValue": "auto",
                 "alignValue": "left", "rowHeight": 0.9,
                 "legend": {"displayMode": "list", "placement": "bottom",
                            "showLegend": True}}))

    # ---- row 4: derived metrics -----------------------------------------
    y = 24
    panels.append(row(nxt(), "DERIVED METRICS  (computed here, not measured "
                             "by the PLC)", y))
    y += 1

    def derived(title, sql, unit, dec, desc, x, w=4, thresholds=None,
                no_value="No data"):
        return panel(nxt(), title, "stat", x, y, w, 4,
                     [target(sql)], unit=unit, decimals=dec, desc=desc,
                     thresholds=thresholds, options=STAT_OPTS,
                     no_value=no_value)

    kpi_pair = (
        "WITH " + LAST_OF.strip().rstrip(",") + "\n"
        "SELECT %s AS \"%s\"\n"
        "FROM (SELECT\n"
        "        (SELECT value FROM last_of WHERE tag='totalTimeMin') AS tot,\n"
        "        (SELECT value FROM last_of WHERE tag='runTimeMin')   AS run,\n"
        "        (SELECT value FROM last_of WHERE tag='totalCount')   AS made)"
    )
    panels.append(derived(
        "IDLE TIME", kpi_pair % ("ROUND(tot - run, 1)", "Idle"), "m", 1,
        "Total time minus run time. Time the machine was NOT RUNNING -- not "
        "fault downtime, and not unplanned downtime. Nothing recorded says "
        "why it was stopped.", 0))
    panels.append(derived(
        "RUNTIME RATIO", kpi_pair % (
            "ROUND(run * 100.0 / NULLIF(tot, 0), 1)", "Runtime ratio"),
        "percent", 1,
        "Run time / total time. Blank rather than zero when total time is "
        "zero, which is the case for the first minute after a FUXA restart.",
        4, thresholds={"mode": "absolute",
                       "steps": [{"color": "red", "value": None},
                                 {"color": "orange", "value": 50},
                                 {"color": "green", "value": 80}]}))
    panels.append(derived(
        "DOWNTIME RATIO", kpi_pair % (
            "ROUND((tot - run) * 100.0 / NULLIF(tot, 0), 1)",
            "Downtime ratio"),
        "percent", 1,
        "The complement of the runtime ratio. 'Downtime' here means not "
        "running, by the same caveat as IDLE TIME.", 8))
    panels.append(panel(
        nxt(), "BATCH COMPLETION", "stat", 12, y, 4, 4,
        [target(
            "WITH" + BATCH_START + ",\n"
            "  tgt_start AS (\n"
            "    SELECT value FROM samples, batch\n"
            "    WHERE tag = 'targetCount' AND samples.ts <= batch.ts\n"
            "    ORDER BY samples.ts DESC LIMIT 1),\n"
            "  made AS (SELECT value FROM samples WHERE tag='totalCount'\n"
            "           AND ts <= $__to ORDER BY ts DESC LIMIT 1)\n"
            "SELECT ROUND((SELECT value FROM made) * 100.0 /\n"
            "             NULLIF((SELECT value FROM tgt_start) * 3, 0), 1)\n"
            "       AS \"Batch completion\"")],
        unit="percent", decimals=1,
        desc="Parts made in the current batch against three lanes' worth of "
             "the target that applied when the batch started. Blank when no "
             "target was recorded before the batch began -- which is the "
             "honest answer for every batch run before targetCount was "
             "logged on 2026-10-15.",
        options=STAT_OPTS))
    panels.append(panel(
        nxt(), "TARGET GAP", "stat", 16, y, 4, 4,
        [target(
            "WITH" + BATCH_START + ",\n"
            "  tgt_start AS (\n"
            "    SELECT value FROM samples, batch\n"
            "    WHERE tag = 'targetCount' AND samples.ts <= batch.ts\n"
            "    ORDER BY samples.ts DESC LIMIT 1),\n"
            "  made AS (SELECT value FROM samples WHERE tag='totalCount'\n"
            "           AND ts <= $__to ORDER BY ts DESC LIMIT 1)\n"
            "SELECT (SELECT value FROM tgt_start) * 3 -\n"
            "       (SELECT value FROM made) AS \"Parts remaining\"")],
        unit="short", decimals=0,
        desc="Three lanes' worth of the batch-start target, minus what has "
             "been made. Negative means the line made more than the target "
             "it started with.",
        options=STAT_OPTS))
    panels.append(derived(
        "AVG CYCLE TIME (EST.)",
        # Run time * 60 / parts, with both terms taken over THE SAME window.
        #
        # The obvious reading of that formula -- the run-time accumulator
        # divided by the live counter -- is wrong here and was wrong on this
        # screen before it was fixed: run time accumulates from the last
        # FUXA restart while totalCount is cleared at every batch, so it
        # divided an hour of running by one batch of parts and reported
        # 34 s/part on a line making one every two seconds. Both terms now
        # come from the dashboard's own window: the run-time accumulator's
        # increase across it, and the parts counted in it.
        "WITH r AS (\n"
        "  SELECT MAX(value) - MIN(value) AS run_min FROM samples\n"
        "  WHERE tag = 'runTimeMin' AND ts BETWEEN $__from AND $__to),\n"
        "  d AS (\n"
        "    SELECT value - LAG(value) OVER (ORDER BY ts) AS dv\n"
        "    FROM samples WHERE tag = 'totalCount'\n"
        "      AND ts BETWEEN $__from AND $__to),\n"
        "  p AS (SELECT SUM(CASE WHEN dv > 0 THEN dv END) AS parts FROM d)\n"
        "SELECT ROUND((SELECT run_min FROM r) * 60.0 /\n"
        "             NULLIF((SELECT parts FROM p), 0), 2) AS \"Cycle time\"",
        "s", 2,
        "Minutes of run time in this window, times 60, over the parts "
        "counted in the same window. An ESTIMATE of seconds per part across "
        "the window, not a measured cycle: it says nothing about the time "
        "any individual part took, and a window that spans a FUXA restart "
        "understates the run time because the accumulator went back to "
        "zero inside it.", 20))

    # ---- row 5: diagnostics ---------------------------------------------
    y = 29
    panels.append(row(nxt(), "HISTORICAL DIAGNOSTICS", y))
    y += 1
    panels.append(panel(
        nxt(), "Collector heartbeat (gaps are collection gaps)", "timeseries",
        0, y, 8, 8,
        [target(
            "SELECT CAST(ts / 60000 AS INT) * 60 AS time,\n"
            "       COUNT(*) AS \"ratePerMin samples in the minute\"\n"
            "FROM samples WHERE tag = 'ratePerMin'\n"
            "  AND ts BETWEEN $__from AND $__to\n"
            "GROUP BY CAST(ts / 60000 AS INT) ORDER BY time", "A", ["time"])],
        unit="short", decimals=0,
        desc="ratePerMin is sampled every 60 s, so one point per minute means "
             "FUXA was collecting and the PLC link was up. A gap means the "
             "collector was absent -- it does NOT mean the machine was idle. "
             "This is the panel that tells you whether to trust a flat line "
             "anywhere else on this board.",
        extra_fc={"custom": {"drawStyle": "bars", "fillOpacity": 60,
                             "lineWidth": 1, "spanNulls": False,
                             "showPoints": "never"}},
        options={"legend": {"displayMode": "list", "placement": "bottom",
                            "showLegend": False},
                 "tooltip": {"mode": "single", "sort": "none"}}))
    panels.append(panel(
        nxt(), "Recorded rate distribution", "histogram", 8, y, 8, 8,
        [target("SELECT value AS \"ratePerMin\" FROM samples\n"
                "WHERE tag = 'ratePerMin' AND ts BETWEEN $__from AND $__to")],
        unit="suffix: parts/min", decimals=0,
        desc="Every recorded value of the PLC's rate in the window. The tall "
             "bar at a single value is the defect, not the process: a rate "
             "that freezes reports the same number for hours.",
        options={"bucketOffset": 0, "combine": False,
                 "legend": {"displayMode": "list", "placement": "bottom",
                            "showLegend": False}}))
    panels.append(panel(
        nxt(), "Counter clears (batch boundaries as recorded)", "table",
        16, y, 8, 8,
        [target(
            "WITH d AS (\n"
            "  SELECT ts, value, LAG(value) OVER (ORDER BY ts) AS pv\n"
            "  FROM samples WHERE tag = 'totalCount'\n"
            "    AND ts BETWEEN $__from AND $__to),\n"
            "  clears AS (\n"
            "    SELECT ts, pv FROM d WHERE pv IS NOT NULL AND value < pv),\n"
            # The gap column is computed in its own step and the row that
            # has no gap -- the oldest clear in the window, which has no
            # predecessor to measure from -- is dropped. Left in, its NULL
            # made the plugin discard the whole column intermittently: no
            # error, just a missing column, which is the kind of silence
            # that puts a wrong table on a screen.
            "  gaps AS (\n"
            "    SELECT ts, pv,\n"
            "           (ts - LAG(ts) OVER (ORDER BY ts)) / 60000.0 AS gap\n"
            "    FROM clears)\n"
            "SELECT ts / 1000.0 AS \"Cleared at\",\n"
            "       pv AS \"Parts in the batch before the clear\",\n"
            "       ROUND(gap, 1) AS \"Minutes since the previous clear\"\n"
            "FROM gaps WHERE gap IS NOT NULL ORDER BY ts DESC",
            "A", ["Cleared at"])],
        decimals=1,
        desc="Every decrease in totalCount in the window: a counter clear, "
             "which is the only batch boundary this record has. The duration "
             "column is the gap between consecutive clears, so it includes "
             "whatever idle time sat between batches -- it is not a measured "
             "batch run time, and the first row of any window has no "
             "previous clear to measure from.",
        options={"showHeader": True, "cellHeight": "sm"}))

    dash = {
        "uid": "colour-sorter-analytics",
        "title": "Colour Sorter | Production Analytics",
        "description": (
            "Historical analytics for the three-lane colour sorting line. "
            "Reads the store Node-RED writes; Node-RED is the SCADA and the "
            "only thing that talks to the PLC. Rows before 2026-10-16 were "
            "recorded by FUXA and seeded into the same table. NOT an OEE "
            "dashboard: Performance and Quality have no verified source on "
            "this line."),
        "tags": ["colour-sorter", "production", "node-red"],
        "timezone": "browser",
        "editable": False,
        "graphTooltip": 1,
        "schemaVersion": 39,
        "version": 1,
        "refresh": "30s",
        "time": {"from": "now-6h", "to": "now"},
        "timepicker": {"refresh_intervals": ["10s", "30s", "1m", "5m", "15m",
                                             "1h"]},
        "panels": panels,
        "annotations": {"list": []},
        "templating": {"list": []},
        "links": [{
            "title": "NODE-RED SCADA",
            "type": "link",
            "icon": "external link",
            "url": "http://127.0.0.1:1880/ui/",
            "targetBlank": True,
            "tooltip": "The SCADA this data comes from",
            "tags": [], "asDropdown": False, "includeVars": False,
            "keepTime": False}],
    }
    return dash


def main():
    dash = build()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(dash, fh, indent=2)
        fh.write("\n")
    n = sum(1 for p in dash["panels"] if p["type"] != "row")
    print("wrote %s" % OUT)
    print("  %d panels in %d rows"
          % (n, sum(1 for p in dash["panels"] if p["type"] == "row")))


if __name__ == "__main__":
    main()
