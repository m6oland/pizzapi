#!/usr/bin/env python3
"""
Production-safer Raspberry Pi temperature monitor.

Features:
- MQTT background loop with reconnect support
- Structured logging suitable for journald/systemd
- Graceful shutdown on SIGTERM/SIGINT
- Retry + bus reinitialization for BME280 I2C reads
- Broader exception handling for thermocouple reads
- Fixed polling rate to avoid hammering GPIO/SPI/I2C
- Periodic JSON publishes with median filtering
"""

import datetime
import json
import logging
import os
import random
import signal
import sys
import time
from typing import Any, Dict, List, Optional

import numpy as np
import smbus2
import bme280

import paho.mqtt.client as mqtt
from max31855 import MAX31855, MAX31855Error


# =========================
# Configuration
# =========================

BROKER = os.getenv("PIZZAPI_BROKER")
PORT = int(os.getenv("PIZZAPI_PORT"))
TOPIC = os.getenv("PIZZAPI_TOPIC")
USERNAME = os.getenv("PIZZAPI_USERNAME")
PASSWORD = os.getenv("PIZZAPI_PASSWORD")

CLIENT_ID = os.getenv("PIZZAPI_CLIENT_ID", f"python-mqtt-{random.randint(0, 100000)}")

UNITS = os.getenv("PIZZAPI_UNITS", "f").lower()
REPORT_SECONDS = float(os.getenv("PIZZAPI_REPORT_SECONDS"))
POLL_SECONDS = float(os.getenv("PIZZAPI_POLL_SECONDS"))
WINDOW_LENGTH = int(os.getenv("PIZZAPI_WINDOW_LENGTH"))

BME_PORT = int(os.getenv("PIZZAPI_BME_PORT", "1"))
BME_ADDR_0 = int(os.getenv("PIZZAPI_BME_ADDR_0", "0x76"), 16)
BME_ADDR_1 = int(os.getenv("PIZZAPI_BME_ADDR_1", "0x77"), 16)

LOG_LEVEL = os.getenv("PIZZAPI_LOG_LEVEL").upper()
MQTT_QOS = int(os.getenv("PIZZAPI_MQTT_QOS", "1"))

ERROR_REMINDER_SECONDS = float(os.getenv("PIZZAPI_ERROR_REMINDER_SECONDS", "60"))

MIN_VALID_TEMP = float(os.getenv("PIZZAPI_MIN_VALID_TEMP", "-20.0"))
MAX_VALID_TEMP = float(os.getenv("PIZZAPI_MAX_VALID_TEMP", "1200.0"))
MAX_DELTA_PER_SAMPLE = float(os.getenv("PIZZAPI_MAX_DELTA_PER_SAMPLE", "100.0"))

# GPIO / wiring layout from your original script
CS_PIN_0 = 1
CLOCK_PIN_0 = 0

CS_PIN_1 = 15
CLOCK_PIN_1 = 14

CS_PIN_2 = 7
CLOCK_PIN_2 = 8


