import json
import math
import time
from pathlib import Path
from datetime import datetime

import numpy as np
import paho.mqtt.client as mqtt

# =========================
# Config
# =========================
import os

MQTT_HOST = os.getenv("PIZZAPI_BROKER")
MQTT_PORT = int(os.getenv("PIZZAPI_PORT"))
MQTT_TOPIC = os.getenv("PIZZAPI_TOPIC",)
MQTT_USERNAME = os.getenv("PIZZAPI_USERNAME")
MQTT_PASSWORD = os.getenv("PIZZAPI_PASSWORD")

OUTPUT_PATH = Path(os.getenv("PIZZAPI_SVG_PATH"))
TMP_OUTPUT_PATH = OUTPUT_PATH.with_suffix(".tmp.svg")
TMP_OUTPUT_PATH = OUTPUT_PATH.with_suffix(".tmp.svg")

WIDTH = 900
HEIGHT = 700

TEMP_MIN = 100.0
TEMP_MAX = 700.0

GRID_STEP = 8
IDW_POWER = 2.0
IDW_EPSILON = 1e-6
DOT_RADIUS = 6

USE_CURRENT_READING_FALLBACK = True
SHOW_SENSOR_LABELS = True

R_EQUATOR = 260
CENTER_X = 430
CENTER_Y = 300

DOOR_WIDTH = 280
DOOR_HEIGHT = 60


def lat_radius(lat_deg):
    return R_EQUATOR * math.cos(math.radians(lat_deg))


R_L1 = lat_radius(0)
R_L2 = lat_radius(30)
R_L3 = lat_radius(60)
R_L4 = lat_radius(90)


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def polar_point(cx, cy, r, deg):
    rad = math.radians(deg)
    x = cx + r * math.cos(rad)
    y = cy + r * math.sin(rad)
    return x, y


def fmt_temp(val):
    try:
        return f"{float(val):.1f}"
    except (TypeError, ValueError):
        return "n/a"


def temp_to_color(temp, temp_min=TEMP_MIN, temp_max=TEMP_MAX):
    t = (temp - temp_min) / (temp_max - temp_min)
    t = clamp(t, 0.0, 1.0)
    hue = 220 * (1.0 - t)
    sat = 85
    light = 52 - 8 * t
    return f"hsl({hue:.1f} {sat}% {light:.1f}%)"


def doorway_bounds():
    half_w = DOOR_WIDTH / 2
    x0 = CENTER_X - half_w
    x1 = CENTER_X + half_w
    y0 = CENTER_Y + math.sqrt(R_EQUATOR**2 - half_w**2)
    y1 = y0 + DOOR_HEIGHT
    return x0, x1, y0, y1


def dome_mask(x, y):
    in_circle = (x - CENTER_X) ** 2 + (y - CENTER_Y) ** 2 <= R_L1**2
    x0, x1, y0, y1 = doorway_bounds()
    in_door = (x0 <= x <= x1) and (y0 <= y <= y1)
    return in_circle or in_door


def build_sensor_positions():
    x0, x1, y0, y1 = doorway_bounds()

    sensor_polar = {
        "L1_1": (CENTER_X, y0 + DOOR_HEIGHT * 0.55),
        "L1_2": (R_L1, 135),
        "L1_3": (R_L1, 180),
        "L1_4": (R_L1, 270),
        "L1_5": (R_L1, 0),
        "L1_6": (R_L1, 50),
        "L2_1": (R_L2, 125),
        "L2_2": (R_L2, 225),
        "L2_3": (R_L2, 315),
        "L2_4": (R_L2, 45),
        "L3_1": (R_L3, 110),
        "L3_2": (R_L3, 180),
        "L3_3": (R_L3, 270),
        "L3_4": (R_L3, 0),
        "L4_1": (R_L4, 0),
    }

    sensor_pos = {}
    for name, value in sensor_polar.items():
        if name == "L1_1":
            sensor_pos[name] = value
        elif name == "L4_1":
            sensor_pos[name] = (CENTER_X, CENTER_Y)
        else:
            radius, angle_deg = value
            sensor_pos[name] = polar_point(CENTER_X, CENTER_Y, radius, angle_deg)

    return sensor_pos


def get_sensor_values(payload):
    sensor_pos = build_sensor_positions()
    dome = payload.get("dome_sensors", {})
    points = []

    for code, (x, y) in sensor_pos.items():
        item = dome.get(code, {})
        temp = item.get("temperature")
        if temp is None and USE_CURRENT_READING_FALLBACK:
            temp = item.get("current_reading")
        if isinstance(temp, (int, float)):
            points.append((code, x, y, float(temp)))

    return points


def idw_temperature(x, y, points):
    if not points:
        return None

    numerator = 0.0
    denominator = 0.0

    for _, px, py, temp in points:
        dist2 = (x - px) ** 2 + (y - py) ** 2
        if dist2 < IDW_EPSILON:
            return temp
        dist = math.sqrt(dist2)
        weight = 1.0 / (dist ** IDW_POWER)
        numerator += weight * temp
        denominator += weight

    if denominator == 0:
        return None

    return numerator / denominator


def oven_outline_path():
    x0, x1, y0, y1 = doorway_bounds()
    return (
        f"M {x0:.1f} {y0:.1f} "
        f"A {R_L1:.1f} {R_L1:.1f} 0 1 1 {x1:.1f} {y0:.1f} "
        f"L {x1:.1f} {y1:.1f} "
        f"L {x0:.1f} {y1:.1f} Z"
    )


