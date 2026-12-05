"""Computer vision for EDITH: the camera, face detection and object detection.

- camera_look:   take a photo with the webcam and answer a question about it (Gemini vision)
- detect_objects: find and label things in a photo or the camera view, boxes drawn on a copy
- detect_faces:  find faces (offline with OpenCV's YuNet model if present, else Gemini)
- live_camera:   a live camera window with face boxes, until closed (Esc)

The camera is only switched on when one of these tools is used. Pictures are saved in
Documents\\EDITH Files\\Vision and shown in the chat.
"""
import json
import re
import threading
import time
from pathlib import Path

import numpy as np

import config

MODELS = [config.MODEL, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-2.5-flash"]
YUNET = config.DATA_DIR / "models" / "face_detection_yunet_2023mar.onnx"
COLORS = [(94, 234, 212), (139, 92, 246), (248, 113, 113), (250, 204, 21), (56, 189, 248),
          (244, 114, 182), (52, 211, 153), (251, 146, 60)]          # RGB, EDITH's palette


def _out_dir() -> Path:
    import files
    d = files.output_dir() / "Vision"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _deliver(path: Path) -> None:
    try:
        import files
        files.deliver(str(path))
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------ camera ---
_cam_lock = threading.Lock()
_live = {"on": False, "thread": None}


def _open_camera(index: int = 0):
    import cv2
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap.release()
        return None
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    return cap


def _snapshot():
    """One well-exposed photo from the webcam (BGR array) or None. Uses the live window's
    frame if it is open (Windows lets only one app hold the camera)."""
    if _live["on"] and _live.get("frame") is not None:
        return _live["frame"].copy()
    with _cam_lock:
        cap = _open_camera()
        if cap is None:
            return None
        try:
            frame = None
            t0 = time.time()
            while time.time() - t0 < 1.2:              # let auto-exposure settle
                ok, f = cap.read()
                if ok:
                    frame = f
            return frame
        finally:
            cap.release()


def _save(img_bgr, stem: str) -> Path:
    import cv2
    p = _out_dir() / f"{stem}_{time.strftime('%Y%m%d_%H%M%S')}.jpg"
    cv2.imwrite(str(p), img_bgr, [cv2.IMWRITE_JPEG_QUALITY, 92])
    return p


def _load(image_path: str):
    """(BGR image, where it came from) from a file, or from the camera when no path."""
    import cv2
    if image_path:
        p = Path(image_path).expanduser()
        if not p.exists():
            return None, f"Not found: {p}"
        img = cv2.imdecode(np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_COLOR)
        return (img, p.name) if img is not None else (None, f"Can't read {p.name} as an image.")
    img = _snapshot()
    return (img, "camera") if img is not None else (None, "Couldn't open the camera (is another app using it?).")


# ------------------------------------------------------------------ gemini ---
def _gemini(img_bgr, prompt: str, json_out: bool = False) -> str:
    import cv2
    from google import genai
    from google.genai import types
    if not config.api_key():
        raise RuntimeError("needs a Gemini key")
    h, w = img_bgr.shape[:2]
    scale = min(1.0, 1600 / max(h, w))
    small = cv2.resize(img_bgr, (int(w * scale), int(h * scale))) if scale < 1 else img_bgr
    ok, jpg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 90])
    client = genai.Client(api_key=config.api_key())
    cfg = types.GenerateContentConfig(response_mime_type="application/json") if json_out else None
    last = ""
    for model in dict.fromkeys(MODELS):
        try:
            r = client.models.generate_content(model=model, config=cfg, contents=[
                types.Part.from_bytes(data=jpg.tobytes(), mime_type="image/jpeg"), prompt])
            if (r.text or "").strip():
                return r.text.strip()
        except Exception as e:  # noqa: BLE001  (quota / overloaded → next model)
            last = str(e)[:150]
    raise RuntimeError(last or "no answer")


def _boxes_from_json(text: str) -> list[dict]:
    m = re.search(r"\[.*\]", text, re.S)
    try:
        items = json.loads(m.group(0) if m else text)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        b = it.get("box_2d") or it.get("box")
        if not (isinstance(b, list) and len(b) == 4):
            continue
        y0, x0, y1, x1 = (float(v) for v in b)
        if y1 - y0 < 8 or x1 - x0 < 8:          # under ~1% of the picture: a false detection
            continue
        out.append({"label": str(it.get("label", "object"))[:40], "box": [y0, x0, y1, x1]})
    return out


