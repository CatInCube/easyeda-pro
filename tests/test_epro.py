"""Regression tests with synthetic V2/V3 samples built from the official spec examples.

Run:  python3 -I -m unittest discover -s tests   (from the repo root)
These are NOT real EasyEDA exports; validate against a real project too.
"""
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import epro  # noqa: E402


def v3_line(outer, inner):
    body = "" if inner == "" else json.dumps(inner)
    return json.dumps(outer) + "||" + body + "|\n"


PCB_UUID = "11111111-1111-1111-1111-111111111111"
FP_UUID = "22222222-2222-2222-2222-222222222222"
SCH_UUID = "33333333-3333-3333-3333-333333333333"
SYM_UUID = "44444444-4444-4444-4444-444444444444"


def v3_pcb():
    s = v3_line({"type": "DOCHEAD"}, {"docType": "PCB", "uuid": PCB_UUID, "client": "b", "version": "1"})
    s += v3_line({"type": "CANVAS"}, {"originX": 0, "originY": 0, "unit": "mm"})
    s += v3_line({"type": "LAYER", "id": 1}, {"layerType": "SIGNAL", "layerName": "TOP", "activeColor": "#ff0000"})
    s += v3_line({"type": "LAYER", "id": 2}, {"layerType": "SIGNAL", "layerName": "BOTTOM"})
    s += v3_line({"type": "LAYER", "id": 3}, {"layerType": "SILK", "layerName": "TOP_SILK"})
    s += v3_line({"type": "LAYER", "id": 11}, {"layerType": "OUTLINE", "layerName": "OUTLINE"})
    s += v3_line({"type": "LAYER", "id": 12}, {"layerType": "MULTI", "layerName": "MULTI"})
    s += v3_line({"type": "LINE", "id": "l1", "ticket": 1}, {"netName": "GND", "layerId": 1, "startX": 0, "startY": 0, "endX": 100, "endY": 0, "width": 10})
    s += v3_line({"type": "LINE", "id": "l2", "ticket": 1}, {"netName": "GND", "layerId": 1, "startX": 0, "startY": 0, "endX": 0, "endY": 100, "width": 10})
    s += v3_line({"type": "LINE", "id": "l2", "ticket": 2}, "")  # deleted
    s += v3_line({"type": "ARC", "id": "a1", "ticket": 1}, {"netName": "", "layerId": 11, "startX": 0, "startY": 0, "endX": 100, "endY": 100, "angle": 90, "width": 5})
    s += v3_line({"type": "VIA", "id": "v1", "ticket": 1}, {"netName": "GND", "centerX": 50, "centerY": 50, "holeDiameter": 12, "viaDiameter": 24, "viaType": 0})
    s += v3_line({"type": "PAD", "id": "p1", "ticket": 1}, {"netName": "VCC", "layerId": 12, "num": "1", "centerX": 200, "centerY": 0, "padAngle": 0, "hole": ["ROUND", 20, 20], "defaultPad": ["ROUND", 50, 50]})
    s += v3_line({"type": "FILL", "id": "f1", "ticket": 1}, {"netName": "GND", "layerId": 1, "width": 0, "fillStyle": 0, "path": [[0, 0, "L", 50, 0, 50, 50, 0, 50]]})
    s += v3_line({"type": "COMPONENT", "id": "c1", "ticket": 1}, {"layerId": 1, "positionX": 300, "positionY": 300, "angle": 90, "attrs": {}})
    s += v3_line({"type": "ATTR", "id": "at1", "ticket": 1}, {"parentId": "c1", "key": "Designator", "value": "U1"})
    s += v3_line({"type": "ATTR", "id": "at2", "ticket": 1}, {"parentId": "c1", "key": "Footprint", "value": FP_UUID})
    s += v3_line({"type": "PAD_NET", "id": "c1", "ticket": 1}, {"padNum": "1", "padNet": "GND", "padId": "e1"})
    s += v3_line({"type": "PAD_NET", "id": "c1", "ticket": 1}, {"padNum": "1", "padNet": "VCC", "padId": "e1"})
    return s


def v3_footprint():
    s = v3_line({"type": "DOCHEAD"}, {"docType": "FOOTPRINT", "uuid": FP_UUID, "client": "a"})
    s += v3_line({"type": "LAYER", "id": 1}, {"layerType": "SIGNAL", "layerName": "TOP"})
    s += v3_line({"type": "META"}, {"name": "R0603"})
    s += v3_line({"type": "PAD", "id": "e1", "ticket": 1}, {"layerId": 1, "num": "1", "centerX": -30, "centerY": 0, "padAngle": 0, "defaultPad": ["RECT", 30, 40, 0]})
    s += v3_line({"type": "PAD", "id": "e2", "ticket": 1}, {"layerId": 1, "num": "2", "centerX": 30, "centerY": 0, "padAngle": 0, "defaultPad": ["RECT", 30, 40, 0]})
    return s


