"""Local API used by the Qt host. All selections and results belong to this process."""
import copy
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import uuid

from .runs.config import configure
from .inputs import Folders, LABELS, json_mesh, read_surface
from .runs import Job
from .exports import new_directory
from .runs.processes import hardware


class App:
    def __init__(self, work_root=None):
        work_root = Path(work_root or tempfile.gettempdir()).resolve()
        if os.name == "nt":
            # Python and VTK both support Win32 extended-length paths; inherited
            # OneDrive project roots can already use most of MAX_PATH.
            location = str(work_root)
            prefix = "\\\\?\\"
            if not location.startswith(prefix):
                work_root = Path(prefix + ("UNC\\" + location[2:] if location.startswith("\\\\") else location))
        work_root.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="s-", dir=work_root)
        self.work_root = Path(self.temp.name).resolve()
        self.folders = Folders()
        self.jobs = {}
        self.verified = {}
        self.lock = threading.RLock()
        self.hardware_lock = threading.Lock()
        self.device_info = None
        self.verified_kernel_devices = set()
        self.on_solver = None
        self.closed = False

    def hardware(self):
        with self.hardware_lock:
            if self.device_info is None:
                self.device_info = hardware(self.work_root)
            return self.device_info.copy()

    def key(self, body):
        return json.dumps([body["folder"], body["pairs"], body["reference"], body.get("unit")],
                          sort_keys=True, ensure_ascii=False)

    def dispatch(self, route, body=None):
        if self.closed:
            raise ValueError("This application session has ended.")
        body = body or {}
        route = route.removeprefix("/api/").strip("/")
        if route == "hardware":
            return self.hardware()
        if route == "folder":
            return self.folders.register(body["kind"], body["path"])
        if route == "mesh":
            path = self.folders.file(body["token"], body["name"])
            try:
                points, faces, _ = read_surface(path)
            except ValueError as error:
                raise ValueError(f"{path.name}: {error}") from error
            return json_mesh(points, faces)
        if route == "validate":
            with tempfile.TemporaryDirectory(dir=self.work_root) as directory:
                result = self.folders.freeze(body, Path(directory))
            with self.lock:
                self.verified[self.key(body)] = result["fingerprint"]
            return result
        if route == "run/start":
            return self.start(body)
        if not route.startswith("run/") or not isinstance(body.get("id"), str):
            raise ValueError("Unknown local command.")
        with self.lock:
            job = self.jobs.get(body["id"])
        if job is None:
            raise ValueError("This run is outside the current session.")
        if route == "run/status":
            return job.status()
        if route == "run/cancel":
            with job.lock:
                if job.state == "running":
                    job.cancel.set()
            return job.status()
        if route == "run/retry":
            with self.lock:
                if self.closed or any(j.status()["state"] == "running" for j in self.jobs.values()):
                    raise ValueError("Wait for the active registration or export to finish.")
                job.launch(retry=True)
            return job.status()
        if route == "run/result":
            with job.lock:
                state = job.status()
                state.update(metrics=copy.deepcopy(job.metrics), diagnostics=copy.deepcopy(job.diagnostics),
                             geometryChecks=copy.deepcopy(job.geometry_checks), unit=job.request["unit"],
                             reference=job.request["reference"], fingerprint=job.validation["fingerprint"])
                return state
        if route == "run/mesh":
            return job.mesh(body["index"], body["kind"], body["surface"])
        if route == "run/frames":
            if not job.request["interpolation"].get("enabled", True):
                raise ValueError("Motion Interpolation is off for this run.")
            if not job.results_ready:
                raise ValueError("The interpolated motion has not passed geometry verification.")
            import numpy as np
            from .motion import load_motion
            times = np.asarray(body["times"], dtype=float)
            if times.ndim != 1 or not 1 <= len(times) <= 8 or not np.isfinite(times).all() or np.any((times<0)|(times>1)):
                raise ValueError("Request 1 to 8 finite phase times in [0,1].")
            motion = load_motion(job.directory, 0)
            models = [motion.surfaces[side] for side in LABELS]
            return b"".join(model.evaluate(t).astype("<f8").tobytes() for t in times for model in models)
        raise ValueError("Unknown local command.")

    def start(self, body):
        request = copy.deepcopy(body)
        hw = self.hardware()
        files = configure(request, hw)
        output = None
        if files:
            folder = request["output"].get("folder")
            if not folder:
                raise ValueError("Select an output folder for the requested exports.")
            output, _ = self.folders.get(folder["token"], "output")
        with self.lock:
            if self.closed or any(j.status()["state"] == "running" for j in self.jobs.values()):
                raise ValueError("Wait for the active registration to finish.")
            started = time.monotonic()
            identifier = uuid.uuid4().hex
            directory = Path(tempfile.mkdtemp(prefix="j-", dir=self.work_root))
            destination = None
            try:
                validated = self.folders.freeze(request, directory)
                previous = body.get("fingerprint") or self.verified.get(self.key(body))
                if previous and previous != validated["fingerprint"]:
                    raise ValueError("Input files changed after validation. Review and confirm the import again.")
                request["unit"] = validated["unit"]
                if files:
                    destination = new_directory(output)
                model_key = "cpuName" if request["compute"]["device"] == "cpu" else "gpuName"
                job = Job(identifier, directory, request, validated, files, destination, started,
                          device_model=hw.get(model_key), on_solver=self.on_solver,
                          verified_kernel_devices=self.verified_kernel_devices)
                self.jobs[identifier] = job
                job.launch()
            except Exception:
                self.jobs.pop(identifier, None)
                shutil.rmtree(directory)
                if destination:
                    destination.rmdir()
                raise
            return {"id": identifier, "path": str(destination) if destination else None}

    def close(self):
        with self.lock:
            self.closed = True
            jobs = list(self.jobs.values())
            for job in jobs:
                job.cancel.set()
        for job in jobs:
            if job.th:
                job.th.join()
        self.temp.cleanup()
