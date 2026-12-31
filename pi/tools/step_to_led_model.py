"""STEP-Modell des LED-Rahmens in die LED-Daten fuer den Pi umrechnen (Entwickler-Werkzeug).

Laeuft NICHT auf dem Pi: braucht OpenCASCADE (pip install cadquery-ocp). Ergebnis ist eine kleine
JSON-Datei unter leds/models/, die LED-Dienst und Oberflaeche lesen.

    python tools/step_to_led_model.py V42_LED_intern.step leds/models/v42.json --name "V42"

Erwartete Namen im STEP (wie im Modell V42):
  COB_<ring>_<abschnitt>   LED-Huellraum (Streifen 5 x 2 mm) auf Ring <ring> (1 = vorne)
  *_Front / *_Heck         Front- und Heckplatte
  24x, 24x_L/_O/_U          Ringe bzw. Ring-Abschnitte (Traeger der LEDs)
  M3*, Distanz*             Schrauben, Muttern, Distanzhuelsen
Koordinaten in der JSON: x nach rechts, y nach oben (beides von vorne gesehen, 0 = Mitte),
z = Tiefe ab der Vorderkante (0 = vorne, positiv nach hinten), alles in mm.
"""
from __future__ import annotations

import argparse
import json
import math
import re
from datetime import date

from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepTools import BRepTools_WireExplorer
from OCP.GCPnts import GCPnts_AbscissaPoint, GCPnts_UniformAbscissa
from OCP.GeomAbs import GeomAbs_Line
from OCP.IFSelect import IFSelect_RetDone
from OCP.OCP.collections import HSequence_TopoDS_Shape as ShapeSeq
from OCP.OCP.collections import Sequence_TDF_Label as LabelSeq
from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_Label
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_EDGE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.XCAFDoc import XCAFDoc_DocumentTool
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

SAMPLE_MM = 0.25        # Abtastung der Schnittkanten
LED_STEP_MM = 2.0       # Punktabstand der LED-Mittellinien in der JSON
SIMPLIFY_MM = 0.15      # Douglas-Peucker-Toleranz fuer Umrisse


def read_parts(path: str) -> list[tuple[str, object]]:
    doc = TDocStd_Document(TCollection_ExtendedString("doc"))
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    if reader.ReadFile(path) != IFSelect_RetDone:
        raise SystemExit(f"STEP nicht lesbar: {path}")
    reader.Transfer(doc)
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())

    def name(label):
        attr = TDataStd_Name()
        return attr.Get().ToExtString() if label.FindAttribute(TDataStd_Name.GetID_s(), attr) else ""

    parts = []

    def walk(label):
        ref = TDF_Label()
        proto = ref if (tool.IsReference_s(label) and tool.GetReferredShape_s(label, ref)) else label
        if tool.IsAssembly_s(proto):
            kids = LabelSeq()
            tool.GetComponents_s(proto, kids)
            for i in range(1, kids.Length() + 1):
                walk(kids.Value(i))
        else:
            parts.append((name(proto), tool.GetShape_s(label)))

    roots = LabelSeq()
    tool.GetFreeShapes(roots)
    for i in range(1, roots.Length() + 1):
        walk(roots.Value(i))
    return parts


def bbox(shape):
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    lo, hi = box.CornerMin(), box.CornerMax()
    return (lo.X(), lo.Y(), lo.Z()), (hi.X(), hi.Y(), hi.Z())


def section_wires(shape, depth: float):
    """Schnitt in der Ebene y = depth (STEP-Koordinaten) -> Liste von Kantenlisten (geordnet je Draht)."""
    sec = BRepAlgoAPI_Section(shape, gp_Pln(gp_Pnt(0, depth, 0), gp_Dir(0, 1, 0)))
    sec.Build()
    edges = ShapeSeq()
    exp = TopExp_Explorer(sec.Shape(), TopAbs_EDGE)
    while exp.More():
        edges.Append(exp.Current())
        exp.Next()
    wires = ShapeSeq()
    ShapeAnalysis_FreeBounds.ConnectEdgesToWires_s(edges, 1e-4, False, wires)
    out = []
    for i in range(1, wires.Length() + 1):
        w = TopoDS.Wire(wires.Value(i))
        ordered = []
        we = BRepTools_WireExplorer(w)
        while we.More():
            ordered.append((we.Current(), we.Orientation()))
            we.Next()
        out.append(ordered)
    return out


