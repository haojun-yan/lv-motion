"""Session-scoped folder selection and validation of paired triangular surface data."""
import hashlib
import json
import math
from pathlib import Path
import re
import uuid

import numpy as np
import vtk
from vtk.util.numpy_support import vtk_to_numpy

LABELS = ("endo", "epi")
RAW = "raw coordinate units"
CTA = re.compile(r"(?:^|[^a-z0-9])cta[_. -]*(\d+)(?=[^a-z0-9]|$)", re.I)
SPACE = re.compile(r"\bSPACE\s*[:=]\s*[\"']?(RAS|LPS)\b", re.I)


def json_mesh(points, faces):
    return {"positions": points.reshape(-1).tolist(), "indices": faces.reshape(-1).tolist()}


def mesh_arrays(pd):
    if pd is None or not pd.GetNumberOfPoints():
        raise ValueError("Cannot read a finite triangular VTK PolyData surface.")
    if pd.GetNumberOfPolys() == 0 or pd.GetNumberOfCells() != pd.GetNumberOfPolys():
        raise ValueError("Only triangular polygon cells are supported.")
    polys = pd.GetPolys()
    offsets = vtk_to_numpy(polys.GetOffsetsArray())
    if not np.all(np.diff(offsets) == 3):
        raise ValueError("Only triangle polygons are supported.")
    faces = vtk_to_numpy(polys.GetConnectivityArray()).astype(np.int64).reshape(-1, 3)
    points = vtk_to_numpy(pd.GetPoints().GetData()).astype(np.float64)
    if not np.isfinite(points).all():
        raise ValueError("Surface coordinates must be finite.")
    if faces.min() < 0 or faces.max() >= len(points):
        raise ValueError("Triangle connectivity contains an out-of-range node index.")
    return points, faces


def read_triangles(path):
    legacy = path.suffix.lower() == ".vtk"
    with path.open("rb") as stream:
        head = stream.readline(4096)
        title = stream.readline(16384) if legacy else b""
        if legacy and not head.lstrip(b"\xef\xbb\xbf").startswith(b"# vtk DataFile Version"):
            raise ValueError("Invalid VTK file header.")
    reader = vtk.vtkPolyDataReader() if legacy else vtk.vtkXMLPolyDataReader()
    reader.SetFileName(str(path))
    errors = []
    reader.AddObserver("ErrorEvent", lambda *_: errors.append(True))
    reader.Update()
    if errors or reader.GetErrorCode():
        raise ValueError("Cannot read a finite triangular VTK PolyData surface.")
    pd = reader.GetOutput()
    points, faces = mesh_arrays(pd)
    return points, faces, pd, title


