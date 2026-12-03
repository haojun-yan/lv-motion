"""Report the installed local scientific and desktop runtimes."""
from importlib.metadata import version
from pathlib import Path
import json
import subprocess
import sys

import ipctk
import numpy
import optuna
import scipy
import torch
import vtk
from PySide6.QtCore import qVersion
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebChannel import QWebChannel
from backend import App
from backend.registration.native import _native_imports


def main():
    root = Path(sys.executable).resolve().parent
    _native_imports()
    start = numpy.array([0., -1., 0.])
    target = numpy.array([0., 1., 0.])
    face = numpy.array([[-1., 0., 1.], [1., 0., 1.], [0., 0., -1.]])
    hit, time = ipctk.TightInclusionCCD().point_triangle_ccd(start, *face, target, *face)
    if not hit or not (0. < time <= 0.5):
        raise RuntimeError("The native Tight-Inclusion probe could not detect a known collision.")
    summary = {name: version(name) for name in ("deformetrica", "ipctk", "torch", "torchvision", "optuna", "numpy", "scipy", "vtk", "PySide6")}
    summary.update(python=sys.version.split()[0], qt=qVersion(), pythonExecutable=str(sys.executable))
    for program in ("ffmpeg", "ffprobe"):
        output = subprocess.check_output([str(root / "Library" / "bin" / (program + ".exe")), "-version"])
        summary[program] = output.decode(errors="replace").splitlines()[0]
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

