"""Regenerate the INVENTED test fixtures (not real data). Run once:
    python tests/fixtures/make_fixtures.py
"""
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).parent
random.seed(620)

CENTRES = [  # (lat, lon) of invented clusters
    (37.2, 37.0), (38.4, 38.3), (40.8, 30.9), (38.8, 26.4), (34.7, 32.6), (33.6, 35.5),
    (36.2, 36.1), (39.5, 43.4),
]
MAG_TYPES = ["mb", "mww", "mwr", "ml", "mb", "mww"]


def ms(dt):
    return int(dt.timestamp() * 1000)


def feature(i, dt, lat, lon, depth, mag, mtype, updated=None, status="reviewed"):
    return {
        "type": "Feature", "id": f"fx{i:05d}",
        "properties": {"mag": mag, "place": f"fixture place {i}", "time": ms(dt),
                       "updated": ms(updated or dt + timedelta(days=30)), "tsunami": 0,
                       "felt": None, "sig": int((mag or 0) * 60), "net": "us", "magType": mtype,
                       "status": status, "type": "earthquake",
                       "url": f"https://example.invalid/fx{i:05d}"},
        "geometry": {"type": "Point", "coordinates": [lon, lat, depth]},
    }


feats = []
start = datetime(2021, 1, 1, tzinfo=timezone.utc)
for i in range(90):
    c = random.choice(CENTRES)
    dt = start + timedelta(minutes=random.randint(0, 3 * 365 * 24 * 60))
    feats.append(feature(i, dt, round(c[0] + random.uniform(-0.4, 0.4), 3),
                         round(c[1] + random.uniform(-0.4, 0.4), 3),
                         round(random.uniform(2, 40), 1),
                         round(random.choice([4.0, 4.1, 4.3, 4.5, 4.8, 5.1, 5.6, 6.2]), 1),
                         random.choice(MAG_TYPES)))
# a mainshock and an aftershock on the same day (the matching rule must pick the mainshock)
ms_dt = datetime(2023, 2, 6, 1, 17, 34, tzinfo=timezone.utc)
feats.append(feature(900, ms_dt, 37.226, 37.014, 10.0, 7.8, "mww"))
feats.append(feature(901, ms_dt + timedelta(hours=3), 37.3, 37.1, 10.0, 5.2, "mb"))
# rows that must be quarantined
feats.append(feature(950, start + timedelta(days=40), 36.5, 36.2, 10.0, 3.6, "ml"))     # mag < 4
feats.append(feature(951, start + timedelta(days=50), 36.5, 50.5, 10.0, 4.4, "mb"))     # outside bbox
feats.append(feature(952, start + timedelta(days=60), 38.0, 39.0, 900.0, 4.2, "mb"))    # depth
f = feature(953, start + timedelta(days=70), 38.1, 39.1, 7.0, None, None)                # no magnitude
feats.append(f)
# a warn-only row: unknown magnitude type
feats.append(feature(954, start + timedelta(days=80), 38.3, 39.3, 7.0, 4.6, "mlv"))
(HERE / "usgs_events.geojson").write_text(json.dumps({"type": "FeatureCollection",
                                                      "features": feats}, indent=1))

# revised version of event fx00900 (magnitude revised), used by the incremental test
rev = json.loads(json.dumps(feats))
for ft in rev:
    if ft["id"] == "fx00900":
        ft["properties"]["mag"] = 7.9
        ft["properties"]["updated"] = ms(datetime(2026, 11, 20, tzinfo=timezone.utc))
new = feature(990, datetime(2026, 11, 15, tzinfo=timezone.utc), 38.5, 38.5, 8.0, 4.9, "mwr",
              updated=datetime(2026, 11, 16, tzinfo=timezone.utc))
rev.append(new)
(HERE / "usgs_events_revised.geojson").write_text(json.dumps({"type": "FeatureCollection",
                                                              "features": rev}, indent=1))


def gn(gid, name, lat, lon, fclass, fcode, cc, pop, admin1="00"):
    cols = [str(gid), name, name, "", str(lat), str(lon), fclass, fcode, cc, "", admin1,
            "", "", "", str(pop), "", "0", "Europe/Istanbul", "2024-01-01"]
    return "\t".join(cols)


