"""Area-weighted Sobol sampling and exact nearest-triangle distance evaluation."""
import math

import numpy as np
import vtk
from scipy.stats import qmc
from vtk.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray

from ..inputs import mesh_arrays
from ..presentation import format_continuous
from .intersections import intersection_counts, spatial_order


def polydata(points, faces):
    result = vtk.vtkPolyData()
    vertices = vtk.vtkPoints()
    vertices.SetData(numpy_to_vtk(np.ascontiguousarray(points, dtype=np.float64), deep=True))
    result.SetPoints(vertices)
    cells = vtk.vtkCellArray()
    connectivity = np.column_stack((np.full(len(faces), 3, np.int64), faces)).ravel()
    cells.ImportLegacyFormat(numpy_to_vtkIdTypeArray(connectivity, deep=True))
    result.SetPolys(cells)
    return result


def triangle_areas(points, faces):
    triangles = points[faces]
    return np.linalg.norm(np.cross(triangles[:, 1] - triangles[:, 0],
                                   triangles[:, 2] - triangles[:, 0]), axis=1) / 2


def sobol_surface(points, faces, power, seed=28741):
    """Select triangles by area and sample each using uniform barycentric weights."""
    sequence = qmc.Sobol(3, scramble=True, seed=seed).random_base2(power)
    areas = triangle_areas(points, faces)
    total = areas.sum()
    if not np.isfinite(total) or total <= 0:
        raise ValueError("Surface area must be finite and positive.")
    indices = np.searchsorted(np.cumsum(areas) / total, sequence[:, 0], side="right")
    triangles = points[faces[indices.clip(max=len(faces)-1)]]
    radius, coordinate = np.sqrt(sequence[:, 1]), sequence[:, 2]
    return ((1 - radius[:, None]) * triangles[:, 0]
            + (radius * (1-coordinate))[:, None] * triangles[:, 1]
            + (radius * coordinate)[:, None] * triangles[:, 2])


def triangle_distances(samples, points, faces):
    locator = vtk.vtkStaticCellLocator()
    locator.SetDataSet(polydata(points, faces))
    locator.BuildLocator()
    closest = [0., 0., 0.]
    cell, subcell, squared = vtk.reference(0), vtk.reference(0), vtk.reference(0.)
    result = np.empty(len(samples))
    for i, point in enumerate(samples):
        locator.FindClosestPoint(point, closest, cell, subcell, squared)
        result[i] = math.sqrt(max(0., float(squared)))
    return result


def distance_stats(distances):
    return dict(asd=float(np.mean(distances)), rms=float(np.sqrt(np.mean(distances**2))),
                p95=float(np.quantile(distances, .95)), max_sampled_distance=float(np.max(distances)))


class GeometryError(ValueError):
    """An observed geometric rejection of one registered pose or interpolated frame."""
    def __init__(self, message, *, phase=None, counts=None, normalized_time=None, frame=None, frame_count=None,
                 supplemental=False, intersection_pairs=None):
        super().__init__(message)
        self.phase = phase
        self.counts = counts
        self.normalized_time = normalized_time
        self.frame = frame
        self.frame_count = frame_count
        self.supplemental = supplemental
        self.intersection_pairs = intersection_pairs or []

    def context(self, stage):
        context = {"stage": stage}
        if stage == "interpolation":
            if self.normalized_time is not None:
                context["normalizedTime"] = self.normalized_time
            if self.frame is not None:
                context["frame"] = self.frame
                if self.frame_count is not None:
                    context["frameCount"] = self.frame_count
            elif self.supplemental:
                context["sampleKind"] = "supplemental"
        elif self.phase is not None:
            context["phase"] = self.phase
        if self.counts is not None:
            context["counts"] = self.counts
        return context


def counts_description(counts, *, articles=True):
    between = (" between the endocardial and epicardial surfaces" if articles
               else " between endocardial and epicardial surfaces")
    labels = {
        "self_intersections": ("self-intersecting triangle pair", ""),
        "inter_surface_intersections": ("intersecting triangle pair", between),
        "degenerate_triangles": ("degenerate triangle", ""),
        "unexpected_boundary_edges": ("unexpected boundary edge", ""),
    }
    return ", ".join(f"{counts[key]:,} {noun}{'s' if counts[key] != 1 else ''}{suffix}"
                     for key, (noun, suffix) in labels.items() if counts.get(key))


