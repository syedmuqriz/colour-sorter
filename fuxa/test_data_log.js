#!/usr/bin/env node
/**
 * Tests for the pure half of data_log.html.
 *
 *     node test_data_log.js
 *
 * The widget keeps every function that does not touch the DOM or the network
 * in one script block, exactly so this file can lift that block out and run
 * it in a bare V8 context. If a helper ever reaches for `document`, this test
 * stops working, which is the intended pressure.
 *
 * What this does NOT cover, stated rather than implied: the fetch loop, the
 * table markup, the download, and anything that needs a browser. Those were
 * checked by hand against the running FUXA; see README.
 */

'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SOURCE = path.join(__dirname, 'data_log.html');

function loadLib() {
    const html = fs.readFileSync(SOURCE, 'utf8');
    const m = /<script id="datalog-lib">([\s\S]*?)<\/script>/.exec(html);
    if (!m) { throw new Error('datalog-lib script block not found'); }
    const sandbox = { module: { exports: {} } };
    sandbox.self = sandbox;
    vm.runInNewContext(m[1], sandbox, { filename: 'datalog-lib' });
    return sandbox.module.exports;
}

const L = loadLib();

/** Minimal RFC 4180 reader, used to prove the export can be read back. */
function parseCsv(text) {
    const records = [];
    let field = '';
    let record = [];
    let quoted = false;
    for (let i = 0; i < text.length; i++) {
        const c = text[i];
        if (quoted) {
            if (c === '"') {
                if (text[i + 1] === '"') { field += '"'; i++; }
                else { quoted = false; }
            } else { field += c; }
            continue;
        }
        if (c === '"') { quoted = true; }
        else if (c === ',') { record.push(field); field = ''; }
        else if (c === '\r' && text[i + 1] === '\n') {
            record.push(field); field = '';
            records.push(record); record = [];
            i++;
        } else { field += c; }
    }
    if (field !== '' || record.length) { record.push(field); }
    if (record.length) { records.push(record); }
    return records;
}

let failures = 0;
function check(name, cond, detail) {
    if (cond) {
        console.log('  ok    ' + name);
    } else {
        console.log('  FAIL  ' + name + (detail ? ' -- ' + detail : ''));
        failures++;
    }
}
function eq(name, got, want) {
    check(name, JSON.stringify(got) === JSON.stringify(want),
          'got ' + JSON.stringify(got) + ', want ' + JSON.stringify(want));
}

// A fixed local-time instant: 14 Oct 2026, 19:40:00 local.
const NOW = new Date(2026, 9, 14, 19, 40, 0).getTime();
const DAY = 86400000;

console.log('date presets');
{
    const midnight = new Date(2026, 9, 14).getTime();
    eq('today starts at local midnight and ends now',
       L.presetRange('today', NOW), { from: midnight, to: NOW });
    eq('yesterday is a whole day and stops before today',
       L.presetRange('yesterday', NOW),
       { from: midnight - DAY, to: midnight - 1000 });
    eq('last 7 days spans seven local days including today',
       L.presetRange('last7', NOW), { from: midnight - 6 * DAY, to: NOW });
    eq('last 30 days spans thirty local days including today',
       L.presetRange('last30', NOW), { from: midnight - 29 * DAY, to: NOW });
    check('an unknown preset returns nothing rather than a guess',
          L.presetRange('nonsense', NOW) === null);
    check('yesterday cannot overlap today',
          L.presetRange('yesterday', NOW).to <
          L.presetRange('today', NOW).from);
}

console.log('range validation');
{
    check('a sane range passes',
          L.validateRange(NOW - DAY, NOW, NOW).ok);
    check('an empty range is rejected (from === to flips the API into ' +
          'current-value mode)',
          !L.validateRange(NOW, NOW, NOW).ok);
    check('a reversed range is rejected',
          !L.validateRange(NOW, NOW - DAY, NOW).ok);
    check('a range starting in the future is rejected',
          !L.validateRange(NOW + DAY, NOW + 2 * DAY, NOW).ok);
    check('a range ending in the future is rejected',
          !L.validateRange(NOW - DAY, NOW + DAY, NOW).ok);
    check('a range longer than the cap is rejected',
          !L.validateRange(NOW - 200 * DAY, NOW, NOW).ok);
    check('a non-numeric bound is rejected',
          !L.validateRange(NaN, NOW, NOW).ok);
    check('every rejection carries a message a reader can act on',
          [[NOW, NOW], [NaN, NOW], [NOW - 200 * DAY, NOW],
           [NOW - DAY, NOW + DAY]]
              .every(function (r) {
                  const v = L.validateRange(r[0], r[1], NOW);
                  return !v.ok && v.error.length > 10;
              }));
}