PINS: List[Dict[str, Any]] = [
    {"terminal": 0, "sensor_code": "L1_1", "sensor_name": "L1 30",  "data_pin": 26, "chip": None},
    {"terminal": 1, "sensor_code": "L1_2", "sensor_name": "L1 50",  "data_pin": 13, "chip": None},
    {"terminal": 2, "sensor_code": "L1_3", "sensor_name": "L1 90",  "data_pin": 21, "chip": None},
    {"terminal": 3, "sensor_code": "L1_4", "sensor_name": "L1 180", "data_pin": 27, "chip": None},
    {"terminal": 4, "sensor_code": "L1_5", "sensor_name": "L1 270", "data_pin": 4,  "chip": None},
    {"terminal": 5, "sensor_code": "L1_6", "sensor_name": "L1 320", "data_pin": 19, "chip": None},
    {"terminal": 6, "sensor_code": "L2_1", "sensor_name": "L2 80",  "data_pin": 20, "chip": None},
    {"terminal": 7, "sensor_code": "L2_2", "sensor_name": "L2 150", "data_pin": 12, "chip": None},
    {"terminal": 8, "sensor_code": "L2_3", "sensor_name": "L2 220", "data_pin": 22, "chip": None},
    {"terminal": 9, "sensor_code": "L2_4", "sensor_name": "L2 300", "data_pin": 23, "chip": None},
    {"terminal": 10, "sensor_code": "L3_1", "sensor_name": "L3 10",  "data_pin": 16, "chip": None},
    {"terminal": 11, "sensor_code": "L3_2", "sensor_name": "L3 90",  "data_pin": 6,  "chip": None},
    {"terminal": 12, "sensor_code": "L3_3", "sensor_name": "L3 180", "data_pin": 5,  "chip": None},
    {"terminal": 13, "sensor_code": "L3_4", "sensor_name": "L3 270", "data_pin": 25, "chip": None},
    {"terminal": 14, "sensor_code": "L4_1", "sensor_name": "L4 0",   "data_pin": 24, "chip": None},
]


# =========================
# Logging
# =========================

logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("pizzapi")


# =========================
# Globals / lifecycle
# =========================

running = True
bus: Optional[smbus2.SMBus] = None
calibration_params_0 = None
calibration_params_1 = None

sensor_error_state: Dict[str, Dict[str, Any]] = {}


def log_sensor_fault(sensor_code: str, message: str) -> None:
    """
    Log first fault immediately, then suppress repeats until reminder interval.
    """
    now = time.monotonic()
    state = sensor_error_state.setdefault(sensor_code, {
        "faulted": False,
        "message": None,
        "last_log_time": 0.0,
        "first_fault_time": None,
    })

    # New fault, or changed fault message -> log immediately
    if (not state["faulted"]) or (state["message"] != message):
        state["faulted"] = True
        state["message"] = message
        state["last_log_time"] = now
        state["first_fault_time"] = now
        logger.warning("Thermocouple fault started on %s: %s", sensor_code, message)
        return

    # Same fault still active -> reminder only every N seconds
    if now - state["last_log_time"] >= ERROR_REMINDER_SECONDS:
        elapsed = int(now - (state["first_fault_time"] or now))
        state["last_log_time"] = now
        logger.warning(
            "Thermocouple fault persists on %s for %ss: %s",
            sensor_code,
            elapsed,
            message,
        )


def log_sensor_recovery(sensor_code: str, value: Optional[float]) -> None:
    """
    If the sensor was faulted and is now healthy, log one recovery message.
    """
    state = sensor_error_state.setdefault(sensor_code, {
        "faulted": False,
        "message": None,
        "last_log_time": 0.0,
        "first_fault_time": None,
    })

    if state["faulted"]:
        duration = 0
        if state["first_fault_time"] is not None:
            duration = int(time.monotonic() - state["first_fault_time"])

        logger.info(
            "Thermocouple recovered on %s after %ss; current value=%s",
            sensor_code,
            duration,
            value,
        )

        state["faulted"] = False
        state["message"] = None
        state["last_log_time"] = 0.0
        state["first_fault_time"] = None


# =========================
# Signal handling
# =========================

def handle_shutdown(signum, frame):
    global running
    logger.info("Received signal %s, shutting down.", signum)
    running = False


signal.signal(signal.SIGINT, handle_shutdown)
signal.signal(signal.SIGTERM, handle_shutdown)


# =========================
# MQTT
# =========================

def on_connect(client, userdata, flags, reason_code, properties):
    logger.info("MQTT connected with reason_code=%s", reason_code)


def on_disconnect(client, userdata, flags, reason_code, properties):
    logger.warning("MQTT disconnected with reason_code=%s", reason_code)


def on_publish(client, userdata, mid, reason_code, properties):
    logger.debug("MQTT published message mid=%s reason_code=%s", mid, reason_code)


