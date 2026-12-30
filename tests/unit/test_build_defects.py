"""
The build steps behind the Ya'rubid crash suspects (deep_dive 11.16), run on a small hand-made
startpos. Needs no game files, but does need the build dependencies (shapely).
"""
import sys
from pathlib import Path

import pytest

pytest.importorskip("shapely")
sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))

from shapely.geometry import box  # noqa: E402

import crash_suspects as cs  # noqa: E402
import reactivate_region as rr  # noqa: E402
import split_region as sr  # noqa: E402
from etwpc.io import esf_types as t  # noqa: E402
from etwpc.io.esf_types import ESFNode, ESFPrimitive  # noqa: E402

FIXED = 1 << 20


def p(v):
    tag = {bool: t.T_BOOL, int: t.T_U4, float: t.T_F4, str: t.T_UNICODE, list: t.T_U4_ARY, tuple: t.T_V2}[type(v)]
    return ESFPrimitive(tag, v)


def wrap(vals):
    return [v if isinstance(v, ESFNode) else p(v) for v in vals]


def rec(tag, *vals):
    return ESFNode(tag, children=wrap(vals))


def arr(tag, *items):
    return ESFNode(tag, type_tag=t.T_RECORD_ARY, children=[wrap(it) for it in items])


# ─── moving an area (the Musandam tip) ───────────────────────────────────────

JAWF, OMAN, GULF, PERSIA = 11, 12, 13, 14
NAMES = {JAWF: "jawf", OMAN: "oman", GULF: "gulf", PERSIA: "persia"}


def patrol_belief(ai, *entries):
    pt = lambda x, y, faced: [rec("CAI_BORDER_PATROL_POINT", int(x * FIXED), int(y * FIXED), faced)]
    return [rec("CAI_BORDER_PATROL_ANALYSIS", ai, arr("CAI_BORDER_PATROL_ANALYSIS_SPECIFIC_AREAS", *[
        [rec("CAI_BORDER_PATROL_ANALYSIS_AREA_SPECIFIC", ai, a, arr("POINTS", *[pt(*q) for q in pts]), 0, 0)]
        for a, pts in entries]))]


def tip_world():
    """Jawf's area 1 is a tip at (100, 100) beside Oman, with the gulf round it; Persia borders
    Jawf's mainland at the origin."""
    areas = {JAWF: [201, 202], OMAN: [203], GULF: [204], PERSIA: [205]}
    pairs = {101: (JAWF, OMAN), 102: (JAWF, GULF), 103: (OMAN, GULF), 104: (JAWF, PERSIA)}
    region = lambda ai: [0, 0, ai, rec("CAI_REGION", [34], areas[ai], 0, [], 0.0, 0.0, 0,
                                       [b for b, ab in pairs.items() if ai in ab], True, [], NAMES[ai], 0, 0)]
    settle = lambda n, x: [rec("REGION", n, 0, 0, 0, 0, rec("SETTLEMENT", rec(
        "SIEGEABLE_GARRISON_RESIDENCE", *[0] * 10, x * FIXED, 0, 0, 0, [])))]
    return rec(
        "ROOT",
        arr("CAI_WORLD_REGIONS", *[region(ai) for ai in NAMES]),
        arr("CAI_WORLD_REGION_HLCIS", *[[0, h, rec("CAI_REGION_HLCI", ai, 0, [k], 0, 0)]
                                        for ai, hs in areas.items() for k, h in enumerate(hs)]),
        arr("CAI_WORLD_REGION_BOUNDARIES", *[[0, b, rec("CAI_REGION_BOUNDARY", x, y, 1.0, 0)]
                                             for b, (x, y) in pairs.items()]),
        rec("CAI_INTERFACE", rec("CAI_BDI_POOL", arr(
            "CAI_BDI_POOL_BELIEFS",
            patrol_belief(JAWF, (0, [(0, 0, [PERSIA])]), (1, [(100, 100, [OMAN]), (101, 100, [GULF])])),
            patrol_belief(OMAN, (0, [(99, 100, [JAWF]), (90, 80, [GULF])])),
            patrol_belief(GULF, (0, [(102, 100, [JAWF]), (90, 79, [OMAN])])),
            patrol_belief(PERSIA, (0, [(1, 0, [JAWF])]))))),
        arr("REGIONS_ARRAY", settle("jawf", 5), settle("oman", 90), settle("persia", 1)),
        rec("CAMPAIGN_TRADE_MANAGER", arr("PORT_INDICES"), arr("SETTLEMENT_INDICES", ["persia", 1]),
            arr("TRADE_NODES", [(200.0, 0.0), 2]), arr("TRADE_ROUTES", [1, 2, [], 1.0])))