console.log('chunking');
{
    eq('a sub-day range is one chunk',
       L.chunkRange(1000, 2000, L.CHUNK_MS), [{ start: 1000, end: 2000 }]);
    // An exact multiple of the chunk size used to end on a zero-length
    // chunk. /api/daq reads from === to as a current-value request and
    // answers rows with no `dt`, which normalize() counted as malformed --
    // the page reported "13 malformed rows skipped" for a clean store.
    const chunks = L.chunkRange(0, 3 * DAY, DAY);
    check('an exact multiple of the chunk size does not end on a ' +
          'zero-length chunk',
          chunks.every(function (c) { return c.end > c.start; }),
          JSON.stringify(chunks));
    eq('the trailing instant is absorbed by the last real chunk',
       chunks, [{ start: 0, end: DAY - 1 },
                { start: DAY, end: 2 * DAY - 1 },
                { start: 2 * DAY, end: 3 * DAY }]);
    check('chunks are contiguous and never overlap',
          chunks.every(function (c, i) {
              return i === 0 || c.start === chunks[i - 1].end + 1;
          }));
    check('chunks cover the whole range exactly',
          chunks[0].start === 0 && chunks[chunks.length - 1].end === 3 * DAY);
    const remainder = L.chunkRange(0, 3 * DAY + 5000, DAY);
    check('a genuine remainder is still its own chunk',
          remainder.length === 4 &&
          remainder[3].start === 3 * DAY && remainder[3].end === 3 * DAY + 5000);
    check('no range the validator accepts produces a zero-length chunk',
          [1, 2, 3, 7, 30, 92].every(function (d) {
              return L.chunkRange(NOW - d * DAY, NOW, L.CHUNK_MS)
                      .every(function (c) { return c.end > c.start; });
          }));
    check('a 30-day range stays well inside the API rate limit',
          L.chunkRange(NOW - 30 * DAY, NOW, L.CHUNK_MS).length <= 31);
}

console.log('normalising the API reply');
{
    const metas = [
        { id: 't_totalCount', name: 'totalCount', category: 'COUNTER',
          unit: 'parts', mode: 'onchange' },
        { id: 't_anyFault', name: 'anyFault', category: 'EVENT', unit: '',
          mode: 'onchange', boolean: true }
    ];
    const reply = [
        [{ dt: 1000, value: '7' }, { dt: 3000, value: '8' }],
        [{ dt: 2000, value: true }]
    ];
    const got = L.normalize(reply, metas);
    check('every row is kept', got.rows.length === 3);
    check('rows carry the tag name, not the opaque sid',
          got.rows[0].name === 'totalCount');
    eq('sorting is by timestamp',
       L.sortRows(got.rows).map(function (r) { return r.ts; }),
       [1000, 2000, 3000]);

    const junk = L.normalize(
        [null, [{ dt: 'nonsense', value: 1 }, { value: 2 }, null,
                { dt: 5000 }]],
        metas);
    check('a null series is skipped rather than thrown on',
          junk.rows.length === 1);
    check('rows with an unusable timestamp are dropped and counted',
          junk.dropped === 3, 'dropped ' + junk.dropped);
    check('a row with no value survives as null, not as a fabricated zero',
          junk.rows[0].value === null);
    eq('a reply that is not an array yields nothing',
       L.normalize(undefined, metas).rows, []);
    eq('an empty reply yields nothing', L.normalize([[], []], metas).rows, []);
}

console.log('value display');
{
    const bool = { boolean: true };
    const state = { decode: { '0': 'IDLE', '1': 'RUNNING' } };
    check('booleans read as words', L.displayValue(bool, true) === 'TRUE' &&
          L.displayValue(bool, '0') === 'FALSE');
    check('a decoded state keeps its raw number alongside the word',
          L.displayValue(state, '1') === '1 (RUNNING)');
    check('an undecoded value is shown exactly as recorded',
          L.displayValue(state, '9') === '9');
    check('a missing value is shown as absent, never as zero',
          L.displayValue({}, null) === '—' &&
          L.displayValue({}, undefined) === '—' &&
          L.displayValue({}, '') === '—');
    check('zero is a value, not an absence',
          L.displayValue({}, 0) === '0');
}