def svg_latitude_guides():
    parts = []
    guide_specs = [
        (30, R_L2, "30°N"),
        (60, R_L3, "60°N"),
    ]

    for _, r, label in guide_specs:
        parts.append(
            f'<circle cx="{CENTER_X:.1f}" cy="{CENTER_Y:.1f}" r="{r:.1f}" '
            f'fill="none" stroke="#e5e7eb" stroke-opacity="0.35" '
            f'stroke-width="2" stroke-dasharray="8 6"/>'
        )
        lx, ly = polar_point(CENTER_X, CENTER_Y, r, 292)
        parts.append(
            f'<text x="{lx + 6:.1f}" y="{ly - 6:.1f}" '
            f'fill="#f3f4f6" fill-opacity="0.9" font-size="14" font-weight="600">{label}</text>'
        )

    parts.append(
        f'<circle cx="{CENTER_X:.1f}" cy="{CENTER_Y:.1f}" r="5" '
        f'fill="none" stroke="#f3f4f6" stroke-opacity="0.6" stroke-width="1.8"/>'
    )
    parts.append(
        f'<text x="{CENTER_X + 10:.1f}" y="{CENTER_Y - 10:.1f}" '
        f'fill="#f3f4f6" fill-opacity="0.9" font-size="14" font-weight="600">90°N</text>'
    )

    return "\n".join(parts)


def svg_header():
    outline_path = oven_outline_path()
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}">
  <rect width="100%" height="100%" fill="#08131f"/>
  <text x="30" y="40" fill="white" font-size="28" font-weight="600">Pizza Dome Heatmap</text>
  <defs>
    <linearGradient id="legendGrad" x1="0" y1="1" x2="0" y2="0">
      <stop offset="0%" stop-color="{temp_to_color(TEMP_MIN)}"/>
      <stop offset="50%" stop-color="{temp_to_color((TEMP_MIN + TEMP_MAX)/2)}"/>
      <stop offset="100%" stop-color="{temp_to_color(TEMP_MAX)}"/>
    </linearGradient>
    <clipPath id="oven-clip">
      <path d="{outline_path}"/>
    </clipPath>
  </defs>
  <g clip-path="url(#oven-clip)">
'''


def svg_footer(points, payload):
    raw_ts = payload.get("timestamp", "")
    try:
        dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
        timestamp = dt.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        timestamp = raw_ts

    ambient = fmt_temp(payload.get("ambient_sensor", {}).get("temperature"))
    attic = fmt_temp(payload.get("attic_sensor", {}).get("temperature"))
    outline_path = oven_outline_path()

    sensor_labels = []
    for code, x, y, temp in points:
        block = f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{DOT_RADIUS}" fill="#ffffff" stroke="#111" stroke-width="2"/>'
        if SHOW_SENSOR_LABELS:
            block += (
                f'<text x="{x + 10:.1f}" y="{y - 10:.1f}" font-size="15" fill="#f3f4f6">{code}</text>'
                f'<text x="{x + 10:.1f}" y="{y + 8:.1f}" font-size="14" fill="#d1d5db">{temp:.1f}°F</text>'
            )
        sensor_labels.append(block)

    return f'''
  <path d="{outline_path}" fill="none" stroke="#d1d5db" stroke-width="4"/>
  <g>{"".join(sensor_labels)}</g>

  <g transform="translate(805,110)">
    <rect x="0" y="0" width="26" height="320" rx="6" fill="url(#legendGrad)" stroke="#d1d5db" stroke-width="1.5"/>
    <text x="40" y="8" font-size="14" fill="#f3f4f6">{TEMP_MAX:.0f}°F</text>
    <text x="40" y="164" font-size="14" fill="#f3f4f6">{(TEMP_MIN + TEMP_MAX)/2:.0f}°F</text>
    <text x="40" y="320" font-size="14" fill="#f3f4f6">{TEMP_MIN:.0f}°F</text>
  </g>

  <g transform="translate(32,620)">
    <text x="0" y="0" font-size="14" fill="#cbd5e1">Timestamp: {timestamp}</text>
    <text x="0" y="24" font-size="14" fill="#cbd5e1">Ambient: {ambient} °F</text>
    <text x="0" y="48" font-size="14" fill="#cbd5e1">Attic: {attic} °F</text>
  </g>
</svg>
'''


def generate_svg(payload):
    points = get_sensor_values(payload)
    parts = [svg_header()]

    for y in range(0, HEIGHT, GRID_STEP):
        for x in range(0, WIDTH, GRID_STEP):
            cx = x + GRID_STEP / 2
            cy = y + GRID_STEP / 2

            if not dome_mask(cx, cy):
                continue

            temp = idw_temperature(cx, cy, points)
            if temp is None:
                continue

            fill = temp_to_color(temp)
            parts.append(
                f'<rect x="{x}" y="{y}" width="{GRID_STEP}" height="{GRID_STEP}" fill="{fill}" opacity="0.95"/>'
            )

    parts.append("</g>")
    parts.append(svg_latitude_guides())
    parts.append(svg_footer(points, payload))
    return "".join(parts)


def write_svg(payload):
    svg = generate_svg(payload)
    TMP_OUTPUT_PATH.write_text(svg, encoding="utf-8")
    TMP_OUTPUT_PATH.replace(OUTPUT_PATH)


def on_connect(client, userdata, flags, reason_code, properties=None):
    print("Connected:", reason_code)
    client.subscribe(MQTT_TOPIC)


def on_message(client, userdata, msg):
    try:
        payload = json.loads(msg.payload.decode("utf-8"))
        write_svg(payload)
        print("Updated", OUTPUT_PATH)
    except Exception as e:
        print("Render failed:", e)


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
if MQTT_USERNAME:
    client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)

client.on_connect = on_connect
client.on_message = on_message

client.connect(MQTT_HOST, MQTT_PORT, 60)
client.loop_forever()