#!/usr/bin/env python3
"""Flatten FUXA's DAQ stores into one SQLite file Grafana can query.

    python daq_mirror.py --once
    python daq_mirror.py --interval 20        # keeps running

WHY THIS EXISTS, rather than pointing Grafana straight at FUXA's own files:

 1. FUXA's schema is `data(dt INTEGER, id INTEGER, value TEXT)` and the tag
    NAMES live in a second database, `daq-map_<device>.db`. Reading a named
    series means an ATTACH and a join, which the SQLite data-source plugin
    does not offer.
 2. The history is not one file. FUXA tokenises the store: every restart or
    day boundary closes the current file and moves it to `_db/archive/` with
    the window in its name. There are already twenty of them. A dashboard
    query would have to UNION the lot, by name, and the names change.
 3. The live file is being written by FUXA while Grafana reads it. A reader
    that takes a lock at the wrong moment makes the collector drop a sample,
    and the SQLite writer drops a sample SILENTLY -- no counter, no log line.

So this reads every store READ-ONLY and writes a flattened copy somewhere
else. The evidence files are never opened writable, never moved, never
deleted: archives are opened `mode=ro&immutable=1`, and the live file, which
genuinely does change under us, is opened `mode=ro` without that promise.

The mirror is disposable. It is rebuilt whole on every pass, so a deleted
mirror costs one cycle and nothing else. Nothing in it is a source of truth.

Output schema:

    samples(ts INTEGER, tag TEXT, device TEXT, value REAL, raw TEXT)
        ts     epoch milliseconds, exactly as FUXA recorded it (UTC)
        tag    the bare name: 'ratePerMin', not 't_ratePerMin'
        value  the numeric reading, or NULL when the text is not a number
        raw    the stored text, kept so a non-numeric value is still visible
    sources(file, device, rows, first_ts, last_ts, live)
    build(built_at, rows, sources, ok, note)

`build` is what the dashboard's freshness panel reads: if this adapter stops,
the mirror stops advancing, and a dashboard that cannot tell a dead collector
from an idle machine is worse than no dashboard.
"""

import argparse
import glob
import os
import re
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DB_DIR = os.path.join(HERE, "..", "fuxa", "runtime", "_db")
MIRROR = os.path.join(HERE, "mirror", "daq_mirror.db")

# daq-data_<device>_<stamp>.db            live
# daq-data_<device>_<from>_<to>.db        archived
DATA_RE = re.compile(r"^daq-data_(?P<dev>.+?)_(?P<stamps>\d{14}(?:_\d{14})?)\.db$")

TRUE_WORDS = {"true", "on", "yes"}
FALSE_WORDS = {"false", "off", "no"}


def numeric(raw):
    """The value as a number, or None if it is not one.

    Booleans arrive as '0'/'1' from the S7 driver and as 'true'/'false' from
    some others. Both are mapped, because a state timeline needs a number.
    Anything else stays None rather than becoming 0 -- a missing value and a
    zero are different facts and the dashboard draws them differently.
    """
    if raw is None:
        return None
    t = str(raw).strip()
    if t == "":
        return None
    low = t.lower()
    if low in TRUE_WORDS:
        return 1.0
    if low in FALSE_WORDS:
        return 0.0
    try:
        return float(t)
    except ValueError:
        return None


def ro_uri(path, immutable):
    uri = "file:" + path.replace("?", "%3f").replace("#", "%23") + "?mode=ro"
    if immutable:
        uri += "&immutable=1"
    return uri


def read_map(db_dir, device):
    """mapid -> bare tag name, from this device's map database."""
    path = os.path.join(db_dir, "daq-map_%s.db" % device)
    if not os.path.exists(path):
        return {}
    con = sqlite3.connect(ro_uri(path, False), uri=True)
    try:
        rows = con.execute("select mapid, name from data").fetchall()
    finally:
        con.close()
    # The S7 device's map stores the prefixed id in its name column
    # ('t_ratePerMin') while the FuxaServer device stores the bare name
    # ('uptimePct'). One series must not appear under two spellings, so the
    # prefix comes off here and 'tag' means the same thing for both devices.
    return {mapid: (name[2:] if name.startswith("t_") else name)
            for mapid, name in rows}


def store_files(db_dir):
    """Every DAQ data file, live and archived: path, device, live, stamps."""
    out = []
    for path in sorted(glob.glob(os.path.join(db_dir, "daq-data_*.db"))):
        m = DATA_RE.match(os.path.basename(path))
        if m:
            out.append((path, m.group("dev"), True, m.group("stamps")))
    arch = os.path.join(db_dir, "archive")
    for path in sorted(glob.glob(os.path.join(arch, "daq-data_*.db"))):
        m = DATA_RE.match(os.path.basename(path))
        if m:
            out.append((path, m.group("dev"), False, m.group("stamps")))
    return out


def store_key(device, stamps):
    """What identifies a store across its own rotation.

    FUXA names the live file `daq-data_<dev>_<start>.db` and renames it to
    `daq-data_<dev>_<start>_<end>.db` when it archives it. The start stamp
    survives that, so keying on it means a file already ingested is not
    ingested a second time under its archived name.
    """
    return "%s_%s" % (device, stamps.split("_")[0])


def read_store(path, live, after_rowid):
    """The rows of one store that this mirror has not taken yet.

    DAQ files are append-only, so rowid order is insert order and a rowid
    watermark is enough to read only what is new. That is what keeps each
    pass to a few rows and the write lock on the mirror to microseconds --
    the first version rebuilt all four thousand rows every twenty seconds
    and Grafana's panels failed with SQLITE_BUSY while it did.

    The live file is being appended to by FUXA. A read landing mid-commit
    raises DatabaseError rather than returning half a row; the caller leaves
    that file's watermark alone and tries again next pass.
    """
    con = sqlite3.connect(ro_uri(path, not live), uri=True, timeout=2.0)
    try:
        con.execute("pragma busy_timeout=2000")
        return con.execute("select rowid, dt, id, value from data "
                           "where rowid > ? order by rowid",
                           (after_rowid,)).fetchall()
    finally:
        con.close()