console.log('CSV');
{
    eq('a plain cell is not quoted', L.csvCell('plain'), 'plain');
    eq('a comma forces quoting', L.csvCell('a,b'), '"a,b"');
    eq('a quote is doubled and the cell quoted', L.csvCell('say "hi"'),
       '"say ""hi"""');
    eq('a newline forces quoting', L.csvCell('a\nb'), '"a\nb"');
    eq('a carriage return forces quoting', L.csvCell('a\rb'), '"a\rb"');
    eq('null becomes empty, not the word null', L.csvCell(null), '');
    eq('undefined becomes empty', L.csvCell(undefined), '');
    eq('zero survives as zero', L.csvCell(0), '0');

    const rows = [
        { ts: NOW, name: 'totalCount', category: 'COUNTER', unit: 'parts',
          mode: 'onchange', value: '64' },
        { ts: NOW + 1000, name: 'odd,"tag"', category: 'EVENT', unit: '',
          mode: 'onchange', value: 'line\nbreak' },
        { ts: NOW + 2000, name: 'ratePerMin', category: 'METRIC',
          unit: 'parts/min', mode: 'sampled', value: null }
    ];
    const csv = L.toCsv(rows);
    check('a header row is written',
          csv.split('\r\n')[0] === L.CSV_HEADER.join(','));

    // Parsed back rather than eyeballed: the point of quoting is that a
    // reader recovers the original field, and only a parser proves that.
    const parsed = parseCsv(csv);
    check('every record survives a round trip through a CSV parser',
          parsed.length === 1 + rows.length,
          'parsed ' + parsed.length + ' records');
    check('every record has the same number of fields as the header',
          parsed.every(function (r) {
              return r.length === L.CSV_HEADER.length;
          }));
    check('a field holding a comma and quotes comes back intact',
          parsed[2][2] === 'odd,"tag"');
    check('a field holding a newline comes back intact',
          parsed[2][4] === 'line\nbreak');
    check('the raw recorded value is exported, not the decorated one',
          csv.indexOf(',64,') !== -1);
    check('the epoch stamp is exported alongside the local one',
          csv.indexOf(String(NOW)) !== -1);
    check('the local timestamp carries its UTC offset',
          /T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}/.test(L.localIso(NOW)));
    check('a null value exports as empty, not as the word null',
          csv.indexOf('null') === -1);
    check('the file ends with a newline so the last record is not dropped',
          /\r\n$/.test(csv));
    check('an empty result set still produces a header',
          L.toCsv([]).trimEnd() === L.CSV_HEADER.join(','));

    const name = L.csvFilename(NOW - DAY, NOW, false);
    check('the filename carries the range', /20261013-20261014\.csv$/.test(name),
          name);
    check('a truncated export says so in its filename',
          /_PARTIAL\.csv$/.test(L.csvFilename(NOW - DAY, NOW, true)));
}

console.log('pagination and bounds');
{
    const rows = [];
    for (let i = 0; i < 1234; i++) {
        rows.push({ ts: i, name: 't', category: '', unit: '', value: i });
    }
    const p1 = L.paginate(rows, 1, 250);
    eq('the first page is the first slice', [p1.start, p1.end, p1.pages],
       [1, 250, 5]);
    const last = L.paginate(rows, 99, 250);
    eq('a page beyond the end clamps to the last one',
       [last.page, last.start, last.end], [5, 1001, 1234]);
    const none = L.paginate([], 1, 250);
    eq('an empty set is one empty page', [none.page, none.pages, none.start],
       [1, 1, 0]);
    check('the row ceiling is finite and documented',
          L.MAX_ROWS > 0 && L.MAX_ROWS <= 100000);
    check('the day cap keeps a single query bounded',
          L.MAX_DAYS > 0 && L.MAX_DAYS <= 366);
}

console.log('coverage');
{
    const from = NOW - 60 * L.MS_MIN;
    const rows = [];
    for (let i = 0; i < 30; i++) {
        rows.push({ ts: from + i * L.MS_MIN, name: 'ratePerMin',
                    category: 'METRIC', unit: '', value: '18' });
    }
    rows.push({ ts: from, name: 'totalCount', category: 'COUNTER',
                unit: '', value: '1' });
    const cov = L.coverage(rows, from, NOW, 'ratePerMin');
    eq('half an hour of samples over an hour reads as 50%',
       [cov.minutes, cov.sampled, cov.percent], [60, 30, 50]);
    check('only the heartbeat tag counts towards coverage',
          cov.sampled === 30);
    const dup = L.coverage(
        [{ ts: from, name: 'ratePerMin' }, { ts: from + 1, name: 'ratePerMin' }],
        from, from + L.MS_MIN, 'ratePerMin');
    check('two samples in one minute count once', dup.sampled === 1);
    const empty = L.coverage([], from, NOW, 'ratePerMin');
    check('no samples reads as not measurable, not as 100%',
          empty.percent === 0 && empty.measurable === false);
}

