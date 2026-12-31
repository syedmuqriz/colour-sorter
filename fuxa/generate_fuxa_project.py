#!/usr/bin/env python3
"""Generate the FUXA project JSON for the TIA-PRO1 colour sorting line.

Usage:
    python generate_fuxa_project.py <PLC_IP> <output.json>

Everything that appears on the FUXA screen is produced by this file. The JSON is
a build artefact -- never hand-edit it, because the next regeneration discards
the edit silently.

The screen follows ISA-101 / high-performance HMI practice: a flat neutral grey
process background, equipment drawn in greyscale, and colour used ONLY for
abnormal conditions. A coloured element on this screen always means something
needs attention. That austerity is the point -- it is what makes the red mean
red. It deliberately replaces the earlier saturated palette.

Known limitations, stated deliberately:

  * The DB1 address map was transcribed from a screen recording, not from a tag
    export. Measured against the live PLC on 2026-10-13: DB1 is 162 bytes, the
    map accounts for everything to byte 157, and bytes 158-161 hold two
    unrecorded Int members. A production run on 2026-10-13 exercised the
    counters, lane bars, stack lamps and materialEmpty and they all behaved, so
    the statistics block is corroborated. Most discrete I/O is still unproven.
  * eStopActive (DBX13.0) read TRUE while machineStatus read 0 (IDLE) on an
    idle machine. Either the bit is not what the name says, or it is active-low,
    or the status logic ignores it. Unresolved, and not papered over here.
  * OEE is NOT computed here. FUXA cannot divide -- a range has a static min and
    max and there is no expression support. The four OEE figures must come from
    the PLC. Until OEE below is filled in, those tiles read "- -" rather than
    showing a fabricated number.
  * The lane bars follow targetCount only once PCT is filled in.
  * FUXA's "actions" mechanism is not used anywhere. Visibility is faked by
    painting an element its own background colour, through "ranges", because
    that is the one binding mechanism whose JSON shape is confirmed.
"""

import json
import os
import sys
from collections import OrderedDict

# --------------------------------------------------------------------------
# ISA-101 palette
#
# Greyscale carries normal operation. The four accent colours below appear only
# on abnormal conditions and on the one mode indicator. Nothing else is
# coloured, and nothing that is merely "on" gets a colour.
# --------------------------------------------------------------------------
BG         = "#c0c0c0"   # process background
PANEL      = "#cacaca"   # panel fill
CARD       = "#d6d6d6"   # readout tile fill
EDGE       = "#8f8f8f"   # panel and tile borders
TEXT       = "#1a1a1a"
TEXT_DIM   = "#4a4a4a"

EQUIP      = "#a8a8a8"   # equipment at rest
EQUIP_RUN  = "#6b6b6b"   # equipment running -- darker, not coloured
EQUIP_EDGE = "#7a7a7a"
ARROW      = "#2b2b2b"   # flow arrow, current frame
ARROW_DIM  = "#b2b2b2"   # flow arrow, idle
SENSOR_ON  = "#2b2b2b"
BAR_FILL   = "#4a4a4a"
BAR_EMPTY  = "#c4c4c4"

# abnormal only
RED        = "#b31b1b"   # critical: E-stop, lane fault
AMBER      = "#d98200"   # warning: material empty
YELLOW     = "#cdbb00"   # low priority: lane full
BLUE       = "#1f5c99"   # operator information: mode, sort complete
WHITE      = "#ffffff"

# A signal colour used as a FILL (an alarm chip, a lamp, the STOP button) can
# be saturated, because it carries white text or no text. The same hue used as
# TEXT on a light ground cannot: amber at #d98200 measures 1.79:1 on the panel
# and yellow at #cdbb00 measures 1.20:1, which is decoration, not a readout.
# These are the same signals darkened until each clears 4.5:1 on #cacaca.
RED_INK    = "#a11818"
AMBER_INK  = "#754600"
YELLOW_INK = "#585000"
BLUE_INK   = "#1b5088"

# lane identity swatches, muted. These identify a product, not a state.
LANE_ID = {"green": "#4f7d57", "blue": "#3f5f87", "metal": "#808080"}

FONT = "Arial"
# Arial Bold uppercase advance width, per character, in ems. The same figure
# check_layout.py measures text with (CHAR_W there); named here so a composite
# can place a unit beside a runtime value without guessing its width.
CHAR_EM = 0.67

# Widest value each readout can ever show, in characters. A layout check cannot
# measure a runtime placeholder, and guessing high flags every tile while
# guessing low misses the collision that actually ships. Declared here so the
# check is exact.
MAX_CHARS = {
    "machineStatus": 1, "vision1": 1, "vision2": 1,
    "pusher1State": 1, "pusher2State": 1,
    "targetCount": 4, "ratePerMin": 4, "runMinute": 4,
    "greenCount": 4, "blueCount": 4, "metalCount": 4,
    "totalCount": 5, "sessionCount": 5, "totalFaultCount": 4,
    "grandTotalCount": 6,
    "goodPct": 3, "targetPct": 3, "uptimePct": 3,
    # Minutes with one decimal: 1440.0 is a full day, 9999.9 is seven.
    "totalTimeMin": 6, "runTimeMin": 6,
    "oeeOverall": 3, "oeeAvailability": 3, "oeePerformance": 3,
    "oeeQuality": 3,
}

# --------------------------------------------------------------------------
# Design tokens shared with the embedded HTML pages
#
# The SVG views take their colours from the Python constants above. The two
# pages mounted in foreignObjects used to carry their own `:root` block, and
# the two copies had already drifted apart: `--red` was the saturated fill
# #b31b1b in one and the darkened ink #a11818 in the other, so the same word
# meant two different things on two neighbouring views.
#
# One source now. The generator writes runtime/_widgets/tokens.css from the
# constants below and both pages link it. A page that needs a colour the
# tokens do not carry is a page that wants a new token, not a new hex.
#
# GROUNDS. Every ink here clears 4.5:1 on PANEL and on CARD, which are the
# only two grounds a page may use for text. BG (#c0c0c0) is darker than
# either and the inks do NOT all clear on it -- RED_INK measures 4.34:1 --
# so the pages use PANEL as their page ground, not BG. test_daq_config.py
# asserts every pair.
#
# TYPE. Steps of roughly 1.3, floor at 13 px. The SVG views are authored at
# 800x480 and scaled 1.6, so their smallest type (8 design units) renders at
# 12.8 px; the pages are not scaled, so 13 px is the matching floor and
# nothing on a page may go below it.
TOKENS = OrderedDict([
    # surfaces
    ("bg", lambda: PANEL),          # page ground: PANEL, not BG. See above.
    ("panel", lambda: PANEL),
    ("card", lambda: CARD),
    ("row-alt", lambda: "#cfcfcf"),  # striped row, between PANEL and CARD
    ("edge", lambda: EDGE),
    # ink
    ("ink", lambda: TEXT),
    ("dim", lambda: TEXT_DIM),
    ("red-ink", lambda: RED_INK),
    ("amber-ink", lambda: AMBER_INK),
    ("yellow-ink", lambda: YELLOW_INK),
    ("blue-ink", lambda: BLUE_INK),
    # saturated signals, for chips and fills only -- never for text
    ("red", lambda: RED),
    ("amber", lambda: AMBER),
    ("yellow", lambda: YELLOW),
    ("blue", lambda: BLUE),
    ("on-chip", lambda: WHITE),
    # type
    ("font", lambda: "Arial,Helvetica,sans-serif"),
    ("fs-label", lambda: "13px"),
    ("fs-body", lambda: "17px"),
    ("fs-head", lambda: "22px"),
    # Explicit, because `line-height: normal` was the one dimension in this
    # project left to the font. It made a wrapped table row grow by whatever
    # Arial's own metrics gave -- measured at 49 px for a two-line alarm
    # description and 69 px for a three-line one, against a --row-h of 30.
    # A row's height is now 8 px of padding plus a whole number of these.
    ("lh-body", lambda: "20px"),
    # Label-sized text needs its own leading. A chip is 13 px type inside a
    # 17 px table cell, so inheriting --lh-body made every chip 5 px taller
    # than its content and pushed the Data Log's rows from 30 px to 35.
    ("lh-label", lambda: "15px"),
    ("fw-normal", lambda: "400"),
    ("fw-bold", lambda: "700"),
    # geometry
    ("sp-1", lambda: "4px"),
    ("sp-2", lambda: "8px"),
    ("sp-3", lambda: "12px"),
    ("sp-4", lambda: "18px"),
    ("radius", lambda: "3px"),
    ("border", lambda: "1.5px"),
    ("row-h", lambda: "30px"),
    ("control-h", lambda: "32px"),
    ("bar-h", lambda: "46px"),
])

# Text/ground pairs the pages actually use. Asserted at 4.5:1 by
# test_daq_config.py, so a token change that breaks legibility breaks the
# build rather than the screen.
WIDGET_CONTRAST_PAIRS = [
    ("ink", "bg"), ("ink", "panel"), ("ink", "card"), ("ink", "row-alt"),
    ("dim", "bg"), ("dim", "panel"), ("dim", "card"), ("dim", "row-alt"),
    ("red-ink", "bg"), ("red-ink", "panel"), ("red-ink", "card"),
    ("red-ink", "row-alt"),
    ("amber-ink", "bg"), ("amber-ink", "panel"), ("amber-ink", "card"),
    ("amber-ink", "row-alt"),
    ("yellow-ink", "bg"), ("yellow-ink", "card"), ("yellow-ink", "row-alt"),
    ("blue-ink", "bg"), ("blue-ink", "panel"), ("blue-ink", "card"),
    ("blue-ink", "row-alt"),
    ("ink", "yellow"), ("ink", "amber"),      # dark text on a light chip
    ("on-chip", "red"), ("on-chip", "blue"),  # white text on a dark chip
]


def token_value(name):
    return TOKENS[name]()


def tokens_css():
    """The stylesheet both embedded pages link."""
    lines = [
        "/* GENERATED by generate_fuxa_project.py -- do not edit.",
        " * Design tokens shared by the SVG views and the embedded pages.",
        " * Change them in TOKENS in the generator and rebuild.",
        " */",
        ":root {",
    ]
    for name in TOKENS:
        lines.append("  --%s: %s;" % (name, token_value(name)))
    lines.extend([
        "}",
        "",
        "/* Base, shared by every embedded page. */",
        "* { box-sizing: border-box; }",
        "html, body {",
        "  margin: 0;",
        "  height: 100%;",
        "  background: var(--bg);",
        "  color: var(--ink);",
        "  font-family: var(--font);",
        "  font-size: var(--fs-label);",
        "}",
        "body { display: flex; flex-direction: column; }",
        "",
        "/* The toolbar across the top of a page. Wraps rather than",
        "   overflowing: at 1256 px the Data Log controls do not fit on one",
        "   row, and a fixed-height bar with a calc() body underneath hid the",
        "   second row behind the table. */",
        ".bar {",
        "  flex: none;",
        "  display: flex;",
        "  align-items: center;",
        "  flex-wrap: wrap;",
        "  gap: var(--sp-2);",
        "  padding: var(--sp-2) var(--sp-3);",
        "  background: var(--panel);",
        "  border-bottom: var(--border) solid var(--edge);",
        "}",
        ".bar label {",
        "  font-size: var(--fs-label);",
        "  font-weight: var(--fw-bold);",
        "  letter-spacing: .06em;",
        "  color: var(--dim);",
        "}",
        ".bar .sep {",
        "  width: var(--border);",
        "  align-self: stretch;",
        "  background: var(--edge);",
        "}",
        ".bar .right { margin-left: auto; }",
        "",
        "input, select, button {",
        "  font-family: inherit;",
        "  font-size: var(--fs-label);",
        "  font-weight: var(--fw-bold);",
        "  height: var(--control-h);",
        "  padding: 0 var(--sp-2);",
        "  border: var(--border) solid var(--edge);",
        "  border-radius: var(--radius);",
        "  background: var(--card);",
        "  color: var(--ink);",
        "}",
        "button { cursor: pointer; }",
        "button:hover:not(:disabled) { background: var(--panel); }",
        "button:focus-visible, input:focus-visible, select:focus-visible {",
        "  outline: 2px solid var(--ink);",
        "  outline-offset: 1px;",
        "}",
        "/* A disabled control is exempt from the contrast floor by WCAG",
        "   1.4.3, but it still has to read as a control. Kept at the ink",
        "   colour and dimmed as a whole. */",
        "button:disabled { cursor: default; opacity: .45; }",
        "button.go { background: var(--ink); color: var(--card); }",
        "button.go:hover:not(:disabled) { background: var(--dim); }",
        "",
        "/* The scrolling body of a page. flex, never calc(): the toolbar",
        "   height is not knowable from here. */",
        ".body { flex: 1 1 auto; overflow: auto; min-height: 0; }",
        "",
        "table { width: 100%; border-collapse: collapse;",
        "        font-size: var(--fs-body); }",
        "th {",
        "  position: sticky;",
        "  top: 0;",
        "  z-index: 1;",
        "  text-align: left;",
        "  height: var(--row-h);",
        "  line-height: var(--lh-body);",
        "  padding: 0 var(--sp-3);",
        "  background: var(--panel);",
        "  border-bottom: var(--border) solid var(--edge);",
        "  font-size: var(--fs-label);",
        "  font-weight: var(--fw-bold);",
        "  letter-spacing: .08em;",
        "  color: var(--dim);",
        "  white-space: nowrap;",
        "}",
        "/* `height` on a table cell is a MINIMUM, not a height: content",
        "   taller than --row-h pushes the row open. The Data Log has no",
        "   wrapping cell so every one of its rows measures exactly 30 px,",
        "   while the alarm table's elastic description column put its rows",
        "   at 49 or 69. The two tables now grow in the same controlled step",
        "   because line-height is a token rather than `normal`. */",
        "td {",
        "  height: var(--row-h);",
        "  line-height: var(--lh-body);",
        "  padding: var(--sp-1) var(--sp-3);",
        "  border-bottom: 1px solid var(--edge);",
        "  vertical-align: middle;",
        "}",
        "tbody tr:nth-child(even) td { background: var(--row-alt); }",
        "td.t, td.num { white-space: nowrap; font-variant-numeric:",
        "               tabular-nums; }",
        "",
        "/* A status word or a priority chip. */",
        ".chip {",
        "  display: inline-block;",
        "  padding: 2px var(--sp-2);",
        "  border-radius: var(--radius);",
        "  border: var(--border) solid var(--edge);",
        "  background: var(--card);",
        "  font-size: var(--fs-label);",
        "  line-height: var(--lh-label);",
        "  font-weight: var(--fw-bold);",
        "  white-space: nowrap;",
        "}",
        ".chip.red { background: var(--red); border-color: var(--red);",
        "            color: var(--on-chip); }",
        ".chip.amber { background: var(--amber); border-color: var(--amber);",
        "              color: var(--ink); }",
        ".chip.yellow { background: var(--yellow);",
        "               border-color: var(--yellow); color: var(--ink); }",
        ".chip.blue { background: var(--blue); border-color: var(--blue);",
        "             color: var(--on-chip); }",
        "",
        "/* Page-level states: loading, empty, error. Never silence. */",
        ".state {",
        "  padding: var(--sp-4);",
        "  font-size: var(--fs-body);",
        "  font-weight: var(--fw-bold);",
        "  color: var(--dim);",
        "}",
        ".state.err { color: var(--red-ink); }",
        "",
        "/* An explanatory strip under the toolbar. */",
        ".note {",
        "  flex: none;",
        "  padding: var(--sp-2) var(--sp-3);",
        "  background: var(--card);",
        "  border-bottom: var(--border) solid var(--edge);",
        "  font-size: var(--fs-label);",
        "  line-height: 1.5;",
        "  color: var(--dim);",
        "}",
        ".note b { color: var(--ink); }",
        ".note .warn { color: var(--amber-ink); }",
        ".note .bad { color: var(--red-ink); }",
        "",
        "/* The footer: counts, paging. */",
        ".foot {",
        "  flex: none;",
        "  display: flex;",
        "  align-items: center;",
        "  flex-wrap: wrap;",
        "  gap: var(--sp-2);",
        "  padding: var(--sp-2) var(--sp-3);",
        "  background: var(--panel);",
        "  border-top: var(--border) solid var(--edge);",
        "  font-size: var(--fs-label);",
        "  font-weight: var(--fw-bold);",
        "  color: var(--dim);",
        "}",
        ".foot .right { margin-left: auto; display: flex;",
        "               align-items: center; gap: var(--sp-2); }",
        "",
    ])
    return "\n".join(lines)


DESIGN_W, DESIGN_H = 800, 480
SCALE = 1.6
VIEW_W, VIEW_H = int(DESIGN_W * SCALE), int(DESIGN_H * SCALE)

VIEW_ID = "v_root"
DEV_ID = "d_s71500"
# enableDevice() looks the device up by NAME, not by id.
DEV_NAME = "S7-1500 PLCSIM"

