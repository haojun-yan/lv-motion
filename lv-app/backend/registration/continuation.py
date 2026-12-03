"""Continue a frozen native registration through localized contacts on its sampled RK2 path."""
import numpy as np
from scipy import sparse

from . import contact


class ContinuationFailure(ValueError):
    def __init__(self, reason, time, *, bounded=False, rejected_counts=None):
        super().__init__(reason)
        self.time = time
        self.bounded = bounded
        self.rejected_counts = rejected_counts


class _Sweep:
    def __init__(self, reference, faces, checker, advance):
        self.faces = faces
        self.checker = checker
        self.advance = advance
        self.last_valid_time = 0.
        self.split = len(reference["endo"])
        self.rest, self.edges, self.triangles = contact._geometry(reference, faces)
        self.origin = self.rest.mean(axis=0)
        self.extent = float(np.ptp(self.rest, axis=0).max())
        if self.extent <= 0:
            raise ValueError("The reference surface has zero extent.")
        self.ipc = contact._toolkit()
        self.mesh = self.ipc.CollisionMesh(self.normalize(self.rest, self.extent), self.edges, self.triangles)
        self.ccd = self.ipc.TightInclusionCCD(tolerance=1.e-9, conservative_rescaling=1.)

    def normalize(self, pose, unit):
        return np.asfortranarray((pose - self.origin) / unit)

    def unpack(self, pose):
        return {"endo": pose[:self.split], "epi": pose[self.split:]}

    def free(self, before, after):
        return self.ipc.is_step_collision_free(
            self.mesh, self.normalize(before, self.extent), self.normalize(after, self.extent),
            narrow_phase_ccd=self.ccd)

    def counts(self, pose, pairs=None):
        vertices = self.unpack(pose)
        return self.checker.evaluate({side: (vertices[side], self.faces[side]) for side in contact.SIDES},
                                     intersecting_pairs=pairs)


class _Patch:
    """Active vertices are at most three reference-edge rings from a known contact."""
    def __init__(self, sweep, hits):
        self.sweep = sweep
        self.groups = self.hit_groups(hits)
        edges = sweep.edges
        lengths = np.linalg.norm(sweep.rest[edges[:, 0]] - sweep.rest[edges[:, 1]], axis=1)
        self.adjacency = sparse.csr_matrix((np.tile(lengths, 2), (edges.T.ravel(), edges[:, ::-1].T.ravel())),
                                           shape=(len(sweep.rest), len(sweep.rest)))
        self.update()

    def hit_groups(self, hits):
        return [tuple(vid + (self.sweep.split if side == "epi" else 0)
                      for side in contact.SIDES for vid in hit["vertices"][side]) for hit in hits]

    def include_blocked_contacts(self):
        if self.blocked_chord is None or len(self.active) == len(self.sweep.rest):
            return False
        before, after = self.blocked_chord
        hits = contact.localize(self.sweep.unpack(before), self.sweep.unpack(after), self.sweep.faces)
        active = set(self.active)
        added = [group for group in self.hit_groups(hits) if any(v not in active for v in group)]
        if not added:
            return False
        self.groups.extend(added)
        self.update()
        return True

    def include(self, pairs):
        if not pairs:
            return
        for a, i, b, j in pairs:
            self.groups.append(tuple(int(vid) + (self.sweep.split if side == "epi" else 0)
                                     for side, face in ((a, i), (b, j)) for vid in self.sweep.faces[side][face]))
        self.update()

    def update(self):
        active = np.unique([vid for group in self.groups for vid in group])
        if not active.size:
            raise ValueError("The localized contact has no mesh vertices.")
        adjacency = self.adjacency
        for _ in range(contact.MAX_PATCH_RINGS):
            active = np.union1d(active, adjacency[active].indices)
        links = np.asarray([(g[0], v) for g in self.groups for v in g[1:]], dtype=np.intp)
        graph = adjacency + sparse.csr_matrix((np.ones(len(links)), (links[:, 0], links[:, 1])), shape=adjacency.shape)
        _, labels = sparse.csgraph.connected_components(graph[active][:, active], directed=False)
        self.components = [np.flatnonzero(labels == label) for label in np.unique(labels)]
        medians = np.array([np.median(adjacency.data[adjacency.indptr[v]:adjacency.indptr[v+1]]) for v in active])
        if not np.isfinite(medians).all() or np.any(medians <= 0.):
            raise ValueError("The contact patch has invalid incident reference-edge lengths.")
        self.active = active
        self.bounds = contact.MAX_EDGE_FRACTION * medians
        self.unit = float(np.median(medians))
        sweep = self.sweep
        self.mesh = sweep.ipc.CollisionMesh(sweep.normalize(sweep.rest, self.unit), sweep.edges, sweep.triangles)

    def predictors(self, previous, raw, target):
        active = self.active
        advected = target.copy()
        advected[active] += previous[active] - raw[active]
        yield advected
        # Give both sides of each connected contact region a common rigid transport.
        transported = target.copy()
        for component in self.components:
            ix = active[component]
            start, end = raw[ix], target[ix]
            c0, c1 = start.mean(0), end.mean(0)
            u, _, vt = np.linalg.svd((start - c0).T @ (end - c1))
            if np.linalg.det(u @ vt) < 0:
                u[:, -1] *= -1
            transported[ix] = (previous[ix] - c0) @ (u @ vt) + c1
        transported[active] = contact._project_ball(transported[active], target[active], self.bounds)
        if not np.array_equal(transported, advected):
            yield transported

    def correct(self, previous, raw, target):
        sweep, active, unit = self.sweep, self.active, self.unit
        self.blocked_chord = None
        for start in self.predictors(previous, raw, target):
            rejected = None
            sweep.advance()
            if not sweep.free(previous, start):
                reason = "the incoming predictor chord failed Tight-Inclusion CCD"
                if self.blocked_chord is None:
                    self.blocked_chord = previous, start
                continue
            counts = sweep.counts(start)
            if any(counts.values()):
                reason, rejected = "the predictor failed static geometry checks", counts
                continue
            solved = contact._minimize(sweep.ipc, self.mesh, sweep.edges, active, sweep.normalize(start, unit),
                                       sweep.normalize(target, unit), self.bounds / unit, sweep.advance)
            if solved is None or not np.isfinite(solved[active]).all():
                reason = "the local IPC minimizer produced no finite pose"
                continue
            out = target.copy()
            out[active] = contact._project_ball(solved[active] * unit + sweep.origin, target[active], self.bounds)
            blocked = next((source for source in (start, previous) if not sweep.free(source, out)), None)
            if blocked is not None:
                reason = "the corrected chord failed Tight-Inclusion CCD"
                if self.blocked_chord is None:
                    self.blocked_chord = blocked, out
                continue
            counts = sweep.counts(out)
            if any(counts.values()):
                reason, rejected = "the corrected pose failed static geometry checks", counts
                continue
            return out, "", None
        return None, reason, rejected