// --------------------------------------------------------------------------
// Read-time de-duplication of Boolean records
// --------------------------------------------------------------------------
const BOOL_META = {
    t_anyFault: { id: 't_anyFault', name: 'anyFault', boolean: true,
                  group: 'faults' },
    t_eStopActive: { id: 't_eStopActive', name: 'eStopActive', boolean: true,
                     group: 'faults' },
    t_materialEmpty: { id: 't_materialEmpty', name: 'materialEmpty',
                       boolean: true, group: 'machine' },
    t_totalCount: { id: 't_totalCount', name: 'totalCount', boolean: false,
                    group: 'production' }
};

function row(ts, id, value, extra) {
    const meta = BOOL_META[id] || {};
    return Object.assign({ ts, id, name: meta.name || id, value,
                           category: '', unit: '', mode: '' }, extra || {});
}

console.log('boolean de-duplication');
{
    const rows = [
        row(1000, 't_materialEmpty', '0'),
        row(2000, 't_materialEmpty', '0'),   // repeat: byte neighbour moved
        row(3000, 't_materialEmpty', '0'),   // repeat
        row(4000, 't_materialEmpty', '1'),   // real transition
        row(5000, 't_materialEmpty', '1'),   // repeat
        row(6000, 't_materialEmpty', '0')    // real transition back
    ];
    const dd = L.dedupeBools(rows, BOOL_META);
    eq('only real transitions survive',
       dd.rows.map((r) => [r.ts, r.value]),
       [[1000, '0'], [4000, '1'], [6000, '0']]);
    check('the count of suppressed rows is reported', dd.removed === 3);
    eq('suppression is attributed per tag', dd.perTag, { materialEmpty: 3 });

    const first = L.dedupeBools([row(1000, 't_anyFault', '0')], BOOL_META);
    check('the first row of a tag is always kept', first.rows.length === 1);

    const alarm = L.dedupeBools([
        row(1000, 't_anyFault', '1'),
        row(2000, 't_anyFault', '0'),
        row(3000, 't_anyFault', '1')
    ], BOOL_META);
    check('no alarm transition is ever dropped',
          alarm.rows.length === 3 && alarm.removed === 0);

    const estop = L.dedupeBools([
        row(1000, 't_eStopActive', '0'),
        row(2000, 't_eStopActive', '1'),
        row(3000, 't_eStopActive', '1'),
        row(4000, 't_eStopActive', '0')
    ], BOOL_META);
    eq('an E-stop assertion and its clearance both survive',
       estop.rows.map((r) => r.value), ['0', '1', '0']);

    const mixed = L.dedupeBools([
        row(1000, 't_totalCount', '5'),
        row(2000, 't_totalCount', '5')
    ], BOOL_META);
    check('a non-boolean repeat is NOT touched -- a counter holding its ' +
          'value is a fact about the line, not driver noise',
          mixed.rows.length === 2 && mixed.removed === 0);

    const crossed = L.dedupeBools([
        row(1000, 't_anyFault', '1'),
        row(1500, 't_eStopActive', '1'),
        row(2000, 't_anyFault', '1')
    ], BOOL_META);
    check('de-duplication is per tag, not across tags',
          crossed.removed === 1 && crossed.rows.length === 2);

    const native = L.dedupeBools([
        row(1000, 't_anyFault', false),
        row(2000, 't_anyFault', '0')
    ], BOOL_META);
    check('a native false and the string "0" are the same value -- the ' +
          'storage layer maps bools back and the API does not',
          native.removed === 1);
}

// --------------------------------------------------------------------------
// Derived production events
// --------------------------------------------------------------------------
const EVCFG = {
    groups: [{ key: 'production', label: 'Production Events' },
             { key: 'machine', label: 'Machine Events' },
             { key: 'faults', label: 'Faults & E-stop' },
             { key: 'kpi', label: 'KPI Trends' }],
    production: [
        { name: 'greenCount', id: 't_greenCount', product: 'GREEN', lane: 1,
          logged: true },
        { name: 'blueCount', id: 't_blueCount', product: 'BLUE', lane: 2,
          logged: true },
        { name: 'metalCount', id: 't_metalCount', product: 'METAL', lane: 3,
          logged: true }
    ],
    roles: { total: 't_totalCount', reject: 't_totalFaultCount',
             target: 't_targetCount', done: 't_sortingDone',
             reset: 't_resetStats', state: 't_machineStatus',
             fault: 't_anyFault', estop: 't_eStopActive',
             material: 't_materialEmpty' },
    roleNames: { total: 'totalCount', reject: 'totalFaultCount',
                 target: 'targetCount', done: 'sortingDone',
                 reset: 'resetStats', state: 'machineStatus',
                 fault: 'anyFault', estop: 'eStopActive',
                 material: 'materialEmpty' },
    pollMs: 500
};