# --------------------------------------------------------------------------
# DB1 "Machine" -- global DB, NON-optimized block access. 162 bytes measured.
# --------------------------------------------------------------------------
BOOLS = [
    ("start",           "DBX0.0"),
    ("stop",            "DBX0.1"),
    ("reset",           "DBX0.2"),
    ("entry1",          "DBX0.7"),
    ("entry2",          "DBX1.0"),
    ("entry3",          "DBX1.1"),
    ("final1",          "DBX1.2"),
    ("final2",          "DBX1.3"),
    ("final3",          "DBX1.4"),
    ("p1Fwd",           "DBX1.5"),
    ("p1Rev",           "DBX1.6"),
    ("p2Fwd",           "DBX1.7"),
    ("p2Rev",           "DBX2.0"),
    ("run",             "DBX12.6"),
    ("eStopActive",     "DBX13.0"),
    ("greenFull",       "DBX26.0"),
    ("metalFull",       "DBX26.1"),
    ("blueFull",        "DBX26.2"),
    ("sortingDone",     "DBX26.3"),
    ("outConvey6m",     "DBX32.0"),
    ("outConveyCurved", "DBX32.1"),
    ("outConveyInfeed", "DBX32.2"),
    ("outLane1",        "DBX32.3"),
    ("outLane2",        "DBX32.4"),
    ("outLane3",        "DBX32.5"),
    ("blueFault",       "DBX46.0"),
    ("greenFault",      "DBX46.1"),
    ("metalFault",      "DBX46.2"),
    ("anyFault",        "DBX46.3"),
    ("resetStats",      "DBX76.0"),
    ("modeAuto",        "DBX76.1"),
    ("hmiStart",        "DBX116.0"),
    ("hmiStop",         "DBX116.1"),
    ("hmiReset",        "DBX116.2"),
    ("hmiResetGreen",   "DBX116.3"),
    ("hmiResetBlue",    "DBX116.4"),
    ("hmiResetMetal",   "DBX116.5"),
    ("stackGreen",      "DBX136.0"),
    ("stackYellow",     "DBX136.1"),
    ("stackRed",        "DBX136.2"),
    ("alarmSiren",      "DBX136.3"),
    ("materialEmpty",   "DBX136.5"),
]

DINTS = [
    ("vision1",         "DBD4"),
    ("vision2",         "DBD8"),
    ("greenCount",      "DBD14"),
    ("blueCount",       "DBD18"),
    ("metalCount",      "DBD22"),
    ("targetCount",     "DBD28"),
    ("totalCount",      "DBD56"),
    ("totalFaultCount", "DBD72"),
    ("ratePerMin",      "DBD82"),
    ("runMinute",       "DBD86"),
    ("machineStatus",   "DBD118"),
    ("sessionCount",    "DBD128"),
    ("grandTotalCount", "DBD132"),
]

INTS = [
    ("pusher1State",    "DBW138"),
    ("pusher2State",    "DBW140"),
    ("animFrame",       "DBW144"),
    ("infeedAnim",      "DBW146"),
    ("mainAnim",        "DBW148"),
    ("lane1Anim",       "DBW150"),
    ("lane2Anim",       "DBW152"),
    ("lane3Anim",       "DBW154"),
    ("curvedAnim",      "DBW156"),
]

# Lane progress as a percentage of targetCount, computed by the PLC.
#
# FUXA cannot scale a bar from a tag: a range's min and max are static numbers
# in the project JSON, and the progress gauge takes its bounds from `ranges` the
# same way. Both confirmed by reading the 1.3.4 front end. So the division has
# to happen in the PLC, which already owns every other derived statistic.
#
# Measured on 2026-10-13: DB1 is 162 bytes and bytes 158-161 hold two
# unrecorded Int members. Appending should land these at DBD162/166/170, but
# confirm against the TIA DB editor rather than trusting that arithmetic.
PCT = {
    "greenPct": None,
    "bluePct":  None,
    "metalPct": None,
}

# OEE, computed by the PLC, each 0..100.
#
#   Availability = runMinute * 100 / plannedMinutes
#   Performance  = idealCycleSeconds * totalCount * 100 / (runMinute * 60)
#   Quality      = (totalCount - totalFaultCount) * 100 / totalCount
#   Overall      = Availability * Performance * Quality / 10000
#
# None of these is derivable on this side, and two of the inputs
# (plannedMinutes, idealCycleSeconds) are production decisions rather than
# engineering ones -- make them DB members an operator can set. Until all four
# offsets are filled in, the OEE tiles read "- -" rather than inventing a
# number, because a fabricated OEE is worse than an absent one.
OEE = {
    "oeeOverall":      None,
    "oeeAvailability": None,
    "oeePerformance":  None,
    "oeeQuality":      None,
}

# Where the four OEE figures come from.
#
#   "plc"   -- the PLC computes them; fill in OEE above. The production answer:
#              one source of truth, survives a FUXA restart, and the KTP700 can
#              read the same tags.
#   "fuxa"  -- FUXA computes them in a scheduled server-side script into its
#              own internal tags. Needs no TIA change, which is why it is the
#              default. The cost is real: the figures exist only inside FUXA,
#              the KTP700 cannot see them, and the elapsed-time counter resets
#              when FUXA restarts.
#   None    -- no OEE; the tiles read "- -".
OEE_SOURCE = "fuxa"

# What the headline panel shows.
#
#   "simple" -- four figures that each come straight from the PLC, with no
#               invented constant anywhere. This is the default because every
#               number on it can be defended.
#   "oee"    -- classic Availability / Performance / Quality / OEE. Keeps the
#               vocabulary a manager expects, at the cost of resting on
#               IDEAL_CYCLE_SECONDS, which nobody has measured.
PANEL_MODE = "simple"

# Seconds per part at the machine's rated rate. ASSUMPTION, not a measurement:
# 1.0 s is taken from the best rate observed during commissioning (64/min).
# Performance is meaningless until this is the real figure -- set it.
IDEAL_CYCLE_SECONDS = 1.0

# How often the OEE script recomputes, in seconds.
OEE_INTERVAL = 5

# FUXA's own internal-variable device. Its id must be "0": the runtime looks
# the FuxaServer up by that literal id, which is also why an absent one logs
# "try to create undefined but plugin is missing!" on every project load.
FUXA_SERVER_ID = "0"

INTERNAL = OrderedDict()
if OEE_SOURCE == "fuxa":
    for _n in ("oeeOverall", "oeeAvailability", "oeePerformance",
               "oeeQuality", "oeeElapsedMin",
               "goodPct", "targetPct", "uptimePct", "runAccumMin",
               # Display mirrors of the two accumulators above, rounded to
               # one decimal. The accumulators carry float precision a
               # binding would print in full: 27.333333333333332 on screen.
               "totalTimeMin", "runTimeMin"):
        INTERNAL[_n] = "number"

# Lane progress, and the one thing on the screen that was arithmetically
# inconsistent with itself.
#
# TARGET PROGRESS is computed from the LIVE targetCount (x3, the line's
# goal), while the three lane bars were hard-scaled to 50 parts because the
# PLC does not publish a per-lane percentage. With targetCount at 5 -- which
# is what the CPU actually held on 2026-10-14 -- the tile reached 100% at 15
# parts while each bar sat at 10%. Two scales for one quantity, on one
# screen.
#
# FUXA cannot divide inside a binding, but its script engine can, and it is
# already running for OEE. So the same script now publishes each lane's
# percentage of the live target. If the PLC ever supplies greenPct/bluePct/
# metalPct (the PCT dict above), those win and these are not created -- one
# source of truth, and the KTP700 could read the PLC's version.
#
# RATE HOLDOVER. resetStats clears the counters but not ratePerMin or
# runMinute, so the screen can read 19 parts/min with every counter at zero.
# That is a PLC-side defect and is not fixed here. What is fixed is the
# claim: rateStale goes TRUE when the line is stopped, nothing has been
# counted and the rate is still non-zero, and the screen then labels the
# figure as held over from the last run instead of presenting it as live.
if OEE_SOURCE == "fuxa" and not all(PCT.values()):
    for _n in ("greenPct", "bluePct", "metalPct"):
        INTERNAL[_n] = "number"
if OEE_SOURCE == "fuxa":
    INTERNAL["rateStale"] = "number"
    # 1 while the batch has produced anything. Gates the quality figure,
    # which is undefined rather than zero before the first part.
    INTERNAL["hasOutput"] = "number"

# Data freshness, written by FUXA itself. An internal tag whose sysType is 1
# and whose memaddress is a device id has its value set from that device's
# connection status: 0 OFF, 3 WARNING, 5 ON. The runtime derives those from
# lastReadTimestamp against the polling interval, so this reports whether the
# numbers on screen are actually arriving -- not merely whether a socket
# object exists.
#
# This closes the system's worst blind spot. FUXA does not reconnect to a PLC
# that went away: on 2026-10-14 the driver logged 2882 consecutive
# "Connection reset by peer" errors while the screen showed a perfectly
# plausible idle line, because an idle machine and a dead link are otherwise
# pixel-identical.
INTERNAL["plcLink"] = "number"

# Link watchdog state, held across script runs.
#   linkLostTicks  consecutive checks with the link down
#   linkStage      0 = idle, 1 = device disabled and awaiting re-enable
#   linkRecoveries how many times the link has been rebuilt this session
for _n in ("linkLostTicks", "linkStage", "linkRecoveries"):
    INTERNAL[_n] = "number"

# FUXA may write these and nothing else. The PLC ORs the hmi* bits with the
# physical switches, so each tag keeps exactly one writer.
WRITABLE = {
    "hmiStart", "hmiStop", "hmiReset",
    "hmiResetGreen", "hmiResetBlue", "hmiResetMetal",
    "resetStats",
}


# --------------------------------------------------------------------------
# Historical logging (DAQ)
#
# FUXA's DAQ writes a row into a SQLite file under runtime/_db each time it
# decides a tag is worth recording. Logging every tag would be worthless: the
# six *Anim counters and the sensor bits change on nearly every 500 ms poll,
# which is tens of thousands of rows an hour of noise around the handful of
# numbers anyone would ever ask about. So the set below is deliberate and
# small, and everything else stays off.
#
# The two modes come straight from deviceUtils.tagDaqToSave():
#
#     if (tag.changed && (daq.changed || daq.restored))      -> save
#     else if (!daq.lastDaqSaved ||
#              (daq.interval && ts - interval*1000 > lastDaqSaved))  -> save
#
# The second branch runs whenever the tag did NOT change, so `changed: true`
# together with a non-zero interval gives on-change logging AND a heartbeat.
# That is not what was asked for here, so the on-change tags carry
# `interval: 0`: they record a value when it moves, plus exactly one row the
# first time they are seen after a restart, and nothing else.
#
# ratePerMin is sampled every 60 s, and that sampling is what makes coverage
# provable. The on-change tags cannot distinguish "nothing happened" from
# "FUXA was not running"; a minute with no ratePerMin row says the collector
# was absent. The Data Log view says so on screen rather than drawing a line
# through the gap.
DAQ_ONCHANGE = (
    "greenCount", "blueCount", "metalCount", "totalCount", "totalFaultCount",
    "machineStatus", "anyFault", "materialEmpty", "eStopActive",
    # Added after the 2026-10-15 DAQ audit. All three are read-only here --
    # enabling DAQ logs a tag, it never writes one. resetStats in particular
    # is already in WRITABLE because the CLEAR TOTALS button pulses it; being
    # logged as well does not make this generator a second writer.
    #
    # targetCount  the batch goal. Without it a recorded count of 6 cannot be
    #              read as 6-of-5 after the fact, so no historical batch
    #              statement was possible at all. A setpoint, so it moves
    #              rarely and costs almost nothing.
    # sortingDone  the only batch-complete signal in DB1. Shares byte 26 with
    #              greenFull/metalFull/blueFull, so it will record repeat rows
    #              -- see the read-time de-duplication in data_log.html.
    # resetStats   makes a counter reset visible. The history already held 13
    #              counter decreases with nothing to say whether each was a
    #              reset or a rollover. Shares byte 76 with modeAuto.
    "targetCount", "sortingDone", "resetStats",
)

# name -> sample period in seconds.
#
# oeeOverall was dropped here on 2026-10-15. It was 290 of the store's 1295
# rows -- 22% -- and its Performance factor is computed from
# IDEAL_CYCLE_SECONDS, which this file has always declared an ASSUMPTION and
# which nobody has measured; its Availability runs over elapsed time since the
# script started rather than a planned shift, and resets when FUXA restarts.
# Recording a 60 s history of that invites it to be read as a measurement.
#
# The figure is NOT removed from the live screen and its formula is NOT
# silently replaced -- the tiles still compute and display exactly what they
# did. What stopped is writing it to permanent history. Re-enable it here the
# day IDEAL_CYCLE_SECONDS and a planned shift length are real measurements.
DAQ_SAMPLED = {
    "ratePerMin": 60,
    # Added 2026-10-16 for the Grafana analytics layer. These three are the
    # performance board's own figures and nothing recorded them, so the board
    # could be read live and never looked back at: there was no history of
    # availability, elapsed time or run time anywhere in this system.
    #
    # They are NOT oeeOverall. That was dropped from here because its
    # Performance factor rests on IDEAL_CYCLE_SECONDS, a number nobody has
    # measured. These three rest on FUXA's own clock and the PLC's run bit --
    # both observable, both already displayed, neither multiplied by an
    # assumption. What they are NOT is a shift calendar: elapsed time starts
    # when FUXA starts, and a restart zeroes all three. Anything reading this
    # history has to know that, which is why the dashboard says it on screen.
    #
    # 60 s to match ratePerMin: a day of all four is about 5,800 rows.
    "uptimePct": 60,
    "totalTimeMin": 60,
    "runTimeMin": 60,
}

# Which sampled tag the Data Log uses to measure coverage. ratePerMin rather
# than oeeOverall deliberately: ratePerMin comes from the PLC, so a minute
# carrying one proves the whole chain was alive. oeeOverall is written by
# FUXA's own script and would keep ticking with the PLC link dead.
DAQ_HEARTBEAT = "ratePerMin"

# What each logged tag is, for the Data Log table and its CSV export. The
# category is this project's classification, not something the DAQ row
# carries -- a row on the wire is only {dt, value}.
DAQ_CATEGORY = {
    "greenCount":      ("COUNTER",  "parts"),
    "blueCount":       ("COUNTER",  "parts"),
    "metalCount":      ("COUNTER",  "parts"),
    "totalCount":      ("COUNTER",  "parts"),
    "totalFaultCount": ("COUNTER",  "faults"),
    "machineStatus":   ("STATE",    ""),
    "anyFault":        ("EVENT",    ""),
    "materialEmpty":   ("EVENT",    ""),
    "eStopActive":     ("EVENT",    ""),
    "ratePerMin":      ("METRIC",   "parts/min"),
    "oeeOverall":      ("METRIC",   "%"),
    "uptimePct":       ("METRIC",   "%"),
    "totalTimeMin":    ("METRIC",   "min"),
    "runTimeMin":      ("METRIC",   "min"),
    "targetCount":     ("SETPOINT", "parts/lane"),
    "sortingDone":     ("BATCH",    ""),
    "resetStats":      ("RESET",    ""),
}

# The four filters the Data Log offers, and which group each logged tag
# belongs to. This is the project's classification, like DAQ_CATEGORY -- a
# DAQ row on the wire is still only {dt, value}.
#
# The grouping is deliberately coarser than the category: an operator asking
# "what did the line make" and an engineer asking "why did it stop" want
# different tags, and neither wants all eleven.
DAQ_GROUPS = OrderedDict([
    ("production", "Production Events"),
    ("machine",    "Machine Events"),
    ("faults",     "Faults & E-stop"),
    ("kpi",        "KPI Trends"),
])

DAQ_GROUP = {
    "greenCount":      "production",
    "blueCount":       "production",
    "metalCount":      "production",
    "totalCount":      "production",
    "totalFaultCount": "production",
    "targetCount":     "production",
    "sortingDone":     "production",
    "machineStatus":   "machine",
    "materialEmpty":   "machine",
    "resetStats":      "machine",
    # Safety and fault signals. Never filtered out of the store, and this
    # group exists so they can be read on their own, not so they can be
    # hidden from the others.
    "anyFault":        "faults",
    "eStopActive":     "faults",
    "ratePerMin":      "kpi",
    "oeeOverall":      "kpi",
    "uptimePct":       "kpi",
    "totalTimeMin":    "kpi",
    "runTimeMin":      "kpi",
}

# Which counter means which product, and which lane it leaves by.
#
# This is the authoritative production signal, and it is a counter rather than
# a sensor on purpose. The S7 link is polled at 500 ms, so a final-sensor
# pulse (final1/final2/final3, DBX1.2-1.4) that opens and closes between two
# polls is lost with no trace. A counter cannot lose the event: two parts
# completing inside one poll arrive as a step of +2, and the magnitude is
# preserved. What is NOT recoverable is the two individual timestamps, so the
# derived event carries its delta and the page shows it rather than inventing
# one row per part.
#
# Lane-to-colour comes from the TIA tag names and the lane_row labels.
# Lane 3 has no pusher -- green and blue are diverted and metal is the
# straight-through path -- so METAL here means "was not diverted", and a
# vision misread lands in lane 3 and is counted as metal. Stated because the
# event table cannot tell the two apart.
DAQ_PRODUCTION = OrderedDict([
    ("greenCount", {"product": "GREEN", "lane": 1}),
    ("blueCount",  {"product": "BLUE",  "lane": 2}),
    ("metalCount", {"product": "METAL", "lane": 3}),
])

# Tags the derived event view reads for context rather than as events.
# totalCount is NOT a production event source: it moves on every part
# alongside its lane counter, so deriving from both would double every part.
# It is kept as the cross-check -- the three lanes have been verified to sum
# to it exactly.
# Every role is resolved to a tag id here, and the widget matches on that id.
# It never matches a tag by name: the fault and E-stop branches used to do
# that, which meant renaming a tag in this file would have stopped producing
# safety events with nothing failing to say so.
DAQ_EVENT_ROLES = {
    "total":    "totalCount",
    "reject":   "totalFaultCount",
    "target":   "targetCount",
    "done":     "sortingDone",
    "reset":    "resetStats",
    "state":    "machineStatus",
    "fault":    "anyFault",
    "estop":    "eStopActive",
    "material": "materialEmpty",
}

