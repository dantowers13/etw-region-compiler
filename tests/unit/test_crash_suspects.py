"""crash_suspects.py on a small hand-made world: each defect is found, a clean world is silent."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))

import crash_suspects as cs  # noqa: E402
from etwpc.io.esf_types import ESFNode, ESFPrimitive  # noqa: E402


def p(v):
    return ESFPrimitive(0, v)


def rec(tag, *vals):
    return ESFNode(tag, children=[v if isinstance(v, (ESFNode, list)) and not _plain(v) else p(v) for v in vals])


def _plain(v):
    return isinstance(v, list) and all(isinstance(e, int) for e in v)


def arr(tag, *items):
    return ESFNode(tag, type_tag=0x81, children=[[v if isinstance(v, ESFNode) else p(v) for v in it] for it in items])


def world(areas=(1, 1), patrol=None, pairs=((1, 2, 0),), army2=0, agents2=(), agent_home=501, owns=((9,), (8,)),
          area2=21):
    """Regions 1 'oman' and 2 'jawf', settlements 501 / 502; agent 700 (AI mobile 71) sits in oman."""
    patrol = patrol or {1: [(0, [2])], 2: [(0, [1])]}
    names = {1: "oman", 2: "jawf"}
    sgr = lambda sid, army, ags: rec("SIEGEABLE_GARRISON_RESIDENCE", 0, sid, *[0] * 10, army, 0, list(ags))
    region = lambda n, sid, army, ags: [rec("REGION", n, 0, 0, 0, 0, rec("SETTLEMENT", sgr(sid, army, ags)))]
    entry = lambda ai, a, faced: [rec("CAI_BORDER_PATROL_ANALYSIS_AREA_SPECIFIC", ai, a, arr(
        "PATROL_POINTS", [rec("CAI_BORDER_PATROL_POINT", 0, 0, list(faced))]))]
    sett = lambda ai, sid, army, ags, area: [
        rec("OWNED_DIRECT", 5), rec("CAI_SITUATED", 0, 0, ai, [34], area), 0, sid,
        rec("CAI_GARRISONABLE", army, 0, list(ags))]
    return rec(
        "ROOT",
        arr("REGIONS_ARRAY", region("oman", 501, 600, [700]), region("jawf", 502, army2, agents2)),
        arr("FACTION_ARRAY", [rec("FACTION", arr("CHARACTER_ARRAY", [rec(
            "CHARACTER", 0, 0, 700, "assassin", 0, 0, 0, agent_home)]))]),
        arr("CAI_WORLD_REGIONS", *[
            [0, 0, ai, rec("CAI_REGION", [34], list(range(n)), *[0] * 7, [70, 71] if ai == 1 else [], names[ai])]
            for ai, n in zip((1, 2), areas)]),
        arr("CAI_WORLD_REGION_BOUNDARIES", *[[0, i, rec("CAI_REGION_BOUNDARY", a, b, 1, s)]
                                             for i, (a, b, s) in enumerate(pairs)]),
        *[rec("CAI_BORDER_PATROL_ANALYSIS", ai, arr("CAI_BORDER_PATROL_ANALYSIS_SPECIFIC_AREAS",
                                                    *[entry(ai, a, f) for a, f in es])) for ai, es in patrol.items()],
        arr("CAI_WORLD_SETTLEMENTS", sett(1, 91, 70, [71], 20),
            sett(2, 92, 70 if army2 else 0, [71] if agents2 else [], area2)),
        arr("CAI_WORLD_RESOURCE_MOBILES", [0, 0, 0, 70], [0, 0, 0, 71]),
        arr("CAI_WORLD_FACTIONS", [0, 0, 5, rec("CAI_FACTION", [], [], [], [70, 71])]),
        arr("CAI_WORLD_THEATRES", [0, 34, rec("THEATRE", 0, [70, 71])]),
        *[arr("CAI_BDI_COMPONENT_BLOCK_OWNS", *[[v] for v in o]) for o in owns],
    )


def test_clean_world_is_silent():
    assert cs.run(world()) == {name: [] for name in cs.CHECKS}


@pytest.mark.parametrize("check, change, text", [
    ("patrol-areas", {"areas": (4, 1), "patrol": {1: [(0, [2]), (3, [2])], 2: [(0, [1])]}}, "no entry [1, 2]"),
    ("patrol-areas", {"patrol": {1: [(0, [2]), (1, [2])], 2: [(0, [1])]}}, "no such area [1]"),
    ("patrol-facing", {"pairs": ()}, "oman -> jawf: 1 points"),
    ("stale-boundary", {"patrol": {1: [(0, [])], 2: [(0, [])]}}, "jawf - oman"),
    ("shared-garrison", {"army2": 600}, "army 600 claimed by oman residence 0, jawf residence 0"),
    ("shared-garrison", {"agents2": (700,)}, "agent 700 claimed by"),
    ("garrison-agents", {"agent_home": 0}, "oman lists assassin 700"),
    ("double-owner", {"owns": ((9,), (9,))}, "object 9 owned 2 times"),
    ("ai-area", {"area2": 20}, "area 20: jawf, oman"),
])
def test_defect_is_found(check, change, text):
    assert any(text in x for x in cs.run(world(**change))[check])


def test_agent_state_flags_the_odd_one_out():
    """Six agents in settlements, one of them still carrying a field value the others leave at 0."""
    char = lambda cid, field: [rec("CHARACTER", 0, 0, cid, "assassin", field, 0, 0, 500 + cid)]
    region = lambda cid: [rec("REGION", f"r{cid}", 0, 0, 0, 0, rec("SETTLEMENT", rec(
        "SIEGEABLE_GARRISON_RESIDENCE", 0, 500 + cid, *[0] * 12, [cid])))]
    root = rec("ROOT", arr("REGIONS_ARRAY", *[region(c) for c in range(1, 7)]),
               arr("FACTION_ARRAY", [rec("FACTION", arr("CHARACTER_ARRAY", *[
                   char(c, 9 if c == 4 else 0) for c in range(1, 7)]))]))
    assert cs.run(root)["agent-state"] == ["r4 assassin: CHARACTER [4] is set"]


def test_strict_gate():
    clean = {"a": ["old"], "b": []}
    assert not cs.suspicious(clean, {"a": ["old"], "b": []})
    assert cs.suspicious(clean, None) and cs.suspicious({"a": "IndexError"}, clean)


def test_missing_mobile_is_found():
    w = world()
    cs.nodes(w, "CAI_WORLD_RESOURCE_MOBILES")[0].children.pop()
    assert any("faction 5 lists missing mobiles [71]" in x for x in cs.run(w)["ai-lists"])


def test_strait_crossing_is_not_stale():
    w = world(patrol={1: [(0, [])], 2: [(0, [])]}, pairs=((1, 2, 1),))
    assert cs.run(w)["stale-boundary"] == []


def test_report_hides_baseline_and_flags_unreadable():
    found = {"a": ["jawf x", "oman y", "old"], "b": "IndexError: z"}
    text = "\n".join(cs.report(found, {"a": ["old"], "b": []}, ["oman"], 25))
    assert "2 found beyond the baseline (1 in both, 1 in the baseline)" in text
    assert text.index("oman y") < text.index("jawf x") and "  old" not in text
    assert "b: COULD NOT RUN" in text
