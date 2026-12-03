"""Execute one owned scientific work item inside its frozen run directory."""
import argparse
import json
from pathlib import Path
import sys


def notify(**data):
    print("LV_EVENT " + json.dumps(data, allow_nan=False), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("probe", "check-reference", "check-kernels", "select-phases", "fit", "trial",
                                           "measure", "reconstruct", "archive", "verify-video"))
    parser.add_argument("--values")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--candidate-dir", type=Path)
    parser.add_argument("--run-dir", type=Path, default=Path.cwd())
    args = parser.parse_args()
    if args.action == "probe":
        from .registration import probe
        notify(**probe())
        return
    run = args.run_dir
    output = args.candidate_dir or run
    request = json.loads((run / "request.json").read_text(encoding="utf-8"))
    if args.action == "check-reference":
        from .registration import check_reference_geometry
        row = check_reference_geometry(request, run)
        (run / "reference_geometry.json").write_text(json.dumps(row, allow_nan=False), encoding="utf-8")
    elif args.action == "check-kernels":
        from .registration import check_kernels
        check_kernels(request["compute"]["device"], request["compute"]["cpuThreads"])
    elif args.action == "select-phases":
        from .registration import select_search_phases
        selected = select_search_phases(request, run)
        (run / "search_phases.json").write_text(json.dumps(selected), encoding="utf-8")
    elif args.action in ("fit", "trial"):
        from .registration import fit
        fit(request, json.loads(args.values), args.action == "fit", notify, run=run, output=output)
    elif args.action == "measure":
        from .registration import measure
        measure(request, notify, run=run, output=output)
    elif args.action == "reconstruct":
        from .motion import reconstruct
        reconstruct(request, notify, run=run, output=output)
    elif args.action == "verify-video":
        from .exports.verify import verify_video
        verify_video(args.output, request)
    elif not request["interpolation"].get("enabled", True):
        from .exports.archive import write_phase_archive
        write_phase_archive(args.output, run, request, lambda: None)
    else:
        from .motion import load_motion
        from .exports.archive import write_motion_archive
        motion = load_motion(run, request["interpolation"]["samplesPerCycle"])
        write_motion_archive(args.output, motion, lambda: None)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        import traceback
        traceback.print_exc(file=sys.stderr)
        message = str(error) or type(error).__name__
        words = (type(error).__name__ + ": " + message).lower()
        device_error = any(s in words for s in ("cuda", "cublas", "cudnn", "outofmemoryerror",
                                                 "device-side assert", "kernel device mismatch", "keops"))
        from .registration.geometry import GeometryError
        is_geometry = isinstance(error, GeometryError)
        notify(error=message, deviceError=device_error, geometryError=is_geometry,
               phase=error.phase if is_geometry else None, counts=error.counts if is_geometry else None,
               normalizedTime=error.normalized_time if is_geometry else None,
               frame=error.frame if is_geometry else None, frameCount=error.frame_count if is_geometry else None,
               supplemental=error.supplemental if is_geometry else False)
        sys.exit(1)
