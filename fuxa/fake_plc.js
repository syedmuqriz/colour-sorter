#!/usr/bin/env node
/**
 * Fake S7-1500 for testing the FUXA screen without PLCSIM Advanced.
 *
 *   node fake_plc.js [bind_ip] [targetCount]
 *   node fake_plc.js 127.0.0.1 50
 *
 * Serves a single DB1 of 170 bytes on port 102 and runs a crude simulation of
 * the sorting line so that every bound element on the FUXA screen has
 * something to move for. Generate the project with the same bind IP.
 *
 * This is a test fixture, NOT a model of the real PLC program. It makes no
 * attempt to reproduce the real logic, the real timings, or the three known
 * limitations of the real machine (level-based colour comparison, unconfirmed
 * diversion, queue depth of one). A screen that looks right against this
 * proves the bindings resolve and the addresses are self-consistent. It proves
 * nothing whatsoever about the PLC.
 *
 * Byte 116 holds the hmi* command bits and is the one byte this process never
 * writes.
 *
 * RegisterArea does NOT share the local buffer with the server -- it takes a
 * copy, so writing the local buffer in place leaves the served DB at zero
 * forever. Each scan therefore has to GetArea the served copy (which carries
 * any client write), take byte 116 from it, run the logic, and SetArea the
 * result back.
 */

'use strict';

const snap7 = require('node-snap7');

const BIND_IP = process.argv[2] || '127.0.0.1';
const TARGET = parseInt(process.argv[3] || '50', 10);

const DB1_SIZE = 170;
const CMD_BYTE = 116; // hmiStart/hmiStop/hmiReset/hmiResetGreen/Blue/Metal
const TICK_MS = 100;

const db1 = Buffer.alloc(DB1_SIZE);

// -- DB1 accessors ---------------------------------------------------------
function setBit(byte, bit, on) {
  if (byte === CMD_BYTE) throw new Error('refusing to write byte 116');
  if (on) db1[byte] |= 1 << bit;
  else db1[byte] &= ~(1 << bit);
}
function getBit(byte, bit) {
  return (db1[byte] & (1 << bit)) !== 0;
}
function setDInt(offset, value) {
  db1.writeInt32BE(value | 0, offset);
}
function setInt(offset, value) {
  db1.writeInt16BE(value | 0, offset);
}

// addresses, mirroring generate_fuxa_project.py
const B = {
  start: [0, 0], stop: [0, 1], reset: [0, 2],
  entry1: [0, 7], entry2: [1, 0], entry3: [1, 1],
  final1: [1, 2], final2: [1, 3], final3: [1, 4],
  p1Fwd: [1, 5], p1Rev: [1, 6], p2Fwd: [1, 7], p2Rev: [2, 0],
  run: [12, 6], eStopActive: [13, 0],
  greenFull: [26, 0], metalFull: [26, 1], blueFull: [26, 2],
  sortingDone: [26, 3],
  outConvey6m: [32, 0], outConveyCurved: [32, 1], outConveyInfeed: [32, 2],
  outLane1: [32, 3], outLane2: [32, 4], outLane3: [32, 5],
  blueFault: [46, 0], greenFault: [46, 1], metalFault: [46, 2],
  anyFault: [46, 3],
  resetStats: [76, 0], modeAuto: [76, 1],
  hmiStart: [116, 0], hmiStop: [116, 1], hmiReset: [116, 2],
  hmiResetGreen: [116, 3], hmiResetBlue: [116, 4], hmiResetMetal: [116, 5],
  stackGreen: [136, 0], stackYellow: [136, 1], stackRed: [136, 2],
  alarmSiren: [136, 3], materialEmpty: [136, 5],
};
const D = {
  vision1: 4, vision2: 8, greenCount: 14, blueCount: 18, metalCount: 22,
  targetCount: 28, totalCount: 56, totalFaultCount: 72, ratePerMin: 82,
  runMinute: 86, machineStatus: 118, sessionCount: 128, grandTotalCount: 132,
  // Lane progress as a percentage of targetCount.
  //
  // These three offsets are THIS SIMULATOR'S CHOICE, not the real PLC's. The
  // real DB1 measures 162 bytes and already holds two unrecorded Int members
  // at 158 and 160, so the real greenPct will not land here. Read the real
  // offsets off the TIA DB editor. These exist only so the generator's percent
  // path can be exercised without touching TIA.
  greenPct: 158, bluePct: 162, metalPct: 166,
};
const W = {
  pusher1State: 138, pusher2State: 140, animFrame: 144, infeedAnim: 146,
  mainAnim: 148, lane1Anim: 150, lane2Anim: 152, lane3Anim: 154,
  curvedAnim: 156,
};

const bit = (name, on) => setBit(B[name][0], B[name][1], on);
const readBit = (name) => getBit(B[name][0], B[name][1]);