const NAMES = {
    t_greenCount: 'greenCount', t_blueCount: 'blueCount',
    t_metalCount: 'metalCount', t_totalCount: 'totalCount',
    t_totalFaultCount: 'totalFaultCount', t_targetCount: 'targetCount',
    t_sortingDone: 'sortingDone', t_resetStats: 'resetStats',
    t_machineStatus: 'machineStatus', t_ratePerMin: 'ratePerMin',
    t_anyFault: 'anyFault', t_eStopActive: 'eStopActive',
    t_materialEmpty: 'materialEmpty'
};

function r2(ts, id, value, mode) {
    return { ts, id, name: NAMES[id] || id, value,
             category: '', unit: '', mode: mode || '' };
}

console.log('derived production events');
{
    // A baseline for each counter, a target, then three parts down lane 1.
    const rows = [
        r2(1000, 't_targetCount', '5'),
        r2(1000, 't_sortingDone', '0'),
        r2(1000, 't_greenCount', '0'),
        r2(1000, 't_totalCount', '0'),
        r2(2000, 't_greenCount', '1'),
        r2(2000, 't_totalCount', '1'),
        r2(3000, 't_greenCount', '2'),
        r2(3000, 't_totalCount', '2')
    ];
    const out = L.deriveEvents(rows, EVCFG);
    const prod = out.events.filter((e) => e.type === 'PRODUCTION');
    check('one event per counter increase, not one per row',
          prod.length === 2, 'got ' + prod.length);
    eq('each event carries its product and lane',
       prod.map((e) => [e.product, e.lane]), [['GREEN', 1], ['GREEN', 1]]);
    eq('the delta is the increase and the count is the new level, so two ' +
       'single steps read as +1 twice rather than +1 then +2',
       prod.map((e) => [e.delta, e.count]), [[1, 1], [1, 2]]);
    check('totalCount does not produce production events of its own -- ' +
          'that would double every part',
          !out.events.some((e) => e.type === 'PRODUCTION' &&
                                  e.name === 'totalCount'));
    check('the batch is reported against the recorded target',
          prod[0].batch.known === true && prod[0].batch.target === 5);
    check('batch completion comes from sortingDone, not from the count',
          prod[1].batch.done === false);
    eq('the first record of a counter is a baseline, never an event',
       out.notes.baseline.map((b) => b.name), ['greenCount']);
}

console.log('multi-step deltas');
{
    const rows = [
        r2(1000, 't_metalCount', '4'),
        r2(2000, 't_metalCount', '6')     // two parts inside one poll
    ];
    const out = L.deriveEvents(rows, EVCFG);
    const prod = out.events.filter((e) => e.type === 'PRODUCTION');
    check('a step of two is one event of magnitude two, not two events',
          prod.length === 1 && prod[0].delta === 2);
    check('the multi-step case is counted so the page can explain it',
          out.notes.multiStep === 1);
    eq('no individual timestamps are invented',
       prod.map((e) => e.ts), [2000]);
}

console.log('counter resets');
{
    const rows = [
        r2(1000, 't_greenCount', '5'),
        r2(2000, 't_greenCount', '6'),
        r2(3000, 't_greenCount', '0'),    // reset
        r2(4000, 't_greenCount', '1')
    ];
    const out = L.deriveEvents(rows, EVCFG);
    const types = out.events.map((e) => e.type);
    eq('a decrease is a reset event, never negative production',
       types, ['PRODUCTION', 'COUNTER_RESET', 'PRODUCTION']);
    check('no production event carries a negative delta',
          out.events.every((e) => e.delta === undefined || e.delta > 0));
    const reset = out.events.find((e) => e.type === 'COUNTER_RESET');
    eq('the reset states what it went from and to',
       [reset.from, reset.to], [6, 0]);
    check('resets are counted', out.notes.resets === 1);

    const pulsed = L.deriveEvents([
        r2(1000, 't_resetStats', '0'),
        r2(2000, 't_resetStats', '1')
    ], EVCFG);
    check('a resetStats pulse is its own event',
          pulsed.events.some((e) => e.type === 'RESET_PULSE'));
    check('the idle state of resetStats is not an event',
          pulsed.events.filter((e) => e.type === 'RESET_PULSE').length === 1);
}