def edge_points(edge, orientation) -> list[tuple[float, float]]:
    """Punkte einer Kante (x, z der STEP-Koordinaten) in Laufrichtung des Drahts."""
    curve = BRepAdaptor_Curve(edge)
    length = GCPnts_AbscissaPoint.Length_s(curve)
    step = length / max(1, int(math.ceil(length / SAMPLE_MM)))
    sampler = GCPnts_UniformAbscissa(curve, float(step))
    params = [sampler.Parameter(i) for i in range(1, sampler.NbPoints() + 1)] if sampler.IsDone() else []
    first, last = curve.FirstParameter(), curve.LastParameter()
    if not params or abs(params[0] - first) > 1e-9:
        params.insert(0, first)
    if abs(params[-1] - last) > 1e-9:
        params.append(last)
    pts = []
    for t in params:
        p = curve.Value(t)
        pts.append((p.X(), p.Z()))
    if orientation == TopAbs_REVERSED:
        pts.reverse()
    return pts


def edge_info(edge):
    curve = BRepAdaptor_Curve(edge)
    return curve.GetType() == GeomAbs_Line, GCPnts_AbscissaPoint.Length_s(curve)


def chain_points(chain) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for edge, ori in chain:
        for p in edge_points(edge, ori):
            if not pts or math.dist(pts[-1], p) > 1e-6:
                pts.append(p)
    return pts


def simplify(pts, tol):
    """Douglas-Peucker fuer offene Linienzuege."""
    if len(pts) < 3:
        return list(pts)
    a, b = pts[0], pts[-1]
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    norm = math.hypot(dx, dy) or 1e-12
    best, idx = -1.0, 0
    for i in range(1, len(pts) - 1):
        d = abs(dy * (pts[i][0] - ax) - dx * (pts[i][1] - ay)) / norm
        if d > best:
            best, idx = d, i
    if best <= tol:
        return [a, b]
    return simplify(pts[: idx + 1], tol)[:-1] + simplify(pts[idx:], tol)


def simplify_loop(pts, tol):
    if len(pts) < 4:
        return pts
    # an zwei weit entfernten Punkten teilen, damit Anfang und Ende nicht zusammenfallen
    far = max(range(len(pts)), key=lambda i: math.dist(pts[0], pts[i]))
    first = simplify(pts[: far + 1], tol)
    second = simplify(pts[far:] + [pts[0]], tol)
    return first[:-1] + second[:-1]


def midline(shape, depth):
    """Mittellinie eines LED-Huellraums (Band 2 mm breit) im Schnitt y = depth.

    Geschlossenes Band: zwei Draehte (aussen, innen). Offenes Band: ein Draht, dessen zwei kurze gerade
    Stirnkanten (Bandbreite) die beiden Laengsseiten trennen. Mittellinie = Mitte zwischen den Seiten."""
    wires = section_wires(shape, depth)
    if len(wires) == 2:
        a, b = sorted((chain_points(w) for w in wires), key=len, reverse=True)
        closed = True
        caps = None
    elif len(wires) == 1:
        edges = wires[0]
        lengths = [edge_info(e) for e, _ in edges]
        width = min(l for is_line, l in lengths if is_line)
        cap_idx = [i for i, (is_line, l) in enumerate(lengths) if is_line and abs(l - width) < 0.05]
        if len(cap_idx) != 2:
            raise SystemExit(f"Stirnkanten nicht eindeutig ({len(cap_idx)})")
        i, j = cap_idx
        side1 = edges[i + 1:j]
        side2 = edges[j + 1:] + edges[:i]
        a, b = chain_points(side1), chain_points(side2)
        if len(a) < len(b):
            a, b = b, a
        caps = [chain_points([edges[k]]) for k in cap_idx]
        closed = False
    else:
        raise SystemExit(f"Unerwarteter Schnitt mit {len(wires)} Draehten")
    mids = []
    for p in a:
        q = min(b, key=lambda r: (r[0] - p[0]) ** 2 + (r[1] - p[1]) ** 2)
        mids.append(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2))
    if caps:
        c0 = tuple(sum(v) / len(v) for v in zip(*caps[0]))
        c1 = tuple(sum(v) / len(v) for v in zip(*caps[1]))
        if math.dist(mids[0], c0) + math.dist(mids[-1], c1) > math.dist(mids[0], c1) + math.dist(mids[-1], c0):
            c0, c1 = c1, c0
        mids = [c0] + mids + [c1]
    return mids, closed


