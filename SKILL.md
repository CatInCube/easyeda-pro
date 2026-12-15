---
name: easyeda-pro
description: Read, analyze and visually inspect EasyEDA Pro projects (v2 .epro, v3 .epro2 or similar; JLCEDA Pro, 立创EDA专业版) - schematics, PCB, symbols, footprints, BOM, nets. Use whenever the user mentions EasyEDA/JLCEDA/.epro/.epro2 or supplies such files, or asks to review/explain/debug a board or schematic from them.
---

# EasyEDA Pro reader

Run `python3 scripts/epro.py` relative to this skill directory. The file format
is not officially documented here and may differ between versions. **Never
assume field indexes**: derive them from the supplied file, then verify.

## Workflow

1. **Inventory:** `python3 scripts/epro.py inspect PROJECT` shows container
   members, detected kind, DOCTYPE/HEAD, and record-type counts. For an unknown
   container or document kind, consult `reference/formats.md` under
   **Fallbacks**.
2. **Learn record layouts:**
   `python3 scripts/epro.py inspect PROJECT --detail <doc-substring>` prints
   per-column type/range/examples and sample records. Look for repeated small
   integer values (possible layers), repeated strings (possible nets), wide
   numeric ranges (possible coordinates), and adjacent coordinate pairs. These
   are clues, not proof.
3. **Configure a render profile:** start from `DEFAULT_PROFILE` in
   `scripts/epro.py` and update only rules for record types present in the
   inspected document. Set `unit_scale` (for example mil, 0.01 inch, or mm) and
   `flip_y` based on known dimensions and orientation. Default field indexes
   are unverified guesses.
4. **Render and inspect:** for example,
   `python3 scripts/epro.py render PROJECT --kind pcb --profile profile.json --outdir out --png`.
   Open the resulting PNG with the available image viewer (or open the SVG).
   Check stderr for drawn/skipped counts and unused profile rules. A zero
   skipped count does not prove that the selected columns are correct; visually
   confirm geometry against known board dimensions or an export.
5. **List components:** `python3 scripts/epro.py parts PROJECT` prints
   designators, values, footprints, and other component attributes as TSV. Use
   `dump` for per-type JSON when querying particular records or nets.
6. **Cross-check connectivity:** compare conclusions with user-provided
   netlist/BOM/Gerber/PDF exports where possible. Pin-level schematic
   connectivity is not computed by this script; use PCB pad/track records or
   an exported netlist for nets.

## Rules

- Distinguish facts **verified in a render/export** from facts **inferred from
  field guesses**.
- Read-only: do not write into the user's project file.
- Avoid printing entire large documents; use `dump` and query specific record
  types or nets.
- If DOCTYPE/HEAD indicates an unknown version, say what was and was not
  verified.
- Add verified per-version field layouts to `reference/formats.md`; identify
  the source file/version and distinguish verified facts from hypotheses.

## Commands

```text
inspect FILE [--detail SUBSTRING]
dump FILE [--outdir DIR]
parts FILE
render FILE --kind sch|pcb [--doc SUBSTRING] [--profile JSON]
             [--layers LAYER,...] [--net NET] [--outdir DIR] [--png]
```

Only PNG conversion may require optional external software or a Python package.
