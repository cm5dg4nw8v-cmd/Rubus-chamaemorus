"""Bygger appens datafiler från VMI, ett län i taget.

Myrarna hämtas från länsstyrelsernas nationella VMI-lager (ArcGIS), som har
avgränsning, namn, areal, omkrets och naturvärdesklass för alla län. Myrtyp
finns inte där, så den läggs på i efterhand där den går att få tag på:

  - Norrbotten: länsstyrelsens delobjektsskikt; den typ som täcker störst yta
    av myren blir myrens typ.
  - Hälsingland: typerna från den datafil appen byggdes på från början
    (pipeline/typer_halsingland.json).

Saknas myrtyp skrivs t som tom sträng, så att appen kan väga om poängen.

För varje län:
  1. hämta objekten,
  2. behåll bara objekt vars mittpunkt ligger norr om Dalälven,
  3. förenkla geometrin (30 m) i SWEREF99 TM,
  4. skriv data/<län>.json och uppdatera data/index.json.

Egenskaperna per myr är desamma som appen redan använder:
  id, n (namn), t (myrtyp, "" = okänd), k (naturvärdesklass 1-4, 0 = okänd),
  ha, pe (omkrets i meter), ko (kommun, "" = okänd), c ([lon, lat]), l (län)

Användning:
  python pipeline/build.py            # alla län i sources.json
  python pipeline/build.py Y Z        # bara vissa län
"""

import collections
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
SIDSTORLEK = 1000

LANSNAMN = {"W": "Dalarna", "X": "Gävleborg", "Y": "Västernorrland",
            "Z": "Jämtland", "AC": "Västerbotten", "BD": "Norrbotten"}
ORDNING = ["W", "X", "Y", "Z", "AC", "BD"]

TILL_SWEREF = Transformer.from_crs(4326, 3006, always_xy=True).transform
TILL_WGS = Transformer.from_crs(3006, 4326, always_xy=True).transform

S = requests.Session()
S.headers["User-Agent"] = "hjortronskannern-datapipeline (github.com/cm5dg4nw8v-cmd/rubus-chamaemorus)"


def fold(s):
    s = unicodedata.normalize("NFC", str(s)).strip().lower()
    return re.sub(r"\s+", " ", s)


def tolka_klass(v):
    if v is None:
        return 0
    s = fold(v)
    m = re.search(r"[1-4]", s)
    if m:
        return int(m.group())
    for ord_, k in (("mycket högt", 1), ("högt", 2), ("vissa", 3), ("låg", 4)):
        if s.startswith(ord_):
            return k
    return 0


def loid_nyckel(loid):
    """'BD31L2A03' och '31L2A03' ska räknas som samma objekt."""
    return re.sub(r"^[A-Z]{1,2}(?=\d)", "", str(loid).strip().upper())


# ---------- källor ----------

def hamta_arcgis(lager, kod):
    """Alla objekt för ett län ur ett ArcGIS-lager, som (egenskaper, geometri i WGS84)."""
    ut, offset = [], 0
    while True:
        r = S.get(f"{lager}/query", timeout=300, params={
            "where": f"LANKOD='{kod}'", "outFields": "*", "returnGeometry": "true",
            "outSR": 4326, "orderByFields": "OBJECTID", "resultOffset": offset,
            "resultRecordCount": SIDSTORLEK, "f": "geojson"})
        r.raise_for_status()
        sida = r.json()
        if "error" in sida:
            raise RuntimeError(sida["error"])
        feats = sida.get("features", [])
        ut += [(f["properties"], shape(f["geometry"])) for f in feats if f.get("geometry")]
        print(f"  hämtat {len(ut)} objekt", end="\r")
        if len(feats) < SIDSTORLEK and not sida.get("exceededTransferLimit"):
            break
        offset += len(feats)
        if not feats:
            break
    print()
    return ut


# ---------- myrtyper ----------

