"""
Tidy a region split's border before it is written (deep_dive 12.1).

A split cuts the parent along a hand-drawn polyline: ruler-straight legs, sharp corners,
strips of land too narrow to walk along, and ends that miss an existing border by a unit.
`tidy_split` takes the two pieces and returns them with

  1. strips and panhandles absorbed: land narrower than MIN_WIDTH (or a long tongue narrower
     than TONGUE_WIDTH) lying along the other piece goes to the other piece. This also closes
     the leftover strip of the parent between a child and an earlier child's border;
  2. ends lined up: a border ending within SNAP of a point where the parent's neighbour
     changes ends on that point, so three borders meet at one place;
  3. the line smoothed: corners rounded, long straight legs given a slight bend.

The parent's outline (coast, rivers, other borders) never moves, both pieces share the line's
vertices exactly, and every step is undone (or blended back towards the drawn line) where it
would put a town on the other side, cross a river or an inner mountain zone, or break a piece
in two. The result depends only on the input, so a rebuild gives the same border.
"""

from __future__ import annotations

import hashlib
import math

import numpy as np
import shapely
import shapely.ops
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import polygonize, unary_union

GRID = 1e-4
# A pathfinding border strip is 1.0 wide, half of it on each side (split_region STRIP_HALF), and
# a grid cell is 2.0: narrower land than this is mostly border strip
MIN_WIDTH = 2.4
MIN_SHARED = 0.35          # of the strip's outline that must lie along the other piece
TONGUE_WIDTH = 4.0         # a tongue this narrow goes too, if it is TONGUE_RATIO times longer
TONGUE_RATIO = 2.5         # than wide and has TONGUE_SHARED of its outline along the other piece
TONGUE_SHARED = 0.6
MAX_GIVEN = 0.25           # never give away more of a piece than this
SNAP = 1.2                 # a contact shorter than this is hidden under the border strips
SIGMA = 2.0                # Gaussian smoothing length, map units
BEND = 0.4                 # size of the bends given to straight legs ...
DRIFT = 1.0                # ... and of the slow drift along long ones (at most 2% of the length)
TOWN_CLEAR = 2.0           # a town nearer the drawn line than this keeps its distance
RIVER_CLEAR = 0.35
EDGE_CLEAR = 0.8           # from the parent's outline, away from the line's ends
STEP = 0.5
MIN_CORNER = 45.0          # degrees: no corner of a region at the new border is sharper (the user's rule)
CORNER_AIM = 52.0          # what a border's end is turned to where it would be
CORNER_ARM = 1.5           # corners are measured over this length each way
CORNER_REACH = 6.0         # an end is turned over this much of the line
EPS = 1e-6


def _polys(g) -> list:
    return [p for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and p.area > 1e-9]


def _one(g):
    """g as one polygon without holes, else None (snap-rounding dust dropped)."""
    ps = sorted(_polys(g), key=lambda p: -p.area)
    if not ps or sum(p.area for p in ps[1:]) > EPS:
        return None
    if any(Polygon(h).area > EPS for h in ps[0].interiors):
        return None
    return Polygon(ps[0].exterior)


def _shared(a, b) -> float:
    return a.boundary.intersection(b.buffer(EPS)).length


def shared_lines(child, parent) -> list[list]:
    """The stretches of the child's outline that are the parent's too, as point lists."""
    c = list(child.exterior.coords)[:-1]
    n = len(c)
    pb = parent.boundary
    on = [pb.distance(LineString([c[k], c[(k + 1) % n]]).interpolate(0.5, normalized=True)) < EPS for k in range(n)]
    if all(on) or not any(on):
        return []
    out = []
    for k in (k for k in range(n) if on[k] and not on[k - 1]):
        run = [c[k]]
        while on[k % n]:
            k += 1
            run.append(c[k % n])
        out.append(run)
    return out


# ─── measuring ────────────────────────────────────────────────────────────────

