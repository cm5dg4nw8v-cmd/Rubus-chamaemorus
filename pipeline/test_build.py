"""Provkör build.py mot Hälsingland-datan som redan finns inbäddad i appen.

Datan skrivs om till en shapefil i SWEREF99 TM med typiska VMI-fältnamn och
Windows-kodning, plus en påhittad myr söder om Dalälven. Sedan körs bygget
och resultatet jämförs med originalet.

  python pipeline/test_build.py
"""

import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path

import shapefile
from pyproj import Transformer

HAR = Path(__file__).parent
sys.path.insert(0, str(HAR))
import build  # noqa: E402

APP = HAR.parent / "hjortronskannern.html"
PRJ = ('PROJCS["SWEREF99_TM",GEOGCS["GCS_SWEREF99",DATUM["D_SWEREF99",SPHEROID["GRS_1980",6378137.0,298.257222101]],'
       'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]],PROJECTION["Transverse_Mercator"],'
       'PARAMETER["False_Easting",500000.0],PARAMETER["False_Northing",0.0],PARAMETER["Central_Meridian",15.0],'
       'PARAMETER["Scale_Factor",0.9996],PARAMETER["Latitude_Of_Origin",0.0],UNIT["Meter",1.0]]')


def las_original():
    rad = next(r for r in APP.read_text(encoding="utf-8").split("\n") if r.startswith("<script>const VMI = "))
    j = rad[len("<script>const VMI = "):]
    return json.loads(j[: j.rfind("}") + 1])["features"]


def gor_zip(features):
    till = Transformer.from_crs(4326, 3006, always_xy=True).transform
    shp, shx, dbf = io.BytesIO(), io.BytesIO(), io.BytesIO()
    w = shapefile.Writer(shp=shp, shx=shx, dbf=dbf, shapeType=shapefile.POLYGON, encoding="cp1252")
    for namn, typ, langd in [("LOID", "C", 12), ("NAMN", "C", 80), ("TYP", "C", 40),
                             ("NVKLASS", "C", 12), ("KOMMUN", "C", 30), ("AREAL_HA", "N", 12)]:
        w.field(namn, typ, langd, 1 if typ == "N" else 0)
    for f in features:
        p = f["properties"]
        ringar = [[list(till(x, y)) for x, y in ring] for ring in f["geometry"]["coordinates"]]
        w.poly(ringar)
        w.record(p["id"], p["n"], p["t"], f"Klass {p['k']}", p["ko"], p["ha"])
    w.close()
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("VMI_test.shp", shp.getvalue())
        zf.writestr("VMI_test.shx", shx.getvalue())
        zf.writestr("VMI_test.dbf", dbf.getvalue())
        zf.writestr("VMI_test.prj", PRJ)
    return z.getvalue()


def main():
    orig = las_original()
    soder = {"type": "Feature",
             "properties": {"id": "SODER1", "n": "Testmyr vid Avesta", "t": "Svagt välvd mosse", "k": 2,
                            "ha": 50, "pe": 3000, "ko": "Avesta", "c": [16.2, 60.08]},
             "geometry": {"type": "Polygon", "coordinates": [[[16.19, 60.075], [16.21, 60.075], [16.21, 60.085],
                                                              [16.19, 60.085], [16.19, 60.075]]]}}
    with tempfile.TemporaryDirectory() as d:
        zp = Path(d) / "test.zip"
        zp.write_bytes(gor_zip(orig + [soder]))
        build.DATA = Path(d) / "data"
        kanda = {build.fold(t): t for t in json.loads((HAR / "myrtyper.json").read_text(encoding="utf-8"))}
        info = build.bygg_lan("X", {"url": str(zp)}, kanda)
        ut = json.loads((build.DATA / "X.json").read_text(encoding="utf-8"))["features"]

    fel = []
    if info["antal"] != len(orig):
        fel.append(f"antal {info['antal']} != {len(orig)} (testmyren söder om älven ska bort)")
    utd = {f["properties"]["id"]: f["properties"] for f in ut}
    for f in orig:
        p, q = f["properties"], utd.get(f["properties"]["id"])
        if not q:
            fel.append(f"{p['id']} saknas")
            continue
        for k in ("n", "t", "k", "ko"):
            if p[k] != q[k]:
                fel.append(f"{p['id']} {k}: {p[k]!r} != {q[k]!r}")
        if abs(p["ha"] - q["ha"]) > 0.11:
            fel.append(f"{p['id']} ha {p['ha']} != {q['ha']}")
        if abs(p["c"][0] - q["c"][0]) > 0.05 or abs(p["c"][1] - q["c"][1]) > 0.05:
            fel.append(f"{p['id']} mittpunkt {p['c']} långt från {q['c']}")
    print(f"{len(ut)} objekt, {info['kb']} kB, {len(fel)} avvikelser")
    for f in fel[:20]:
        print("  ", f)
    return 1 if fel else 0


if __name__ == "__main__":
    sys.exit(main())
