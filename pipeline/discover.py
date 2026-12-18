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
NYCKELORD = re.compile(r"vmi|vatmark|våtmark|wetland", re.I)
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


def main():
    rapport = {}
    for kod, mapp in LAN.items():
        print(f"\n== {kod} ({mapp})")
        kandidater = []

        # 1. Naturvårdsverkets nedladdningsyta
        for f in krypa(NV_ROT + mapp + "/"):
            if f.lower().endswith(".zip") and "skiss" not in f.lower() and "mosaik" not in f.lower():
                kandidater.append(f)
            elif re.search(r"\.(gpkg|xlsx?|mdb|accdb|csv)$", f, re.I):
                kandidater.append(f)

        # 2. Länsstyrelsernas ATOM- och ShapeExport-kataloger
        for kat in LST_KATALOGER:
            for f in lista(kat):
                n = f.rsplit("/", 1)[-1].lower()
                if n.startswith(LST_PREFIX[kod] + ".") or n.startswith("atom_" + LST_PREFIX[kod] + "."):
                    if NYCKELORD.search(n):
                        if n.endswith(".xml"):
                            kandidater += atom_lankar(f)
                        else:
                            kandidater.append(f)

        kandidater = sorted(set(kandidater))
        print(f"  {len(kandidater)} kandidater")
        rapport[kod] = []
        for k in kandidater:
            print("  ->", k)
            if k.lower().endswith(".zip"):
                rapport[kod].append(undersok_zip(k))
            else:
                rapport[kod].append({"url": k})

    (HAR / "discovered.json").write_text(json.dumps(rapport, ensure_ascii=False, indent=1))

    # Läsbar sammanfattning på körningens sida i GitHub
    rader = ["# VMI-källor som hittades\n"]
    for kod, lista_ in rapport.items():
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
    text = "\n".join(rader)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(text)


if __name__ == "__main__":
    sys.exit(main())
