"""Letar upp var VMI-data för länen norr om Dalälven finns att ladda ner.

VMI ligger utspritt: en del hos Naturvårdsverket, en del hos länsstyrelserna.
Det här skriptet går igenom de kända nedladdningsytorna, laddar ner varje
zip-fil som ser ut att innehålla VMI-objekt och skriver ut vilka fält
shapefilerna har. Resultatet hamnar i pipeline/discovered.json och i
sammanfattningen för körningen på GitHub, så att vi kan fylla i sources.json.

Körs i GitHub Actions, som har fri internetåtkomst.
"""

import io
import json
import os
import re
import sys
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

import requests
import shapefile

HAR = Path(__file__).parent
LAN = {
    "W": "W_Dalarna",
    "X": "X_Gavleborg",
    "Y": "Y_Vasternorrland",
    "Z": "Z_Jamtland",
    "AC": "AC_Vasterbotten",
    "BD": "BD_Norrbotten",
}
NV_ROT = "https://geodata.naturvardsverket.se/nedladdning/VMI/"
LST_KATALOGER = [
    "https://ext-dokument.lansstyrelsen.se/gemensamt/geodata/ATOM/",
    "https://ext-dokument.lansstyrelsen.se/gemensamt/geodata/ShapeExport/",
]
LST_PREFIX = {"W": "lstw", "X": "lstx", "Y": "lsty", "Z": "lstz", "AC": "lstac", "BD": "lstbd"}
NYCKELORD = re.compile(r"vmi|vatm|våtm|wetland|myr", re.I)
MAX_MB = 250

S = requests.Session()
S.headers["User-Agent"] = "hjortronskannern-datapipeline (github.com/cm5dg4nw8v-cmd/rubus-chamaemorus)"


