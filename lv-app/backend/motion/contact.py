"""Bounded IPC continuation and compact temporal corrections between locked phase poses."""
import numpy as np
from scipy import sparse
from scipy.interpolate import BSpline
from scipy.sparse.linalg import splu

from ..contact_log import record
from ..presentation import format_continuous
from ..registration import contact
from ..registration.continuation import _Patch, _Sweep


def _first_contact(sweep, at, start, center, seed, frame_width):
    """Approach along actual spline samples. CCD certifies their linear chords."""
    previous = seed
    count = max(4, int(np.ceil(abs(center-start)/frame_width * 4)))
    times = np.linspace(start, center, count+1)
    for left, right in zip(times[:-1], times[1:]):
        sweep.advance()
        target = at(right)
        if not sweep.free(previous, target):
            hits = contact.localize(sweep.unpack(previous), sweep.unpack(target), sweep.faces)
            return (left, previous, right, hits) if hits else None
        if any(sweep.counts(target).values()):
            return None
        previous = target
    return None


def _continue(sweep, at, found, frame_ids, samples):
    """Keep sparse displacements only at requested numerical times."""
    left, previous, right, hits = found
    fraction = .9 * hits[0]["timeOfImpact"]
    position, pre = left, previous
    while fraction > 1.e-8:
        sweep.advance()
        t = left + fraction * (right-left)
        candidate = at(t)
        if sweep.free(previous, candidate) and not any(sweep.counts(candidate).values()):
            position, pre = t, candidate
            break
        fraction *= .5
    patch = _Patch(sweep, hits)
    current, reason, _ = patch.correct(pre, pre, pre)
    if current is None:
        return None, patch, position, reason
    shifts = {}
    known_pairs = set()
    raw = pre
    direction = 1. if right > left else -1.
    maximum_step = .25/samples
    for index in frame_ids:
        center = index/samples
        pairs = []
        counts = sweep.counts(at(center), pairs)
        if counts.get("degenerate_triangles") or counts.get("unexpected_boundary_edges"):
            return None, patch, position, "a numerical frame has a noncollision geometry defect"
        new_pairs = set(pairs) - known_pairs
        if new_pairs:
            patch.include(sorted(new_pairs))
            known_pairs.update(new_pairs)
        step = maximum_step
        while direction*(center-position) > 0.:
            sweep.advance()
            t = center if abs(center-position) <= step else position + direction*step
            target = at(t)
            candidate, reason, _ = patch.correct(current, raw, target)
            if candidate is None and patch.include_blocked_contacts():
                candidate, reason, _ = patch.correct(current, raw, target)
            if candidate is None:
                step *= .5
                if step < maximum_step/128:
                    return None, patch, position, reason
                continue
            current, raw, position = candidate, target, t
            step = min(maximum_step, step*1.5)
        delta = current[patch.active] - raw[patch.active]
        changed = np.any(delta != 0., axis=1)
        shifts[index] = patch.active[changed], delta[changed]
    return shifts, patch, position, ""


def _bending_system(times, lower, upper):
    """Minimum integral of squared curvature subject to interpolation at IPC targets."""
    # Scale to a unit interval for conditioning. Three fixed zero controls at
    # each clamped cubic endpoint impose zero correction, slope and curvature.
    x = (times-lower)/(upper-lower)
    interior = np.r_[x[0]/3, 2*x[0]/3, x, (2*x[-1]+1)/3, (x[-1]+2)/3]
    knots = np.r_[np.zeros(4), interior, np.ones(4)]
    n = len(knots)-4
    deriv = sparse.eye(n, format="csr")
    trimmed = knots
    for degree in (3, 2):
        width = trimmed[degree+1:-1] - trimmed[1:-degree-1]
        scale = degree/width
        diff = sparse.diags((-scale, scale), (0, 1), shape=(len(scale), len(scale)+1))
        deriv = diff @ deriv
        trimmed = trimmed[1:-1]
    # Two-point Gauss integrates products of piecewise linear second derivatives exactly.
    breaks = np.unique(knots)
    widths = np.diff(breaks)
    centers = (breaks[:-1]+breaks[1:])/2
    points = np.r_[centers-widths/(2*np.sqrt(3.)), centers+widths/(2*np.sqrt(3.))]
    bending = (BSpline.design_matrix(points, trimmed, 1) @ deriv)[:, 3:-3]
    weighted = bending.multiply(np.tile(widths/2, 2)[:, None])
    metric = bending.T @ weighted
    metric = metric / np.max(np.abs(metric.data))
    constraints = BSpline.design_matrix(x, knots, 3)[:, 3:-3]
    kkt = sparse.bmat([[metric, constraints.T], [constraints, None]], format="csc")
    actual = np.r_[np.repeat(lower,4), lower+(upper-lower)*interior, np.repeat(upper,4)]
    return actual, splu(kkt)


