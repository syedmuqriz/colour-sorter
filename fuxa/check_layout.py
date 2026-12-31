#!/usr/bin/env python3
"""Layout and legibility check for the generated FUXA project.

    python check_layout.py TIA_PRO1_FUXA.json

Exits non-zero if anything fails, so it can gate a build.

This exists because the obvious checks cannot be done by eye and were not done
by anything else. The bundled design detector on this machine reports
`DEGRADED - HTML parser modules unavailable` and does not evaluate contrast at
all, so its exit code 0 means nothing. Screenshots are worse: a label that
overlaps only when its value reaches three digits looks perfect in every
screenshot taken while the value had two.

That last case is not hypothetical. The TARGET readout ran into the STACK label
and rendered "50ACK" on a live screen, and an earlier version of this script
missed it -- it skipped `svg-ext-value` placeholders because they carry no id,
which is exactly the elements whose width is unknown until runtime. Runtime
values are now measured at their widest plausible width.
"""

import json
import re
import sys

GRID_W, GRID_H = 800, 480
SCALE = 1.6
MIN_FONT = 8.0          # design units; 12.8 px once scaled
# Arial Bold uppercase, measured from the font's own advance widths rather
# than estimated: R/U/N are 722/1000 em, G is 778, so "RUNNING" is 4.67 em --
# 0.667 per character, not the 0.60 this used to assume. That 10% error is
# exactly how STATE's value came to touch the MODE label on the live screen
# while this check reported a 3 px clearance and passed.
CHAR_W = 0.67
VALUE_DIGITS = 6        # grandTotalCount can reach six figures

GROUNDS = {
    "v_root": [("#cacaca", "panel"), ("#d6d6d6", "card")],
    "v_trad": [("#ffffff", "card"), ("#e9ecee", "room")],
    # The two full-size views are a status band over a page-coloured plate.
    # All their text sits on the band, which is PANEL; the plate below is
    # covered by an iframe. Checking against the plate colour would fail
    # inks that are never drawn on it.
    "v_hist": [("#cacaca", "band")],
    "v_log": [("#cacaca", "band")],
    # The performance board is the one dark view, so it is checked against
    # its own three grounds rather than the grey the others share.
    "v_perf": [("#19222a", "band"), ("#212d36", "card"), ("#10161b", "page")],
}
# Inks that sit on a saturated chip or button, not on a panel.
ON_CHIP = {"#ffffff", "#b31b1b", "#d98200", "#cdbb00", "#1f5c99",
           "#c92d2d", "#d98f12", "#2f6fb5", "#1a1a1a", "#d6d6d6", "#cacaca",
           # the dark view's active navigation label: card ink on a light
           # fill, the inverse of the same button on the other four views
           "#212d36"}


def _lin(c):
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hexv):
    h = hexv.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a, b):
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def text_boxes(svg):
    """Every text box, including runtime values at their widest."""
    out = []
    pattern = (r'<text(?P<attrs>[^>]*)>(?P<body>[^<]*)</text>')
    for m in re.finditer(pattern, svg):
        attrs, body = m.group("attrs"), m.group("body")
        def attr(name, default=None):
            mm = re.search(r'\b%s="([^"]*)"' % name, attrs)
            return mm.group(1) if mm else default
        if attr("x") is None:
            continue
        x, y = float(attr("x")), float(attr("y"))
        fs = float(attr("font-size", "10"))
        anchor = attr("text-anchor", "start")
        # A runtime value lives in <g id=...><text .../></g>, so the id is on
        # the wrapper. data-item carries it down to the text, which is what
        # the overlap check needs to recognise a deliberate one-of-n stack.
        eid = attr("id", "") or attr("data-item", "")
        hidden = "display:none" in (attr("style") or "")
        # A '##' placeholder is replaced at runtime by a number of unknown
        # length. Measure it at its widest, not as two characters.
        if body.strip() == "##":
            chars = int(attr("data-maxchars", str(VALUE_DIGITS)))
        else:
            chars = len(body)
        w = CHAR_W * fs * chars
        x0 = x if anchor == "start" else (x - w / 2 if anchor == "middle"
                                          else x - w)
        out.append({"id": eid, "text": body.strip() or "##", "size": fs,
                    "fill": attr("fill", "#000000"), "hidden": hidden,
                    "x0": x0, "x1": x0 + w, "y0": y - fs * 0.8,
                    "y1": y + fs * 0.22})
    return out


def check(path):
    project = json.load(open(path, encoding="utf-8"))
    failures = []

    for view in project["hmi"]["views"]:
        name, svg = view["name"], view["svgcontent"]
        # Views are not all authored on the same grid: the alarm history is
        # drawn at full size because it hosts a real HTML widget.
        scaled = 'transform="scale(' in svg
        grid_w = GRID_W if scaled else view["profile"]["width"]
        floor = MIN_FONT if scaled else MIN_FONT * SCALE
        grounds = GROUNDS.get(view["id"], [("#cccccc", "ground")])
        # Elements toggled by show/hide actions may legitimately share a slot.
        stacked = {i["id"] for i in view["items"].values()
                   if (i.get("property") or {}).get("actions")}
        boxes = text_boxes(svg)

        for b in boxes:
            if b["size"] < floor:
                failures.append("%s: %r at %.0f units is below the "
                                "%.0f floor" % (name, b["text"], b["size"],
                                                floor))
            if b["x0"] < 0 or b["x1"] > grid_w:
                failures.append("%s: %r spans %.0f..%.0f, outside the %d grid"
                                % (name, b["text"], b["x0"], b["x1"], grid_w))
            if b["fill"].lower() in ON_CHIP:
                continue
            big = b["size"] * SCALE >= 18.66
            need = 3.0 if big else 4.5
            for ground, gname in grounds:
                r = contrast(b["fill"], ground)
                if r < need:
                    failures.append("%s: %r %s on %s is %.2f:1, needs %.1f:1"
                                    % (name, b["text"], b["fill"], gname, r,
                                       need))

        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                if a["id"] and b["id"] and a["id"] in stacked \
                        and b["id"] in stacked:
                    continue          # intentional one-of-n state stack
                if a["hidden"] and b["hidden"]:
                    continue
                if a["x0"] < b["x1"] and b["x0"] < a["x1"] \
                        and a["y0"] < b["y1"] and b["y0"] < a["y1"]:
                    failures.append("%s: %r overlaps %r"
                                    % (name, a["text"], b["text"]))

        print("%-6s %3d text elements checked" % (name, len(boxes)))

    if failures:
        print("\n%d FAILURE(S):" % len(failures))
        for f in failures:
            print("  - " + f)
        return 1
    print("\nAll checks passed: contrast, minimum size, grid bounds, overlap.")
    return 0


if __name__ == "__main__":
    sys.exit(check(sys.argv[1] if len(sys.argv) > 1
                   else "TIA_PRO1_FUXA.json"))