def delobjekt_till_typ(text):
    """Översätter en delobjektstyp (t.ex. 'Topogent till svagt sluttande kärr')
    till en av appens myrtyper. Öppet vatten och okänt ger None."""
    t = fold(text)
    if not t:
        return None
    if "strand" in t:
        if "sjö" in t:
            return "Sjöstrand"
        if re.search(r"vattendrag|älv|å\b|bäck", t):
            return "Strand vid vattendrag"
        return "Limnogent strandkomplex"
    if re.search(r"tjärn|^sjö|öppet vatten|vattenyta|^vatten|vattendrag", t):
        return None
    if "sumpskog" in t:
        return "Sumpskog"
    if "strängblandmyr" in t:
        return "Strängblandmyr"
    if "blandmyr" in t:
        return "Blandmyr av mosaiktyp"
    if "mosse" in t:
        for nyckel, typ in (("koncentrisk", "Koncentrisk mosse"), ("excentrisk", "Excentrisk mosse"),
                            ("platå", "Platåformigt välvd mosse"), ("sluttande", "Sluttande mosse"),
                            ("svagt välvd", "Svagt välvd mosse"), ("komplex", "Mossekomplex")):
            if nyckel in t:
                return typ
        return "Obestämbar mosse"
    if "pals" in t:
        return "Myrkomplex"
    if "kärr" in t:
        if "komplex" in t:
            return "Kärrkomplex"
        if "topogen" in t:
            return "Topogent kärr"
        return "Soligent kärr"
    if "myr" in t:
        return "Obestämbar myr"
    if "bevuxen sjö" in t:
        return "Bevuxen sjö"
    return None


def typer_fran_delobjekt(kalla):
    """Dominerande myrtyp per objekt ur ett delobjektsskikt i en zip-fil."""
    print(f"  hämtar delobjekt {kalla['url']}")
    r = S.get(kalla["url"], timeout=1800)
    r.raise_for_status()
    z = zipfile.ZipFile(io.BytesIO(r.content))
    namn = z.namelist()
    shp = next(n for n in namn if n.lower().endswith(".dbf"))
    sf = shapefile.Reader(dbf=io.BytesIO(z.read(shp)), encoding="utf-8", encodingErrors="replace")
    falt = [f[0] for f in sf.fields[1:]]
    idf, typf = kalla.get("id_falt", "OBJ_ID"), kalla.get("typ_falt", "DOBJ_TYPKL")
    areaf = next((f for f in falt if re.match(r"shape_st?ar", f, re.I)), None)
    ytor = collections.defaultdict(collections.Counter)
    ordlista = collections.Counter()
    omappade = collections.Counter()
    for rec in sf.iterRecords(fields=[idf, typf] + ([areaf] if areaf else [])):
        ordlista[rec[typf]] += 1
        typ = delobjekt_till_typ(rec[typf])
        if typ is None:
            omappade[rec[typf]] += 1
            continue
        ytor[loid_nyckel(rec[idf])][typ] += float(rec[areaf]) if areaf else 1.0
    print(f"  {len(ordlista)} olika delobjektstyper; utan motsvarighet: {dict(omappade.most_common(15))}")
    return {k: c.most_common(1)[0][0] for k, c in ytor.items()}


def typer_fran_fil(kalla):
    d = json.loads((HAR / kalla["fil"]).read_text(encoding="utf-8"))
    return {loid_nyckel(k): v for k, v in d.items()}


# ---------- bygget ----------

def storsta_delen(g):
    if isinstance(g, MultiPolygon):
        return max(g.geoms, key=lambda p: p.area)
    return g


def runda(coords):
    return [[round(x, 4), round(y, 4)] for x, y in coords]


