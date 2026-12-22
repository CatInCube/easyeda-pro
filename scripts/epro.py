#!/usr/bin/env python3
"""Read-only inspector/renderer for EasyEDA Pro projects, format V2 and V3.

Supported inputs (detected by content, not only by extension):
  V2  .epro  (zip: project.json + SHEET/ PCB/ SYMBOL/ FOOTPRINT/ ... JSON-array lines)
  V2  .eprj  (SQLite offline file, V2 content)
  V3  .epro2 (zip: project2.json + .epru record streams)
  V3  .eprj3 (index file or folder with sch/ pcb/ panel/ dirs)
  V3  .eprj2 (SQLite offline file, V3 content), .epru (single record stream)

Commands:
  inspect FILE [--detail SUBSTRING]   containers, documents, record types, columns/keys
  dump    FILE [--outdir DIR]         raw members + normalized JSON per document
  parts   FILE                        component table (designator, device, footprint, ...)
  nets    FILE                        PCB net -> pads table (from PAD_NET records)
  render  FILE --kind sch|pcb [...]   SVG (and PNG if a converter is installed)

The script never writes next to the input; it only writes into --outdir.
Specs: https://github.com/easyeda/easyeda-file-format (see reference/formats.md).
"""

import argparse
import collections
import copy
import gzip
import io
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import zipfile

MAX_NESTING = 5
MAX_TOTAL_BYTES = 2 * 1024**3  # total expanded size cap (zip-bomb guard)
MAX_MEMBER_BYTES = 1024**3


# ===================================================================== containers
class Budget:
    def __init__(self, total=MAX_TOTAL_BYTES):
        self.left = total

    def take(self, size):
        if size > MAX_MEMBER_BYTES or size > self.left:
            raise ValueError("input too large to expand safely")
        self.left -= size


