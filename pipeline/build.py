"""Bygger appens datafiler från VMI, ett län i taget.

För varje län i sources.json:
  1. ladda ner zip-filen (eller läs en lokal fil),
  2. läs VMI-objekten ur shapefilen,
  3. behåll bara objekt vars mittpunkt ligger norr om Dalälven,
  4. räkna omkrets och area i SWEREF99 TM, förenkla geometrin (30 m),
  5. transformera till WGS84 och skriv data/<län>.json.

Egenskaperna per myr är desamma som appen redan använder:
  id, n (namn), t (myrtyp), k (naturvärdesklass 1-4, 0 = okänd),
  ha, pe (omkrets i meter), ko (kommun), c ([lon, lat] för mittpunkten)
plus l (länsbokstav).

Användning:
  python pipeline/build.py            # alla län i sources.json
  python pipeline/build.py Y Z        # bara vissa län
"""

import datetime as dt
import io
import json
import re
import sys
import unicodedata
import zipfile
from pathlib import Path

import requests
import shapefile
from pyproj import Transformer
from shapely.geometry import MultiPolygon, Polygon, shape
from shapely.ops import transform

sys.path.insert(0, str(Path(__file__).parent))
from dalalven import DELAT, norr_om_dalalven  # noqa: E402

HAR = Path(__file__).parent
DATA = HAR.parent / "data"
FORENKLING_M = 30

LANSNAMN = {"W": "Dalarna", "X": "Gävleborg", "Y": "Västernorrland",
            "Z": "Jämtland", "AC": "Västerbotten", "BD": "Norrbotten"}

# Fältnamn som brukar förekomma i VMI-skikt. Första träffen vinner;
# sources.json kan ange exakta namn under "falt".
FALTKANDIDATER = {
    "id": ["LOID", "VMI_ID", "VMIID", "OBJ_ID", "OBJEKTID", "OBJID", "ID", "OBJEKT"],
    "namn": ["NAMN", "OBJNAMN", "OBJ_NAMN", "OBJEKTNAMN", "NAME"],
    "typ": ["VATMARKSTY", "VATMTYP", "HUVUDTYP", "OBJTYP", "OBJ_TYP", "OBJEKTTYP", "TYP", "TYPE"],
    "klass": ["NV_KLASS", "NVKLASS", "NATURVARDE", "NAT_KLASS", "NATKLASS", "KLASS", "VARDEKLASS"],
    "kommun": ["KOMMUN", "KOMMUNNAMN", "KOMNAMN", "KOM_NAMN", "KN_NAMN"],
    "ha": ["AREAL_HA", "AREA_HA", "HEKTAR", "HA", "AREAL", "AREA"],
}

KLASSORD = {"mycket högt": 1, "högt": 2, "vissa": 3, "låga": 4, "lågt": 4}


def fold(s):
    """Jämför text utan hänsyn till versaler och å/ä/ö-kodning."""
    s = unicodedata.normalize("NFC", str(s)).strip().lower()
    return re.sub(r"\s+", " ", s)


def hitta_falt(falt, nyckel, angivet):
    if angivet.get(nyckel):
        return angivet[nyckel]
    up = {f.upper(): f for f in falt}
    for k in FALTKANDIDATER[nyckel]:
        if k in up:
            return up[k]
    return None


def tolka_klass(v):
    if v is None:
        return 0
    s = fold(v)
    m = re.search(r"[1-4]", s)
    if m:
        return int(m.group())
    for ord_, k in KLASSORD.items():
        if s.startswith(ord_):
            return k
    return 0


def tolka_typ(v, typkoder, kanda):
    if v is None:
        return "Okänd"
    s = str(v).strip()
    if s in typkoder:
        return typkoder[s]
    f = fold(s)
    return kanda.get(f, s[:1].upper() + s[1:] if s else "Okänd")


def epsg_fran_prj(prj):
    if not prj:
        return 3006
    p = prj.upper()
    if "SWEREF" in p and ("TM" in p or "3006" in p):
        return 3006
    if "RT90" in p or "RT_90" in p:
        return 3021
    if "WGS" in p and "PROJCS" not in p:
        return 4326
    return 3006


def hamta(url):
    if url.startswith(("http://", "https://")):
        print(f"  hämtar {url}")
        r = requests.get(url, timeout=900)
        r.raise_for_status()
        return r.content
    return Path(url).read_bytes()


def oppna_skikt(data, monster):
    z = zipfile.ZipFile(io.BytesIO(data))
    namn = z.namelist()
    shp = [n for n in namn if n.lower().endswith(".shp")]
    if monster:
        shp = [n for n in shp if re.search(monster, n, re.I)]
    # Polygonskikt med flest objekt brukar vara objektsytorna.
    basta = None
    for s in shp:
        bas = s[:-4]
        hitta = lambda ext: next(n for n in namn if n.lower() == (bas + ext).lower())  # noqa: E731
        prjnamn = next((n for n in namn if n.lower() == (bas + ".prj").lower()), None)
        dbf = z.read(hitta(".dbf"))
        try:
            dbf.decode("utf-8")
            kodning = "utf-8"
        except UnicodeDecodeError:
            kodning = "cp1252"
        sf = shapefile.Reader(shp=io.BytesIO(z.read(s)), dbf=io.BytesIO(dbf),
                              shx=io.BytesIO(z.read(hitta(".shx"))), encoding=kodning)
        if sf.shapeType not in (shapefile.POLYGON, shapefile.POLYGONZ, shapefile.POLYGONM):
            continue
        if basta is None or len(sf) > len(basta[0]):
            prj = z.read(prjnamn).decode("latin-1") if prjnamn else None
            basta = (sf, prj, s)
    if not basta:
        raise RuntimeError("hittade inget polygonskikt i zip-filen")
    return basta


