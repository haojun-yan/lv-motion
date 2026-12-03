"""Render one export using the same Three.js plot as the desktop preview."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
from .resources import Resources, pack_mesh


class MotionFrames:
    def __init__(self, spec):
        self.spec = spec
        self.frames = int(spec["frames"])
        if self.frames < 2:
            raise ValueError("A video needs at least two frames.")
        from backend.motion import _load_motion_file
        self.models = _load_motion_file(Path(spec["motion"]), self.frames).surfaces
        self.bounds = None

    def positions(self, index):
        if not 0 <= index < self.frames:
            raise ValueError("Unknown frame.")
        t = index / (self.frames - 1)
        return [model.evaluate(t) for model in self.models.values()]

    def resource(self, route, params):
        if route == "config":
            if self.bounds is None:
                lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
                for index in range(self.frames):
                    for points in self.positions(index):
                        lo = np.minimum(lo, points.min(axis=0))
                        hi = np.maximum(hi, points.max(axis=0))
                self.bounds = np.concatenate([lo, hi]).tolist()
            data = {key: self.spec[key] for key in ("surface","settings","frames")}
            data["bounds"] = self.bounds
            return json.dumps(data, allow_nan=False).encode(), "application/json"
        if route == "topology":
            model = self.models[params["surface"]]
            return pack_mesh(dict(positions=model.reference, indices=model.faces)), "application/octet-stream"
        if route == "positions":
            positions = self.positions(int(params["index"]))
            return b"".join(p.astype("<f8",copy=False).tobytes() for p in positions), "application/octet-stream"
        raise ValueError("Unknown render resource.")


def run(spec):
    from PySide6.QtCore import QCoreApplication, QTimer, QUrl, Qt
    from PySide6.QtWidgets import QApplication
    from PySide6.QtWebEngineWidgets import QWebEngineView
    motion = MotionFrames(spec)
    output = Path(spec["output"])
    ffmpeg = Path(sys.executable).parent / "Library" / "bin" / "ffmpeg.exe"
    codec = ["-c:v","libx264","-preset","fast","-pix_fmt","yuv420p"] if output.suffix.lower() == ".mp4" else ["-c:v","mjpeg","-q:v","2","-pix_fmt","yuvj420p"]
    command = [str(ffmpeg), "-nostdin","-hide_banner","-v","error","-y","-f","image2pipe","-framerate",
               str(spec["settings"]["fps"]),"-vcodec","mjpeg","-i","pipe:0", *codec, str(output)]
    encoder = subprocess.Popen(command, stdin=subprocess.PIPE, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    count = 0
    def upload(index, data):
        nonlocal count
        if count != index or index >= motion.frames or not data.startswith(b"\xff\xd8"):
            raise ValueError("Unexpected encoded frame.")
        encoder.stdin.write(data)
        count += 1
        print(json.dumps({"completed":count,"total":motion.frames}), flush=True)

    # Render normally into Chromium's compositor while keeping the widget off the desktop.
    os.environ.pop("QTWEBENGINE_REMOTE_DEBUGGING", None)
    qt = QApplication([sys.argv[0]])
    resources = Resources(motion.resource, upload)
    view = QWebEngineView()
    view.setAttribute(Qt.WA_DontShowOnScreen)
    view.resize(1300,1000)
    timer = QTimer()
    timer.setInterval(1000)
    last = [0, 0]
    failure = ["Renderer exited before completing the video."]
    def complete(error):
        failure[0] = error
        qt.quit()
    def check_timeout():
        if count != last[0]:
            last[:] = [count, 0]
        last[1] += 1
        if last[1] >= 240:
            complete("Timed out waiting for the video renderer.")
    timer.timeout.connect(check_timeout)
    timer.start()
    def title_changed(title):
        if title.startswith("LV_RENDER "):
            payload = json.loads(title[len("LV_RENDER "):])
            complete(payload.get("error"))
    view.titleChanged.connect(title_changed)
    view.loadFinished.connect(lambda ok: None if ok else complete("Could not open renderer resources."))
    view.renderProcessTerminated.connect(lambda *_: complete("Qt WebEngine renderer terminated."))
    view.show()
    view.load(QUrl(resources.url + "?render=1"))
    try:
        qt.exec()
    finally:
        resources.close()
        encoder.stdin.close()
        returncode = encoder.wait()
    if failure[0] or returncode or count != motion.frames:
        raise RuntimeError(failure[0] or f"Video encoder failed (status {returncode}, {count}/{motion.frames} frames).")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", required=True, type=Path)
    args = parser.parse_args()
    run(json.loads(args.spec.read_text(encoding="utf-8-sig")))


if __name__ == "__main__":
    main()