def bygg_lan(kod, kalla, nationellt):
    print(f"\n== {kod} {LANSNAMN.get(kod, '')}")
    objekt = hamta_arcgis(kalla.get("arcgis", nationellt), kalla.get("lankod", kod))
    if not objekt:
        raise RuntimeError("inga objekt hittades")

    typer = {}
    for tk in kalla.get("typer", []):
        typer.update(typer_fran_delobjekt(tk) if tk.get("url") else typer_fran_fil(tk))

    ut, bortvalda, med_typ = [], 0, 0
    for p, g in objekt:
        g = transform(TILL_SWEREF, g)
        if not g.is_valid:
            g = g.buffer(0)
        if g.is_empty:
            continue
        mitt = g.representative_point()
        lon, lat = TILL_WGS(mitt.x, mitt.y)
        if kod in DELAT and not norr_om_dalalven(lon, lat):
            bortvalda += 1
            continue

        loid = str(p.get("LOID") or "").strip()
        extra = typer.get(loid_nyckel(loid))
        typ, kommun = "", ""
        if isinstance(extra, dict):
            typ, kommun = extra.get("t", ""), extra.get("ko", "")
        elif isinstance(extra, str):
            typ = extra
        med_typ += bool(typ)

        try:
            ha = float(p.get("AREAL_HA"))
            assert ha > 0
        except (TypeError, ValueError, AssertionError):
            ha = g.area / 10000
        try:
            pe = float(p.get("PERIMETER"))
            assert pe > 0
        except (TypeError, ValueError, AssertionError):
            pe = g.length

        del_ = storsta_delen(g)
        enkel = del_.simplify(FORENKLING_M, preserve_topology=True)
        if enkel.is_empty or not isinstance(enkel, Polygon):
            enkel = del_
        wgs = transform(TILL_WGS, enkel)
        ringar = [runda(wgs.exterior.coords)] + [runda(r.coords) for r in wgs.interiors]

        namn = str(p.get("OBJNAMN") or p.get("NAMN") or "").replace(";", ",").strip()
        ut.append({
            "type": "Feature",
            "properties": {
                "id": loid, "n": namn or "Namnlös myr", "t": typ, "k": tolka_klass(p.get("NVKLASS")),
                "ha": round(ha, 1), "pe": round(pe), "ko": kommun,
                "c": [round(lon, 4), round(lat, 4)], "l": kod,
            },
            "geometry": {"type": "Polygon", "coordinates": ringar},
        })

    print(f"  {len(ut)} objekt kvar, {bortvalda} söder om Dalälven, {med_typ} med myrtyp")
    DATA.mkdir(exist_ok=True)
    fil = DATA / f"{kod}.json"
    fil.write_text(json.dumps({"type": "FeatureCollection", "features": ut},
                              ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    xs = [f["properties"]["c"][0] for f in ut]
    ys = [f["properties"]["c"][1] for f in ut]
    return {
        "lan": kod, "namn": LANSNAMN.get(kod, kod), "fil": f"{kod}.json", "antal": len(ut),
        "med_typ": med_typ, "bbox": [min(xs), min(ys), max(xs), max(ys)],
        "byggd": dt.date.today().isoformat(), "kb": round(fil.stat().st_size / 1024),
    }


def main(argv):
    kallor = json.loads((HAR / "sources.json").read_text(encoding="utf-8"))
    nationellt = kallor["_nationellt"]["arcgis"]
    lan = {k: v for k, v in kallor.items() if not k.startswith("_")}
    valda = argv or list(lan)

    indexfil = DATA / "index.json"
    index = json.loads(indexfil.read_text(encoding="utf-8")) if indexfil.exists() else {"lan": []}
    befintliga = {l["lan"]: l for l in index["lan"]}

    fel = []
    for kod in valda:
        if kod not in lan:
            print(f"\n== {kod}: finns inte i sources.json, hoppar över")
            continue
        try:
            befintliga[kod] = bygg_lan(kod, lan[kod], nationellt)
        except Exception as e:  # noqa: BLE001 - ett trasigt län ska inte stoppa de andra
            print(f"  ! {kod} misslyckades: {e}")
            fel.append(kod)

    index = {"kalla": "VMI © Naturvårdsverket och länsstyrelserna",
             "lan": sorted(befintliga.values(), key=lambda l: ORDNING.index(l["lan"]) if l["lan"] in ORDNING else 99)}
    indexfil.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\nKlart:", ", ".join(f"{l['lan']} {l['antal']} ({l['med_typ']} med typ)" for l in index["lan"]))
    return 1 if fel else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
