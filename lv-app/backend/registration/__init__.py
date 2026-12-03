"""Fit joint Deformetrica registrations and measure target-phase distances."""
import json
from pathlib import Path

import numpy as np

from ..inputs import LABELS, load_pair
from ..contact_log import record
from ..presentation import format_continuous
from .geometry import GeometryChecks, GeometryError, counts_description, distance_stats, sobol_surface, triangle_distances


def probe():
    import torch
    if not torch.cuda.is_available():
        return {"gpuAvailable": False, "gpuName": None, "gpuReason": "CUDA is unavailable in PyTorch."}
    return {"gpuAvailable": True, "gpuName": torch.cuda.get_device_name(), "gpuReason": ""}


def check_kernels(device, threads):
    """Run the same forward and adjoint operators used by fitting, before starting the search clock."""
    import torch
    from .native import _native_imports
    _, _, GpuMode, _, kernels = _native_imports()
    torch.set_num_threads(threads)
    if device == "gpu" and not torch.cuda.is_available():
        raise RuntimeError("The selected CUDA device is no longer available.")
    mode = GpuMode.KERNEL if device == "gpu" else GpuMode.NONE
    kernel = kernels.factory("keops", gpu_mode=mode, kernel_width=.8)
    x = torch.tensor([[0., .1, .2], [.3, .2, .5]], requires_grad=True)
    p = torch.tensor([[.1, .2, .3], [-.4, .1, .2]], requires_grad=True)
    a = torch.tensor([[.8], [.6]], requires_grad=True)
    varifold = kernel.convolve((x, p), (x, p), a, mode="varifold")
    velocity = kernel.convolve(x, x, p)
    force = kernel.convolve_gradient(p, x)
    gradients = torch.autograd.grad(varifold.sum() + velocity.square().sum() + force.square().sum(), (x, p, a))
    if not all(torch.isfinite(value).all().item() for value in (varifold, velocity, force, *gradients)):
        raise RuntimeError(f"KeOps reported a nonfinite kernel value or gradient on {device.upper()}.")


def _targets(request):
    return [(i, pair) for i, pair in enumerate(request["pairs"]) if pair["phase"] != request["reference"]]


def _reference(request, run):
    index = next(i for i, pair in enumerate(request["pairs"]) if pair["phase"] == request["reference"])
    return load_pair(index, run)


def check_reference_geometry(request, run=Path(".")):
    reference = _reference(request, run)
    phase = request["reference"]
    return dict(phase=phase, **GeometryChecks(reference).require(reference, phase))


def select_search_phases(request, run=Path(".")):
    targets = _targets(request)
    if len(targets) <= 3:
        return [index for index, _ in targets]
    reference = _reference(request, run)
    sample_power = 10
    samples = {side: sobol_surface(*reference[side], sample_power) for side in LABELS}
    scores = []
    for index, pair in targets:
        target = load_pair(index, run)
        distances = []
        for side in LABELS:
            forward = triangle_distances(samples[side], *target[side])
            reverse = triangle_distances(sobol_surface(*target[side], sample_power), *reference[side])
            distances.append((forward.mean() + reverse.mean()) / 2)
        scores.append((-max(distances), pair["phase"], index))
    return [index for _, _, index in sorted(scores)[:3]]


def _distance_rows(meshes, target, pair, unit, power, progress):
    rows = []
    for side in LABELS:
        for direction, a, b in (("registered_to_target", meshes[side], target[side]),
                                ("target_to_registered", target[side], meshes[side])):
            distances = triangle_distances(sobol_surface(*a, power), *b)
            rows.append(dict(phase=pair["phase"], t=pair["t"], surface=side, direction=direction,
                             unit=unit, n_samples=2**power, **distance_stats(distances)))
            progress(len(rows))
    return rows


def _score(rows):
    return max(float(np.mean([row["asd"] for row in rows if row["surface"] == side])) for side in LABELS)


def _registered_pose(moved, samples, ref, checker, phase, options, log, advance=None):
    """Validate the written terminal pair and, when enabled, its frozen native trajectory."""
    faces = {side: ref[side][1] for side in LABELS}
    reference = {side: ref[side][0] for side in LABELS}

    def meshes(poses):
        return {side: (poses[side], faces[side]) for side in LABELS}

    failure = None
    try:
        raw_counts = checker.require(meshes(moved), phase)
    except GeometryError as error:
        failure = error
        raw_counts = error.counts or {}
        log(f"Registered meshes: {counts_description(raw_counts, articles=False) or str(error).rstrip('.')}.",
            "Warning", geometryFailure=True)
        if not (raw_counts.get("self_intersections") or raw_counts.get("inter_surface_intersections")):
            raise
    if not (options["tightInclusion"] or options["ipc"]):
        if failure:
            raise failure
        return moved, raw_counts

    from .continuation import ContinuationFailure, replay
    try:
        corrected, repaired = replay(reference, faces, moved, samples, checker, options["ipc"], log,
                                     advance or (lambda: None))
    except (ValueError, RuntimeError, ImportError, KeyError, AttributeError, ArithmeticError) as error:
        if not options["ipc"]:
            log(f"Tight-Inclusion could not verify the registration trajectory: {error}.", "Warning")
            if failure:
                raise failure from error
            return moved, raw_counts

        if isinstance(error, ContinuationFailure):
            if error.bounded:
                log("IPC repair failed: no valid local correction within the reference-edge displacement bounds.")
            reason = f"Registration stopped at the last valid normalized time t = {format_continuous(error.time)}: {error}."
        else:
            reason = f"Registration trajectory verification failed: {str(error).rstrip('.')}."
        log(reason, "Warning", geometryFailure=True)
        if failure:
            if isinstance(error, ContinuationFailure) and error.bounded:
                # A stalled continuation has no corrected terminal pose. These
                # are the measured counts on the rejected native terminal pair.
                log("After the IPC repair attempt, the uncorrected terminal meshes still contained "
                    + counts_description(raw_counts, articles=False) + "; geometric validation failed.", "Warning")
            raise failure from error
        rejected_counts = error.rejected_counts if isinstance(error, ContinuationFailure) else None
        raise GeometryError(reason, phase=phase, counts=rejected_counts) from error

    if repaired:
        counts = checker.require(meshes(corrected), phase)
        log("Registered meshes passed all geometry checks after IPC repair.", interval=dict(lastValidTime=1.0))
        return corrected, counts
    if failure:
        raise failure
    return moved, raw_counts