// -- simulation state ------------------------------------------------------
// Belt coordinate: 0 at the infeed (right of screen), 100 at the end of
// lane 3 (left). Material flows in increasing coordinate, i.e. right to left.
const VISION1_AT = 34, PUSHER1_AT = 40;
const VISION2_AT = 58, PUSHER2_AT = 64;

const COLOURS = [1, 4, 7]; // 1 BLUE -> lane 2, 4 GREEN -> lane 1, 7 METAL

let running = false;
let tick = 0;
let frame = 0;
let parts = [];
let spawnIn = 0;
let counts = { green: 0, blue: 0, metal: 0 };
let totalFault = 0;
let session = 0;
let grandTotal = 0;
let startedAt = 0;
let completions = []; // timestamps, for ratePerMin
let laneEvents = []; // {lane, t} -> drives the entry/final sensors
let prevCmd = { start: false, stop: false, reset: false };

const pushers = [
  { at: PUSHER1_AT, colour: 4, state: 0, timer: 0, lane: 1 },
  { at: PUSHER2_AT, colour: 1, state: 0, timer: 0, lane: 2 },
];

function resetStats() {
  counts = { green: 0, blue: 0, metal: 0 };
  totalFault = 0;
  session = 0;
  completions = [];
}

function laneFull(lane) {
  const c = lane === 1 ? counts.green : lane === 2 ? counts.blue : counts.metal;
  return c >= TARGET;
}

function allFull() {
  return laneFull(1) && laneFull(2) && laneFull(3);
}

function credit(lane) {
  if (lane === 1) counts.green += 1;
  else if (lane === 2) counts.blue += 1;
  else counts.metal += 1;
  session += 1;
  grandTotal += 1;
  completions.push(Date.now());
  laneEvents.push({ lane, t: tick });
}