def _plausible_face(box) -> bool:
    y0, x0, y1, x1 = box
    ratio = (x1 - x0) / max(1e-6, (y1 - y0))
    return 0.5 <= ratio <= 1.6 and (y1 - y0) >= 15      # face-shaped, not a sliver


def _draw(img_bgr, dets: list[dict], normalized: bool):
    """Boxes + labels on a copy. dets: {label, box=[ymin,xmin,ymax,xmax] (0-1000) or pixels}."""
    import cv2
    img = img_bgr.copy()
    h, w = img.shape[:2]
    th = max(2, int(round(min(h, w) / 300)))
    fs = max(0.5, min(h, w) / 900)
    labels = sorted({d["label"].lower() for d in dets})
    for d in dets:
        y0, x0, y1, x1 = d["box"]
        if normalized:
            y0, y1, x0, x1 = y0 * h / 1000, y1 * h / 1000, x0 * w / 1000, x1 * w / 1000
        r, g, b = COLORS[labels.index(d["label"].lower()) % len(COLORS)]
        c = (b, g, r)
        p0, p1 = (int(x0), int(y0)), (int(x1), int(y1))
        cv2.rectangle(img, p0, p1, c, th)
        (tw, tht), _ = cv2.getTextSize(d["label"], cv2.FONT_HERSHEY_SIMPLEX, fs, th)
        ty = max(int(y0), tht + 8)
        cv2.rectangle(img, (int(x0), ty - tht - 8), (int(x0) + tw + 8, ty), c, -1)
        cv2.putText(img, d["label"], (int(x0) + 4, ty - 5), cv2.FONT_HERSHEY_SIMPLEX, fs, (10, 10, 20), th)
    return img


def _summary(dets: list[dict]) -> str:
    counts: dict[str, int] = {}
    for d in dets:
        counts[d["label"]] = counts.get(d["label"], 0) + 1
    return ", ".join(f"{n} {k}" if n > 1 else k for k, n in sorted(counts.items(), key=lambda x: -x[1]))


# ------------------------------------------------------------------- tools ---
def camera_look(question: str = "What do you see?") -> str:
    """Look through the webcam and answer a question about what's in front of it (who/what
    is there, what someone is holding, reading a page or label held up, how many people,
    describing the room...). Takes one photo; the camera is off again afterwards."""
    img, src = _load("")
    if img is None:
        return src
    p = _save(img, "camera")
    _deliver(p)
    try:
        return _gemini(img, f"{question}\nAnswer briefly and concretely. Don't identify people by name.")
    except Exception as e:  # noqa: BLE001
        return f"Took a photo ({p}) but couldn't analyse it: {e}"


def detect_objects(image_path: str = "", what: str = "") -> str:
    """Detect and label objects in an image file, or in the webcam view when image_path is
    empty. `what` optionally narrows it ("bottles", "text and signs", "fruit"). Draws labelled
    boxes on a copy, shows it in the chat, and returns what was found with counts."""
    img, src = _load(image_path)
    if img is None:
        return src
    focus = f"Only detect: {what}." if what else "Detect the distinct, prominent objects (up to 30)."
    try:
        raw = _gemini(img, f"{focus} Return a JSON list; each item has \"label\" (a short, specific "
                           "name, e.g. 'coffee mug', 'laptop', 'person') and \"box_2d\" as "
                           "[ymin, xmin, ymax, xmax] scaled 0-1000.", json_out=True)
    except Exception as e:  # noqa: BLE001
        return f"Object detection needs Gemini (internet/quota): {e}"
    dets = _boxes_from_json(raw)
    if not dets:
        return f"No {what or 'objects'} found in the {src}."
    p = _save(_draw(img, dets, normalized=True), "objects")
    _deliver(p)
    return f"Found in the {src}: {_summary(dets)}. Labelled picture: {p}"


def _faces_offline(img_bgr):
    import cv2
    if not YUNET.exists():
        return None
    h, w = img_bgr.shape[:2]
    det = cv2.FaceDetectorYN.create(str(YUNET), "", (w, h), 0.8, 0.3, 5000)
    _, faces = det.detect(img_bgr)
    out = []
    for f in faces if faces is not None else []:
        x, y, fw, fh, score = f[0], f[1], f[2], f[3], f[-1]
        out.append({"label": f"face {score:.0%}", "box": [y, x, y + fh, x + fw]})
    return out