def open_mirror(mirror_path):
    os.makedirs(os.path.dirname(mirror_path), exist_ok=True)
    con = sqlite3.connect(mirror_path, timeout=10.0)
    # WAL so a reader is never blocked by this writer, and a busy timeout so
    # the writer waits rather than failing if it ever is.
    con.execute("pragma journal_mode=WAL")
    con.execute("pragma busy_timeout=10000")
    con.execute("pragma synchronous=NORMAL")
    con.execute("""create table if not exists samples (
                     ts integer not null, tag text not null,
                     device text not null, value real, raw text)""")
    con.execute("""create table if not exists sources (
                     key text primary key, file text, device text,
                     rows integer, first_ts integer, last_ts integer,
                     live integer, max_rowid integer)""")
    # A mirror written by an older version of this script has a `sources`
    # table without the rowid watermark. It is a cache, so the repair is to
    # throw it away and take every store again rather than to migrate it.
    cols = {r[1] for r in con.execute("pragma table_info(sources)")}
    if "max_rowid" not in cols:
        with con:
            con.execute("drop table sources")
            con.execute("delete from samples")
            con.execute("""create table sources (
                             key text primary key, file text, device text,
                             rows integer, first_ts integer,
                             last_ts integer, live integer,
                             max_rowid integer)""")
    con.execute("""create table if not exists build (
                     built_at integer, rows integer, sources integer,
                     ok integer, note text)""")
    con.execute("""create index if not exists ix_samples_tag_ts
                     on samples(tag, ts)""")
    con.execute("""create index if not exists ix_samples_ts
                     on samples(ts)""")
    return con


def build(db_dir, mirror_path, verbose=True, rebuild=False):
    db_dir = os.path.abspath(db_dir)
    maps = {}
    problems = []
    added = 0

    con = open_mirror(mirror_path)
    try:
        if rebuild:
            with con:
                con.execute("delete from samples")
                con.execute("delete from sources")
        state = {k: (r, mx) for k, r, mx in
                 con.execute("select key, rows, max_rowid from sources")}

        for path, device, live, stamps in store_files(db_dir):
            key = store_key(device, stamps)
            seen_rows, watermark = state.get(key, (0, 0))
            if device not in maps:
                maps[device] = read_map(db_dir, device)
            names = maps[device]
            try:
                raw_rows = read_store(path, live, watermark)
            except sqlite3.DatabaseError as exc:      # torn or locked read
                problems.append("%s: %s" % (os.path.basename(path), exc))
                continue
            batch = []
            first = last = None
            top = watermark
            for rowid, dt, mapid, value in raw_rows:
                top = max(top, rowid)
                name = names.get(mapid)
                if name is None:                      # a tag the map lost
                    continue
                batch.append((int(dt), name, device, numeric(value),
                              str(value)))
                first = dt if first is None else min(first, dt)
                last = dt if last is None else max(last, dt)
            # One short transaction per store. Nothing is deleted: the
            # mirror holds everything it has ever taken, and the evidence it
            # came from is untouched either way.
            with con:
                if batch:
                    con.executemany("insert into samples values (?,?,?,?,?)",
                                    batch)
                con.execute(
                    "insert into sources(key, file, device, rows, first_ts,"
                    " last_ts, live, max_rowid) values (?,?,?,?,?,?,?,?)\n"
                    "on conflict(key) do update set file=excluded.file,"
                    " rows=sources.rows+excluded.rows,"
                    " first_ts=coalesce(min(sources.first_ts,"
                    "                       excluded.first_ts),"
                    "                   excluded.first_ts, sources.first_ts),"
                    " last_ts=coalesce(max(sources.last_ts,"
                    "                      excluded.last_ts),"
                    "                  excluded.last_ts, sources.last_ts),"
                    " live=excluded.live, max_rowid=excluded.max_rowid",
                    (key, os.path.basename(path), device, len(batch), first,
                     last, 1 if live else 0, top))
            added += len(batch)

        with con:
            con.execute("delete from build")
            total = con.execute("select count(*) from samples").fetchone()[0]
            n_src = con.execute("select count(*) from sources").fetchone()[0]
            con.execute("insert into build values (?,?,?,?,?)",
                        (int(time.time() * 1000), total, n_src,
                         0 if problems else 1, "; ".join(problems)[:500]))
    finally:
        con.close()

    if verbose:
        print("%s  +%d rows%s"
              % (time.strftime("%H:%M:%S"), added,
                 ("  PROBLEMS: " + "; ".join(problems)) if problems else ""))
    return added, problems


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db-dir", default=DB_DIR, help="FUXA's _db directory")
    ap.add_argument("--mirror", default=MIRROR, help="mirror file to write")
    ap.add_argument("--interval", type=int, default=0,
                    help="seconds between passes; 0 runs once")
    ap.add_argument("--once", action="store_true",
                    help="one pass and exit, the default")
    ap.add_argument("--rebuild", action="store_true",
                    help="empty the mirror and take every store again")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    if args.once:
        args.interval = 0

    if not os.path.isdir(args.db_dir):
        raise SystemExit("no such DAQ directory: %s" % args.db_dir)
    first = True
    while True:
        try:
            build(args.db_dir, args.mirror, not args.quiet,
                  rebuild=args.rebuild and first)
            first = False
        except Exception as exc:                      # keep the loop alive
            print("build failed: %s" % exc, file=sys.stderr)
        if args.interval <= 0:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
