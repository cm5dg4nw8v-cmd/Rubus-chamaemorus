"""Gränsen "norr om Dalälven".

Dalälvens huvudfåra från mynningen vid Skutskär upp till sammanflödet vid
Djurås, och därifrån Västerdalälven upp mot norska gränsen. Allt som ligger
norr om den linjen räknas som norr om Dalälven; det betyder att hela
Österdalälvens dalgång (Mora, Älvdalen, Idre) kommer med.

Linjen är handritad med några kilometers noggrannhet. Det räcker, eftersom
vi bara avgör på vilken sida av älven en myrs mittpunkt ligger.
Koordinaterna är (longitud, latitud) i WGS84, ordnade från öster till väster.
"""

from shapely.geometry import Point, Polygon

ALVLINJE = [
    (17.42, 60.64),  # mynningen vid Skutskär
    (17.45, 60.57),  # Älvkarleby
    (17.36, 60.48),
    (17.24, 60.40),  # Söderfors
    (17.00, 60.40),  # Hedesunda
    (16.88, 60.29),  # Gysinge
    (16.72, 60.22),  # Färnebofjärden
    (16.50, 60.17),
    (16.20, 60.14),  # Avesta / Krylbo
    (15.99, 60.28),  # Hedemora
    (15.75, 60.35),  # Säter
    (15.55, 60.43),  # Torsång
    (15.42, 60.48),  # Borlänge
    (15.13, 60.56),  # Djurås, där Öster- och Västerdalälven möts
    (14.97, 60.50),  # Mockfjärd
    (14.72, 60.45),  # Björbo
    (14.49, 60.46),  # Nås
    (14.22, 60.51),  # Vansbro
    (14.00, 60.50),  # Äppelbo
    (13.72, 60.69),  # Malung
    (13.35, 60.93),  # Lima
    (13.30, 61.09),  # Transtrand
    (13.27, 61.16),  # Sälen
    (13.00, 61.30),
    (12.70, 61.45),
    (12.30, 61.55),  # mot riksgränsen
]

# Polygonen "norr om älven": älvlinjen, sedan runt via norr och tillbaka.
NORR = Polygon(
    ALVLINJE
    + [(10.0, 61.55), (10.0, 70.0), (25.0, 70.0), (25.0, 60.64)]
)

# Län som helt ligger norr om älven behöver ingen kontroll.
HELA_LANET = {"Y", "Z", "AC", "BD"}
# Län som delas av älven.
DELAT = {"W", "X"}


def norr_om_dalalven(lon: float, lat: float) -> bool:
    return NORR.contains(Point(lon, lat))
