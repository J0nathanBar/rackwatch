# RackWatch: Smart Server-Room Monitoring

RackWatch monitors a small server room over MQTT. Emulated sensors report the temperature, humidity and power of each rack, plus water leaks. A data manager stores everything in SQLite, raises Warnings and Alarms, and switches cooling on and off. A dashboard shows the live state and the history.

Final project for "Software Development for IoT Systems in a Smart City Environment". The full specification is in [SPEC.md](SPEC.md).

## Rubric map

| Item | Where to look |
|---|---|
| **a.** At least 3 types of emulators | Six types in [emulators/](emulators/). Data producers: [dht_sensor.py](emulators/dht_sensor.py), [power_meter.py](emulators/power_meter.py), [leak_sensor.py](emulators/leak_sensor.py). Knob: [setpoint_knob.py](emulators/setpoint_knob.py). Button: [ack_button.py](emulators/ack_button.py). Relay: [cooling_relay.py](emulators/cooling_relay.py) |
| **b.** Data manager | [data_manager.py](data_manager/data_manager.py) collects from the broker, writes to the DB and sends Warning/Alarm messages. [rules.py](data_manager/rules.py) processes the messages |
| **c.** Main GUI | [dashboard.py](gui/dashboard.py): live tiles and chart, and the Info/Warning/Alarm status window (`AlertPanel`). Parts in [widgets.py](gui/widgets.py) and [history_tab.py](gui/history_tab.py) |
| **d.** Local DB | [db_helper.py](database/db_helper.py): SQLite, created at runtime as `database/rackwatch.db` |

## Architecture

Each box is a separate process. Live data moves only through the broker.

```mermaid
flowchart LR
    subgraph Emulators
        DHT[DHT sensor<br/>per rack]
        PWR[Power meter<br/>per rack]
        LEAK[Leak sensor]
        KNOB[Setpoint knob]
        ACK[ACK button]
        FAN[Cooling relay<br/>per rack]
    end
    BROKER((MQTT broker<br/>Mosquitto))
    subgraph DM[Data manager]
        WIRE[data_manager.py] <--> RULES[rules.py]
    end
    DB[(SQLite)]
    GUI[Dashboard]

    DHT & PWR & LEAK -->|readings| BROKER
    KNOB -->|setpoint| BROKER
    ACK -->|acknowledge| BROKER
    BROKER -->|fan command| FAN
    FAN -->|fan status| BROKER
    BROKER -->|fan status| DHT
    BROKER -->|alarms| ACK
    BROKER <-->|all messages, alerts,<br/>auto cooling| WIRE
    BROKER <-->|live data, manual<br/>control, acknowledge| GUI
    WIRE -->|writes| DB
    DB -.->|read-only| GUI
```

The cooling loop is closed: the DHT sensor listens to the fan status, so the temperature falls while the fan runs.

## Setup

Requires Python 3.10 or newer. Developed and tested on Windows 11 with Python 3.11.

