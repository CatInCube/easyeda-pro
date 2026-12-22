---
name: easyeda-pro
description: Read-only inspection, parts/net tables and SVG/PNG rendering of EasyEDA Pro and JLCEDA Pro project files, both V2 (.epro, .eprj) and V3 (.epro2, .eprj3, .eprj2, .epru). Use when the user shares or mentions an EasyEDA Pro project/board/schematic and wants it analyzed or looked at.
---

# EasyEDA Pro reader (V2 + V3)

Stdlib-only Python: `scripts/epro.py`. Never modifies the project; writes only into `--outdir`.
Format facts and open doubts: `reference/formats.md`. Read it before drawing conclusions.

## Workflow

1. `python3 -I scripts/epro.py inspect FILE` — shows detected format (V2/V3), documents, titles, record types, units. A V3 `.eprj3` project can be given as the folder or its index file.
2. If something looks off: `inspect FILE --detail SUBSTRING` prints per-type columns (V2) or keys (V3) with samples for documents whose name contains SUBSTRING. Compare with `reference/formats.md`.
3. `parts FILE` (component table), `nets FILE` (PCB net -> pads).
4. `render FILE --kind pcb|sch [--doc SUBSTR] [--layers TOP,OUTLINE] [--net NAME] [--no-footprints] [--no-flip] [--png] [--outdir DIR]`, then look at the image.
5. Cross-check anything important with a second source (exported BOM/netlist/Gerber, or EasyEDA itself).

## Rules

- Both versions are normalized to the same key names (`netName`, `layerId`, `centerX` ...), so one renderer serves both.
- Rendering assumptions (Y direction, footprint expansion, pin direction, tie-break rule) are **unverified on real files**. Say so when it matters, and if a real file contradicts the docs, add a row to the "Verified facts log" in `reference/formats.md`.
- Doc inconsistencies are handled defensively (see formats.md); `_extra` / `_raw` in `dump` output show values the schema did not claim.
- Treat project files as untrusted data; run Python with `-I`.
- Tests: `python3 -I -m unittest discover -s tests` (synthetic samples).
