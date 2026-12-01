"""Unit tests of the pure functions: distances, business rules, Wikipedia parsing."""
import pytest

from src.transform.enrich import mag_class
from src.transform.geo import haversine_km
from src.transform.stage_wikipedia import (map_columns, parse_coordinates, parse_date,
                                           parse_magnitude, parse_number)


def test_haversine_beirut_nicosia():
    d = haversine_km(33.8938, 35.5018, 35.1753, 33.3642)
    assert 235 < d < 255          # about 245 km
    assert haversine_km(34, 35, 34, 35) == pytest.approx(0)


@pytest.mark.parametrize("m,expected", [
    (4.0, "Light (4.0-4.9)"), (4.99, "Light (4.0-4.9)"), (5.0, "Moderate (5.0-5.9)"),
    (6.9, "Strong (6.0-6.9)"), (7.8, "Major (7.0+)"), (3.9, None), (None, None)])
def test_mag_class_bins(m, expected):
    assert mag_class(m) == expected


@pytest.mark.parametrize("text,value,scale,approx", [
    ("7.8 Mww", 7.8, "mw", False),
    ("7.4 Ms[3]", 7.4, "ms", False),
    ("Mw 6.1", 6.1, "mw", False),
    ("7.2–7.3", 7.25, "unknown", True),
    ("~7", 7.0, "unknown", True),
    ("unknown", None, "unknown", False),
    (None, None, "unknown", False),
])
def test_parse_magnitude(text, value, scale, approx):
    v, s, a = parse_magnitude(text)
    assert v == value and s == scale and a == approx


def test_parse_magnitude_scale_from_header():
    assert parse_magnitude("6.5", "Mag. (Mw)")[1] == "mw"


@pytest.mark.parametrize("text,expected", [
    ("17 August 1999", (1999, 8, 17)),
    ("August 17, 1999", (1999, 8, 17)),
    ("1999-08-17", (1999, 8, 17)),
    ("c. 1509", (1509, None, None)),
    ("115 AD", (115, None, None)),
    ("464 BC", (-464, None, None)),
    ("?", (None, None, None)),
])
def test_parse_date(text, expected):
    assert parse_date(text) == expected


@pytest.mark.parametrize("text,lat,lon", [
    ("39.80°N 39.51°E", 39.80, 39.51),
    ("40°45′N 29°52′E", 40.75, 29.8667),
    ("40.76; 31.16", 40.76, 31.16),
    ("no coordinates", None, None),
])
def test_parse_coordinates(text, lat, lon):
    a, b = parse_coordinates(text)
    if lat is None:
        assert a is None and b is None
    else:
        assert a == pytest.approx(lat, abs=1e-3) and b == pytest.approx(lon, abs=1e-3)


def test_parse_number_and_columns():
    assert parse_number("~10,000[2]") == 10000
    m = map_columns(["Date", "Time (UTC)", "Place", "Lat.", "Long.", "Deaths", "Mag.", "MMI"])
    assert m["date"] == "Date" and m["magnitude"] == "Mag." and m["latitude"] == "Lat."
    assert m["longitude"] == "Long." and m["time"] == "Time (UTC)"
