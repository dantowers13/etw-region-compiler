"""
Structural checks of a build made by add_faction.py (deep_dive 11.4): per-faction structure sizes,
relationships both ways, one AI record / manager / five global beliefs per AI faction, every
diplomatic analysis listing every other AI faction, no AI pool object defined twice, every AI owner
link ((owner, slot) in [10] matching the owner's BLOCK_OWNS), analysers, and the DB tables.

    python scripts/check_factions.py out/m0_wallachia
"""
import sys, collections
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from add_faction import find_fast, find_all_fast, sub, faction_key_index, read_pack, factions_rows, junction_rows, rstr
from etwpc.io.esf_reader import ESFReader
from etwpc.io.esf_types import ESFNode, ESFPrimitive
d = Path(sys.argv[1]); root = ESFReader(d / "startpos.esf").read_root()
ok = True
def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg); ok &= bool(cond)
fa = find_fast(root, "FACTION_ARRAY"); n = len(fa.children)
fids, keys = [], []
for it in fa.children:
    F = sub(it, "FACTION"); k = faction_key_index(F); fids.append(F.children[k - 1].value); keys.append(F.children[k].value)
check(len(set(fids)) == n and len(set(keys)) == n, f"{n} factions, ids and keys unique")
setup_keys = [find_fast(sub(it, "FACTION"), "CAMPAIGN_PLAYER_SETUP").children[2].value for it in fa.children]
check(setup_keys == keys, f"every FACTION's CAMPAIGN_PLAYER_SETUP names its own key ({sum(a != b for a, b in zip(setup_keys, keys))} wrong)")
for tag, want in (("SPYING_ARRAY", n), ("FACTION_INFOS", n), ("CAI_WORLD_TECHNOLOGY_TREES", n), ("DOMESTIC_TRADE_ROUTES", n),
                  ("INTERNATIONAL_TRADE_ROUTES", n), ("CAI_WORLD_FACTIONS", n + 1), ("CAI_INTERFACE_MANAGERS", n + 1)):
    check(len(find_fast(root, tag).children) == want, f"{tag} has {want}")
for nd in find_all_fast(root, {"PLAYERS_ARRAY"})["PLAYERS_ARRAY"]:
    check(len(nd.children) == n, f"PLAYERS_ARRAY has {n}")
fset = set(fids)
bad = 0
for it, fid in zip(fa.children, fids):
    dra = find_fast(sub(it, "FACTION"), "DIPLOMACY_RELATIONSHIPS_ARRAY")
    others = [sub(r, "DIPLOMACY_RELATIONSHIP").children[0].value for r in dra.children]
    if sorted(others) != sorted(fset - {fid}): bad += 1
check(bad == 0, f"every faction has exactly one relationship with each of the other {n - 1} ({bad} wrong)")
infos = find_all_fast(root, {"CAI_DIPLOMATIC_ANALYSIS_FACTIONINFO"})["CAI_DIPLOMATIC_ANALYSIS_FACTIONINFO"]
check(all(len(x.children) == n for x in infos), f"all {len(infos)} diplomatic analyses list {n} factions")
cwf = find_fast(root, "CAI_WORLD_FACTIONS"); cai_ids = [it[2].value for it in cwf.children]
check(len(set(cai_ids)) == len(cai_ids), "AI faction ids unique")
mapped = {sub(it, "CAI_FACTION").children[6].value for it in cwf.children if sub(it, "CAI_FACTION") is not None}
check(fset <= mapped, "every faction has an AI faction record")
cim = find_fast(root, "CAI_INTERFACE_MANAGERS")
mgr_ids = [sub(it, "CAI_FACTION_MANAGER").children[0].value for it in cim.children if sub(it, "CAI_FACTION_MANAGER") is not None]
check(set(cai_ids) <= set(mgr_ids) or len(set(cai_ids) - set(mgr_ids)) <= 1, f"AI managers for AI factions (unmatched {sorted(set(cai_ids) - set(mgr_ids))})")
seen = collections.Counter()
for it in cim.children:
    for sect in sub(it, "CAI_BDI_POOL").children:
        if isinstance(sect, ESFNode):
            for o in sect.children:
                if len(o) > 2 and isinstance(o[2], ESFPrimitive): seen[o[2].value] += 1
