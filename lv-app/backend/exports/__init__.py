"""Allocate run directories, publish individual artifacts and update the terminal log."""
import csv
from datetime import datetime
import json
import math
import os
from pathlib import Path
import tempfile

from ..presentation import format_continuous
from .names import CSV, CSV_FIELDS, LOG, NPZ, PHASE_NPZ, STEMS


def new_directory(parent):
    stem = datetime.now().strftime("%Y%m%d_%H%M")
    i = 1
    while True:
        candidate = parent / (stem if i == 1 else f"{stem}_{i:02d}")
        try:
            candidate.mkdir()
            return candidate
        except FileExistsError:
            i += 1


def export_file(job, name):
    from ..runs.processes import execute
    target = job.destination / name
    fd, temporary = tempfile.mkstemp(prefix=".lv-", suffix=target.suffix, dir=job.destination)
    os.close(fd)
    partial = Path(temporary)
    try:
        if name in (NPZ, PHASE_NPZ):
            job.run_worker(["archive", "--output", str(partial)])
        elif name == CSV:
            with partial.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(job.metrics)
        else:
            if not job.request["interpolation"].get("enabled", True):
                raise ValueError("Video export requires motion interpolation.")
            mode = next(mode for mode, stem in STEMS.items() if target.stem == stem)
            settings = {**job.request["output"], "unit": job.request["unit"]}
            spec = dict(motion=str(job.directory / "curves.npz"), output=str(partial), surface=mode,
                        settings=settings, frames=math.floor(settings["duration"]*settings["fps"]+.5))
            spec_path = job.directory / "renderer.json"
            spec_path.write_text(json.dumps(spec, allow_nan=False), encoding="utf-8")
            execute("desktop.render_video", ["--spec", str(spec_path)], job.directory,
                    lambda msg: job.progress(msg.get("completed",0), msg.get("total",spec["frames"]),
                                              "frames", name), cancel=job.cancel)
            job.run_worker(["verify-video", "--output", str(partial)])
        job.check()
        publish(job, partial, name)
    finally:
        partial.unlink(missing_ok=True)

def publish(job, partial, name):
    target = job.destination / name
    # The destination is exclusively allocated at publication. Never overwrite an
    # unowned file dropped into the run folder between creation and retry.
    if os.name == "nt":
        os.rename(partial, target)
    else:
        os.link(partial, target)
        partial.unlink()
    with job.lock:
        if name not in job.saved:
            job.saved.append(name)
        job.failed.pop(name, None)

