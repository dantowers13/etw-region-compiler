"""
Tidied split borders (deep_dive 12.1), alone and through the real build steps on a made-up
Arabia: regions.esf and startpos.esf are hand-made, pathfinding is not covered. Needs no game
files.
"""
import math
import random
import struct
import sys
from pathlib import Path

import pytest

pytest.importorskip("shapely")
sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))

from shapely.geometry import LineString, Point, Polygon, box  # noqa: E402
from shapely.geometry.polygon import orient  # noqa: E402
from shapely.ops import polygonize, unary_union  # noqa: E402

import crash_suspects as cs  # noqa: E402
import reactivate_region as rr  # noqa: E402
import split_region as sr  # noqa: E402
from etwpc.compiler import tidy  # noqa: E402
from etwpc.compiler.mesh import NONE, Mesh  # noqa: E402
from etwpc.io import esf_types as t  # noqa: E402
from etwpc.io.esf_types import ESFNode, ESFPrimitive  # noqa: E402

FIXED = 1 << 20

# ─── the geometry alone ──────────────────────────────────────────────────────


def cut(land, side, **kw):
    c, p, _ = sr.plan_split(land, {}, Polygon(), side)
    return c, p, tidy.tidy_split(c, p, **kw)


def assert_partition(land, c, p):
    assert c.is_valid and p.is_valid
    assert c.intersection(p).area < 1e-6
    assert c.area + p.area == pytest.approx(land.area, abs=1e-3)


def test_corner_is_rounded_and_ruler_lines_bend():
    land = box(0, 0, 60, 40)
    c0, p0, (c, p, rep) = cut(land, Polygon([(-1, -1), (30, -1), (30, 25), (-1, 25)]))
    assert_partition(land, c, p)
    assert rep["bend_before"] > 80 and rep["bend_after"] < 50
    assert rep["straight_before"] > 24 and rep["straight_after"] < 12
    assert c.hausdorff_distance(c0) < 3                      # still the border that was drawn


@pytest.mark.parametrize("side", [
    Polygon([(-1, 15), (40, 20), (-1, 27)]),                         # a pointed panhandle
    Polygon([(-1, -1), (55, -1), (-1, 18)]),                         # runs into the coast at 19 degrees
    Polygon([(15, 41), (22, 8), (28, 41)]),                          # a narrow wedge
    Polygon([(-1, 5), (45, 5), (20, 25), (45, 30), (-1, 32)]),       # a sharp notch
])
def test_no_corner_is_sharper_than_45_degrees(side):
    land = box(0, 0, 60, 40)
    c0, p0, (c, p, rep) = cut(land, side)
    assert_partition(land, c, p)
    assert rep["corner_before"] < 45 <= rep["corner_after"]
    assert tidy.smallest_corner(tidy.shared_lines(c0, p0), land) == pytest.approx(rep["corner_before"])


def test_same_input_gives_the_same_border():
    land, side = box(0, 0, 60, 40), Polygon([(-1, -1), (30, -1), (30, 25), (-1, 25)])
    assert cut(land, side)[2][0].equals_exact(cut(land, side)[2][0], 0)


def test_panhandle_and_leftover_strip_are_absorbed():
    land = box(0, 0, 60, 40)
    # the child has a 2-wide, 12-long panhandle; the parent keeps a 1-wide strip up the west side
    side = unary_union([box(1, 10, 25, 30), box(24, 19, 37, 21)])
    side = unary_union([side, box(1, -1, 25, 11)])
    _, _, (c, p, rep) = cut(land, side)
    assert_partition(land, c, p)
    assert rep["strips"] >= 2
    assert not c.covers(Point(34, 20)) and c.covers(Point(0.5, 15))
    for g in (c, p):
        assert max((x.length / 2 for x in tidy._thin(g, 2.0)), default=0) < 3


def test_strip_with_a_town_stays():
    land = box(0, 0, 60, 40)
    side = unary_union([box(-1, -1, 25, 30), box(24, 19, 37, 21)])
    _, _, (c, p, _) = cut(land, side, towns=[(34, 20)])
    assert_partition(land, c, p)
    assert c.covers(Point(34, 20))


