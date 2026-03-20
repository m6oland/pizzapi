# PizzaPi + Dome Heatmap Project Documentation

## Overview

This project has two main runtime components and one Home Assistant dashboard layer:

1. **`pizzapi.py`** on the Raspberry Pi  
   Reads thermocouples and environmental sensors, then publishes JSON over MQTT.

2. **`render_dome_svg.py`** on the Raspberry Pi  
   Subscribes to the MQTT topic, renders a dome heatmap from the latest payload, and writes an SVG image.

3. **`svg_camera.py`** on the Raspberry Pi  
   Serves the latest rendered image over HTTP as:
   - a still snapshot endpoint
   - an MJPEG-style stream endpoint

Home Assistant currently consumes the output through the Pi-hosted HTTP endpoint and/or a dashboard picture card workflow.

---

## System Architecture

### Data flow

```text
Thermocouples + BME280s
        ↓
     pizzapi.py
        ↓  MQTT JSON
   broker/topic: pizzapi/test
        ↓
 render_dome_svg.py
        ↓
  dome_heatmap.svg
        ↓
    svg_camera.py
        ↓
HTTP snapshot / camera feed
        ↓
 Home Assistant dashboard
```

### Current network assumptions

- Pi hosts:
  - MQTT publisher
  - SVG renderer
  - HTTP image server
- Home Assistant reads the image/feed over the local network
- MQTT broker address, credentials, and topic are passed in through environment variables

---

## Script 1: `pizzapi.py`

### Purpose

Runs on the Pi and publishes live sensor data over MQTT.

### Sensors

#### Dome thermocouples
- Multiple MAX31855 channels
- Dome sensors are named like:
  - `L1_1`, `L1_2`, ...
  - `L2_1`, ...
  - `L3_1`, ...
  - `L4_1`

#### Environmental sensors
- `ambient_sensor`
- `attic_sensor`

These are BME280-based and include:
- temperature
- pressure
- humidity
- status

### MQTT behavior

The Pi publishes JSON payloads to a topic such as:

```text
pizzapi/test
```

Typical payload shape:

```json
{
  "timestamp": "2026-03-19T16:28:00.717221Z",
  "client_id": "python-mqtt-59549",
  "ambient_sensor": {
    "timestamp": "2026-03-19 16:28:00.695026+00:00",
    "temperature": 46.699012507800944,
    "pressure": 994.7846383755555,
    "humidity": 78.06894069710094,
    "status": "ok",
    "sensor": "ambient"
  },
  "attic_sensor": {
    "timestamp": "2026-03-19 16:28:00.712360+00:00",
    "temperature": 39.794002963975075,
    "pressure": 995.4445191264244,
    "humidity": 90.21501772679457,
    "status": "ok",
    "sensor": "attic"
  },
  "dome_sensors": {
    "L1_1": {
      "name": "L1_1",
      "temperature": 34.7,
      "valid_samples": 5,
      "minimum_temperature": 34.1,
      "maximum_temperature": 35.2,
      "current_reading": 34.7
    }
  }
}
```

### Reliability improvements already in place

- structured logging
- MQTT reconnect behavior
- `loop_start()` network loop handling
- graceful shutdown for systemd
- BME280 retry logic
- I2C reinitialization on failure
- broader thermocouple exception handling
- fixed-rate polling loop
- systemd-friendly service behavior

### Sensor filtering direction

The original filtering approach rejected cold temperatures below 32°F.  
That is no longer appropriate for testing.

Preferred logic:

- `MIN_VALID_TEMP = -20.0`
- `MAX_VALID_TEMP = 1200.0`
- reject impossible spikes with something like:
  - `MAX_DELTA_PER_SAMPLE = 100.0`

Keep:
- raw reading for debugging
- accepted filtered value for stats/windowing

### Thermocouple fault handling

Desired logging behavior:
- immediate “fault started”
- periodic “fault persists”
- recovery message once healthy again

Example:
- `Thermocouple short to ground`
- `fault persists for 60s`
- `recovered after 143s`

---

## Script 2: `render_dome_svg.py`