@pytest.fixture
def moved():
    sp = tip_world()
    info = {"si": 0, "di": 1, "ai": 1, "na": 1, "poly": box(99.5, 99.5, 101.5, 100.5),
            "names": list(NAMES.values()), "src_nb": {3}, "lost_nb": {1, 2}}
    sr.move_area_startpos(sp, {"src": "jawf", "dst": "oman"}, info)
    return sp


def test_moved_area_leaves_no_boundary_behind(moved):
    w = cs.World(moved)
    assert set(w.pairs) == {frozenset((OMAN, GULF)), frozenset((JAWF, PERSIA))}
    listed = {w.name(ai): cr.children[7].value for ai, cr in w.cai_region.items()}
    assert listed == {"jawf": [104], "oman": [103], "gulf": [103], "persia": [104]}


def test_moved_area_leaves_no_patrol_point_facing_the_old_owner(moved):
    assert cs.run(moved)["patrol-facing"] == []
    faced = {(ai, v) for ai, es in cs.World(moved).patrol() for _, fs in es for v in fs}
    assert (GULF, OMAN) in faced and (GULF, JAWF) not in faced
    assert (PERSIA, JAWF) in faced                       # the old owner's mainland keeps its own


def test_moved_area_makes_no_false_land_link(moved):
    """Rustaq was joined to Tabuk in the transport graph through the stale boundary."""
    rr.patch_trade_network(moved, ["jawf", "oman"])
    tm = rr.find(moved, "CAMPAIGN_TRADE_MANAGER")
    node = {it[0].value: it[1].value for it in rr.find(tm, "SETTLEMENT_INDICES").children}
    links = {frozenset((r[0].value, r[1].value)) for r in rr.find(tm, "TRADE_ROUTES").children}
    assert frozenset((node["jawf"], node["oman"])) not in links
    assert frozenset((node["jawf"], node["persia"])) in links


def test_boundary_only_the_tip_had_is_handed_over():
    sp = tip_world()
    b = rr.find(sp, "CAI_WORLD_REGION_BOUNDARIES")
    b.children = [it for it in b.children if it[1].value != 103]
    for it in rr.find(sp, "CAI_WORLD_REGIONS").children:
        lst = it[3].children[7]
        lst.value = [v for v in lst.value if v != 103]
    info = {"si": 0, "di": 1, "ai": 1, "na": 1, "poly": box(99.5, 99.5, 101.5, 100.5),
            "names": list(NAMES.values()), "src_nb": {3}, "lost_nb": {1, 2}}
    sr.move_area_startpos(sp, {"src": "jawf", "dst": "oman"}, info)
    w = cs.World(sp)
    assert frozenset((OMAN, GULF)) in w.pairs and frozenset((JAWF, GULF)) not in w.pairs
    assert w.cai_region[OMAN].children[7].value == [102] and w.cai_region[GULF].children[7].value == [102]


class StubMesh:
    """Two areas of region 0: the mainland touches region 3, the tip regions 1 and 2."""
    def __init__(self, areas):
        self._a = areas

    def areas(self, ri):
        return [[0] * 7 + [arr("OUTLINES", [nbs])] for nbs in self._a]

    @staticmethod
    def stored_runs(ol):
        return [[nb, 0, 0] for nb in ol[0].value]


def test_neighbours_lost_with_the_area():
    mainland, tip = [3 << 16, 0 << 16 | 1, sr.NONE], [1 << 16 | 2, 2 << 16]
    before = sr.region_neighbours(StubMesh([mainland, tip]), 0)
    after = sr.region_neighbours(StubMesh([mainland]), 0)
    assert (before, after, before - after) == ({1, 2, 3}, {3}, {1, 2})


# ─── cloning a settlement (Khiva from Persia) ────────────────────────────────