def test_towns_and_rivers_keep_their_side():
    land = box(0, 0, 60, 40)
    towns = [(29.4, 10), (30.5, 15), (15, 25.4), (28.9, 24.1)]
    river = Polygon([(20, 24), (24, 24), (24, 24.6), (20, 24.6)])
    c0, _, (c, p, _) = cut(land, Polygon([(-1, -1), (30, -1), (30, 25), (-1, 25)]), towns=towns, rivers=[river])
    assert_partition(land, c, p)
    assert [c.covers(Point(q)) for q in towns] == [c0.covers(Point(q)) for q in towns] == [True, False, False, True]
    assert min(c.intersection(river).area, p.intersection(river).area) < 1e-6


def test_end_is_lined_up_with_an_existing_border():
    land = Polygon([(0, 0), (30, 0), (30.8, 0), (60, 0), (60, 40), (0, 40)])
    _, _, (c, p, rep) = cut(land, box(-1, -1, 30, 41), junctions=[(30.8, 0)])
    assert_partition(land, c, p)
    assert rep["lined_up"] == 1
    ends = [q for run in tidy.shared_lines(c, p) for q in (run[0], run[-1])]
    assert (30.8, 0) in ends


def test_grid_edge_stays_straight():
    land = box(0, 0, 60, 40)
    pin = LineString([(-100, 10), (100, 10)])
    _, _, (c, p, _) = cut(land, box(20, 10, 61, 41), pin=pin, blocks=[box(-100, -100, 100, 10)])
    assert_partition(land, c, p)
    assert c.bounds[1] == pytest.approx(10, abs=1e-3)


# ─── a made-up Arabia through the build steps ─────────────────────────────────

def pr(v):
    tag = {bool: t.T_BOOL, int: t.T_U4, float: t.T_F4, str: t.T_UNICODE, list: t.T_U4_ARY, tuple: t.T_V2}[type(v)]
    return ESFPrimitive(tag, v)


def wrap(vals):
    return [v if isinstance(v, ESFNode) else pr(v) for v in vals]


def rec(tag, *vals):
    return ESFNode(tag, children=wrap(vals))


def arr(tag, *items):
    return ESFNode(tag, type_tag=t.T_RECORD_ARY, children=[wrap(it) for it in items])


TIP = (400.5, 186.3)
ARABIA = Polygon([(262, 195), (268, 170), (282, 141), (300, 128), (370, 122), (428, 150), (412, 172), (402, 185),
                  (399, 185), (385, 168), (370, 186), (355, 190), (346, 199), (330, 202), (290, 200)])
MESO = Polygon([(346, 199), (350, 225), (290, 230), (300, 214), (330, 202)])
JAWF = Polygon([(262, 195), (290, 200), (330, 202), (300, 214), (290, 230), (255, 230)])
TIP_POLY = Polygon([(402, 185), (402, 188), (399, 188), (399, 185)])
NAMES = ["arabia", "wilderness_arabia", "mesopotamia", "west_sea", "gulf", "central_italy", "all"]
VOID = {"arabia", "all"}


def world_areas():
    frame = box(230, 110, 450, 240)
    land = unary_union([ARABIA, MESO, JAWF, TIP_POLY])
    sea = frame.difference(land).difference(LineString([(320, 100), (320, 250)]).buffer(1e-9))
    halves = sorted((g for g in sea.geoms if g.area > 1), key=lambda g: g.centroid.x)
    island = box(236, 114, 240, 118)                          # the dormant template, off the west coast
    return {"arabia": [ARABIA], "wilderness_arabia": [JAWF, TIP_POLY], "mesopotamia": [MESO], "west_sea": [halves[0]],
            "gulf": [halves[1]], "central_italy": [island], "all": []}