dup = [v for v, c in seen.items() if c > 1]
check(not dup, f"{len(seen)} AI pool objects, none defined twice ({len(dup)} duplicates)")
cw = find_fast(root, "CAI_WORLD")
reg = max((c for c in cw.children if isinstance(c, ESFPrimitive) and isinstance(c.value, (list, tuple))), key=lambda c: len(c.value))
check(len(set(reg.value)) == len(reg.value), f"AI pool registry ({len(reg.value)}) has no repeats")
pk = dict(read_pack(d / "new_regions.pack"))
fk = next((k for k in pk if k.lower() == "db" + chr(92) + "factions_tables" + chr(92) + "new_factions"), None)
check(fk is not None, "pack has a new factions table")
if fk:
    import struct as _s
    tb = pk[fk]
    check(tb[:4] == bytes.fromhex("fcfdfeff") and tb[8] == 1, "factions table header marker / version / 01")
    _, rows, _ = factions_rows(tb)
    check(set(rows) <= set(keys) and len(rows) == _s.unpack_from("<I", tb, 9)[0], f"DB factions rows {sorted(rows)} parse and are startpos factions")
    tk = next(k for k in pk if k.lower().endswith("technology_faction_junctions_tables" + chr(92) + "new_factions"))
    t = junction_rows(pk[tk])
    check(len(t) > 0, f"{len(t)} technology rows parse")
    flags = [x for x in pk if x.startswith("ui" + chr(92) + "flags")]
    print(f"info: {len(flags)} flag files: {sorted(set(x.split(chr(92))[2] for x in flags))}")
from add_faction import belief_body
gp = sub(find_fast(root, "CAI_INTERFACE").children, "CAI_BDI_POOL")
gb = sub(gp.children, "CAI_BDI_POOL_BELIEFS")
per = collections.defaultdict(collections.Counter)
for o in gb.children:
    b = belief_body(o)
    if b is not None and b.tag in ("CAI_DIPLOMATIC_ANALYSIS", "CAI_RELATION_ANALYSIS", "CAI_OWNED_REGIONS_ANALYSIS",
                                   "CAI_BASIC_FACTION_ABSOLUTE_ANALYSIS", "CAI_ACTIVE_RECRUITMENT_ANALYSIS"):
        per[b.tag][b.children[0].value] += 1
for tag, c in per.items():
    check(set(c) == set(cai_ids) and max(c.values()) == 1, f"{tag}: one per AI faction ({len(c)}/{len(cai_ids)})")
gd = sub(gp.children, "CAI_BDI_POOL_DESIRES")
gids = {o[2].value for o in gb.children}
bad = 0
for d in gd.children:
    an = sub(d, "CAI_ANALYSER")
    if an is None: continue
    l0, l1 = an.children[0].value, an.children[1].value
    owns = {it[0].value for it in sub(d, "CAI_BDI_COMPONENT_BLOCK_OWNS").children}
    if len(l1) != 2 * len(l0):
        continue      # a vanilla region-group analyser keeps a different [1] layout
    if not (set(l0) <= gids and set(l1[1::2]) == set(l0) and owns >= set(l0)): bad += 1
check(bad == 0, f"global analysers consistent ({bad} bad)")
# every pool object's owners: [10] = (owner, slot), and owner's BLOCK_OWNS[slot] names it
pools = [sub(find_fast(root, "CAI_INTERFACE").children, "CAI_BDI_POOL")] + [sub(x, "CAI_BDI_POOL") for x in cim.children]
objs = {}
for pl in pools:
    for sect in pl.children:
        if isinstance(sect, ESFNode):
            for o in sect.children:
                if len(o) > 12 and isinstance(o[2], ESFPrimitive): objs[o[2].value] = o
bad_slot = 0; checked = 0
for oid, o in objs.items():
    lst = o[10].value if isinstance(o[10], ESFPrimitive) and isinstance(o[10].value, (list, tuple)) else []
    for j in range(0, len(lst) - 1, 2):
        own = objs.get(lst[j])
        if own is None: continue
        bo = sub(own, "CAI_BDI_COMPONENT_BLOCK_OWNS")
        if bo is None: continue
        checked += 1
        if not (lst[j + 1] < len(bo.children) and bo.children[lst[j + 1]][0].value == oid): bad_slot += 1
check(bad_slot == 0, f"AI owner slots consistent ({checked} links, {bad_slot} wrong)")
# living factions: regions, governorships, characters and their AI records agree
ra = find_fast(root, "REGIONS_ARRAY")
regs = {sub(it, "REGION").children[0].value: sub(it, "REGION") for it in ra.children}
govs = find_all_fast(root, {"GOVERNORSHIP"})["GOVERNORSHIP"]
in_gov = collections.Counter(v for g in govs for v in g.children[2].value)
gov_of = {v: g.children[1].value for g in govs for v in g.children[2].value}
owned_regs = [R for R in regs.values() if R.children[19].value in fset]
bad = [R.children[0].value for R in owned_regs if in_gov[R.children[4].value] != 1 or gov_of.get(R.children[4].value) != R.children[21].value]
check(not bad, f"every owned region in exactly one governorship, matching REGION[21] ({len(bad)} wrong: {bad[:5]})")
cwr = {sub(it, "CAI_REGION").children[11].value: it for it in find_fast(root, "CAI_WORLD_REGIONS").children}
cai_of_fid = {sub(it, "CAI_FACTION").children[6].value: it for it in cwf.children if sub(it, "CAI_FACTION") is not None}
owner_lists = collections.Counter(v for it in cwf.children if sub(it, "CAI_FACTION") is not None for v in sub(it, "CAI_FACTION").children[0].value)
bad = []
for R in owned_regs:
    ci = cwr.get(R.children[4].value)
    if ci is None: continue
    rid_ai = ci[2].value
    if rid_ai not in sub(cai_of_fid[R.children[19].value], "CAI_FACTION").children[0].value or owner_lists[rid_ai] != 1: bad.append(R.children[0].value)