class Lankar(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            for k, v in attrs:
                if k == "href" and v:
                    self.hrefs.append(v)


def lista(url):
    """Länkar i en katalogsida (Apache/IIS-listning)."""
    try:
        r = S.get(url, timeout=60)
    except requests.RequestException as e:
        print(f"  ! {url}: {e}")
        return []
    if r.status_code != 200:
        print(f"  ! {url}: HTTP {r.status_code}")
        return []
    p = Lankar()
    p.feed(r.text)
    ut = []
    for h in p.hrefs:
        full = urljoin(url, h)
        if full.startswith(url) and full != url and "?" not in h:
            ut.append(full)
    return sorted(set(ut))


def krypa(url, djup=3):
    filer = []
    for l in lista(url):
        if l.endswith("/"):
            if djup > 0:
                filer += krypa(l, djup - 1)
        else:
            filer.append(l)
    return filer


def atom_lankar(url):
    try:
        r = S.get(url, timeout=60)
        r.raise_for_status()
    except requests.RequestException as e:
        print(f"  ! {url}: {e}")
        return []
    return re.findall(r'href="([^"]+\.zip)"', r.text)


def undersok_zip(url):
    """Laddar ner en zip och beskriver shapefilerna i den."""
    try:
        h = S.head(url, timeout=60, allow_redirects=True)
        mb = int(h.headers.get("content-length", 0)) / 1e6
        if mb > MAX_MB:
            return {"url": url, "fel": f"för stor ({mb:.0f} MB)"}
        r = S.get(url, timeout=600)
        r.raise_for_status()
    except requests.RequestException as e:
        return {"url": url, "fel": str(e)}
    try:
        z = zipfile.ZipFile(io.BytesIO(r.content))
    except zipfile.BadZipFile:
        return {"url": url, "fel": "inte en zip-fil"}
    namn = z.namelist()
    skikt = []
    for shp in [n for n in namn if n.lower().endswith(".shp")]:
        bas = shp[:-4]
        try:
            hitta = lambda ext: next(n for n in namn if n.lower() == (bas + ext).lower())
            sf = shapefile.Reader(
                shp=io.BytesIO(z.read(shp)),
                dbf=io.BytesIO(z.read(hitta(".dbf"))),
                shx=io.BytesIO(z.read(hitta(".shx"))),
                encoding="utf-8",
                encodingErrors="replace",
            )
            prj = next((n for n in namn if n.lower() == (bas + ".prj").lower()), None)
            falt = [f[0] for f in sf.fields[1:]]
            exempel = [dict(zip(falt, rec)) for rec in sf.records()[:3]]
            skikt.append({
                "fil": shp,
                "geometri": sf.shapeTypeName,
                "antal": len(sf),
                "falt": falt,
                "exempel": json.loads(json.dumps(exempel, default=str)),
                "prj": z.read(prj).decode("latin-1")[:200] if prj else None,
            })
        except Exception as e:  # noqa: BLE001 - vi vill se alla fel i rapporten
            skikt.append({"fil": shp, "fel": str(e)})
    return {"url": url, "mb": round(len(r.content) / 1e6, 1), "filer": namn[:50], "skikt": skikt}


KATALOG = "https://ext-geodatakatalog.lansstyrelsen.se/GeodataKatalogen/srv"
SOKORD = ["våtmarksinventering", "VMI", "Våtmarksinventeringen", "våtmark", "myr", "våtmarker"]
FELSOK = []  # råa svar som hjälper oss förstå vad som gick fel


def katalog_lankar():
    """Söker i länsstyrelsernas geodatakatalog (GeoNetwork) efter VMI-poster.

    Provar både CSW och GeoNetworks sök-API, eftersom vi inte vet vilket som
    är öppet. Returnerar alla URL:er som förekommer i träffarna.
    """
    texter = []
    for ord_ in SOKORD:
        try:
            r = S.get(f"{KATALOG}/swe/csw", timeout=90, params={
                "service": "CSW", "version": "2.0.2", "request": "GetRecords",
                "typeNames": "csw:Record", "resultType": "results", "elementSetName": "full",
                "constraintLanguage": "CQL_TEXT", "constraint_language_version": "1.1.0",
                "constraint": f"AnyText like '%{ord_}%'", "maxRecords": "200"})
            FELSOK.append(f"CSW '{ord_}': HTTP {r.status_code}, {len(r.text)} tecken: {r.text[:300]!r}")
            texter.append(r.text)
        except requests.RequestException as e:
            FELSOK.append(f"CSW '{ord_}': {e}")
        try:
            r = S.post(f"{KATALOG}/api/search/records/_search", timeout=90,
                       headers={"Accept": "application/json", "Content-Type": "application/json"},
                       json={"from": 0, "size": 200, "query": {"query_string": {"query": ord_}}})
            FELSOK.append(f"Sök-API '{ord_}': HTTP {r.status_code}, {len(r.text)} tecken: {r.text[:300]!r}")
            texter.append(r.text)
        except requests.RequestException as e:
            FELSOK.append(f"Sök-API '{ord_}': {e}")
    urls = set()
    for t in texter:
        urls.update(re.findall(r"https?://[^\s\"'<>\\]+", t.replace("&amp;", "&")))
    return sorted(urls)


def gissade_lankar(kod):
    """Västernorrlands fil heter Lsty.LstY_vatmark_vmi_yta.zip; prova samma mönster."""
    p = LST_PREFIX[kod]
    stor = "Lst" + kod.upper()
    namn = [f"{p.capitalize()}.{stor}_vatmark_vmi_yta", f"{p.capitalize()}.{stor}_vmi_yta",
            f"{p.capitalize()}.{stor}_vatmark_vmi", f"{p.capitalize()}.{stor}_vmi",
            f"{p.capitalize()}.Vatmarksinventering", f"{p.capitalize()}.vatmarksinventering",
            f"{p.capitalize()}.{stor}_Vatmarksinventering"]
    hittade = []
    for n in namn:
        for url in (f"https://ext-dokument.lansstyrelsen.se/gemensamt/geodata/ShapeExport/{n}.zip",):
            try:
                r = S.head(url, timeout=30, allow_redirects=True)
                if r.status_code == 200:
                    hittade.append(url)
            except requests.RequestException:
                pass
        atom = f"https://ext-dokument.lansstyrelsen.se/gemensamt/geodata/ATOM/ATOM_{n}.xml"
        try:
            r = S.get(atom, timeout=30)
            if r.status_code == 200 and "<feed" in r.text:
                hittade += re.findall(r'href="([^"]+\.zip)"', r.text)
        except requests.RequestException:
            pass
    return hittade


def undersok_xlsx(url):
    """Visar rubrikraden och några rader ur ett Excel-ark."""
    try:
        import openpyxl
        r = S.get(url, timeout=300)
        r.raise_for_status()
        wb = openpyxl.load_workbook(io.BytesIO(r.content), read_only=True, data_only=True)
        ark = []
        for ws in wb.worksheets[:3]:
            rader = [[str(c) if c is not None else "" for c in rad] for rad in ws.iter_rows(max_row=6, values_only=True)]
            ark.append({"fil": ws.title, "geometri": "tabell", "antal": ws.max_row, "falt": rader[0] if rader else [],
                        "exempel": rader[1:4]})
        return {"url": url, "mb": round(len(r.content) / 1e6, 2), "skikt": ark}
    except Exception as e:  # noqa: BLE001
        return {"url": url, "fel": str(e)}


ARCGIS = ["https://ext-geodata-lokala-visning.lansstyrelsen.se/arcgis/rest/services",
          "https://ext-geodata.lansstyrelsen.se/arcgis/rest/services"]


def arcgis_lager():
    """Letar VMI-lager i länsstyrelsernas ArcGIS-tjänster och listar deras fält."""
    hittade = []
    for bas in ARCGIS:
        try:
            rot = S.get(bas, params={"f": "json"}, timeout=60).json()
        except Exception as e:  # noqa: BLE001
            FELSOK.append(f"ArcGIS {bas}: {e}")
            continue
        mappar = [m for m in rot.get("folders", []) if re.match(r"lst(w|x|y|z|ac|bd)\b", m, re.I)]
        FELSOK.append(f"ArcGIS {bas}: mappar {rot.get('folders', [])[:40]}")
        for m in mappar:
            try:
                tj = S.get(f"{bas}/{m}", params={"f": "json"}, timeout=60).json().get("services", [])
            except Exception as e:  # noqa: BLE001
                FELSOK.append(f"ArcGIS {m}: {e}")
                continue
            for t in tj:
                url = f"{bas}/{t['name']}/{t['type']}"
                try:
                    info = S.get(url, params={"f": "json"}, timeout=60).json()
                except Exception:  # noqa: BLE001
                    continue
                for lager in info.get("layers", []):
                    if not NYCKELORD.search(lager.get("name", "")):
                        continue
                    lurl = f"{url}/{lager['id']}"
                    try:
                        li = S.get(lurl, params={"f": "json"}, timeout=60).json()
                        antal = S.get(f"{lurl}/query", timeout=60,
                                      params={"where": "1=1", "returnCountOnly": "true", "f": "json"}).json().get("count")
                        ex = S.get(f"{lurl}/query", timeout=60,
                                   params={"where": "1=1", "outFields": "*", "returnGeometry": "false",
                                           "resultRecordCount": 2, "f": "json"}).json()
                        exempel = [f.get("attributes") for f in ex.get("features", [])]
                    except Exception as e:  # noqa: BLE001
                        li, antal, exempel = {}, None, [str(e)]
                    hittade.append({"url": lurl, "namn": lager["name"], "antal": antal,
                                    "falt": [f["name"] for f in li.get("fields", []) or []],
                                    "exempel": json.loads(json.dumps(exempel, default=str))})
    return hittade


def main():
    rapport = {}
    try:
        rapport["_arcgis"] = arcgis_lager()
    except Exception as e:  # noqa: BLE001
        FELSOK.append(f"ArcGIS: {e}")
        rapport["_arcgis"] = []
    katalog = katalog_lankar()
    print(f"Geodatakatalogen gav {len(katalog)} länkar")
    atomer = [u for u in katalog if "/ATOM/" in u and u.lower().endswith(".xml")]
    zippar = [u for u in katalog if u.lower().endswith(".zip")]
    for a in atomer:
        zippar += [urljoin(a, z) for z in atom_lankar(a)]
    zippar = sorted(set(zippar))
    print(f"  varav {len(atomer)} ATOM-flöden och {len(zippar)} zip-filer")
    for kod, mapp in LAN.items():
        print(f"\n== {kod} ({mapp})")
        kandidater = []

        # 1. Naturvårdsverkets nedladdningsyta
        for f in krypa(NV_ROT + mapp + "/"):
            if f.lower().endswith(".zip") and "skiss" not in f.lower() and "mosaik" not in f.lower():
                kandidater.append(f)
            elif re.search(r"\.(gpkg|xlsx?|mdb|accdb|csv)$", f, re.I):
                kandidater.append(f)

        # 2. Länsstyrelsernas filer, funna via geodatakatalogen
        for z in zippar:
            n = z.rsplit("/", 1)[-1].lower()
            if n.startswith(LST_PREFIX[kod] + "."):
                kandidater.append(z)

        # 3. Gissade filnamn efter Västernorrlands mönster
        kandidater += gissade_lankar(kod)

        kandidater = sorted(set(kandidater))
        print(f"  {len(kandidater)} kandidater")
        rapport[kod] = []
        for k in kandidater:
            print("  ->", k)
            if k.lower().endswith(".zip"):
                rapport[kod].append(undersok_zip(k))
            elif re.search(r"\.xlsx$", k, re.I):
                rapport[kod].append(undersok_xlsx(k))
            else:
                rapport[kod].append({"url": k})

    (HAR / "discovered.json").write_text(json.dumps(rapport, ensure_ascii=False, indent=1))

    # Läsbar sammanfattning på körningens sida i GitHub
    rader = ["# VMI-källor som hittades\n"]
    for kod, lista_ in rapport.items():
        if kod.startswith("_"):
            continue
        rader.append(f"## {kod}\n")
        if not lista_:
            rader.append("_Inga kandidater hittades._\n")
        for k in lista_:
            rader.append(f"- `{k['url']}`" + (f" — **fel:** {k['fel']}" if "fel" in k else ""))
            for s in k.get("skikt", []):
                if "fel" in s:
                    rader.append(f"  - `{s['fil']}`: fel {s['fel']}")
                else:
                    rader.append(f"  - `{s['fil']}` ({s['geometri']}, {s['antal']} st): {', '.join(s['falt'])}")
        rader.append("")
    rader.append("## Alla VMI-relaterade länkar i geodatakatalogen\n")
    rader += [f"- `{u}`" for u in katalog if NYCKELORD.search(u)][:100] or ["_Inga._"]
    rader.append("\n## VMI-lager i länsstyrelsernas ArcGIS-tjänster\n")
    for l in rapport.get("_arcgis", []):
        rader.append(f"- `{l['url']}` {l['namn']} ({l['antal']} st): {', '.join(l['falt'])}")
    rader.append("\n## Felsökning\n")
    rader += [f"- {t}" for t in FELSOK]
    rapport["_katalog"] = katalog
    rapport["_felsok"] = FELSOK
    (HAR / "discovered.json").write_text(json.dumps(rapport, ensure_ascii=False, indent=1))
    text = "\n".join(rader)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(text)


if __name__ == "__main__":
    sys.exit(main())
