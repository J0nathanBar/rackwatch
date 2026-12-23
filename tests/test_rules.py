"""Tests for the rule engine. Time is passed in, so nothing sleeps.

Run from the project root: python -m pytest
"""
import pytest

from common.limits import check_limits, default_limits
from config import config
from data_manager.rules import ACKED, ACTIVE, CLEARED, AlertAction, FanCommand, RuleEngine

RACK = "rack1"
SETPOINT = config.DEFAULT_SETPOINT  # 27
ON, OFF = FanCommand(RACK, "ON"), FanCommand(RACK, "OFF")
COOLDOWN = config.ALERT_COOLDOWN_SECS


@pytest.fixture
def engine() -> RuleEngine:
    return RuleEngine()


def changes(actions, rule):
    """States that one rule's alert went through in these actions."""
    return [a.state for a in actions if isinstance(a, AlertAction) and a.rule == rule]


def rules_of(actions):
    return [a.rule for a in actions if isinstance(a, AlertAction)]


def commands(actions):
    return [a for a in actions if isinstance(a, FanCommand)]


def start_alarm(engine, now=0.0):
    """Cross the setpoint. The fan is asked to start but has not answered."""
    return engine.on_temp(RACK, SETPOINT + 1, now)


def end_alarm(engine, now):
    return engine.on_temp(RACK, SETPOINT - 1.5, now)


# --- Threshold and hysteresis ----------------------------------------------
@pytest.mark.parametrize(
    "rule, raise_at, clear_at", [("temp_warning", SETPOINT - 2, SETPOINT - 3), ("temp_alarm", SETPOINT, SETPOINT - 1)]
)
def test_temperature_hysteresis(engine, rule, raise_at, clear_at):
    assert changes(engine.on_temp(RACK, raise_at, 0), rule) == []  # exactly at the limit is fine
    assert changes(engine.on_temp(RACK, raise_at + 0.1, 1), rule) == [ACTIVE]
    # Hovering between the two limits must not flap
    for i, temp in enumerate([raise_at - 0.1, raise_at + 0.1, clear_at, raise_at - 0.5] * 5):
        assert changes(engine.on_temp(RACK, temp, 2 + i), rule) == []
    assert changes(engine.on_temp(RACK, clear_at - 0.1, 30), rule) == [CLEARED]


def test_setpoint_change_reevaluates_last_temperature(engine):
    engine.on_temp(RACK, 22, 0)
    actions = engine.on_setpoint(RACK, 20, 1)
    assert rules_of(actions) == ["setpoint_changed", "temp_warning", "temp_alarm"]
    assert commands(actions) == [ON]
    assert changes(engine.on_setpoint(RACK, 27, 2), "temp_alarm") == [CLEARED]


def test_setpoint_affects_only_its_rack(engine):
    engine.on_temp("rack1", 22, 0)
    engine.on_temp("rack2", 22, 0)
    assert {a.rack for a in engine.on_setpoint("rack1", 20, 1)} == {"rack1"}


def test_retained_or_repeated_setpoint_gives_no_info(engine):
    assert engine.on_setpoint(RACK, 25, 0, retained=True) == []
    assert engine.on_setpoint(RACK, 25, 1) == []


# --- Rate of change ---------------------------------------------------------
def test_fast_rise_warns_before_the_threshold(engine):
    raised = []
    for i in range(6):  # Heat-up: +0.5 degrees every 2 s from 22
        raised += rules_of(engine.on_temp(RACK, 22 + 0.5 * i, 2 * i))
    assert raised == ["temp_rate"]


def test_slow_rise_does_not_warn(engine):
    for i in range(60):  # 2.9 degrees over 5 minutes, 0.6 within any 60 s
        assert changes(engine.on_temp(RACK, 20 + 0.05 * i, 5 * i), "temp_rate") == []


def test_rise_is_measured_from_the_lowest_point(engine):
    engine.on_temp(RACK, 23, 0)
    engine.on_temp(RACK, 20, 10)
    assert changes(engine.on_temp(RACK, 22.5, 20), "temp_rate") == [ACTIVE]


def test_rate_clears_when_the_rise_leaves_the_window(engine):
    engine.on_temp(RACK, 20, 0)
    assert changes(engine.on_temp(RACK, 22.5, 10), "temp_rate") == [ACTIVE]
    assert changes(engine.on_temp(RACK, 22.5, 60), "temp_rate") == []
    assert changes(engine.on_temp(RACK, 22.5, 61), "temp_rate") == [CLEARED]


# --- Humidity and power -----------------------------------------------------
@pytest.mark.parametrize("bad, still_bad, good", [(61, 59, 57), (19, 21, 23)])
def test_humidity(engine, bad, still_bad, good):
    assert changes(engine.on_humidity(RACK, bad, 0), "humidity") == [ACTIVE]
    assert engine.on_humidity(RACK, still_bad, 1) == []
    assert changes(engine.on_humidity(RACK, good, 2), "humidity") == [CLEARED]