check(not bad, f"every owned region's AI id is listed by its owner's AI faction only ({len(bad)} wrong: {bad[:5]})")
cwc = find_fast(root, "CAI_WORLD_CHARACTERS")
cai_char = collections.Counter(sub(it, "CAI_CHARACTER").children[3].value for it in cwc.children if sub(it, "CAI_CHARACTER") is not None)
all_chars, bad_ai, bad_post = [], [], []
for it, fid in zip(fa.children, fids):
    F = sub(it, "FACTION")
    ids_here = [sub(c, "CHARACTER").children[2].value for c in find_fast(F, "CHARACTER_ARRAY").children]
    all_chars += ids_here
    bad_ai += [hex(c) for c in ids_here if cai_char[c] != 1]
    gov = sub(F.children, "GOVERNMENT")
    for pst in gov.children[3].children:
        cid = pst[0].children[2].value
        if cid and cid not in ids_here: bad_post.append(hex(cid))
check(len(all_chars) == len(set(all_chars)), f"{len(all_chars)} character ids unique")
check(not bad_ai, f"every character has exactly one AI record ({len(bad_ai)} wrong: {bad_ai[:5]})")
check(not bad_post, f"every government post names a character of its faction ({len(bad_post)} wrong)")
# region slots belong to the region they sit in (vanilla: all 725); every region's AI
# governorship is listed by its owner's AI faction (CAI_FACTION [10])
bad = sum(1 for it in find_fast(root, "CAI_WORLD_REGION_SLOTS").children
          if it[0].children[0].value != sub(it, "CAI_SITUATED").children[2].value)
check(bad == 0, f"region slots owned by the region they sit in ({bad} wrong)")
govs_of = {sub(it, "CAI_FACTION").children[6].value: set(sub(it, "CAI_FACTION").children[10].value)
           for it in cwf.children if sub(it, "CAI_FACTION") is not None}
bad = [R.children[0].value for R in owned_regs if (ci := cwr.get(R.children[4].value)) is not None
       and sub(ci, "CAI_REGION").children[12].value not in govs_of[R.children[19].value]]
check(not bad, f"every owned region's AI governorship is in its owner's CAI_FACTION [10] ({len(bad)} wrong: {bad[:5]})")
# the selection screen's snapshots: per-theatre ownership lists and starting-region counts
pre = find_fast(root, "CAMPAIGN_PREOPEN_MAP_INFO")
owner_key = {}
for it, fid, key in zip(fa.children, fids, keys):
    owner_key[fid] = key
own_now = {R.children[0].value: owner_key[R.children[19].value] for R in regs.values() if R.children[19].value in owner_key}
listed = {x[0].value: x[1].value for th in sub(pre.children, "REGION_OWNERSHIPS_BY_THEATRE").children for x in th[1].children}
ths = {th[0].value for th in sub(pre.children, "REGION_OWNERSHIPS_BY_THEATRE").children}
expect = {r: o for r, o in own_now.items() if regs[r].children[22].value in ths or r in listed}
check(listed == expect, f"preopen region ownerships match the owners ({len(set(listed.items()) ^ set(expect.items()))} differ)")
cnt = collections.Counter(own_now.values())
badc = [(it[0].value, it[7].value, cnt[it[0].value]) for it in sub(pre.children, "FACTION_INFOS").children if it[7].value != cnt[it[0].value]]
check(not badc, f"FACTION_INFOS starting-region counts match ({badc[:5]})")
# armies (deep_dive 11.12): each commanded by a character of its faction whose [4] names it; unit
# ids unique; a settlement's garrison (SGR[12]) is an army of its owner placed there (ARMY[5]), its
# agents (SGR[14]) characters of the owner; every AI mobile / unit / garrison names a live object
armies, unit_ids, bad_gen = {}, [], []
char_fac = {}
for it, fid in zip(fa.children, fids):
    F = sub(it, "FACTION")
    chars = {sub(c, "CHARACTER").children[2].value: sub(c, "CHARACTER") for c in find_fast(F, "CHARACTER_ARRAY").children}
    char_fac.update({c: fid for c in chars})
    for a in sub(F.children, "ARMY_ARRAY").children:
        A = a[0]; mf = A.children[0]
        armies[mf.children[0].value] = (fid, A)
        g = chars.get(mf.children[1].value)
        if mf.children[1].value and (g is None or g.children[4].value != mf.children[0].value): bad_gen.append(hex(mf.children[0].value))
        unit_ids += [sub(u[0], "UNIT").children[4].value for u in A.children[1].children if sub(u[0], "UNIT") is not None]