def v3_sch():
    s = v3_line({"type": "DOCHEAD"}, {"docType": "SCH_PAGE", "uuid": SCH_UUID, "client": "a"})
    s += v3_line({"type": "META"}, {"name": "Page1", "schematic": "S"})
    s += v3_line({"type": "WIRE", "id": "w1", "ticket": 1}, {"partId": "", "dots": [[310, 550, 400, 550, 400, 460]]})
    s += v3_line({"type": "ATTR", "id": "wa", "ticket": 1}, {"parentId": "w1", "key": "NET", "value": "N1", "valueVisible": True, "positionX": 320, "positionY": 560})
    s += v3_line({"type": "COMPONENT", "id": "e176", "ticket": 1}, {"partId": "", "positionX": 300, "positionY": 200, "rotation": 15, "isMirror": False, "data": {}})
    s += v3_line({"type": "ATTR", "id": "x1", "ticket": 1}, {"parentId": "e176", "key": "Designator", "value": "U1"})
    s += v3_line({"type": "ATTR", "id": "x2", "ticket": 1}, {"parentId": "e176", "key": "Symbol", "value": SYM_UUID})
    s += v3_line({"type": "ATTR", "id": "x3", "ticket": 1}, {"parentId": "e176", "key": "Value", "value": "10k"})
    return s


def v3_symbol():
    s = v3_line({"type": "DOCHEAD"}, {"docType": "SYMBOL", "uuid": SYM_UUID, "client": "a"})
    s += v3_line({"type": "PART", "id": ""}, {"BBOX": [-10, -20, 10, 20]})
    s += v3_line({"type": "RECT", "id": "r", "ticket": 1}, {"partId": "", "dotX1": -10, "dotY1": -20, "dotX2": 10, "dotY2": 20})
    s += v3_line({"type": "PIN", "id": "e5", "ticket": 1}, {"partId": "", "display": True, "positionX": -30, "positionY": 0, "length": 20, "rotation": 0})
    s += v3_line({"type": "ARC", "id": "ar", "ticket": 1}, {"partId": "", "startX": -10, "startY": 0, "referX": 0, "referY": 10, "endX": 10, "endY": 0})
    return s


def make_epro2(path):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("project2.json", json.dumps({"name": "demo"}))
        z.writestr("pcb/a.epru", v3_pcb())
        z.writestr("fp/b.epru", v3_footprint())
        z.writestr("sch/c.epru", v3_sch())
        z.writestr("sym/d.epru", v3_symbol())


