import argparse
import os
import time
import cv2
from datetime import datetime
from dotenv import load_dotenv
import paho.mqtt.client as mqtt

load_dotenv()

RTSP_URL = os.getenv("RTSP_URL")
MQTT_TOPIC = os.getenv("MQTT_TOPIC", "cam-tapo/door/state")

ENROLL_DIR = "enroll"
OUT_DIR = "output"

# Blue rectangle in the 1280 × 720 reference image (left, top, right, bottom).
CROP_REFERENCE_SIZE = (1280, 720)
CROP_BOUNDS = (181, 238, 282, 372)

TEMPLATE_SIZE = (CROP_BOUNDS[2] - CROP_BOUNDS[0], CROP_BOUNDS[3] - CROP_BOUNDS[1])
DETECT_EVERY_N_SECONDS = 3.0
MIN_MATCH_SCORE = 0.75
MIN_SCORE_MARGIN = 0.15
CONFIRM_READINGS = 3

def ensure_dirs():
    os.makedirs(os.path.join(OUT_DIR, "matches"), exist_ok=True)
    os.makedirs(os.path.join(OUT_DIR, "unknown"), exist_ok=True)

def now_str():
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")

def open_rtsp(url: str):
    cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap

def start_mqtt():
    host = os.getenv("MQTT_HOST", "").strip()
    if not host:
        print("[MQTT] Set MQTT_HOST in .env to enable publishing.", flush=True)
        return None

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            print(f"[MQTT] Connection failed: {reason_code}", flush=True)
        else:
            print(f"[MQTT] Connected. Topic: {MQTT_TOPIC}", flush=True)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.username_pw_set(os.getenv("MQTT_USER"), os.getenv("MQTT_PASSWORD"))
    client.max_queued_messages_set(100)
    client.on_connect = on_connect
    client.connect_async(host, int(os.getenv("MQTT_PORT", "1883")))
    client.loop_start()
    return client

def crop_frame(frame):
    height, width = frame.shape[:2]
    reference_width, reference_height = CROP_REFERENCE_SIZE
    left, top, right, bottom = CROP_BOUNDS
    x0 = round(left * width / reference_width)
    y0 = round(top * height / reference_height)
    x1 = round(right * width / reference_width)
    y1 = round(bottom * height / reference_height)
    return frame[y0:y1, x0:x1]

def prepare_template(image):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, TEMPLATE_SIZE, interpolation=cv2.INTER_AREA)
    # Normalized correlation is undefined for a constant image.
    _, contrast = cv2.meanStdDev(gray)
    return gray if contrast[0, 0] >= 1.0 else None


def load_templates(enroll_dir):
    templates = {"open": [], "closed": []}
    states = {"open": "open", "close": "closed", "closed": "closed"}
    template_aspect = TEMPLATE_SIZE[0] / TEMPLATE_SIZE[1]

    for filename in sorted(os.listdir(enroll_dir)):
        stem, extension = os.path.splitext(filename.lower())
        state = states.get(stem.split("_", 1)[0])
        if state is None or extension not in {".jpg", ".jpeg", ".png"}:
            continue

        image = cv2.imread(os.path.join(enroll_dir, filename))
        if image is None:
            print(f"[ENROLL] Could not read {filename}")
            continue

        height, width = image.shape[:2]
        # An image with the crop's aspect ratio is already cropped.
        if abs(width / height / template_aspect - 1) > 0.05:
            image = crop_frame(image)

        template = prepare_template(image) if image.size else None
        if template is None:
            print(f"[ENROLL] Image has insufficient contrast: {filename}")
            continue

        templates[state].append(template)

    if not all(templates.values()):
        raise RuntimeError(
            f"Add at least one valid photo for each state to '{enroll_dir}' "
            "(open_*.jpg and either close_*.jpg or closed_*.jpg)."
        )

    print(f"[ENROLL] open={len(templates['open'])}, closed={len(templates['closed'])}")
    return templates


def classify_door(crop, templates):
    sample = prepare_template(crop) if crop.size else None
    if sample is None:
        return "unknown", {"open": 0.0, "closed": 0.0}

    scores = {
        state: max(
            float(cv2.matchTemplate(sample, template, cv2.TM_CCOEFF_NORMED)[0, 0])
            for template in references
        )
        for state, references in templates.items()
    }
    best, other = sorted(scores, key=scores.get, reverse=True)
    if scores[best] < MIN_MATCH_SCORE or scores[best] - scores[other] < MIN_SCORE_MARGIN:
        return "unknown", scores
    return best, scores


def main(save_images=False):
    if not RTSP_URL:
        raise RuntimeError("Set RTSP_URL in .env.")

    templates = load_templates(ENROLL_DIR)
    if save_images:
        ensure_dirs()

    cap = open_rtsp(RTSP_URL)
    mqtt_client = None
    try:
        if not cap.isOpened():
            raise RuntimeError("Could not open the RTSP stream. Check the URL, credentials, and IP address.")
        print("RTSP stream opened.")
        mqtt_client = start_mqtt()

        next_detection_at = time.monotonic()
        pending_state = reported_state = None
        consecutive = 0

        while True:
            ok, frame = cap.read()
            if not ok or frame is None or frame.size == 0:
                print("[STREAM] Could not read a frame. Reconnecting...")
                cap.release()
                time.sleep(2)
                cap = open_rtsp(RTSP_URL)
                next_detection_at = time.monotonic()
                consecutive = 0
                pending_state = reported_state = None
                continue

            now = time.monotonic()
            if now < next_detection_at:
                continue
            next_detection_at = now + DETECT_EVERY_N_SECONDS

            crop = crop_frame(frame)
            state, scores = classify_door(crop, templates)
            print(
                f"[CHECK] {state} (open={scores['open']:.3f}, closed={scores['closed']:.3f})",
                flush=True,
            )
            if mqtt_client is not None:
                payload = "close" if state == "closed" else state
                message = mqtt_client.publish(MQTT_TOPIC, payload, qos=1)
                if message.rc != mqtt.MQTT_ERR_SUCCESS:
                    print(f"[MQTT] {payload}: {mqtt.error_string(message.rc)}", flush=True)

            if state == pending_state:
                consecutive += 1
            else:
                pending_state, consecutive = state, 1

            if consecutive >= CONFIRM_READINGS and state != reported_state:
                reported_state = state
                print(f"[DOOR] Confirmed: {state}", flush=True)

            if not save_images:
                continue

            subdir = "unknown" if state == "unknown" else "matches"
            path = os.path.join(OUT_DIR, subdir, f"{state}_{now_str()}.jpg")
            if crop.size and cv2.imwrite(path, crop, [cv2.IMWRITE_JPEG_QUALITY, 90]):
                print(f"[SAVE] {path}")
            else:
                print(f"[SAVE] Could not save {path}")
    finally:
        cap.release()
        if mqtt_client is not None:
            mqtt_client.disconnect()
            mqtt_client.loop_stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check door state and publish it via MQTT.")
    parser.add_argument("mode", nargs="?", choices=["SAVE"], help="Save camera images to disk.")
    args = parser.parse_args()
    main(save_images=args.mode == "SAVE")