### Purpose

Consumes the MQTT payload and renders the top-down dome heatmap as SVG.

### Main behavior

- subscribes to the same MQTT topic published by `pizzapi.py`
- parses incoming JSON
- extracts temperatures
- interpolates a heat field with IDW
- writes `dome_heatmap.svg`

### MQTT/environment config

The renderer was updated to read settings from environment variables:

```python
MQTT_HOST = os.getenv("PIZZAPI_BROKER", "192.168.1.150")
MQTT_PORT = int(os.getenv("PIZZAPI_PORT", "1883"))
MQTT_TOPIC = os.getenv("PIZZAPI_TOPIC", "pizzapi/test")
MQTT_USERNAME = os.getenv("PIZZAPI_USERNAME")
MQTT_PASSWORD = os.getenv("PIZZAPI_PASSWORD")
```

Optional output path config:

```python
OUTPUT_PATH = Path(os.getenv("PIZZAPI_SVG_PATH", "/config/www/dome_heatmap.svg"))
```

### Rendering pipeline

#### 1. Read sensor values

The renderer pulls temperatures from:

```python
payload["dome_sensors"]
```

Environmental values come from:

- `payload["ambient_sensor"]["temperature"]`
- `payload["attic_sensor"]["temperature"]`

The dome render side can fall back to `current_reading` if `temperature` is null:

```python
USE_CURRENT_READING_FALLBACK = True
```

#### 2. Build sensor positions

Sensor positions are computed from:
- dome center
- latitude ring radii
- angular placements
- one manual doorway sensor

#### 3. Interpolate the field

Interpolation uses inverse distance weighting (IDW):

- configurable `GRID_STEP`
- configurable `IDW_POWER`
- exact-hit epsilon handling

#### 4. Clip to oven geometry

The heatmap is drawn only where `dome_mask(x, y)` returns true.

#### 5. Draw overlays

The final SVG includes:
- dark background
- dome outline
- heatmap fill
- latitude guide rings
- sensor dots
- sensor labels
- legend
- timestamp / ambient / attic readout

---

## Oven geometry design

### Physical interpretation

The oven footprint is modeled as:

- a main circular dome
- a doorway throat extending downward
- one doorway sensor (`L1_1`) located in the throat
- perimeter sensors on the L1 ring
- inner sensors on L2 and L3 rings
- center sensor on L4

This is a **top-down projection**, not a side cutaway.

### Current geometry model

#### Main variables

```python
R_EQUATOR = 260
CENTER_X = 430
CENTER_Y = 300

DOOR_WIDTH = 280
DOOR_HEIGHT = 60
```

#### Latitude-based ring radii

These are derived from a hemisphere-style projection:

```python
def lat_radius(lat_deg):
    return R_EQUATOR * math.cos(math.radians(lat_deg))

R_L1 = lat_radius(0)    # equator
R_L2 = lat_radius(30)   # 30°N
R_L3 = lat_radius(60)   # 60°N
R_L4 = lat_radius(90)   # pole = 0
```

Interpretation:
- `L1` = 0° latitude / equator / outer perimeter
- `L2` = 30°N
- `L3` = 60°N
- `L4` = 90°N / center pole

### Doorway geometry

The doorway rectangle “bites into” the circle by using the circle intersection as the rectangle top:

```python
def doorway_bounds():
    half_w = DOOR_WIDTH / 2
    x0 = CENTER_X - half_w
    x1 = CENTER_X + half_w
    y0 = CENTER_Y + math.sqrt(R_EQUATOR**2 - half_w**2)
    y1 = y0 + DOOR_HEIGHT
    return x0, x1, y0, y1
```

This creates:
- a circular dome body
- a rectangular throat attached into the lower portion of the circle

### Single-source-of-truth principle

The important design rule is:

All of these must use the same geometry logic:
- `dome_mask()`
- `oven_outline_path()`
- clip path
- visible outline
- doorway sensor placement

Earlier versions drifted because these were defined separately.

---

## Sensor placement design

### Polar placement model

Most sensors use:

```python
(radius, angle_degrees)
```

Where:
- radius chooses the ring
- angle chooses position around the circle

In SVG coordinates:
- `0°` = right
- `90°` = bottom
- `180°` = left
- `270°` = top

### Example layout concept

```python
SENSOR_POLAR = {
    "L1_1": (CENTER_X, y0 + DOOR_HEIGHT * 0.55),  # manual x,y
    "L1_2": (R_L1, 210),
    "L1_3": (R_L1, 170),
    "L1_4": (R_L1, 90),
    "L1_5": (R_L1, 10),
    "L1_6": (R_L1, 330),
    "L2_1": (R_L2, 200),
    "L2_2": (R_L2, 145),
    "L2_3": (R_L2, 35),
    "L2_4": (R_L2, 320),
    "L3_1": (R_L3, 235),
    "L3_2": (R_L3, 155),
    "L3_3": (R_L3, 25),
    "L3_4": (R_L3, 305),
    "L4_1": (R_L4, 0),
}
```

### Important note

`L1_1` is special:
- manual `(x, y)`
- placed in the doorway throat
- not treated like the other outer ring perimeter sensors

### Notebook drift lesson

Whenever `CENTER_X`, `CENTER_Y`, radii, or doorway dimensions change, sensor positions must be recomputed.  
A better pattern is to compute positions fresh during render rather than storing stale globals.

---

## Temperature scaling

### Static debug scale

For cold-weather testing, the renderer used:

```python
TEMP_MIN = 20.0
TEMP_MAX = 60.0
```

This makes 30–40°F values visibly different.

### Hot oven scale

For live hot-fire rendering, higher scales were tested, such as:

```python
TEMP_MIN = 100.0
TEMP_MAX = 700.0
```

This caused the heatmap to disappear during cold testing because all values were below `TEMP_MIN`.

### Recommendation

Use one of these strategies:
1. keep a manual debug scale while geometry is being tuned
2. switch manually between cold/hot profiles
3. eventually auto-scale from live sensor values with padding

---

## SVG visual design

### Current features

- dark dashboard-style background
- white oven outline
- dotted latitude guide rings
- per-sensor dots and labels
- right-side vertical legend
- timestamp / ambient / attic metadata

### Metadata formatting improvements

Timestamp should be simplified:

```python
dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
timestamp = dt.strftime("%Y-%m-%d %H:%M:%S")
```

Ambient and attic formatting should be concise:

```python
def fmt_temp(val):
    try:
        return f"{float(val):.1f}"
    except (TypeError, ValueError):
        return "n/a"
```

---

## Script 3: `svg_camera.py`

### Purpose

Serves the latest rendered image over HTTP so Home Assistant can consume it.

### Endpoints

#### Snapshot endpoint

```text
/snapshot
```

Returns a single JPEG snapshot generated from the current SVG.

#### Camera endpoint

```text
/camera
```

Returns an MJPEG-style multipart stream.

### Important compatibility detail

Home Assistant did not behave reliably with the custom camera integration path, but the Pi-hosted HTTP endpoints themselves worked.

The browser and logs confirmed:
- `/snapshot` returning `200`
- `/camera` returning `200`

That means the server was functioning.

### Example server design

- read `dome_heatmap.svg`
- convert SVG → PNG with `cairosvg`
- convert PNG → JPEG with `Pillow`
- return:
  - still JPEG for `/snapshot`
  - multipart JPEG frames for `/camera`

### Current status

The snapshot feed worked in browser testing.  
Home Assistant’s Generic Camera setup was inconsistent and fragile.

---

## Home Assistant integration

### What worked best

The most stable path is to use the Pi-hosted image directly in a dashboard rather than fighting the camera integration.

#### Dashboard card

```yaml
type: picture
image: http://PI_IP:5001/snapshot
```

If caching becomes an issue, use a cache-busting query parameter or a generated local file workflow later.

### Dashboard layout lessons

The dashboard became awkward when too many charts had equal visual weight.

#### Better hierarchy
Use:
1. heatmap as the hero visual
2. a small row of summary tiles
3. one main trend chart
4. optional lower-priority layer breakdown charts

