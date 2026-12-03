"""Launch only private local worker processes and relay their real progress."""
import json
import math
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time

import psutil
from ..registration.geometry import GeometryError

APP = Path(__file__).resolve().parents[2]
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Cancelled(RuntimeError):
    pass


class DeviceError(RuntimeError):
    pass


class Stagnated(RuntimeError):
    def __init__(self, message, *, stage=None, seconds=None):
        super().__init__(message)
        self.stage, self.seconds = stage, seconds


class TrialWatchdog:
    """Measure silence within a scientific stage, never the duration of a trial."""
    # Cold native imports and a first GPU optimization step can take minutes.
    WINDOWS = {"startup": 300, "preparation": 600, "optimization": 900,
               "geometry": 600, "metrics": 600}

    def __init__(self, limits=None, now=time.monotonic):
        self.limits = {**self.WINDOWS, **(limits or {})}
        self.now = now
        self.stage = "startup"
        self.advanced = now()
        self.seen = {}
        self.best_objective = {}

    def observe(self, event):
        solver = event.get("solver", {})
        stage = event.get("progressStage")
        if stage not in self.limits:
            return
        phase = solver.get("phase", event.get("phase"))
        key = (phase, stage)
        iteration = solver.get("iteration")
        count = event.get("progressIndex", event.get("completed", 0))
        position = (count, iteration if isinstance(iteration, int) else -1)
        objective = solver.get("objective")
        objective_advanced = False
        if stage == "optimization" and iteration is None and isinstance(objective, (float, int)) and math.isfinite(objective):
            best = self.best_objective.get(key)
            if best is None or objective < best - max(1e-12, abs(best) * 1e-9):
                self.best_objective[key] = objective
                objective_advanced = True
        if key not in self.seen or position > self.seen[key] or objective_advanced:
            self.seen[key] = position
            self.stage = stage
            self.advanced = self.now()

    def check(self):
        if self.now() - self.advanced >= self.limits[self.stage]:
            raise Stagnated(f"No scientific progress in {self.stage} for {self.limits[self.stage]:g} seconds.",
                            stage=self.stage, seconds=self.limits[self.stage])


def child_env(threads=None):
    env = dict(os.environ)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", PYTHONUTF8="1", PYTHONUNBUFFERED="1",
               PYTHONPATH=str(APP))
    if threads:
        for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                     "NUMEXPR_NUM_THREADS", "VTK_SMP_MAX_THREADS"):
            env[name] = str(threads)
    return env


def kill_owned(process):
    if process.poll() is not None:
        return
    # Suspend the exact child before walking its descendants so the renderer cannot
    # launch another Chromium/FFmpeg helper during shutdown.
    try:
        root = psutil.Process(process.pid)
        root.suspend()
        children = root.children(recursive=True)
        for child in children:
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
        root.kill()
        psutil.wait_procs(children, timeout=3)
    except psutil.NoSuchProcess:
        pass
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()


def execute(module, args, directory, event, *, cancel=None, deadline=None, threads=None, watchdog=None):
    if cancel and cancel.is_set():
        raise Cancelled("Run cancelled.")
    # A hard termination cannot run the child's finally blocks. Keep third-party
    # temporary files under this parent-owned directory for deterministic cleanup.
    with tempfile.TemporaryDirectory(prefix="w", dir=directory) as scratch:
        env = child_env(threads)
        env.update(TMP=scratch, TEMP=scratch, TMPDIR=scratch)
        _execute(module, args, directory, event, cancel, deadline, env, watchdog)


def _execute(module, args, directory, event, cancel, deadline, env, watchdog=None):
    # Win32 CreateProcess limits its current-directory argument even for paths
    # with an extended-length prefix. Private workers address all data explicitly.
    cwd = directory
    if module == "backend.worker":
        args = [*args, "--run-dir", str(directory)]
        cwd = None
    elif module == "desktop.render_video":
        cwd = None
    cmd = [sys.executable, "-B", "-u", "-m", module, *args]
    process = subprocess.Popen(cmd, cwd=cwd, env=env, creationflags=HIDDEN,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                               text=True, encoding="utf-8", errors="replace")
    messages = queue.Queue()
    def reader():
        with process.stdout:
            for line in process.stdout:
                messages.put(line.rstrip())
        messages.put(None)
    pump = threading.Thread(target=reader, daemon=True)
    pump.start()
    error, last = None, ""
    try:
        while True:
            if cancel and cancel.is_set():
                raise Cancelled("Run cancelled.")
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("The search reached its time limit.")
            try:
                line = messages.get(timeout=.05)
            except queue.Empty:
                if watchdog:
                    watchdog.check()
                continue
            if line is None:
                break
            if line.startswith("LV_EVENT "):
                body = json.loads(line[len("LV_EVENT "):])
                if "error" in body:
                    if body.get("geometryError"):
                        error = GeometryError(body["error"], phase=body.get("phase"), counts=body.get("counts"),
                                              normalized_time=body.get("normalizedTime"), frame=body.get("frame"),
                                              frame_count=body.get("frameCount"), supplemental=body.get("supplemental", False))
                    else:
                        error = (DeviceError if body.get("deviceError") else RuntimeError)(body["error"])
                else:
                    if watchdog:
                        watchdog.observe(body)
                    event(body)
            elif line.startswith("{") and module.startswith("desktop."):
                try:
                    body = json.loads(line)
                    event(body)
                except ValueError:
                    last = line
            elif line:
                last = line[-1000:]
            if watchdog and not error:
                watchdog.check()
        # A worker can close stdout before releasing native resources. Keep
        # cancellation and the global search deadline live during that interval.
        while process.poll() is None:
            if cancel and cancel.wait(.05):
                raise Cancelled("Run cancelled.")
            if cancel is None:
                time.sleep(.05)
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("The search reached its time limit.")
            if watchdog:
                watchdog.check()
        if process.returncode != 0:
            raise error or RuntimeError(last or f"{module} stopped unexpectedly.")
    finally:
        if process.poll() is None:
            kill_owned(process)
        pump.join(timeout=3)


def cpu_model_name():
    if os.name == "nt":
        import winreg
        key = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as processor:
                name, _ = winreg.QueryValueEx(processor, "ProcessorNameString")
            return name.strip() if isinstance(name, str) else None
        except OSError:
            return None
    if sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
                key, _, name = line.partition(":")
                if key.strip() == "model name" and name.strip():
                    return name.strip()
        except OSError:
            pass
    return None


def hardware(directory):
    logical = psutil.cpu_count(logical=True) or 1
    physical = psutil.cpu_count(logical=False) or logical
    result = dict(physicalCores=physical, logicalProcessors=logical, cpuName=cpu_model_name(), gpuAvailable=False, gpuName=None,
                  gpuReason="CUDA probe returned no result.")
    try:
        execute("backend.worker", ["probe"], directory, result.update,
                deadline=time.monotonic()+45, threads=1)
    except Exception as exc:
        result["gpuReason"] = "CUDA probe timed out." if isinstance(exc, TimeoutError) else str(exc)
    result["gpuSummaryName"] = result["gpuName"] or ""
    return result