def geometry_description(context, detail=None):
    stage = context["stage"]
    label = {"reference": "Reference mesh", "registration": "Registered mesh",
             "interpolation": "Interpolated motion"}[stage]
    location = ""
    if "phase" in context:
        location = f" at phase {context['phase']}"
    elif "frame" in context:
        location = f" at numerical motion frame {context['frame']}"
        if "frameCount" in context:
            location += f" of {context['frameCount']}"
    if context.get("sampleKind") == "supplemental":
        location = " for a supplemental sample"
        if "normalizedTime" in context:
            location += f" at t = {format_continuous(context['normalizedTime'])} (normalized cycle time)"
    elif "normalizedTime" in context:
        location += f" (normalized cycle time {format_continuous(context['normalizedTime'])})"
    diagnostic = counts_description(context.get("counts", {})) or (detail or "").rstrip(".")
    return f"{label} validation failed{location}" + (f": {diagnostic}." if diagnostic else ".")


def _boundary_edges(faces):
    edges = np.sort(np.concatenate((faces[:, :2], faces[:, 1:], faces[:, ::2])), axis=1)
    unique, counts = np.unique(edges, axis=0, return_counts=True)
    return {tuple(edge) for edge in unique[counts == 1]}


class GeometryChecks:
    """Count invalid triangle pairs, collapsed faces, and new opening edges on both surfaces."""
    def __init__(self, reference):
        self.reference = reference
        self.areas = {}
        self.boundary = {}
        for side, (points, faces) in reference.items():
            self.areas[side] = triangle_areas(points, faces)
            self.boundary[side] = _boundary_edges(faces)
        self.faces = self._connectivity(reference)
        points = np.concatenate([reference[side][0] for side in ("endo", "epi")])
        self.order = spatial_order(points[self.faces])
        self.tolerance = max(float(np.ptp(points, axis=0).max()), np.finfo(float).tiny) * 1.e-12

    @staticmethod
    def _connectivity(meshes):
        return np.concatenate((meshes["endo"][1], meshes["epi"][1] + len(meshes["endo"][0])))

    def evaluate(self, meshes, *, intersections=True, intersecting_pairs=None):
        area_valid = []
        unchanged = True
        new_edges = 0
        for side in ("endo", "epi"):
            points, faces = meshes[side]
            original_points, original_faces = self.reference[side]
            same = len(points) == len(original_points) and (
                faces is original_faces or np.array_equal(faces, original_faces))
            if not same:
                unchanged = False
                new_edges += len(_boundary_edges(faces) - self.boundary[side])
            area = triangle_areas(points, faces)
            threshold = np.maximum(self.areas[side]*1.e-5, self.tolerance**2) if same else self.tolerance**2
            area_valid.append(np.isfinite(area) & (area > threshold))
        valid = np.concatenate(area_valid)
        if not intersections:
            return dict(self_intersections=0, inter_surface_intersections=0,
                        degenerate_triangles=int(np.count_nonzero(~valid)), unexpected_boundary_edges=new_edges)
        points = np.concatenate([meshes[side][0] for side in ("endo", "epi")])
        faces = self.faces if unchanged else self._connectivity(meshes)
        # Keep malformed triangles out of the BVH's bounding-box reductions.
        triangles = np.nan_to_num(points[faces], copy=False, nan=0., posinf=0., neginf=0.)
        same, cross = intersection_counts(triangles, faces, self.order if unchanged else spatial_order(triangles),
                                          len(meshes["endo"][1]), valid, self.tolerance, intersecting_pairs)
        return dict(self_intersections=same, inter_surface_intersections=cross,
                    degenerate_triangles=int(np.count_nonzero(~valid)), unexpected_boundary_edges=new_edges)

    def require(self, meshes, phase, *, collect_contacts=False):
        pairs = [] if collect_contacts else None
        counts = self.evaluate(meshes, intersecting_pairs=pairs)
        if any(counts.values()):
            detail = ", ".join(f"{name.replace('_', ' ')}={count}" for name, count in counts.items() if count)
            raise GeometryError(f"Geometry check at phase {phase}: {detail}.", phase=phase, counts=counts,
                                intersection_pairs=pairs)
        return counts
