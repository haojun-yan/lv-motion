"""One periodic model for video frames and sampled motion archives."""

from itertools import count
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from scipy.interpolate import BSpline, CubicSpline, PchipInterpolator, PPoly

from ..contact_log import record
from ..inputs import LABELS, load_pair
from ..runs.config import intersection_settings
from ..registration.geometry import GeometryChecks, GeometryError, triangle_areas

SURFACES = {"endo": "Endocardium", "epi": "Epicardium"}
FRAME_BATCH = 8


class PeriodicSurface:
    def __init__(self, method, times, poses, faces, reference_index, surface="endo"):
        self.label = SURFACES[surface]
        self.faces = faces.astype(np.int64)
        self.reference = poses[reference_index].copy()
        self.times = np.asarray(times)
        order = np.argsort(times)
        knots = self.times[order]
        self.origin = knots[0]
        self.corrections = []
        self.poses = poses
        self.method = method
        if np.any(self.faces < 0) or np.any(self.faces >= len(self.reference)):
            raise ValueError(f"{self.label} connectivity contains an invalid node index.")
        for i, pose in enumerate(poses):
            if not np.isfinite(pose).all():
                message = f"{self.label} has nonfinite coordinates at normalized cycle time {times[i]}."
                if i == reference_index:
                    raise ValueError(message)
                raise GeometryError(message, normalized_time=float(times[i]))
        self.reference_areas = triangle_areas(self.reference, self.faces)
        if np.any(~np.isfinite(self.reference_areas) | (self.reference_areas <= 0)):
            raise ValueError(f"{self.label} at reference phase {times[reference_index]:.6%} has a degenerate triangle.")
        displacement = poses[order] - self.reference
        breaks = np.r_[knots, self.origin + 1]
        if method == "periodic_pchip":
            # Neighboring cycles determine the common slope at the periodic seam.
            repeated = PchipInterpolator(np.r_[knots - 1, knots, knots + 1, self.origin + 2],
                                         np.concatenate((displacement, displacement, displacement, displacement[:1])),
                                         axis=0)
            n = len(knots)
            self.curve = PPoly(repeated.c[:, n:2*n].copy(), breaks, extrapolate=False)
        else:
            self.curve = CubicSpline(breaks, np.concatenate((displacement, displacement[:1])),
                                     axis=0, bc_type="periodic")

    def evaluate(self, times, nu=0):
        phase = np.mod(times, 1.)
        wrapped = np.where(phase < self.origin, phase + 1., phase)
        result = self.curve(wrapped, nu=nu)
        if nu == 0:
            result += self.reference
        if self.corrections:
            flat = result.reshape(-1, len(self.reference), 3)
            times = wrapped.reshape(-1)
            for ids, spline in self.corrections:
                inside = np.flatnonzero((times >= spline.t[3]) & (times <= spline.t[-4]))
                if ids.size and inside.size:
                    flat[np.ix_(inside, ids)] += spline(times[inside], nu=nu)
        return result

    def validate_curve(self, *, check_internal=False):
        reproduced = self.evaluate(self.times)
        matches = np.isclose(reproduced, self.poses, rtol=1e-10, atol=1e-10).all(axis=(1, 2))
        if not matches.all():
            phase = float(self.times[np.flatnonzero(~matches)[0]])
            raise GeometryError(f"{self.label}: interpolation does not reproduce the input phases "
                                f"(first mismatch at normalized cycle time {phase}).", normalized_time=phase)
        derivatives = (0, 1) if self.method == "periodic_pchip" else (0, 1, 2)
        for derivative in derivatives:
            start = self.curve(self.origin, nu=derivative)
            end = self.curve(self.origin + 1, nu=derivative)
            if not (np.isfinite(start).all() and np.isfinite(end).all()
                    and np.allclose(start, end, rtol=1e-8, atol=1e-8)):
                raise GeometryError(f"{self.label}: the periodic curve does not close for derivative order "
                                    f"{derivative}.", normalized_time=float(self.origin))
        if check_internal:
            # Compare both one-sided limits at the added/retained cubic joins.
            # Scale derivatives by the adjacent interval to compare in mesh units.
            scale = max(np.ptp(self.reference, axis=0).max(), self.reference_areas.max()**.5)
            for i, t in enumerate(self.curve.x[1:-1], 1):
                dt = t - self.curve.x[i - 1]
                width = min(dt, self.curve.x[i + 1] - t)
                a, b, c, d = self.curve.c[:, i - 1]
                values = (((a*dt + b)*dt + c)*dt + d, (3*a*dt + 2*b)*dt + c, 6*a*dt + 2*b)
                for order in derivatives:
                    right = self.curve(t, nu=order)
                    if not np.allclose(values[order] * width**order, right * width**order,
                                       rtol=1e-8, atol=1e-9 * scale):
                        raise GeometryError(f"{self.label}: discontinuous cubic derivative {order} at {t:.8f}.",
                                            normalized_time=float(t % 1.))


