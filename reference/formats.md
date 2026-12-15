# EasyEDA Pro formats - status

The details below are preliminary. Do not treat memory-based format notes or
render-profile indexes as a specification.

Legend: **[M]** remembered, unverified; **[V]** verified against a real file
(record the version and evidence in the verified facts log).

## v2 (`.epro`) [M]

- ZIP container, possibly containing `project.json` (mapping IDs to
  schematics/boards/PCBs/panels) and document files.
- Documents may be JSON Lines: one JSON array per line, first element is a
  record type.
- Remembered record types include `DOCTYPE`, `HEAD`, `LAYER`, `NET`, `RULE`,
  `COMPONENT`, `ATTR`, `WIRE`, `LINE`, `ARC`, `POLY`, `FILL`, `PAD`, `VIA`,
  `TEXT`, `PIN`, and `REGION`.
- A remembered `ATTR` layout is child/owner ID at index 2, key at index 3, and
  value at index 4. **Unverified.**
- IDs may look like `e123`. Units may be mil or 0.01 inch depending on document.
  **Unverified.**

## v3 [unknown]

- The `.epro2` extension and/or a different container have been reported, but
  the container and document layouts are unknown.
- The reader sniffs ZIP, gzip, and SQLite signatures, including nested
  containers; that does not establish support for all v3 files.
- If no documents parse, see **Fallbacks**.

## Fallbacks

1. Export from the editor: Gerber, drill, pick-and-place, BOM, netlist, and
   schematic PDF. Render Gerbers with a suitable viewer; inspect the PDF as an
   image.
2. The EasyEDA Pro Extension API / `pro-api-sdk` may provide an alternative
   way to export components, pads, nets, tracks, and vias. Check current
   official documentation and SDK support for the installed editor version.
3. Community converters or KiCad import may be useful for secondary checks;
   verify their support and conversion fidelity before relying on results.

## Verified facts log

Append facts only after checking a real project, and record the product/version,
document type, record type, index-to-meaning mapping, and evidence:

| Version / source | Document | Record | Verified field layout | Evidence |
|---|---|---|---|---|
| None yet | | | | |