def build_mqtt_client() -> mqtt.Client:
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=CLIENT_ID)
    client.username_pw_set(USERNAME, PASSWORD)

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_publish = on_publish

    # Backoff between reconnect attempts.
    # Paho docs: loop_start()/loop_forever() maintain the network loop and handle reconnecting. :contentReference[oaicite:1]{index=1}
    client.reconnect_delay_set(min_delay=1, max_delay=60)

    # Optional last will so subscribers can detect an abnormal exit.
    client.will_set(
        TOPIC + "/status",
        payload=json.dumps({
            "status": "offline",
            "client_id": CLIENT_ID,
            "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
        }),
        qos=1,
        retain=True,
    )

    return client


# =========================
# Hardware init / recovery
# =========================

def init_thermocouples() -> None:
    for i, sensor in enumerate(PINS):
        if i < 4:
            sensor["chip"] = MAX31855(CS_PIN_0, CLOCK_PIN_0, sensor["data_pin"], UNITS)
        elif i < 8:
            sensor["chip"] = MAX31855(CS_PIN_1, CLOCK_PIN_1, sensor["data_pin"], UNITS)
        else:
            sensor["chip"] = MAX31855(CS_PIN_2, CLOCK_PIN_2, sensor["data_pin"], UNITS)

    logger.info("Initialized %d thermocouple channels.", len(PINS))


def close_bus() -> None:
    global bus
    if bus is not None:
        try:
            bus.close()
        except Exception:
            logger.exception("Error while closing I2C bus.")
        finally:
            bus = None


def init_bme_bus() -> None:
    global bus, calibration_params_0, calibration_params_1
    close_bus()

    bus = smbus2.SMBus(BME_PORT)
    calibration_params_0 = bme280.load_calibration_params(bus, BME_ADDR_0)
    calibration_params_1 = bme280.load_calibration_params(bus, BME_ADDR_1)

    logger.info(
        "Initialized BME280 sensors on bus=%s addresses=%s,%s",
        BME_PORT,
        hex(BME_ADDR_0),
        hex(BME_ADDR_1),
    )


def reinit_bme_bus_with_backoff(delay: float = 1.0) -> None:
    logger.warning("Reinitializing BME280 I2C bus after failure.")
    close_bus()
    time.sleep(delay)
    init_bme_bus()


def c_to_f(temp_c: float) -> float:
    return temp_c * 9.0 / 5.0 + 32.0


# =========================
# Safe reads
# =========================

def safe_read_thermocouple(sensor: Dict[str, Any]) -> Optional[float]:
    """
    Return float temperature on success, else None.
    Fault logging is rate-limited:
    - first failure immediately
    - reminder every ERROR_REMINDER_SECONDS
    - recovery once when sensor comes back
    """
    sensor_code = sensor["sensor_code"]

    try:
        value = sensor["chip"].get()

        if isinstance(value, (int, float)):
            value = float(value)
            log_sensor_recovery(sensor_code, value)
            return value

        msg = f"Non-numeric value: {value!r}"
        log_sensor_fault(sensor_code, msg)
        return None

    except MAX31855Error as exc:
        log_sensor_fault(sensor_code, str(exc))
        return None

    except OSError as exc:
        log_sensor_fault(sensor_code, f"OSError: {exc}")
        return None

    except Exception as exc:
        log_sensor_fault(sensor_code, f"Unexpected error: {exc}")
        logger.exception("Unexpected thermocouple error on %s", sensor_code)
        return None