console.log('stale snapshots');
{
    // totalCount is recorded, a reset happens, then a lane counter moves.
    // The total in that event's snapshot predates the reset, so it describes
    // a run that has been cleared.
    const rows = [
        r2(1000, 't_totalCount', '40'),
        r2(2000, 't_greenCount', '10'),
        r2(3000, 't_greenCount', '0'),      // reset
        r2(4000, 't_greenCount', '1')
    ];
    const out = L.deriveEvents(rows, EVCFG);
    const after = out.events.filter((e) => e.type === 'PRODUCTION').pop();
    check('a snapshot value older than the last reset is flagged stale',
          after.snapshot.total.stale === true);
    check('the snapshot still reports the value and its age rather than ' +
          'hiding it',
          after.snapshot.total.value === '40' &&
          after.snapshot.total.ageMs === 3000);

    const clean = L.deriveEvents([
        r2(1000, 't_totalCount', '1'),
        r2(1000, 't_greenCount', '0'),
        r2(2000, 't_greenCount', '1'),
        r2(2000, 't_totalCount', '2')
    ], EVCFG);
    const ev = clean.events.filter((e) => e.type === 'PRODUCTION')[0];
    check('a snapshot with no reset behind it is not flagged',
          ev.snapshot.total.stale === false);
}

console.log('missing batch information');
{
    const noTarget = L.deriveEvents([
        r2(1000, 't_greenCount', '0'),
        r2(2000, 't_greenCount', '1')
    ], EVCFG);
    const ev = noTarget.events.filter((e) => e.type === 'PRODUCTION')[0];
    check('with no recorded target the batch is unknown, not not-met',
          ev.batch.known === false);
    check('the reason is stated', /targetCount/.test(ev.batch.why));
    check('unknown batches are counted', noTarget.notes.unknownBatch === 1);

    const noDone = L.deriveEvents([
        r2(1000, 't_targetCount', '5'),
        r2(1000, 't_greenCount', '0'),
        r2(2000, 't_greenCount', '1')
    ], EVCFG);
    const ev2 = noDone.events.filter((e) => e.type === 'PRODUCTION')[0];
    check('a target with no sortingDone leaves completion null, not false',
          ev2.batch.known === true && ev2.batch.done === null);
    check('completion is never inferred from the count reaching the target',
          /sortingDone/.test(ev2.batch.doneWhy));

    // A build where the roles are not logged at all.
    const bare = Object.assign({}, EVCFG, {
        roles: { total: 't_totalCount', reject: null, target: null,
                 done: null, reset: null, state: null }
    });
    const out = L.deriveEvents([
        r2(1000, 't_greenCount', '0'),
        r2(2000, 't_greenCount', '1')
    ], bare);
    check('an unlogged role is named rather than silently skipped',
          out.notes.missingRoles.indexOf('target') >= 0);
}

console.log('safety events survive derivation');
{
    const rows = [
        r2(1000, 't_eStopActive', '0'),
        r2(2000, 't_eStopActive', '1'),
        r2(3000, 't_eStopActive', '0'),
        r2(4000, 't_machineStatus', '1'),
        r2(5000, 't_machineStatus', '2')
    ];
    const out = L.deriveEvents(rows, EVCFG);
    const types = out.events.map((e) => e.type);
    check('an E-stop assertion and its clearance are both events',
          types.indexOf('ESTOP_SET') >= 0 && types.indexOf('ESTOP_CLEAR') >= 0);
    check('a machine state change is an event',
          types.indexOf('STATE') >= 0);
    eq('safety events land in the faults group',
       out.events.filter((e) => e.type.indexOf('ESTOP') === 0)
         .map((e) => e.group), ['faults', 'faults']);
    eq('a state change lands in the machine group',
       out.events.filter((e) => e.type === 'STATE').map((e) => e.group),
       ['machine']);
    check('a leading 0 is a baseline, not a clearance -- claiming an E-stop ' +
          'had just been released would be a fabricated transition',
          out.events.filter((e) => e.type === 'ESTOP_CLEAR').length === 1 &&
          out.notes.baseline.some((b) => b.name === 'eStopActive'));

    // The opposite case: the range opens with the E-stop already asserted.
    const already = L.deriveEvents([
        r2(1000, 't_eStopActive', '1'),
        r2(2000, 't_eStopActive', '0')
    ], EVCFG);
    const first = already.events[0];
    check('an E-stop already asserted when the range opens is still an event',
          first.type === 'ESTOP_SET' && first.atRangeStart === true);
    check('and it says it was not a transition',
          /not a transition/.test(L.eventDetail(first)));
    check('its clearance follows normally',
          already.events[1].type === 'ESTOP_CLEAR');
}