**1. Broker.** Install [Mosquitto](https://mosquitto.org/download/). On Windows it runs as a service on `localhost:1883` after installation. On Linux: `sudo apt install mosquitto`.

To use the public HiveMQ broker instead, change one line in [config/config.py](config/config.py):

```python
BROKER_HOST = "broker.hivemq.com"
```

A public broker is open to everyone, so also change `TOPIC_PREFIX` to something unique.

**2. Python packages.** On Windows, in the project folder:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

On Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

<details>
<summary>If pip fails with CERTIFICATE_VERIFY_FAILED</summary>

Some antivirus programs scan HTTPS traffic with their own certificate. Windows trusts it, but older versions of pip do not look there. If a newer Python is installed as well, its pip can do the installation:

```powershell
py -3.14 -m pip --python "$PWD\.venv\Scripts\python.exe" install -r requirements.txt
```

</details>

PyQt5 is pinned to 5.15.11 because 5.15.12 crashed at startup on the development machine.

## Running

**Everything at once (Windows):** double-click `start_all.bat`. Each process gets its own console window, minimized and titled `RW - ...`, next to the emulator windows and the dashboard. `stop_all.bat` closes them all.

**One by one (any system):** run each command in its own terminal, from the project folder. Use the Python of the virtual environment: `.\.venv\Scripts\python.exe` on Windows, `.venv/bin/python` on Linux.

```text
python -m gui.dashboard
python -m data_manager.data_manager
python -m emulators.dht_sensor --rack rack1
python -m emulators.power_meter --rack rack1
python -m emulators.cooling_relay --rack rack1
python -m emulators.leak_sensor
python -m emulators.setpoint_knob
python -m emulators.ack_button
```

Repeat the three `--rack` commands with `rack2`. Run only one copy of each: two copies of a device would publish over each other.

**Tests:**

```text
python -m pytest
```

To start again with an empty history, stop everything and delete the `database/rackwatch.db*` files.

## MQTT topics

All payloads are JSON, sent with QoS 1. DM is the data manager.

| Topic | Publisher | Subscribers | Retained | Payload example |
|---|---|---|---|---|
| `rackwatch/sensors/<rack>/env` | dht_sensor | DM, GUI | no | `{"device_id":"dht_rack1","temp":24.1,"hum":41.0,"timestamp":"..."}` |
| `rackwatch/sensors/<rack>/power` | power_meter | DM, GUI | no | `{"device_id":"pwr_rack1","watts":812,"timestamp":"..."}` |
| `rackwatch/sensors/room/leak` | leak_sensor | DM, GUI | no | `{"device_id":"leak_1","wet":false,"timestamp":"..."}` |
| `rackwatch/controls/<rack>/setpoint` | setpoint_knob | DM, GUI, setpoint_knob | yes | `{"max_temp":27.0,"timestamp":"..."}` |
| `rackwatch/actuators/<rack>/fan/command` | DM, GUI | cooling_relay, DM | no | `{"command":"ON","source":"auto","timestamp":"..."}` |
| `rackwatch/actuators/<rack>/fan/status` | cooling_relay | DM, GUI, dht_sensor | yes | `{"device_id":"fan_rack1","state":"ON","source":"auto","timestamp":"..."}` |
| `rackwatch/alerts/info` | DM | GUI | no | `{"id":5,"level":"INFO","rule":"device_online","rack":"rack1","message":"...","state":"ACTIVE","timestamp":"..."}` |
| `rackwatch/alerts/warning` | DM | GUI | no | same, `"level":"WARNING"` |
| `rackwatch/alerts/alarm` | DM | GUI, ack_button | no | same, `"level":"ALARM"` |
| `rackwatch/alerts/ack` | ack_button, GUI | DM | no | `{"id":17,"source":"button","timestamp":"..."}` |
| `rackwatch/settings/set` | GUI | DM | no | `{"power_warn":1000,"timestamp":"..."}` |
| `rackwatch/settings/current` | DM | GUI | yes | `{"power_warn":1000,"cooldown":30,...,"timestamp":"..."}` |
| `rackwatch/devices/<device_id>/status` | every emulator | DM, GUI | yes | `"online"` / `"offline"` (offline through the Last Will) |

## Rules

SP is the rack's setpoint, 27 °C by default. The table shows the default limits. They can be changed in the dashboard's **Settings** tab; the defaults are in [config/config.py](config/config.py).

| Rule | Level | Raised when | Ends when |
|---|---|---|---|
| `temp_warning` | WARNING | temperature above SP − 2 | below SP − 3 |
| `temp_alarm` | ALARM | temperature above SP | below SP − 1 |
| `temp_rate` | WARNING | rise of more than 2 °C within 60 s | rise below 1 °C within 60 s |
| `humidity` | WARNING | outside 20–60 % | back within 22–58 % |
| `power` | WARNING | above 1200 W | below 1100 W |
| `leak` | ALARM | water detected | dry **and** acknowledged |
| `fan_not_responding` | ALARM | no answer 5 s after an automatic ON | the fan answers, or cooling is no longer needed |
| `device_offline:<id>` | WARNING | Last Will, or a sensor silent for 6 s | the device is back |

- **Lifecycle:** ACTIVE → ACKED → CLEARED. An alert can also clear without being acknowledged, except a leak. Each rack has at most one open alert per rule.
- **Cooldown:** a cleared alert waits 30 s before it can be raised again. If the problem is still there after that, it is raised. `leak` and `fan_not_responding` have no cooldown.
- **Automatic cooling:** a temperature alarm switches the fan ON. It goes OFF 10 s after the alarm clears.
- **Manual control wins:** a fan switched OFF by hand during an alarm stays OFF until that alarm clears. A fan started by hand is never switched off automatically.

## Changing the limits

Open the **Settings** tab, change a value and press **Save**. The data manager checks the new limits, applies them from the next reading on, and stores them in the database, so they survive a restart. "Fill in defaults" followed by **Save** goes back to the original values.

A quick way to see it: set "Humidity warning above" to 35 %. The emulated humidity is about 41 %, so a WARNING appears within seconds.

## Database

| Table | Content |
|---|---|
| `sensor_readings` | every reading: time, device, rack, metric, value, unit |
| `actuator_log` | fan state changes and setpoint changes, with their source |
| `alerts` | every alert, with the times it was raised, acknowledged and cleared |
| `devices` | last known status of each device |
| `settings` | limits changed in the Settings tab |

## Demo script

About 3 minutes. Before recording, press "Reset to default" on the knob for each rack that was changed earlier, because setpoints are kept by the broker. If you changed limits in the Settings tab, go back to the defaults there too.

| # | Do this | What to show |
|---|---|---|
| 1 | Run `start_all.bat` | Green tiles, INFO `device_online` events |
| 2 | rack2 DHT: press **Heat-up** | After about 10 s: `temp_rate` WARNING, amber tile |
| 3 | Wait about 12 s more | `temp_alarm`, red tile, the fan turns ON by itself, temperature falls, the alarm clears, fan OFF 10 s later |
| 4 | rack2 DHT: press **Normal**. Knob: turn rack1 down to 20 °C | `setpoint_changed` INFO, then `temp_alarm` on rack1. Press **Reset to default** |
| 5 | When rack2 is near 22 °C with its fan OFF: tick **Simulate failure** on its relay, then **Heat-up** | `temp_alarm`, and `fan_not_responding` ALARM 5 s later. Untick it: the fan starts and that alarm clears |
| 6 | Leak sensor: press **Water detected**. ACK button: press **ACK** | Red room banner, then state ACKED. Press **Water detected** again: CLEARED |
| 7 | Close the window of any emulator | `device_offline` WARNING, sent by the broker as the Last Will |
| 8 | Dashboard: open the **History** tab | Stored readings and the full alert log |

After step 4, rack1 may stay amber for up to a minute: warming back up to 22 °C is a fast rise, so `temp_rate` is raised. This is expected.

In step 3, press **Normal** soon after the alarm clears. In Heat-up mode the temperature climbs again once the fan stops.

## Project structure

```text
rackwatch/
├── config/config.py              all constants
├── common/mqtt_base.py           MQTT client, publish_json, safe decode
├── common/limits.py             changeable limits
├── common/qt_bridge.py           MQTT callbacks → Qt signals
├── database/db_helper.py         tables, inserts, queries
├── data_manager/data_manager.py  MQTT ↔ rules ↔ DB
├── data_manager/rules.py         pure rule engine
├── emulators/base_window.py      window shared by all emulators
├── emulators/*.py                the six emulators
├── gui/dashboard.py              main window, status window, fan control
├── gui/widgets.py                tiles, chart, tables
├── gui/history_tab.py            history from SQLite
├── gui/settings_tab.py          change the limits
├── gui/theme.py                  colors and stylesheet
├── tests/test_rules.py           rule engine tests
├── start_all.bat  stop_all.bat
└── SPEC.md  README.md  requirements.txt
```
