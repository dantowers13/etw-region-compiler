"""
Test the suspects for the Ya'rubid crash (deep_dive 11.15) on a startpos.esf or a save.

Read-only. check_factions.py covers what a build must satisfy; this looks at what it does not:

  patrol-areas     border patrol entries against the region's areas (one HLCI per area): areas with
                   no entry, entries for no area, an area listed twice
  patrol-facing    patrol points that face a region theirs shares no AI boundary with
  stale-boundary   AI boundaries (not strait crossings) that no patrol point on either side faces
  shared-garrison  an army or agent claimed by more than one settlement, slot or fort
  garrison-agents  agents listed in a settlement that do not name it back
  double-owner     an AI object in the BLOCK_OWNS of more than one owner, or twice in one
  ai-lists         AI mobiles listed by a faction, region, theatre or garrison that do not exist
  agent-state      fields set on an agent in a settlement that four in five such agents leave empty
  ai-area          settlements whose AI area (CAI_SITUATED [4]) is also a different region's

    python scripts/crash_suspects.py out/m1d_balance/startpos.esf \\
        --baseline data/campaigns/main/startpos_vanilla.esf --focus oman

With --baseline, what vanilla also has is counted but not listed: vanilla plays, so only the rest
is suspect. A finding is a lead, not a proof. --strict exits 1 if anything is listed or a check could
not run, to gate a build. --focus lists findings naming those regions first.
Saves (.empire_save) are the same format; compare one with the build it was started on.
"""

from __future__ import annotations

import argparse
import collections
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from etwpc.io.esf_reader import ESFReader  # noqa: E402
from etwpc.io.esf_types import ESFNode, ESFPrimitive  # noqa: E402

TAGS = {
    "CAI_WORLD_REGIONS", "CAI_WORLD_REGION_BOUNDARIES", "CAI_WORLD_SETTLEMENTS", "CAI_WORLD_FORTS",
    "CAI_WORLD_RESOURCE_MOBILES", "CAI_WORLD_FACTIONS", "CAI_WORLD_THEATRES", "CAI_BORDER_PATROL_ANALYSIS",
    "CAI_BDI_COMPONENT_BLOCK_OWNS", "REGIONS_ARRAY", "FACTION_ARRAY",
}


def kids(x):
    return x.children if isinstance(x, ESFNode) else x


def nodes(x, tag: str) -> list:
    """Every record with this tag at or below x, in file order."""
    out, st = [], [x]
    while st:
        y = st.pop()
        if isinstance(y, ESFPrimitive):
            continue
        if isinstance(y, ESFNode) and y.tag == tag:
            out.append(y)
        st.extend(reversed(kids(y)))
    return out


def sub(x, tag: str):
    return next((c for c in kids(x) if isinstance(c, ESFNode) and c.tag == tag), None)


class World:
    """The records the checks use, collected in one walk of the file."""

    def __init__(self, root):
        self.by_tag = collections.defaultdict(list)
        st = [root]
        while st:
            y = st.pop()
            if isinstance(y, ESFPrimitive):
                continue
            if isinstance(y, ESFNode) and y.tag in TAGS:
                self.by_tag[y.tag].append(y)
            st.extend(reversed(kids(y)))
        self.regions, self.n_areas = {}, {}         # region AI id -> name, -> number of areas
        self.cai_region = {}
        for it in self.items("CAI_WORLD_REGIONS"):
            cr, ai = sub(it, "CAI_REGION"), it[2].value
            self.regions[ai] = cr.children[10].value
            self.n_areas[ai] = len(cr.children[1].value)
            self.cai_region[ai] = cr
        self.pairs = {}                             # {region AI id, region AI id} -> strait crossing?
        for it in self.items("CAI_WORLD_REGION_BOUNDARIES"):
            b = sub(it, "CAI_REGION_BOUNDARY").children
            self.pairs[frozenset((b[0].value, b[1].value))] = bool(b[3].value)

    def items(self, tag: str) -> list:
        return [it for n in self.by_tag[tag] for it in n.children]

    def name(self, ai: int) -> str:
        return self.regions.get(ai, f"unknown region {ai}")

    def patrol(self):
        """(region AI id, [(area index, [faced region AI ids])]) per analysis."""
        for an in self.by_tag["CAI_BORDER_PATROL_ANALYSIS"]:
            entries = []
            for e in nodes(an, "CAI_BORDER_PATROL_ANALYSIS_AREA_SPECIFIC"):
                faced = [v for p in nodes(e, "CAI_BORDER_PATROL_POINT") for v in p.children[2].value]
                entries.append((e.children[1].value, faced))
            yield an.children[0].value, entries


