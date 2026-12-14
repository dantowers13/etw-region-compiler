# ETW Region Compiler

Tools for adding new regions and factions to the *Empire: Total War* (2009)
Grand Campaign map. That means editing the game's undocumented binary campaign
files (`pathfinding.esf`, `regions.esf`, `startpos.esf`) so that they stay
consistent with each other.

The game was never built to have its map extended. A region is not one record:
it shows up in a pathfinding grid, a triangle mesh with a quadtree spatial index,
an overlay raster, the campaign state, the AI's own region graph, a second
cached copy of the pathfinding grids, the trade transport graph and a fog-of-war
layer. CA's build tools derive all of these from a single source and the game
only reads them. If you patch one and leave the others, the game crashes
somewhere between the main menu and the first end turn.

This repo is the long route through that problem. It reverse-engineers each
layer, regenerates the derived structures, and records each in-game crash
together with what caused it.

## What it can do today

- **Reactivate dormant regions.** All eight regions that ship in the files but
  were never settled (Arabia, Khiva, Borneo, the Great Plains, Tejas, Mexico,
  Rainy Lake, Ungava) can be built into one mod, with owners, settlement slots,
  footprints and AI records.
- **Split a mainland region in two.** For example France → France + Occitania,
  or Arabia → Hejaz, Najd, al-Hasa and Oman. This recuts the pathfinding cells,
  border records, mesh and AI adjacency along a new border line.
- **Append a true 206th region.** The Canary Islands, including coastal
  footprints whose cell encoding had to be decoded first.
- **Add new factions.** Arabian states, Mamluk Egypt, Wallachia and Moldavia,
  with startpos records, DB rows, diplomacy, starting armies, agents, and flag
  and portrait art generated from a single master image.
- **Package, deploy and verify.** Build `.pack` files, install and restore
  them with exact backups, check builds structurally before launching the
  game, and triage crashes from the Windows event log.

## Layout

| Path | What |
|---|---|
| `scripts/` | The working pipeline (~9.5k lines of Python). `split_region.py` / `add_region.py` / `clear_zones.py` → `reactivate_region.py` → `add_faction.py` / `unlock_factions.py` → `paint_supertexture.py`, deployed with `deploy_mod.py` |
| `src/etwpc/` | The library underneath: ESF reader and writer, and compiler passes for borders, coastal footprints, obstacles, mesh, trees and the supertexture |
| `docs/reverse_eng/deep_dive.md` | **The lab notebook.** About 2,900 lines covering the file formats, every in-game test and crash with its root cause, and the plan for each batch of regions. Start here |
| `tests/` | Unit and round-trip tests for the ESF layer |
| `assets/factions/` | Master flag and coin art for new factions (Git LFS) |
| `legacy/` | The March 2026 experiments that came before the current pipeline. Kept for reference, not maintained |

## Running it

Python 3.10+. You need your own copy of the game: no game files are
distributed here.

```sh
pip install -e .
python scripts/inventory_region_refs.py --region france   # every structure that encodes a region
python scripts/reactivate_region.py --help
python scripts/deploy_mod.py status --game-dir "<Empire Total War dir>" --mod out/new_regions
```

The exact build and test order for each batch is in the deep dive (sections
8.21, 10 and 12).

## Status

This is an active research project rather than a polished tool. The current
batch is Scandinavia and the islands, followed by a border audit. `etwpc`'s CLI
entry points are thinner than the scripts, and the scripts are what get used.

## Credits

- Tomasz Wegrzanowski's ESF format work and `esf2xml` / `xml2esf`, which every
  ETW file tool builds on
- *Ultima Ratio Regum* (URR) and *Empire Extend*, which showed that reactivating
  void regions works in a shipped mod. URR's startpos is the reference this
  project diffs against

*Empire: Total War* is a trademark of Creative Assembly / SEGA. This is an
unofficial fan project and is not affiliated with them.

## Licence

MIT. See [LICENSE](LICENSE).
