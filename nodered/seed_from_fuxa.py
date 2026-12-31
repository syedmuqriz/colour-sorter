#!/usr/bin/env python3
"""Seed the Node-RED store with the history FUXA recorded.

Usage:
    python seed_from_fuxa.py [--mirror PATH] [--db PATH] [--dry-run]

FUXA's DAQ history is evidence: 6,500-odd rows covering the production runs
of 13-16 October 2026, including the three noon batches the snapshot
correction was validated against. Switching SCADA must not abandon it, and
re-deriving it later from twenty-odd rotated FUXA stores would be the
mirror adapter all over again.

So it is copied ONCE, into the same `samples` table Node-RED writes. After
that the mirror adapter is retired and this script is never needed again --
run it twice and it refuses, because a doubled history is worse than none.

What this script does NOT do:

  * It does not read FUXA's own stores. It reads `grafana/mirror/
    daq_mirror.db`, which the mirror adapter already flattened and which was
    built read-only from them. The original stores under `fuxa/runtime/_db/`
    are not opened at all, by anything, ever again.
  * It does not rewrite device names. FUXA's PLC rows stay `d_s71500` and
    its own computed rows stay `0`. Node-RED writes `d_s71500` for PLC tags
    and `nodered` for the three it computes, so which collector wrote a row
    is recoverable from the row. The Grafana dashboard filters on `tag`
    only, so none of this changes a panel.
  * It does not deduplicate against rows already in the target. The refusal
    below is the only guard, deliberately: silently skipping "rows that look
    the same" would hide a real double-write.
"""

import argparse
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MIRROR = os.path.join(HERE, os.pardir, "grafana", "mirror", "daq_mirror.db")
TARGET = os.path.join(HERE, "data", "colour_sorter.db")

SEED_NOTE = "seeded-from-fuxa"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mirror", default=MIRROR)
    ap.add_argument("--db", default=TARGET)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not os.path.exists(args.mirror):
        raise SystemExit(
            "no mirror at %s. It is in .gitignore and rebuilt by\n"
            "grafana/daq_mirror.py from FUXA's stores; if those are gone "
            "too, there is\nnothing to seed and Node-RED simply starts an "
            "empty history." % args.mirror)
    if not os.path.exists(args.db):
        raise SystemExit(
            "no %s. Start Node-RED once so the flow creates the schema, "
            "then run this." % args.db)

    # Read-only, and the mirror is a copy of a copy -- but it is still the
    # only flattened record of those batches, so it is opened as if it were
    # the evidence itself.
    src = sqlite3.connect("file:%s?mode=ro" % args.mirror.replace("?", "%3f"),
                          uri=True)
    dst = sqlite3.connect(args.db, timeout=10.0)
    dst.execute("pragma busy_timeout=10000")

    have = dst.execute(
        "select count(*) from build where note = ?", (SEED_NOTE,)).fetchone()[0]
    if have:
        raise SystemExit(
            "this database has already been seeded (a build row says so).\n"
            "Seeding again would double every historical row. Nothing done.")

    rows = src.execute(
        "select ts, tag, device, value, raw from samples order by ts").fetchall()
    if not rows:
        raise SystemExit("the mirror has no samples. Nothing to seed.")

    first, last = rows[0][0], rows[-1][0]
    tags = sorted({r[1] for r in rows})
    print("mirror   %s" % args.mirror)
    print("target   %s" % args.db)
    print("rows     %d, %s .. %s" % (len(rows), _fmt(first), _fmt(last)))
    print("tags     %d: %s" % (len(tags), ", ".join(tags)))

    existing = dst.execute("select count(*) from samples").fetchone()[0]
    newer = dst.execute("select count(*) from samples where ts <= ?",
                        (last,)).fetchone()[0]
    print("target already holds %d rows, %d of them inside the seed window"
          % (existing, newer))

    if args.dry_run:
        print("\n--dry-run: nothing written.")
        return

    with dst:
        dst.executemany("insert into samples(ts,tag,device,value,raw)"
                        " values (?,?,?,?,?)", rows)
        dst.execute("insert into build(built_at,rows,sources,ok,note)"
                    " values (?,?,?,?,?)",
                    (last, len(rows), 1, 1, SEED_NOTE))
    total = dst.execute("select count(*) from samples").fetchone()[0]
    print("\nseeded %d rows. samples now holds %d." % (len(rows), total))
    print("The mirror file was not modified and is no longer read by "
          "anything.")


def _fmt(ms):
    import datetime
    return datetime.datetime.fromtimestamp(ms / 1000.0).isoformat(" ", "seconds")


if __name__ == "__main__":
    main()