console.log('rows from one poll are one poll');
{
    // sortRows puts greenCount before totalCount at equal timestamps. Walking
    // row by row built a lane event whose total snapshot was a poll stale.
    const rows = L.sortRows([
        { ts: 1000, id: 't_greenCount', name: 'greenCount', value: '0',
          category: '', unit: '', mode: '' },
        { ts: 1000, id: 't_totalCount', name: 'totalCount', value: '0',
          category: '', unit: '', mode: '' },
        { ts: 2000, id: 't_totalCount', name: 'totalCount', value: '1',
          category: '', unit: '', mode: '' },
        { ts: 2000, id: 't_greenCount', name: 'greenCount', value: '1',
          category: '', unit: '', mode: '' }
    ]);
    const out = L.deriveEvents(rows, EVCFG);
    const ev = out.events.filter((e) => e.type === 'PRODUCTION')[0];
    check('the total read in the same poll is in the snapshot, not the ' +
          'previous one',
          ev.snapshot.total.value === '1', JSON.stringify(ev.snapshot.total));
    check('and its age is zero, because both were read at the same instant',
          ev.snapshot.total.ageMs === 0);
    check('the lane count and the total agree, which is the cross-check the ' +
          'whole derivation rests on',
          Number(ev.count) === Number(ev.snapshot.total.value));
}

console.log('a poll is a tolerance, not an identical millisecond');
{
    // The case the live batch of 2026-10-15 exposed. The driver writes one
    // poll's rows 0-30 ms apart, so grouping on an identical timestamp split
    // the poll and the lane event snapshotted the PREVIOUS poll's total:
    // LANE COUNT 1 beside TOTAL 0, because totalCount's row was 1 ms later.
    const skewed = L.sortRows([
        r2(1000, 't_totalCount', '0'),
        r2(1000, 't_greenCount', '0'),
        r2(120945, 't_greenCount', '1'),
        r2(120946, 't_totalCount', '1')      // same poll, one millisecond on
    ]);
    const out = L.deriveEvents(skewed, EVCFG);
    const ev = out.events.filter((e) => e.type === 'PRODUCTION')[0];
    check('a row one millisecond later is the same poll',
          ev.snapshot.total.value === '1',
          JSON.stringify(ev.snapshot.total));
    check('and its age is zero, not the gap back to the previous poll',
          ev.snapshot.total.ageMs === 0, JSON.stringify(ev.snapshot.total));
    check('the lane count and the total agree again',
          Number(ev.count) === Number(ev.snapshot.total.value));

    // 30 ms is the widest skew measured on the live batch.
    const wide = L.deriveEvents(L.sortRows([
        r2(1000, 't_totalCount', '0'),
        r2(1000, 't_greenCount', '0'),
        r2(5000, 't_greenCount', '1'),
        r2(5030, 't_totalCount', '1')
    ]), EVCFG);
    const wev = wide.events.filter((e) => e.type === 'PRODUCTION')[0];
    check('a 30 ms skew is still one poll',
          wev.snapshot.total.value === '1' && wev.snapshot.total.ageMs === 0,
          JSON.stringify(wev.snapshot.total));

    // And the tolerance must not swallow a genuine second poll. 500 ms is
    // the real poll period; the tolerance is a tenth of it.
    const twoPolls = L.deriveEvents(L.sortRows([
        r2(1000, 't_totalCount', '0'),
        r2(1000, 't_greenCount', '0'),
        r2(5000, 't_greenCount', '1'),
        r2(5500, 't_totalCount', '1')
    ]), EVCFG);
    const tev = twoPolls.events.filter((e) => e.type === 'PRODUCTION')[0];
    check('a row a whole poll later is NOT folded in, so no future record ' +
          'populates an earlier event',
          tev.snapshot.total.value === '0' && tev.snapshot.total.ageMs === 4000,
          JSON.stringify(tev.snapshot.total));

    check('no snapshot ever reports a negative age',
          [out, wide, twoPolls].every(function (o) {
              return o.events.every(function (e) {
                  var sn = e.snapshot || {};
                  return ['total', 'reject'].every(function (k) {
                      return !sn[k] || sn[k].ageMs >= 0;
                  }) && (!sn.lanes || Object.keys(sn.lanes).every(function (l) {
                      return !sn.lanes[l] || sn.lanes[l].ageMs >= 0;
                  }));
              });
          }));

    // Timestamps, lanes, deltas and counts must be untouched by any of this.
    eq('the tolerance changes no timestamp, lane, delta or count',
       out.events.filter((e) => e.type === 'PRODUCTION')
          .map((e) => [e.ts, e.product, e.lane, e.delta, e.count]),
       [[120945, 'GREEN', 1, 1, 1]]);
}