def test_power(engine):
    assert engine.on_power(RACK, 1200, 0) == []
    assert changes(engine.on_power(RACK, 1201, 1), "power") == [ACTIVE]
    assert engine.on_power(RACK, 1150, 2) == []
    assert changes(engine.on_power(RACK, 1099, 3), "power") == [CLEARED]


# --- Deduplication and cooldown ---------------------------------------------
def test_one_open_alert_per_rack_and_rule(engine):
    first = engine.on_power("rack1", 1500, 0) + engine.on_power("rack2", 1500, 0)
    assert [(a.rack, a.id) for a in first] == [("rack1", 1), ("rack2", 2)]
    assert engine.on_power("rack1", 1600, 1) == []


def test_cooldown_delays_a_repeat_but_does_not_lose_it(engine):
    engine.on_power(RACK, 1500, 0)
    engine.on_power(RACK, 800, 10)  # cleared, cooldown starts
    assert engine.on_power(RACK, 1500, 12) == []
    assert engine.tick(10 + COOLDOWN - 1) == []
    actions = engine.tick(10 + COOLDOWN)
    assert changes(actions, "power") == [ACTIVE]
    assert engine.tick(10 + COOLDOWN + 1) == []


def test_condition_that_ends_during_cooldown_is_never_raised(engine):
    engine.on_power(RACK, 1500, 0)
    engine.on_power(RACK, 800, 10)
    engine.on_power(RACK, 1500, 12)
    engine.on_power(RACK, 800, 14)
    assert engine.tick(10 + COOLDOWN) == []


def test_cooldown_never_delays_cooling(engine):
    start_alarm(engine, 0)
    engine.on_fan_status(RACK, "ON", "auto", 1)
    end_alarm(engine, 5)
    engine.on_fan_status(RACK, "OFF", "auto", 16)
    actions = start_alarm(engine, 20)
    assert changes(actions, "temp_alarm") == []
    assert commands(actions) == [ON]


# --- Automatic cooling ------------------------------------------------------
def test_fan_starts_on_alarm_and_stops_10_s_after_it_clears(engine):
    assert commands(start_alarm(engine, 0)) == [ON]
    actions = engine.on_fan_status(RACK, "ON", "auto", 1)
    assert rules_of(actions) == ["fan_on"]
    end_alarm(engine, 20)
    assert commands(engine.tick(29)) == []
    assert commands(engine.tick(30)) == [OFF]
    assert rules_of(engine.on_fan_status(RACK, "OFF", "auto", 31)) == ["fan_off"]
    assert engine.tick(60) == []


def test_returning_alarm_cancels_the_pending_off(engine):
    start_alarm(engine, 0)
    engine.on_fan_status(RACK, "ON", "auto", 1)
    end_alarm(engine, 20)
    start_alarm(engine, 25)
    assert commands(engine.tick(31)) == []
    end_alarm(engine, 40)
    assert commands(engine.tick(49)) == []
    assert commands(engine.tick(50)) == [OFF]


def test_fan_not_responding_after_timeout_and_command_is_repeated(engine):
    start_alarm(engine, 0)
    assert engine.tick(4.9) == []
    actions = engine.tick(5)
    assert changes(actions, "fan_not_responding") == [ACTIVE]
    assert commands(actions) == [ON]
    assert engine.tick(6) == []
    assert commands(engine.tick(10)) == [ON]
    recovered = engine.on_fan_status(RACK, "ON", "auto", 11)
    assert changes(recovered, "fan_not_responding") == [CLEARED]
    assert commands(engine.tick(16)) == []


def test_fan_answering_in_time_raises_nothing(engine):
    start_alarm(engine, 0)
    engine.on_fan_status(RACK, "ON", "auto", 4)
    assert engine.tick(10) == []


def test_fan_not_responding_clears_when_cooling_is_no_longer_needed(engine):
    start_alarm(engine, 0)
    engine.tick(5)
    actions = end_alarm(engine, 8)
    assert changes(actions, "fan_not_responding") == [CLEARED]
    assert commands(engine.tick(30)) == []


def test_relay_going_offline_during_an_alarm_is_noticed(engine):
    start_alarm(engine, 0)
    engine.on_fan_status(RACK, "ON", "auto", 1)
    assert commands(engine.on_device_status("fan_rack1", "offline", 10)) == [ON]
    assert changes(engine.tick(15), "fan_not_responding") == [ACTIVE]


def test_ignored_off_command_is_repeated(engine):
    start_alarm(engine, 0)
    engine.on_fan_status(RACK, "ON", "auto", 1)
    end_alarm(engine, 20)
    assert commands(engine.tick(30)) == [OFF]
    assert commands(engine.tick(34)) == []
    assert commands(engine.tick(35)) == [OFF]


