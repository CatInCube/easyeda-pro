#!/usr/bin/env python3
"""Inspect EasyEDA Pro project containers and optionally render document records.

Commands:
  inspect FILE [--detail SUBSTRING]
  dump FILE [--outdir DIR]
  parts FILE
  render FILE --kind sch|pcb [--profile JSON] [--png]

Field indexes in DEFAULT_PROFILE are unverified guesses. Inspect real records
before using them to draw conclusions.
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


# ---------------------------------------------------------------- containers
def sqlite_members(data):
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as temp:
        temp.write(data)
        path = temp.name
    try:
        with sqlite3.connect(path) as con:
            tables = con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
            for (table,) in tables:
                # Table names come from an untrusted SQLite file; quote identifiers.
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
        os.unlink(path)


def expand(name, data, out, depth=0):
    if depth < MAX_NESTING:
        if data[:4] == b"PK\x03\x04":
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    for item in archive.infolist():
                        if item.is_dir():
                            continue
                        child = (
                            item.filename
                            if depth == 0
                            else f"{name}!/{item.filename}"
                        )
                        expand(child, archive.read(item), out, depth + 1)
                return
            except zipfile.BadZipFile:
                pass
        if data[:2] == b"\x1f\x8b":
            try:
                expand(name, gzip.decompress(data), out, depth + 1)
                return
            except (OSError, EOFError):
                pass
        if data.startswith(b"SQLite format 3"):
            for child_name, child_data in sqlite_members(data):
                expand(f"{name}!/{child_name}", child_data, out, depth + 1)
            return
    out[name] = data


def load(path):
    files = {}
    with open(path, "rb") as source:
        expand(os.path.basename(path), source.read(), files)
    return files


# ------------------------------------------------------------------- parsing
def is_record(value):
    return isinstance(value, list) and bool(value) and isinstance(value[0], str)


def parse(data):
    """Return parsed JSON or JSON-line records, or None for unknown content."""
    try:
        text = data.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None
    if not text or text[0] not in "[{":
        return None

    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return {"kind": "json", "obj": obj}
        if isinstance(obj, list):
            if is_record(obj):
                return {"kind": "records", "recs": [obj], "bad": 0}
            if obj and all(is_record(item) for item in obj):
                return {"kind": "records", "recs": obj, "bad": 0}
            return {"kind": "json", "obj": obj}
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
    return {"kind": "records", "recs": records, "bad": bad} if records else None


def doctype(records):
    for record in records[:10]:
        if record[0] == "DOCTYPE" and len(record) > 1:
            return str(record[1]).upper()
    return None


def doc_kind(name, records):
    document_type = doctype(records) or ""
    for kind, keys in (
        ("sch", ("SCH",)),
        ("pcb", ("PCB",)),
        ("symbol", ("SYM",)),
        ("footprint", ("FOOT", "FPT")),
        ("panel", ("PANEL",)),
    ):
        if any(key in document_type for key in keys):
            return kind
    extensions = {
        ".esch": "sch",
        ".epcb": "pcb",
        ".esym": "symbol",
        ".efoo": "footprint",
    }
    return extensions.get(os.path.splitext(name)[1].lower(), "unknown")


def docs(files):
    for name, data in sorted(files.items()):
        parsed = parse(data)
        if parsed and parsed["kind"] == "records":
            yield name, doc_kind(name, parsed["recs"]), parsed["recs"], parsed
        elif parsed:
            yield name, "json", None, parsed


def is_num(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def collect_attrs(records):
    attributes = collections.defaultdict(dict)
    for record in records:
        if record[0] == "COMPONENT" and len(record) > 1:
            for value in record:
                if isinstance(value, dict):
                    attributes[record[1]].update(
                        {
                            key: item
                            for key, item in value.items()
                            if isinstance(item, (str, int, float))
                        }
                    )
        elif (
            record[0] == "ATTR"
            and len(record) > 4
            and isinstance(record[2], str)
            and isinstance(record[3], str)
        ):
            attributes[record[2]][record[3]] = record[4]
    return attributes


# -------------------------------------------------------------------- inspect
def colstats(records, maxcols=40):
    for index in range(min(max(len(record) for record in records), maxcols)):
        values = [record[index] for record in records if index < len(record)]
        types = dict(collections.Counter(type(value).__name__ for value in values))
        numbers = [value for value in values if is_num(value)]
        value_range = (
            f" range[{min(numbers):g}..{max(numbers):g}]" if numbers else ""
        )
        samples = []
        for value in values:
            sample = json.dumps(value, ensure_ascii=False)[:48]
            if sample not in samples:
                samples.append(sample)
            if len(samples) >= 3:
                break
        distinct = len({json.dumps(value) for value in values[:2000]})
        print(
            f"    [{index}] {types}{value_range} distinct~{distinct} "
            f"e.g. {' | '.join(samples)}"
        )


def cmd_inspect(args):
    files = load(args.file)
    print(f"# {args.file}: {len(files)} member(s)")
    for name, data in sorted(files.items()):
        parsed = parse(data)
        if not parsed:
            print(f"- {name}  {len(data)}B  binary/other")
            continue
        if parsed["kind"] == "json":
            obj = parsed["obj"]
            keys = list(obj)[:15] if isinstance(obj, dict) else f"list[{len(obj)}]"
            print(f"- {name}  {len(data)}B  json  keys={keys}")
            if args.detail and args.detail in name:
                print(json.dumps(obj, ensure_ascii=False, indent=1)[:6000])
            continue

        records = parsed["recs"]
        histogram = collections.Counter(record[0] for record in records)
        print(
            f"- {name}  {len(data)}B  kind={doc_kind(name, records)} "
            f"doctype={doctype(records)} records={len(records)} "
            f"unparsed_lines={parsed['bad']}"
        )
        print("    types:", dict(histogram.most_common()))
        if args.detail and args.detail in name:
            for record in (r for r in records if r[0] in ("DOCTYPE", "HEAD")):
                print("    ", json.dumps(record, ensure_ascii=False)[:400])
            for record_type in histogram:
                typed_records = [
                    record for record in records if record[0] == record_type
                ]
                print(f"  == {record_type} x{len(typed_records)}")
                colstats(typed_records)
                for record in typed_records[:2]:
                    print("    sample:", json.dumps(record, ensure_ascii=False)[:300])


# ----------------------------------------------------------------------- dump
def safe_filename(name):
    flattened = name.replace("/", "__").replace("\\", "__")
    return re.sub(r"[^\w.-]", "_", flattened)


def cmd_dump(args):
    os.makedirs(args.outdir, exist_ok=True)
    files = load(args.file)
    for name, data in files.items():
        destination = os.path.join(args.outdir, safe_filename(name))
        with open(destination, "wb") as target:
            target.write(data)
    for name, kind, records, _ in docs(files):
        if records is None:
            continue
        by_type = collections.defaultdict(list)
        for record in records:
            by_type[record[0]].append(record)
        destination = os.path.join(
            args.outdir, safe_filename(name) + ".by_type.json"
        )
        with open(destination, "w", encoding="utf-8") as target:
            json.dump(
                {"kind": kind, "doctype": doctype(records), "by_type": by_type},
                target,
                ensure_ascii=False,
                indent=0,
            )
    print("written to", args.outdir)


# ---------------------------------------------------------------------- parts
PART_KEYS = [
    "Designator",
    "Name",
    "Device",
    "Value",
    "Footprint",
    "Manufacturer Part",
    "Supplier Part",
]


def cmd_parts(args):
    print("\t".join(["doc", "id"] + PART_KEYS + ["other"]))
    for name, kind, records, _ in docs(load(args.file)):
        if kind not in ("sch", "pcb"):
            continue
        attributes = collect_attrs(records)
        for record in records:
            if record[0] == "COMPONENT" and len(record) > 1:
                component_id = record[1]
                component = attributes.get(component_id, {})
                other = {
                    key: value
                    for key, value in component.items()
                    if key not in PART_KEYS
                }
                fields = [str(component.get(key, "")) for key in PART_KEYS]
                print(
                    "\t".join(
                        [name, str(component_id)]
                        + fields
                        + [json.dumps(other, ensure_ascii=False)[:300]]
                    )
                )


# --------------------------------------------------------------------- render
# These field indexes are UNVERIFIED guesses. Replace them only after inspecting
# real project records. draw kinds: line, circle, point, poly, text.
DEFAULT_PROFILE = {
    "unit_scale": 1.0,
    "flip_y": True,
    "layer_colors": {
        "1": "#d33",
        "2": "#36d",
        "3": "#aa0",
        "4": "#0aa",
        "5": "#a0a",
        "0": "#888",
    },
    "sch": {
        "WIRE": {"draw": "poly", "coords": 2, "color": "#080", "w": 1},
        "COMPONENT": {
            "draw": "point",
            "x": 3,
            "y": 4,
            "label": "@Designator",
            "color": "#a00",
        },
    },
    "pcb": {
        "LINE": {
            "draw": "line",
            "layer": 4,
            "net": 3,
            "x1": 5,
            "y1": 6,
            "x2": 7,
            "y2": 8,
            "w": 9,
        },
        "VIA": {
            "draw": "circle",
            "net": 3,
            "x": 4,
            "y": 5,
            "r": 7,
            "r_is_diameter": True,
            "color": "#999",
        },
        "PAD": {
            "draw": "point",
            "layer": 4,
            "net": 3,
            "x": 6,
            "y": 7,
            "label": 5,
            "size": 4,
        },
        "COMPONENT": {
            "draw": "point",
            "layer": 3,
            "x": 4,
            "y": 5,
            "label": "@Designator",
            "size": 1,
        },
        "POLY": {"draw": "poly", "layer": 4, "coords": 6, "w": 5},
    },
}
PALETTE = ["#d33", "#36d", "#2a2", "#c80", "#a0a", "#0aa", "#777", "#e60"]


def flat_points(value):
    numbers = []

    def collect(item):
        if isinstance(item, (list, tuple)):
            for child in item:
                collect(child)
        elif is_num(item):
            numbers.append(item)

    collect(value)
    return list(zip(numbers[0::2], numbers[1::2]))


def esc(value):
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def merge_profile(base, override):
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            merge_profile(base[key], value)
        else:
            base[key] = value
    return base


def render_doc(records, kind, profile, layers, net):
    rules = profile.get(kind, {})
    scale = profile.get("unit_scale", 1.0)
    flip_y = profile.get("flip_y", True)
    attributes = collect_attrs(records)
    groups = collections.defaultdict(list)
    stats = collections.defaultdict(lambda: [0, 0])
    xs, ys = [], []

    def transform(x, y):
        return x * scale, (-y if flip_y else y) * scale

    def field(record, spec, key):
        index = spec.get(key)
        if isinstance(index, int) and 0 <= index < len(record):
            return record[index]
        return None

    for record in records:
        spec = rules.get(record[0])
        if not spec:
            continue
        layer = str(field(record, spec, "layer")) if "layer" in spec else "0"
        if layers and layer not in layers:
            continue
        color = (
            spec.get("color")
            or profile.get("layer_colors", {}).get(layer)
            or PALETTE[sum(ord(char) for char in layer) % len(PALETTE)]
        )
        width = field(record, spec, "w")
        width = (width if is_num(width) else spec.get("w", 1)) * scale
        opacity = 1.0
        if net and "net" in spec:
            if field(record, spec, "net") == net:
                color, opacity = "#f00", 1.0
            else:
                opacity = 0.12

        draw, fragment = spec.get("draw"), None
        if draw == "line":
            values = [field(record, spec, key) for key in ("x1", "y1", "x2", "y2")]
            if all(is_num(value) for value in values):
                (x1, y1), (x2, y2) = transform(values[0], values[1]), transform(
                    values[2], values[3]
                )
                fragment = (
                    f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" '
                    f'stroke="{esc(color)}" stroke-width="{width}" '
                    f'stroke-linecap="round" opacity="{opacity}"/>'
                )
                xs.extend((x1, x2))
                ys.extend((y1, y2))
        elif draw == "circle":
            x, y, radius = (
                field(record, spec, "x"),
                field(record, spec, "y"),
                field(record, spec, "r"),
            )
            if all(is_num(value) for value in (x, y, radius)):
                x, y = transform(x, y)
                radius = radius * scale / (2 if spec.get("r_is_diameter") else 1)
                fragment = (
                    f'<circle cx="{x}" cy="{y}" r="{radius}" '
                    f'fill="{esc(color)}" opacity="{opacity * 0.8}"/>'
                )
                xs.extend((x - radius, x + radius))
                ys.extend((y - radius, y + radius))
        elif draw == "point":
            x, y = field(record, spec, "x"), field(record, spec, "y")
            if is_num(x) and is_num(y):
                x, y = transform(x, y)
                label = spec.get("label")
                if isinstance(label, str) and label.startswith("@"):
                    component_id = record[1] if len(record) > 1 else None
                    label = attributes.get(component_id, {}).get(label[1:], "")
                else:
                    label = field(record, spec, "label")
                size = spec.get("size", 3) * scale
                fragment = (
                    f'<circle cx="{x}" cy="{y}" r="{size}" '
                    f'fill="{esc(color)}" opacity="{opacity}"/>'
                )
                if label not in (None, ""):
                    fragment += (
                        f'<text x="{x + size}" y="{y - size}" '
                        f'font-size="{spec.get("font", 8) * scale}" '
                        f'fill="#000" opacity="{opacity}">{esc(label)}</text>'
                    )
                xs.append(x)
                ys.append(y)
        elif draw == "poly":
            points = [transform(x, y) for x, y in flat_points(field(record, spec, "coords"))]
            if len(points) >= 2:
                point_list = " ".join(f"{x},{y}" for x, y in points)
                if spec.get("closed"):
                    fragment = (
                        f'<polygon points="{point_list}" fill="{esc(color)}" '
                        f'fill-opacity="0.35" stroke="{esc(color)}"/>'
                    )
                else:
                    fragment = (
                        f'<polyline points="{point_list}" fill="none" '
                        f'stroke="{esc(color)}" stroke-width="{width}" '
                        f'opacity="{opacity}"/>'
                    )
                xs.extend(point[0] for point in points)
                ys.extend(point[1] for point in points)
        elif draw == "text":
            x, y, text = (
                field(record, spec, "x"),
                field(record, spec, "y"),
                field(record, spec, "text"),
            )
            if is_num(x) and is_num(y) and text is not None:
                x, y = transform(x, y)
                fragment = (
                    f'<text x="{x}" y="{y}" '
                    f'font-size="{spec.get("font", 8) * scale}" '
                    f'fill="{esc(color)}">{esc(text)}</text>'
                )
                xs.append(x)
                ys.append(y)

        stats[record[0]][0 if fragment else 1] += 1
        if fragment:
            groups[layer].append(fragment)

    for record_type in rules:
        if record_type not in stats:
            print(
                f"  WARN: no records of type {record_type} (profile rule unused)",
                file=sys.stderr,
            )
    for record_type, (drawn, skipped) in stats.items():
        print(
            f"  {record_type}: drawn={drawn} skipped={skipped}"
            + ("  <-- check indices!" if skipped else ""),
            file=sys.stderr,
        )
    if not xs:
        return None

    margin = 0.03 * (max(xs) - min(xs) + max(ys) - min(ys)) + 1
    x0, y0 = min(xs) - margin, min(ys) - margin
    width = max(xs) - min(xs) + 2 * margin
    height = max(ys) - min(ys) + 2 * margin
    body = "".join(
        f'<g id="layer-{esc(layer)}">{"".join(fragments)}</g>'
        for layer, fragments in sorted(groups.items())
    )
    image_width = 1600
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="{x0} {y0} {width} {height}" width="{image_width}" '
        f'height="{image_width * height / width}">'
        f'<rect x="{x0}" y="{y0}" width="{width}" height="{height}" '
        f'fill="#fff"/>{body}</svg>'
    )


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
            detail = result.stderr.strip() or result.stdout.strip()
            print(f"  {command[0]} failed: {detail}", file=sys.stderr)
    return False


def cmd_render(args):
    profile = copy.deepcopy(DEFAULT_PROFILE)
    if args.profile:
        with open(args.profile, encoding="utf-8") as source:
            merge_profile(profile, json.load(source))
    layers = set(args.layers.split(",")) if args.layers else None
    os.makedirs(args.outdir, exist_ok=True)
    rendered = 0
    for name, kind, records, _ in docs(load(args.file)):
        if kind != args.kind or (args.doc and args.doc not in name):
            continue
        print(f"[{name}]", file=sys.stderr)
        svg = render_doc(records, kind, profile, layers, args.net)
        if not svg:
            print("  nothing drawn - inspect records and fix profile", file=sys.stderr)
            continue
        base = os.path.join(args.outdir, safe_filename(name))
        svg_path = base + ".svg"
        with open(svg_path, "w", encoding="utf-8") as target:
            target.write(svg)
        rendered += 1
        print(svg_path)
        if args.png:
            png_path = base + ".png"
            if to_png(svg_path, png_path):
                print(png_path)
            else:
                print(
                    "  PNG unavailable: install cairosvg, rsvg-convert, "
                    "inkscape, or ImageMagick",
                    file=sys.stderr,
                )
    if not rendered:
        print(f"no '{args.kind}' documents rendered; run inspect first", file=sys.stderr)


# ----------------------------------------------------------------------- main
def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    subparsers = parser.add_subparsers(dest="cmd", required=True)

    command = subparsers.add_parser("inspect")
    command.add_argument("file")
    command.add_argument("--detail")
    command.set_defaults(func=cmd_inspect)

    command = subparsers.add_parser("dump")
    command.add_argument("file")
    command.add_argument("--outdir", default="epro_dump")
    command.set_defaults(func=cmd_dump)

    command = subparsers.add_parser("parts")
    command.add_argument("file")
    command.set_defaults(func=cmd_parts)

    command = subparsers.add_parser("render")
    command.add_argument("file")
    command.add_argument("--kind", choices=("sch", "pcb"), required=True)
    command.add_argument("--doc")
    command.add_argument("--profile")
    command.add_argument("--layers")
    command.add_argument("--net")
    command.add_argument("--outdir", default="epro_out")
    command.add_argument("--png", action="store_true")
    command.set_defaults(func=cmd_render)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