console.log('staleness under the poll tolerance');
{
    // A counter read in the SAME poll as a reset already reflects it, so it
    // must not be flagged stale against it.
    const sameP = L.deriveEvents(L.sortRows([
        r2(1000, 't_totalCount', '40'),
        r2(1000, 't_greenCount', '9'),
        r2(5000, 't_greenCount', '0'),      // reset
        r2(5010, 't_totalCount', '0'),      // same poll
        r2(9000, 't_greenCount', '1'),
        r2(9005, 't_totalCount', '1')
    ]), EVCFG);
    const after = sameP.events.filter((e) => e.type === 'PRODUCTION').pop();
    check('a value read in the reset poll is not stale for a later event',
          after.snapshot.total.stale === false,
          JSON.stringify(after.snapshot.total));
    check('and it is the post-reset value, not the pre-reset one',
          after.snapshot.total.value === '1');

    // A value genuinely older than the reset is still flagged.
    const older = L.deriveEvents(L.sortRows([
        r2(1000, 't_totalCount', '40'),
        r2(5000, 't_greenCount', '9'),
        r2(9000, 't_greenCount', '0'),      // reset, its own poll
        r2(13000, 't_greenCount', '1')
    ]), EVCFG);
    const oev = older.events.filter((e) => e.type === 'PRODUCTION').pop();
    check('a value from before the reset poll is still flagged stale',
          oev.snapshot.total.stale === true,
          JSON.stringify(oev.snapshot.total));
}

console.log('group filtering');
{
    const events = [
        { ts: 1, type: 'PRODUCTION', group: 'production' },
        { ts: 2, type: 'STATE', group: 'machine' },
        { ts: 3, type: 'ESTOP_SET', group: 'faults' },
        { ts: 4, type: 'KPI', group: 'kpi' }
    ];
    eq('each group returns only its own events',
       ['production', 'machine', 'faults', 'kpi'].map(
           (g) => L.filterGroup(events, g, {}).length),
       [1, 1, 1, 1]);
    check('no group returns everything',
          L.filterGroup(events, '', {}).length === 4);
    check('an unknown group returns nothing rather than everything',
          L.filterGroup(events, 'nonsense', {}).length === 0);

    // Records carry no group of their own; it comes from the tag metadata.
    const rows = [row(1000, 't_anyFault', '1'),
                  row(2000, 't_totalCount', '3')];
    eq('records are grouped through their tag metadata',
       [L.filterGroup(rows, 'faults', BOOL_META).length,
        L.filterGroup(rows, 'production', BOOL_META).length], [1, 1]);
}

console.log('event CSV export');
{
    const rows = [
        r2(1000, 't_targetCount', '5'),
        r2(1000, 't_sortingDone', '0'),
        r2(1000, 't_greenCount', '0'),
        r2(1000, 't_totalCount', '0'),
        r2(2000, 't_greenCount', '2'),
        r2(2000, 't_totalCount', '2')
    ];
    const out = L.deriveEvents(rows, EVCFG);
    const csv = L.toEventCsv(out.events);
    const parsed = parseCsv(csv);
    eq('the header is the declared event header',
       parsed[0], L.EVENT_CSV_HEADER);
    check('every event is a record and the file round-trips',
          parsed.length === out.events.length + 1);
    const prodRow = parsed.find((rec) => rec[2] === 'PRODUCTION');
    check('the export carries product, lane and delta',
          prodRow[5] === 'GREEN' && prodRow[6] === '1' && prodRow[7] === '2');
    check('the export carries the raw counter snapshot, not a word',
          prodRow[9] === '2');
    check('the event filename is distinct from the record filename',
          L.eventCsvFilename(NOW - DAY, NOW) !==
          L.csvFilename(NOW - DAY, NOW));
    check('a truncated event export says so in its filename',
          /_PARTIAL/.test(L.eventCsvFilename(NOW - DAY, NOW, true)));
}

console.log('the record export is unchanged by any of this');
{
    const rows = [row(1000, 't_totalCount', '3')];
    const parsed = parseCsv(L.toCsv(rows));
    eq('the record CSV still uses its own header',
       parsed[0], L.CSV_HEADER);
    check('the two headers are different documents',
          L.CSV_HEADER.length !== L.EVENT_CSV_HEADER.length);
}

console.log();
if (failures) {
    console.log(failures + ' FAILURE(S)');
    process.exit(1);
}
console.log('All widget checks passed.');
