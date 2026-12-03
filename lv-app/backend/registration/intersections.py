"""Closed triangle intersections excluding only the shared vertex or edge of adjacent faces."""
import numpy as np


def _dot(a, b):
    return np.einsum("...i,...i->...", a, b)


def _bounds_pairs(triangles, order, tolerance):
    # A balanced linear BVH uses a spatial ordering computed on the reference pose.
    # Refit every box to the current coordinates; even large deformations stay covered.
    n = len(order)
    size = 1 << (n - 1).bit_length()
    lo = np.full((2 * size, 3), np.inf)
    hi = np.full((2 * size, 3), -np.inf)
    lo[size:size+n] = triangles.min(axis=1)[order] - tolerance
    hi[size:size+n] = triangles.max(axis=1)[order] + tolerance
    level = size
    while level > 1:
        nodes = slice(level // 2, level)
        lo[nodes] = np.minimum(lo[level:2*level:2], lo[level+1:2*level:2])
        hi[nodes] = np.maximum(hi[level:2*level:2], hi[level+1:2*level:2])
        level //= 2
    # Splitting wide frontiers bounds temporary memory even on a very dense
    # invalid mesh. Processing all colliding pairs can still take quadratic time.
    root = np.array([1], dtype=np.intp)
    pending = [(1, root, root)]
    while pending:
        level, left, right = pending.pop()
        if level == size:
            distinct = left != right
            yield order[left[distinct]-size], order[right[distinct]-size]
            continue
        a, b = 2 * left, 2 * right
        distinct = a != b
        left = np.concatenate((a, a, a[distinct]+1, a+1))
        right = np.concatenate((b, b+1, b[distinct], b+1))
        keep = np.ones(len(left), dtype=bool)
        for k in range(3):
            keep &= (lo[left, k] <= hi[right, k]) & (lo[right, k] <= hi[left, k])
        left, right = left[keep], right[keep]
        for start in range(0, len(left), 16384):
            pending.append((level * 2, left[start:start+16384], right[start:start+16384]))


def spatial_order(triangles):
    centers = triangles.mean(axis=1)
    extents = np.ptp(centers, axis=0)
    scaled = (centers - centers.min(axis=0)) / np.where(extents > 0, extents, 1.)
    grid = np.clip(scaled * 1023, 0, 1023).astype(np.uint32)
    code = np.zeros(len(triangles), dtype=np.uint32)
    for bit in range(10):
        for dimension in range(3):
            code |= ((grid[:, dimension] >> bit) & 1) << (3*bit + dimension)
    return np.argsort(code, kind="stable")


def _overlap(a, b, tol):
    """Separating-axis test for a triangle versus a segment or another triangle."""
    # Work about a common local origin to keep all projection errors local.
    b = b - a[:, :1]
    a = a - a[:, :1]
    ae = np.roll(a, -1, axis=1) - a
    be = np.roll(b, -1, axis=1) - b
    an = np.cross(ae[:, 0], ae[:, 1])
    axes = [an]
    if b.shape[1] == 3:
        bn = np.cross(be[:, 0], be[:, 1])
        axes.append(bn)
    else:
        be = be[:, :1]
    for i in range(3):
        for j in range(be.shape[1]):
            axes.append(np.cross(ae[:, i], be[:, j]))
    # For coplanar primitives the edge-cross-edge axes can all point out of plane.
    # In-plane edge normals supply the missing separating directions in that case.
    for i in range(3):
        axes.append(np.cross(an, ae[:, i]))
    for j in range(be.shape[1]):
        axes.append(np.cross(an, be[:, j]))
    overlap = np.ones(len(a), dtype=bool)
    for axis in axes:
        pa = np.einsum("nki,ni->nk", a, axis)
        pb = np.einsum("nki,ni->nk", b, axis)
        eps = tol * np.linalg.norm(axis, axis=1)
        overlap &= (pa.max(1) + eps >= pb.min(1)) & (pb.max(1) + eps >= pa.min(1))
    return overlap


def _pair_hits(tri, faces, normal, left, right, tol):
    # Plane-sidedness rejects most close faces, including legal vertex neighbors:
    # if all nonshared vertices lie strictly to one side, contact is confined to
    # the shared simplex. With two shared vertices only coplanar overlap is possible.
    a_ids, b_ids = faces[left], faces[right]
    common = a_ids[:, :, None] == b_ids[:, None, :]
    shared_a = common.any(axis=2)
    shared_b = common.any(axis=1)
    nshared = shared_a.sum(1)
    a, b = tri[left], tri[right]
    a_on_b = _dot(a-b[:, :1], normal[right, None])
    b_on_a = _dot(b-a[:, :1], normal[left, None])
    def same_side(distance, shared):
        return np.all((distance > tol) | shared, axis=1) | np.all((distance < -tol) | shared, axis=1)
    keep = ~(same_side(a_on_b, shared_a) | same_side(b_on_a, shared_b))
    hits = nshared == 3
    independent = keep & (nshared == 0)
    if independent.any():
        hits[independent] = _overlap(a[independent], b[independent], tol)
    vertex = keep & (nshared == 1)
    if vertex.any():
        av, bv = a[vertex], b[vertex]
        # An intersection extending beyond the common vertex must reach one
        # of the two opposite edges, including in the coplanar case.
        opposite_a = av[~shared_a[vertex]].reshape(-1, 2, 3)
        opposite_b = bv[~shared_b[vertex]].reshape(-1, 2, 3)
        hits[vertex] = _overlap(av, opposite_b, tol) | _overlap(bv, opposite_a, tol)
    edge = keep & (nshared == 2)
    if edge.any():
        shared = a[edge][shared_a[edge]].reshape(-1, 2, 3)
        v = shared[:, 1] - shared[:, 0]
        other_a = a[edge][~shared_a[edge]] - shared[:, 0]
        other_b = b[edge][~shared_b[edge]] - shared[:, 0]
        hits[edge] = _dot(np.cross(v, other_a), np.cross(v, other_b)) > 0
    return hits


def intersection_counts(triangles, faces, order, first_surface_count, valid, tolerance, intersecting_pairs=None):
    normals = np.cross(triangles[:, 1]-triangles[:, 0], triangles[:, 2]-triangles[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    normals /= np.where(lengths > 0, lengths, 1.)[:, None]
    same_count = cross_count = 0
    for left, right in _bounds_pairs(triangles, order, tolerance):
        # Invalid cells are counted by the area check, outside normal-based predicates.
        keep = valid[left] & valid[right]
        a, b = left[keep], right[keep]
        hits = _pair_hits(triangles, faces, normals, a, b, tolerance)
        if intersecting_pairs is not None:
            for left_face, right_face in zip(a[hits], b[hits]):
                indices = []
                for fid in (left_face, right_face):
                    indices.extend(("endo", int(fid)) if fid < first_surface_count
                                   else ("epi", int(fid - first_surface_count)))
                intersecting_pairs.append(tuple(indices))
        cross = (a < first_surface_count) != (b < first_surface_count)
        cross_count += int(np.count_nonzero(hits & cross))
        same_count += int(np.count_nonzero(hits & ~cross))
    return same_count, cross_count
