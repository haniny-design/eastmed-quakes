"""Distance helpers (great-circle distance on a spherical Earth)."""
from __future__ import annotations

import numpy as np

EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1, lon1, lat2, lon2):
    """Great-circle distance in km. Works on scalars and on broadcastable arrays."""
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = (np.sin((lat2 - lat1) / 2) ** 2
         + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


def distance_matrix_chunks(ev_lat, ev_lon, pl_lat, pl_lon, chunk: int = 250):
    """Yield (start, end, distances[events_chunk, places]) to bound memory."""
    ev_lat = np.asarray(ev_lat, dtype=float)
    ev_lon = np.asarray(ev_lon, dtype=float)
    pl_lat = np.asarray(pl_lat, dtype=float)[None, :]
    pl_lon = np.asarray(pl_lon, dtype=float)[None, :]
    for s in range(0, len(ev_lat), chunk):
        e = min(s + chunk, len(ev_lat))
        d = haversine_km(ev_lat[s:e, None], ev_lon[s:e, None], pl_lat, pl_lon)
        yield s, e, d