# Value decoding for the table only. The CSV keeps the raw recorded value,
# because a export that quietly substitutes a word for the number it was
# derived from cannot be checked against the PLC.
DAQ_DECODE = {
    "machineStatus": {"0": "IDLE", "1": "RUNNING", "2": "FAULT",
                      "3": "E-STOP"},
    # Both are read as a level, not an edge: the poll sees whatever the bit
    # holds at 500 ms, so TARGET MET means "met when sampled", and CLEAR
    # PULSED means the reset bit was still raised when sampled. A pulse
    # shorter than the poll leaves no row at all, which is why neither word
    # claims to count resets or completions.
    "sortingDone": {"0": "NOT MET", "1": "TARGET MET"},
    "resetStats":  {"0": "IDLE", "1": "CLEAR PULSED"},
}


def daq_logged():
    """Every logged tag, in a fixed order, with its mode.

    A name that exists in neither TAGS nor INTERNAL is skipped rather than
    enabled: oeeOverall is an internal tag only while OEE_SOURCE is "fuxa",
    and turning OEE off must not leave DAQ pointing at a tag that is not
    there. daq_skipped() reports what was dropped so main() can say so.
    """
    out = OrderedDict()
    for name in DAQ_ONCHANGE:
        if known_tag(name):
            out[name] = ("onchange", 0)
    for name in sorted(DAQ_SAMPLED):
        if known_tag(name):
            out[name] = ("sampled", DAQ_SAMPLED[name])
    return out


def daq_skipped():
    """Logged names that no tag provides under the current configuration."""
    return [n for n in list(DAQ_ONCHANGE) + sorted(DAQ_SAMPLED)
            if not known_tag(n)]


def daq_block(name):
    """The `daq` member FUXA stores against a tag.

    Every tag carries one; only the logged set has `enabled` true. Keeping the
    shape identical for all tags means a tag moving in or out of the logged
    set is a two-field diff, not a structural one.
    """
    if name in DAQ_ONCHANGE and known_tag(name):
        return {"enabled": True, "changed": True, "interval": 0,
                "restored": False}
    if name in DAQ_SAMPLED and known_tag(name):
        return {"enabled": True, "changed": False,
                "interval": DAQ_SAMPLED[name], "restored": False}
    return {"enabled": False, "changed": True, "interval": 60,
            "restored": False}


def daq_manifest():
    """The tag list the Data Log widget is built against.

    Emitted into the widget at install time so the page never has to guess a
    tag id, and so this file stays the single place the logged set is
    declared.
    """
    out = []
    for name, (mode, interval) in daq_logged().items():
        category, unit = DAQ_CATEGORY.get(name, ("", ""))
        out.append({
            "id": "t_" + name,
            "name": name,
            "mode": mode,
            "interval": interval,
            "category": category,
            "group": DAQ_GROUP.get(name, ""),
            "unit": unit,
            "decode": DAQ_DECODE.get(name, {}),
            "boolean": TAGS.get(name, (None, None))[0] == "Bool",
            "heartbeat": name == DAQ_HEARTBEAT,
        })
    return out


def daq_event_manifest():
    """What the derived event view needs to know, built from the same dicts.

    The widget derives events; it does not decide what a tag means. Emitting
    this keeps the lane mapping and the role names declared in exactly one
    place, next to the tag table they came from.

    A role whose tag is not logged is emitted as null rather than omitted, so
    the page can say which context is missing instead of silently dropping a
    column -- that is how a batch with no recorded target gets reported as
    unknown rather than as not-met.
    """
    logged = daq_logged()
    return {
        "groups": [{"key": k, "label": v} for k, v in DAQ_GROUPS.items()],
        "production": [
            {"name": n, "id": "t_" + n, "product": d["product"],
             "lane": d["lane"], "logged": n in logged}
            for n, d in DAQ_PRODUCTION.items()
        ],
        "roles": {
            role: ("t_" + n if n in logged else None)
            for role, n in DAQ_EVENT_ROLES.items()
        },
        "roleNames": {
            role: (n if n in logged else None)
            for role, n in DAQ_EVENT_ROLES.items()
        },
        "pollMs": 500,
    }


def pct_ready():
    """True when the PLC itself publishes the three lane percentages."""
    return all(PCT.values())


def lane_pct(name):
    """The tag carrying a lane's percentage of target, or None.

    Either the PLC's member or FUXA's computed one -- the two are never both
    present, and the view does not care which it is bound to.
    """
    if pct_ready() or OEE_SOURCE == "fuxa":
        return name
    return None


def oee_ready():
    if OEE_SOURCE == "fuxa":
        return True
    return OEE_SOURCE == "plc" and all(OEE.values())


def known_tag(name):
    return name in TAGS or name in INTERNAL


def _kind_of(addr):
    return "DInt" if addr.startswith("DBD") else "Int"


def tag_table():
    """name -> (type, full address). Order is stable so diffs stay readable."""
    out = OrderedDict()
    for name, addr in BOOLS:
        out[name] = ("Bool", "DB1." + addr)
    for name, addr in DINTS:
        out[name] = ("DInt", "DB1." + addr)
    for name, addr in INTS:
        out[name] = ("Int", "DB1." + addr)
    if pct_ready():
        for name in ("greenPct", "bluePct", "metalPct"):
            out[name] = (_kind_of(PCT[name]), "DB1." + PCT[name])
    if OEE_SOURCE == "plc" and all(OEE.values()):
        for name in ("oeeOverall", "oeeAvailability", "oeePerformance",
                     "oeeQuality"):
            out[name] = (_kind_of(OEE[name]), "DB1." + OEE[name])
    return out


TAGS = tag_table()


def assert_tag_map_sane():
    """Cheap self-check. Catches a transcription slip, not a wrong address."""
    seen = {}
    for name, (ttype, addr) in TAGS.items():
        if addr in seen:
            raise SystemExit(
                "address %s used by both %s and %s" % (addr, seen[addr], name))
        seen[addr] = name
        body = addr.split(".", 1)[1]
        if ttype in ("DInt", "Int") and int(body[3:]) % 2:
            raise SystemExit(
                "%s at %s is %s on an odd byte -- illegal in a non-optimized "
                "DB" % (name, addr, ttype))
    for name in sorted(WRITABLE):
        if name not in TAGS:
            raise SystemExit("WRITABLE names %s, which is not a tag" % name)
    for name in DAQ_ONCHANGE:
        if name not in TAGS:
            raise SystemExit(
                "DAQ logs %s on change, but it is not a PLC tag" % name)
    overlap = set(DAQ_ONCHANGE) & set(DAQ_SAMPLED)
    if overlap:
        raise SystemExit(
            "%s is both on-change and sampled -- pick one"
            % ", ".join(sorted(overlap)))


# --------------------------------------------------------------------------
# FUXA binding
# --------------------------------------------------------------------------
SVG_BINDABLE = ("rect", "line", "path", "circle", "ellipse", "text")


def shape_type(svg_tag):
    """The item type FUXA expects for a plain bound shape.

    Verified against the shipped front end, which derives the type from the
    element itself:

        svgTagToType = ["rect","line","path","circle","ellipse","text"]
        ... p = "svg-ext-shapes-" + element.tagName.toLowerCase()

    The suffix is the SVG element name, NOT the PLC tag name. Getting this
    wrong fails quietly and asymmetrically: `ranges` are applied by element id
    regardless, so the screen colours itself correctly and looks healthy, while
    no event handler is attached and every button silently does nothing.
    """
    if svg_tag not in SVG_BINDABLE:
        raise SystemExit("%r is not a bindable SVG element" % svg_tag)
    return "svg-ext-shapes-" + svg_tag


# Momentary pushbutton. mouseout releases as well as mouseup, because a press
# that slides off the rect before release never fires the element's mouseup --
# the bit would latch TRUE indefinitely. The PLC ORs the hmi* bits with the
# physical switches, so a latched hmiStart is a permanently asserted start
# request fighting the physical stop. mouseout is in 1.3.4's supported trigger
# list alongside click/dblclick/mousedown/mouseup/mouseover/enter/select.
MOMENTARY = [
    {"type": "mousedown", "action": "onSetValue", "actparam": "1"},
    {"type": "mouseup", "action": "onSetValue", "actparam": "0"},
    {"type": "mouseout", "action": "onSetValue", "actparam": "0"},
]


def rng(lo, hi, color, stroke=None):
    return {"type": "range", "min": lo, "max": hi,
            "color": color, "stroke": stroke if stroke else color}