def sqlite_members(data):
    """Yield (name, bytes) for every long text/blob cell of an SQLite file."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as temp:
        temp.write(data)
        path = temp.name
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            tables = con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
            for (table,) in tables:
                quoted = '"' + table.replace('"', '""') + '"'
                cur = con.execute(f"SELECT rowid, * FROM {quoted}")
                columns = [column[0] for column in cur.description]
                for row in cur.fetchall():
                    for column, value in zip(columns[1:], row[1:]):
                        if isinstance(value, bytes) and len(value) > 64:
                            yield f"{table}/{row[0]}.{column}", value
                        elif isinstance(value, str) and len(value) > 64:
                            yield f"{table}/{row[0]}.{column}", value.encode("utf-8")
        finally:
            con.close()
    finally:
        os.unlink(path)


def expand(name, data, out, budget, depth=0):
    """Recursively unpack zip / gzip / SQLite wrappers into out[name] = bytes."""
    if depth < MAX_NESTING:
        if data[:4] == b"PK\x03\x04":
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    for item in archive.infolist():
                        if item.is_dir():
                            continue
                        budget.take(item.file_size)
                        child = (
                            item.filename if depth == 0 else f"{name}!/{item.filename}"
                        )
                        expand(child, archive.read(item), out, budget, depth + 1)
                return
            except zipfile.BadZipFile:
                pass
        if data[:2] == b"\x1f\x8b":
            try:
                inflated = gzip.decompress(data)
                budget.take(len(inflated))
                expand(name, inflated, out, budget, depth + 1)
                return
            except (OSError, EOFError):
                pass
        if data.startswith(b"SQLite format 3"):
            for child_name, child_data in sqlite_members(data):
                budget.take(len(child_data))
                expand(f"{name}!/{child_name}", child_data, out, budget, depth + 1)
            return
    out[name] = data


def _walk_dir(root, prefix, out, budget):
    for current, dirs, names in os.walk(root, followlinks=False):
        dirs.sort()
        for filename in sorted(names):
            full = os.path.join(current, filename)
            if os.path.islink(full):
                continue
            rel = os.path.relpath(full, prefix).replace(os.sep, "/")
            with open(full, "rb") as source:
                data = source.read(MAX_MEMBER_BYTES + 1)
            budget.take(len(data))
            expand(rel, data, out, budget, 1)


def load(path):
    """Return {member name: bytes}. Accepts a file, or a V3 .eprj3 folder."""
    files, budget = {}, Budget()
    if os.path.isdir(path):
        _walk_dir(path, path, files, budget)
        return files
    with open(path, "rb") as source:
        data = source.read(MAX_MEMBER_BYTES + 1)
    budget.take(len(data))
    expand(os.path.basename(path), data, files, budget)
    if path.lower().endswith(".eprj3"):
        base = os.path.dirname(os.path.abspath(path))
        for sub in ("sch", "pcb", "panel"):
            folder = os.path.join(base, sub)
            if os.path.isdir(folder) and not os.path.islink(folder):
                _walk_dir(folder, base, files, budget)
    return files


# ======================================================================== parsing
_WS = " \t\r\n"
_V3_FIRST = re.compile(r'\{\s*"type"\s*:\s*"[^"]*"[^{}]*\}\s*\|\|')
_V3_NEXT = re.compile(r'\n\s*\{\s*"type"\s*:')
_DECODER = json.JSONDecoder()


def _next_record(text, pos):
    match = _V3_NEXT.search(text, pos)
    return match.start() + 1 if match else len(text)


def parse_v3(text):
    """Parse V3 log lines  {outer}||{inner}|  -> ([(outer, inner)], bad_count).

    inner == "" means the record is deleted (empty payload). Tolerates
    pretty-printed records and trailing commas as seen in the spec examples.
    """
    n, pos, entries, bad = len(text), 0, [], 0
    while True:
        while pos < n and (text[pos] in _WS or text[pos] == "|"):
            pos += 1
        if pos >= n:
            break
        try:
            outer, end = _DECODER.raw_decode(text, pos)
            if not (isinstance(outer, dict) and "type" in outer):
                raise ValueError("not an outer header")
        except ValueError:
            bad += 1
            pos = _next_record(text, pos + 1)
            continue
        pos = end
        while pos < n and text[pos] in " \t":
            pos += 1
        if not text.startswith("||", pos):
            bad += 1
            pos = _next_record(text, pos)
            continue
        pos += 2
        while pos < n and text[pos] in " \t":
            pos += 1
        if pos < n and text[pos] in "\r\n":
            probe = pos
            while probe < n and text[probe] in _WS:
                probe += 1
            if _V3_FIRST.match(text, probe):  # empty payload, next record follows
                entries.append((outer, ""))
                pos = probe
                continue
            pos = probe
        if pos >= n or text[pos] == "|":
            entries.append((outer, ""))
            pos += 1
            continue
        try:
            inner, end = _DECODER.raw_decode(text, pos)
            pos = end
        except ValueError:
            stop = _next_record(text, pos)
            segment = text[pos:stop].rstrip().rstrip("|")
            segment = re.sub(r",(\s*[}\]])", r"\1", segment)
            try:
                inner = json.loads(segment)
            except ValueError:
                bad += 1
                pos = stop
                continue
            pos = stop
        entries.append((outer, inner))
    return entries, bad


def is_record(value):
    return isinstance(value, list) and bool(value) and isinstance(value[0], str)


def parse_v2(text):
    """Parse V2 records: JSON array of records, or one JSON array per line."""
    try:
        obj = json.loads(text)
        if is_record(obj):
            return [obj], 0
        if isinstance(obj, list) and obj and all(is_record(item) for item in obj):
            return obj, 0
    except ValueError:
        pass
    records, bad = [], 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            bad += 1
            continue
        if is_record(item):
            records.append(item)
        else:
            bad += 1
    return records, bad


def is_num(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


# ============================================================ V2 record -> fields
# Layouts verified against the official V2 docs (see reference/formats.md). Index 0
# of every record is the type name; names below start at index 1 and reuse the V3
# key names so the rest of the code is version independent.
V2_SCHEMA = {
    "pcb": {
        "CANVAS": ("originX", "originY", "unit", "gridXSize", "gridYSize"),
        "LAYER": (
            "id",
            "layerType",
            "layerName",
            "status",
            "activeColor",
            "activateTransparency",
            "inactiveColor",
            "inactiveTransparency",
        ),
        "NET": (
            "id",
            "netType",
            "specialColor",
            "hideRetLine",
            "differentialName",
            "isPositiveNet",
            "equalLengthGroupName",
        ),
        "LINE": (
            "id", "groupId", "netName", "layerId",
            "startX", "startY", "endX", "endY", "width", "locked",
        ),
        "ARC": (
            "id", "groupId", "netName", "layerId",
            "startX", "startY", "endX", "endY", "angle", "width", "locked",
        ),
        "CARC": (
            "id", "groupId", "netName", "layerId",
            "startX", "startY", "endX", "endY", "angle", "width", "locked",
        ),
        "VIA": (
            "id", "groupId", "netName", "ruleName", "centerX", "centerY",
            "holeDiameter", "viaDiameter", "viaType",
            "topSolderExpansion", "bottomSolderExpansion", "locked",
        ),
        "PAD": (
            "id", "groupId", "netName", "layerId", "num", "centerX", "centerY",
            "padAngle", "hole", "defaultPad", "specialPad",
            "padOffsetX", "padOffsetY", "relativeAngle", "plated", "padType",
            "topSolderExpansion", "bottomSolderExpansion",
            "topPasteExpansion", "bottomPasteExpansion", "locked",
            "connectMode", "spokeSpace", "spokeWidth", "spokeAngle",
        ),
        "COMPONENT": (
            "id", "groupId", "layerId", "positionX", "positionY", "angle",
            "attrs", "locked",
        ),
        "STRING": (
            "id", "groupId", "layerId", "positionX", "positionY", "text",
            "fontFamily", "fontSize", "strokeWidth", "bold", "italic", "origin",
            "angle", "reverse", "reverseExpansion", "mirror", "locked",
        ),
        "POLY": ("id", "groupId", "netName", "layerId", "width", "path", "locked"),
        "FILL": (
            "id", "groupId", "netName", "layerId", "width", "fillStyle", "path",
            "locked",
        ),
        "PAD_NET": ("id", "padNum", "padNet", "padId"),
        "CONNECT": ("id", "relatedIds"),
    },
    "sch": {
        "WIRE": ("id", "dots", "styleId", "locked"),
        "BUS": ("id", "dots", "styleId", "locked"),
        "COMPONENT": (
            "id", "partId", "positionX", "positionY", "rotation", "isMirror",
            "data", "locked",
        ),
        "ATTR": (
            "id", "parentId", "key", "value", "keyVisible", "valueVisible",
            "positionX", "positionY", "rotation", "fontStyleId", "locked",
        ),
        "PIN": (
            "id", "display", "electric", "positionX", "positionY", "length",
            "rotation", "color", "pinShape", "locked",
        ),
        "TEXT": (
            "id", "positionX", "positionY", "rotation", "value", "fontStyleId",
            "locked",
        ),
        "RECT": (
            "id", "dotX1", "dotY1", "dotX2", "dotY2", "radiusX", "radiusY",
            "rotation", "styleId", "locked",
        ),
        "CIRCLE": ("id", "centerX", "centerY", "radius", "styleId", "locked"),
        "POLY": ("id", "points", "closed", "styleId", "locked"),
        "ARC": (
            "id", "startX", "startY", "referX", "referY", "endX", "endY",
            "styleId", "locked",
        ),
    },
}
V2_PCB_ATTR_XY = (
    "id", "groupId", "parentId", "layerId", "positionX", "positionY", "key",
    "value", "keyVisible", "valueVisible", "fontFamily", "fontSize",
    "strokeWidth", "bold", "italic", "origin", "angle", "reverse",
    "reverseExpansion", "mirror", "locked",
)
V2_PCB_ATTR_NOXY = tuple(
    name for name in V2_PCB_ATTR_XY if name not in ("positionX", "positionY")
)
V2_FAMILY = {
    "sch": "sch", "symbol": "sch",
    "pcb": "pcb", "footprint": "pcb", "panel": "pcb",
}


def v2_fields(kind, record):
    """Normalize one V2 array record into (id, fields dict)."""
    rtype, rest = record[0], record[1:]
    family = V2_FAMILY.get(kind)
    names = V2_SCHEMA.get(family, {}).get(rtype) if family else None
    if family == "pcb" and rtype == "ATTR":
        # Doc samples show ATTR both with and without x,y; detect by shape.
        has_xy = (
            len(rest) >= 7
            and (rest[4] is None or is_num(rest[4]))
            and (rest[5] is None or is_num(rest[5]))
            and isinstance(rest[6], str)
        )
        names = V2_PCB_ATTR_XY if has_xy else V2_PCB_ATTR_NOXY
    if family == "sch" and rtype in ("WIRE", "BUS") and len(rest) > 1:
        dots = rest[1]
        if isinstance(dots, list) and dots and all(is_num(v) for v in dots):
            rest = [rest[0], [dots]] + rest[2:]
    if names is None:
        fields = {"_raw": rest}
        rid = rest[0] if rest and isinstance(rest[0], (str, int)) else ""
        return str(rid), fields
    fields = {}
    for name, value in zip(names, rest):
        if name != "id":
            fields[name] = value
    if len(rest) > len(names):
        fields["_extra"] = rest[len(names):]
    return str(rest[0]) if rest else "", fields


# ===================================================================== documents
class Rec:
    __slots__ = ("type", "id", "f", "raw")

    def __init__(self, rtype, rid, fields, raw=None):
        self.type, self.id, self.f, self.raw = rtype, rid, fields, raw


V3_DOCTYPE_KIND = {
    "SCH_PAGE": "sch", "SYMBOL": "symbol", "PCB": "pcb", "FOOTPRINT": "footprint",
    "PANEL": "panel", "SCH": "schematic", "BOARD": "board", "DEVICE": "device",
    "BLOB": "blob", "INSTANCE": "instance", "PROJECT_CONFIG": "config",
}
V2_DOCTYPE_KIND = {
    "SCH": "sch", "SYMBOL": "symbol", "PCB": "pcb", "FOOTPRINT": "footprint",
    "PANEL": "panel", "INSTANCE": "instance",
}
EXT_KIND = {
    ".esch": "sch", ".epcb": "pcb", ".esym": "symbol", ".efoo": "footprint",
    ".epan": "panel",
}
# V3 PCB docs use mil; every other document kind uses 10 mil (see formats.md).
UNIT_MIL = {"pcb": 1.0, "footprint": 1.0, "panel": 1.0}
UUID_RE = re.compile(r"[0-9a-fA-F]{8}(?:-?[0-9a-fA-F]{4}){3}-?[0-9a-fA-F]{12}|[0-9a-fA-F]{16,}")
FALLBACK_LAYER_NAMES = {
    1: "TOP", 2: "BOTTOM", 3: "TOP_SILK", 4: "BOT_SILK", 5: "TOP_SOLDER_MASK",
    6: "BOT_SOLDER_MASK", 7: "TOP_PASTE_MASK", 8: "BOT_PASTE_MASK",
    9: "TOP_ASSEMBLY", 10: "BOT_ASSEMBLY", 11: "OUTLINE", 12: "MULTI",
    13: "DOCUMENT", 14: "MECHANICAL",
}


class Doc:
    def __init__(self, name, version, kind, doctype, head, recs, bad):
        self.name, self.version, self.kind = name, version, kind
        self.doctype, self.head, self.recs, self.bad = doctype, head, recs, bad
        self.title = ""
        self.deleted = False
        self.layers = {}
        self._index()

    def _index(self):
        self.by_type = collections.defaultdict(list)
        for rec in self.recs:
            self.by_type[rec.type].append(rec)
        self.meta = {}
        for rec in self.by_type.get("META", []):
            self.meta = rec.f
        self.title = str(self.meta.get("name") or self.meta.get("title") or "")
        self.layers = {}
        for rec in self.by_type.get("LAYER", []):
            self.layers[rec.id] = rec.f
        self.canvas = (self.by_type.get("CANVAS") or [Rec("", "", {})])[0].f

    @property
    def unit_mil(self):
        if self.version == "v2":
            return 10.0
        return UNIT_MIL.get(self.kind, 10.0)

    @property
    def uuid(self):
        return str(self.head.get("uuid", "")) if self.head else ""

    def attrs_of(self, parent_id):
        """ATTR key->value for a parent primitive id (all versions)."""
        result = {}
        for rec in self.by_type.get("ATTR", []):
            if rec.f.get("parentId") == parent_id and isinstance(rec.f.get("key"), str):
                result[rec.f["key"]] = rec.f.get("value")
        return result

    def layer_name(self, layer_id, fallback=None):
        info = self.layers.get(str(layer_id))
        if info:
            name = info.get("layerName") or info.get("layerType")
            if name:
                return str(name).upper().replace(" ", "_")
        if fallback is not None:
            return fallback.layer_name(layer_id)
        if is_num(layer_id) and int(layer_id) in FALLBACK_LAYER_NAMES and not self.layers:
            return FALLBACK_LAYER_NAMES[int(layer_id)]
        return str(layer_id)


def resolve_v3(streams):
    """Merge V3 streams of one document.

    Same (type, id): the larger ticket wins; on equal ticket the larger document
    `client` wins (as implemented per the official format-skill; the spec README
    states the opposite - see reference/formats.md), then the later line.
    Empty payload = deleted. DELETE_DOC with isDelete=true deletes the document.
    """
    best, order = {}, 0
    doc_deleted, doc_ticket = False, -1
    for client, entries in streams:
        for outer, inner in entries:
            rtype = str(outer.get("type"))
            ticket = outer.get("ticket")
            ticket = ticket if is_num(ticket) else 0
            if rtype == "DELETE_DOC":
                if ticket >= doc_ticket:
                    doc_ticket = ticket
                    doc_deleted = bool(inner.get("isDelete")) if isinstance(inner, dict) else False
                continue
            key = (rtype, str(outer.get("id", "")))
            if rtype == "PAD_NET" and isinstance(inner, dict):
                # id is the component id, shared by all its pads: add the pad number.
                key += (str(inner.get("padNum", inner.get("padId", ""))),)
            order += 1
            rank = (ticket, client or "", order)
            current = best.get(key)
            if current is None or rank >= current[0]:
                best[key] = (rank, inner)
    recs = []
    for (rtype, rid, *_), (_, inner) in best.items():
        if inner == "" or inner is None:
            continue
        fields = inner if isinstance(inner, dict) else {"_value": inner}
        recs.append(Rec(rtype, rid, fields))
    return recs, doc_deleted


class Project:
    def __init__(self, files):
        self.files = files
        self.docs, self.json_files = [], {}
        self._build()

    def _build(self):
        v3_groups = collections.OrderedDict()
        for name, data in sorted(self.files.items()):
            try:
                text = data.decode("utf-8-sig").strip()
            except UnicodeDecodeError:
                continue
            if not text:
                continue
            if _V3_FIRST.match(text):
                entries, bad = parse_v3(text)
                head = {}
                for outer, inner in entries:
                    if outer.get("type") == "DOCHEAD" and isinstance(inner, dict):
                        head = inner
                key = head.get("uuid") or name
                v3_groups.setdefault(key, []).append((name, head, entries, bad))
            elif text[0] == "[":
                records, bad = parse_v2(text)
                if records:
                    self._add_v2(name, records, bad)
            elif text[0] == "{":
                try:
                    self.json_files[name] = json.loads(text)
                except ValueError:
                    pass
        for group in v3_groups.values():
            self._add_v3(group)
        self._titles()

    def _add_v2(self, name, records, bad):
        doctype, head = "", {}
        for record in records[:10]:
            if record[0] == "DOCTYPE" and len(record) > 1:
                doctype = str(record[1]).upper()
            if record[0] == "HEAD" and len(record) > 1 and isinstance(record[1], dict):
                head = record[1]
        kind = V2_DOCTYPE_KIND.get(
            doctype, EXT_KIND.get(os.path.splitext(name)[1].lower(), "unknown")
        )
        recs = []
        for record in records:
            if record[0] in ("DOCTYPE", "HEAD"):
                continue
            rid, fields = v2_fields(kind, record)
            recs.append(Rec(record[0], rid, fields, record))
        self.docs.append(Doc(name, "v2", kind, doctype, head, recs, bad))

    def _add_v3(self, group):
        streams, bad, head = [], 0, {}
        for _, stream_head, entries, stream_bad in group:
            streams.append((str(stream_head.get("client", "")), entries))
            bad += stream_bad
            head = head or stream_head
        recs, deleted = resolve_v3(streams)
        recs = [r for r in recs if r.type != "DOCHEAD"]
        doctype = str(head.get("docType", "")).upper()
        name = group[0][0] + (f" (+{len(group) - 1} more streams)" if len(group) > 1 else "")
        kind = V3_DOCTYPE_KIND.get(
            doctype, EXT_KIND.get(os.path.splitext(group[0][0])[1].lower(), "unknown")
        )
        doc = Doc(name, "v3", kind, doctype, head, recs, bad)
        doc.deleted = deleted
        self.docs.append(doc)

    def _titles(self):
        names = {}
        for jname, obj in self.json_files.items():
            if not isinstance(obj, dict):
                continue
            for group in ("schematics", "pcbs", "symbols", "footprints", "devices"):
                value = obj.get(group)
                if isinstance(value, dict):
                    for uuid, item in value.items():
                        if isinstance(item, str):
                            names[uuid] = item
                        elif isinstance(item, dict):
                            title = item.get("name") or item.get("title")
                            if isinstance(title, str):
                                names[uuid] = title
        for doc in self.docs:
            if doc.title:
                continue
            for segment in re.split(r"[/!]", doc.name):
                if segment in names:
                    doc.title = names[segment]
                    break
        self.index = {}
        for doc in self.docs:
            keys = {doc.uuid} if doc.uuid else set()
            keys.update(UUID_RE.findall(doc.name))
            keys.update(seg for seg in re.split(r"[/!]", doc.name) if UUID_RE.fullmatch(seg))
            for key in keys:
                self.index.setdefault((doc.kind, key), doc)

    def find(self, kind, uuid):
        return self.index.get((kind, str(uuid))) if uuid else None

    def format_summary(self):
        versions = sorted({doc.version for doc in self.docs})
        label = "+".join(v.upper() for v in versions) or "unknown"
        markers = []
        if any(n.endswith("project2.json") for n in self.json_files):
            markers.append("project2.json")
        if any(n.endswith("project.json") and not n.endswith("project2.json") for n in self.json_files):
            markers.append("project.json")
        return label, markers


def project_docs(project, kinds=None):
    return [d for d in project.docs if not d.deleted and (kinds is None or d.kind in kinds)]


# ========================================================================== inspect
def colstats(records, maxcols=40):
    for index in range(min(max(len(r) for r in records), maxcols)):
        values = [r[index] for r in records if index < len(r)]
        types = dict(collections.Counter(type(v).__name__ for v in values))
        numbers = [v for v in values if is_num(v)]
        value_range = f" range[{min(numbers):g}..{max(numbers):g}]" if numbers else ""
        samples = []
        for value in values:
            sample = json.dumps(value, ensure_ascii=False)[:48]
            if sample not in samples:
                samples.append(sample)
            if len(samples) >= 3:
                break
        distinct = len({json.dumps(v) for v in values[:2000]})
        print(f"    [{index}] {types}{value_range} distinct~{distinct} e.g. {' | '.join(samples)}")


def keystats(recs):
    seen = collections.OrderedDict()
    for rec in recs:
        for key, value in rec.f.items():
            seen.setdefault(key, []).append(value)
    for key, values in seen.items():
        types = dict(collections.Counter(type(v).__name__ for v in values))
        samples = []
        for value in values:
            sample = json.dumps(value, ensure_ascii=False)[:48]
            if sample not in samples:
                samples.append(sample)
            if len(samples) >= 3:
                break
        print(f"    {key}: {types} e.g. {' | '.join(samples)}")


def cmd_inspect(args):
    project = Project(load(args.file))
    label, markers = project.format_summary()
    print(f"# {args.file}: format={label} members={len(project.files)} {' '.join(markers)}")
    for name, obj in sorted(project.json_files.items()):
        keys = list(obj)[:15] if isinstance(obj, dict) else f"list[{len(obj)}]"
        print(f"- {name}  json  keys={keys}")
        if args.detail and args.detail in name:
            print(json.dumps(obj, ensure_ascii=False, indent=1)[:6000])
    for doc in project.docs:
        histogram = collections.Counter(r.type for r in doc.recs)
        state = " DELETED" if doc.deleted else ""
        print(
            f"- {doc.name}  {doc.version.upper()} kind={doc.kind} doctype={doc.doctype} "
            f"title={doc.title!r} uuid={doc.uuid or '-'} records={len(doc.recs)} "
            f"unit={doc.unit_mil:g}mil unparsed={doc.bad}{state}"
        )
        print("    types:", dict(histogram.most_common()))
        if args.detail and args.detail in doc.name:
            print("    head:", json.dumps(doc.head, ensure_ascii=False)[:400])
            for rtype in histogram:
                typed = [r for r in doc.recs if r.type == rtype]
                print(f"  == {rtype} x{len(typed)}")
                if doc.version == "v2":
                    colstats([r.raw for r in typed if r.raw])
                    print("    normalized:", json.dumps(typed[0].f, ensure_ascii=False)[:300])
                else:
                    keystats(typed)
                print("    sample:", json.dumps(typed[0].raw if typed[0].raw else typed[0].f, ensure_ascii=False)[:300])
    if not project.docs:
        print("no records recognized: not a V2/V3 EasyEDA Pro project?", file=sys.stderr)


# ============================================================================= dump
def safe_filename(name):
    flattened = name.replace("/", "__").replace("\\", "__")
    return re.sub(r"[^\w.-]", "_", flattened)


def cmd_dump(args):
    os.makedirs(args.outdir, exist_ok=True)
    project = Project(load(args.file))
    for name, data in project.files.items():
        with open(os.path.join(args.outdir, safe_filename(name)), "wb") as target:
            target.write(data)
    for doc in project.docs:
        by_type = collections.defaultdict(list)
        for rec in doc.recs:
            by_type[rec.type].append({"id": rec.id, **rec.f})
        path = os.path.join(args.outdir, safe_filename(doc.name) + ".normalized.json")
        with open(path, "w", encoding="utf-8") as target:
            json.dump(
                {"version": doc.version, "kind": doc.kind, "doctype": doc.doctype,
                 "head": doc.head, "unit_mil": doc.unit_mil, "by_type": by_type},
                target, ensure_ascii=False, indent=0,
            )
    print("written to", args.outdir)


# ============================================================================ parts
PART_KEYS = ["Designator", "Name", "Device", "Value", "Footprint",
             "Manufacturer Part", "Supplier Part"]


def device_attrs(project, uuid):
    device = project.find("device", uuid)
    if device and isinstance(device.meta.get("attributes"), dict):
        return device.meta["attributes"], device.title
    for obj in project.json_files.values():
        devices = obj.get("devices") if isinstance(obj, dict) else None
        if isinstance(devices, dict) and isinstance(devices.get(uuid), dict):
            item = devices[uuid]
            attributes = item.get("attributes") if isinstance(item.get("attributes"), dict) else item
            return attributes, str(item.get("name") or item.get("title") or "")
    return {}, ""


def component_attrs(doc, rec):
    attributes = {}
    inline = rec.f.get("data") if doc.kind in ("sch", "symbol") else rec.f.get("attrs")
    if isinstance(inline, dict):
        attributes.update({k: v for k, v in inline.items() if isinstance(v, (str, int, float))})
    attributes.update(doc.attrs_of(rec.id))
    return attributes


def cmd_parts(args):
    project = Project(load(args.file))
    print("\t".join(["doc", "id"] + PART_KEYS + ["device_name", "other"]))
    for doc in project_docs(project, ("sch", "pcb")):
        for rec in doc.by_type.get("COMPONENT", []):
            attrs = component_attrs(doc, rec)
            dev_attrs, dev_name = device_attrs(project, attrs.get("Device"))
            merged = {**dev_attrs, **attrs}
            other = {k: v for k, v in merged.items() if k not in PART_KEYS}
            fields = [str(merged.get(key, "")) for key in PART_KEYS]
            print("\t".join([doc.title or doc.name, rec.id] + fields + [dev_name, json.dumps(other, ensure_ascii=False)[:300]]))


def cmd_nets(args):
    project = Project(load(args.file))
    for doc in project_docs(project, ("pcb",)):
        designators = {
            rec.id: component_attrs(doc, rec).get("Designator", rec.id)
            for rec in doc.by_type.get("COMPONENT", [])
        }
        nets = collections.defaultdict(list)
        for rec in doc.by_type.get("PAD_NET", []):
            nets[str(rec.f.get("padNet") or "")].append(f"{designators.get(rec.id, rec.id)}.{rec.f.get('padNum')}")
        print(f"# {doc.title or doc.name}: {len(nets)} nets")
        for net in sorted(nets):
            print(f"{net or '(none)'}\t{' '.join(sorted(nets[net]))}")


# =========================================================================== render
PALETTE = ["#d33", "#36d", "#2a2", "#c80", "#a0a", "#0aa", "#777", "#e60"]
LAYER_COLORS = [  # substring of upper-case layer name -> color
    ("SILK", "#b8a800"), ("MASK", "#6aa66a"), ("PASTE", "#aaaaaa"),
    ("ASSEMBLY", "#888888"), ("OUTLINE", "#e09000"), ("MULTI", "#777777"),
    ("DOCUMENT", "#999999"), ("MECHANICAL", "#999999"), ("BOTTOM", "#2a55d0"),
    ("TOP", "#d02828"), ("INNER", "#b040b0"),
]
HIDDEN_BY_DEFAULT = ("MASK", "PASTE")
DEFAULT_PROFILE = {"flip_y": True, "unit_scale": 1.0, "layer_colors": {}, "pin_dir_offset": 180, "hide": []}


def esc(value):
    return (str(value).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;").replace("'", "&apos;"))


def hex_color(value):
    return value if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{3,8}", value) else None


def merge_profile(base, override):
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            merge_profile(base[key], value)
        else:
            base[key] = value
    return base


def flip_layer(name):
    if name == "TOP":
        return "BOTTOM"
    if name == "BOTTOM":
        return "TOP"
    if name.startswith("TOP_"):
        return "BOT_" + name[4:]
    if name.startswith("BOT_"):
        return "TOP_" + name[4:]
    if name.startswith("BOTTOM_"):
        return "TOP_" + name[7:]
    return name


class Xf:
    """Symbol/footprint local -> parent transform: rotate CCW, mirror x, translate."""

    def __init__(self, dx=0.0, dy=0.0, rot=0.0, mirror=False):
        self.dx, self.dy, self.rot, self.mirror = dx, dy, rot, mirror
        self.cos, self.sin = math.cos(math.radians(rot)), math.sin(math.radians(rot))

    def pt(self, x, y):
        rx, ry = x * self.cos - y * self.sin, x * self.sin + y * self.cos
        if self.mirror:
            rx = -rx
        return rx + self.dx, ry + self.dy

    def ang(self, a):
        a = (a or 0) + self.rot
        return -a if self.mirror else a


IDENTITY = Xf()


class Svg:
    def __init__(self, profile):
        self.scale = profile.get("unit_scale", 1.0)
        self.flip = profile.get("flip_y", True)
        self.groups = collections.defaultdict(list)
        self.xs, self.ys = [], []
        self.stats = collections.defaultdict(lambda: [0, 0])

    def pt(self, x, y):
        return x * self.scale, (-y if self.flip else y) * self.scale

    def rot(self, deg):  # data CCW degrees -> SVG rotate() argument
        return -deg if self.flip else deg

    def visual_ccw(self, mirrored):
        return self.flip != mirrored

    def add(self, group, fragment, points):
        self.groups[group].append(fragment)
        for x, y in points:
            self.xs.append(x)
            self.ys.append(y)

    def count(self, rtype, ok):
        self.stats[rtype][0 if ok else 1] += 1

    def finish(self, width=1600):
        for rtype, (drawn, skipped) in self.stats.items():
            print(f"  {rtype}: drawn={drawn} skipped={skipped}" + ("  <-- check fields" if skipped else ""), file=sys.stderr)
        if not self.xs:
            return None
        span = max(self.xs) - min(self.xs) + max(self.ys) - min(self.ys)
        margin = 0.03 * span + 1
        x0, y0 = min(self.xs) - margin, min(self.ys) - margin
        w, h = max(self.xs) - min(self.xs) + 2 * margin, max(self.ys) - min(self.ys) + 2 * margin
        body = "".join(f'<g id="layer-{esc(name)}">{"".join(frags)}</g>' for name, frags in self.groups.items())
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x0} {y0} {w} {h}" '
                f'width="{width}" height="{width * h / w}"><rect x="{x0}" y="{y0}" width="{w}" '
                f'height="{h}" fill="#fff"/>{body}</svg>')


def arc_d(svg, p1, p2, angle, xf_mirror=False):
    """SVG path segment 'A ...' from p1 to p2 (both data coords already transformed by Xf)."""
    q1, q2 = svg.pt(*p1), svg.pt(*p2)
    chord = math.dist(q1, q2)
    theta = math.radians(abs(angle))
    if chord == 0 or theta == 0 or not is_num(angle):
        return f"L{q2[0]},{q2[1]}"
    radius = chord / (2 * math.sin(min(theta, math.pi) / 2)) if theta < 2 * math.pi else chord
    ccw = svg.visual_ccw(xf_mirror) == (angle > 0)
    large = 1 if abs(angle) > 180 else 0
    return f"A{radius},{radius} 0 {large} {0 if ccw else 1} {q2[0]},{q2[1]}"


def path_d(svg, path, xf=IDENTITY):
    """Convert V3 single/complex polygon (also used by V2) to an SVG path string."""
    if not isinstance(path, list) or not path:
        return ""
    if isinstance(path[0], list):  # complex polygon
        return " ".join(filter(None, (path_d(svg, sub, xf) for sub in path)))
    if path[0] == "R" and len(path) >= 5:
        _, x, y, w, h = path[:5]
        corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
        pts = [svg.pt(*xf.pt(cx, cy)) for cx, cy in corners]
        return "M" + " L".join(f"{a},{b}" for a, b in pts) + " Z"
    if path[0] == "CIRCLE" and len(path) >= 4:
        _, cx, cy, r = path[:4]
        (px, py), (qx, qy) = svg.pt(*xf.pt(cx - r, cy)), svg.pt(*xf.pt(cx + r, cy))
        rad = abs(r * svg.scale)
        return f"M{px},{py} A{rad},{rad} 0 1 0 {qx},{qy} A{rad},{rad} 0 1 0 {px},{py} Z"
    if len(path) < 2 or not (is_num(path[0]) and is_num(path[1])):
        return ""
    cur = (path[0], path[1])
    sx, sy = svg.pt(*xf.pt(*cur))
    parts, i, mode = [f"M{sx},{sy}"], 2, "L"
    while i < len(path):
        token = path[i]
        if isinstance(token, str):
            mode = token
            i += 1
            continue
        if mode == "L" and i + 1 < len(path):
            cur = (path[i], path[i + 1])
            x, y = svg.pt(*xf.pt(*cur))
            parts.append(f"L{x},{y}")
            i += 2
        elif mode in ("ARC", "CARC") and i + 2 < len(path):
            end = (path[i + 1], path[i + 2])
            parts.append(arc_d(svg, xf.pt(*cur), xf.pt(*end), path[i], xf.mirror))
            cur = end
            i += 3
        elif mode == "C" and i + 5 < len(path):
            pts = [svg.pt(*xf.pt(path[i + k], path[i + k + 1])) for k in (0, 2, 4)]
            parts.append("C" + " ".join(f"{a},{b}" for a, b in pts))
            cur = (path[i + 4], path[i + 5])
            i += 6
        else:
            break
    return " ".join(parts)


def path_points(path):
    out = []

    def walk(item):
        if isinstance(item, list):
            nums = [v for v in item if is_num(v)]
            if len(nums) == len(item):
                out.extend(zip(item[0::2], item[1::2]))
            else:
                for child in item:
                    walk(child)
    walk(path)
    return out


# ---------------------------------------------------------------------- PCB render
class PcbCtx:
    def __init__(self, doc, project, profile, only, net, all_layers, expand_fp):
        self.doc, self.project, self.profile = doc, project, profile
        self.only, self.net, self.all_layers, self.expand_fp = only, net, all_layers, expand_fp
        self.svg = Svg(profile)
        self.colors = {}
        for lid, info in doc.layers.items():
            name = doc.layer_name(lid)
            color = hex_color(info.get("activeColor"))
            if color:
                self.colors[name] = color

    def color(self, name):
        override = self.profile.get("layer_colors", {})
        if name in override:
            return override[name]
        if name in self.colors:
            return self.colors[name]
        for key, value in LAYER_COLORS:
            if key in name:
                return value
        return PALETTE[sum(map(ord, name)) % len(PALETTE)]

    def wanted(self, name):
        if self.only:
            return any(token in name for token in self.only)
        return self.all_layers or not any(h in name for h in HIDDEN_BY_DEFAULT)

    def opacity(self, net):
        if self.net and net is not None:
            return 1.0 if net == self.net else 0.12
        return 1.0


def draw_pad(ctx, f, name, color, xf, opacity, src_doc):
    svg = ctx.svg
    x, y, shape = f.get("centerX"), f.get("centerY"), f.get("defaultPad")
    if not (is_num(x) and is_num(y)):
        return False
    cx, cy = svg.pt(*xf.pt(x, y))
    kind = shape[0] if isinstance(shape, list) and shape else "ROUND"
    w = shape[1] if isinstance(shape, list) and len(shape) > 1 and is_num(shape[1]) else 10
    h = shape[2] if isinstance(shape, list) and len(shape) > 2 and is_num(shape[2]) else w
    angle = xf.ang(f.get("padAngle") if is_num(f.get("padAngle")) else 0)
    rot = f'transform="rotate({svg.rot(angle)} {cx} {cy})"'
    sw, sh = w * svg.scale, h * svg.scale
    attrs = f'fill="{esc(color)}" opacity="{opacity * 0.85}" {rot}'
    if kind == "RECT":
        radius = shape[3] * svg.scale if len(shape) > 3 and is_num(shape[3]) else 0
        radius = min(max(radius, 0), min(sw, sh) / 2)
        frag = f'<rect x="{cx - sw / 2}" y="{cy - sh / 2}" width="{sw}" height="{sh}" rx="{radius}" {attrs}/>'
    elif kind == "NGON" and len(shape) > 2 and is_num(shape[2]):
        sides = max(3, int(shape[2]))
        rad = sw / 2
        pts = " ".join(f"{cx + rad * math.cos(2 * math.pi * k / sides)},{cy + rad * math.sin(2 * math.pi * k / sides)}" for k in range(sides))
        frag = f'<polygon points="{pts}" {attrs}/>'
    else:  # ROUND, POLY and unknown shapes: ellipse / rounded rect fallback
        frag = f'<rect x="{cx - sw / 2}" y="{cy - sh / 2}" width="{sw}" height="{sh}" rx="{min(sw, sh) / 2}" {attrs}/>'
    hole = f.get("hole")
    if isinstance(hole, list) and len(hole) > 1 and is_num(hole[1]) and hole[1] > 0:
        hw = hole[1] * svg.scale
        hh = (hole[2] if len(hole) > 2 and is_num(hole[2]) else hole[1]) * svg.scale
        frag += f'<rect x="{cx - hw / 2}" y="{cy - hh / 2}" width="{hw}" height="{hh}" rx="{min(hw, hh) / 2 if hole[0] == "ROUND" else 0}" fill="#fff" {rot}/>'
    svg.add(name, frag, [(cx - sw, cy - sh), (cx + sw, cy + sh)])
    return True


def draw_pcb_prims(ctx, doc, xf, bottom, layer_doc):
    """Draw LINE/ARC/VIA/PAD/POLY/FILL/STRING records of doc; xf maps local->board."""
    svg = ctx.svg

    def lname(lid):
        name = doc.layer_name(lid, fallback=layer_doc)
        return flip_layer(name) if bottom else name

    for rec in doc.recs:
        f, t = rec.f, rec.type
        if t not in ("LINE", "ARC", "CARC", "VIA", "PAD", "POLY", "FILL", "STRING"):
            continue
        name = lname(f.get("layerId")) if t != "VIA" else "VIA"
        if t != "VIA" and not ctx.wanted(name):
            continue
        color = "#888" if t == "VIA" else ctx.color(name)
        net = f.get("netName") if "netName" in f else None
        op = ctx.opacity(net)
        ok = False
        if t == "LINE":
            v = [f.get(k) for k in ("startX", "startY", "endX", "endY")]
            if all(map(is_num, v)):
                a, b = svg.pt(*xf.pt(v[0], v[1])), svg.pt(*xf.pt(v[2], v[3]))
                w = (f.get("width") if is_num(f.get("width")) else 1) * svg.scale
                svg.add(name, f'<line x1="{a[0]}" y1="{a[1]}" x2="{b[0]}" y2="{b[1]}" stroke="{esc(color)}" stroke-width="{w}" stroke-linecap="round" opacity="{op}"/>', [a, b])
                ok = True
        elif t in ("ARC", "CARC"):
            v = [f.get(k) for k in ("startX", "startY", "endX", "endY", "angle")]
            if all(map(is_num, v)):
                a = svg.pt(*xf.pt(v[0], v[1]))
                seg = arc_d(svg, xf.pt(v[0], v[1]), xf.pt(v[2], v[3]), v[4], xf.mirror)
                end = svg.pt(*xf.pt(v[2], v[3]))
                w = (f.get("width") if is_num(f.get("width")) else 1) * svg.scale
                svg.add(name, f'<path d="M{a[0]},{a[1]} {seg}" fill="none" stroke="{esc(color)}" stroke-width="{w}" stroke-linecap="round" opacity="{op}"/>', [a, end])
                ok = True
        elif t == "VIA":
            if is_num(f.get("centerX")) and is_num(f.get("centerY")) and is_num(f.get("viaDiameter")):
                c = svg.pt(*xf.pt(f["centerX"], f["centerY"]))
                r = f["viaDiameter"] * svg.scale / 2
                hr = (f.get("holeDiameter") or 0) * svg.scale / 2 if is_num(f.get("holeDiameter")) else 0
                svg.add("VIA", f'<circle cx="{c[0]}" cy="{c[1]}" r="{r}" fill="#999" opacity="{op * 0.8}"/><circle cx="{c[0]}" cy="{c[1]}" r="{hr}" fill="#fff"/>', [(c[0] - r, c[1] - r), (c[0] + r, c[1] + r)])
                ok = True
        elif t == "PAD":
            ok = draw_pad(ctx, f, name, color, xf, op, doc)
        elif t in ("POLY", "FILL"):
            d = path_d(svg, f.get("path"), xf)
            if d:
                pts = [svg.pt(*xf.pt(x, y)) for x, y in path_points(f.get("path"))]
                w = (f.get("width") if is_num(f.get("width")) else 1) * svg.scale
                filled = t == "FILL" and f.get("fillStyle") != 1
                fill = f'fill="{esc(color)}" fill-opacity="0.35" fill-rule="evenodd"' if t == "FILL" else 'fill="none"'
                svg.add(name, f'<path d="{d}" {fill} stroke="{esc(color)}" stroke-width="{w}" opacity="{op}"/>', pts)
                ok = True
        elif t == "STRING":
            if is_num(f.get("positionX")) and is_num(f.get("positionY")) and f.get("text") not in (None, ""):
                p = svg.pt(*xf.pt(f["positionX"], f["positionY"]))
                size = (f.get("fontSize") if is_num(f.get("fontSize")) else 20) * svg.scale
                svg.add(name, f'<text x="{p[0]}" y="{p[1]}" font-size="{size}" fill="{esc(color)}">{esc(f["text"])}</text>', [p])
                ok = True
        svg.count(t, ok)


def render_pcb(doc, project, profile, only, net, all_layers, expand_fp):
    ctx = PcbCtx(doc, project, profile, only, net, all_layers, expand_fp)
    svg = ctx.svg
    draw_pcb_prims(ctx, doc, IDENTITY, False, None)
    for rec in doc.by_type.get("COMPONENT", []):
        f = rec.f
        if not (is_num(f.get("positionX")) and is_num(f.get("positionY"))):
            svg.count("COMPONENT", False)
            continue
        attrs = component_attrs(doc, rec)
        bottom = doc.layer_name(f.get("layerId")).startswith("BOT")
        if expand_fp:
            footprint = project.find("footprint", attrs.get("Footprint"))
            if footprint:
                xf = Xf(f["positionX"], f["positionY"], f.get("angle") or 0, bottom)
                draw_pcb_prims(ctx, footprint, xf, bottom, doc)
        p = svg.pt(f["positionX"], f["positionY"])
        label = attrs.get("Designator", "")
        svg.add("COMPONENT", f'<circle cx="{p[0]}" cy="{p[1]}" r="{3 * svg.scale}" fill="#c00"/>'
                + (f'<text x="{p[0] + 4 * svg.scale}" y="{p[1] - 4 * svg.scale}" font-size="{12 * svg.scale}" fill="#000">{esc(label)}</text>' if label else ""), [p])
        svg.count("COMPONENT", True)
    # draw bottom layers first so TOP ends up on top
    order = sorted(svg.groups, key=lambda n: (0 if n.startswith("BOT") else 2 if n in ("COMPONENT",) else 1, n))
    svg.groups = collections.OrderedDict((k, svg.groups[k]) for k in order)
    return svg.finish()


# ---------------------------------------------------------------- schematic render
def draw_sch_prims(svg, doc, xf, part, project, depth, color_override=None):
    """Draw schematic primitives; part filters symbol sub-libraries (partId)."""
    stroke = color_override or "#800"
    for rec in doc.recs:
        f, t = rec.f, rec.type
        if t not in ("WIRE", "BUS", "RECT", "POLY", "CIRCLE", "ARC", "BEZIER", "ELLIPSE", "TEXT", "PIN", "COMPONENT"):
            continue
        if part is not None and t != "COMPONENT" and str(f.get("partId", "")) != part:
            continue
        group = {"WIRE": "wire", "BUS": "bus", "PIN": "pin", "TEXT": "text"}.get(t, "shape")
        ok = False
        if t in ("WIRE", "BUS"):
            for seg in f.get("dots") or []:
                pts = [svg.pt(*xf.pt(a, b)) for a, b in zip(seg[0::2], seg[1::2])] if isinstance(seg, list) else []
                if len(pts) >= 2:
                    w = (4 if t == "BUS" else 1.5) * svg.scale
                    svg.add(group, f'<polyline points="{" ".join(f"{a},{b}" for a, b in pts)}" fill="none" stroke="{"#06a" if t == "BUS" else "#080"}" stroke-width="{w}"/>', pts)
                    ok = True
            net = doc.attrs_of(rec.id).get("NET")
            net_attr = next((r for r in doc.by_type.get("ATTR", []) if r.f.get("parentId") == rec.id and r.f.get("key") == "NET"), None)
            if net_attr and net_attr.f.get("valueVisible") and is_num(net_attr.f.get("positionX")) and is_num(net_attr.f.get("positionY")) and net:
                p = svg.pt(*xf.pt(net_attr.f["positionX"], net_attr.f["positionY"]))
                svg.add("netlabel", f'<text x="{p[0]}" y="{p[1]}" font-size="{8 * svg.scale}" fill="#060">{esc(net)}</text>', [p])
        elif t == "RECT":
            v = [f.get(k) for k in ("dotX1", "dotY1", "dotX2", "dotY2")]
            if all(map(is_num, v)):
                pts = [svg.pt(*xf.pt(v[0], v[1])), svg.pt(*xf.pt(v[2], v[1])), svg.pt(*xf.pt(v[2], v[3])), svg.pt(*xf.pt(v[0], v[3]))]
                svg.add(group, f'<polygon points="{" ".join(f"{a},{b}" for a, b in pts)}" fill="none" stroke="{stroke}" stroke-width="{svg.scale}"/>', pts)
                ok = True
        elif t == "POLY":
            raw = f.get("points") or []
            pts = [svg.pt(*xf.pt(a, b)) for a, b in zip(raw[0::2], raw[1::2])]
            if len(pts) >= 2:
                tag = "polygon" if f.get("closed") else "polyline"
                svg.add(group, f'<{tag} points="{" ".join(f"{a},{b}" for a, b in pts)}" fill="none" stroke="{stroke}" stroke-width="{svg.scale}"/>', pts)
                ok = True
        elif t == "CIRCLE":
            if all(is_num(f.get(k)) for k in ("centerX", "centerY", "radius")):
                c = svg.pt(*xf.pt(f["centerX"], f["centerY"]))
                r = f["radius"] * svg.scale
                svg.add(group, f'<circle cx="{c[0]}" cy="{c[1]}" r="{r}" fill="none" stroke="{stroke}" stroke-width="{svg.scale}"/>', [(c[0] - r, c[1] - r), (c[0] + r, c[1] + r)])
                ok = True
        elif t == "ARC":
            v = [f.get(k) for k in ("startX", "startY", "referX", "referY", "endX", "endY")]
            if all(map(is_num, v)):
                a, m, e = (svg.pt(*xf.pt(v[0], v[1])), svg.pt(*xf.pt(v[2], v[3])), svg.pt(*xf.pt(v[4], v[5])))
                # 3-point arc -> circle through a, m, e
                d = 2 * (a[0] * (m[1] - e[1]) + m[0] * (e[1] - a[1]) + e[0] * (a[1] - m[1]))
                if abs(d) < 1e-9:
                    path = f"M{a[0]},{a[1]} L{e[0]},{e[1]}"
                else:
                    ux = ((a[0]**2 + a[1]**2) * (m[1] - e[1]) + (m[0]**2 + m[1]**2) * (e[1] - a[1]) + (e[0]**2 + e[1]**2) * (a[1] - m[1])) / d
                    uy = ((a[0]**2 + a[1]**2) * (e[0] - m[0]) + (m[0]**2 + m[1]**2) * (a[0] - e[0]) + (e[0]**2 + e[1]**2) * (m[0] - a[0])) / d
                    r = math.dist((ux, uy), a)
                    cross = (m[0] - a[0]) * (e[1] - a[1]) - (m[1] - a[1]) * (e[0] - a[0])
                    ang_a, ang_e = math.atan2(a[1] - uy, a[0] - ux), math.atan2(e[1] - uy, e[0] - ux)
                    sweep = 1 if cross > 0 else 0
                    span = (ang_e - ang_a) % (2 * math.pi)
                    large = 1 if (span > math.pi) == (sweep == 1) else 0
                    path = f"M{a[0]},{a[1]} A{r},{r} 0 {large} {sweep} {e[0]},{e[1]}"
                svg.add(group, f'<path d="{path}" fill="none" stroke="{stroke}" stroke-width="{svg.scale}"/>', [a, e])
                ok = True
        elif t == "TEXT":
            if is_num(f.get("positionX")) and is_num(f.get("positionY")) and f.get("value") not in (None, ""):
                p = svg.pt(*xf.pt(f["positionX"], f["positionY"]))
                size = (f.get("fontSize") if is_num(f.get("fontSize")) else 10) * svg.scale
                svg.add(group, f'<text x="{p[0]}" y="{p[1]}" font-size="{size}" fill="#000">{esc(f["value"])}</text>', [p])
                ok = True
        elif t == "PIN":
            if all(is_num(f.get(k)) for k in ("positionX", "positionY", "length")):
                direction = math.radians((f.get("rotation") or 0) + svg.profile_pin_offset)
                x, y = f["positionX"], f["positionY"]
                ex, ey = x + f["length"] * math.cos(direction), y + f["length"] * math.sin(direction)
                a, b = svg.pt(*xf.pt(x, y)), svg.pt(*xf.pt(ex, ey))
                svg.add(group, f'<line x1="{a[0]}" y1="{a[1]}" x2="{b[0]}" y2="{b[1]}" stroke="#a00" stroke-width="{svg.scale}"/><circle cx="{a[0]}" cy="{a[1]}" r="{1.5 * svg.scale}" fill="#a00"/>', [a, b])
                ok = True
        elif t == "COMPONENT" and part is None:
            ok = draw_sch_component(svg, doc, rec, xf, project, depth)
        if t != "COMPONENT" or part is None:
            if depth == 0:
                svg.count(t, ok)


def draw_sch_component(svg, doc, rec, xf, project, depth):
    f = rec.f
    if not (is_num(f.get("positionX")) and is_num(f.get("positionY"))):
        return False
    attrs = component_attrs(doc, rec)
    cxf = Xf(f["positionX"], f["positionY"], f.get("rotation") or 0, bool(f.get("isMirror")))
    symbol = project.find("symbol", attrs.get("Symbol"))
    if symbol is None:
        dev_attrs, _ = device_attrs(project, attrs.get("Device"))
        symbol = project.find("symbol", dev_attrs.get("Symbol"))
    if symbol is not None and depth < 2:
        draw_sch_prims(svg, symbol, cxf, str(f.get("partId") or ""), project, depth + 1)
    p = svg.pt(*xf.pt(f["positionX"], f["positionY"]))
    label = attrs.get("Designator", "")
    value = attrs.get("Value", "")
    svg.add("component", f'<circle cx="{p[0]}" cy="{p[1]}" r="{2 * svg.scale}" fill="#a00"/>'
            + (f'<text x="{p[0] + 3 * svg.scale}" y="{p[1] - 3 * svg.scale}" font-size="{9 * svg.scale}" fill="#000">{esc(label)} {esc(value)}</text>' if (label or value) else ""), [p])
    return True


def render_sch(doc, project, profile):
    svg = Svg(profile)
    svg.profile_pin_offset = profile.get("pin_dir_offset", 180)
    draw_sch_prims(svg, doc, IDENTITY, None, project, 0)
    return svg.finish()


def to_png(svg_path, png_path, width=2000):
    try:
        import cairosvg
    except ImportError:
        cairosvg = None
    if cairosvg:
        try:
            cairosvg.svg2png(url=svg_path, write_to=png_path, output_width=width)
            return True
        except Exception as error:
            print(f"  cairosvg failed: {error}", file=sys.stderr)
    commands = (
        ["rsvg-convert", "-w", str(width), "-o", png_path, svg_path],
        ["inkscape", svg_path, "-w", str(width), "-o", png_path],
        ["magick", svg_path, "-resize", f"{width}x", png_path],
    )
    for command in commands:
        if shutil.which(command[0]):
            result = subprocess.run(command, capture_output=True, text=True)
            if result.returncode == 0:
                return True
            print(f"  {command[0]} failed: {(result.stderr or result.stdout).strip()}", file=sys.stderr)
    return False


def cmd_render(args):
    profile = copy.deepcopy(DEFAULT_PROFILE)
    if args.profile:
        with open(args.profile, encoding="utf-8") as source:
            merge_profile(profile, json.load(source))
    if args.no_flip:
        profile["flip_y"] = False
    only = [t.strip().upper() for t in args.layers.split(",")] if args.layers else None
    project = Project(load(args.file))
    os.makedirs(args.outdir, exist_ok=True)
    rendered = 0
    for doc in project_docs(project, (args.kind,)):
        label = doc.title or doc.name
        if args.doc and args.doc not in doc.name and args.doc not in doc.title:
            continue
        print(f"[{label}] ({doc.version.upper()} {doc.kind}, {len(doc.recs)} records)", file=sys.stderr)
        if args.kind == "pcb":
            svg = render_pcb(doc, project, profile, only, args.net, args.all_layers, not args.no_footprints)
        else:
            svg = render_sch(doc, project, profile)
        if not svg:
            print("  nothing drawn - run `inspect --detail` on this document", file=sys.stderr)
            continue
        base = os.path.join(args.outdir, safe_filename(label if doc.title else doc.name))
        with open(base + ".svg", "w", encoding="utf-8") as target:
            target.write(svg)
        rendered += 1
        print(base + ".svg")
        if args.png:
            if to_png(base + ".svg", base + ".png"):
                print(base + ".png")
            else:
                print("  PNG unavailable: install cairosvg, rsvg-convert, inkscape, or ImageMagick", file=sys.stderr)
    if not rendered:
        print(f"no '{args.kind}' documents rendered; run inspect first", file=sys.stderr)


# ============================================================================= main
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("inspect")
    c.add_argument("file")
    c.add_argument("--detail")
    c.set_defaults(func=cmd_inspect)

    c = sub.add_parser("dump")
    c.add_argument("file")
    c.add_argument("--outdir", default="epro_dump")
    c.set_defaults(func=cmd_dump)

    c = sub.add_parser("parts")
    c.add_argument("file")
    c.set_defaults(func=cmd_parts)

    c = sub.add_parser("nets")
    c.add_argument("file")
    c.set_defaults(func=cmd_nets)

    c = sub.add_parser("render")
    c.add_argument("file")
    c.add_argument("--kind", choices=("sch", "pcb"), required=True)
    c.add_argument("--doc", help="substring of document name or title")
    c.add_argument("--profile", help="JSON: flip_y, unit_scale, layer_colors{NAME:color}, pin_dir_offset")
    c.add_argument("--layers", help="comma list of layer-name substrings, e.g. TOP,OUTLINE")
    c.add_argument("--all-layers", action="store_true", help="also draw solder mask/paste layers")
    c.add_argument("--no-footprints", action="store_true", help="do not expand footprint docs into PCB components")
    c.add_argument("--no-flip", action="store_true", help="do not mirror Y (default mirrors so +Y is up)")
    c.add_argument("--net")
    c.add_argument("--outdir", default="epro_out")
    c.add_argument("--png", action="store_true")
    c.set_defaults(func=cmd_render)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
