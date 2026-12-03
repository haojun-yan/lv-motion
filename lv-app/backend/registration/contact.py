"""Linear swept contact localization and localized IPC surface correction."""
import numpy as np
from scipy import sparse
from scipy.sparse.linalg import spsolve

SIDES = ("endo", "epi")
NAMES = {"endo": "endocardial", "epi": "epicardial"}
# A correction may move a vertex by half its median incident reference-edge length.
MAX_EDGE_FRACTION = 0.5
MAX_PATCH_RINGS = 3


def _toolkit():
    try:
        import ipctk
    except (ImportError, OSError) as error:
        raise RuntimeError(f"IPC Toolkit could not be loaded: {error}") from error
    return ipctk


def _join(poses):
    points = np.concatenate([poses[side] for side in SIDES]).astype(np.float64, copy=False)
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
        raise ValueError("Contact processing requires finite 3D vertex coordinates.")
    return points


def _geometry(poses, faces):
    points = _join(poses)
    split = len(poses["endo"])
    for side in SIDES:
        cells = np.asarray(faces[side])
        if cells.ndim != 2 or cells.shape[1] != 3 or cells.dtype.kind not in "iu":
            raise ValueError("Contact processing requires triangle connectivity.")
        if cells.size and (cells.min() < 0 or cells.max() >= len(poses[side])):
            raise ValueError("Triangle connectivity is outside its surface vertex array.")
    triangles = np.asfortranarray(np.vstack((faces["endo"], faces["epi"] + split)), dtype=np.int32)
    edges = np.sort(np.vstack((triangles[:, :2], triangles[:, 1:], triangles[:, ::2])), axis=1)
    edges = np.asfortranarray(np.unique(edges, axis=0), dtype=np.int32)
    return points, edges, triangles


def _local_id(index, split):
    return ("endo", int(index)) if index < split else ("epi", int(index - split))


def localize(poses_a, poses_b, faces):
    """All possible VF/EE contacts on a linear chord, sorted by earliest possible time."""
    ipc = _toolkit()
    start, edges, triangles = _geometry(poses_a, faces)
    end = _join(poses_b)
    if any(poses_a[side].shape != poses_b[side].shape for side in SIDES):
        raise ValueError("Integration samples have incompatible vertex arrays.")
    origin = start[0].copy()
    scale = max(np.ptp(start, axis=0).max(), np.ptp(end, axis=0).max(),
                np.abs(end - start).max(), np.finfo(float).tiny)
    start = np.asfortranarray((start - origin) / scale)
    end = np.asfortranarray((end - origin) / scale)
    mesh = ipc.CollisionMesh(start, edges, triangles)
    ccd = ipc.TightInclusionCCD(tolerance=1.e-9, conservative_rescaling=1.0)
    candidates = ipc.Candidates()
    candidates.build(mesh, start, end)
    # Fast parallel negative test before inspecting individual colliding stencils.
    if candidates.is_step_collision_free(mesh, start, end, narrow_phase_ccd=ccd):
        return []
    split = len(poses_a["endo"])
    face_split = len(faces["endo"])
    edge_split = int(np.searchsorted(edges[:, 0], split))
    hits = []
    for kind, stencils in (("vertex-triangle", candidates.fv_candidates), ("edge-edge", candidates.ee_candidates)):
        for candidate in stencils:
            ids = candidate.vertex_ids(edges, triangles)
            found, toi = candidate.ccd(start[ids].ravel(), end[ids].ravel(), narrow_phase_ccd=ccd)
            if not found:
                continue
            vertices = {side: [] for side in SIDES}
            for index in ids:
                side, local = _local_id(index, split)
                vertices[side].append(local)
            if kind == "vertex-triangle":
                vside, v = _local_id(candidate.vertex_id, split)
                fside, f = _local_id(candidate.face_id, face_split)
                description = f"{NAMES[vside]} vertex {v} vs {NAMES[fside]} triangle {f}"
                primitives = [dict(side=vside, kind="vertex", index=v), dict(side=fside, kind="triangle", index=f)]
            else:
                primitives = []
                for edge in sorted([candidate.edge0_id, candidate.edge1_id]):
                    side, local = _local_id(edge, edge_split)
                    endpoints = [_local_id(idx, split)[1] for idx in edges[edge]]
                    primitives.append(dict(side=side, kind="edge", index=local, vertices=endpoints))
                description = " vs ".join(f"{NAMES[p['side']]} edge {p['index']}" for p in primitives)
            hits.append(dict(kind=kind, description=description, timeOfImpact=float(toi),
                             vertices=vertices, primitives=primitives))
    return sorted(hits, key=lambda hit: (hit["timeOfImpact"], hit["description"]))


