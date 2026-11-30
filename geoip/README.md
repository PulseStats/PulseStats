# GeoIP database (optional)

Put a MaxMind **GeoLite2-Country.mmdb** here to give players their country and flag.

1. Create a free MaxMind account and download *GeoLite2 Country* (the `.mmdb` file): https://dev.maxmind.com/geoip/geolite2-free-geolocation-data
2. Copy it into this folder as `GeoLite2-Country.mmdb`.
3. In the website: **Settings → GeoIP2DatabasePath** = `/app/geoip/GeoLite2-Country.mmdb`, then restart:
   `docker compose restart pulsestats`.

The file is never committed (`*.mmdb` is in `.gitignore`): its licence is MaxMind's, not ours to ship.