check(not bad_gen, f"{len(armies)} armies, each general of its faction commanding it ({len(bad_gen)} wrong: {bad_gen[:5]})")
check(len(unit_ids) == len(set(unit_ids)), f"{len(unit_ids)} unit ids unique")
bad = []
for R in regs.values():
    sgr = sub(R.children[5].children, "SIEGEABLE_GARRISON_RESIDENCE")
    aid = sgr.children[12].value
    if aid and (aid not in armies or armies[aid][0] != R.children[19].value or armies[aid][1].children[5].value != sgr.children[1].value):
        bad.append(R.children[0].value)
    if any(char_fac.get(c) != R.children[19].value for c in sgr.children[14].value):
        bad.append(R.children[0].value + " (agents)")
check(not bad, f"settlement garrisons and agents are their owner's, placed there ({len(bad)} wrong: {bad[:5]})")
# an army or agent stands in one place: cloned settlements that kept the template's crashed the AI
# when it moved or died (deep_dive 10.25, 11.16)
from crash_suspects import World, shared_garrison
bad = list(shared_garrison(World(root)))
check(not bad, f"no army or agent is claimed by two garrisons ({len(bad)} wrong: {bad[:5]})")
mobs = {it[3].value: it for it in find_fast(root, "CAI_WORLD_RESOURCE_MOBILES").children}
uset = set(unit_ids)
bad = [m for m, it in mobs.items() if sub(it, "CAI_RESOURCE_MOBILE").children[10].value not in armies | {0: 0}]
bad += [it[1].value for it in find_fast(root, "CAI_WORLD_UNITS").children if sub(it, "CAI_UNIT").children[1].value not in uset]
bad += [g.children[0].value for g in find_all_fast(root, {"CAI_GARRISONABLE"})["CAI_GARRISONABLE"]
        if (g.children[0].value and g.children[0].value not in mobs) or not set(g.children[2].value) <= set(mobs)]
check(not bad, f"AI mobiles, units and garrisons name live objects ({len(bad)} wrong: {bad[:5]})")
# an AI faction's presence (deep_dive 11.14): CAI_FACTION [1] / [2] hold the theatres / areas
# (CAI_SITUATED [3] / [4]) of its settlements; empty ones kept a faction alive after its last region
need_th, need_ar = collections.defaultdict(set), collections.defaultdict(set)
for it in find_fast(root, "CAI_WORLD_SETTLEMENTS").children:
    o, s = sub(it, "OWNED_DIRECT").children[0].value, sub(it, "CAI_SITUATED")
    need_th[o] |= set(s.children[3].value)
    need_ar[o].add(s.children[4].value)
key_of_fid = dict(zip(fids, keys))
bad = [(key_of_fid.get(sub(it, "CAI_FACTION").children[6].value, it[2].value),
        sorted(need_th[it[2].value] - set(sub(it, "CAI_FACTION").children[1].value)),
        sorted(need_ar[it[2].value] - set(sub(it, "CAI_FACTION").children[2].value)))
       for it in cwf.children if sub(it, "CAI_FACTION") is not None]
bad = [b for b in bad if b[1] or b[2]]
check(not bad, f"AI factions list the theatres / areas of their settlements ({len(bad)} wrong: {bad[:5]})")
# border patrol entries name (region, area): the area must exist, i.e. index < the region's
# HLCI count, one HLCI per area (an entry left on a moved area crashed end turn, deep_dive 10.27)
# Vanilla's own exceptions (it plays): huron_territory, great_lakes, bahamas.
VANILLA_ODD_PATROL = {"huron_territory", "great_lakes", "bahamas"}
n_areas = {it[2].value: (sub(it, "CAI_REGION").children[10].value, len(sub(it, "CAI_REGION").children[1].value))
           for it in find_fast(root, "CAI_WORLD_REGIONS").children}
bad = []
for b in find_all_fast(root, {"CAI_BORDER_PATROL_ANALYSIS_AREA_SPECIFIC"})["CAI_BORDER_PATROL_ANALYSIS_AREA_SPECIFIC"]:
    r_ai, a = b.children[0].value, b.children[1].value
    if r_ai in n_areas and a >= n_areas[r_ai][1] and n_areas[r_ai][0] not in VANILLA_ODD_PATROL:
        bad.append((n_areas[r_ai][0], a))
check(not bad, f"border patrol entries name areas their regions have ({len(bad)} wrong: {bad[:5]})")
print("ALL PASS" if ok else "SOME FAILED")