def _project_ball(points, target, bounds):
    displacement = points - target
    length = np.linalg.norm(displacement, axis=1)
    ratio = np.minimum(1., bounds / np.maximum(length, np.finfo(float).tiny))
    return target + displacement * ratio[:, None]


def _minimize(ipc, mesh, edges, active, start, target, bounds, advance):
    """Projected damped Newton steps on attraction, displacement smoothing and IPC barrier."""
    # Coordinates are in median local reference-edge units. The barrier acts over
    # 2% of an edge. Scale stiffness by dhat^-2 to match squared-distance units.
    dhat = .02
    barrier = ipc.BarrierPotential(dhat, 1. / dhat**2)
    touched = np.isin(edges, active).any(axis=1)
    patch_edges = edges[touched]
    n = len(start)
    rows = np.repeat(np.arange(len(patch_edges)), 2)
    difference = sparse.csr_matrix((np.tile([1., -1.], len(patch_edges)), (rows, patch_edges.ravel())),
                                   shape=(len(patch_edges), n))
    laplacian = difference[:, active].T @ difference[:, active]
    metric = sparse.eye(len(active), format="csr") + .05 * laplacian
    metric_3d = sparse.kron(metric, sparse.eye(3), format="csc")
    dofs = (3 * active[:, None] + np.arange(3)).ravel()
    def evaluate(x):
        collisions = ipc.NormalCollisions()
        collisions.build(mesh, x, dhat)
        delta = x[active] - target[active]
        energy = .5 * np.sum(delta * (metric @ delta)) + barrier(collisions, mesh, x)
        return energy, collisions

    current = start.copy()
    energy, collisions = evaluate(current)
    if not np.isfinite(energy):
        return None
    ccd = ipc.TightInclusionCCD(tolerance=1.e-9)
    for _ in range(30):
        if advance:
            advance()
        delta = current[active] - target[active]
        gradient = (metric @ delta).ravel() + barrier.gradient(collisions, mesh, current)[dofs]
        if not np.isfinite(gradient).all():
            return None
        if np.max(np.abs(gradient)) <= 1.e-7:
            break
        hessian = barrier.hessian(collisions, mesh, current, ipc.PSDProjectionMethod.CLAMP)
        step = spsolve(metric_3d + hessian[dofs][:, dofs], -gradient).reshape(-1, 3)
        if not np.isfinite(step).all():
            return None
        proposal = current.copy()
        proposal[active] = _project_ball(current[active] + step, target[active], bounds)
        direction = proposal - current
        slope = gradient @ direction[active].ravel()
        if slope >= 0:
            proposal[active] = _project_ball(current[active] - gradient.reshape(-1, 3), target[active], bounds)
            direction = proposal - current
            slope = gradient @ direction[active].ravel()
        if slope >= 0 or np.max(np.abs(direction)) < 1.e-10:
            break
        alpha = ipc.compute_collision_free_stepsize(mesh, current, proposal, narrow_phase_ccd=ccd)
        while alpha > 1.e-9:
            trial = current + alpha * direction
            cost, trial_collisions = evaluate(trial)
            if np.isfinite(cost) and cost <= energy + 1.e-4 * alpha * slope:
                break
            alpha *= .5
        if alpha <= 1.e-9:
            break
        current, energy, collisions = trial, cost, trial_collisions
        if alpha * np.max(np.abs(direction)) < 1.e-8:
            break
    return current