def storsta_delen(g):
    if isinstance(g, MultiPolygon):
        return max(g.geoms, key=lambda p: p.area)
    return g


def runda(coords):
    return [[round(x, 4), round(y, 4)] for x, y in coords]


def bygg_lan(kod, kalla, kanda_typer):
    print(f"\n== {kod} {LANSNAMN.get(kod, '')}")
    data = hamta(kalla["url"])
    sf, prj, skiktnamn = oppna_skikt(data, kalla.get("skikt"))
    epsg = kalla.get("epsg") or epsg_fran_prj(prj)
    print(f"  skikt {skiktnamn}: {len(sf)} objekt, EPSG:{epsg}")

    falt = [f[0] for f in sf.fields[1:]]
    angivet = kalla.get("falt", {})
    f = {k: hitta_falt(falt, k, angivet) for k in FALTKANDIDATER}
    print("  fält:", {k: v for k, v in f.items()})
    if not f["id"] or not f["typ"]:
        raise RuntimeError(f"saknar id- eller typfält bland {falt}; ange dem under 'falt' i sources.json")

    till_sweref = Transformer.from_crs(epsg, 3006, always_xy=True).transform
    till_wgs = Transformer.from_crs(3006, 4326, always_xy=True).transform
    typkoder = kalla.get("typkoder", {})

    ut, bortvalda, okanda_typer = [], 0, set()
    for sr in sf.iterShapeRecords():
        if not sr.shape.points:
            continue
        rec = sr.record.as_dict()
        g = shape(sr.shape.__geo_interface__)
        if epsg != 3006:
            g = transform(till_sweref, g)
        if not g.is_valid:
            g = g.buffer(0)
        if g.is_empty:
            continue

        mitt = g.representative_point()
        lon, lat = till_wgs(mitt.x, mitt.y)
        if kod in DELAT and not norr_om_dalalven(lon, lat):
            bortvalda += 1
            continue

        typ = tolka_typ(rec.get(f["typ"]), typkoder, kanda_typer)
        if typ not in kanda_typer.values():
            okanda_typer.add(typ)
        ha = rec.get(f["ha"]) if f["ha"] else None
        try:
            ha = float(ha)
            if ha <= 0:
                raise ValueError
        except (TypeError, ValueError):
            ha = g.area / 10000

        del_ = storsta_delen(g)
        enkel = del_.simplify(FORENKLING_M, preserve_topology=True)
        if enkel.is_empty or not isinstance(enkel, Polygon):
            enkel = del_
        wgs = transform(till_wgs, enkel)
        ringar = [runda(wgs.exterior.coords)] + [runda(r.coords) for r in wgs.interiors if Polygon(r).area > 0]

        ut.append({
            "type": "Feature",
            "properties": {
                "id": str(rec.get(f["id"])).strip(),
                "n": str(rec.get(f["namn"]) or "").strip() or "Namnlös myr" if f["namn"] else "Namnlös myr",
                "t": typ,
                "k": tolka_klass(rec.get(f["klass"])) if f["klass"] else 0,
                "ha": round(ha, 1),
                "pe": round(g.length),
                "ko": str(rec.get(f["kommun"]) or "").strip() if f["kommun"] else "",
                "c": [round(lon, 4), round(lat, 4)],
                "l": kod,
            },
            "geometry": {"type": "Polygon", "coordinates": ringar},
        })

    print(f"  {len(ut)} objekt kvar, {bortvalda} söder om Dalälven")
    if okanda_typer:
        print(f"  ! myrtyper som poängmodellen inte känner: {sorted(okanda_typer)[:20]}")

    DATA.mkdir(exist_ok=True)
    fil = DATA / f"{kod}.json"
    fil.write_text(json.dumps({"type": "FeatureCollection", "features": ut},
                              ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    xs = [p["properties"]["c"][0] for p in ut] or [0]
    ys = [p["properties"]["c"][1] for p in ut] or [0]
    return {
        "lan": kod, "namn": LANSNAMN.get(kod, kod), "fil": f"{kod}.json", "antal": len(ut),
        "bbox": [min(xs), min(ys), max(xs), max(ys)], "kalla": kalla["url"],
        "byggd": dt.date.today().isoformat(), "kb": round(fil.stat().st_size / 1024),
    }


def main(argv):
    kallor = json.loads((HAR / "sources.json").read_text(encoding="utf-8"))
    kallor = {k: v for k, v in kallor.items() if not k.startswith("_") and v.get("url")}
    valda = argv or list(kallor)
    kanda = {fold(t): t for t in json.loads((HAR / "myrtyper.json").read_text(encoding="utf-8"))}

    indexfil = DATA / "index.json"
    index = json.loads(indexfil.read_text(encoding="utf-8")) if indexfil.exists() else {"lan": []}
    befintliga = {l["lan"]: l for l in index["lan"]}

    fel = []
    for kod in valda:
        if kod not in kallor:
            print(f"\n== {kod}: ingen källa i sources.json, hoppar över")
            continue
        try:
            befintliga[kod] = bygg_lan(kod, kallor[kod], kanda)
        except Exception as e:  # noqa: BLE001 - ett trasigt län ska inte stoppa de andra
            print(f"  ! {kod} misslyckades: {e}")
            fel.append(kod)

    ordning = ["W", "X", "Y", "Z", "AC", "BD"]
    index = {"lan": sorted(befintliga.values(), key=lambda l: ordning.index(l["lan"]) if l["lan"] in ordning else 99)}
    indexfil.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\nKlart:", ", ".join(f"{l['lan']} {l['antal']}" for l in index["lan"]))
    return 1 if fel else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