def write_log(job, terminal):
    from ..runs.config import COMPLETION_EVENTS, format_parameter, format_parameters, intersection_settings
    p = job.request
    lines = ["LV Multi-object LDDMM", f"Status = {terminal}", f"Run ID = {job.id}",
             "", "[Run configuration]",
             f"Reference phase = {p['reference']}", f"Input fingerprint = {job.validation['fingerprint']}",
             f"Device = {p['compute']['device']}", f"CPU threads = {p['compute']['cpuThreads']}",
             "Backend = Deformetrica"]
    intersection = intersection_settings(p)
    lines.extend([f"Tight-Inclusion = {'On' if intersection['tightInclusion'] else 'Off'}",
                  f"IPC = {'On' if intersection['ipc'] else 'Off'}"])
    if p["interpolation"].get("enabled", True):
        lines.extend([f"Interpolation = {p['interpolation']['method']}",
                      f"Samples per cycle = {p['interpolation']['samplesPerCycle']}"])
    else:
        lines.append("Motion interpolation = Off (observed registered phases)")
    search_enabled = any(row["active"] for row in p["parameters"]["search"].values())
    if search_enabled:
        params = p["parameters"]
        stop = params["stop"]
        search_limit = f"{format_continuous(stop['timeSeconds'])} s" if stop["kind"] == "time" else f"{stop['trials']} trials"
        lines.extend([f"TPE startup trials = {params['sampler']['startup']}",
                      f"TPE EI candidates = {params['sampler']['candidates']}",
                      f"Search limit = {search_limit}"])
        for n, row in params["search"].items():
            choice = (f"[{format_parameter(n, row['lower'])}, {format_parameter(n, row['upper'])}]" if row["active"]
                      else f"fixed at {format_parameter(n, params['manual'][n])}")
            lines.append(f"{n} = {choice}")
    else:
        lines.append("Registration parameters = Fixed")
        lines.extend(f"{name} = {format_parameter(name, value)}" for name, value in p["parameters"]["manual"].items())
    if job.results_ready:
        lines.extend(["", "[Applied registration parameters]"])
        lines.extend(f"{name} = {format_parameter(name, value)}" for name, value in job.values.items())
    lines.extend(["", "[Inputs]"])
    for pair in p["pairs"]:
        lines.append(f"Phase {pair['phase']} at normalized cycle time {format_continuous(pair['t'])}: {pair['endo']} / {pair['epi']}")
    sources = p["folder"].get("sources", [p["folder"]])
    lines.extend(f"Input folder = {source.get('label', '')}" for source in sources)
    for file in job.validation["files"]:
        lines.append(f"{file['path']} | SHA-256 {file['sha256']} | "
                     f"{file['nodes']} nodes, {file['triangles']} triangles | SPACE={file['space'] or 'unspecified'}")
    if search_enabled:
        lines.extend(["", "[Ranked TPE candidates]"])
        ranked = job.ranked_candidates()
        if not ranked:
            lines.append("No trial produced a valid search score.")
        for rank, trial in enumerate(ranked, start=1):
            values = format_parameters(trial["parameters"])
            verification = {"accepted": "Accepted", "rejected": "Rejected", "started": "Full-resolution evaluation incomplete"}.get(
                trial.get("verification"), "Not evaluated at full resolution")
            if trial.get("geometryError"):
                verification += f" ({trial['geometryError']})"
            lines.append(f"Rank {rank} | Trial {trial['trial']} | score={format_continuous(trial['score'])} | "
                         f"{values} | {verification}")
        unscored = [trial for trial in job.trials if trial["state"] != "completed"]
        if unscored:
            lines.extend(["", "[Unscored TPE trials]"])
            for trial in unscored:
                values = format_parameters(trial["parameters"])
                line = f"Trial {trial['trial']} | {trial['state']} | {values}"
                if trial.get("error"):
                    line += f" | {trial['error']}"
                lines.append(line)
    lines.extend(["", "[Geometry checks]"])
    reference_path = job.directory / "reference_geometry.json"
    if reference_path.is_file() and not job.results_ready:
        row = json.loads(reference_path.read_text(encoding="utf-8"))
        lines.append(f"Reference mesh at phase {p['reference']} | Passed | " + json.dumps(row))
    if job.geometry_failure:
        lines.extend([job.error, json.dumps(job.geometry_failure)])
    for trial in job.ranked_candidates():
        if trial.get("verification") == "rejected":
            lines.append(f"Trial {trial['trial']} | {trial['geometryError']} | " + json.dumps(trial["geometryFailure"]))
    if job.results_ready:
        for row in job.geometry_checks:
            label = "Reference mesh" if row["phase"] == p["reference"] else "Registered mesh"
            lines.append(f"{label} at phase {row['phase']} | Passed | " + json.dumps(row))
        if p["interpolation"].get("enabled", True):
            lines.append(f"Interpolated motion | Passed | {p['interpolation']['samplesPerCycle']} numerical "
                         "motion frames.")
    lines.extend(["", "[Output settings]"])
    for name, value in p["output"].items():
        if name == "folder":
            value = value.get("label", "") if value else ""
        lines.append(f"{name} = {json.dumps(value, ensure_ascii=False)}")
    lines.extend(["", "[Run events]", *[f"{r['elapsed']:.3f} s [{r['level']}] {r['text']}" for r in job.log]])
    if terminal in COMPLETION_EVENTS:
        message, level = COMPLETION_EVENTS[terminal]
        lines.append(f"{job.elapsed():.3f} s [{level}] {message}")
    contact_position = len(lines)
    stages = {"validate": "Mesh validation", "search": "TPE search", "register": "LDDMM registration",
              "reconstruct": "Motion interpolation", "export": "Export"}
    export_failures = [f"{name}: {msg}" for name, msg in job.failed.items() if name != LOG]
    lines.extend(["", "[Stage durations]", *[f"{stages[stage]} = {elapsed:.3f} s" for stage, elapsed in job.timing.items()],
                  f"Total = {job.elapsed():.3f} s", "", "[Export results]", f"Folder = {job.destination}",
                  "Requested files = " + ", ".join(job.files), "Saved files = " + ", ".join([f for f in job.saved if f != LOG] + [LOG]),
                  "Export failures = " + ("\n".join(export_failures) or "None")])
    target = job.destination / LOG
    fd, tmp = tempfile.mkstemp(prefix=".lv-", suffix=".txt", dir=job.destination)
    partial = Path(tmp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write("\n".join(lines[:contact_position]) + "\n")
            for index, line in enumerate(job.contact_log.details(terminal, job.rejected_contact_attempts)):
                if index == 0:
                    stream.write("\n")
                stream.write(line + "\n")
            stream.write("\n".join(lines[contact_position:]) + "\n")
        if job.log_identity is None or not target.exists():
            publish(job, partial, LOG)
        else:
            stat = target.stat()
            if job.log_identity != (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size):
                raise ValueError("The exported log was externally changed.")
            os.replace(partial, target)
            with job.lock:
                if LOG not in job.saved:
                    job.saved.append(LOG)
                job.failed.pop(LOG, None)
        stat = target.stat()
        job.log_identity = stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size
    finally:
        partial.unlink(missing_ok=True)