def fit(request, values, final, notify, *, run=Path("."), output=Path(".")):
    import torch
    from . import native
    from ..runs.config import intersection_settings
    torch.set_num_threads(int(request["compute"]["cpuThreads"]))
    device = "cpu" if request["compute"]["device"] == "cpu" else "cuda"
    ref = _reference(request, run)
    joint = np.concatenate([ref[side][0] for side in LABELS])
    center = (joint.max(0) + joint.min(0)) / 2
    scale = np.ptp(joint, axis=0).max()
    rows, diagnostics = [], []
    geometry_rows = [json.loads((run / "reference_geometry.json").read_text(encoding="utf-8"))] if final else []
    checker = GeometryChecks(ref)
    intersection = intersection_settings(request)
    targets = _targets(request)
    if not final:
        indices = json.loads((run / "search_phases.json").read_text(encoding="utf-8"))
        targets = [(index, request["pairs"][index]) for index in indices]
    for completed, (index, pair) in enumerate(targets):
        phase = pair["phase"]
        target = load_pair(index, run)
        data = {"reference": ref, phase: target}
        def report(stage, detail, *, index=0, **snapshot):
            notify(completed=completed, total=len(targets), unit="phases", detail=detail, progressStage=stage,
                   progressIndex=index, solver={"phase": phase, **snapshot})

        report("preparation", f"Fitting phase {phase}")
        def iteration(detail, **snapshot):
            report("optimization", detail, **snapshot)
        def validate_terminal(moved, integration_samples):
            report("geometry", f"Checking registered geometry at phase {phase}")
            index = 0
            def advance():
                nonlocal index
                index += 1
                report("geometry", f"Processing contact geometry at phase {phase}", index=index)
            def log(text, level="Info", **extra):
                record(notify, output, text, level, phase=phase, **extra)
            accepted, counts = _registered_pose(moved, integration_samples, ref, checker, phase, intersection, log, advance)
            geometry_rows.append(dict(phase=phase, **counts))
            return accepted
        moved, state = native.fit_phase(data, center, scale, phase, values, device=device,
                                        on_iteration=iteration, on_terminal=validate_terminal)
        meshes = {side: (moved[side], ref[side][1]) for side in LABELS}
        if not final:
            report("metrics", f"Measuring phase {phase}")
            rows.extend(_distance_rows(meshes, target, pair, request["unit"], 14, lambda n:
                                       report("metrics", f"Measured {n}/4 directions at phase {phase}", index=n)))
        else:
            for side in LABELS:
                np.save(output / f"registered_{index}_{side}.npy", moved[side], allow_pickle=False)
        diagnostics.append(state)
        notify(completed=completed+1, total=len(targets), unit="phases", detail=f"Completed phase {phase}",
               solver={"phase": phase})
    (output / ("final.json" if final else "trial.json")).write_text(
        json.dumps(dict(score=None if final else _score(rows), rows=rows, diagnostics=diagnostics,
                        geometryChecks=geometry_rows), allow_nan=False), encoding="utf-8")


def measure(request, notify, *, run=Path("."), output=Path(".")):
    """Measure only the accepted candidate, on every original target surface."""
    ref = _reference(request, run)
    targets = _targets(request)
    rows = []
    for completed, (index, pair) in enumerate(targets):
        meshes = {side: (np.load(output / f"registered_{index}_{side}.npy", allow_pickle=False), ref[side][1]) for side in LABELS}
        def progress(n):
            notify(completed=completed+(n == 4), total=len(targets), unit="phases", progressStage="metrics",
                   progressIndex=n, solver={"phase": pair["phase"]},
                   detail=f"Phase {pair['phase']}: measured {n}/4 directions")
        rows.extend(_distance_rows(meshes, load_pair(index, run), pair, request["unit"], 16, progress))
    path = output / "final.json"
    result = json.loads(path.read_text(encoding="utf-8"))
    result.update(rows=rows, score=_score(rows))
    path.write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