def sharpest_bend(pts, arm: float = 1.5) -> float:
    """Largest change of direction (degrees) between the `arm` units before and after a point."""
    line = LineString(pts)
    worst = 0.0
    for s in np.arange(arm, line.length - arm + 1e-9, 0.25):
        a, b, c = (line.interpolate(x) for x in (s - arm, s, s + arm))
        t = math.degrees(math.atan2(c.y - b.y, c.x - b.x) - math.atan2(b.y - a.y, b.x - a.x))
        worst = max(worst, abs((t + 180) % 360 - 180))
    return worst


def longest_straight(pts, tol: float = 0.1) -> float:
    """Length of the longest stretch lying within `tol` of its own chord."""
    line = LineString(pts)
    n = max(2, int(line.length / STEP) + 1)
    P = np.array([line.interpolate(x).coords[0] for x in np.linspace(0, line.length, n)])
    best, i = 0.0, 0
    for j in range(1, n):
        while i < j:
            d = P[j] - P[i]
            L = float(np.hypot(*d))
            q = P[i:j + 1] - P[i]
            if L > 0 and np.max(np.abs(q[:, 0] * d[1] - q[:, 1] * d[0])) / L <= tol:
                best = max(best, L)
                break
            i += 1
    return best


def _angle(a, b) -> float:
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))


def _opening(land, E) -> tuple[float, float]:
    """(direction, width) in degrees of the land seen from E on its outline, counter-clockwise
    from the outline running on from E to the outline running up to it."""
    P = Point(E)
    land = shapely.geometry.polygon.orient(land, 1.0)          # land on the left of every ring
    ring = min((land.exterior, *land.interiors), key=lambda q: q.distance(P))
    s, arm = ring.project(P), min(CORNER_ARM, ring.length / 4)
    on, back = (ring.interpolate((s + d) % ring.length).coords[0] for d in (arm, -arm))
    f = _angle(E, on)
    return f, (_angle(E, back) - f) % 360


def smallest_corner(lines, land) -> float:
    """The sharpest corner either region has at the border: along it, and at its two ends
    against the land's outline (a coast or another border)."""
    out = 180.0
    for pts in lines:
        line = LineString(pts)
        out = min(out, 180 - sharpest_bend(pts, CORNER_ARM))
        for E, d in ((pts[0], min(CORNER_ARM, line.length)), (pts[-1], max(line.length - CORNER_ARM, 0))):
            f, width = _opening(land, E)
            a = (_angle(E, line.interpolate(d).coords[0]) - f) % 360
            out = min(out, a, abs(width - a))
    return out


# ─── 1. strips and panhandles ─────────────────────────────────────────────────

def _thin(x, w: float) -> list:
    return _polys(x.difference(x.buffer(-w / 2, join_style=2).buffer(w / 2, join_style=2)))


def _absorb(x, other, ok, sticky):
    """(x, other, [area moved]): x's strips lying along `other` given to it, largest first.
    `ok(piece)` refuses a piece; `sticky`: areas (mountain zones) x must stay in touch with."""
    moved, budget = [], MAX_GIVEN * x.area
    touch = [s for s in sticky if _shared(s, x) > 0.05]
    for w, share, ratio in ((MIN_WIDTH, MIN_SHARED, 0.0), (TONGUE_WIDTH, TONGUE_SHARED, TONGUE_RATIO)):
        for t in sorted(_thin(x, w), key=lambda p: -p.area):
            half = t.length / 2
            if half < 2.0 or half < ratio * t.area / half or sum(moved) + t.area > budget:
                continue
            if _shared(t, other) < share * t.length or not ok(t):
                continue
            nx = _one(shapely.difference(x, t, grid_size=GRID))
            no = _one(shapely.union_all([other, t], grid_size=GRID))
            if nx is None or no is None or any(_shared(s, nx) <= 0.05 for s in touch):
                continue
            x, other = nx, no
            moved.append(t.area)
    return x, other, moved


# ─── 2. and 3. the line ───────────────────────────────────────────────────────