#### Information types
- Heatmap = spatial state
- Tiles = current state
- Trend chart = recent history
- Ring charts = diagnostics

---

## Current systemd services

### 1. `pizza_pi.service`

Purpose:
- run `pizzapi.py`

Pattern:
- uses environment variables for broker/topic config
- restarts automatically
- logs to journal

### 2. `pizza_dome_svg.service`

Purpose:
- run `render_dome_svg.py`

Typical structure:

```ini
[Unit]
Description=Pizza Dome SVG renderer
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=dadmin
WorkingDirectory=/home/dadmin/Documents/python/
ExecStart=/usr/bin/python3.9 /home/dadmin/Documents/python/render_dome_svg.py
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal
EnvironmentFile=/etc/pizzapi/render_dome_svg.env

[Install]
WantedBy=multi-user.target
```

### 3. `svg_camera.service`

Purpose:
- run `svg_camera.py`

Typical structure:

```ini
[Unit]
Description=SVG Camera Feed
After=network.target

[Service]
User=dadmin
WorkingDirectory=/home/dadmin/Documents/python/
ExecStart=/usr/bin/python3.9 /home/dadmin/Documents/python/svg_camera.py
Restart=always

[Install]
WantedBy=multi-user.target
```

---

## Environment variable strategy

Both long-running Pi services use environment files so secrets do not live in unit files.

Example env values:

```bash
PIZZAPI_BROKER=192.168.1.150
PIZZAPI_PORT=1883
PIZZAPI_TOPIC=pizzapi/test
PIZZAPI_USERNAME=your_user
PIZZAPI_PASSWORD=your_password
PIZZAPI_SVG_PATH=/home/dadmin/Documents/python/dome_heatmap.svg
```

Possible future additions:
- JPG output path
- temp scale profile
- refresh interval

---

## Known gotchas and lessons learned

### SVG generation
- mismatched `<g>` tags caused XML parse errors
- title/subtitle were accidentally duplicated
- geometry drift happened when mask, clip path, and outline used different logic
- stale `SENSOR_POS` values caused labels not to move when center changed

### Home Assistant
- YAML camera platform setup is deprecated / UI-only
- Generic Camera validation was inconsistent for the custom MJPEG endpoint
- direct image display is simpler and more reliable

### Layout
- too many trend charts with equal size made the dashboard awkward
- the heatmap should dominate the layout

### Cold testing
- high temp scales hide variation in low-temperature data

---

## Recommended next steps

### Rendering
- add dynamic temperature scaling
- write both SVG and JPG/PNG on each render
- optionally save a rolling archive for playback/history

### Dashboard
- keep the heatmap as the focal point
- add compact tiles for ambient, attic, average dome, center temp
- reduce duplicate charts

### Analysis
- calculate center-to-edge gradient
- flag uneven heating zones
- compare door sensor to center sensor for heat-loss behavior

### Reliability
- continue using environment files
- keep logs informative but not noisy
- preserve raw readings for debugging

---

## File checklist

### Pi-side runtime files
- `pizzapi.py`
- `render_dome_svg.py`
- `svg_camera.py`

### Service files
- `pizza_pi.service`
- `pizza_dome_svg.service`
- `svg_camera.service`

### Environment files
- `/etc/pizzapi/...env`

### Output artifacts
- `dome_heatmap.svg`
- optional `dome_heatmap.jpg`

---

## One-paragraph project summary

PizzaPi is a Raspberry Pi-based oven monitoring system that reads thermocouples and environmental sensors, publishes structured JSON over MQTT, and uses a second renderer process to turn that data into a top-down dome heatmap. The dome visualization is built from a circular hemisphere projection with latitude-based ring geometry, a doorway throat extension, manual doorway sensor placement, and IDW interpolation over a masked SVG rendering surface. A lightweight HTTP server on the Pi exposes the latest rendered image for Home Assistant dashboard use. The current system is operational, with the main future work being UI refinement, dynamic color scaling, and continued geometry/sensor placement tuning.