def regions_root():
    """A regions.esf tree with the parts Mesh reads: vertices, areas, one quadtree leaf."""
    areas = world_areas()
    index, xy = {}, []

    def vid(q):
        k = (round(q[0], 4), round(q[1], 4))
        if k not in index:
            index[k] = len(xy)
            xy.append(k)
        return index[k]

    rings = {(n, k): [vid(q) for q in list(orient(a, 1.0).exterior.coords)[:-1]] for n in NAMES
             for k, a in enumerate(areas[n])}
    # shared vertices: put every vertex lying on another ring's edge into it
    for key, vs in rings.items():
        out = []
        for a, b in Mesh.edges(vs, True):
            seg = LineString([xy[a], xy[b]])
            on = [i for i, q in enumerate(xy) if i not in (a, b) and seg.distance(Point(q)) < 1e-6]
            out += [a] + sorted(on, key=lambda i: math.dist(xy[a], xy[i]))
        rings[key] = out
    vprim = ESFPrimitive(t.T_V2_ARY, None, struct.pack(f"<{2 * len(xy)}f", *[c for q in xy for c in q]))
    regs = []
    for n in NAMES:
        items = [[False, False, n not in VOID, (0.0, 0.0), (0.0, 0.0), 0, rec("faces", [0, 0, 0]),
                  arr("outlines", [True, (0.0, 0.0), (0.0, 0.0), rings[n, k], arr("connectivity", [0, 0, 0])]), 0, 0]
                 for k in range(len(areas[n]))]
        kind = "sea" if n in ("west_sea", "gulf") else "river" if n == "all" else "land"
        regs.append([n, kind, (0.0, 0.0), (0.0, 0.0), arr("areas", *items), 0])
    leaf = rec("cell", (230.0, 110.0), NONE, [])
    root = rec("ROOT", 0, 0, 0, rec("region_data", rec("vertices", 0), 0, 0, arr("regions", *regs)), 0, 0,
               rec("query_info", 0, 0, rec("quadtree", rec("node", (230.0, 110.0), (450.0, 240.0), leaf))))
    root.children[3].children[0].children = [vprim]
    m = Mesh(root)
    own = m.owner_map()
    segs, seen = [], set()
    for ri, ai, ol in m.outlines():
        vs = list(ol[3].value)
        m.set_outline(ol, vs)
        m.write_runs(ol, m.runs(vs, True, own))
        for a, b in Mesh.edges(vs, True):
            if frozenset((a, b)) not in seen:
                seen.add(frozenset((a, b)))
                segs += [a, b, own.get((b, a), NONE), own.get((a, b), NONE)]
    leaf.children[2].value = segs
    for ri in range(len(NAMES)):
        for k, a in enumerate(m.areas(ri)):
            m.set_area_bbox(a)
            a[6].children[0].value = m.triangulate(m.area_polygon(ri, k))
    return root


def geo_pairs(root):
    """Pairs of land / sea regions whose outlines share an edge, void Arabia left out."""
    m = Mesh(root)
    own, out = m.owner_map(), set()
    for (a, b), o in own.items():
        x = own.get((b, a))
        if x is not None and x >> 16 != o >> 16:
            out.add(frozenset((m.name(o >> 16), m.name(x >> 16))))
    return {q for q in out if not q & VOID}