def _recut(child, parent, new_lines):
    """The land cut along `new_lines` instead of the present border (ends on the land's outline);
    each piece goes to whichever region held most of it. None if that is not two pieces."""
    land = shapely.union_all([child, parent], grid_size=GRID)
    net = unary_union([land.boundary] + [LineString(x) for x in new_lines])
    c, p = [], []
    for g in polygonize(net):
        if not land.contains(g.representative_point()):
            continue
        (c if g.intersection(child).area > g.area / 2 else p).append(g)
    if not c or not p:
        return None
    c, p = _one(unary_union(c)), _one(unary_union(p))
    if c is None or p is None or abs(c.area + p.area - land.area) > 1e-3:
        return None
    return c, p


def _smooth(P: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian smoothing with both ends fixed (odd reflection about them)."""
    k = min(int(3 * sigma / STEP), len(P) - 1)
    if k < 1:
        return P.copy()
    w = np.exp(-0.5 * (np.arange(-k, k + 1) * STEP / sigma) ** 2)
    w /= w.sum()
    Q = np.vstack([2 * P[0] - P[k:0:-1], P, 2 * P[-1] - P[-2:-k - 2:-1]])
    out = np.column_stack([np.convolve(Q[:, i], w, mode="valid") for i in (0, 1)])
    out[0], out[-1] = P[0], P[-1]
    return out


def _wander(P: np.ndarray, length: float) -> np.ndarray:
    """Slight bends across the line, zero at its ends. The phases come from the end points,
    whichever way round the line runs, so a rebuild repeats them."""
    ends = sorted((round(float(x), 2), round(float(y), 2)) for x, y in (P[0], P[-1]))
    flip = (round(float(P[0][0]), 2), round(float(P[0][1]), 2)) != ends[0]
    h = hashlib.sha256(repr(ends).encode()).digest()
    ph = [b / 255 * 2 * math.pi for b in h[:3]]
    s = np.linspace(0, length, len(P))
    u = length - s if flip else s
    fade = np.clip(np.minimum(s, length - s) / 4.0, 0, 1)
    bend = min(BEND, 0.03 * length)
    off = bend * (0.6 * np.sin(2 * np.pi * u / 11.0 + ph[0]) + 0.4 * np.sin(2 * np.pi * u / 17.0 + ph[1]))
    off += min(DRIFT, 0.02 * length) * np.sin(2 * np.pi * u / max(30.0, length / 2) + ph[2])
    d = np.gradient(P, axis=0)
    # none at a corner, where shifting the line sideways would fold it over itself
    turn = np.abs(np.diff(np.unwrap(np.arctan2(d[:, 1], d[:, 0])), prepend=0))
    turn[0] = 0
    k = int(3 / STEP)
    near = np.convolve(np.pad(turn, k), np.ones(2 * k + 1), mode="valid")
    fade = fade * _smooth(np.column_stack([np.exp(-(near / math.radians(40)) ** 2)] * 2), 2.0)[:, 0]
    d /= np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]
    nrm = np.column_stack([-d[:, 1], d[:, 0]]) * (-1 if flip else 1)
    return P + nrm * (off * fade)[:, None]


def _turn_ends(P: np.ndarray, land, length: float, which) -> np.ndarray:
    """Turn the line's ends (`which` of 0, -1) to meet the land's outline at CORNER_AIM or more
    on both sides, or midway where the land itself is narrower than two such corners."""
    reach = min(CORNER_REACH, length / 2)
    P = P.copy()
    for end in which:
        Q = P if end == 0 else P[::-1]                         # a view: writes go to P
        d = np.arange(len(Q)) * length / (len(Q) - 1)
        f, width = _opening(land, Q[0])
        a = (_angle(Q[0], Q[min(len(Q) - 1, int(CORNER_ARM / STEP))]) - f) % 360
        if a > (width + 360) / 2:                              # just outside the outline, on its first side
            a -= 360
        want = width / 2 if width < 2 * CORNER_AIM else min(max(a, CORNER_AIM), width - CORNER_AIM)
        if abs(want - a) < 1e-6:
            continue
        flat = min(CORNER_ARM, reach / 3)
        u = np.clip((d - flat) / (reach - flat), 0, 1)
        w = (1 - u * u * (3 - 2 * u))[:, None]
        t = math.radians(f + want)
        Q[:] = w * (Q[0] + d[:, None] * [math.cos(t), math.sin(t)]) + (1 - w) * Q
    return P


def smooth_line(pts, land, towns=(), avoid=(), ends=(0, -1)) -> list:
    """`pts` smoothed between its fixed ends, inside `land`; `avoid`: (geometry, clearance).
    Where the result comes too close to something the drawn line kept clear of, it is blended
    back towards the drawn line. `ends`: those on the land's outline.
    Returns `pts` itself if that does not settle."""
    raw = LineString(pts)
    L = raw.length
    if L < 3 * STEP:
        return pts
    n = int(round(L / STEP)) + 1
    s = np.linspace(0, L, n)
    B = np.array([raw.interpolate(x).coords[0] for x in s])
    sigma = min(SIGMA, L / 8)
    limits = [(Point(t), TOWN_CLEAR) for t in towns] + list(avoid)
    limits = [(g, min(clear, 0.98 * g.distance(raw))) for g, clear in limits if g.distance(raw) < 8.0]
    edge = land.boundary
    inner = (s > 2.0) & (s < L - 2.0)
    room = np.array([min(EDGE_CLEAR, 0.98 * edge.distance(Point(b))) for b in B])
    inside = land.buffer(EPS)
    pick = sorted(set(range(0, n, 2)) | {n - 1})
    if len(pick) > 2 and pick[-1] - pick[-2] == 1:
        del pick[-2]

    def settle(T):
        f = np.ones(n)
        for _ in range(60):
            C = B + f[:, None] * (T - B)
            C[0], C[-1] = B[0], B[-1]
            bad = set()
            for a, b in zip(pick, pick[1:]):
                seg = LineString([C[a], C[b]])
                swept = Polygon([*B[a:b + 1], C[b], C[a]]).convex_hull
                if not inside.covers(seg) or any(seg.distance(g) < d or (d > 0 and swept.intersects(g)) for g, d in limits):
                    bad |= {a, b}
                elif inner[a] and inner[b] and edge.distance(seg) < min(room[a], room[b]):
                    bad |= {a, b}
            # on the overlay grid already, so a later split's overlay leaves these points alone
            out = [tuple(pts[0])] + [(round(float(x), 4), round(float(y), 4)) for x, y in C[pick[1:-1]]] + [tuple(pts[-1])]
            if not bad:
                line = LineString(out)
                if line.is_simple:
                    return list(line.simplify(0.01).coords)
                bad = set(pick)
            for i in bad:
                f *= 1 - 0.5 * np.exp(-((s - s[i]) / 2.0) ** 2)
        return None

    # gentlest first: a corner still too sharp is smoothed harder, without the bends
    best, best_corner = pts, -1.0
    for k, bends in ((1, True), (1, False), (1.5, False), (2, False)):
        T = _smooth(B, sigma * k)
        got = settle(_turn_ends(_wander(T, L) if bends else T, land, L, ends))
        if got is None:
            continue
        corner = smallest_corner([got], land) if ends else 180 - sharpest_bend(got)
        if corner > best_corner:
            best, best_corner = got, corner
        if corner >= MIN_CORNER:
            break
    return best


def _pieces(run, pin):
    """A run cut where it lies along `pin` (the grid's edge ...): [(points, may move)]."""
    if pin is None or pin.is_empty:
        return [(run, True)]
    out = []
    for a, b in zip(run, run[1:]):
        free = pin.distance(LineString([a, b]).interpolate(0.5, normalized=True)) > 1e-3
        if out and out[-1][1] == free:
            out[-1][0].append(b)
        else:
            out.append(([a, b], free))
    return out


def tidy_split(child, parent, *, towns=(), rivers=(), blocks=(), sticky=(), junctions=(), pin=None):
    """(child, parent, report). `rivers`: rivers wholly inside one piece, which must stay so;
    `blocks`: areas whose land may not change hands (inner mountain zones, spec `avoid`);
    `sticky`: sub-areas beside the main ring; `junctions`: points of the parent's outline where
    its neighbour changes; `pin`: lines the border must keep to (the grid's edge)."""
    before = shared_lines(child, parent)
    rep = {"strips": 0, "strip_area": 0.0, "lined_up": 0}
    towns = [tuple(t) for t in towns]
    towns = [t for t in towns if child.covers(Point(t)) or parent.covers(Point(t))]

    def may_move(t):
        return (not any(t.distance(Point(q)) < 1.0 for q in towns)
                and not any(t.intersection(b).area > EPS for b in blocks)
                and not any(EPS < t.intersection(r).area < r.area - EPS for r in rivers))

    def same_sides(c, p):
        """Towns, rivers and inner zones still where they were."""
        return (all(c.covers(Point(q)) == child.covers(Point(q)) for q in towns)
                and all(min(c.intersection(r).area, p.intersection(r).area) < 1e-4 for r in [*rivers, *blocks]
                        if min(child.intersection(r).area, parent.intersection(r).area) < 1e-4)
                and all((_shared(z, x) > 0.05) or not (_shared(z, y) > 0.05)
                        for z in sticky for x, y in ((c, child), (p, parent))))

    c, p = child, parent
    for _ in range(3):
        c, p, a = _absorb(c, p, may_move, sticky)
        p, c, b = _absorb(p, c, may_move, sticky)
        rep["strips"] += len(a) + len(b)
        rep["strip_area"] += sum(a) + sum(b)
        if not a and not b:
            break

    # ends: each lined up on its own, so a refused one does not cost the others
    for k in range(len(shared_lines(c, p))):
        for end in (0, -1):
            lines = shared_lines(c, p)
            if k >= len(lines):
                continue
            run = lines[k]
            E = run[end]
            other = run[-1 - end]
            near = sorted((math.dist(E, j), tuple(j)) for j in junctions if 1e-3 < math.dist(E, j) < SNAP)
            if any(math.dist(E, j) <= 1e-3 for j in junctions) or not near or LineString(run).length < 3 * SNAP:
                continue
            J = near[0][1]
            if math.dist(J, other) < SNAP:
                continue
            seq = run if end == -1 else run[::-1]
            line = LineString(seq)
            rest = shapely.ops.substring(line, 0, line.length - SNAP)
            new = list(rest.coords) + [J]
            land = shapely.union_all([c, p], grid_size=GRID)
            if not land.buffer(EPS).covers(LineString(new)):
                continue
            got = _recut(c, p, [x for i, x in enumerate(lines) if i != k] + [new])
            if got and same_sides(*got):
                c, p = got
                rep["lined_up"] += 1

    lines = shared_lines(c, p)
    land = shapely.union_all([c, p], grid_size=GRID)
    avoid = [(r, RIVER_CLEAR) for r in rivers] + [(b, RIVER_CLEAR) for b in blocks]

    def smoothed(run):
        out = []
        parts = _pieces(run, pin)
        for i, (pts, free) in enumerate(parts):
            ends = [e for e, there in ((0, i == 0), (-1, i == len(parts) - 1)) if there]
            q = smooth_line(pts, land, towns, avoid, ends) if free else pts
            out += q if not out else q[1:]
        return out

    new = [smoothed(run) for run in lines]
    got = _recut(c, p, new)
    if got and same_sides(*got):
        c, p = got
    else:                                     # one line at a time, keeping those that work
        for i in range(len(lines)):
            got = _recut(c, p, [new[j] if j == i else lines[j] for j in range(len(lines))])
            if got and same_sides(*got):
                c, p = got
                lines[i] = new[i]
    after = shared_lines(c, p)
    for nm, ls in (("before", before), ("after", after)):
        rep[f"bend_{nm}"] = max((sharpest_bend(x) for x in ls), default=0.0)
        rep[f"straight_{nm}"] = max((longest_straight(x) for x in ls), default=0.0)
        rep[f"corner_{nm}"] = smallest_corner(ls, land)
    return c, p, rep