# --- Manual control ---------------------------------------------------------
def test_manual_off_holds_until_the_alarm_ends(engine):
    start_alarm(engine, 0)
    engine.on_fan_status(RACK, "ON", "auto", 1)
    engine.on_manual_command(RACK, "OFF", 5)
    actions = engine.on_fan_status(RACK, "OFF", "manual", 5)
    actions += engine.tick(11) + engine.on_temp(RACK, SETPOINT + 3, 12) + engine.tick(40)
    assert commands(actions) == []
    assert changes(actions, "fan_not_responding") == []
    end_alarm(engine, 50)
    assert commands(start_alarm(engine, 60)) == [ON]  # armed again


def test_manual_on_releases_the_hold(engine):
    start_alarm(engine, 0)
    engine.on_manual_command(RACK, "OFF", 1)
    assert commands(engine.on_manual_command(RACK, "ON", 5)) == [ON]


def test_manually_started_fan_is_left_running(engine):
    engine.on_fan_status(RACK, "ON", "manual", 0)
    assert commands(start_alarm(engine, 1)) == []
    end_alarm(engine, 5)
    assert commands(engine.tick(60)) == []


def test_manual_on_takes_over_an_automatic_fan(engine):
    start_alarm(engine, 0)
    engine.on_fan_status(RACK, "ON", "auto", 1)
    engine.on_manual_command(RACK, "ON", 2)
    engine.on_fan_status(RACK, "ON", "manual", 2)
    end_alarm(engine, 5)
    assert commands(engine.tick(60)) == []


def test_manual_off_without_an_alarm_does_not_block_cooling(engine):
    engine.on_manual_command(RACK, "OFF", 0)
    assert commands(start_alarm(engine, 1)) == [ON]


# --- Leak, acknowledge and clear --------------------------------------------
def test_leak_stays_active_until_acknowledged_even_when_dry(engine):
    (alert,) = engine.on_leak(True, 0)
    assert (alert.level, alert.rack, alert.state) == ("ALARM", "room", ACTIVE)
    assert engine.on_leak(False, 5) == []
    assert engine.tick(100) == []
    assert [a.state for a in engine.on_ack(alert.id, "button", 101)] == [ACKED, CLEARED]


def test_leak_acknowledged_while_wet_clears_when_dry(engine):
    (alert,) = engine.on_leak(True, 0)
    (acked,) = engine.on_ack(alert.id, "gui", 1)
    assert (acked.state, acked.acked_by) == (ACKED, "gui")
    assert engine.on_leak(True, 2) == []
    assert changes(engine.on_leak(False, 3), "leak") == [CLEARED]
    assert changes(engine.on_leak(True, 4), "leak") == [ACTIVE]  # no cooldown for a leak


def test_ack_then_clear_keeps_id_and_operator(engine):
    (alert,) = engine.on_power(RACK, 1500, 0)
    engine.on_ack(alert.id, "gui", 1)
    assert engine.on_power(RACK, 1600, 2) == []  # acknowledged is still open
    (cleared,) = engine.on_power(RACK, 800, 3)
    assert (cleared.id, cleared.state, cleared.acked_by) == (alert.id, CLEARED, "gui")


def test_ack_of_unknown_or_already_acknowledged_alert_is_ignored(engine):
    (alert,) = engine.on_power(RACK, 1500, 0)
    assert engine.on_ack(999, "gui", 1) == []
    engine.on_ack(alert.id, "gui", 1)
    assert engine.on_ack(alert.id, "gui", 2) == []


# --- Device health ----------------------------------------------------------
def test_offline_and_back_online(engine):
    assert rules_of(engine.on_device_status("dht_rack1", "online", 0)) == ["device_online"]
    assert engine.on_device_status("dht_rack1", "online", 1) == []
    (warning,) = engine.on_device_status("dht_rack1", "offline", 2)
    assert (warning.rule, warning.level, warning.rack) == ("device_offline:dht_rack1", "WARNING", "rack1")
    back = engine.on_device_status("dht_rack1", "online", 3)
    assert [(a.rule, a.state) for a in back] == [
        ("device_offline:dht_rack1", CLEARED), ("device_online", ACTIVE)]


def test_two_offline_devices_in_one_rack_get_two_alerts(engine):
    engine.on_device_status("dht_rack1", "offline", 0)
    assert len(engine.on_device_status("pwr_rack1", "offline", 0)) == 1


def test_silent_sensor_is_reported_and_recovers_with_data(engine):
    engine.on_device_status("dht_rack1", "online", 0)
    engine.on_device_data("dht_rack1", 2)
    assert engine.tick(2 + config.NO_DATA_SECS) == []
    rule = "device_offline:dht_rack1"
    assert changes(engine.tick(2.1 + config.NO_DATA_SECS), rule) == [ACTIVE]
    assert changes(engine.on_device_data("dht_rack1", 20), rule) == [CLEARED]