def _fit_temporal(shifts, patch, samples, lower, upper):
    frames = sorted(shifts)
    knots, solver = _bending_system(np.array(frames)/samples, lower, upper)
    controls = len(knots)-4
    result = {}
    for side in contact.SIDES:
        offset = 0 if side == "endo" else patch.sweep.split
        limit = patch.sweep.split if side == "endo" else len(patch.sweep.rest)
        ids = np.unique(np.concatenate([ids[(ids >= offset) & (ids < limit)] for ids, _ in shifts.values()]))
        c = np.zeros((controls, len(ids), 3))
        if ids.size:
            # Bound temporary RHS memory independently of the number of vertices.
            for begin in range(0, len(ids), 256):
                batch = ids[begin:begin+256]
                rhs = np.zeros((controls-6+len(frames), len(batch), 3))
                for j, frame in enumerate(frames):
                    vertices, delta = shifts[frame]
                    shared, row, col = np.intersect1d(vertices, batch, assume_unique=True, return_indices=True)
                    if shared.size:
                        rhs[controls-6+j, col] = delta[row]
                solved = solver.solve(rhs.reshape(len(rhs), -1))
                c[3:-3, begin:begin+len(batch)] = solved[:controls-6].reshape(controls-6, len(batch), 3)
            bounds = patch.bounds[np.searchsorted(patch.active, ids)]
            # The nonnegative B-spline basis partitions unity, so bounded control
            # vectors bound the entire correction in each vertex's reference ball.
            if not np.isfinite(c).all() or np.any(np.linalg.norm(c, axis=2) > bounds):
                return None
        result[side] = ids-offset, BSpline(knots, c, 3, extrapolate=False)
    return result


def _cluster(at, sweep, center, samples, lower, upper):
    first = last = round(center*samples)
    for direction in (-1, 1):
        index = first-1 if direction == -1 else last+1
        tolerance = 32*np.finfo(float).eps
        while lower+tolerance < index/samples < upper-tolerance:
            sweep.advance()
            if not any(sweep.counts(at(index/samples)).values()):
                break
            if direction == -1:
                first = index
            else:
                last = index
            index += direction
    return first, last


def _support(at, sweep, first, last, samples, lower, upper, previous_regions):
    # Give each side four frame spacings for the transition. A nearby separate
    # contact cluster gets its own disjoint transition up to their midpoint.
    edges = []
    for index, direction, boundary in ((first,-1,lower), (last,1,upper)):
        bound = max(boundary, (index-4)/samples) if direction < 0 else min(boundary, (index+4)/samples)
        for offset in range(1, 8):
            t = (index+direction*offset)/samples
            if not lower < t < upper:
                break
            sweep.advance()
            if any(sweep.counts(at(t)).values()):
                midpoint = (index/samples+t)/2
                bound = max(bound, midpoint) if direction < 0 else min(bound, midpoint)
                break
        for _, spline in previous_regions:
            if direction < 0 and spline.t[-4] <= index/samples:
                bound = max(bound, spline.t[-4])
            if direction > 0 and spline.t[3] >= index/samples:
                bound = min(bound, spline.t[3])
        edges.append(bound)
    return edges


