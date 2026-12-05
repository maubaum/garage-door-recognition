# RTSP Door State Monitor

Monitor a door or gate from a fixed RTSP camera. Every three seconds, the script compares a crop of the live frame with reference photos and publishes `open`, `close`, or `unknown` over MQTT.

## Setup

From the project directory, install the dependencies in your Python environment.

```bash
python -m pip install -r requirements.txt
```

For a headless Linux server or Proxmox LXC, use a fresh virtual environment and install `opencv-python-headless>=4.8` in place of `opencv-python`, along with `python-dotenv>=1.0` and `paho-mqtt>=2.0,<3`.

Create a `.env` file beside `cam.py` with your camera and broker settings.

```dotenv
RTSP_URL=rtsp://camera_user:camera_password@camera-host:554/stream1
MQTT_HOST=broker-host
MQTT_PORT=1883
MQTT_TOPIC=cam-tapo/door/state
MQTT_USER=broker_user
MQTT_PASSWORD=broker_password
```

`RTSP_URL` is required. Leave `MQTT_HOST` blank to check and log the state locally. The port and topic shown are the defaults. Set `MQTT_USER` and `MQTT_PASSWORD` if your broker requires authentication.

## Run options

| Command | Behavior |
| --- | --- |
| `python cam.py` | Check and publish each result without saving pictures. |
| `python cam.py SAVE` | Also save each checked crop as a timestamped JPEG. Open and closed checks go to `output/matches/`. Unknown checks go to `output/unknown/`. |
| `python cam.py --help` | Show the command-line options. |

The RTSP connection stays open and frames are read continuously between checks.

### Example console output

```text
> python cam.py
[ENROLL] open=8, closed=8
RTSP stream opened.
[MQTT] Connected. Topic: cam-tapo/door/state
[CHECK] closed (open=0.142, closed=0.914)
[CHECK] closed (open=0.141, closed=0.916)
[CHECK] closed (open=0.142, closed=0.913)
[DOOR] Confirmed: closed
[CHECK] closed (open=0.144, closed=0.914)
[CHECK] closed (open=0.141, closed=0.915)
[CHECK] closed (open=0.143, closed=0.916)
```

## Crop and reference photos

Set `CROP_REFERENCE_SIZE` and `CROP_BOUNDS` near the top of [cam.py](cam.py). The crop bounds are `(181, 238, 282, 372)` in a `1280 × 720` reference frame. Coordinates are `(left, top, right, bottom)` from the top-left corner, with the right and bottom edges excluded. That gives a `101 × 134` crop at the reference resolution. The script scales the coordinates for other frame sizes. Keep the camera angle and framing consistent, and include the latch or gap that visibly changes as the door opens.

Put at least one clearly open and one fully closed reference photo in `enroll/`. Use names such as `open_01.jpg` and `close_01.jpg` (or `closed_01.jpg`). The script accepts JPG, JPEG, and PNG. Use full frames from the same camera or crops that match the configured crop's aspect ratio. If you move the camera or change the crop, replace any pre-cropped references to match. Add references for the lighting conditions you expect the camera to see.

## Detection thresholds

The script converts the crop and references to grayscale and compares them at the same size using OpenCV's normalized correlation. The `[CHECK]` line prints the best score for each state. Higher scores indicate closer matches.

| Constant in `cam.py` | Default | Effect |
| --- | --- | --- |
| `DETECT_EVERY_N_SECONDS` | `3.0` | Time between checks. |
| `MIN_MATCH_SCORE` | `0.75` | Minimum score of the winning state. |
| `MIN_SCORE_MARGIN` | `0.15` | Minimum gap between the winning and runner-up scores. |
| `CONFIRM_READINGS` | `3` | Consecutive identical results required to log `[DOOR] Confirmed` for a new state. MQTT publishes every check immediately. |

Both score thresholds must pass. If either fails, the result is `unknown`. For example, an open score of `0.83` and a closed score of `0.74` give a gap of `0.09`, so the result is `unknown`. Test threshold changes on separate captures of both states before relying on them. If known states often come back as `unknown`, start by adding reference photos from the conditions where the scores drop.

## Example classifications

These actual camera crops show the door open, fully closed, and between positions. The labels are the MQTT payloads.

| `open` | `close` | `unknown` |
| :---: | :---: | :---: |
| ![Open door crop](docs/examples/open.png) | ![Closed door crop](docs/examples/close.png) | ![Partly open door crop classified as unknown](docs/examples/unknown.png) |

## Home Assistant

Configure an MQTT binary sensor with state topic `cam-tapo/door/state` (or your `MQTT_TOPIC`), payload on `open`, and payload off `close`. For a garage door, set the device class to `garage_door`. To display an uncertain detection as **Unknown**, enter this value template.

```jinja
{{ 'None' if value == 'unknown' else value }}
```