// -- one scan --------------------------------------------------------------
function scan() {
  tick += 1;

  // Pull the served copy back so that whatever FUXA wrote into byte 116 is
  // visible to the logic below. Only byte 116 is taken: everything else in
  // the served copy came from this process on the previous scan.
  const served = server.GetArea(server.srvAreaDB, 1);
  if (served && served.length > CMD_BYTE) db1[CMD_BYTE] = served[CMD_BYTE];

  // ---- command bits (edge detected, exactly as the PLC would) ----------
  const cmd = {
    start: readBit('hmiStart'),
    stop: readBit('hmiStop'),
    reset: readBit('hmiReset'),
  };
  if (cmd.start && !prevCmd.start && !allFull()) {
    running = true;
    if (!startedAt) startedAt = Date.now();
  }
  if (cmd.stop && !prevCmd.stop) running = false;
  if (cmd.reset && !prevCmd.reset) {
    bit('greenFault', false);
    bit('blueFault', false);
    bit('metalFault', false);
    bit('materialEmpty', false);
  }
  if (readBit('hmiResetGreen')) counts.green = 0;
  if (readBit('hmiResetBlue')) counts.blue = 0;
  if (readBit('hmiResetMetal')) counts.metal = 0;
  if (readBit('resetStats')) resetStats();
  prevCmd = cmd;

  // target-driven automatic stop
  if (allFull()) running = false;

  // ---- material transport ---------------------------------------------
  if (running) {
    if (spawnIn <= 0) {
      parts.push({ pos: 0, colour: COLOURS[(Math.random() * 3) | 0] });
      spawnIn = 22 + ((Math.random() * 10) | 0);
    }
    spawnIn -= 1;
    for (const p of parts) p.pos += 1.2;
  }

  // vision sensors read live, at the point of detection
  let v1 = 0, v2 = 0;
  for (const p of parts) {
    if (Math.abs(p.pos - VISION1_AT) < 3) v1 = p.colour;
    if (Math.abs(p.pos - VISION2_AT) < 3) v2 = p.colour;
  }
  setDInt(D.vision1, v1);
  setDInt(D.vision2, v2);

  // ---- pushers ---------------------------------------------------------
  // 0 HOME (rev made), 1 MOVING (neither), 2 EXTENDED (fwd made)
  pushers.forEach((ph, i) => {
    if (ph.state === 0) {
      const hit = parts.find(
        (p) => p.colour === ph.colour && Math.abs(p.pos - ph.at) < 2
      );
      if (running && hit && !laneFull(ph.lane)) {
        ph.target = hit;
        ph.state = 1;
        ph.timer = 3;
      }
    } else if (ph.state === 1 && --ph.timer <= 0) {
      if (ph.extending === undefined || ph.extending) {
        ph.state = 2;
        ph.timer = 4;
        ph.extending = false;
        parts = parts.filter((p) => p !== ph.target);
        credit(ph.lane);
      } else {
        ph.state = 0;
        ph.extending = undefined;
      }
    } else if (ph.state === 2 && --ph.timer <= 0) {
      ph.state = 1;
      ph.timer = 3;
      ph.extending = false;
    }
    const n = i + 1;
    setInt(n === 1 ? W.pusher1State : W.pusher2State, ph.state);
    bit('p' + n + 'Fwd', ph.state === 2);
    bit('p' + n + 'Rev', ph.state === 0);
  });

  // anything still on the belt past the curve falls into lane 3 (metal)
  const fell = parts.filter((p) => p.pos >= 96);
  if (fell.length) {
    parts = parts.filter((p) => p.pos < 96);
    for (const p of fell) {
      if (!laneFull(3)) credit(3);
      else totalFault += 1; // overshoot with lane 3 full: a mis-sort
    }
  }

  // ---- lane sensors ----------------------------------------------------
  laneEvents = laneEvents.filter((e) => tick - e.t < 60);
  for (const lane of [1, 2, 3]) {
    const ev = laneEvents.filter((e) => e.lane === lane);
    const age = (lo, hi) => ev.some((e) => tick - e.t >= lo && tick - e.t < hi);
    bit('entry' + lane, age(0, 5));
    bit('final' + lane, age(40, 45)); // ~4 s entry-to-final, per the report
  }

  // ---- outputs ---------------------------------------------------------
  bit('run', running);
  bit('modeAuto', true);
  for (const o of ['outConvey6m', 'outConveyCurved', 'outConveyInfeed',
    'outLane1', 'outLane2', 'outLane3']) {
    bit(o, running);
  }

  // ---- animation -------------------------------------------------------
  // The PLC derives animFrame 0..3 from a 2 Hz clock edge; each conveyor
  // reports frame+1 while its output is on and 0 while it is off.
  if (tick % 5 === 0) frame = (frame + 1) % 4;
  setInt(W.animFrame, frame);
  const animOf = (outName) => (readBit(outName) ? frame + 1 : 0);
  setInt(W.infeedAnim, animOf('outConveyInfeed'));
  setInt(W.mainAnim, animOf('outConvey6m'));
  setInt(W.curvedAnim, animOf('outConveyCurved'));
  setInt(W.lane1Anim, animOf('outLane1'));
  setInt(W.lane2Anim, animOf('outLane2'));
  setInt(W.lane3Anim, animOf('outLane3'));

  // ---- counters and status --------------------------------------------
  setDInt(D.greenCount, counts.green);
  setDInt(D.blueCount, counts.blue);
  setDInt(D.metalCount, counts.metal);
  setDInt(D.targetCount, TARGET);
  const total = counts.green + counts.blue + counts.metal;
  setDInt(D.totalCount, total);
  setDInt(D.totalFaultCount, totalFault);
  setDInt(D.sessionCount, session);
  setDInt(D.grandTotalCount, grandTotal);

  const now = Date.now();
  completions = completions.filter((t) => now - t < 60000);
  setDInt(D.ratePerMin, completions.length);
  setDInt(D.runMinute, startedAt ? Math.floor((now - startedAt) / 60000) : 0);

  // pct = count * 100 / MAX(targetCount, 1), exactly as the PLC network does
  // it. The MAX is the guard: a bare divide faults the CPU the moment an
  // operator sets the target to zero. No clamp at 100 -- an overrun simply
  // leaves the top bar segment lit.
  const safeTarget = Math.max(TARGET, 1);
  setDInt(D.greenPct, Math.floor((counts.green * 100) / safeTarget));
  setDInt(D.bluePct, Math.floor((counts.blue * 100) / safeTarget));
  setDInt(D.metalPct, Math.floor((counts.metal * 100) / safeTarget));

  bit('greenFull', laneFull(1));
  bit('blueFull', laneFull(2));
  bit('metalFull', laneFull(3));
  bit('sortingDone', allFull());

  const fault = readBit('greenFault') || readBit('blueFault') ||
    readBit('metalFault') || readBit('materialEmpty');
  bit('anyFault', fault);
  bit('alarmSiren', fault);

  const eStop = readBit('eStopActive');
  setDInt(D.machineStatus, eStop ? 3 : fault ? 2 : running ? 1 : 0);

  bit('stackGreen', running && !fault);
  bit('stackYellow', !running && !fault);
  bit('stackRed', fault || eStop);

  server.SetArea(server.srvAreaDB, 1, db1);
}

// -- server ----------------------------------------------------------------
const server = new snap7.S7Server();

server.RegisterArea(server.srvAreaDB, 1, db1);
server.on('event', (e) => {
  const text = server.EventText(e);
  if (/error|refus|denied/i.test(text)) console.log('[server] ' + text);
});

server.StartTo(BIND_IP, (err) => {
  if (err) {
    console.error('could not bind ' + BIND_IP + ':102 -- ' +
      server.ErrorText(err));
    console.error('port 102 needs an elevated shell on Windows, and nothing ' +
      'else may already hold it');
    process.exit(1);
  }
  console.log('fake S7 PLC on ' + BIND_IP + ':102  rack 0  slot 1');
  console.log('DB1 = ' + DB1_SIZE + ' bytes, targetCount = ' + TARGET);
  console.log('byte 116 is never written here -- it is FUXA\'s to set');
  setInterval(scan, TICK_MS);
});

process.on('SIGINT', () => {
  server.Stop();
  process.exit(0);
});