def clone_world():
    """Persia with an army (600 / AI 70) and an agent (700 / AI 71) in its capital, and Khiva dormant."""
    sgr = lambda sid, army=0, ags=(): rec("SIEGEABLE_GARRISON_RESIDENCE", rec("GARRISON_RESIDENCE", 5), sid,
                                          *[0] * 10, army, 0, list(ags))
    slot = lambda sid, key: rec("REGION_SLOT", sgr(sid), 0, sid, key, 0, 0, 0, 0)
    f = [0] * 41
    f[0], f[4], f[19], f[21] = "persia", 400, 5, 50
    f[1] = rec("POPULATION", rec("REGION_FACTORS", 0, 0, 0, 0, 0, arr("RELIGION_BREAKDOWN", ["rel_islamic", 1.0])), 1, 1, 1)
    f[3] = rec("REGION_SLOT_MANAGER", arr("SLOTS"), rec("ROAD", 0, slot(301, "road")), rec("FORTIFICATION", 0, slot(302, "fort")))
    f[5] = rec("SETTLEMENT", sgr(500, 600, [700]), rec("CAMPAIGN_LOCALISATION", "n"), 1, "k", 500, "k")
    f[20] = rec("LINE_OF_SIGHT", False)
    for i in (22, 23, 24, 25, 37):
        f[i] = ""
    f[26] = rec("REGION_RECRUITMENT_MANAGER", 0, 0, 800)
    f[31], f[32], f[35] = [1], [0], arr("FORTS")
    f[36], f[40] = arr("RESOURCES", ["global"]), rec("CAMPAIGN_LOCALISATION", "x")
    bslot = lambda ai, sid: [0, ai, [], [], 0, 0, rec("CAI_BUILDING_SLOT", sid, 0, 90)]
    cr = lambda ai, sett, name, rid: [rec("OWNED_INDIRECT", sett), 0, ai, rec(
        "CAI_REGION", [34], [], sett, [], 0.0, 0.0, 0, [], False, [], name, rid, 60)]
    return rec(
        "ROOT",
        arr("REGIONS_ARRAY", [rec("REGION", *f)]),
        arr("FACTION_ARRAY", [rec("FACTION", 0, 5, "safavids", arr("CHARACTER_ARRAY", [rec(
            "CHARACTER", 0, 0, 700, "Eastern_Scholar", 0, 0, 0, 500)]))]),
        rec("GOVERNORSHIP", 0, 50, [400]),
        arr("CAI_WORLD_REGIONS", cr(1, 90, "persia", 400), cr(2, 0, "khiva", 0)),
        arr("CAI_WORLD_SETTLEMENTS", [rec("OWNED_DIRECT", 6), rec("CAI_SITUATED", 0, 0, 1, [34], 13), 0, 90, [], [], 0, 0,
                                      rec("CAI_GARRISONABLE", 70, 0, [71]), rec("CAI_SETTLEMENT", [], 0, 500)]),
        arr("CAI_WORLD_BUILDING_SLOTS", bslot(80, 301), bslot(81, 302)),
        arr("CAI_WORLD_REGION_SLOTS"),
        arr("CAI_WORLD_FACTIONS", [0, 0, 6, rec("CAI_FACTION", [1], [], [], [], [], 0, 5)]),
        arr("CAI_WORLD_GOVERNORSHIPS", [0, 60, rec("CAI_GOVERNORSHIP", 50, 0, 0, [1])]),
        arr("CAI_WORLD_RESOURCE_MOBILES", [0, 0, 0, 70], [0, 0, 0, 71]))


def test_cloned_settlement_claims_no_army_or_agent():
    sp = clone_world()
    spec = rr.RegionSpec(
        name="khiva", theatre_flag=2, pf_grid=2, theatre_name="europe", template="persia", region_display="",
        settlement_key="settlement:khiva:khiva", settlement_display="", slot_map={}, donor_settlement_key="",
        owner_faction="safavids", emergent_nation="", rebels_name="", culture="", population=(1, 1, 1),
        colour=(0, 0, 0), religion=(("rel_islamic", 1.0),),
        slots=[rr.SlotSpec("khiva_road", "settlement_road", (0.0, 0.0)),
               rr.SlotSpec("khiva_fort", "settlement_fortification", (0.0, 0.0))])
    rr.patch_startpos(sp, spec, 1, 2, (0.0, 0.0), rr.IdPool(rr.all_ints(sp)), None)
    assert len(rr.find(sp, "REGIONS_ARRAY").children) == 2
    assert cs.run(sp)["shared-garrison"] == []
    assert cs.run(sp)["garrison-agents"] == []