LB = [gn(1001, "Beirut", 33.8938, 35.5018, "P", "PPLC", "LB", 1916100, "04"),
      gn(1002, "Tripoli", 34.4367, 35.8497, "P", "PPLA", "LB", 229398, "09"),
      gn(1003, "Sidon", 33.5631, 35.3689, "P", "PPLA", "LB", 163554, "06"),
      gn(1004, "Tyre", 33.2733, 35.1939, "P", "PPL", "LB", 117000, "06"),
      gn(1005, "Zahle", 33.8497, 35.9042, "P", "PPLA", "LB", 78145, "11"),
      gn(1006, "Baalbek", 34.0058, 36.2181, "P", "PPL", "LB", 30916, "11"),
      gn(1007, "Byblos", 34.1236, 35.6519, "P", "PPL", "LB", 40000, "05"),
      gn(1008, "Old village", 33.7, 35.6, "P", "PPLQ", "LB", 1500, "05"),          # abandoned
      gn(1009, "Hamlet", 33.75, 35.7, "P", "PPL", "LB", 0, "05"),                   # unknown pop
      gn(1010, "Mount Lebanon", 33.83, 35.58, "A", "ADM1", "LB", 1800000, "05"),   # not class P
      gn(1011, "Litani", 33.34, 35.25, "H", "STM", "LB", 0, "00")]                  # river
TR = [gn(2001, "Istanbul", 41.0138, 28.9497, "P", "PPLA", "TR", 14804116, "34"),
      gn(2002, "Ankara", 39.9199, 32.8543, "P", "PPLC", "TR", 3517182, "68"),
      gn(2003, "Izmir", 38.4127, 27.1384, "P", "PPLA", "TR", 2500603, "35"),
      gn(2004, "Antakya", 36.2025, 36.1606, "P", "PPLA", "TR", 216960, "31"),
      gn(2005, "Kahramanmaras", 37.5858, 36.9371, "P", "PPLA", "TR", 376045, "46"),
      gn(2006, "Gaziantep", 37.0594, 37.3825, "P", "PPLA", "TR", 1065975, "83"),
      gn(2007, "Adana", 36.9862, 35.3253, "P", "PPLA", "TR", 1248988, "81"),
      gn(2008, "Malatya", 38.3552, 38.3095, "P", "PPLA", "TR", 426381, "44"),
      gn(2009, "Elazig", 38.6743, 39.2232, "P", "PPLA", "TR", 271492, "23"),
      gn(2010, "Van", 38.4946, 43.3830, "P", "PPLA", "TR", 371713, "65"),
      gn(2011, "Duzce", 40.8389, 31.1639, "P", "PPLA", "TR", 125240, "93"),
      gn(2012, "Izmit", 40.7654, 29.9408, "P", "PPLA", "TR", 196571, "41"),
      gn(2013, "Nurdagi", 37.1764, 36.7372, "P", "PPLA2", "TR", 21000, "83"),
      gn(2014, "Ayvalik", 39.3194, 26.6936, "P", "PPLA2", "TR", 38000, "10"),
      gn(2015, "Ani", 40.5075, 43.5728, "P", "PPLH", "TR", 0, "36"),                # historical
      gn(2016, "Small village", 38.0, 39.0, "P", "PPL", "TR", 1200, "44"),
      gn(2017, "Broken record", "", 30.0, "P", "PPL", "TR", 5000, "44"),           # no latitude
      gn(2018, "Taurus Mountains", 37.0, 33.0, "T", "MTS", "TR", 0, "00")]
CY = [gn(3001, "Nicosia", 35.1753, 33.3642, "P", "PPLC", "CY", 200452, "04"),
      gn(3002, "Limassol", 34.6841, 33.0379, "P", "PPLA", "CY", 154000, "05"),
      gn(3003, "Larnaca", 34.9229, 33.6233, "P", "PPLA", "CY", 72000, "03"),
      gn(3004, "Paphos", 34.7720, 32.4297, "P", "PPLA", "CY", 35961, "06")]
for cc, rows in (("LB", LB), ("TR", TR), ("CY", CY)):
    (HERE / f"geonames_{cc}.txt").write_text("\n".join(rows) + "\n", encoding="utf-8")
print("fixtures written")