def read_surface(path):
    points, faces, pd, title = read_triangles(path)
    tri = points[faces]
    cross = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    if np.any(~np.isfinite(cross) | (cross <= 0)):
        raise ValueError("Surface contains a degenerate triangle.")
    if len(np.unique(np.sort(faces, axis=1), axis=0)) != len(faces):
        raise ValueError("Surface contains duplicate triangle cells.")
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    _, inverse, counts = np.unique(np.sort(edges, axis=1), axis=0, return_inverse=True, return_counts=True)
    if counts.max() > 2:
        raise ValueError("Surface contains a non-manifold edge.")
    # At a manifold vertex, incident triangles form a single edge-connected fan.
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    order = np.argsort(inverse, kind="stable")
    first = np.cumsum(counts) - counts
    left, right = order[first[counts == 2]], order[first[counts == 2] + 1]
    n = len(faces)
    starts = 3 * (np.arange(3*n) % n) + np.arange(3*n) // n
    ends = (starts // 3) * 3 + (starts % 3 + 1) % 3
    ascending = edges[:, 0] < edges[:, 1]
    low = np.where(ascending, starts, ends)
    high = np.where(ascending, ends, starts)
    a, b = np.r_[low[left], high[left]], np.r_[low[right], high[right]]
    links = coo_matrix((np.ones(len(a), dtype=np.uint8), (a, b)), shape=(3*n, 3*n))
    fans = connected_components(links, directed=False, return_labels=False)
    if fans != len(np.unique(faces)):
        raise ValueError("Surface contains a non-manifold vertex with disconnected triangle fans.")
    declarations = set(s.upper() for s in SPACE.findall(title.decode("ascii", "ignore")))
    fields = pd.GetFieldData()
    for index in range(fields.GetNumberOfArrays()):
        array = fields.GetAbstractArray(index)
        name = (array.GetName() or "").upper()
        if name == "SPACE":
            for j in range(array.GetNumberOfValues()):
                value = array.GetVariantValue(j).ToString().strip().upper()
                if value in ("RAS", "LPS"):
                    declarations.add(value)
        else:
            declarations.update(s.upper() for s in SPACE.findall(name))
    if len(declarations) > 1:
        raise ValueError("Conflicting SPACE declarations in one file.")
    return points, faces, next(iter(declarations), None)


class Folders:
    def __init__(self):
        self.entries = {}

    def register(self, kind, path):
        if kind not in ("input", "output") or not isinstance(path, (str, Path)):
            raise ValueError("Choose an input or output folder.")
        original = Path(path)
        if not original.is_absolute() or not original.is_dir():
            raise ValueError("Choose an existing absolute folder path.")
        base = original.resolve(strict=True)
        files = sorted((p.name for p in base.iterdir() if p.is_file()
                        and p.resolve().parent == base and p.suffix.lower() in (".vtk", ".vtp")),
                       key=str.casefold) if kind == "input" else []
        token = uuid.uuid4().hex
        self.entries[token] = (kind, base, frozenset(files))
        result = {"token": token, "label": str(base)}
        if kind == "input":
            result["files"] = files
        return result

    def get(self, token, kind):
        entry = self.entries.get(token)
        if not entry or entry[0] != kind:
            raise ValueError(f"Select a valid {kind} folder first.")
        return entry[1:]

    def file(self, token, name):
        base, files = self.get(token, "input")
        if name not in files:
            raise ValueError(f"Import the selected file again: {name}")
        path = (base / name).resolve(strict=True)
        if path.parent != base or not path.is_file():
            raise ValueError(f"File is outside the selected folder: {name}")
        return path

    def freeze(self, request, directory):
        pairs = request["pairs"]
        reference = request["reference"]
        unit = request.get("unit") or RAW
        if unit not in ("mm", RAW):
            raise ValueError("Choose mm or raw coordinate units.")
        if not isinstance(pairs, list) or len(pairs) < 2:
            raise ValueError("At least two paired phases are required.")
        folder = request["folder"]
        sources = ({s["prefix"]: s["token"] for s in folder["sources"]}
                   if "sources" in folder else {"": folder["token"]})
        phases, times, identities, spaces, labels = set(), set(), set(), {}, []
        manifest = []
        digest = hashlib.sha256()
        for index, pair in enumerate(pairs):
            phase, t = pair["phase"], pair["t"]
            if type(phase) is not int or phase in phases:
                raise ValueError("Each phase needs a distinct integer label.")
            if type(t) not in (float, int) or not math.isfinite(t) or not 0 <= t < 1 or t in times:
                raise ValueError("Phase times must be distinct and lie in [0,1).")
            times.add(t)
            phases.add(phase)
            pair_labels = []
            for side in LABELS:
                key = pair[side]
                prefix, sep, name = key.rpartition("/")
                token = sources.get(prefix + sep)
                path = self.file(token, name)
                ident = path.stat()
                identity = (ident.st_dev, ident.st_ino) if ident.st_ino else path
                if identity in identities:
                    raise ValueError(f"File assigned more than once: {path.name}")
                identities.add(identity)
                cta = CTA.search(path.stem)
                pair_labels.append(int(cta[1]) if cta else None)
                stage = directory / ("source" + path.suffix.lower())
                source_digest = hashlib.sha256()
                try:
                    with path.open("rb") as src, stage.open("wb") as dst:
                        while chunk := src.read(1024 * 1024):
                            source_digest.update(chunk)
                            dst.write(chunk)
                    points, faces, space = read_surface(stage)
                except (OSError, ValueError) as error:
                    raise ValueError(f"{path.name}: {error}") from error
                finally:
                    stage.unlink(missing_ok=True)
                entry = dict(phase=phase, t=t, surface=side, path=str(path), sha256=source_digest.hexdigest(),
                             nodes=len(points), triangles=len(faces), space=space)
                manifest.append(entry)
                digest.update(json.dumps(entry, sort_keys=True, ensure_ascii=False).encode())
                if space:
                    spaces.setdefault(space, path.name)
                np.savez(directory / f"input_{index}_{side}.npz", points=points, faces=faces)
            labels.append(pair_labels)
        if type(reference) is not int or reference not in phases:
            raise ValueError("Select one of the paired phases as the reference.")
        if any(value is not None for row in labels for value in row):
            for row, pair in zip(labels, pairs):
                inner, outer = row
                if inner is None or inner != outer or inner > 100:
                    raise ValueError(f"Missing or inconsistent CTA labels at phase {pair['phase']}.")
                if not math.isclose(inner % 100 / 100, pair["t"], abs_tol=1e-12):
                    raise ValueError(f"CTA label and normalized time disagree at phase {pair['phase']}.")
        if len(spaces) > 1:
            raise ValueError("Conflicting coordinate declarations: " + ", ".join(
                f"{name} (SPACE={space})" for space, name in spaces.items()))
        digest.update(json.dumps([reference, unit]).encode())
        return dict(valid=True, unit=unit, space=next(iter(spaces), None), warnings=[],
                    fingerprint=digest.hexdigest(), pairs=pairs, reference=reference, files=manifest)


def load_pair(index, directory=Path(".")):
    import numpy as np
    pair = {}
    for side in LABELS:
        with np.load(directory / f"input_{index}_{side}.npz", allow_pickle=False) as data:
            pair[side] = (data["points"], data["faces"])
    return pair