def patrol_areas(w: World):
    for ai, entries in w.patrol():
        if ai not in w.regions:
            yield f"analysis for {w.name(ai)}"
            continue
        have, n = collections.Counter(a for a, _ in entries), w.n_areas[ai]
        missing = [a for a in range(n) if a not in have]
        beyond = sorted(a for a in have if a >= n)
        twice = sorted(a for a, c in have.items() if c > 1)
        if missing or beyond or twice:
            yield (f"{w.name(ai)}: {n} areas, entries for {sorted(have)}; no entry {missing}, "
                   f"no such area {beyond}, twice {twice}")


def patrol_facing(w: World):
    count = collections.Counter()
    for ai, entries in w.patrol():
        for _, faced in entries:
            count.update((ai, f) for f in faced if frozenset((ai, f)) not in w.pairs)
    for (a, f), n in sorted(count.items()):
        yield f"{w.name(a)} -> {w.name(f)}: {n} points, no boundary"


def stale_boundary(w: World):
    faced = {frozenset((ai, f)) for ai, entries in w.patrol() for _, fs in entries for f in fs}
    for pair, strait in w.pairs.items():
        if not strait and pair not in faced:
            yield " - ".join(sorted(w.name(a) for a in pair))


def _claims(w: World):
    """(kind, claimed id, claimant) for every army and agent named by a garrison."""
    for it in w.items("REGIONS_ARRAY"):
        R = sub(it, "REGION")
        for i, g in enumerate(nodes(R, "SIEGEABLE_GARRISON_RESIDENCE")):
            who = f"{R.children[0].value} residence {i}"
            if g.children[12].value:
                yield "army", g.children[12].value, who
            for c in g.children[14].value:
                yield "agent", c, who
    for tag in ("CAI_WORLD_SETTLEMENTS", "CAI_WORLD_FORTS"):
        for i, it in enumerate(w.items(tag)):
            g, s = sub(it, "CAI_GARRISONABLE"), sub(it, "CAI_SITUATED")
            if g is None:
                continue
            where = w.name(s.children[2].value) if s is not None else "?"
            who = f"{where} AI {'fort ' + str(i) if tag.endswith('FORTS') else 'settlement'}"
            if g.children[0].value:
                yield "AI army", g.children[0].value, who
            for m in g.children[2].value:
                yield "AI agent", m, who


def shared_garrison(w: World):
    claims = collections.defaultdict(list)
    for kind, v, who in _claims(w):
        claims[kind, v].append(who)
    for (kind, v), who in claims.items():
        if len(who) > 1:
            yield f"{kind} {v} claimed by {', '.join(who)}"


def garrison_agents(w: World):
    chars = {}
    for it in w.items("FACTION_ARRAY"):
        ca = sub(sub(it, "FACTION"), "CHARACTER_ARRAY")
        for c in ca.children if ca is not None else []:
            ch = sub(c, "CHARACTER").children
            chars[ch[2].value] = (ch[3].value, ch[7].value)
    for it in w.items("REGIONS_ARRAY"):
        R = sub(it, "REGION")
        g = sub(R.children[5], "SIEGEABLE_GARRISON_RESIDENCE").children
        for c in g[14].value:
            kind, home = chars.get(c, ("missing character", None))
            if home != g[1].value:
                yield f"{R.children[0].value} lists {kind} {c}, whose settlement is {home}"


def double_owner(w: World):
    owned = collections.Counter(it[0].value for it in w.items("CAI_BDI_COMPONENT_BLOCK_OWNS"))
    for v, n in owned.items():
        if n > 1:
            yield f"object {v} owned {n} times"


def ai_lists(w: World):
    mobiles = {it[3].value for it in w.items("CAI_WORLD_RESOURCE_MOBILES")}
    lists = [(f"faction {it[2].value}", sub(it, "CAI_FACTION").children[3].value)
             for it in w.items("CAI_WORLD_FACTIONS") if sub(it, "CAI_FACTION") is not None]
    lists += [(f"region {w.name(ai)}", cr.children[9].value) for ai, cr in w.cai_region.items()]
    lists += [(f"theatre {it[1].value}", sub(it, "THEATRE").children[1].value) for it in w.items("CAI_WORLD_THEATRES")]
    lists += [(who, [v]) for kind, v, who in _claims(w) if kind.startswith("AI")]
    for who, vals in lists:
        gone = sorted(set(vals) - mobiles)
        if gone:
            yield f"{who} lists missing mobiles {gone}"