def _knots(samples, moved, sweep):
    knots = []
    for sample in samples():
        sweep.advance()
        if any(sample[side].shape != moved[side].shape for side in contact.SIDES):
            raise ValueError("The native registration trajectory has inconsistent surface dimensions.")
        knots.append(contact._join(sample))
    if len(knots) < 2:
        raise ValueError("The native registration trajectory has fewer than two integration samples.")
    # Native landmarks are float32 in normalized coordinates. The VTK endpoint
    # and the reference are the exact coordinates used for output and input.
    tol = 8 * np.finfo(np.float32).eps * sweep.extent
    terminal = contact._join(moved)
    if np.max(np.abs(knots[0] - sweep.rest)) > tol or np.max(np.abs(knots[-1] - terminal)) > tol:
        raise ValueError("The native integration samples do not span the reference and terminal meshes.")
    knots[-1] = terminal
    return knots


def replay(reference, faces, moved, samples, checker, repair, log, advance):
    """Return the accepted terminal pose or raise with the last valid normalized time."""
    sweep = _Sweep(reference, faces, checker, advance)
    try:
        return _follow(sweep, moved, samples, repair, log)
    except ContinuationFailure:
        raise
    except (ValueError, RuntimeError, ImportError, KeyError, AttributeError, ArithmeticError) as error:
        raise ContinuationFailure(str(error).rstrip("."), sweep.last_valid_time) from error


def _follow(sweep, moved, samples, repair, log):
    knots = _knots(samples, moved, sweep)
    intervals = len(knots) - 1
    previous = sweep.rest
    if not np.array_equal(previous, knots[0]):
        if not sweep.free(previous, knots[0]) or any(sweep.counts(knots[0]).values()):
            raise ContinuationFailure("the first native sample was unreachable from the reference mesh", 0.)
    previous = knots[0]
    for segment in range(intervals):
        sweep.advance()
        endpoint = knots[segment+1]
        if sweep.free(previous, endpoint):
            counts = sweep.counts(endpoint)
            if any(counts.values()):
                raise ContinuationFailure("a native sample failed static geometry checks", segment/intervals,
                                          rejected_counts=counts)
            previous = endpoint
            sweep.last_valid_time = (segment+1)/intervals
            continue
        hits = contact.localize(sweep.unpack(previous), sweep.unpack(endpoint), sweep.faces)
        if not hits:
            raise ContinuationFailure("Tight-Inclusion detected a collision but could not localize its primitives",
                                      segment/intervals)
        toi = hits[0]["timeOfImpact"]
        log(f"Tight-Inclusion localized the first possible contact between integration samples {segment+1} and {segment+2}: "
            f"{hits[0]['description']}.", contacts=hits,
            interval=dict(firstSample=segment+1, lastSample=segment+2))
        if not repair:
            return moved, False
        log("Started IPC repair.")
        fraction = .9 * toi
        while fraction > 0.:
            sweep.advance()
            pre = (1-fraction)*previous + fraction*endpoint
            if sweep.free(previous, pre) and not any(sweep.counts(pre).values()):
                break
            fraction *= .5
            if fraction < 1.e-8:
                fraction = 0.
        if not fraction:
            pre = previous
        position = segment + fraction
        sweep.last_valid_time = position/intervals
        patch = _Patch(sweep, hits)
        # Activate the barrier at the last verified precontact pose before
        # attempting any advancement of the nominal time.
        current, reason, rejected = patch.correct(pre, pre, pre)
        if current is None:
            raise ContinuationFailure(reason, position/intervals, bounded=True, rejected_counts=rejected)
        raw = pre
        for i in range(segment, intervals):
            pairs = []
            sweep.advance()
            sweep.counts(knots[i+1], pairs)
            patch.include(pairs)
            step = .25
            while position < i+1:
                t = min(i+1., position + step)
                alpha = t - i
                target = knots[i+1] if t == i+1 else (1-alpha)*knots[i] + alpha*knots[i+1]
                candidate, reason, rejected = patch.correct(current, raw, target)
                if candidate is None and patch.include_blocked_contacts():
                    # A distant patch can cross and separate within one native
                    # interval, leaving no intersecting pair on its raw endpoint.
                    candidate, reason, rejected = patch.correct(current, raw, target)
                if candidate is None:
                    step *= .5
                    if step < .003:
                        raise ContinuationFailure(reason, position/intervals, bounded=True, rejected_counts=rejected)
                    continue
                current, raw, position = candidate, target, t
                sweep.last_valid_time = position/intervals
                step = min(.25, step*1.5)
        return sweep.unpack(current), True
    return moved, False
