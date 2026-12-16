import re, sys
import xml.etree.ElementTree as ET

path = r"C:\Users\zarak\Desktop\vocal2midi\presentation\readback.xml"
tree = ET.parse(path)
root = tree.getroot()
ns = {"s": root.tag.split("}")[0].strip("{")} if "}" in root.tag else {}
slides = root.findall("s:slide", ns)
print("slides:", len(slides))

def texts(el):
    out = []
    for c in el.iter():
        if c.tag.endswith("}p"):
            t = "".join(c.itertext()).strip()
            if t:
                out.append(t)
    return out

bad = []
for i, sl in enumerate(slides, 1):
    ts = []
    for sh in sl.iter():
        if sh.tag.endswith("}shape") or sh.tag.endswith("}content"):
            for p in sh.iter():
                if p.tag.endswith("}p"):
                    t = "".join(p.itertext()).strip()
                    if t:
                        ts.append(t)
            break
    # simpler: all p
    allp = []
    for p in sl.iter():
        if p.tag.endswith("}p"):
            t = "".join(p.itertext()).strip()
            if t:
                allp.append(t)
    imgs = [e for e in sl.iter() if e.tag.endswith("}img")]
    print(f"--- slide {i}: {len(allp)} paragraphs, {len(imgs)} imgs")
    for t in allp[:6]:
        print("   ", t[:60])
    # bbox check
    for e in sl.iter():
        tag = e.tag.split("}")[-1]
        if tag in ("shape", "img", "icon", "embed", "chart", "table", "line", "polyline"):
            try:
                if tag in ("line", "polyline"):
                    continue
                x = float(e.get("topLeftX")); y = float(e.get("topLeftY"))
                w = float(e.get("width")); h = float(e.get("height"))
                if x < 0 or y < 0 or x + w > 960.5 or y + h > 540.5:
                    bad.append((i, tag, x, y, w, h, (e.get("content") or "")[:20]))
            except Exception:
                pass
print("OUT OF BOUNDS:", bad)