class View:
    """Accumulates SVG markup and the parallel FUXA item dictionary."""

    def __init__(self):
        self.svg = []
        self.defs = []
        self.items = OrderedDict()
        self._kind = {}
        self._n = 0

    def eid(self, stem):
        self._n += 1
        return "%s_%d" % (stem, self._n)

    # -- binding -----------------------------------------------------------
    def bind(self, eid, tag, ranges, events=None, actions=None):
        if not known_tag(tag):
            raise SystemExit("bind to unknown tag %r" % tag)
        if eid not in self._kind:
            raise SystemExit("bind to %r, which no primitive created" % eid)
        writes = {"onSetValue", "onToggleValue", "onSetInput"}
        if events and any(e.get("action") in writes for e in events)                 and tag not in WRITABLE:
            raise SystemExit(
                "refusing to attach a write event to %r -- not in WRITABLE"
                % tag)
        self.items[eid] = {
            "id": eid,
            "type": shape_type(self._kind[eid]),
            "property": {
                "variableId": "t_" + tag,
                "ranges": ranges,
                "actions": actions if actions else [],
                "events": events if events else [],
            },
        }

    def only_at(self, eid, tag, match, hi=999999):
        """Put the element in the DOM only while `tag` equals `match`.

        FUXA's show/hide actions call SVG.js show()/hide(), which set the
        element's `display`. That is real visibility.

        The earlier approach here painted an inactive element the same colour
        as its background. It looked identical in a flat screenshot and was
        wrong: text antialiasing still renders edge pixels that do not match
        the fill, so four status words stacked at one coordinate smeared into
        an unreadable grey scribble on the live screen. Colour is not
        visibility. Only `display` is.
        """
        ref = "t_" + tag
        acts = [{"type": "show", "variableId": ref, "options": {},
                 "range": {"min": match, "max": match}}]
        if match > 0:
            acts.append({"type": "hide", "variableId": ref, "options": {},
                         "range": {"min": 0, "max": match - 1}})
        acts.append({"type": "hide", "variableId": ref, "options": {},
                     "range": {"min": match + 1, "max": hi}})
        self.bind(eid, tag, [], actions=acts)
        return eid

    # -- primitives --------------------------------------------------------
    def rect(self, x, y, w, h, fill, stroke=None, rx=0, eid=None, extra="",
             sw=1):
        eid = eid or self.eid("r")
        s = ' stroke="%s" stroke-width="%g"' % (stroke, sw) if stroke else ""
        self.svg.append(
            '<rect id="%s" type="svg-ext-shapes-rect" x="%g" y="%g" '
            'width="%g" height="%g" rx="%g" fill="%s"%s%s/>'
            % (eid, x, y, w, h, rx, fill, s, extra))
        self._kind[eid] = "rect"
        return eid

    def circle(self, cx, cy, r, fill, stroke=None, eid=None, sw=1):
        eid = eid or self.eid("c")
        s = ' stroke="%s" stroke-width="%g"' % (stroke, sw) if stroke else ""
        self.svg.append(
            '<circle id="%s" type="svg-ext-shapes-circle" cx="%g" cy="%g" '
            'r="%g" fill="%s"%s/>' % (eid, cx, cy, r, fill, s))
        self._kind[eid] = "circle"
        return eid

    def text(self, x, y, label, size=9, fill=TEXT, anchor="start", eid=None,
             extra="", weight="bold"):
        eid = eid or self.eid("t")
        label = (str(label).replace("&", "&amp;").replace("<", "&lt;")
                 .replace(">", "&gt;"))
        self.svg.append(
            '<text id="%s" type="svg-ext-shapes-text" x="%g" y="%g" '
            'font-family="%s" font-weight="%s" font-size="%g" fill="%s" '
            'text-anchor="%s"%s>%s</text>'
            % (eid, x, y, FONT, weight, size, fill, anchor, extra, label))
        self._kind[eid] = "text"
        return eid

    def value(self, x, y, tag, size=14, fill=TEXT, anchor="middle", suffix="",
              suffix_size=8, extra=""):
        """A live numeric readout. FUXA replaces the placeholder at runtime."""
        if not known_tag(tag):
            raise SystemExit("value on unknown tag %r" % tag)
        eid = self.eid("VAL")
        self.svg.append(
            '<g id="%s" type="svg-ext-value"%s><text x="%g" y="%g" '
            'font-family="%s" font-weight="bold" font-size="%g" fill="%s" '
            'text-anchor="%s" data-maxchars="%d" data-item="%s">##</text>'
            '</g>'
            % (eid, extra, x, y, FONT, size, fill, anchor,
               MAX_CHARS.get(tag, 4), eid))
        self.items[eid] = {
            "id": eid,
            "type": "svg-ext-value",
            "property": {
                "variableId": "t_" + tag,
                "ranges": [], "actions": [], "events": [],
            },
        }
        if suffix:
            self.text(x + 3, y, suffix, size=suffix_size, fill=TEXT_DIM,
                      anchor="start")
        return eid

    # -- composites --------------------------------------------------------
    def word(self, x, y, label, tag, match, color, size=9, anchor="start"):
        """One word of a multi-word readout, shown only at its own value.

        Starts hidden in the markup so the screen is correct before the first
        poll arrives, then FUXA's show/hide actions toggle `display`.
        """
        eid = self.text(x, y, label, size=size, fill=color, anchor=anchor,
                        extra=' style="display:none"')
        return self.only_at(eid, tag, match)

    def lamp(self, cx, cy, r, tag, on_color, behind=PANEL):
        """Discrete indicator. Dark outline always; fill only when active."""
        eid = self.circle(cx, cy, r, behind, EDGE)
        self.bind(eid, tag, [rng(0, 0, behind, EDGE),
                             rng(1, 1, on_color, EDGE)])
        return eid

    def button(self, x, y, w, h, label, tag, size=11, accent=None):
        """Momentary pushbutton: 1 on mousedown, 0 on mouseup.

        Grey by default. ISA-101 keeps pushbuttons neutral; only STOP carries
        colour, because stopping is the safety action.
        """
        base = accent if accent else CARD
        pressed = TEXT_DIM if not accent else "#8a1414"
        eid = self.rect(x, y, w, h, base, EDGE, rx=2,
                        extra=' style="cursor:pointer"', sw=1.5)
        self.bind(eid, tag, [rng(0, 0, base, EDGE), rng(1, 1, pressed, EDGE)],
                  events=MOMENTARY)
        self.text(x + w / 2.0, y + h / 2.0 + size * 0.36, label, size=size,
                  fill=WHITE if accent else TEXT, anchor="middle",
                  extra=' pointer-events="none"')
        return eid

    def bar(self, x, y, w, h, n, tag, step, fill=BAR_FILL):
        """An n-segment bar. Segment k lights at k*step."""
        seg = (w - (n - 1) * 1.5) / float(n)
        for k in range(1, n + 1):
            sid = self.rect(x + (k - 1) * (seg + 1.5), y, seg, h,
                            BAR_EMPTY, EDGE, rx=0)
            self.bind(sid, tag, [rng(0, k * step - 1, BAR_EMPTY, EDGE),
                                 rng(k * step, 999999, fill, EDGE)])

    def dashes(self, x, y, w, h, n):
        """An empty bar, for a figure the PLC does not supply yet."""
        seg = (w - (n - 1) * 1.5) / float(n)
        for k in range(n):
            self.rect(x + k * (seg + 1.5), y, seg, h, BAR_EMPTY, EDGE)

    def arc(self, cx, cy, r, tag, lit, track, ink, dim, size=34):
        """A segmented arc for one percentage, in the colours passed in.

        Same mechanism as the mimic's gauge and for the same reason: FUXA
        cannot rotate a needle from a value, so an analogue read has to come
        from twenty wedges, each lit from its own threshold upward through
        `ranges`. Unlike that one this takes its palette from the caller,
        because the view it serves is dark and the mimic is not.
        """
        n, sweep, a0 = 20, 250.0, 145.0
        seg = sweep / n
        for k in range(n):
            d = _wedge(cx, cy, r, r - 11, a0 + k * seg,
                       a0 + (k + 1) * seg - 1.6)
            gid = self.eid("pa")
            self.svg.append('<path id="%s" type="svg-ext-shapes-path" '
                            'd="%s" fill="%s"/>' % (gid, d, track))
            self._kind[gid] = "path"
            thr = int(round((k + 1) * (100.0 / n)))
            self.bind(gid, tag, [rng(0, thr - 1, track, track),
                                 rng(thr, 999999, lit, lit)])
        self.value(cx - 6, cy + 12, tag, size=size, fill=ink, anchor="middle")
        self.text(cx - 6 + (MAX_CHARS.get(tag, 3) * CHAR_EM * size) / 2.0 + 4,
                  cy + 12, "%", size=14, fill=dim)

    def kpi(self, x, y, w, h, label, tag, suffix="", size=17):
        self.rect(x, y, w, h, CARD, EDGE)
        head = "%s  %s" % (label, suffix.strip("/")) if suffix else label
        self.text(x + 5, y + 10, head.upper(), size=8, fill=TEXT_DIM)
        self.value(x + w / 2.0, y + h - 5, tag, size=size - 1, fill=TEXT,
                   anchor="middle")

    def oee_tile(self, x, y, w, h, label, key, big=False,
                 pct=True, gate=None):
        """One OEE figure. Reads '- -' until the PLC supplies it.

        `gate` names a tag that must be non-zero for the figure to mean
        anything. GOOD PARTS is the case this exists for: quality is
        (made - rejected) / made, which is not 0% when nothing has been
        made, it is undefined. The idle screen was reporting 0% good, which
        is a claim about parts that do not exist. With a gate the tile shows
        the figure while there is output and '- -' when there is none.
        """
        self.rect(x, y, w, h, CARD, EDGE)
        self.text(x + 6, y + 12, label, size=9 if big else 8, fill=TEXT_DIM)
        vy = y + h - 18
        if gate:
            # Both renderings are drawn; show/hide picks one at runtime.
            did = self.text(x + w / 2.0, vy, "- -", size=26 if big else 19,
                            fill="#6e6e6e", anchor="middle",
                            extra=' style="display:none"')
            self.only_at(did, gate, 0)
            vid = self.value(x + w / 2.0, vy, key, size=22 if big else 18,
                             fill=TEXT, anchor="middle",
                             extra=' style="display:none"')
            # A value element registers its own item, so its visibility is
            # set on that item rather than through bind(), which would be a
            # second registration of the same id.
            self.items[vid]["property"]["actions"] = [
                {"type": "hide", "variableId": "t_" + gate, "options": {},
                 "range": {"min": 0, "max": 0}},
                {"type": "show", "variableId": "t_" + gate, "options": {},
                 "range": {"min": 1, "max": 999999}}]
            pid = self.text(x + w / 2.0 + (32 if big else 24), vy, "%",
                            size=11 if big else 9, fill=TEXT_DIM,
                            extra=' style="display:none"')
            self.bind(pid, gate, [], actions=[
                {"type": "hide", "variableId": "t_" + gate, "options": {},
                 "range": {"min": 0, "max": 0}},
                {"type": "show", "variableId": "t_" + gate, "options": {},
                 "range": {"min": 1, "max": 999999}}])
            self.bar(x + 6, y + h - 10, w - 12, 6, 10, key, 10)
            return
        if not pct:
            # Reported by the PLC as a number, not a proportion. A bar would
            # need a full-scale value nobody has defined, so there is none.
            self.value(x + w / 2.0, vy + 4, key, size=22 if big else 20,
                       fill=TEXT, anchor="middle")
        elif oee_ready():
            self.value(x + w / 2.0, vy, key, size=22 if big else 18,
                       fill=TEXT, anchor="middle")
            self.text(x + w / 2.0 + (32 if big else 24), vy, "%",
                      size=11 if big else 9, fill=TEXT_DIM)
            self.bar(x + 6, y + h - 10, w - 12, 6, 10, key, 10)
        else:
            self.text(x + w / 2.0, vy, "- -", size=26 if big else 19,
                      fill="#6e6e6e", anchor="middle")
            self.dashes(x + 6, y + h - 13, w - 12, 7, 10)

    def link(self, x, y, w, h, label, url, size=8):
        """Opens one of FUXA's own pages. `onOpenTab` is a verified action."""
        eid = self.rect(x, y, w, h, CARD, EDGE, rx=2,
                        extra=' style="cursor:pointer"')
        self.items[eid] = {
            "id": eid, "type": shape_type("rect"),
            "property": {"variableId": "t_run", "ranges": [], "actions": [],
                         "events": [{"type": "click", "action": "onOpenTab",
                                     "actparam": url,
                                     "actoptions": {"variablesMapping": [],
                                                    "sourceDeviceId": "",
                                                    "newTab": True}}]}}
        self.text(x + w / 2.0, y + h / 2.0 + 3, label, size=size, fill=TEXT,
                  anchor="middle", extra=' pointer-events="none"')
        return eid

    def nav_flat(self, x, y, w, h, label, target_view, current):
        """View toggle. `onpage` is a verified 1.3.4 action and writes no tag."""
        on = target_view == current
        eid = self.rect(x, y, w, h, TEXT if on else CARD, EDGE, rx=2,
                        extra='' if on else ' style="cursor:pointer"')
        if not on:
            self.items[eid] = {
                "id": eid, "type": shape_type("rect"),
                "property": {"variableId": "t_run", "ranges": [],
                             "actions": [],
                             "events": [{
                                 "type": "click", "action": "onpage",
                                 "actparam": target_view,
                                 # loadPage() reads actoptions.sourceDeviceId
                                 # without optional chaining, so omitting this
                                 # throws and the click silently does nothing.
                                 "actoptions": {"variablesMapping": [],
                                                "sourceDeviceId": "",
                                                "scaleMode": "stretch"}}]}}
        self.text(x + w / 2.0, y + h / 2.0 + 3, label, size=8,
                  fill=CARD if on else TEXT_DIM, anchor="middle",
                  extra=' pointer-events="none"')

    def alarm_chip(self, x, y, w, label, tag, color):
        """Present only while its condition is active.

        Chip text is white on the dark signals and near-black on the light
        ones: white on YELLOW measures 1.9:1, which is a smudge, not a label.
        """
        ink = TEXT if color in (YELLOW, AMBER) else WHITE
        cid = self.rect(x, y, w, 15, color, color, rx=2,
                        extra=' style="display:none"')
        self.only_at(cid, tag, 1)
        tid = self.text(x + w / 2.0, y + 11, label, size=8, fill=ink,
                        anchor="middle",
                        extra=' pointer-events="none" style="display:none"')
        self.only_at(tid, tag, 1)

    def conveyor(self, x, y, w, h, out_tag, anim_tag, flow):
        """A belt that darkens while running, with arrows that chase.

        `flow` is "left" or "down" -- the direction material travels, which is
        also the direction the dark arrow moves as the Anim tag increments.
        Anim is 0 when the conveyor is off and 1..4 while it runs.
        """
        eid = self.rect(x, y, w, h, EQUIP, EQUIP_EDGE)
        self.bind(eid, out_tag, [rng(0, 0, EQUIP, EQUIP_EDGE),
                                 rng(1, 1, EQUIP_RUN, EQUIP_EDGE)])
        span = w if flow == "left" else h
        n = max(4, int(span // 26))
        step = span / float(n)
        for i in range(n):
            if flow == "left":
                px = x + i * step + (step - 7) / 2.0
                pts = "%g,%g %g,%g %g,%g" % (px + 7, y + 2.5,
                                             px + 7, y + h - 2.5,
                                             px, y + h / 2.0)
                frame = ((n - 1 - i) % 4) + 1
            else:
                py = y + i * step + (step - 7) / 2.0
                pts = "%g,%g %g,%g %g,%g" % (x + 2.5, py,
                                             x + w - 2.5, py,
                                             x + w / 2.0, py + 7)
                frame = (i % 4) + 1
            aid = self.eid("arw")
            self.svg.append(
                '<path id="%s" type="svg-ext-shapes-path" d="M %s Z" '
                'fill="%s"/>' % (aid, pts, ARROW_DIM))
            self._kind[aid] = "path"
            ranges = [rng(0, max(0, frame - 1), ARROW_DIM, ARROW_DIM),
                      rng(frame, frame, ARROW, ARROW)]
            if frame < 4:
                ranges.append(rng(frame + 1, 4, ARROW_DIM, ARROW_DIM))
            self.bind(aid, anim_tag, ranges)
        return eid

    def sensor(self, cx, cy, tag, label):
        eid = self.circle(cx, cy, 3.5, PANEL, EQUIP_EDGE)
        self.bind(eid, tag, [rng(0, 0, PANEL, EQUIP_EDGE),
                             rng(1, 1, SENSOR_ON, EQUIP_EDGE)])
        self.text(cx + 7, cy + 3, label, size=8, fill=TEXT_DIM, weight="normal")

    def pusher(self, x, y, state_tag, label):
        """Rod points down, into the lane below the main belt."""
        self.rect(x, y, 24, 10, EQUIP, EQUIP_EDGE)
        self.rect(x + 8, y + 10, 8, 7, EQUIP, EQUIP_EDGE)
        rod = self.rect(x + 8, y + 10, 8, 18, EQUIP_RUN, EQUIP_EDGE,
                        extra=' style="display:none"')
        self.only_at(rod, state_tag, 2)
        self.text(x + 12, y - 3, label, size=8, fill=TEXT_DIM, anchor="middle")
        wx, wy = x - 3, y + 8
        for val, word in ((0, "HOME"), (1, "MOVING"), (2, "EXTENDED")):
            self.word(wx, wy, word, state_tag, val, TEXT_DIM, size=8,
                      anchor="end")

    def vision(self, x, y, tag, label):
        """0 nothing, 1 BLUE, 4 GREEN, 7 METAL. 2/3/5/6 are not valid."""
        self.rect(x, y, 40, 16, CARD, EDGE)
        self.text(x + 20, y - 3, label, size=8, fill=TEXT_DIM, anchor="middle")
        for val, word in ((0, "--"), (1, "BLUE"), (4, "GREEN"), (7, "METAL")):
            self.word(x + 20, y + 11, word, tag, val, TEXT, size=8,
                      anchor="middle")

    def lane_row(self, x, y, w, h, name, swatch, count_tag, full_tag,
                 fault_tag, reset_tag, pct_tag=None):
        self.rect(x, y, w, h, CARD, EDGE)
        self.rect(x + 5, y + h / 2.0 - 5, 10, 10, swatch, EDGE)
        self.text(x + 21, y + h / 2.0 + 3.5, name, size=9, fill=TEXT)

        # The count sits clear of the lane name at its WIDEST, not at the
        # two digits it happened to show while this was being drawn.
        self.value(x + 142, y + h / 2.0 + 5, count_tag, size=15, fill=TEXT,
                   anchor="end")
        self.text(x + 146, y + h / 2.0 + 4, "/", size=9, fill=TEXT_DIM)
        self.value(x + 154, y + h / 2.0 + 4, "targetCount", size=9,
                   fill=TEXT_DIM, anchor="start")
        if not pct_tag:
            # The bar counts parts against a fixed 50 while the number beside
            # it counts against the live target. Say which, rather than
            # letting a reader assume they agree.
            self.text(x + 180, y + h / 2.0 + 4, "BAR /50", size=8,
                      fill=TEXT_DIM, anchor="end")

        # Bound to the PLC's percent tag when it exists, so the bar follows
        # targetCount. Without it the bar counts parts against a fixed 50.
        self.bar(x + 190, y + h / 2.0 - 5, 150, 10, 10,
                 pct_tag if pct_tag else count_tag, 10 if pct_tag else 5)

        self.word(x + 352, y + h / 2.0 + 3.5, "FULL", full_tag, 1,
                  YELLOW_INK, size=8)
        self.word(x + 388, y + h / 2.0 + 3.5, "FAULT", fault_tag, 1,
                  RED_INK, size=8)
        self.button(x + w - 58, y + 4, 53, h - 8, "RESET", reset_tag, size=8)


# --------------------------------------------------------------------------
# The shared status band
#
# One band, one field order, one geometry, on all four views:
#
#     TITLE | LINK <dot> <state> | STATE <word> | MODE <word> |
#     TARGET <n> | <view extras> | HI-PERF MIMIC HISTORY DATA LOG
#
# It is specified once in design units (the 800x480 grid) and drawn at a
# scale factor: 1.0 on the two views that are themselves scaled 1.6 by their
# document wrapper, and 1.6 on the two full-size views that host an HTML
# page. Every band therefore renders at the same 35 px height with the same
# type sizes and the same field positions, whichever view you are on.
#
# Before this existed the four headers carried four different field sets at
# three different heights, and History and Data Log told you neither the
# machine state nor the mode nor the target -- so a reader looking at a log
# could not see whether the line was running while they read it.
#
# Root keeps its nine-chip alarm strip ABOVE this band. It is the only view
# with one, and equalising total header height by deleting it would cost the
# operator screen its fastest indicator to make two table views tidier.
BAND_H = 22                 # design units; 35 px rendered at either scale
# Slots are sized from the real advance width of Arial Bold capitals (0.67
# em per character), not from the 0.60 the layout check used to assume. At
# 0.60 the STATE slot looked 8 units clear of the MODE label and was 3 -- and
# 3 design units is 5 rendered pixels, which is what "RUNNING MODE" running
# together looked like on the live screen.
BAND_FIELDS = {
    "title":  (8, 11),      # x, font size
    "link":   (150, 180, 192),
    "state":  (240, 276),
    "mode":   (334, 366),
    "target": (418, 460),
    "extras": 496,          # ... to 620, drawn by the view
    "nav":    628,
}
# Five destinations in 147 units of button and four 4-unit gaps: 628..791,
# which leaves Root's stack-and-siren block its slot -- that ends at 607, and
# it is the widest extras any view draws. Making room for the fifth button
# cost two labels their full words: HISTORY and DATA LOG are HIST and LOG,
# the views themselves are still named in the slide-over menu. Each width is
# its text at 0.67 em per character plus 4 units of padding.
NAV_SPEC = [("HI-PERF", 42), ("MIMIC", 31), ("PERF", 26),
            ("HIST", 26), ("LOG", 22)]
NAV_GAP = 4


def nav_targets():
    """Label, width and target id for each toggle, in fixed order."""
    return list(zip([n for n, _ in NAV_SPEC],
                    [w for _, w in NAV_SPEC],
                    [VIEW_ID, TRAD_ID, PERF_ID, HIST_ID, LOG_ID]))


def nav_row(v, pal, u, y0, current):
    """The five view toggles, right-aligned in the band."""
    x = BAND_FIELDS["nav"]
    for label, w, target in nav_targets():
        on = target == current
        eid = v.rect(x * u, (y0 + 4) * u, w * u, 14 * u,
                     pal["ink"] if on else pal["card"], pal["edge"], rx=2 * u,
                     extra='' if on else ' style="cursor:pointer"')
        if not on:
            v.items[eid] = {
                "id": eid, "type": shape_type("rect"),
                "property": {
                    "variableId": "t_run", "ranges": [], "actions": [],
                    "events": [{
                        "type": "click", "action": "onpage",
                        "actparam": target,
                        # loadPage() reads actoptions.sourceDeviceId without
                        # optional chaining, so omitting this throws and the
                        # click silently does nothing.
                        "actoptions": {"variablesMapping": [],
                                       "sourceDeviceId": "",
                                       "scaleMode": "stretch"}}]}}
        v.text((x + w / 2.0) * u, (y0 + 14.5) * u, label, size=8 * u,
               fill=pal["card"] if on else pal["dim"], anchor="middle",
               extra=' pointer-events="none"')
        x += w + NAV_GAP


def status_band(v, pal, u, y0, current, title):
    """Draw the band. Returns the design-unit x where view extras may start."""
    v.rect(0, y0 * u, DESIGN_W * u, BAND_H * u, pal["panel"], pal["edge"])

    tx, tsize = BAND_FIELDS["title"]
    v.text(tx * u, (y0 + 15) * u, title, size=tsize * u, fill=pal["ink"])

    lx, dx, wx = BAND_FIELDS["link"]
    v.text(lx * u, (y0 + 15) * u, "LINK", size=8 * u, fill=pal["dim"])
    did = v.circle(dx * u, (y0 + 11) * u, 5 * u, pal["bad"], pal["edge_dot"])
    v.bind(did, "plcLink", [rng(0, 0, pal["bad"], pal["edge_dot"]),
                            rng(1, 3, pal["warn"], pal["edge_dot"]),
                            rng(4, 99, pal["ok"], pal["edge_dot"])])
    for value, word, ink in ((0, "LOST", pal["ink_bad"]),
                             (3, "STALE", pal["ink_warn"]),
                             (5, "LIVE", pal["ink_ok"])):
        v.word(wx * u, (y0 + 15) * u, word, "plcLink", value, ink, size=10 * u)

    sx, svx = BAND_FIELDS["state"]
    v.text(sx * u, (y0 + 15) * u, "STATE", size=8 * u, fill=pal["dim"])
    for value, word, ink in ((0, "IDLE", pal["ink_idle"]),
                             (1, "RUNNING", pal["ink_run"]),
                             (2, "FAULT", pal["ink_bad"]),
                             (3, "E-STOP", pal["ink_bad"]),
                             (4, "UNKNOWN", pal["ink_bad"])):
        v.word(svx * u, (y0 + 15) * u, word, "machineStatus", value, ink,
               size=10 * u)

    mx, mvx = BAND_FIELDS["mode"]
    v.text(mx * u, (y0 + 15) * u, "MODE", size=8 * u, fill=pal["dim"])
    v.word(mvx * u, (y0 + 15) * u, "MANUAL", "modeAuto", 0, pal["ink_warn"],
           size=10 * u)
    v.word(mvx * u, (y0 + 15) * u, "AUTO", "modeAuto", 1, pal["ink"],
           size=10 * u)

    gx, gvx = BAND_FIELDS["target"]
    v.text(gx * u, (y0 + 15) * u, "TARGET", size=8 * u, fill=pal["dim"])
    v.value(gvx * u, (y0 + 15) * u, "targetCount", size=10 * u,
            fill=pal["ink"], anchor="start")

    nav_row(v, pal, u, y0, current)
    return BAND_FIELDS["extras"]


# The two palettes the band is drawn in. The hues differ because the two
# visual worlds differ, by design (DESIGN.md); the geometry does not.
ISA_BAND_PAL = {
    "panel": PANEL, "card": CARD, "edge": EDGE, "edge_dot": EDGE,
    "ink": TEXT, "dim": TEXT_DIM,
    "bad": RED, "warn": AMBER, "ok": EQUIP_RUN,
    "ink_bad": RED_INK, "ink_warn": AMBER_INK, "ink_ok": TEXT,
    "ink_idle": TEXT, "ink_run": TEXT,
}


# --------------------------------------------------------------------------
# the screen
# --------------------------------------------------------------------------
def build_view():
    v = View()
    v.rect(0, 0, DESIGN_W, DESIGN_H, BG)

    # ---- alarm strip ---------------------------------------------------
    # Colour appears here first and most often. Everything else on the screen
    # stays grey so that anything lit in this strip draws the eye immediately.
    v.rect(0, 0, DESIGN_W, 26, PANEL, EDGE)
    v.text(8, 17, "ACTIVE ALARMS", size=8, fill=TEXT_DIM)
    alarms = [
        ("E-STOP",       "eStopActive",   RED),
        ("LANE 1 FAULT", "greenFault",    RED),
        ("LANE 2 FAULT", "blueFault",     RED),
        ("LANE 3 FAULT", "metalFault",    RED),
        ("NO MATERIAL",  "materialEmpty", AMBER),
        ("LANE 1 FULL",  "greenFull",     YELLOW),
        ("LANE 2 FULL",  "blueFull",      YELLOW),
        ("LANE 3 FULL",  "metalFull",     YELLOW),
        ("TARGET MET",   "sortingDone",   BLUE),
    ]
    cx = 86
    for label, tag, color in alarms:
        v.alarm_chip(cx, 5, 72, label, tag, color)
        cx += 76

    # ---- status band ---------------------------------------------------
    # Shared with every other view: same fields, same order, same geometry.
    # Field slots are wide enough for their LONGEST value, not for the value
    # that happened to be on screen when it was drawn -- TARGET's readout
    # once ran into the STACK label and rendered "50ACK", because a runtime
    # placeholder shows nothing about how wide it will really be.
    status_band(v, ISA_BAND_PAL, 1.0, 28, VIEW_ID, "COLOUR SORTING LINE")

    # Root's extras: the stack lamp and the siren, in the slot the band
    # leaves between TARGET and the navigation.
    v.text(520, 43, "STACK", size=8, fill=TEXT_DIM, anchor="end")
    v.lamp(530, 39, 5, "stackGreen", EQUIP_RUN)
    v.lamp(544, 39, 5, "stackYellow", YELLOW)
    v.lamp(558, 39, 5, "stackRed", RED)
    v.text(592, 43, "SIREN", size=8, fill=TEXT_DIM, anchor="end")
    v.lamp(602, 39, 5, "alarmSiren", RED)

    # ---- process graphic -----------------------------------------------
    # Material flows RIGHT to LEFT: infeed -> main 6 m -> curved -> lane 3,
    # with pusher 1 diverting GREEN into lane 1 and pusher 2 diverting BLUE
    # into lane 2. Both pushers sit above the belt and push downwards.
    v.rect(6, 54, DESIGN_W - 12, 186, PANEL, EDGE)
    v.text(14, 66, "PROCESS", size=8, fill=TEXT_DIM)
    v.text(DESIGN_W - 14, 66, "FLOW: RIGHT TO LEFT", size=8, fill=TEXT_DIM,
           anchor="end")

    by, bh = 96, 12
    v.conveyor(686, by, 96, bh, "outConveyInfeed", "infeedAnim", "left")
    v.text(734, by - 4, "INFEED", size=8, fill=TEXT_DIM, anchor="middle")
    v.conveyor(296, by, 390, bh, "outConvey6m", "mainAnim", "left")
    v.text(350, by + bh + 11, "MAIN CONVEYOR 6 m", size=8, fill=TEXT_DIM,
           anchor="middle")
    v.conveyor(214, by, 82, bh, "outConveyCurved", "curvedAnim", "left")
    v.conveyor(200, by, 14, 56, "outConveyCurved", "curvedAnim", "down")
    v.text(254, by - 4, "CURVED", size=8, fill=TEXT_DIM, anchor="middle")

    v.pusher(592, 68, "pusher1State", "P1")
    v.vision(632, 70, "vision1", "VISION 1")
    v.pusher(432, 68, "pusher2State", "P2")
    v.vision(472, 70, "vision2", "VISION 2")

    lanes = (
        (600, "outLane1", "lane1Anim", "LANE 1  GREEN", "green",
         "entry1", "final1", by + bh, 108),
        (440, "outLane2", "lane2Anim", "LANE 2  BLUE", "blue",
         "entry2", "final2", by + bh, 108),
        (200, "outLane3", "lane3Anim", "LANE 3  METAL", "metal",
         "entry3", "final3", 152, 68),
    )
    for lx, out_tag, anim, label, key, entry, final, top, height in lanes:
        v.conveyor(lx, top, 14, height, out_tag, anim, "down")
        v.sensor(lx + 24, top + 12, entry, "ENTRY")
        v.sensor(lx + 24, top + height - 12, final, "FINAL")
        v.rect(lx - 5, top + height, 24, 8, LANE_ID[key], EDGE)
        v.text(lx + 7, top + height + 19, label, size=8, fill=TEXT_DIM,
               anchor="middle")

    # ---- OEE -----------------------------------------------------------
    # FUXA cannot divide, so every figure here is computed by the PLC. See the
    # OEE dict at the top of this file for the arithmetic and for why the
    # tiles read "- -" rather than guessing.
    v.rect(6, 246, DESIGN_W - 12, 74, PANEL, EDGE)
    if PANEL_MODE == "simple":
        v.text(14, 258, "PRODUCTION", size=8, fill=TEXT_DIM)
        v.text(DESIGN_W - 14, 258,
               "COUNTS AND RATE FROM THE PLC  /  UPTIME MEASURED BY FUXA",
               size=8, fill=TEXT_DIM, anchor="end")
        v.oee_tile(12, 262, 180, 52, "TARGET PROGRESS", "targetPct", big=True)
        v.oee_tile(200, 262, 190, 52, "GOOD PARTS", "goodPct",
                   gate="hasOutput")
        v.oee_tile(398, 262, 190, 52, "UPTIME  (SINCE FUXA START)", "uptimePct")
        # Labelled RATE, matching the mimic view's card. The two views had
        # called one tag two things -- PARTS PER MINUTE here, RATE there --
        # so an operator moving between them had no way to know they were
        # reading the same number. The unit moves into the label because
        # oee_tile has no unit slot and the mimic's 100-unit card cannot
        # hold the words "PARTS PER MINUTE".
        v.oee_tile(596, 262, 192, 52, "RATE  (PARTS/MIN)", "ratePerMin",
                   pct=False)
        if "rateStale" in INTERNAL:
            # Shown only when the figure cannot be current: stopped, nothing
            # counted, rate still non-zero. CLEAR TOTALS does not reset the
            # PLC's rate, so this is the state the screen lands in after it.
            v.word(782, 274, "HELD OVER", "rateStale", 1,
                   AMBER_INK, size=8, anchor="end")
    else:
        v.text(14, 258, "OVERALL EQUIPMENT EFFECTIVENESS", size=8,
               fill=TEXT_DIM)
        v.oee_tile(12, 262, 180, 52, "OEE", "oeeOverall", big=True)
        v.oee_tile(200, 262, 190, 52, "AVAILABILITY", "oeeAvailability")
        v.oee_tile(398, 262, 190, 52, "PERFORMANCE", "oeePerformance")
        v.oee_tile(596, 262, 192, 52, "QUALITY", "oeeQuality")

    # ---- lanes ---------------------------------------------------------
    # Ordered to match the process graphic above, which runs right to left, so
    # lane 3 is leftmost there and topmost here.
    v.lane_row(6, 326, DESIGN_W - 12, 24, "LANE 3  METAL", LANE_ID["metal"],
               "metalCount", "metalFull", "metalFault", "hmiResetMetal",
               lane_pct("metalPct"))
    v.lane_row(6, 352, DESIGN_W - 12, 24, "LANE 2  BLUE", LANE_ID["blue"],
               "blueCount", "blueFull", "blueFault", "hmiResetBlue",
               lane_pct("bluePct"))
    v.lane_row(6, 378, DESIGN_W - 12, 24, "LANE 1  GREEN", LANE_ID["green"],
               "greenCount", "greenFull", "greenFault", "hmiResetGreen",
               lane_pct("greenPct"))

    # ---- controls and production figures --------------------------------
    v.button(6, 410, 92, 30, "START", "hmiStart")
    v.button(104, 410, 92, 30, "STOP", "hmiStop", accent=RED)
    v.button(202, 410, 92, 30, "RESET", "hmiReset")

    # A second RATE is deliberately absent from this row: the RATE tile in
    # the production band above already reports it, and the two showed the
    # same 24.
    v.kpi(300, 410, 94, 30, "TOTAL SORTED", "totalCount", size=15)
    v.kpi(400, 410, 94, 30, "REJECTS", "totalFaultCount", size=15)
    v.kpi(500, 410, 94, 30, "RUN TIME (MIN)", "runMinute", size=15)
    v.kpi(600, 410, 94, 30, "SESSION", "sessionCount", size=15)
    v.kpi(700, 410, 94, 30, "GRAND TOTAL", "grandTotalCount", size=15)

    v.rect(56, 444, 336, 30, PANEL, EDGE)
    v.text(62, 455, "PUSHERS", size=8, fill=TEXT_DIM)
    v.text(62, 468, "P1", size=8, fill=TEXT)
    for val, word in ((0, "HOME"), (1, "MOVING"), (2, "EXTENDED")):
        v.word(80, 468, word, "pusher1State", val, TEXT, size=8)
    v.text(160, 468, "P2", size=8, fill=TEXT)
    for val, word in ((0, "HOME"), (1, "MOVING"), (2, "EXTENDED")):
        v.word(178, 468, word, "pusher2State", val, TEXT, size=8)
    v.text(258, 468, "AUTO STOP ON TARGET", size=8, fill=TEXT_DIM)
    v.word(370, 468, "MET", "sortingDone", 1, BLUE_INK, size=8)

    v.rect(400, 444, 290, 30, PANEL, EDGE)
    v.text(406, 455, "ALARM STRIP", size=8, fill=TEXT_DIM)
    for i, (col, name) in enumerate(((RED, "CRITICAL"),
                                     (AMBER, "NO MATERIAL"),
                                     (YELLOW, "LANE FULL"),
                                     (BLUE, "TARGET MET"))):
        lx = 406 + i * 71
        v.rect(lx, 460, 9, 9, col, EDGE)
        v.text(lx + 12, 468, name, size=8, fill=TEXT_DIM)

    # Deliberately far from RESET and styled unlike it. It used to sit 6 px
    # from the button an operator presses by reflex after every fault, and it
    # destroys grandTotalCount, which is not re-derivable. The mimic view was
    # fixed days ago; this one was left behind.
    v.button(698, 444, 96, 30, "CLEAR TOTALS", "resetStats", size=9)

    return v


# --------------------------------------------------------------------------
# The TRADITIONAL view
#
# A second visual world, not a restyle of the first. Where the ISA-101 screen
# withholds colour so that one lit chip means something, this one is a
# process mimic in the older control-room tradition: steel, gloss, coloured
# product, round gauges. Both are legitimate; they answer different questions.
# The operator screen stays austere and this one carries the plant.
#
# The whole world rests on one constraint, verified against FUXA 1.3.4 rather
# than assumed: a `range` writes a FLAT colour into an element's fill, so any
# element that FUXA drives cannot itself be a gradient -- the first update
# would erase it. Every three-dimensional object here is therefore built as a
# flat bound base with a STATIC gradient sheet laid over it, carrying
# pointer-events="none". The base stays bindable; the sheet supplies the light.
# --------------------------------------------------------------------------
TR_BG       = "#e9ecee"
TR_CARD     = "#ffffff"
TR_EDGE     = "#b9c1c7"
TR_INK      = "#1f2a31"
TR_DIM      = "#5e6a72"
TR_RAIL     = "#7f8a92"

TR_RUN      = "#2f9e52"   # equipment running
TR_IDLE     = "#949ea5"   # equipment stopped
TR_FAULT    = "#c92d2d"
TR_WARN     = "#d98f12"
TR_LAMP_OFF = "#9aa4ab"

TR_GREEN    = "#35a05c"
TR_BLUE     = "#2f6fb5"
TR_METAL    = "#8e979e"

# Same discipline as the hi-perf screen: a hue that works as a FILL on a belt
# or a vessel does not work as TEXT on a light ground. TR_RUN as a word
# measures 2.89:1 on the room colour and TR_WARN 2.24:1 -- decoration, not a
# readout. These are those hues darkened until each clears 4.5:1, so a status
# word stays the same signal and becomes legible.
TR_RUN_INK   = "#23783e"
TR_WARN_INK  = "#8f5e0b"
TR_GREEN_INK = "#287945"
TR_BLUE_INK  = "#2e6cb1"
TR_METAL_INK = "#63696e"
TR_NULL_INK  = "#7e878d"

# The shared status band, in the mimic's palette. Geometry comes from
# status_band(); only the hues differ.
TR_BAND_PAL = {
    "panel": TR_CARD, "card": TR_CARD, "edge": TR_EDGE, "edge_dot": "#5d666d",
    "ink": TR_INK, "dim": TR_DIM,
    "bad": TR_FAULT, "warn": TR_WARN, "ok": TR_RUN,
    "ink_bad": TR_FAULT, "ink_warn": TR_WARN_INK, "ink_ok": TR_RUN_INK,
    "ink_idle": TR_DIM, "ink_run": TR_RUN_INK,
}

TR_DEFS = (
    '<linearGradient id="g_gloss" x1="0" y1="0" x2="0" y2="1">'
    '<stop offset="0%" stop-color="#ffffff" stop-opacity="0.55"/>'
    '<stop offset="38%" stop-color="#ffffff" stop-opacity="0.10"/>'
    '<stop offset="62%" stop-color="#000000" stop-opacity="0.06"/>'
    '<stop offset="100%" stop-color="#000000" stop-opacity="0.32"/>'
    '</linearGradient>'
    '<linearGradient id="g_gloss_h" x1="0" y1="0" x2="1" y2="0">'
    '<stop offset="0%" stop-color="#000000" stop-opacity="0.28"/>'
    '<stop offset="30%" stop-color="#ffffff" stop-opacity="0.42"/>'
    '<stop offset="70%" stop-color="#ffffff" stop-opacity="0.06"/>'
    '<stop offset="100%" stop-color="#000000" stop-opacity="0.30"/>'
    '</linearGradient>'
    '<linearGradient id="g_steel" x1="0" y1="0" x2="0" y2="1">'
    '<stop offset="0%" stop-color="#d7dde1"/>'
    '<stop offset="45%" stop-color="#9aa4ac"/>'
    '<stop offset="100%" stop-color="#5d666d"/>'
    '</linearGradient>'
    '<linearGradient id="g_steel_h" x1="0" y1="0" x2="1" y2="0">'
    '<stop offset="0%" stop-color="#5d666d"/>'
    '<stop offset="35%" stop-color="#d7dde1"/>'
    '<stop offset="100%" stop-color="#6f787f"/>'
    '</linearGradient>'
    '<radialGradient id="g_bulb" cx="35%" cy="30%" r="70%">'
    '<stop offset="0%" stop-color="#ffffff" stop-opacity="0.75"/>'
    '<stop offset="55%" stop-color="#ffffff" stop-opacity="0.08"/>'
    '<stop offset="100%" stop-color="#000000" stop-opacity="0.35"/>'
    '</radialGradient>'
)

TR_CONTRACT = (
    "<!-- DIRECTION CONTRACT (Traditional view)\n"
    "THESIS: a control-room mimic board, not a dashboard. The plant is the\n"
    "  page; panels serve the pipe run. Refuses the KPI-tile grid.\n"
    "OWN-WORLD: brushed steel rails, glossed belts, green running equipment,\n"
    "  white instrument cards with hairline rules, segmented arc gauges.\n"
    "  Colour is continuous, not reserved -- the opposite of the HI-PERF view.\n"
    "STORY: the operator reads material flowing right to left, sees which\n"
    "  diverter is firing, and reads lane fill as a physical level.\n"
    "FIRST VIEWPORT: the full line spans the width at eye level; three\n"
    "  collection hoppers hang beneath it filling like tanks.\n"
    "SIGNATURE: lane fill as a real vessel level, and a chevron chase that\n"
    "  brightens only on the belt that is actually running.\n"
    "-->"
)


def _wedge(cx, cy, r_out, r_in, a0, a1):
    """Annulus wedge path between two angles, degrees, SVG y-down."""
    import math
    def pt(r, a):
        rad = math.radians(a)
        return (cx + r * math.cos(rad), cy + r * math.sin(rad))
    x0, y0 = pt(r_out, a0)
    x1, y1 = pt(r_out, a1)
    x2, y2 = pt(r_in, a1)
    x3, y3 = pt(r_in, a0)
    big = 1 if (a1 - a0) > 180 else 0
    return ("M %.2f %.2f A %.2f %.2f 0 %d 1 %.2f %.2f "
            "L %.2f %.2f A %.2f %.2f 0 %d 0 %.2f %.2f Z"
            % (x0, y0, r_out, r_out, big, x1, y1,
               x2, y2, r_in, r_in, big, x3, y3))


class TradView(View):
    """The traditional world's component vocabulary."""

    def sheet(self, x, y, w, h, rx=0, grad="g_gloss"):
        """A static light sheet. Never bound -- it only supplies depth."""
        self.svg.append(
            '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="url(#%s)"'
            ' pointer-events="none"/>' % (x, y, w, h, rx, grad))

    def plate(self, x, y, w, h, rx=3, grad="g_steel"):
        self.svg.append(
            '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="url(#%s)"'
            ' stroke="%s" stroke-width="0.8"/>' % (x, y, w, h, rx, grad, TR_RAIL))

    # -- conveyors ---------------------------------------------------------
    def belt(self, x, y, w, h, out_tag, anim_tag, flow):
        """Belt as a real object: steel frame, running surface, chevrons.

        The surface carries the run state by going green, which is what the
        older tradition does. The chevron that is lit brightens; the rest sink
        into the belt rather than disappearing, so the chase reads at both
        belt tones instead of inverting when the belt starts.
        """
        self.plate(x - 3, y - 3, w + 6, h + 6, rx=3)
        base = self.rect(x, y, w, h, TR_IDLE, None)
        self.bind(base, out_tag, [rng(0, 0, TR_IDLE, TR_IDLE),
                                  rng(1, 1, TR_RUN, TR_RUN)])
        self.sheet(x, y, w, h, grad="g_gloss" if flow == "left" else "g_gloss_h")

        span = w if flow == "left" else h
        n = max(4, int(span // 24))
        step = span / float(n)
        for i in range(n):
            if flow == "left":
                px = x + i * step + (step - 7) / 2.0
                pts = "%g,%g %g,%g %g,%g" % (px + 7, y + 3, px + 7, y + h - 3,
                                             px, y + h / 2.0)
                frame = ((n - 1 - i) % 4) + 1
            else:
                py = y + i * step + (step - 7) / 2.0
                pts = "%g,%g %g,%g %g,%g" % (x + 3, py, x + w - 3, py,
                                             x + w / 2.0, py + 7)
                frame = (i % 4) + 1
            aid = self.eid("ch")
            self.svg.append(
                '<path id="%s" type="svg-ext-shapes-path" d="M %s Z" '
                'fill="#3f4a51" pointer-events="none"/>' % (aid, pts))
            self._kind[aid] = "path"
            ranges = [rng(0, max(0, frame - 1), "#3f4a51", "#3f4a51"),
                      rng(frame, frame, "#f2f6f8", "#f2f6f8")]
            if frame < 4:
                ranges.append(rng(frame + 1, 4, "#3f4a51", "#3f4a51"))
            self.bind(aid, anim_tag, ranges)

    def motor(self, cx, cy, out_tag, label=""):
        """Drive motor. Green while its conveyor output is energised."""
        self.rect(cx - 15, cy + 9, 30, 4, "#5d666d", None, rx=1)
        body = self.rect(cx - 13, cy - 9, 26, 18, TR_IDLE, TR_RAIL, rx=3)
        self.bind(body, out_tag, [rng(0, 0, TR_IDLE, TR_RAIL),
                                  rng(1, 1, TR_RUN, "#1f6e39")])
        self.sheet(cx - 13, cy - 9, 26, 18, rx=3)
        for k in range(4):
            self.svg.append('<rect x="%g" y="%g" width="1.4" height="14" '
                            'fill="#000000" opacity="0.16"/>'
                            % (cx - 8 + k * 5, cy - 7))
        self.plate(cx + 13, cy - 4, 6, 8, rx=1)
        if label:
            self.text(cx, cy + 22, label, size=8, fill=TR_DIM, anchor="middle")

    # -- actuators ---------------------------------------------------------
    def cylinder(self, x, y, state_tag, label):
        """Pneumatic diverter, drawn as a real actuator pushing downward."""
        self.plate(x, y, 40, 16, rx=3, grad="g_steel_h")
        self.plate(x - 4, y - 2, 6, 20, rx=1)
        self.plate(x + 38, y - 2, 6, 20, rx=1)
        self.svg.append('<rect x="%g" y="%g" width="5" height="6" rx="1" '
                        'fill="#5d666d"/>' % (x + 7, y - 6))
        self.svg.append('<rect x="%g" y="%g" width="5" height="6" rx="1" '
                        'fill="#5d666d"/>' % (x + 28, y - 6))
        # rod, present only at the forward limit
        rod = self.rect(x + 17, y + 16, 6, 26, "#c9d0d5", TR_RAIL,
                        extra=' style="display:none"')
        self.only_at(rod, state_tag, 2)
        tip = self.rect(x + 12, y + 40, 16, 7, TR_RAIL, "#5d666d", rx=2,
                        extra=' style="display:none"')
        self.only_at(tip, state_tag, 2)
        self.text(x + 20, y - 11, label, size=8, fill=TR_DIM,
                  anchor="middle")
        # Beside the actuator, not below it: below is the rod's travel and
        # then the belt, and the word was unreadable over both.
        for val, word, col in ((0, "HOME", TR_DIM), (1, "MOVING", TR_WARN_INK),
                               (2, "EXTENDED", TR_RUN_INK)):
            self.word(x - 6, y + 11, word, state_tag, val, col, size=8,
                      anchor="end")

    def camera(self, x, y, tag, label):
        """Vision head with a beam that takes the colour it has detected."""
        self.plate(x, y, 30, 20, rx=3)
        self.svg.append('<circle cx="%g" cy="%g" r="6" fill="#2b343a" '
                        'stroke="#5d666d" stroke-width="1.2"/>'
                        % (x + 15, y + 26))
        beam = self.rect(x + 9, y + 30, 12, 16, TR_LAMP_OFF, None)
        self.bind(beam, tag, [
            rng(0, 0, "#cfd5d9", "#cfd5d9"), rng(1, 1, TR_BLUE, TR_BLUE),
            rng(2, 3, "#cfd5d9", "#cfd5d9"), rng(4, 4, TR_GREEN, TR_GREEN),
            rng(5, 6, "#cfd5d9", "#cfd5d9"), rng(7, 7, TR_METAL, TR_METAL)])
        self.text(x + 15, y - 5, label, size=8, fill=TR_DIM, anchor="middle")
        for val, word, col in ((0, "--", TR_DIM), (1, "BLUE", TR_BLUE_INK),
                               (4, "GREEN", TR_GREEN_INK),
                               (7, "METAL", TR_METAL_INK)):
            self.word(x + 34, y + 20, word, tag, val, col, size=9)
        # the documented-invalid readings, which must not render as silence
        for val in (2, 3, 5, 6):
            self.word(x + 34, y + 20, "INVALID", tag, val, TR_FAULT, size=9)

    def sensor(self, cx, cy, tag, label):
        eid = self.circle(cx, cy, 4.5, TR_LAMP_OFF, "#5d666d")
        self.bind(eid, tag, [rng(0, 0, TR_LAMP_OFF, "#5d666d"),
                             rng(1, 1, "#ffd24a", "#8a6b00")])
        self.text(cx + 9, cy + 3, label, size=8, fill=TR_DIM)

    # -- vessels -----------------------------------------------------------
    def hopper(self, x, y, w, h, title, colour, count_tag, pct_tag,
               full_tag, fault_tag, reset_tag):
        """Collection vessel. Lane fill reads as a physical level."""
        self.plate(x - 4, y - 6, w + 8, 8, rx=2, grad="g_steel_h")
        self.rect(x, y, w, h, "#f4f6f7", TR_RAIL, rx=4)
        n, pad = 8, 4
        seg_h = (h - 2 * pad) / float(n)
        step = 100.0 / n if pct_tag else 50.0 / n
        for k in range(1, n + 1):
            sy = y + h - pad - k * seg_h
            sid = self.rect(x + pad, sy + 1, w - 2 * pad, seg_h - 2,
                            "#e4e8ea", None, rx=1)
            thr = int(round(k * step))
            self.bind(sid, pct_tag if pct_tag else count_tag,
                      [rng(0, thr - 1, "#e4e8ea", "#e4e8ea"),
                       rng(thr, 999999, colour, colour)])
        self.sheet(x, y, w, h, rx=4, grad="g_gloss_h")
        self.value(x + w / 2.0, y + h + 15, count_tag, size=18, fill=TR_INK,
                   anchor="middle")
        self.text(x + w / 2.0, y + h + 26, title, size=8, fill=TR_DIM,
                  anchor="middle")
        self.lamp_3d(x + w + 11, y + 12, full_tag, TR_WARN)
        self.text(x + w + 20, y + 15, "FULL", size=8, fill=TR_DIM)
        self.lamp_3d(x + w + 11, y + 30, fault_tag, TR_FAULT)
        self.text(x + w + 20, y + 33, "FAULT", size=8, fill=TR_DIM)
        self.button(x - 2, y + h + 32, w + 4, 18, "RESET", reset_tag, size=9)

    def lamp_3d(self, cx, cy, tag, colour):
        eid = self.circle(cx, cy, 6.5, TR_LAMP_OFF, "#5d666d")
        self.bind(eid, tag, [rng(0, 0, TR_LAMP_OFF, "#5d666d"),
                             rng(1, 1, colour, "#5d666d")])
        self.svg.append('<circle cx="%g" cy="%g" r="6.5" fill="url(#g_bulb)" '
                        'pointer-events="none"/>' % (cx, cy))

    def stack_light(self, x, y):
        self.plate(x - 3, y + 54, 22, 7, rx=2, grad="g_steel_h")
        self.plate(x + 4, y + 44, 8, 12, rx=1)
        for i, (tag, col) in enumerate((("stackRed", TR_FAULT),
                                        ("stackYellow", TR_WARN),
                                        ("stackGreen", TR_RUN))):
            self.lamp_3d(x + 8, y + 8 + i * 15, tag, col)

    # -- instruments -------------------------------------------------------
    def arc_gauge(self, cx, cy, r, label, tag, big=False):
        """Segmented arc. A needle would need a rotation FUXA cannot drive
        from a value; segments give the same analogue read using `ranges`."""
        n, sweep, a0 = 20, 250.0, 145.0
        seg = sweep / n
        self.svg.append('<circle cx="%g" cy="%g" r="%g" fill="%s" stroke="%s" '
                        'stroke-width="1"/>' % (cx, cy, r, TR_CARD, TR_EDGE))
        for k in range(n):
            d = _wedge(cx, cy, r - 4, r - 12, a0 + k * seg,
                       a0 + (k + 1) * seg - 1.6)
            if tag:
                gid = self.eid("gs")
                self.svg.append('<path id="%s" type="svg-ext-shapes-path" '
                                'd="%s" fill="#e2e7ea"/>' % (gid, d))
                self._kind[gid] = "path"
                thr = int(round((k + 1) * (100.0 / n)))
                col = TR_RUN
                self.bind(gid, tag, [rng(0, thr - 1, "#e2e7ea", "#e2e7ea"),
                                     rng(thr, 999999, col, col)])
            else:
                self.svg.append('<path d="%s" fill="#e8ecee"/>' % d)
        self.text(cx, cy + r - 9, label, size=8, fill=TR_DIM,
                  anchor="middle")
        if tag:
            self.value(cx, cy + 6, tag, size=22 if big else 16, fill=TR_INK,
                       anchor="middle")
            self.text(cx + (26 if big else 19), cy + 6, "%",
                      size=10 if big else 9, fill=TR_DIM)
        else:
            self.text(cx, cy + 6, "- -", size=22 if big else 16,
                      fill=TR_NULL_INK, anchor="middle")

    def gauge_card(self, x, y, w, h, label, tag, unit="", size=22):
        """A figure on a card.

        `size` exists because the two narrow cards cannot hold a six-figure
        number at 22 units: grandTotalCount is declared six characters wide
        in MAX_CHARS, which is 88 units of Arial Bold -- wider than the 66
        the card has, and far enough right to leave the 800 grid entirely.
        A screenshot taken while the total was two digits showed none of it.
        """
        self.rect(x, y, w, h, TR_CARD, TR_EDGE, rx=4)
        self.svg.append('<rect x="%g" y="%g" width="%g" height="3" rx="1.5" '
                        'fill="%s"/>' % (x + 10, y + 7, w - 20, TR_EDGE))
        head = ("%s %s" % (label, unit)).strip()
        self.text(x + 10, y + 20, head.upper(), size=8, fill=TR_DIM)
        self.value(x + w / 2.0, y + h - 10, tag, size=size, fill=TR_INK,
                   anchor="middle")

    def nav(self, x, y, w, h, label, target_view, current):
        """View toggle. onpage is a verified 1.3.4 action; it writes nothing."""
        on = target_view == current
        eid = self.rect(x, y, w, h, TR_INK if on else TR_CARD, TR_EDGE, rx=3,
                        extra='' if on else ' style="cursor:pointer"')
        if not on:
            self.items[eid] = {
                "id": eid, "type": shape_type("rect"),
                "property": {"variableId": "t_run", "ranges": [],
                             "actions": [],
                             "events": [{
                                 "type": "click", "action": "onpage",
                                 "actparam": target_view,
                                 # loadPage() reads actoptions.sourceDeviceId
                                 # without optional chaining, so omitting this
                                 # throws and the click silently does nothing.
                                 "actoptions": {"variablesMapping": [],
                                                "sourceDeviceId": "",
                                                "scaleMode": "stretch"}}]}}
        self.text(x + w / 2.0, y + h / 2.0 + 3.5, label, size=9,
                  fill=TR_CARD if on else TR_DIM, anchor="middle",
                  extra=' pointer-events="none"')


TRAD_ID = "v_trad"


def build_trad_view():
    v = TradView()
    v.defs.append(TR_DEFS)
    v.rect(0, 0, DESIGN_W, DESIGN_H, TR_BG)

    # ---- status band ---------------------------------------------------
    # The same band as every other view, in this view's palette. It used to
    # be 30 design units tall with its own field positions and its own type
    # sizes; it is now the shared 22, so the four headers line up.
    status_band(v, TR_BAND_PAL, 1.0, 0, TRAD_ID, "COLOUR SORTING LINE")

    # ---- alarm row -----------------------------------------------------
    alarms = [
        ("E-STOP",     "eStopActive",   TR_FAULT),
        ("L1 FAULT",   "greenFault",    TR_FAULT),
        ("L2 FAULT",   "blueFault",     TR_FAULT),
        ("L3 FAULT",   "metalFault",    TR_FAULT),
        ("NO MATERIAL", "materialEmpty", TR_WARN),
        ("L1 FULL",    "greenFull",     TR_WARN),
        ("L2 FULL",    "blueFull",      TR_WARN),
        ("L3 FULL",    "metalFull",     TR_WARN),
        ("TARGET MET", "sortingDone",   TR_BLUE),
    ]
    cx = 10
    for label, tag, col in alarms:
        cid = v.rect(cx, 28, 84, 16, col, col, rx=3,
                     extra=' style="display:none"')
        v.only_at(cid, tag, 1)
        tid = v.text(cx + 42, 39, label, size=8, fill=TR_CARD, anchor="middle",
                     extra=' pointer-events="none" style="display:none"')
        v.only_at(tid, tag, 1)
        cx += 86

    # ---- process -------------------------------------------------------
    v.rect(6, 54, DESIGN_W - 12, 292, TR_CARD, TR_EDGE, rx=4)
    v.text(16, 68, "PLANT OVERVIEW", size=8, fill=TR_DIM)
    v.text(16, 80, "MATERIAL FLOWS RIGHT TO LEFT", size=8, fill=TR_DIM)

    by, bh = 118, 18
    v.belt(690, by, 96, bh, "outConveyInfeed", "infeedAnim", "left")
    v.text(738, by - 12, "INFEED", size=8, fill=TR_DIM, anchor="middle")
    v.belt(250, by, 440, bh, "outConvey6m", "mainAnim", "left")
    v.text(330, by + 34, "MAIN CONVEYOR  6 m", size=8, fill=TR_DIM)
    v.belt(182, by, 68, bh, "outConveyCurved", "curvedAnim", "left")
    v.belt(182, by + bh, 18, 58, "outConveyCurved", "curvedAnim", "down")
    v.text(216, by - 12, "CURVED", size=8, fill=TR_DIM, anchor="middle")

    v.motor(724, by + 44, "outConveyInfeed", "M4")
    v.motor(290, by + 44, "outConvey6m", "M1")

    v.cylinder(578, 70, "pusher1State", "DIVERTER 1")
    v.camera(632, 66, "vision1", "VISION 1")
    v.cylinder(408, 70, "pusher2State", "DIVERTER 2")
    v.camera(462, 66, "vision2", "VISION 2")

    lanes = (
        (598, "outLane1", "lane1Anim", "entry1", "final1", by + bh, 100),
        (428, "outLane2", "lane2Anim", "entry2", "final2", by + bh, 100),
        (182, "outLane3", "lane3Anim", "entry3", "final3", by + bh + 58, 42),
    )
    for lx, out_tag, anim, entry, final, top, height in lanes:
        v.belt(lx, top, 18, height, out_tag, anim, "down")
        v.sensor(lx + 28, top + 12, entry, "ENTRY")
        v.sensor(lx + 28, top + height - 10, final, "FINAL")

    v.hopper(568, 240, 62, 50, "LANE 1  GREEN", TR_GREEN, "greenCount",
             lane_pct("greenPct"), "greenFull", "greenFault",
             "hmiResetGreen")
    v.hopper(398, 240, 62, 50, "LANE 2  BLUE", TR_BLUE, "blueCount",
             lane_pct("bluePct"), "blueFull", "blueFault",
             "hmiResetBlue")
    v.hopper(152, 240, 62, 50, "LANE 3  METAL", TR_METAL, "metalCount",
             lane_pct("metalPct"), "metalFull", "metalFault",
             "hmiResetMetal")

    v.stack_light(744, 196)
    v.text(755, 274, "STACK", size=8, fill=TR_DIM, anchor="middle")

    # ---- instruments ----------------------------------------------------
    v.rect(6, 350, DESIGN_W - 12, 122, TR_CARD, TR_EDGE, rx=4)
    ready = oee_ready()
    if PANEL_MODE == "simple":
        v.arc_gauge(106, 406, 42, "TO TARGET",
                    "targetPct" if ready else None, big=True)
        v.arc_gauge(202, 406, 30, "GOOD", "goodPct" if ready else None)
        v.arc_gauge(278, 406, 30, "UPTIME", "uptimePct" if ready else None)
    else:
        v.arc_gauge(62, 408, 44, "OEE", "oeeOverall" if ready else None,
                    big=True)
        v.arc_gauge(150, 408, 30, "AVAIL",
                    "oeeAvailability" if ready else None)
        v.arc_gauge(218, 408, 30, "PERF",
                    "oeePerformance" if ready else None)
        v.arc_gauge(286, 408, 30, "QUALITY",
                    "oeeQuality" if ready else None)

    v.button(330, 358, 100, 38, "START", "hmiStart", size=12)
    v.button(436, 358, 100, 38, "STOP", "hmiStop", size=12, accent=TR_FAULT)
    v.button(542, 358, 100, 38, "RESET", "hmiReset", size=12)

    v.gauge_card(330, 402, 100, 62, "TOTAL SORTED", "totalCount")
    v.gauge_card(436, 402, 100, 62, "RATE", "ratePerMin",
                 unit="(PARTS/MIN)")
    v.gauge_card(542, 402, 100, 62, "RUN TIME", "runMinute",
                 unit="(MIN)")
    v.gauge_card(648, 358, 140, 52, "REJECTS", "totalFaultCount")
    # Widths follow the LABELS, not the numbers: "GRAND TOTAL" is 59 units
    # of Arial Bold at size 8 and was overrunning a 66-unit card by three.
    # The layout check measures text against the grid, not against the card
    # it sits on, so this one had to be caught by eye.
    v.gauge_card(648, 412, 58, 52, "SESSION", "sessionCount", size=15)
    v.gauge_card(712, 412, 76, 52, "GRAND TOTAL", "grandTotalCount", size=15)

    # Kept deliberately far from RESET and styled unlike it: it is the only
    # irreversible control on the screen and it used to sit 6 px from the
    # button an operator presses by reflex after every fault.
    v.button(62, 452, 96, 16, "CLEAR TOTALS", "resetStats", size=8,
             accent=None)
    v.text(164, 462, "irreversible", size=8, fill=TR_DIM)

    return v


HIST_ID = "v_hist"
LOG_ID = "v_log"

# The two full-size views (Alarm History and Data Log) are authored at
# 1280x768 rather than on the 800x480 design grid, because each mounts a real
# HTML page in a foreignObject and a scale(1.6) wrapper would magnify its text
# along with everything else.
FULL_NAV = [
    ("HI-PERF",  118, lambda: VIEW_ID),
    ("MIMIC",     92, lambda: TRAD_ID),
    ("HISTORY",  118, lambda: HIST_ID),
    ("DATA LOG", 128, lambda: LOG_ID),
]


def full_nav(svg, items, width, current):
    """Right-aligned view toggles for a full-size view.

    Shared by both full-size views so a fifth view cannot be added to one
    header and forgotten in the other -- which is exactly how the Mimic view
    shipped for a day with no route back to Root.
    """
    gap = 8
    total = sum(w for _, w, _ in FULL_NAV) + gap * (len(FULL_NAV) - 1)
    x = width - 18 - total
    for label, w, target_fn in FULL_NAV:
        target = target_fn()
        on = target == current
        rid = "navf_%s" % target
        svg.append('<rect id="%s" type="svg-ext-shapes-rect" x="%d" y="12" '
                   'width="%d" height="24" rx="3" fill="%s" stroke="%s" '
                   'stroke-width="1.5"%s/>'
                   % (rid, x, w, TEXT if on else CARD, EDGE,
                      '' if on else ' style="cursor:pointer"'))
        if not on:
            items[rid] = {
                "id": rid, "type": "svg-ext-shapes-rect",
                "property": {
                    "variableId": "t_run", "ranges": [], "actions": [],
                    "events": [{
                        "type": "click", "action": "onpage",
                        "actparam": target,
                        # loadPage() reads actoptions.sourceDeviceId without
                        # optional chaining, so omitting this throws and the
                        # click silently does nothing.
                        "actoptions": {"variablesMapping": [],
                                       "sourceDeviceId": "",
                                       "scaleMode": "stretch"}}]}}
        svg.append('<text x="%d" y="29" font-family="%s" font-weight="bold" '
                   'font-size="13" fill="%s" text-anchor="middle" '
                   'pointer-events="none">%s</text>'
                   % (x + w // 2, FONT, CARD if on else TEXT_DIM, label))
        x += w + gap

# Column ids FUXA's alarm-history table understands. Read from the front end:
# it builds each column as Ve(id, label, translate("alarms.view-" + id)).
HIST_COLUMNS = [
    ("ontime",  "RAISED"),
    ("offtime", "CLEARED"),
    ("acktime", "ACKNOWLEDGED"),
    ("userack", "BY"),
    ("type",    "PRIORITY"),
    ("group",   "GROUP"),
    ("text",    "DESCRIPTION"),
]


def full_view(title, view_id, widget, extras=None):
    """A full-size view: shared status band, then one embedded HTML page.

    Authored at 1280x768 rather than on the 800x480 grid the operator views
    use, because each of these mounts a real HTML page in a foreignObject
    and a scale(1.6) wrapper would magnify its text along with everything
    else. The band is drawn at u = SCALE so it still renders at exactly the
    size it does on the scaled views.

    `extras` is called with (view, u) to fill the slot the band leaves
    between TARGET and the navigation.
    """
    u = SCALE
    v = View()
    v.rect(0, 0, VIEW_W, VIEW_H, BG)
    status_band(v, ISA_BAND_PAL, u, 0, view_id, title)
    if extras:
        extras(v, u)

    top = BAND_H * u + 8
    v.svg.append('<foreignObject x="12" y="%g" width="%d" height="%g">'
                 '<iframe xmlns="http://www.w3.org/1999/xhtml" '
                 'src="/_widgets/%s" '
                 'style="width:100%%;height:100%%;border:%gpx solid %s;'
                 'background:%s" title="%s"></iframe>'
                 '</foreignObject>'
                 % (top, VIEW_W - 24, VIEW_H - top - 12, widget, 1.5, EDGE,
                    CARD, title.title()))

    content = (
        '<svg id="%s" xmlns="http://www.w3.org/2000/svg" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" width="%d" height="%d">'
        '<g><title>Layer 1</title>%s</g></svg>'
        % (view_id, VIEW_W, VIEW_H, "".join(v.svg))
    )
    return content, v.items


def build_hist_view():
    """The alarm record: every alarm that has ever been raised, kept.

    Reads the `chronicle` table in _appdata/alarms.fuxap.db, which is SQLite
    on disk. An acknowledged alarm is NOT removed from it: acktime and
    userack are written alongside ontime and offtime, so the row survives
    both the acknowledgement and a restart of FUXA.

    FUXA's own table widget cannot do this job. It accepts type
    "alarmsHistory", but the component only calls startPollingAlarms() when
    the type is "alarms", so an alarmsHistory table draws its header and then
    never issues a request -- confirmed by watching the network. The page is
    therefore served from _widgets/ and embedded here; it reads the same
    /api/alarmsHistory endpoint the built-in panel uses, so the data is
    FUXA's own chronicle, not a copy.
    """
    def extras(v, u):
        # A link that quietly recovers forty times an hour is still a fault,
        # so the count is shown rather than buried in the log.
        v.text(500 * u, 15 * u, "RECOVERIES", size=8 * u, fill=TEXT_DIM)
        eid = v.eid("VAL")
        v.svg.append('<g id="%s" type="svg-ext-value"><text x="%g" y="%g" '
                     'font-family="%s" font-weight="bold" font-size="%g" '
                     'fill="%s" text-anchor="start" data-maxchars="4">##'
                     '</text></g>'
                     % (eid, 556 * u, 15 * u, FONT, 10 * u, TEXT))
        v.items[eid] = {"id": eid, "type": "svg-ext-value",
                        "property": {"variableId": "t_linkRecoveries",
                                     "ranges": [], "actions": [],
                                     "events": []}}

    return full_view("ALARM HISTORY", HIST_ID, "alarm_history.html", extras)


def build_log_view():
    """The production record: what the logged tags did, by date.

    Same construction as the alarm history, for the same reason: FUXA's own
    history table would have to be configured with a fixed tag list and a
    fixed range in project JSON, and it offers no export.

    What this view does NOT claim: that an empty day means an idle machine.
    DAQ records what FUXA saw. The page says so, and reports how much of the
    chosen range carries a ratePerMin sample so the two can be told apart.
    The band's own LINK field answers the other half of the question -- is
    collection working right now -- which is why this view no longer carries
    a second indicator of its own.
    """
    def extras(v, u):
        v.text(500 * u, 15 * u, "RECORDING", size=8 * u, fill=TEXT_DIM)
        v.text(556 * u, 15 * u, "%d TAGS" % len(daq_logged()), size=10 * u,
               fill=TEXT)

    return full_view("DATA LOG", LOG_ID, "data_log.html", extras)


# --------------------------------------------------------------------------
# Production performance view
#
# Four figures and nothing else: total time, availability, actual rate, run
# time. No Performance factor, no Quality, no OEE -- those live on Root and
# depend on IDEAL_CYCLE_SECONDS, which is still an assumption.
#
# Its own palette, like the mimic has its own. The request was for a dark
# control-room board; the two operator views are ISA-101 light grey and stay
# that way. The status band is drawn with the same geometry as everywhere
# else, in dark colours, so the view carries the same LINK / STATE / MODE /
# TARGET fields and the same navigation as the other four.
#
# WHERE THE FOUR NUMBERS COME FROM, stated because two of them are not PLC
# measurements:
#
#   TOTAL TIME   t_totalTimeMin  FUXA's own elapsed-time accumulator, ticked
#                                by the OEE script every OEE_INTERVAL
#                                seconds. It starts at zero when FUXA starts
#                                and has no shift calendar behind it.
#   AVAILABILITY t_uptimePct     run time over that elapsed time, computed by
#                                the same script from the PLC's run bit.
#                                NOT t_oeeAvailability, which divides the
#                                PLC's runMinute by elapsed and understates
#                                it -- runMinute was observed resetting
#                                mid-session (14 -> 1 -> 9 -> 1).
#   ACTUAL RATE  t_ratePerMin    the PLC, DB1.DBD82. The one PLC-measured
#                                figure of the four, and a known bad one:
#                                it read 0 through a 30 parts/min batch on
#                                2026-10-15 and held 34 for five hours after
#                                the line stopped. Labelled on the card.
#   RUN TIME     t_runTimeMin    the script's own accumulation of the run
#                                bit, again not runMinute.
PF_BG     = "#10161b"
PF_PANEL  = "#19222a"
PF_CARD   = "#212d36"
PF_EDGE   = "#3a4a56"
PF_INK    = "#eef3f7"
PF_DIM    = "#a8bac6"
PF_OK     = "#49c17d"
PF_WARN   = "#e0a33c"
PF_BAD    = "#d64545"   # fill only, never text
PF_BAD_INK = "#ef8080"  # 5.40:1 on the card, where PF_BAD is 3.96
PF_TRACK  = "#2b3a45"   # unlit gauge segment

PF_BAND_PAL = {
    "panel": PF_PANEL, "card": PF_CARD, "edge": PF_EDGE, "edge_dot": PF_EDGE,
    "ink": PF_INK, "dim": PF_DIM,
    "bad": PF_BAD, "warn": PF_WARN, "ok": PF_OK,
    "ink_bad": PF_BAD_INK, "ink_warn": PF_WARN, "ink_ok": PF_OK,
    "ink_idle": PF_INK, "ink_run": PF_OK,
}

PERF_ID = "v_perf"

# label, unit as it appears in the heading, tag, the line under the figure
PERF_CARDS = [
    ("TOTAL TIME", "MIN", "totalTimeMin",
     "ELAPSED SINCE FUXA STARTED - NOT A PLANNED SHIFT"),
    ("AVAILABILITY", "%", "uptimePct",
     "RUN TIME / TOTAL TIME, BOTH FROM THIS VIEW"),
    ("ACTUAL PRODUCTION RATE", "UNIT/MIN", "ratePerMin",
     "PLC DB1.DBD82 - UNRELIABLE, SEE README"),
    ("MACHINE RUN TIME", "MIN", "runTimeMin",
     "RUN BIT SAMPLED EVERY %dS BY FUXA" % OEE_INTERVAL),
]


def perf_card(v, x, y, w, h, label, unit, tag, note):
    """One KPI card. The gauge is drawn for the percentage only."""
    v.rect(x, y, w, h, PF_CARD, PF_EDGE, rx=3)
    v.rect(x, y, w, 3, PF_EDGE)
    head = "%s  (%s)" % (label, unit)
    v.text(x + 14, y + 26, head, size=10, fill=PF_DIM)
    if unit == "%":
        v.arc(x + w / 2.0, y + 96, 58, tag, PF_OK, PF_TRACK, PF_INK, PF_DIM,
              size=34)
    else:
        v.value(x + w / 2.0, y + 112, tag, size=52, fill=PF_INK,
                anchor="middle")
        v.text(x + w / 2.0, y + 134, unit, size=10, fill=PF_DIM,
               anchor="middle")
    v.text(x + 14, y + h - 14, note, size=8, fill=PF_DIM)


def build_perf_view():
    """The production performance board, authored on the 800x480 grid.

    Scaled 1.6 by svg_document like the two operator views, so it renders at
    1280x768 for a control-room monitor without magnifying an embedded HTML
    page -- there is none here; every element is native SVG bound to a tag.
    """
    v = View()
    v.rect(0, 0, DESIGN_W, DESIGN_H, PF_BG)
    status_band(v, PF_BAND_PAL, 1.0, 0, PERF_ID, "PRODUCTION KPI")

    v.text(8, 46, "PRODUCTION PERFORMANCE MONITORING", size=14, fill=PF_INK)
    v.text(8, 60, "FOUR FIGURES ONLY. NO PERFORMANCE FACTOR, QUALITY OR OEE "
                  "ON THIS VIEW.", size=8, fill=PF_DIM)

    w, h, gap = 386, 172, 12
    for i, (label, unit, tag, note) in enumerate(PERF_CARDS):
        x = 8 + (i % 2) * (w + gap)
        y = 72 + (i // 2) * (h + gap)
        perf_card(v, x, y, w, h, label, unit, tag, note)

    # The two accumulators reset with FUXA, and a reader who does not know
    # that will read a restart as a stopped line. Said on the view, not only
    # in the README.
    v.text(8, 446, "TOTAL TIME AND RUN TIME ARE ACCUMULATED BY FUXA AND BOTH "
                   "RESET WHEN FUXA RESTARTS.", size=8, fill=PF_DIM)
    v.text(8, 462, "AVAILABILITY IS RUN TIME OVER ELAPSED TIME. THERE IS NO "
                   "SHIFT CALENDAR BEHIND IT.", size=8, fill=PF_DIM)
    return v


def svg_document(v, view_id, ground, contract=""):
    body = "".join(v.svg)
    defs = ("<defs>%s</defs>" % "".join(v.defs)) if v.defs else ""
    body = defs + body
    return (
        '<svg id="%s" xmlns="http://www.w3.org/2000/svg" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" width="%d" height="%d">'
        '<g><title>Layer 1</title>%s'
        '<rect id="bg" x="0" y="0" width="%d" height="%d" fill="%s"/>'
        '<g transform="scale(%s)">%s</g>'
        '</g></svg>'
        % (view_id, VIEW_W, VIEW_H, contract, VIEW_W, VIEW_H, ground,
           SCALE, body)
    )


# --------------------------------------------------------------------------
# Alarms
#
# These are FUXA's own alarm engine, not the chip strip on the screen. The
# engine gives what a chip cannot: an on-time and off-time per alarm, an
# acknowledge state, priority classes, and history -- so an operator can answer
# "which fired first" and "what happened while I was away", which the strip
# cannot. The strip stays as the at-a-glance indicator; this is the record
# behind it.
#
# Schema read from runtime/alarms/index.js: an alarm carries {name, property}
# plus one subproperty per class (highhigh / high / low / info), and a class is
# only live when enabled, checkdelay > 0, and min/max form a valid range.
# checkdelay and timedelay are SECONDS (TimeMultiplier = 1000).
#
# Every tag here is a Bool, so the trigger range is exactly 1..1.
ALARM_DEFS = [
    ("eStopActive",   "highhigh", "E-STOP ACTIVE",
     "Emergency stop is active. The line cannot be started until it is "
     "released and Reset is pressed.", "SAFETY", RED),
    ("greenFault",    "high", "LANE 1 FAULT",
     "Lane 1 (green) transit fault: a part entered the lane and did not "
     "reach the final position within the watchdog period.", "LANE", RED),
    ("blueFault",     "high", "LANE 2 FAULT",
     "Lane 2 (blue) transit fault: a part entered the lane and did not "
     "reach the final position within the watchdog period.", "LANE", RED),
    ("metalFault",    "high", "LANE 3 FAULT",
     "Lane 3 (metal) transit fault: a part entered the lane and did not "
     "reach the final position within the watchdog period.", "LANE", RED),
    ("materialEmpty", "high", "NO MATERIAL",
     "No part reached a final position within the material-empty timeout. "
     "Check the infeed.", "PROCESS", AMBER),
    ("greenFull",     "low", "LANE 1 FULL",
     "Lane 1 (green) has reached its target count.", "LANE", YELLOW),
    ("blueFull",      "low", "LANE 2 FULL",
     "Lane 2 (blue) has reached its target count.", "LANE", YELLOW),
    ("metalFull",     "low", "LANE 3 FULL",
     "Lane 3 (metal) has reached its target count.", "LANE", YELLOW),
    ("sortingDone",   "info", "TARGET MET",
     "All three lanes have reached their target count and the line has "
     "stopped automatically.", "PROCESS", BLUE),
]


def build_alarms():
    """One alarm per condition, in FUXA's own engine."""
    out = []
    for tag, klass, name, text, group, colour in ALARM_DEFS:
        if tag not in TAGS:
            raise SystemExit("alarm on unknown tag %r" % tag)
        sub = {
            "enabled": True,
            "min": 1, "max": 1,
            "text": text,
            "group": group,
            "bkcolor": colour,
            "color": "#ffffff" if colour not in (YELLOW, AMBER) else TEXT,
            # ackactive: the operator must acknowledge while the condition is
            # still present. An alarm that clears itself unacknowledged leaves
            # no trace that anyone saw it.
            "ackmode": "ackactive",
            "checkdelay": 1,
            "timedelay": 0,
        }
        out.append({
            "id": "alm_" + tag,
            "name": name,
            "property": {
                "variableId": "t_" + tag,
                "variableSrc": DEV_ID,
                "variable": tag,
            },
            klass: sub,
        })
    return out


def fuxa_server_device():
    """FUXA's internal-variable device, holding the computed OEE figures."""
    tags = OrderedDict()
    for name, kind in INTERNAL.items():
        tags["t_" + name] = {
            "id": "t_" + name,
            "name": name,
            "type": kind,
            "init": "0",
            # sysType 1 + memaddress <device id> = this tag carries that
            # device's connection status, maintained by the runtime.
            "sysType": 1 if name == "plcLink" else 0,
            "address": DEV_ID if name == "plcLink" else name,
            "memaddress": DEV_ID if name == "plcLink" else "",
            "divisor": 0,
            "daq": daq_block(name),
        }
    return {
        "id": FUXA_SERVER_ID,
        "name": "FUXA Server",
        "type": "FuxaServer",
        "enabled": True,
        "polling": 1000,
        "property": {},
        "tags": tags,
    }


def oee_script():
    """Server-side OEE, recomputed on an interval.

    Availability is run time over ELAPSED time since this script first ran,
    not over a planned shift -- FUXA has no shift calendar, and elapsed time
    is the one denominator it can actually observe. It resets when FUXA
    restarts. Say so whenever this number is quoted.

    Performance depends entirely on IDEAL_CYCLE_SECONDS, which is an
    assumption until someone measures the machine's rated rate.

    Quality uses totalFaultCount as the reject count. That is an upper bound
    on quality, not the truth: the line cannot detect a part that slipped past
    a rod and was counted in the wrong lane, so real rejects are higher.

    All three are clamped to 0..100 so a bad constant cannot render a 400%
    tile that looks like a working readout.
    """
    lines = [
        "var n = function (v) { v = Number(v); return isFinite(v) ? v : 0; };",
        "var total   = n($getTag('t_totalCount'));",
        "var rejects = n($getTag('t_totalFaultCount'));",
        "var runMin  = n($getTag('t_runMinute'));",
        "var elapsed = n($getTag('t_oeeElapsedMin')) + %s;" % repr(OEE_INTERVAL / 60.0),
        "$setTag('t_oeeElapsedMin', elapsed);",
        "var clamp = function (x) { return Math.max(0, Math.min(100, isFinite(x) ? x : 0)); };",
        "var avail = clamp(elapsed > 0 ? (runMin * 100) / elapsed : 0);",
        "var perf  = clamp(runMin > 0 ? (%s * total * 100) / (runMin * 60) : 0);" % repr(IDEAL_CYCLE_SECONDS),
        "var qual  = clamp(total > 0 ? ((total - rejects) * 100) / total : 0);",
        "$setTag('t_oeeAvailability', Math.round(avail));",
        "$setTag('t_oeePerformance',  Math.round(perf));",
        "$setTag('t_oeeQuality',      Math.round(qual));",
        "$setTag('t_oeeOverall', Math.round((avail * perf * qual) / 10000));",
        # The simple panel. Every input below is a real PLC tag; nothing here
        # depends on IDEAL_CYCLE_SECONDS or on any other number nobody has
        # measured. targetCount is per lane, so the line's goal is three
        # times it.
        "var target = n($getTag('t_targetCount'));",
        "var want = target * 3;",
        "$setTag('t_goodPct', Math.round(qual));",
        "$setTag('t_targetPct', Math.round(clamp("
        "want > 0 ? (total * 100) / want : 0)));",
        # Each lane against the SAME live target the tile above uses, so the
        # bars and the tile can no longer disagree.
        "var lanePct = function (tag) { return Math.round(clamp("
        "target > 0 ? (n($getTag(tag)) * 100) / target : 0)); };",
        "$setTag('t_greenPct', lanePct('t_greenCount'));",
        "$setTag('t_bluePct',  lanePct('t_blueCount'));",
        "$setTag('t_metalPct', lanePct('t_metalCount'));",
        # Held-over rate: stopped, nothing counted, rate still non-zero.
        "$setTag('t_rateStale', (!$getTag('t_run') && total === 0 && "
        "n($getTag('t_ratePerMin')) > 0) ? 1 : 0);",
        "$setTag('t_hasOutput', total > 0 ? 1 : 0);",
        # UPTIME counts run time itself instead of trusting runMinute.
        # runMinute was observed falling during one session (14 -> 1 -> 9 -> 1),
        # so it appears to count the CURRENT run and reset on restart.
        # Dividing a resetting numerator by an accumulating denominator
        # understates uptime after the first stop. Sampling the run bit every
        # tick is correct whatever runMinute turns out to mean.
        "var running = $getTag('t_run') ? 1 : 0;",
        "var runAcc = n($getTag('t_runAccumMin')) + "
        "(running ? %s : 0);" % repr(OEE_INTERVAL / 60.0),
        "$setTag('t_runAccumMin', runAcc);",
        "$setTag('t_uptimePct', Math.round(clamp("
        "elapsed > 0 ? (runAcc * 100) / elapsed : 0)));",
        # The performance view binds these two. Rounding happens here
        # because a FUXA binding prints the number it is given and these
        # two are accumulators: elapsed grows by OEE_INTERVAL/60 a tick, so
        # the raw value reaches the screen as 27.333333333333332.
        "$setTag('t_totalTimeMin', Math.round(elapsed * 10) / 10);",
        "$setTag('t_runTimeMin', Math.round(runAcc * 10) / 10);",
        # NO AUTO-RECOVERY HERE, DELIBERATELY.
        #
        # A watchdog was built that cycled the device with
        # $enableDevice(name,false) then (name,true) after three failed
        # checks. It fired correctly -- the recovery counter reached 4 -- and
        # it made the system WORSE.
        #
        # Measured on 2026-10-14: after the cycle the device stopped polling
        # instead of reconnecting. Nothing then calls updateConnectionStatus,
        # so the plcLink tag FROZE at its last value. The screen reported
        # LINK = LIVE and IDLE with every counter at zero while the PLC it was
        # supposedly reading was RUNNING with 30 parts sorted.
        #
        # That is worse than the problem it set out to solve: the unrecovered
        # link was at least honestly reported as LOST. An indicator that can
        # freeze on "LIVE" is the exact failure the indicator exists to catch.
        #
        # Recovery stays manual (re-POST the project) until a lever is found
        # that genuinely restarts the driver. $enableDevice is not it.
    ]
    if pct_ready():
        # The PLC publishes them; the script must not fight it.
        lines = [ln for ln in lines if "Pct', lanePct(" not in ln
                 and "var lanePct" not in ln]
    code = (chr(10)).join(lines)
    return {
        "id": "s_oee",
        "name": "computeOee",
        "code": code,
        "parameters": [],
        "mode": "SERVER",
        "sync": False,
        "scheduling": {"mode": "interval", "interval": OEE_INTERVAL},
    }


def build_project(plc_ip):
    assert_tag_map_sane()
    v = build_view()

    tags = OrderedDict()
    for name, (ttype, addr) in TAGS.items():
        tags["t_" + name] = {
            "id": "t_" + name,
            "name": name,
            "type": ttype,
            "address": addr,
            "memaddress": "",
            "divisor": 0,
            "daq": daq_block(name),
        }

    device = {
        "id": DEV_ID,
        "name": DEV_NAME,
        "type": "SiemensS7",
        "enabled": True,
        "polling": 500,
        "property": {"address": plc_ip, "port": 102, "rack": 0, "slot": 1},
        "tags": tags,
    }

    t = build_trad_view()
    trad = {
        "id": TRAD_ID,
        "name": "Mimic",
        "type": "svg",
        "profile": {"width": VIEW_W, "height": VIEW_H, "bkcolor": TR_BG},
        "items": t.items,
        "variables": {},
        "svgcontent": svg_document(t, TRAD_ID, TR_BG, TR_CONTRACT),
    }

    log_svg, log_items = build_log_view()
    log = {
        "id": LOG_ID,
        "name": "Data Log",
        "type": "svg",
        "profile": {"width": VIEW_W, "height": VIEW_H, "bkcolor": BG},
        "items": log_items,
        "variables": {},
        "svgcontent": log_svg,
    }

    hist_svg, hist_items = build_hist_view()
    hist = {
        "id": HIST_ID,
        "name": "Alarm History",
        "type": "svg",
        "profile": {"width": VIEW_W, "height": VIEW_H, "bkcolor": BG},
        "items": hist_items,
        "variables": {},
        "svgcontent": hist_svg,
    }

    pf = build_perf_view()
    perf = {
        "id": PERF_ID,
        "name": "Performance",
        "type": "svg",
        "profile": {"width": VIEW_W, "height": VIEW_H, "bkcolor": PF_BG},
        "items": pf.items,
        "variables": {},
        "svgcontent": svg_document(pf, PERF_ID, PF_BG),
    }

    view = {
        "id": VIEW_ID,
        "name": "Root",
        "type": "svg",
        "profile": {"width": VIEW_W, "height": VIEW_H, "bkcolor": BG},
        "items": v.items,
        "variables": {},
        "svgcontent": svg_document(v, VIEW_ID, BG),
    }

    devices = {DEV_ID: device}
    scripts = []
    if OEE_SOURCE == "fuxa":
        devices[FUXA_SERVER_ID] = fuxa_server_device()
        scripts.append(oee_script())

    return {
        "version": "1.3.4",
        "name": "TIA-PRO1 Colour Sorter",
        "devices": devices,
        "hmi": {
            "views": [view, trad, perf, hist, log],
            "layout": {
                "start": VIEW_ID,
                # The slide-over menu is the ONLY route to FUXA's alarm log
                # and event pages: /alarms is not in the server's shell routes,
                # so it cannot be linked directly. Hiding the menu hid the
                # alarm record with it.
                # "[alarms]" is FUXA's own token for its alarm page; a real
                # view id navigates to that view.
                "navigation": {
                    "mode": "over",
                    "type": "inline",
                    "bkcolor": PANEL, "fgcolor": TEXT,
                    "items": [
                        {"id": "nav_root", "text": "Operator Screen",
                         "view": VIEW_ID, "icon": "desktop_windows",
                         "link": "", "children": []},
                        {"id": "nav_trad", "text": "Plant Mimic",
                         "view": TRAD_ID, "icon": "account_tree",
                         "link": "", "children": []},
                        {"id": "nav_perf", "text": "Production Performance",
                         "view": PERF_ID, "icon": "speed",
                         "link": "", "children": []},
                        {"id": "nav_alarms", "text": "Alarm Log",
                         "view": "[alarms]", "icon": "notification_important",
                         "link": "", "children": []},
                        {"id": "nav_hist", "text": "Alarm History",
                         "view": HIST_ID, "icon": "history",
                         "link": "", "children": []},
                        {"id": "nav_log", "text": "Data Log",
                         "view": LOG_ID, "icon": "table_chart",
                         "link": "", "children": []},
                    ]},
                "header": {"display": "hide", "bkcolor": PANEL,
                           "fgcolor": TEXT, "alarms": "", "title": ""},
                "hidenavigation": False,
                "showdev": False,
                "theme": "",
            },
        },
        "server": {},
        "charts": [],
        "graphs": [],
        "alarms": build_alarms(),
        "notifications": [],
        "scripts": scripts,
        "reports": [],
        "texts": [],
        "plugins": {},
    }


WIDGET_DIR = os.path.join("runtime", "_widgets")

# Pages FUXA serves as static files from _widgets/ and that the full-size
# views mount in a foreignObject. The second element is the placeholder the
# installer substitutes, or None for a page that is copied verbatim.
WIDGETS = [
    ("alarm_history.html", None),
    ("data_log.html", {"__DAQ_TAGS__": lambda: daq_manifest(),
                       "__DAQ_EVENTS__": lambda: daq_event_manifest()}),
]


def install_tokens():
    """Write the shared stylesheet the embedded pages link.

    A build artefact like everything else under runtime/. The pages fetch it
    as /_widgets/tokens.css, which FUXA serves with express.static.
    """
    try:
        os.makedirs(WIDGET_DIR, exist_ok=True)
        with open(os.path.join(WIDGET_DIR, "tokens.css"), "w",
                  encoding="utf-8", newline="\n") as fh:
            fh.write(tokens_css())
        return "  tokens         served from /_widgets/tokens.css (%d tokens)"             % len(TOKENS)
    except OSError as err:
        return "  tokens         COULD NOT INSTALL: %s" % err


def install_widget(name, placeholders):
    """Copy one page into runtime/_widgets, substituting its manifests.

    data_log.html carries placeholders rather than its own copy of the tag
    list, so this file stays the only place the logged set and the lane
    mapping are declared. `placeholders` maps each token to a callable
    building its JSON; a page that needs none passes None. The installed page
    is a build artefact exactly like the project JSON -- edit the source,
    never runtime/_widgets.
    """
    if not os.path.isfile(name):
        return "  %-14s SOURCE MISSING: %s" % (name.split(".")[0], name)
    try:
        with open(name, "r", encoding="utf-8") as fh:
            body = fh.read()
        for token, build in sorted((placeholders or {}).items()):
            if token not in body:
                return ("  %-14s PLACEHOLDER %s MISSING -- not installed"
                        % (name.split(".")[0], token))
            body = body.replace(
                token, json.dumps(build(), indent=2, sort_keys=True))
        os.makedirs(WIDGET_DIR, exist_ok=True)
        with open(os.path.join(WIDGET_DIR, name), "w", encoding="utf-8",
                  newline="\n") as fh:
            fh.write(body)
        return "  %-14s served from /_widgets/%s" % (name.split(".")[0], name)
    except OSError as err:
        return "  %-14s COULD NOT INSTALL: %s" % (name.split(".")[0], err)


def main():
    if len(sys.argv) != 3:
        raise SystemExit(
            "usage: python generate_fuxa_project.py <PLC_IP> <output.json>")
    plc_ip, out_path = sys.argv[1], sys.argv[2]
    project = build_project(plc_ip)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(project, fh, indent=2)

    view = project["hmi"]["views"][0]
    n_write = sum(1 for it in view["items"].values()
                  if it["property"]["events"])
    print("wrote %s" % out_path)
    print("  PLC            %s:102  rack 0  slot 1" % plc_ip)
    print("  tags           %d" % len(TAGS))
    print("  view           %s  %dx%d  %d bound items"
          % (view["name"], VIEW_W, VIEW_H, len(view["items"])))
    print("  write-enabled  %d items, all on: %s"
          % (n_write, ", ".join(sorted(WRITABLE))))
    if pct_ready():
        print("  lane bars      follow targetCount via the PLC: %s"
              % ", ".join("%s=DB1.%s" % (k, x) for k, x in PCT.items()))
    elif OEE_SOURCE == "fuxa":
        print("  lane bars      follow targetCount via FUXA's script "
              "(greenPct/bluePct/metalPct are internal tags, not PLC ones)")
    else:
        print("  lane bars      FIXED SCALE OF 50 -- they do NOT follow "
              "targetCount. Set PCT or enable the script.")
    print(install_tokens())
    for name, placeholders in WIDGETS:
        print(install_widget(name, placeholders))
    logged = daq_logged()
    onchange = [n for n, (mode, _) in logged.items() if mode == "onchange"]
    sampled = [(n, iv) for n, (mode, iv) in logged.items()
               if mode == "sampled"]
    print("  data log       %d of %d tags recorded"
          % (len(logged), len(TAGS) + len(INTERNAL)))
    print("                 on change: %s" % ", ".join(onchange))
    print("                 sampled:   %s"
          % ", ".join("%s every %ds" % (n, iv) for n, iv in sampled))
    if daq_skipped():
        print("                 NOT LOGGED (no such tag in this build): %s"
              % ", ".join(daq_skipped()))
    if OEE_SOURCE == "fuxa":
        print("  OEE            computed by FUXA every %ds into internal tags."
              % OEE_INTERVAL)
        print("                 NOT recorded to history: the figure is shown "
              "live but its")
        print("                 definition is unverified. See DAQ_SAMPLED.")
        print("                 idealCycleSeconds = %s (ASSUMPTION -- measure "
              "it)." % IDEAL_CYCLE_SECONDS)
        print("                 Availability is over elapsed time since the "
              "script started,")
        print("                 not a planned shift, and it resets when FUXA "
              "restarts.")
    elif oee_ready():
        print("  OEE            live from %s"
              % ", ".join("%s=DB1.%s" % (k, x) for k, x in OEE.items()))
    else:
        print("  OEE            NOT AVAILABLE -- tiles read '- -'. The PLC "
              "must compute it; set OEE.")


if __name__ == "__main__":
    main()
