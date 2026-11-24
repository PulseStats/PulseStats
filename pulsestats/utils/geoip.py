"""
utils/geoip.py

The country of an IP address, from whichever MaxMind database `GeoIP2DatabasePath` points at.

`Reader.country()` only accepts a *Country* database: on a GeoLite2 / GeoIP2 **City** database it raises
`TypeError: The country method cannot be used with the GeoLite2-City database`, although a City database holds the
country of every address as well. Game servers usually ship the City one (SourceMod's GeoIP extension reads it), so
pointing the daemon at the file the server already has logged a traceback for every player who connected and never
set a country. The database's own metadata says which kind it is, so the right method is chosen per database.
"""
from __future__ import annotations

from typing import Any

# databases whose records are a superset of the Country one and that `Reader.country()` refuses
_CITY_LIKE = ("City", "Enterprise")


def lookup_country(reader: Any, ip: str) -> Any:
    """`reader.city(ip)` on a City / Enterprise database, `reader.country(ip)` otherwise. Both have `.country`."""
    database_type = ""
    metadata = getattr(reader, "metadata", None)
    if callable(metadata):
        try:
            database_type = str(metadata().database_type)
        except Exception:
            database_type = ""
    if any(kind in database_type for kind in _CITY_LIKE) and callable(getattr(reader, "city", None)):
        return reader.city(ip)
    return reader.country(ip)
