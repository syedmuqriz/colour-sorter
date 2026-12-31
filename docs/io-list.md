# I/O list

Taken from the exported tag table [`OPERATION_TAG.xml`](../tia/tags/OPERATION_TAG.xml).

## Digital inputs (16)

| Address | Tag | Type | Use |
|---|---|---|---|
| `%I50.0` | `startSW` | Bool | Start button |
| `%I50.1` | `stopSW` | Bool | Stop button |
| `%I50.2` | `resetSW` | Bool | Reset button |
| `%I50.3` | `estopSW` | Bool | E-stop |
| `%I50.4` | `diffuseSensor1` | Bool | Lane 1 entry |
| `%I50.5` | `diffuseSensor2` | Bool | Lane 2 entry |
| `%I50.6` | `diffuseSensor3` | Bool | Lane 3 entry |
| `%I50.7` | `pusher1Front` | Bool | Pusher 1 fully out |
| `%I51.0` | `pusher1Back` | Bool | Pusher 1 home |
| `%I51.1` | `pusher2Front` | Bool | Pusher 2 fully out |
| `%I51.2` | `pusher2Back` | Bool | Pusher 2 home |
| `%I51.3` | `finalPos1` | Bool | Lane 1 end |
| `%I51.4` | `finalPos2` | Bool | Lane 2 end |
| `%I51.5` | `finalPos3` | Bool | Lane 3 end |
| `%I51.6` | `selectorAuto` | Bool | Selector: auto |
| `%I51.7` | `selectorManual` | Bool | Selector: manual |

## Number inputs (3)

| Address | Tag | Type | Use |
|---|---|---|---|
| `%ID100` | `visionSensor1` | DInt | Colour at pusher 1 |
| `%ID104` | `visionSensor2` | DInt | Colour at pusher 2 |
| `%ID108` | `visionEmit` | DInt | Colour at the infeed |

## Digital outputs (13)

| Address | Tag | Type | Use |
|---|---|---|---|
| `%Q0.0` | `convey6m` | Bool | Main 6 m conveyor |
| `%Q0.1` | `conveyCurved` | Bool | Curved conveyor |
| `%Q0.2` | `lane_1` | Bool | Lane 1 conveyor |
| `%Q0.3` | `lane_2` | Bool | Lane 2 conveyor |
| `%Q0.4` | `lane_3` | Bool | Lane 3 conveyor |
| `%Q0.5` | `pusher1Extend` | Bool | Pusher 1 extend |
| `%Q0.7` | `pusher2Extend` | Bool | Pusher 2 extend |
| `%Q1.0` | `conveyInfeed` | Bool | Infeed conveyor |
| `%Q1.1` | `emitterEmit` | Bool | Send a new part |
| `%Q3.6` | `alarmSiren` | Bool | Siren |
| `%Q3.7` | `stackGreen` | Bool | Stack light, green |
| `%Q4.0` | `stackYellow` | Bool | Stack light, amber |
| `%Q4.1` | `stackRed` | Bool | Stack light, red |

## Number outputs (4)

| Address | Tag | Type | Use |
|---|---|---|---|
| `%QD100` | `display1` | DInt | Lane 1 count display |
| `%QD104` | `display2` | DInt | Lane 2 count display |
| `%QD108` | `display3` | DInt | Lane 3 count display |
| `%QD112` | `emitterPart` | DInt | Which part to send |