def test_devices_without_periodic_data_are_not_reported_as_silent(engine):
    for device_id in ("fan_rack1", "knob_1", "ack_1"):
        engine.on_device_status(device_id, "online", 0)
    assert engine.tick(1000) == []


def test_silence_is_forgiven_after_the_manager_reconnects(engine):
    engine.on_device_status("dht_rack1", "online", 0)
    engine.on_reconnected(100)
    assert engine.tick(101) == []


# --- Startup and restart ----------------------------------------------------
def test_retained_messages_restore_state_quietly(engine):
    assert engine.on_device_status("dht_rack1", "offline", 0, retained=True) == []
    assert engine.on_device_status("pwr_rack1", "online", 0, retained=True) == []
    assert engine.on_fan_status(RACK, "ON", "manual", 0, retained=True) == []
    assert engine.tick(1) == []


def test_restored_alerts_continue_their_lifecycle():
    engine = RuleEngine(
        next_id=50,
        open_alerts=[
            AlertAction(7, "ALARM", "temp_alarm", RACK, "hot"),
            AlertAction(8, "ALARM", "leak", "room", "water", ACKED, "gui"),
            AlertAction(9, "WARNING", "device_offline:pwr_rack1", RACK, "offline"),
        ],
    )
    actions = engine.on_temp(RACK, SETPOINT + 1, 0)
    assert changes(actions, "temp_alarm") == []  # not raised twice
    assert [a.id for a in actions if isinstance(a, AlertAction)] == [50]  # temp_warning gets the next id
    (cleared,) = [a for a in end_alarm(engine, 1) if a.id == 7]
    assert cleared.state == CLEARED
    assert changes(engine.on_leak(False, 2), "leak") == [CLEARED]
    returned = engine.on_device_status("pwr_rack1", "online", 3, retained=True)
    assert changes(returned, "device_offline:pwr_rack1") == [CLEARED]


def test_automatic_fan_left_on_by_a_restart_is_switched_off(engine):
    engine.on_fan_status(RACK, "ON", "auto", 0, retained=True)
    engine.on_temp(RACK, 22, 1)
    assert commands(engine.tick(9)) == []
    assert commands(engine.tick(10)) == [OFF]


# --- Changeable limits ------------------------------------------------------
def limits_with(**changes):
    return check_limits({**default_limits(), **changes})


def test_new_limits_apply_from_the_next_reading(engine):
    assert engine.on_power(RACK, 1000, 0) == []
    (info,) = engine.on_limits(limits_with(power_warn=900))
    assert (info.rule, info.level) == ("settings_changed", "INFO")
    assert info.message == "Power warning above: 1200 → 900 W"
    assert changes(engine.on_power(RACK, 1000, 1), "power") == [ACTIVE]
    assert engine.on_power(RACK, 850, 2) == []  # the hysteresis gap moves with the limit
    assert changes(engine.on_power(RACK, 799, 3), "power") == [CLEARED]


def test_unchanged_limits_give_no_event(engine):
    assert engine.on_limits(default_limits()) == []


def test_each_limit_is_used():
    engine = RuleEngine(limits=limits_with(
        warning_margin=4, rate_limit=1, hum_low=30, hum_high=50, fan_timeout=8, fan_off_delay=20, cooldown=0))
    assert changes(engine.on_temp(RACK, 23.1, 0), "temp_warning") == [ACTIVE]
    assert changes(engine.on_temp(RACK, 24.2, 1), "temp_rate") == [ACTIVE]
    assert changes(engine.on_humidity(RACK, 51, 1), "humidity") == [ACTIVE]
    assert changes(engine.on_humidity(RACK, 48, 2), "humidity") == [CLEARED]
    assert changes(engine.on_humidity(RACK, 29, 3), "humidity") == [ACTIVE]  # no cooldown
    start_alarm(engine, 10)
    assert changes(engine.tick(17.9), "fan_not_responding") == []
    assert changes(engine.tick(18), "fan_not_responding") == [ACTIVE]
    engine.on_fan_status(RACK, "ON", "auto", 19)
    end_alarm(engine, 20)
    assert commands(engine.tick(39)) == []
    assert commands(engine.tick(40)) == [OFF]


@pytest.mark.parametrize("wrong", [
    {"power_warn": 0}, {"power_warn": "900"}, {"power_warn": True}, {"power_warn": float("nan")},
    {"power_warn": None}, {"no_such_limit": 1}, {"hum_low": 50, "hum_high": 52},
])
def test_invalid_limits_are_rejected(wrong):
    with pytest.raises(ValueError):
        limits_with(**wrong)