def agent_state(w: World):
    """Morocco's assassin was copied out of the field (deep_dive 11.16): what a settlement's agents
    normally leave at 0 or empty but this one has set may be left over from there."""
    home = {}
    for it in w.items("REGIONS_ARRAY"):
        R = sub(it, "REGION")
        for c in sub(R.children[5], "SIEGEABLE_GARRISON_RESIDENCE").children[14].value:
            home[c] = R.children[0].value
    mobiles = {it[3].value: it for it in w.items("CAI_WORLD_RESOURCE_MOBILES")}
    recs = collections.defaultdict(list)            # record -> [(agent, its values)]
    values = lambda x: [c.value if isinstance(c, ESFPrimitive) else None for c in kids(x)]
    for it in w.items("FACTION_ARRAY"):
        ca = sub(sub(it, "FACTION"), "CHARACTER_ARRAY")
        for c in ca.children if ca is not None else []:
            ch = sub(c, "CHARACTER")
            if ch.children[2].value in home:
                recs["CHARACTER"].append((f"{home[ch.children[2].value]} {ch.children[3].value}", values(ch)))
                if isinstance(ch.children[0], ESFNode):
                    recs[ch.children[0].tag].append((recs["CHARACTER"][-1][0], values(ch.children[0])))
    for it in w.items("CAI_WORLD_SETTLEMENTS"):
        where = w.name(sub(it, "CAI_SITUATED").children[2].value)
        for m in sub(it, "CAI_GARRISONABLE").children[2].value:
            crm = sub(mobiles[m], "CAI_RESOURCE_MOBILE") if m in mobiles else None
            if crm is not None:
                recs["CAI_RESOURCE_MOBILE"].append((f"{where} agent", values(crm)))
    for tag, rows in recs.items():
        for i in range(max(len(v) for _, v in rows)):
            is_set = [who for who, v in rows if i < len(v) and v[i]]
            if is_set and len(is_set) <= len(rows) / 5:
                for who in is_set:
                    yield f"{who}: {tag} [{i}] is set"


def ai_area(w: World):
    by = collections.defaultdict(set)
    for it in w.items("CAI_WORLD_SETTLEMENTS"):
        s = sub(it, "CAI_SITUATED").children
        by[s[4].value].add(w.name(s[2].value))
    for a, names in sorted(by.items()):
        if len(names) > 1:
            yield f"area {a}: {', '.join(sorted(names))}"


CHECKS = {f.__name__.replace("_", "-"): f for f in (
    patrol_areas, patrol_facing, stale_boundary, shared_garrison, garrison_agents, double_owner, ai_lists, agent_state, ai_area)}


def run(root) -> dict[str, list[str] | str]:
    """Findings per check, or the error text of a check that could not read this file."""
    w, out = World(root), {}
    for name, f in CHECKS.items():
        try:
            out[name] = list(f(w))
        except (AttributeError, IndexError, TypeError) as e:
            out[name] = f"{type(e).__name__}: {e}"
    return out


def report(found: dict, base: dict | None, focus: list[str], limit: int) -> list[str]:
    lines = []
    for name, got in found.items():
        if isinstance(got, str):
            lines.append(f"\n{name}: COULD NOT RUN ({got})")
            continue
        known = base.get(name) if base else None
        if base and isinstance(known, str):
            lines.append(f"\n{name}: {len(got)} found; the baseline COULD NOT RUN ({known})")
            new = got
        else:
            new = [x for x in got if x not in set(known or [])]
            lines.append(f"\n{name}: {len(new)} found" + (f" beyond the baseline ({len(got) - len(new)} in both, "
                                                         f"{len(known)} in the baseline)" if base else ""))
        new = sorted(new, key=lambda x: not any(f in x for f in focus))      # stable: focus first
        lines += [f"  {x}" for x in new[:limit]]
        if len(new) > limit:
            lines.append(f"  ... and {len(new) - limit} more (--limit)")
    return lines


def suspicious(found: dict, base: dict | None) -> bool:
    """Whether any check failed to run or found something the baseline lacks."""
    known = {k: set(v) for k, v in (base or {}).items() if not isinstance(v, str)}
    return any(isinstance(got, str) or set(got) - known.get(name, set()) for name, got in found.items())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", type=Path, help="startpos.esf or .empire_save")
    ap.add_argument("--baseline", type=Path, help="a file that plays (vanilla startpos, or the save's own build)")
    ap.add_argument("--focus", nargs="*", default=["oman"], help="region names to list first")
    ap.add_argument("--limit", type=int, default=25, help="findings listed per check")
    ap.add_argument("--strict", action="store_true", help="exit 1 on any finding (beyond the baseline)")
    a = ap.parse_args()
    found = run(ESFReader(a.file).read_root())
    base = run(ESFReader(a.baseline).read_root()) if a.baseline else None
    print(f"{a.file}" + (f" against {a.baseline}" if a.baseline else ""))
    print("\n".join(report(found, base, a.focus, a.limit)))
    if a.strict and suspicious(found, base):
        sys.exit(1)


if __name__ == "__main__":
    main()