def _seed_guesses(initial, goal, active, patch_graph):
    # Keep the previous sample as one candidate. A patch can also translate and
    # rotate substantially between first contact and the final integration time.
    # Transport both touching surfaces together, component by component, before
    # applying the same local bounds and collision tests to this second guess.
    yield initial[active]
    _, components = sparse.csgraph.connected_components(patch_graph[active][:, active], directed=False)
    transported = np.empty((len(active), 3))
    for component in np.unique(components):
        mask = components == component
        before, after = initial[active[mask]], goal[active[mask]]
        center, target_center = before.mean(0), after.mean(0)
        u, _, vt = np.linalg.svd((before - center).T @ (after - target_center))
        if np.linalg.det(u @ vt) < 0:
            u[:, -1] *= -1
        transported[mask] = (before - center) @ (u @ vt) + target_center
    yield transported


def repair(reference, faces, seed, target, hits, valid, progress=None, *, advance=None, intersection_pairs=()):
    """Keep nonpatch target vertices exact. Return a bounded, statically validated pose."""
    ipc = _toolkit()
    if not hits or not valid(seed):
        if progress:
            progress("IPC repair requires localized contacts and a geometrically valid starting pose.")
        return None
    if progress:
        progress("Started IPC repair.")
    rest, edges, triangles = _geometry(reference, faces)
    split = len(reference["endo"])
    goal, initial = _join(target), _join(seed)
    def unpack(x):
        return {"endo": x[:split], "epi": x[split:]}

    groups = [[vid + (split if side == "epi" else 0)
               for side in SIDES for vid in hit["vertices"][side]] for hit in hits]
    # An earlier swept contact need not cover every region intersecting at the
    # target. Include both actual intersecting triangles from the static gate.
    for side_a, face_a, side_b, face_b in intersection_pairs:
        groups.append([int(vid) + (split if side == "epi" else 0)
                       for side, face in ((side_a, face_a), (side_b, face_b)) for vid in faces[side][face]])
    active = np.unique([vid for group in groups for vid in group]).astype(np.intp)
    if not active.size:
        return None
    lengths = np.linalg.norm(rest[edges[:, 1]] - rest[edges[:, 0]], axis=1)
    # Sparse undirected adjacency also makes per-vertex incident medians local.
    adjacency = sparse.csr_matrix((np.tile(lengths, 2), (edges.T.ravel(), edges[:, ::-1].T.ravel())),
                                  shape=(len(rest), len(rest)))
    links = np.asarray([(group[0], vid) for group in groups for vid in group[1:]], dtype=np.intp)
    patch_graph = adjacency + sparse.csr_matrix((np.ones(len(links)), (links[:, 0], links[:, 1])),
                                                 shape=adjacency.shape)
    origin = rest[active[0]]
    for _ in range(MAX_PATCH_RINGS):
        if advance:
            advance()
        expanded = np.union1d(active, adjacency[active].indices)
        stable = np.array_equal(expanded, active)
        active = expanded
        medians = np.array([np.median(adjacency.data[adjacency.indptr[j]:adjacency.indptr[j+1]])
                            for j in active])
        unit = np.median(medians)
        if not np.isfinite(medians).all() or np.any(medians <= 0):
            return None
        bounds = MAX_EDGE_FRACTION * medians
        # Freeze all unaffected vertices at the provisional target, and verify
        # that positioning the patch stays on the feasible side of first contact.
        def normalized(x):
            return np.asfortranarray((x - origin) / unit)
        mesh = ipc.CollisionMesh(normalized(rest), edges, triangles)
        ccd = ipc.TightInclusionCCD(tolerance=1.e-9)
        for guess in _seed_guesses(initial, goal, active, patch_graph):
            start = goal.copy()
            start[active] = _project_ball(guess, goal[active], bounds)
            if not valid(unpack(start)):
                continue
            first = normalized(start)
            if not ipc.is_step_collision_free(mesh, normalized(initial), first, narrow_phase_ccd=ccd):
                continue
            corrected = _minimize(ipc, mesh, edges, active, first, normalized(goal), bounds / unit, advance)
            if corrected is None:
                continue
            result = goal.copy()
            result[active] = corrected[active] * unit + origin
            # Roundoff from normalization must never loosen the trust region.
            result[active] = _project_ball(result[active], goal[active], bounds)
            if valid(unpack(result)):
                return unpack(result)
        if stable:
            break
    if progress:
        progress("IPC could not produce a valid local correction within the reference-edge displacement bounds.")
    return None