def make_epro(path):
    pcb = [
        ["DOCTYPE", "PCB", "1.0"], ["HEAD", {"editorVersion": "2.2"}],
        ["CANVAS", 0, 0, "mm", 10, 10],
        ["LAYER", 1, "SIGNAL", "TOP", 1, "#ff0000", 1, "#800", 1],
        ["LAYER", 11, "OUTLINE", "OUTLINE", 1, "#ffcc00", 1, "#880", 1],
        ["NET", "GND", "", "", 0, "", 0, ""],
        ["LINE", "e1", 0, "GND", 1, 0, 0, 100, 0, 10, 0],
        ["ARC", "e2", 0, "", 11, 0, 0, 100, 100, 90, 5, 0],
        ["VIA", "e3", 0, "GND", "", 50, 50, 12, 24, 0, None, None, 0],
        ["PAD", "e4", 0, "GND", 1, "1", 200, 0, 0, ["ROUND", 20, 20], ["ROUND", 50, 50], [], 0, 0, 0, 1, 0, None, None, None, None, 0],
        ["COMPONENT", "e5", 0, 1, 300, 300, 0, {"Designator": "R1"}, 0],
        ["ATTR", "e6", 0, "e5", 1, "Footprint", "x", 0, 0, "SimSun", 10, 1, 0, 0, 0, 0, 0, 0, 0, 0],
        ["ATTR", "e7", 0, "e5", 1, 5, 6, "Value", "10k", 0, 1, "SimSun", 10, 1, 0, 0, 0, 0, 0, 0, 0, 0],
        ["PAD_NET", "e5", "1", "GND", "e4"],
    ]
    sch = [
        ["DOCTYPE", "SCH", "1.0"], ["HEAD", {"editorVersion": "2.2"}],
        ["WIRE", "w1", [[310, 550, 400, 550, 400, 460]], "", 0],
        ["COMPONENT", "c1", "", 300, 200, 0, False, {"Designator": "U1"}, 0],
        ["ATTR", "a1", "c1", "Value", "100n", 0, 1, 0, 0, 0, "", 0],
    ]
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("project.json", json.dumps({"schematics": {"S1": {"name": "Main", "sheets": [{"id": 1, "name": "S"}]}}, "pcbs": {"P1": "Board"}}))
        z.writestr("PCB/P1", "\n".join(json.dumps(r) for r in pcb))
        z.writestr("SHEET/S1/1", "\n".join(json.dumps(r) for r in sch))


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.v3 = os.path.join(self.tmp.name, "demo.epro2")
        self.v2 = os.path.join(self.tmp.name, "demo.epro")
        make_epro2(self.v3)
        make_epro(self.v2)

    def test_v3_parser_edge_cases(self):
        text = ('{"type":"A","id":"1","ticket":1}||{"k":1,}|\n'
                '{"type":"B","id":"2","ticket":1}||\n'
                '{"type":"C","id":"3","ticket":1}||{"s":"a||b|c"}|\n'
                '{"type":"D","id":"4","ticket":1}||""|\n'
                'garbage\n'
                '{"type":"E","id":"5","ticket":1}||{"x":2}|\n')
        entries, bad = epro.parse_v3(text)
        self.assertEqual([e[0]["type"] for e in entries], ["A", "B", "C", "D", "E"])
        self.assertEqual(entries[0][1], {"k": 1})
        self.assertEqual(entries[1][1], "")
        self.assertEqual(entries[2][1], {"s": "a||b|c"})
        self.assertEqual(entries[3][1], "")
        self.assertEqual(bad, 1)

    def test_v3_resolution(self):
        a = [({"type": "X", "id": "1", "ticket": 1}, {"v": 1}), ({"type": "X", "id": "1", "ticket": 3}, {"v": 3}),
             ({"type": "X", "id": "1", "ticket": 2}, {"v": 2}), ({"type": "Y", "id": "9", "ticket": 1}, {"v": 1}),
             ({"type": "Y", "id": "9", "ticket": 2}, "")]
        recs, deleted = epro.resolve_v3([("a", a)])
        self.assertEqual([(r.type, r.f["v"]) for r in recs], [("X", 3)])
        b = [({"type": "X", "id": "1", "ticket": 3}, {"v": "from_b"})]
        recs, _ = epro.resolve_v3([("a", a), ("b", b)])
        self.assertEqual(recs[0].f["v"], "from_b")  # tie -> larger client
        _, deleted = epro.resolve_v3([("a", [({"type": "DELETE_DOC", "ticket": 1}, {"isDelete": True})])])
        self.assertTrue(deleted)

    def test_detect_and_inspect(self):
        p3, p2 = epro.Project(epro.load(self.v3)), epro.Project(epro.load(self.v2))
        self.assertEqual(p3.format_summary()[0], "V3")
        self.assertEqual(p2.format_summary()[0], "V2")
        self.assertEqual({d.kind for d in p3.docs}, {"pcb", "footprint", "sch", "symbol"})
        pcb3 = [d for d in p3.docs if d.kind == "pcb"][0]
        self.assertEqual(len(pcb3.by_type["LINE"]), 1)  # l2 deleted
        self.assertEqual(pcb3.unit_mil, 1.0)
        pcb2 = [d for d in p2.docs if d.kind == "pcb"][0]
        self.assertEqual(pcb2.title, "Board")
        self.assertEqual(pcb2.by_type["LINE"][0].f["endX"], 100)
        self.assertEqual(pcb2.by_type["VIA"][0].f["viaDiameter"], 24)
        attrs = pcb2.attrs_of("e5")
        self.assertEqual(attrs, {"Footprint": "x", "Value": "10k"})  # with and without x,y forms

    def test_folder_eprj3(self):
        root = os.path.join(self.tmp.name, "proj")
        os.makedirs(os.path.join(root, "pcb"))
        with open(os.path.join(root, "pcb", "a.epru"), "w") as f:
            f.write(v3_pcb())
        with open(os.path.join(root, "p.eprj3"), "w") as f:
            f.write(json.dumps({"name": "x"}))
        for target in (root, os.path.join(root, "p.eprj3")):
            self.assertEqual([d.kind for d in epro.Project(epro.load(target)).docs], ["pcb"])

    def test_commands_run(self):
        out = os.path.join(self.tmp.name, "out")
        for path in (self.v3, self.v2):
            epro.main(["inspect", path, "--detail", "."])
            epro.main(["parts", path])
            epro.main(["nets", path])
            epro.main(["dump", path, "--outdir", out])
            for kind in ("pcb", "sch"):
                epro.main(["render", path, "--kind", kind, "--outdir", out])
        svgs = [n for n in os.listdir(out) if n.endswith(".svg")]
        self.assertTrue(any("pcb" in n.lower() or "board" in n.lower() or "epru" in n for n in svgs))
        for n in svgs:
            import xml.dom.minidom
            xml.dom.minidom.parse(os.path.join(out, n))  # well-formed SVG
        self.assertGreaterEqual(len(svgs), 4)

    def test_zip_bomb_guard(self):
        b = epro.Budget(10)
        with self.assertRaises(ValueError):
            b.take(11)


if __name__ == "__main__":
    unittest.main()
