"""Run configuration and export file names shared by the scientific workers."""
import math

from ..presentation import format_continuous

DEFAULTS = dict(sigma_v_over_L=.08, sigma_w_over_sigma_v=.50, iterations=180, number_of_time_points=11)
NAMES = tuple(DEFAULTS)
COMPLETION_EVENTS = {"completed": ("Run completed.", "Info"),
                     "partial": ("Run completed with export errors.", "Warning")}
from ..exports.names import CSV, LOG, NPZ, PHASE_NPZ, STEMS

RANGES = dict(sigma_v_over_L=(.05, .15), sigma_w_over_sigma_v=(.3, .9),
              iterations=(100, 500), number_of_time_points=(10, 50))


def integer(value, minimum):
    return type(value) is int and value >= minimum


def positive(value):
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def named_parameters(values):
    if isinstance(values, list) and len(values) == 5:
        # Legacy requests place the obsolete face limit immediately before the time-point count.
        return dict(zip(NAMES, (values[0], values[1], values[2], values[4])))
    if not isinstance(values, dict) or values.keys() != DEFAULTS.keys():
        raise ValueError("Provide the four named LDDMM parameters.")
    return {name: values[name] for name in NAMES}


def parameter(name, value):
    return positive(value) if name in NAMES[:2] else integer(value, 2 if name == "number_of_time_points" else 1)


def format_parameter(name, value):
    return format_continuous(value) if name in NAMES[:2] else str(value)


def format_parameters(values):
    return ", ".join(f"{name}={format_parameter(name, value)}" for name, value in values.items())


def intersection_settings(req):
    settings = req.get("intersection", {})
    if not isinstance(settings, dict):
        raise ValueError("Intersection Handling settings must be an object.")
    tight = settings.get("tightInclusion", True)
    ipc = settings.get("ipc", True)
    if type(tight) is not bool or type(ipc) is not bool:
        raise ValueError("Tight-Inclusion and IPC must be on or off.")
    return {"tightInclusion": tight or ipc, "ipc": ipc}


def configure(req, hw):
    req["intersection"] = intersection_settings(req)
    parameters = req.setdefault("parameters", {})
    manual = parameters["manual"] = named_parameters(parameters.get("manual", DEFAULTS))
    search = parameters["search"] = named_parameters(parameters.get("search", {
        name: {"active": False, "lower": lo, "upper": hi} for name, (lo, hi) in RANGES.items()}))
    for name, row in search.items():
        if not isinstance(row, dict) or type(row.get("active")) is not bool:
            raise ValueError(f"Choose Search or Fixed for {name}.")
        if row["active"]:
            if not (parameter(name, row.get("lower")) and parameter(name, row.get("upper")) and row["lower"] < row["upper"]):
                raise ValueError(f"Invalid search range for {name}.")
        elif not parameter(name, manual[name]):
            raise ValueError(f"Invalid fixed value for {name}.")
    if any(r["active"] for r in search.values()):
        sampler = parameters.setdefault("sampler", {"startup": 10, "candidates": 24})
        if not integer(sampler["startup"], 0) or not integer(sampler["candidates"], 1):
            raise ValueError("Invalid TPE startup or candidate count.")
        stop = parameters.setdefault("stop", {"kind": "time", "timeSeconds": 3600})
        if not ((stop["kind"] == "time" and positive(stop["timeSeconds"])) or
                (stop["kind"] == "trials" and integer(stop["trials"], 1))):
            raise ValueError("Specify a positive search duration or trial count.")
    compute = req.setdefault("compute", {})
    device = compute.setdefault("device", "gpu" if hw["gpuAvailable"] else "cpu")
    threads = compute.setdefault("cpuThreads", hw["physicalCores"])
    if device == "gpu":
        if not hw["gpuAvailable"]:
            raise ValueError("GPU unavailable: " + hw["gpuReason"])
        compute["cpuThreads"] = hw["physicalCores"]
    elif device != "cpu" or not integer(threads, 1) or threads > hw["logicalProcessors"]:
        raise ValueError("Choose an available device and valid CPU thread count.")
    interp = req.setdefault("interpolation", {})
    enabled = interp.setdefault("enabled", True)
    if type(enabled) is not bool:
        raise ValueError("Motion Interpolation must be on or off.")
    method = interp.setdefault("method", "periodic_pchip")
    samples = interp.setdefault("samplesPerCycle", 300)
    if enabled and (method not in ("periodic_pchip", "periodic_cubic_spline") or not integer(samples, 2)):
        raise ValueError("Choose a periodic interpolation method and at least two samples per cycle.")
    out = req.setdefault("output", {})
    selected = []
    for mode, setting in out.get("videos", {}).items():
        if not enabled:
            setting["enabled"] = False
        if not setting.get("enabled"):
            continue
        if mode not in STEMS or setting["format"] not in ("mp4", "avi"):
            raise ValueError("Choose a supported surface and video format.")
        selected.append(f"{STEMS[mode]}.{setting['format']}")
    if selected and (not integer(out["fps"], 1) or not positive(out["duration"]) or
                     not 2 <= math.floor(out["fps"] * out["duration"] + .5) <= 10000):
        raise ValueError("Video settings must produce between 2 and 10,000 frames.")
    if out.get("motion"): selected.append(NPZ if enabled else PHASE_NPZ)
    if out.get("quality"): selected.append(CSV)
    if out.get("log"): selected.append(LOG)
    return selected
