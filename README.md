# RackWatch: Smart Server-Room Monitoring

RackWatch monitors a small server room over MQTT. Emulated sensors report the temperature, humidity and power of each rack, plus water leaks. A data manager stores everything in SQLite, raises Warnings and Alarms, and switches cooling on and off. A dashboard shows the live state and the history.

Final project for "Software Development for IoT Systems in a Smart City Environment". The full specification is in [SPEC.md](SPEC.md).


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

<details>
<summary>If pip fails with CERTIFICATE_VERIFY_FAILED</summary>

Some antivirus programs scan HTTPS traffic with their own certificate. Windows trusts it, but older versions of pip do not look there. If a newer Python is installed as well, its pip can do the installation:

```powershell
py -3.14 -m pip --python ".\.venv\Scripts\python.exe" install -r requirements.txt
```

</details>

PyQt5 is pinned to 5.15.11 because 5.15.12 crashed at startup on the development machine.

## Running

**Everything at once:** double-click `start_all.bat`. Each process gets its own console window, minimized and titled `RW - ...`, next to the emulator windows and the dashboard. `stop_all.bat` closes them all.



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