def try_repair(models, checker, faces, error, settings, notify, output, advance):
    frame, samples, time = error.frame, error.frame_count, error.normalized_time
    counts = error.counts or {}
    findings = []
    for key, name, suffix in (
        ("self_intersections", "self-intersecting triangle pair", ""),
        ("inter_surface_intersections", "intersecting triangle pair", " between endocardial and epicardial surfaces"),
    ):
        count = counts.get(key, 0)
        if count:
            findings.append(f"{count} {name}{'s' if count != 1 else ''}{suffix}")
    if not findings:
        return False
    def warning(text):
        record(notify, output, text, "Warning")
    warning(f"Frame {frame}/{samples} (t = {format_continuous(time)}) contained {', '.join(findings)}.")
    if not settings["tightInclusion"]:
        return False

    exemplar = models["endo"]
    center = time + (1. if time < exemplar.origin else 0.)
    phase_knots = exemplar.curve.x
    if np.min(np.abs(phase_knots-center)) < 32*np.finfo(float).eps:
        warning(f"Frame {frame} coincides with a locked input phase and cannot be displaced.")
        return False
    right = np.searchsorted(phase_knots, center)
    lower, upper = phase_knots[right-1:right+1]
    sweep = _Sweep({s: model.reference for s, model in models.items()}, faces, checker, advance)
    def at(t):
        return contact._join({s: model.evaluate(t) for s, model in models.items()})

    advance()
    first, last = _cluster(at, sweep, center, samples, lower, upper)
    indices = list(range(first, last+1))
    start = max(lower, (first-1)/samples)
    seed = at(start)
    if any(sweep.counts(seed).values()):
        indices.reverse()
        start = min(upper, (last+1)/samples)
        seed = at(start)
        if any(sweep.counts(seed).values()):
            warning(f"No geometrically valid starting pose was found adjacent to the contact interval for frame {frame}.")
            return False
    found = _first_contact(sweep, at, start, indices[0]/samples, seed, 1./samples)
    if found is None:
        warning(f"Tight-Inclusion could not localize the contact near frame {frame}.")
        return False
    t0, _, t1, hits = found
    interval = dict(start=float(t0 % 1.), end=float(t1 % 1.), frame=frame, frames=samples,
                    direction="forward" if t0<t1 else "backward", path="chord between interpolation substeps")
    record(notify, output, f"Tight-Inclusion found the first possible contact near frame {frame} in the interval from "
           f"t = {format_continuous(t0 % 1.)} to t = {format_continuous(t1 % 1.)}. Contact pair: {len(hits)}.",
           contacts=hits, interval=interval)
    if not settings["ipc"] or counts.get("degenerate_triangles") or counts.get("unexpected_boundary_edges"):
        return False
    advance(frames=(first % samples + 1, last % samples + 1))
    frame_count = len(indices)
    record(notify, output, f"Started IPC repair near frame {frame} across {frame_count} interpolated motion "
           f"{'frame' if frame_count == 1 else 'frames'}.")
    try:
        shifts, patch, reached, reason = _continue(sweep, at, found, indices, samples)
    except (np.linalg.LinAlgError, FloatingPointError, ValueError) as failure:
        warning(f"IPC could not solve the contact near frame {frame}: {failure}.")
        return False
    if shifts is None:
        warning(f"IPC could not correct frame {frame} within the local repair bounds "
                f"(last valid t = {format_continuous(reached % 1.)}): {reason}.")
        return False
    lo, hi = _support(at, sweep, first, last, samples, lower, upper, exemplar.corrections)
    if not lo < first/samples <= last/samples < hi:
        warning(f"The IPC repair near frame {frame} needs more time to taper in and out between locked poses.")
        return False
    if any(max(lo, spline.t[3]) < min(hi, spline.t[-4]) for _, spline in exemplar.corrections):
        warning(f"The contact near frame {frame} overlaps a previously accepted temporal correction.")
        return False
    try:
        temporal = _fit_temporal(shifts, patch, samples, lo, hi)
    except (np.linalg.LinAlgError, FloatingPointError, RuntimeError, ValueError) as failure:
        warning(f"The bounded temporal spline near frame {frame} could not be fitted: {failure}.")
        return False
    if temporal is None:
        warning(f"The temporal correction near frame {frame} exceeded a reference-edge displacement bound.")
        return False
    for s, model in models.items():
        model.corrections.append(temporal[s])
    # Verification includes originally clean neighbors and every saved sample
    # moved by this support. A rejected proposal is never published.
    for index in range(int(np.ceil(lo*samples)), int(np.floor(hi*samples))+1):
        advance()
        grid_time = (index % samples)/samples
        points = at(grid_time)
        # Compare the complete corrected pose against the original phase polynomial.
        wrapped = grid_time + (1. if grid_time < exemplar.origin else 0.)
        nominal = contact._join({s: model.reference + model.curve(wrapped) for s, model in models.items()})
        displacement = np.linalg.norm(points[patch.active]-nominal[patch.active], axis=1)
        tolerance = 32*np.finfo(float).eps * max(sweep.extent, np.max(np.abs(nominal)))
        if np.any(displacement > patch.bounds+tolerance) or any(sweep.counts(points).values()):
            for model in models.values():
                model.corrections.pop()
            warning(f"The coupled IPC correction failed the geometry or displacement checks at numerical frame {index%samples+1}/{samples}.")
            return False
    for model in models.values():
        model.validate_curve()
    return True
