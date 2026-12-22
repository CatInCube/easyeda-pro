# EasyEDA Pro formats (V2 and V3)

Sources (official): `easyeda/easyeda-file-format` (V2 pages and V3 `format/` pages),
`easyeda/easyeda-client-cli` (`easyeda-format.md`), `easyeda/easyeda-format-skill` (SKILL.md, validate.js).
Everything below is from those docs unless marked **[unverified]**. No real project
was available when this was written: the synthetic tests in `tests/` only prove the
parser matches the docs, not real exports. Record any mismatch in the log at the bottom.

## Containers

| Ext | Version | What |
|---|---|---|
| `.epro` | V2 | zip: `project.json`, `SYMBOL/<uuid>`, `FOOTPRINT/<uuid>`, `INSTANCE/..`, `BLOB/<hash>`, `SHEET/<sch-uuid>/<sheetId>`, `PCB/<pcb-uuid>`, `POUR/<pcb-uuid>_<eid>` |
| `.eprj` | V2 | SQLite offline file (cells are unpacked by the script) |
| `.epro2` | V3 | zip: `project2.json` + `.epru` record streams |
| `.eprj3` | V3 | index file + folder tree `sch/`, `pcb/`, `panel/` (the script accepts the folder or the index file) |
| `.eprj2` | V3 | SQLite offline file with V3 content |
| `.epru` | V3 | one record stream (usually inside `.epro2`) |
| `.elibz`, `.elibz2` | V2/V3 | library archives (not a project; same record formats) |

The script detects the format by **content**: a line starting `{"type":...}||` is V3,
a line that is a JSON array starting with a string is V2. V3 can still export V2.2 (`.epro`).

## V2 records

JSON array per line, element 0 = type. Header: `["DOCTYPE","SCH|SYMBOL|INSTANCE|PCB|FOOTPRINT|PANEL","1.0"]`, `["HEAD",{...}]`.
Units: 0.01 inch (10 mil) in all documents. Rotation CCW degrees. Y direction is not specified in the docs.
Field layouts used by `V2_SCHEMA` in `scripts/epro.py` (names reused from V3):

- PCB: `LAYER num,type,alias,state,activeColor,activeOpacity,inactiveColor,inactiveOpacity` · `NET name,type,color,hideAir,diffName,isPositive,eqLenGroup` · `LINE id,group,net,layer,x1,y1,x2,y2,width,locked` · `ARC/CARC` same + `angle` before width · `VIA id,group,net,rule,x,y,holeDia,viaDia,type,topSolderExp,botSolderExp,locked` · `PAD id,group,net,layer,num,x,y,rot,hole,defaultPad,specialPads,holeOffX,holeOffY,holeRot,plated,padFunc,topSolder,botSolder,topPaste,botPaste,locked,connectMode,spokeSpace,spokeWidth,spokeAngle` · `COMPONENT id,group,layer,x,y,rot,{attrs},locked` · `ATTR id,group,parentId,layer,[x,y,]key,value,showKey,showValue,font,size,weight,bold,italic,align,rot,reverse,reverseSize,mirror,locked` · `STRING`, `POLY id,group,net,layer,width,polygon,locked`, `FILL ...,width,fillMode,complexPolygon,locked` · `PAD_NET compId,padNum,net,padId`.
- SCH: `WIRE/BUS id,[[x1,y1,x2,y2..]..],styleId,locked` · `COMPONENT id,part,x,y,rot,mirror,{attrs},locked` · `ATTR id,parentId,key,value,showKey,showValue,x,y,rot,fontStyleId,locked` · `PIN id,visible,elecType,x,y,length,rot,color,style,locked` · `TEXT`, `RECT`, `CIRCLE`, `POLY`, `ARC` (3-point).

Doc inconsistencies handled defensively: PCB `ATTR` samples appear with and without x,y (detected by shape); `VIA`/`PAD` samples are longer/shorter than their field lists (extra values go to `_extra`, only the documented prefix is trusted).
Not specified in the docs **[unverified]**: Y-axis direction, `FONTSTYLE`/`LINESTYLE` layout, V2 inner-layer numbering, SYMBOL/FOOTPRINT doc layouts (assumed to follow the sch/pcb layouts).

## V3 records