def reconstruct(request, notify, trial_poses=None, *, run=Path("."), output=Path(".")):
    pairs = request["pairs"]
    times = np.array([pair["t"] for pair in pairs])
    index = next(i for i, pair in enumerate(pairs) if pair["phase"] == request["reference"])
    ref = load_pair(index, run)
    archive = dict(times=times, input_phase_times=times, unit=np.array(request["unit"]),
                   reference_phase=request["reference"], method=np.array(request["interpolation"]["method"]))
    models = {}
    for side in LABELS:
        points, faces = ref[side]
        if trial_poses is None:
            poses = np.stack([points if i == index else np.load(output / f"registered_{i}_{side}.npy", allow_pickle=False)
                              for i in range(len(pairs))])
        else:
            poses = np.stack([trial_poses[i][side] for i in range(len(pairs))])
        model = PeriodicSurface(request["interpolation"]["method"], times, poses, faces, index, side)
        model.validate_curve()
        models[side] = model
    # Candidate acceptance is evaluated on the same grid written to the NPZ.
    samples = request["interpolation"]["samplesPerCycle"]
    checker = GeometryChecks(ref)
    faces = {side: ref[side][1] for side in LABELS}
    settings = intersection_settings(request)
    advances = count(1)

    def report(kind, completed, **location):
        notify(completed=completed, total=samples, unit="frames", motionStep=dict(kind=kind, **location),
               progressStage="geometry", progressIndex=next(advances))

    def scan_numerical(start, kind):
        report(kind, start)
        for offset in range(start, samples, FRAME_BATCH):
            end = min(offset + FRAME_BATCH, samples)
            batch = np.arange(offset, end, dtype=float)/samples
            positions = {side: model.evaluate(batch) for side, model in models.items()}
            for i, t in enumerate(batch):
                pose = {side: positions[side][i] for side in LABELS}
                meshes = {side: (pose[side], faces[side]) for side in LABELS}
                frame = offset + i + 1
                try:
                    checker.require(meshes, f"{t:.8%} (interpolated numerical frame {frame}/{samples})",
                                    collect_contacts=settings["ipc"])
                except GeometryError as error:
                    error.normalized_time = float(t)
                    error.frame, error.frame_count = frame, samples
                    return error
            report(kind, end)
        return None

    record(notify, output, "Checking geometry at numerical motion frames.")
    corrections = 0
    start = 0
    while True:
        error = scan_numerical(start, "checking")
        if error is None:
            break
        if not error.counts:
            raise error
        from .contact import try_repair

        repair_range = None

        def advance(*, frames=None):
            nonlocal repair_range
            if frames is not None:
                repair_range = frames
            if repair_range is None:
                report("locating", error.frame - 1, frame=error.frame)
            else:
                first, last = repair_range
                report("repairing", error.frame - 1, firstFrame=first, lastFrame=last)

        if not try_repair(models, checker, faces, error, settings, notify, output, advance):
            raise error
        corrections += 1
        start = error.frame  # try_repair has already rechecked this frame on the updated curve

    if corrections:
        error = scan_numerical(0, "rechecking")
        if error is not None:
            raise error
        record(notify, output, f"All {samples} numerical motion frames passed geometry checks after IPC repair.")
    if trial_poses is None:
        for side, model in models.items():
            archive.update({f"{side}_reference": model.reference, f"{side}_faces": faces[side],
                            f"{side}_coefficients": model.curve.c, "breaks": model.curve.x})
            for i, (ids, spline) in enumerate(model.corrections):
                prefix = f"{side}_correction_{i}_"
                archive.update({prefix + "ids": ids, prefix + "knots": spline.t, prefix + "controls": spline.c})
        archive["correction_count"] = len(models["endo"].corrections)
        np.savez(output / "curves.npz", **archive)


def load_motion(directory, samples):
    return _load_motion_file(directory / "curves.npz", samples)


def _load_motion_file(path, samples):
    with np.load(path, allow_pickle=False) as saved:
        times = saved["times"]
        motion = SimpleNamespace(samples=samples, times=times, reference_phase=int(saved["reference_phase"]),
                                 method=str(saved["method"]), unit=str(saved["unit"]), surfaces={})
        for side in LABELS:
            model = PeriodicSurface.__new__(PeriodicSurface)
            model.label = SURFACES[side]
            model.reference, model.faces = saved[f"{side}_reference"], saved[f"{side}_faces"]
            model.origin = float(saved["breaks"][0])
            model.curve = PPoly(saved[f"{side}_coefficients"], saved["breaks"], extrapolate=False)
            model.corrections = []
            for i in range(int(saved.get("correction_count", 0))):
                prefix = f"{side}_correction_{i}_"
                spline = BSpline(saved[prefix + "knots"], saved[prefix + "controls"], 3, extrapolate=False)
                model.corrections.append((saved[prefix + "ids"], spline))
            motion.surfaces[side] = model
        return motion