def resample(pts, step, closed):
    if closed:
        pts = pts + [pts[0]]
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + math.dist(pts[i - 1], pts[i]))
    total = cum[-1]
    n = max(2, int(round(total / step)))
    out, k = [], 0
    count = n if closed else n + 1
    for i in range(count):
        s = total * i / n
        while k < len(cum) - 2 and cum[k + 1] < s:
            k += 1
        seg = cum[k + 1] - cum[k] or 1e-12
        t = (s - cum[k]) / seg
        out.append((pts[k][0] + (pts[k + 1][0] - pts[k][0]) * t, pts[k][1] + (pts[k + 1][1] - pts[k][1]) * t))
    return out


def ang(p):
    return math.atan2(p[1], p[0]) % (2 * math.pi)


def build(path: str, name: str) -> dict:
    parts = read_parts(path)
    boxes = {n: bbox(s) for n, s in parts}
    y_front = min(lo[1] for lo, _ in boxes.values())
    depth = lambda y: round(y - y_front, 3)     # STEP-y -> Tiefe ab Vorderkante

    plates, carriers, hardware, cobs = [], [], [], {}
    for n, shape in parts:
        lo, hi = boxes[n]
        ymid = (lo[1] + hi[1]) / 2
        m = re.match(r"^COB_(\d+)_(\d+)$", n)
        if m:
            cobs.setdefault(int(m.group(1)), []).append((int(m.group(2)), n, shape, lo, hi))
            continue
        if re.match(r"^(M3|Distanz)", n):
            r = round(min(hi[0] - lo[0], hi[2] - lo[2]) / 2, 2)
            hardware.append({"name": n, "kind": "screw" if n.startswith("M3x") else ("nut" if "SW" in n else "spacer"),
                             "x": round((lo[0] + hi[0]) / 2, 2), "y": round((lo[2] + hi[2]) / 2, 2),
                             "z0": depth(lo[1]), "z1": depth(hi[1]), "r": r})
            continue
        loops = []
        for w in section_wires(shape, ymid):
            pts = simplify_loop(chain_points(w), SIMPLIFY_MM)
            loops.append([[round(x, 2), round(z, 2)] for x, z in pts])
        entry = {"name": n, "z0": depth(lo[1]), "z1": depth(hi[1]), "loops": loops}
        (plates if re.search(r"(Front|Heck)$", n) else carriers).append(entry)

    rings = []
    for ring_no in sorted(cobs):
        segs = []
        for _seg_no, n, shape, lo, hi in sorted(cobs[ring_no]):
            mids, closed = midline(shape, (lo[1] + hi[1]) / 2)
            segs.append({"name": n, "pts": mids, "closed": closed, "z": depth((lo[1] + hi[1]) / 2)})
        xs = [p[0] for s in segs for p in s["pts"]]
        ys = [p[1] for s in segs for p in s["pts"]]
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        # Abschnitte gegen den Uhrzeigersinn (von vorne) ausrichten und ab Winkel 0 (rechts Mitte) sortieren
        for s in segs:
            pts = [(x - cx, y - cy) for x, y in s["pts"]]
            if s["closed"]:
                area = sum(pts[i - 1][0] * pts[i][1] - pts[i][0] * pts[i - 1][1] for i in range(len(pts)))
                if area < 0:
                    pts.reverse()
                k = min(range(len(pts)), key=lambda i: min(ang(pts[i]), 2 * math.pi - ang(pts[i])))
                pts = pts[k:] + pts[:k]
            else:
                sweep = sum(((ang(pts[i]) - ang(pts[i - 1]) + math.pi) % (2 * math.pi)) - math.pi for i in range(1, len(pts)))
                if sweep < 0:
                    pts.reverse()
            s["rel"] = pts
            s["start_ang"] = ang(pts[0])
        segs.sort(key=lambda s: s["start_ang"])
        # Umlauf: Abschnitte + gerade Luecken; s = 0 am Strahl nach rechts (Winkel 0)
        loop_pts = []
        for s in segs:
            pts = resample(s["rel"], LED_STEP_MM / 4, s["closed"])
            s["fine"] = pts
            loop_pts.append(s)
        cursor = 0.0
        positions = []
        for idx, s in enumerate(segs):
            if idx > 0:
                prev_end = segs[idx - 1]["fine"][-1]
                cursor += math.dist(prev_end, s["fine"][0])
            s_len = sum(math.dist(s["fine"][i - 1], s["fine"][i]) for i in range(1, len(s["fine"])))
            if s["closed"]:
                s_len += math.dist(s["fine"][-1], s["fine"][0])
            positions.append((cursor, cursor + s_len))
            cursor += s_len
        if segs[-1]["closed"]:
            total = cursor
            offset = 0.0
        else:
            gap = math.dist(segs[-1]["fine"][-1], segs[0]["fine"][0])
            total = cursor + gap
            # Schnittpunkt des Strahls (Winkel 0) mit der Luecke vom letzten zum ersten Abschnitt
            y1, y2 = segs[-1]["fine"][-1][1], segs[0]["fine"][0][1]
            t = y1 / (y1 - y2) if abs(y1 - y2) > 1e-9 else 0.5
            t = min(1.0, max(0.0, t))
            offset = -(1 - t) * gap        # Strahl liegt (1-t)*gap vor dem Anfang des ersten Abschnitts
        out_segs = []
        z = segs[0]["z"]
        for s, (s0, s1) in zip(segs, positions):
            pts = resample(s["rel"], LED_STEP_MM, s["closed"])
            if s["closed"]:
                pts = pts + [pts[0]]
            out_segs.append({
                "name": s["name"],
                "s0": round((s0 - offset) % total, 2),
                "length": round(s1 - s0, 2),
                "pts": [[round(x + cx, 2), round(y + cy, 2)] for x, y in pts],
            })
        rings.append({"id": str(ring_no), "z": z, "loop": round(total, 2),
                      "center": [round(cx, 2), round(cy, 2)], "segments": out_segs})

    # Traeger-Namen den Ringen zuordnen (nach Tiefe)
    for ring in rings:
        near = [c["name"] for c in carriers if c["z0"] - 0.01 <= ring["z"] <= c["z1"] + 0.01]
        ring["carriers"] = near
    all_lo = [lo for lo, _ in boxes.values()]
    all_hi = [hi for _, hi in boxes.values()]
    return {
        "name": name,
        "source": path.rsplit("/", 1)[-1],
        "created": date.today().isoformat(),
        "units": "mm",
        "axes": "x rechts, y oben (von vorne), z Tiefe ab Vorderkante",
        "size": [round(max(h[0] for h in all_hi) - min(l[0] for l in all_lo), 2),
                 round(max(h[2] for h in all_hi) - min(l[2] for l in all_lo), 2),
                 round(max(h[1] for h in all_hi) - y_front, 2)],
        "plates": plates,
        "carriers": carriers,
        "hardware": hardware,
        "rings": rings,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("step")
    ap.add_argument("out")
    ap.add_argument("--name", default="")
    args = ap.parse_args()
    model = build(args.step, args.name or args.step.rsplit("/", 1)[-1].split(".")[0])
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(model, f, ensure_ascii=False, separators=(",", ":"))
    leds = sum(sum(s["length"] for s in r["segments"]) for r in model["rings"])
    print(f"{args.out}: {len(model['rings'])} Ringe, {leds:.0f} mm LED-Strecke, "
          f"{len(model['plates'])} Platten, {len(model['carriers'])} Traeger, {len(model['hardware'])} Kleinteile")


if __name__ == "__main__":
    main()