One record per line: `{outer}||{inner}|`. Outer `{"type","id","ticket"}` (singletons like `CANVAS`, `DOCHEAD` have no id); inner is a flat JSON object with camelCase keys.
First record: `DOCHEAD` `{docType: SCH_PAGE|PCB|SYMBOL|FOOTPRINT|SCH|BOARD|PANEL|DEVICE|BLOB|INSTANCE|PROJECT_CONFIG, uuid, client, updateTime, version}`; then `CANVAS` for drawable docs.
Append-only log: for the same record the larger `ticket` wins; an empty inner payload (`||` + `|` or `""`) means deleted; `DELETE_DOC` with `isDelete:true` deletes the whole doc.

- Tie-break on equal ticket: the format README says the *smaller* `client` wins, the official format-skill says the implementation keeps the *larger*. The script follows the skill (larger client, then later line) — **[unverified]**, rarely matters inside one `.epru`.
- Record identity in the script is `(type, id)`, not just `id` (the skill says id only). `PAD_NET` additionally includes `padNum`, because its id is the component id shared by all its pads.
- Units: schematic docs 10 mil; PCB/footprint docs mil (client-cli doc; older README says 0.01 inch). Rotation CCW degrees.
- Layers: ids are not stable between files; resolve via `LAYER` records (`layerName`, `layerType`, `activeColor`). The script groups and colors by layer **name**.
- PCB keys: `LINE netName,layerId,startX,startY,endX,endY,width` · `ARC/CARC` + `angle` · `VIA netName,ruleName,centerX,centerY,holeDiameter,viaDiameter,viaType,...` · `PAD netName,layerId,num,centerX,centerY,padAngle,hole,defaultPad,specialPad,...` (shapes `["ROUND",w,h]`, `["RECT",w,h,cornerRadius]`, `["NGON",d,sides]`, `["POLY",path]`) · `POLY/FILL ... path` · `COMPONENT layerId,positionX,positionY,angle,attrs` · `ATTR parentId,key,value,positionX,...` · `PAD_NET padNum,padNet,padId` · `NET`, `LAYER`, `CONNECT`.
- Path encoding: `[x,y,"L",x,y,...]`, `"ARC"/"CARC",angle,endX,endY`, `"C"` cubic Bezier, `["R",x,y,w,h,rot,ccw,round]`, `["CIRCLE",cx,cy,r,ccw]`; complex polygon = list of single polygons (outer + holes).
- SCH keys: `WIRE/BUS dots[[x1,y1,x2,y2..]..]` (net name is an `ATTR` with `key:"NET"`) · `COMPONENT partId,positionX,positionY,rotation,isMirror,data` (transform: rotate CCW about origin, mirror X if `isMirror`, translate) · `ATTR parentId,key,value,keyVisible,valueVisible,positionX,positionY,...` (Designator, Device, Symbol, Footprint; pin overrides use parent `compId+pinId`) · `PIN display,electric,positionX,positionY,length,rotation,...` · `TEXT`, `RECT dotX1..`, `CIRCLE`, `POLY points,closed`, `ARC startX,startY,referX,referY,endX,endY`, `BEZIER`, `ELLIPSE`, `BUSENTRY`.
- META (project/board/schematic/page/pcb/symbol/footprint/device): `name`, `title`, `board`, `attributes` ...

## Rendering assumptions (all **[unverified]** against real files)

- PCB components: footprint pads/shapes are expanded from the FOOTPRINT doc named by the component's `Footprint` ATTR; bottom-side components mirror X and swap TOP/BOT layer names. If your render shows pads twice or in the wrong place, use `--no-footprints` and report it.
- Y is mirrored so +Y is up (`--no-flip` to disable). Check against a screenshot of the same board.
- Schematic pin direction: line drawn from the pin position toward `rotation + pin_dir_offset` (default 180). Adjust through `--profile`.
- Arc direction: angle positive = CCW in data space.

## Fallbacks when parsing fails

Export Gerber/BOM/netlist/PDF from EasyEDA; the official `easyeda/easyeda-viewer` and `easyeda-client-cli` (client >= V4.1.70) read `.epro2`/`.eprj3`; KiCad imports EasyEDA Pro files.

## Verified facts log

| Date | File type | Fact verified on a real file | By |
|---|---|---|---|
| | | (empty: add rows after testing on real `.epro` / `.epro2`) | |
