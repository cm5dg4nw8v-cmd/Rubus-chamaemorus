"""Provkör build.py mot Hälsingland-datan som redan finns inbäddad i appen.

Datan görs om till samma form som det nationella VMI-lagret levererar
(utan myrtyp), plus en påhittad myr söder om Dalälven. Sedan körs bygget med
typerna från typer_halsingland.json, och resultatet jämförs med originalet.

  python pipeline/test_build.py
"""

import json
import sys
import tempfile
from pathlib import Path

from shapely.geometry import shape

HAR = Path(__file__).parent
sys.path.insert(0, str(HAR))
import build  # noqa: E402

APP = HAR.parent / "hjortronskannern.html"
KLASSTEXT = {1: "Mycket högt naturvärde", 2: "Högt naturvärde", 3: "Vissa naturvärden", 4: "Låga naturvärden"}


def las_original():
    rad = next(r for r in APP.read_text(encoding="utf-8").split("\n") if r.startswith("<script>const VMI = "))
    j = rad[len("<script>const VMI = "):]
    return json.loads(j[: j.rfind("}") + 1])["features"]


def som_arcgis(features):
    return [({"LOID": f["properties"]["id"], "OBJNAMN": f["properties"]["n"], "LANKOD": "X",
              "NVKLASS": KLASSTEXT.get(f["properties"]["k"], ""), "AREAL_HA": f["properties"]["ha"],
              "PERIMETER": f["properties"]["pe"]}, shape(f["geometry"])) for f in features]


def testa_typoversattning():
    fall = {
        "Topogent till svagt sluttande kärr": "Topogent kärr",
        "Tjärn": None,
        "Strängblandmyr": "Strängblandmyr",
        "Svagt välvd mosse": "Svagt välvd mosse",
        "Sjöstrand": "Sjöstrand",
        "Sumpskog": "Sumpskog",
        "Palsmyr": "Myrkomplex",
    }
    return [f"typ {t!r}: {build.delobjekt_till_typ(t)!r} != {v!r}"
            for t, v in fall.items() if build.delobjekt_till_typ(t) != v]


def main():
    orig = las_original()
    soder = {"type": "Feature",
             "properties": {"id": "X99Z9Z99", "n": "Testmyr vid Avesta", "t": "Svagt välvd mosse", "k": 2,
                            "ha": 50, "pe": 3000, "ko": "Avesta", "c": [16.2, 60.08]},
             "geometry": {"type": "Polygon", "coordinates": [[[16.19, 60.075], [16.19, 60.085], [16.21, 60.085],
                                                              [16.21, 60.075], [16.19, 60.075]]]}}
    build.hamta_arcgis = lambda lager, kod: som_arcgis(orig + [soder])
    with tempfile.TemporaryDirectory() as d:
        build.DATA = Path(d)
        info = build.bygg_lan("X", {"typer": [{"fil": "typer_halsingland.json"}]}, "test")
        ut = json.loads((Path(d) / "X.json").read_text(encoding="utf-8"))["features"]

    fel = testa_typoversattning()
    if info["antal"] != len(orig):
        fel.append(f"antal {info['antal']} != {len(orig)} (testmyren söder om älven ska bort)")
    utd = {f["properties"]["id"]: f["properties"] for f in ut}
    for f in orig:
        p, q = f["properties"], utd.get(f["properties"]["id"])
        if not q:
            fel.append(f"{p['id']} saknas")
            continue
        for k in ("n", "t", "k", "ko", "ha", "pe"):
            if p[k] != q[k]:
                fel.append(f"{p['id']} {k}: {p[k]!r} != {q[k]!r}")
        if abs(p["c"][0] - q["c"][0]) > 0.05 or abs(p["c"][1] - q["c"][1]) > 0.05:
            fel.append(f"{p['id']} mittpunkt {p['c']} långt från {q['c']}")
    print(f"{len(ut)} objekt, {info['kb']} kB, {len(fel)} avvikelser")
    for f in fel[:20]:
        print("  ", f)
    return 1 if fel else 0


if __name__ == "__main__":
    sys.exit(main())
