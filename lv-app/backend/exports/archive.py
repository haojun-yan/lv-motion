"""Stream and verify the sampled nodal motion NPZ archive."""
import math
import shutil
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from ..motion import FRAME_BATCH
from ..inputs import LABELS, load_pair


def write_phase_archive(path, directory, request, check_active):
    """Stream only the registered poses at the input phases, in input order."""
    pairs = request["pairs"]
    ref_index = next(i for i, pair in enumerate(pairs) if pair["phase"] == request["reference"])
    reference = load_pair(ref_index, directory)
    metadata = dict(phase_ids=np.array([pair["phase"] for pair in pairs], dtype=np.int64),
                    input_phase_times=np.array([pair["t"] for pair in pairs], dtype=np.float64),
                    reference_phase=np.array(request["reference"], dtype=np.int64),
                    unit=np.array(request["unit"]), data_source=np.array("Deformetrica"))
    shapes = {}
    for side, (points, faces) in reference.items():
        metadata[f"{side}_reference"] = points
        metadata[f"{side}_faces"] = faces
        shapes[f"{side}_positions"] = (len(pairs), *points.shape)
    with ZipFile(path, "w", compression=ZIP_DEFLATED, compresslevel=4) as archive:
        for name, values in metadata.items():
            check_active()
            with archive.open(f"{name}.npy", "w", force_zip64=True) as stream:
                np.save(stream, values, allow_pickle=False)
        for side in LABELS:
            name = f"{side}_positions"
            points = reference[side][0]
            with archive.open(f"{name}.npy", "w", force_zip64=True) as stream:
                np.lib.format.write_array_header_2_0(stream, {"descr": "<f8", "fortran_order": False, "shape": shapes[name]})
                for index in range(len(pairs)):
                    check_active()
                    pose = (points if index == ref_index else
                            np.load(directory / f"registered_{index}_{side}.npy", allow_pickle=False))
                    if pose.shape != points.shape or not np.isfinite(pose).all():
                        raise ValueError(f"Invalid registered pose for phase {pairs[index]['phase']}, {side}.")
                    stream.write(pose.astype("<f8", copy=False).tobytes())
    verify_archive(path, metadata, shapes, check_active)


def write_motion_archive(path, motion, check_active):
    n = motion.samples
    if not motion.surfaces or n < 2:
        raise ValueError("Prepare the periodic motion before saving the archive.")
    raw_size = n * 8 * (1 + sum(model.reference.size for model in motion.surfaces.values()))
    if raw_size > shutil.disk_usage(path.parent).free:
        raise ValueError("Insufficient free space for the requested motion samples. Reduce Samples per Cycle.")

    metadata = {
        "input_phase_times": motion.times,
        "unit": np.array(motion.unit),
        "reference_phase": np.array(motion.reference_phase, dtype=np.int64),
        "interpolation_method": np.array(motion.method),
        "data_source": np.array("Deformetrica"),
    }
    shapes = {"frame_times": (n,)}
    for side, model in motion.surfaces.items():
        metadata[f"{side}_reference"] = model.reference
        metadata[f"{side}_faces"] = model.faces
        shapes[f"{side}_positions"] = (n, *model.reference.shape)

    def batches():
        for start in range(0, n, FRAME_BATCH):
            check_active()
            yield np.arange(start, min(start + FRAME_BATCH, n), dtype=np.float64) / n

    with ZipFile(path, "w", compression=ZIP_DEFLATED, compresslevel=4) as archive:
        for name, values in metadata.items():
            check_active()
            with archive.open(f"{name}.npy", "w", force_zip64=True) as stream:
                np.save(stream, values, allow_pickle=False)
        for name, shape in shapes.items():
            with archive.open(f"{name}.npy", "w", force_zip64=True) as stream:
                np.lib.format.write_array_header_2_0(stream, {"descr": "<f8", "fortran_order": False, "shape": shape})
                for times in batches():
                    values = times
                    if name != "frame_times":
                        model = motion.surfaces[name.split("_")[0]]
                        values = model.evaluate(times)
                    stream.write(values.astype("<f8", copy=False).tobytes())

    verify_archive(path, metadata, shapes, check_active)


def verify_archive(path, metadata, shapes, check_active):
    # Reading each entry through EOF verifies its CRC without loading large arrays.
    with ZipFile(path) as archive:
        if set(archive.namelist()) != {f"{key}.npy" for key in (*metadata, *shapes)}:
            raise ValueError("The saved archive has missing or unexpected arrays.")
        for name in archive.namelist():
            with archive.open(name) as stream:
                key = name.removesuffix(".npy")
                if key in shapes:
                    version = np.lib.format.read_magic(stream)
                    shape, fortran, dtype = np.lib.format.read_array_header_2_0(stream)
                    if version != (2, 0) or shape != shapes[key] or fortran or dtype != np.dtype("<f8"):
                        raise ValueError(f"Could not verify the saved {key} array.")
                    remaining = math.prod(shape) * 8
                    while chunk := stream.read(1024 * 1024):
                        check_active()
                        remaining -= len(chunk)
                    if remaining:
                        raise ValueError(f"Could not verify the saved {key} array length.")
                elif not np.array_equal(np.load(stream, allow_pickle=False), metadata[key]):
                    raise ValueError(f"Could not verify the saved {key} array.")
    check_active()