def detect_faces(image_path: str = "") -> str:
    """Find human faces in an image file, or in the webcam view when image_path is empty.
    Counts them and draws boxes on a copy shown in the chat. Detects faces only; it does not
    recognise who someone is."""
    img, src = _load(image_path)
    if img is None:
        return src
    faces = _faces_offline(img)
    how = "offline"
    if faces is None:                                   # no local model: ask Gemini
        how = "Gemini"
        try:
            raw = _gemini(img, "Detect every clearly visible real human face (eyes/nose/mouth "
                               "area). Ignore landscapes, rocks, shadows and patterns that only "
                               "resemble faces. Return a JSON list of {\"label\": \"face\", \"box_2d\": "
                               "[ymin, xmin, ymax, xmax] scaled 0-1000}. Return [] if there are none.",
                          json_out=True)
        except Exception as e:  # noqa: BLE001
            return f"Face detection needs the offline model or Gemini: {e}"
        faces = [dict(d, label="face") for d in _boxes_from_json(raw) if _plausible_face(d["box"])]
        img_out = _draw(img, faces, normalized=True) if faces else img
    else:
        img_out = _draw(img, faces, normalized=False) if faces else img
    if not faces:
        return f"No faces found in the {src}."
    p = _save(img_out, "faces")
    _deliver(p)
    n = len(faces)
    return f"{n} face{'s' if n != 1 else ''} found in the {src} ({how}). Picture with boxes: {p}"


def live_camera(turn_on: bool = True) -> str:
    """Open (or close) a live camera window that shows the webcam with face boxes in real
    time. The user can close it with Esc or the window's X."""
    if not turn_on:
        _live["on"] = False
        return "Live camera closed."
    if _live["on"]:
        return "The live camera is already open."
    _live["on"] = True
    t = threading.Thread(target=_live_loop, daemon=True, name="edith-camera")
    _live["thread"] = t
    t.start()
    time.sleep(1.0)
    if not _live["on"]:
        return _live.get("error", "Couldn't open the camera.")
    return ("Live camera open with face detection." if YUNET.exists() else
            "Live camera open (face boxes need the offline face model: data/models).")


def _live_loop() -> None:
    import cv2
    win = "EDITH Vision  (Esc to close)"
    with _cam_lock:
        cap = _open_camera()
        if cap is None:
            _live.update(on=False, error="Couldn't open the camera (is another app using it?).")
            return
        det, size = None, None
        frames, t_fps, fps = 0, time.time(), 0.0
        try:
            while _live["on"]:
                ok, frame = cap.read()
                if not ok:
                    break
                _live["frame"] = frame
                h, w = frame.shape[:2]
                view = frame.copy()
                n = 0
                if YUNET.exists():
                    if det is None or size != (w, h):
                        det, size = cv2.FaceDetectorYN.create(str(YUNET), "", (w, h), 0.8, 0.3, 5000), (w, h)
                    _, faces = det.detect(frame)
                    for f in faces if faces is not None else []:
                        x, y, fw, fh = (int(v) for v in f[:4])
                        cv2.rectangle(view, (x, y), (x + fw, y + fh), (212, 234, 94), 2)
                        cv2.putText(view, f"face {f[-1]:.0%}", (x, max(18, y - 8)), cv2.FONT_HERSHEY_SIMPLEX,
                                    0.6, (212, 234, 94), 2)
                        for k in range(5):                  # eyes, nose, mouth corners
                            cv2.circle(view, (int(f[4 + 2 * k]), int(f[5 + 2 * k])), 3, (246, 92, 139), -1)
                    n = 0 if faces is None else len(faces)
                frames += 1
                if time.time() - t_fps >= 1:
                    fps, frames, t_fps = frames / (time.time() - t_fps), 0, time.time()
                cv2.putText(view, f"EDITH VISION  faces: {n}  {fps:.0f} fps", (12, 28),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (212, 234, 94), 2)
                cv2.imshow(win, view)
                if cv2.waitKey(1) & 0xFF == 27 or cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
                    break
        finally:
            _live.update(on=False, frame=None)
            cap.release()
            cv2.destroyWindow(win)


VISION_TOOLS = [camera_look, detect_objects, detect_faces, live_camera]
