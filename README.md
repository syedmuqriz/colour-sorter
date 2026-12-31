<div align="center">

<img src="assets/hero.jpg" alt="Colour Sorting Line: a three-lane sorter built with TIA Portal, an S7-1500 and Factory I/O" width="100%">

<br><br>

![TIA Portal](https://img.shields.io/badge/TIA_Portal-V16-009999?style=flat-square)
![PLC](https://img.shields.io/badge/S7--1500-CPU_1516--3-009999?style=flat-square)
![HMI](https://img.shields.io/badge/HMI-KTP700_Basic-009999?style=flat-square)
![Language](https://img.shields.io/badge/language-Ladder-4b5bdc?style=flat-square)

![Factory I/O](https://img.shields.io/badge/Factory_I%2FO-2.5.10-f28c28?style=flat-square)
![Node-RED](https://img.shields.io/badge/Node--RED-SCADA-8f0000?style=flat-square)
![Grafana](https://img.shields.io/badge/Grafana-analytics-f46800?style=flat-square)
![License](https://img.shields.io/badge/license-MIT-2ea44f?style=flat-square)

| [Demo](#demo) | [Quick start](#quick-start) | [How it works](#how-it-works) |
|:---:|:---:|:---:|
| [Gallery](#gallery) | [I/O list](docs/io-list.md) | [Known gaps](#known-gaps) |

</div>

# Colour Sorting Line

A three-lane sorting station. Green, blue and metal parts arrive on one conveyor. Vision sensors read each part, two pushers move green and blue parts into their lanes, and metal parts go straight on to the third lane. The line stops by itself when every lane has reached its target.

The PLC program is written in Ladder for an S7-1500 and runs in PLCSIM Advanced. The plant is a Factory I/O scene. The whole system runs on one computer, with no real hardware.

```text
Infeed  →  Vision 1 + Pusher 1  →  Vision 2 + Pusher 2  →  End of line
                   ↓                        ↓                    ↓
              Lane 1 green             Lane 2 blue         Lane 3 metal
```

| Included | Count | What you get |
|---|:---:|---|
| Ladder blocks | 11 | 1 OB, 9 FBs and 1 FC, exported as XML |
| PLC tags | 36 | All inputs and outputs, in the [I/O list](docs/io-list.md) |
| Factory I/O scene | 1 | The complete plant, ready to open |
| HMI screens | 7 | Shown as pictures in the [gallery](#gallery) |
| SCADA | 2 | Node-RED (current) and FUXA (the earlier version) |
| Dashboard | 1 | Grafana production analytics |

## Demo

<div align="center">
<img src="docs/demo.gif" alt="Green, blue and metal parts moving into their own lanes in Factory I/O" width="800">

*The line in automatic mode. Recorded from Factory I/O.*
</div>

## Gallery

<table>
<tr>
<td align="center"><img src="docs/img/hmi-home.png" width="270" alt="HMI home screen with the line running"><br><b>Home</b><br>Live line and lane counts</td>
<td align="center"><img src="docs/img/hmi-overview.png" width="270" alt="HMI overview with all three lanes full at five of five"><br><b>Overview</b><br>All lanes full, line stopped</td>
<td align="center"><img src="docs/img/hmi-manual.png" width="270" alt="HMI manual screen with eight jog buttons"><br><b>Manual</b><br>Eight jog buttons</td>
</tr>
<tr>
<td align="center"><img src="docs/img/hmi-alarm.png" width="270" alt="HMI alarm list"><br><b>Alarm</b><br>Nine alarms in total</td>
<td align="center"><img src="docs/img/hmi-production.png" width="270" alt="HMI production statistics"><br><b>Production</b><br>Counts, faults, availability</td>
<td align="center"><img src="docs/img/hmi-diagnostic.png" width="270" alt="HMI diagnostic screen with sensor states"><br><b>Diagnostic</b><br>Live sensors and pushers</td>
</tr>
<tr>
<td align="center"><img src="docs/img/nodered-overview.png" width="270" alt="Node-RED overview page"><br><b>Node-RED</b><br>Control and status</td>
<td align="center"><img src="docs/img/fuxa-mimic-running.png" width="270" alt="FUXA plant mimic"><br><b>FUXA</b><br>Plant mimic, earlier SCADA</td>
<td align="center"><img src="docs/img/grafana-nodered-analytics.png" width="270" alt="Grafana production dashboard"><br><b>Grafana</b><br>Production history</td>
</tr>
</table>

## Quick Start

> [!IMPORTANT]
> The full TIA Portal project is not in this repository, because it holds HMI user accounts. You get the ladder blocks and tag tables as XML. They were exported from the working project, but importing them into an empty project has not been tested.

**You need:** TIA Portal V16, S7-PLCSIM Advanced and Factory I/O. Node-RED and Grafana are optional.

1. In TIA Portal, create a project with a **CPU 1516-3 PN/DP**.
2. Import `tia/tags/` and `tia/blocks/` with TIA Openness.
3. In the CPU properties, enable the **clock memory byte** at `MB10`. The red light and the HMI animation use it.
4. Start PLCSIM Advanced and download the program.
5. Open `factoryio/TIA_PRO1_PROJECT.factoryio` and connect it to the simulated PLC.
6. Set `Machine.targetCount` above 0, choose auto mode, then press **Reset** and **Start**.

For the SCADA, see [`nodered/README.md`](nodered/README.md). For the dashboard, see [`grafana/README.md`](grafana/README.md). Two Grafana files in `grafana/provisioning/` contain the path `D:\Project\colour-sorter`. Change it to your own folder.

## How It Works

- **One block for both pushers.** `PusherControl` gets its target colour as a parameter. Instance 1 looks for green (4) and instance 2 looks for blue (1).
- **One stroke at a time.** A pusher only starts from its home position. If the line stops, the pusher goes back home.
- **No part tracking needed.** Each vision sensor sits at its own pusher, so the pusher acts on the part in front of it.
- **Lane watchdog.** `LaneTransit` counts the parts inside each lane and raises a fault when a part does not reach the end in time. The time is set on the HMI, and the program does not accept less than 5 seconds.
- **Clean stop.** After Stop, the line sends no new parts and first empties the conveyor.
- **Target stop.** When all three lanes reach the target, the line stops and shows an alarm.
- **Auto and manual.** Manual mode can jog every conveyor and both pushers.

<details>
<summary><b>Program blocks</b></summary>

| Block | Instances | Job |
|---|:---:|---|
| `Main` OB1 | | Calls all the blocks below |
| `ReadInput` FB1 | 1 | Reads switches and sensors, makes the pulses |
| `MachineState` FB2 | 1 | Start, stop, E-stop latch and controlled stop |
| `ConveyorControl` FB3 | 1 | Runs the conveyors in auto and manual |
| `PusherControl` FB4 | 2 | Colour match and one pusher stroke |
| `LaneCounter` FB5 | 3 | Counts parts up to the target |
| `StatuLogic` FB6 | 1 | Alarms, lights, siren and statistics |
| `LaneTransit` FB7 | 3 | Parts in the lane and watchdog |
| `Diagnostic` FB8 | 1 | Fault totals and pusher cycles |
| `EmitterControl` FB9 | 1 | Chooses the next part to send |
| `WriteOutput` FC1 | | Writes all outputs |

</details>

<details>
<summary><b>Vision sensor values</b></summary>

| Value | Part | Goes to |
|:---:|---|---|
| 0 | No part | |
| 1 | Blue | Lane 2, by pusher 2 |
| 4 | Green | Lane 1, by pusher 1 |
| 7 | Metal | Lane 3, straight on |

</details>

## What's Inside

```text
colour-sorter/
├── tia/
│   ├── blocks/      ladder blocks and data blocks (XML)
│   └── tags/        PLC tag tables (XML)
├── factoryio/       the Factory I/O scene
├── nodered/         current SCADA, with its generator and tests
├── grafana/         production dashboard
├── fuxa/            earlier SCADA; Node-RED still uses its tag list
├── docs/            I/O list, demo and screenshots
└── assets/          pictures for this page
```

## Tests

The SCADA files have their own tests, and they do not need a PLC:

```powershell
python nodered/test_flows.py     # 445 checks
cd fuxa
python check_layout.py
node test_data_log.js
```

These three passed on 31 December 2026. `fuxa/test_daq_config.py` also needs the FUXA runtime folder, which is not included here. The ladder program was tested by running the line in simulation, up to all three lanes full at 5 of 5.

## Known Gaps

This project was tested in simulation only. A review of the exported blocks also found these problems, which are **not fixed yet**:

- **Manual jog ignores the E-stop.** Auto mode stops correctly, but the jog buttons are not blocked. Fix this before any use on real hardware.
- **A lane can only be reset when it is full.** Reset does nothing at 3 of 5, for example.
- **The target starts at 0.** After a cold start, the line will not run until a target is set.
- **The red light needs a lane fault and an E-stop together.** Either one should be enough.
- **The amber light does not show "all lanes full".** A later line in the same network overwrites it.
- **Some statistics are written by two blocks.** The parts-per-minute value is not reliable.
- **A part can be pushed twice** if it is still in front of the sensor when the pusher comes back.
- **A missed push is not detected.** Nothing checks that the part really entered the lane.

There is no OEE value, because the ideal cycle time was never measured.

## Credits

Built by **Syed Muqriz** as the project for the Siemens TIA Portal Programming Level 1 (TIA-PRO1) course. The course asked for a colour sorter. The scene, program, HMI and SCADA are my own work.

Made with [Factory I/O](https://factoryio.com), [Node-RED](https://nodered.org), [FUXA](https://github.com/frangoteam/FUXA) and [Grafana](https://grafana.com). SIMATIC, TIA Portal and S7 are trademarks of Siemens. This project is not connected to or endorsed by Siemens or Real Games.

## License

[MIT](LICENSE). You can use, change and share this project if you keep the copyright notice.