def safe_sample_bme(address: int, calibration_params, retries: int = 3, retry_delay: float = 0.5):
    """
    Return bme280 sample on success, else None after retries.
    Retries once by reinitializing the bus after an OSError.
    """
    global bus, calibration_params_0, calibration_params_1

    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            if bus is None:
                init_bme_bus()
            return bme280.sample(bus, address, calibration_params)
        except OSError as exc:
            last_exc = exc
            logger.warning(
                "BME280 read failed addr=%s attempt=%d/%d: %s",
                hex(address), attempt, retries, exc
            )
            try:
                reinit_bme_bus_with_backoff(delay=retry_delay)
            except Exception:
                logger.exception("BME280 bus reinit failed.")
            time.sleep(retry_delay)
        except Exception as exc:
            last_exc = exc
            logger.exception(
                "Unexpected BME280 read error addr=%s attempt=%d/%d",
                hex(address), attempt, retries
            )
            time.sleep(retry_delay)

    logger.error("BME280 read ultimately failed addr=%s: %s", hex(address), last_exc)
    return None


# =========================
# State helpers
# =========================

def init_temp_windows() -> List[Dict[str, Any]]:
    holder_list = []
    for _ in PINS:
        temps = [None] * WINDOW_LENGTH
        holder_list.append({
            "temperature_array": temps,
            "minimum_temperature": float("inf"),
            "maximum_temperature": float("-inf"),
            "current_reading": None,
            "last_valid_reading": None,
        })
    return holder_list

def is_valid_temp_value(temp: float) -> bool:
    return MIN_VALID_TEMP < temp < MAX_VALID_TEMP

def update_temp_window(temp_holder_list: List[Dict[str, Any]], idx: int, temp: Optional[float]) -> None:
    slot = temp_holder_list[idx]

    raw_temp = temp
    accepted_temp = temp

    if isinstance(temp, (int, float)):
        temp = float(temp)

        # Range sanity check
        if not is_valid_temp_value(temp):
            accepted_temp = None
        else:
            last_valid = slot.get("last_valid_reading")

            # Reject physically impossible jumps
            if last_valid is not None and abs(temp - last_valid) > MAX_DELTA_PER_SAMPLE:
                logger.warning(
                    "Rejected implausible jump on %s: last_valid=%s current=%s delta=%s",
                    PINS[idx]["sensor_code"],
                    last_valid,
                    temp,
                    abs(temp - last_valid),
                )
                accepted_temp = None
            else:
                accepted_temp = temp
                slot["last_valid_reading"] = temp

    # Keep raw reading for debugging visibility
    slot["current_reading"] = raw_temp

    # Only accepted values go into the rolling window
    slot["temperature_array"].pop(0)
    slot["temperature_array"].append(accepted_temp)

    if accepted_temp is not None:
        if accepted_temp > slot["maximum_temperature"]:
            slot["maximum_temperature"] = accepted_temp
        if accepted_temp < slot["minimum_temperature"]:
            slot["minimum_temperature"] = accepted_temp


def summarize_dome_data(temp_holder_list: List[Dict[str, Any]]) -> Dict[str, Any]:
    dome_data: Dict[str, Any] = {}

    for i, sensor in enumerate(PINS):
        vals = [
                x for x in temp_holder_list[i]["temperature_array"]
                if isinstance(x, (int, float))
            ]

        # Require at least 10 valid values in the current window before reporting a median.
        if len(vals) >= 10:
            med_temp = float(np.median(vals))
        else:
            med_temp = None

        dome_data[sensor["sensor_code"]] = {
            "name": sensor["sensor_name"],
            "temperature": med_temp,
            "valid_samples": len(vals),
            "minimum_temperature": None if temp_holder_list[i]["minimum_temperature"] == float("inf")
                                  else temp_holder_list[i]["minimum_temperature"],
            "maximum_temperature": None if temp_holder_list[i]["maximum_temperature"] == float("-inf")
                                  else temp_holder_list[i]["maximum_temperature"],
            "current_reading": temp_holder_list[i]["current_reading"],
        }

    return dome_data


