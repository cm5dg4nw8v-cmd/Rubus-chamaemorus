# Rubus chamaemorus

Hjortronskannern: en karta som hittar lovande hjortronmyrar norr om Dalälven. Den bygger på Naturvårdsverkets våtmarksinventering (VMI).

## Innehåll

| Sökväg | Vad det är |
| --- | --- |
| `index.html` | Appen. Den laddar myrdatan för de län som ligger inom sökradien. |
| `hjortronskannern.html` | Den gamla Hälsinglandsversionen med inbäddad data. Den fungerar även som fil, utan webbserver. |
| `data/` | En datafil per län (`W.json`, `X.json` …) och `index.json`. Filerna skapas av datapipelinen. |
| `pipeline/` | Python-skript som hämtar och bearbetar VMI. |
| `.github/workflows/vmi-data.yml` | GitHub Actions-flödet som kör pipelinen. |

## Poängen när myrtypen saknas

Myrtypen väger 38 % av poängen. Saknas den räknas den inte med, och de andra faktorerna får dela på dess vikt. Likhetskriteriet jämför då naturvärdesklass i stället för myrtyp. Poäng från myrar med och utan känd typ är därför inte helt jämförbara.

## Så uppdateras datan

1. Öppna fliken **Actions** i repot och välj **VMI-data** till vänster.
2. Tryck på **Run workflow**.
   - Steget **leta** tar reda på var VMI-filerna för varje län finns och vilka fält de har. Resultatet visas på körningens sida och sparas i `pipeline/discovered.json`.
   - Steget **bygg** hämtar myrarna ur länsstyrelsernas nationella VMI-lager och skriver `data/<län>.json`. Källorna står i `pipeline/sources.json`.

Länen är Dalarna (W), Gävleborg (X), Västernorrland (Y), Jämtland (Z), Västerbotten (AC) och Norrbotten (BD). I Dalarna och Gävleborg behålls bara myrar vars mittpunkt ligger norr om Dalälven. Mer om gränsen finns i `pipeline/dalalven.py`.

Det nationella lagret saknar myrtyp. Myrtyp läggs därför bara på för Norrbotten (från länsstyrelsens delobjektsskikt) och Hälsingland (från appens ursprungliga data). För övriga myrar är typen okänd.

VMI täcker inte fjällen. Där ingår bara myrar större än 10 ha, och i Norrbotten bara myrar större än 50 ha.

## Källor

VMI © Naturvårdsverket och länsstyrelserna, öppna data (CC0).