def startpos_root(root):
    m = Mesh(root)
    ai = {n: 1000 + i for i, n in enumerate(NAMES)}
    pairs = {5000 + i: tuple(sorted(q)) for i, q in enumerate(sorted(geo_pairs(root), key=sorted))}
    ends = {n: [b for b, q in pairs.items() if n in q] for n in NAMES}
    hl = {n: [2000 + 10 * i + k for k in range(len(m.areas(i)))] for i, n in enumerate(NAMES)}
    region = lambda n: [rec("OWNED_INDIRECT", 0), 0, ai[n], [], [], 0, 0, rec(
        "CAI_REGION", [34], hl[n], 0, [], 0.0, 0.0, 0, ends[n], bool(ends[n]), [], n, 0, 0)] + [0] * 13 + [[]]
    own = m.owner_map()

    def points(n, k):
        """A point 0.6 inside every 3 units of an area's edge, facing whoever is across."""
        poly, out = m.area_polygon(NAMES.index(n), k), []
        vs = list(m.areas(NAMES.index(n))[k][7].children[0][3].value)
        for a, b in Mesh.edges(vs, True):
            o = own.get((b, a))
            if o is None or NAMES[o >> 16] in VOID or NAMES[o >> 16] == n:
                continue
            seg = LineString([m.V(a), m.V(b)])
            for j in range(max(1, int(seg.length // 3))):
                q = seg.interpolate(3.0 * j + 1)
                for dx, dy in ((0.6, 0), (-0.6, 0), (0, 0.6), (0, -0.6)):
                    if poly.contains(Point(q.x + dx, q.y + dy)):
                        out.append([rec("CAI_BORDER_PATROL_POINT", int((q.x + dx) * FIXED), int((q.y + dy) * FIXED),
                                        [ai[NAMES[o >> 16]]])])
                        break
        return out

    beliefs = []
    for i, n in enumerate(NAMES):
        es = [] if n in VOID or n == "central_italy" else [
            [rec("CAI_BORDER_PATROL_ANALYSIS_AREA_SPECIFIC", ai[n], k, arr("POINTS", *points(n, k)), 0, 0)]
            for k in range(len(m.areas(i)))]
        beliefs.append([146, 0, 3000 + i] + [0] * 7 + [[11, i], rec("CAI_BORDER_PATROL_ANALYSIS", ai[n], arr(
            "CAI_BORDER_PATROL_ANALYSIS_SPECIFIC_AREAS", *es))])
    ids = [3000 + i for i in range(len(NAMES))]
    desire = [0, 0, 11] + [0] * 12 + [arr("CAI_BDI_COMPONENT_BLOCK_OWNS", *[[b] for b in ids]),
                                       rec("CAI_ANALYSER", ids, [v for n, b in zip(NAMES, ids) for v in (ai[n], b)]),
                                       len(ids), 0, ids]
    return rec(
        "ROOT", arr("CAI_WORLD_REGIONS", *[region(n) for n in NAMES]),
        arr("CAI_WORLD_REGION_HLCIS", *[[0, h, rec("CAI_REGION_HLCI", ai[n], 0, [k], 0, 0)]
                                        for n in NAMES for k, h in enumerate(hl[n])]),
        arr("CAI_WORLD_REGION_BOUNDARIES", *[[0, b, rec("CAI_REGION_BOUNDARY", ai[x], ai[y], 1.0, 0)]
                                             for b, (x, y) in pairs.items()]),
        arr("CAI_WORLD_THEATRES", [0, 34, rec("THEATRE", 0, 0, 0, list(ai.values()))]),
        rec("CAI_INTERFACE", rec("CAI_BDI_POOL", arr("CAI_BDI_POOL_BELIEFS", *beliefs),
                                 arr("CAI_BDI_POOL_DESIRES", desire))))


@pytest.fixture(scope="module", params=[True, False], ids=["tidied", "as-drawn"])
def arabia(request):
    """Batch 3 as the build runs it: four splits, then the Musandam tip's move."""
    root = regions_root()
    sp = startpos_root(root)
    ids = rr.IdPool(rr.all_ints(sp))
    for name in sr.BATCH3:
        spec = sr.SPLITS[name]
        if "src" in spec:
            sr.move_area_startpos(sp, spec, sr.move_area_regions_esf(root, spec))
        else:
            sr.split_startpos(sp, spec, sr.split_regions_esf(root, spec, tidy=request.param), ids)
    return root, sp, request.param


def test_regions_still_cover_the_land_once(arabia):
    root, _, _ = arabia
    m = Mesh(root)
    land = [unary_union([m.area_polygon(i, k) for k in range(len(m.areas(i)))]) for i in range(len(m.regs))
            if m.regs[i][1].value == "land" and m.name(i) != "central_italy"]
    whole = unary_union([ARABIA, MESO, JAWF, TIP_POLY])
    assert unary_union(land).symmetric_difference(whole).area < 1e-2
    assert sum(g.area for g in land) == pytest.approx(whole.area, abs=1e-2)


def test_stored_neighbours_and_quadtree_match_the_shapes(arabia):
    m = Mesh(arabia[0])
    own = m.owner_map()
    for ri, ai, ol in m.outlines():
        assert m.stored_runs(ol) == m.runs(list(ol[3].value), ol[0].value, own), (m.name(ri), ai)
    (_, _, cell), = m.leaves()
    segs = list(cell.children[2].value)
    stored = {frozenset(segs[i:i + 2]) for i in range(0, len(segs), 4)}
    assert stored == {frozenset(e) for e in own}
    for i in range(0, len(segs), 4):
        a, b, A, B = segs[i:i + 4]
        assert (A, B) == (own.get((b, a), NONE), own.get((a, b), NONE))


def test_ai_borders_match_the_shapes(arabia):
    root, sp, _ = arabia
    w = cs.World(sp)
    pairs = {frozenset(w.name(a) for a in q) for q in w.pairs}
    assert pairs == geo_pairs(root)
    assert frozenset(("oman", "wilderness_arabia")) not in pairs
    for ai, cr in w.cai_region.items():
        listed = {b for b in cr.children[7].value}
        assert listed == {it[1].value for it in w.items("CAI_WORLD_REGION_BOUNDARIES")
                          if ai in [c.value for c in cs.sub(it, "CAI_REGION_BOUNDARY").children[:2]]}


def test_patrol_points_match_the_shapes(arabia):
    root, sp, tidied = arabia
    found = cs.run(sp)
    if tidied:
        assert found["patrol-facing"] == []
    m, w = Mesh(root), cs.World(sp)
    shape = {m.name(i): unary_union([m.area_polygon(i, k) for k in range(len(m.areas(i)))]) for i in range(len(m.regs))}
    for an in w.by_tag["CAI_BORDER_PATROL_ANALYSIS"]:
        for pt in sr.find_all_points(an):
            q = Point(pt.children[0].value / FIXED, pt.children[1].value / FIXED)
            assert shape[w.name(an.children[0].value)].distance(q) < 1.0, w.name(an.children[0].value)


def test_every_town_is_in_its_region(arabia):
    m = Mesh(arabia[0])
    names = [m.name(i) for i in range(len(m.regs))]
    for n in ("hejaz", "najd", "al_hasa", "oman"):
        poly = m.area_polygon(names.index(n), 0)
        assert poly.covers(Point(sr.SPLITS[n]["child_side"]))


def test_arabian_borders_are_playable(arabia):
    root, _, tidied = arabia
    if not tidied:
        pytest.skip("the old borders")
    m = Mesh(root)
    names = [m.name(i) for i in range(len(m.regs))]
    for a, b in (("hejaz", "najd"), ("al_hasa", "najd"), ("oman", "al_hasa")):
        A, B = (m.area_polygon(names.index(x), 0) for x in (a, b))
        for run in tidy.shared_lines(A, B):
            assert tidy.longest_straight(run) < 12 and tidy.sharpest_bend(run) < 60


def test_absorbed_strip_takes_its_borders_with_it():
    """A third region drawn 1 unit off Hejaz's border: Najd's leftover strip between the two goes
    to it, so Najd stops bordering Hejaz in the AI's records and in every patrol point."""
    root = regions_root()
    sp = startpos_root(root)
    ids = rr.IdPool(rr.all_ints(sp))
    qasim = dict(parent="najd", child="qasim", child_side=(312.0, 172.0), region=[
        (282, 201), (290, 190), (293, 176), (296, 162), (299, 150), (301, 138), (325, 138), (325, 206), (282, 206)])
    for spec in (sr.SPLITS["najd"], sr.SPLITS["hejaz"], qasim):
        sr.split_startpos(sp, spec, sr.split_regions_esf(root, spec), ids)
    w = cs.World(sp)
    pairs = {frozenset(w.name(a) for a in q) for q in w.pairs}
    assert pairs == geo_pairs(root)
    assert frozenset(("qasim", "hejaz")) in pairs and frozenset(("najd", "hejaz")) not in pairs
    assert cs.run(sp)["patrol-facing"] == []


# 146 and 212 end the new border just off Hejaz's corner: without settle_faces Hejaz's patrol
# points go on facing a region it no longer borders
@pytest.mark.parametrize("seed", [146, 212, *range(8)])
def test_random_splits_keep_every_record_in_step(seed):
    r = random.Random(seed)
    cx, cy, n = r.uniform(300, 345), r.uniform(150, 195), r.randint(4, 9)
    region = [(cx + r.uniform(6, 45) * math.cos(6.283 * i / n), cy + r.uniform(6, 30) * math.sin(6.283 * i / n))
              for i in range(n)]
    root = regions_root()
    sp = startpos_root(root)
    ids = rr.IdPool(rr.all_ints(sp))
    child = dict(parent="najd", child="child", child_side=(cx, cy), region=region)
    for spec in (sr.SPLITS["najd"], sr.SPLITS["hejaz"], child):
        sr.split_startpos(sp, spec, sr.split_regions_esf(root, spec), ids)
    w = cs.World(sp)
    assert {frozenset(w.name(a) for a in q) for q in w.pairs} == geo_pairs(root)
    assert cs.run(sp)["patrol-facing"] == []
    m = Mesh(root)
    own = m.owner_map()
    assert all(m.stored_runs(ol) == m.runs(list(ol[3].value), True, own) for _, _, ol in m.outlines())