def build_bme_payload(sample, label: str) -> Optional[Dict[str, Any]]:
    if sample is None:
        return {
            "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
            "temperature": None,
            "pressure": None,
            "humidity": None,
            "status": "error",
            "sensor": label,
        }

    temp = sample.temperature
    if UNITS == "f":
        temp = c_to_f(temp)

    return {
        "timestamp": str(sample.timestamp),
        "temperature": temp,
        "pressure": sample.pressure,
        "humidity": sample.humidity,
        "status": "ok",
        "sensor": label,
    }


# =========================
# Main loop
# =========================

def main() -> int:
    logger.info("Starting pizzapi sensor service.")
    logger.info(
        "Config broker=%s port=%s topic=%s report_seconds=%s poll_seconds=%s window_length=%s",
        BROKER, PORT, TOPIC, REPORT_SECONDS, POLL_SECONDS, WINDOW_LENGTH
    )

    init_thermocouples()
    init_bme_bus()

    mqttc = build_mqtt_client()

    try:
        mqttc.connect(BROKER, PORT, 60)
    except Exception:
        logger.exception("Initial MQTT connection failed.")
        # We still start the loop so paho can retry/reconnect if possible.
    mqttc.loop_start()

    # Publish online marker after loop starts
    try:
        mqttc.publish(
            TOPIC + "/status",
            json.dumps({
                "status": "online",
                "client_id": CLIENT_ID,
                "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
            }),
            qos=1,
            retain=True,
        )
    except Exception:
        logger.exception("Failed to publish online status.")

    temp_holder_list = init_temp_windows()
    next_report_ts = time.monotonic() + REPORT_SECONDS
    heartbeat_counter = 0

    try:
        while running:
            loop_started = time.monotonic()

            # Poll thermocouples once per cycle
            for i, sensor in enumerate(PINS):
                temp = safe_read_thermocouple(sensor)
                update_temp_window(temp_holder_list, i, temp)

            now = time.monotonic()
            if now >= next_report_ts:
                # BME280 reads
                sample_0 = safe_sample_bme(BME_ADDR_0, calibration_params_0)
                sample_1 = safe_sample_bme(BME_ADDR_1, calibration_params_1)

                amb_data = build_bme_payload(sample_0, "ambient")
                attic_data = build_bme_payload(sample_1, "attic")
                dome_data = summarize_dome_data(temp_holder_list)

                msg = {
                    "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
                    "client_id": CLIENT_ID,
                    "ambient_sensor": amb_data,
                    "attic_sensor": attic_data,
                    "dome_sensors": dome_data,
                }

                payload = json.dumps(msg, separators=(",", ":"))

                try:
                    info = mqttc.publish(TOPIC, payload, qos=MQTT_QOS, retain=False)
                    logger.info(
                        "Published sensor payload rc=%s mid=%s bytes=%d",
                        info.rc, info.mid, len(payload)
                    )
                except Exception:
                    logger.exception("Failed to publish MQTT payload.")

                heartbeat_counter += 1
                if heartbeat_counter % 12 == 0:
                    logger.info("Heartbeat: service healthy, reports_sent=%d", heartbeat_counter)

                next_report_ts = now + REPORT_SECONDS

            # Fixed-rate poll loop
            elapsed = time.monotonic() - loop_started
            sleep_for = max(0.0, POLL_SECONDS - elapsed)
            time.sleep(sleep_for)

    except Exception:
        logger.exception("Fatal error in main loop.")
        return 1
    finally:
        logger.info("Stopping service.")

        try:
            mqttc.publish(
                TOPIC + "/status",
                json.dumps({
                    "status": "offline",
                    "client_id": CLIENT_ID,
                    "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
                }),
                qos=1,
                retain=True,
            )
            time.sleep(0.25)
        except Exception:
            logger.exception("Failed to publish offline status.")

        try:
            mqttc.loop_stop()
        except Exception:
            logger.exception("Error stopping MQTT loop.")

        try:
            mqttc.disconnect()
        except Exception:
            logger.exception("Error disconnecting MQTT.")

        close_bus()

    logger.info("Exited cleanly.")
    return 0


if __name__ == "__main__":
    sys.exit(main())