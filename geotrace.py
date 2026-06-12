#!/usr/bin/env python3
"""
geotrace - reconstruct a travel timeline from your photo archive, fully offline.

It reads location + time metadata from:
  (a) Google Photos Takeout sidecars  (<image>.json -> geoData + photoTakenTime)
  (b) image EXIF                       (GPSInfo + DateTimeOriginal)

then reverse-geocodes each point to a country/city locally (no network, no data
leaves your machine) and collapses the result into a day-by-day timeline and a
list of trips / absences from your home country.

Outputs (CSV) in the chosen output directory:
  points.csv     every geolocated photo: date, lat, lon, country, city, source, file
  timeline.csv   one row per day: date, country, photos
  trips.csv      every contiguous country stay: country, start, end, days, photos
  absences.csv   trips away from --home: countries, from, to, days, photos

Privacy: coordinates are resolved with the bundled offline reverse_geocoder
dataset. geotrace makes no network requests.
"""
from __future__ import annotations
import argparse, os, sys, json, csv, datetime as dt
from collections import defaultdict, Counter

IMG_EXT = {".jpg", ".jpeg", ".png", ".tiff", ".heic"}


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


# --------------------------------------------------------------------------- #
# Phase 1a: Google Photos Takeout JSON sidecars
# --------------------------------------------------------------------------- #
def collect_sidecars(archive: str):
    points, shadowed = [], set()
    n = 0
    for root, _, files in os.walk(archive):
        for fn in files:
            if not fn.endswith(".json"):
                continue
            p = os.path.join(root, fn)
            try:
                with open(p) as fh:
                    d = json.load(fh)
            except Exception:
                continue
            shadowed.add(os.path.join(root, fn[:-5]))  # the image it describes
            geo = d.get("geoData") or {}
            lat, lon = geo.get("latitude"), geo.get("longitude")
            t = (d.get("photoTakenTime") or {}).get("timestamp")
            if not t:
                continue
            if (lat in (None, 0, 0.0)) and (lon in (None, 0, 0.0)):
                continue
            n += 1
            points.append((int(t), float(lat), float(lon), "takeout", p))
    log(f"[1a] sidecar points with GPS: {n}")
    return points, shadowed


# --------------------------------------------------------------------------- #
# Phase 1b: EXIF for images that have no sidecar
# --------------------------------------------------------------------------- #
def _setup_pil():
    from PIL import Image, ExifTags
    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()
    except Exception:
        pass
    gps_ifd = next(k for k, v in ExifTags.TAGS.items() if v == "GPSInfo")
    dto = next(k for k, v in ExifTags.TAGS.items() if v == "DateTimeOriginal")
    return Image, gps_ifd, dto


def _ratio(x):
    try:
        return float(x)
    except Exception:
        return x[0] / x[1] if x[1] else 0.0


def _gps_from_exif(exif, gps_ifd):
    gps = exif.get_ifd(gps_ifd)
    if not gps:
        return None
    try:
        def dms(v):
            d, m, s = v
            return _ratio(d) + _ratio(m) / 60 + _ratio(s) / 3600
        lat, lon = dms(gps[2]), dms(gps[4])
        if gps.get(1) == "S":
            lat = -lat
        if gps.get(3) == "W":
            lon = -lon
        if lat == 0 and lon == 0:
            return None
        return lat, lon
    except Exception:
        return None


def collect_exif(archive: str, shadowed: set):
    try:
        Image, gps_ifd, dto = _setup_pil()
    except Exception as e:
        log(f"[1b] PIL unavailable, skipping EXIF pass: {e}")
        return []
    points, scanned, found = [], 0, 0
    for root, _, files in os.walk(archive):
        for fn in files:
            if os.path.splitext(fn)[1].lower() not in IMG_EXT:
                continue
            fp = os.path.join(root, fn)
            if fp in shadowed:
                continue
            scanned += 1
            if scanned % 2000 == 0:
                log(f"[1b] scanned {scanned} images, {found} with GPS")
            try:
                exif = Image.open(fp).getexif()
                if not exif:
                    continue
                latlon = _gps_from_exif(exif, gps_ifd)
                if not latlon:
                    continue
                t = None
                ds = (exif.get_ifd(0x8769) or {}).get(dto) or exif.get(306)
                if ds:
                    try:
                        t = int(dt.datetime.strptime(ds, "%Y:%m:%d %H:%M:%S").timestamp())
                    except Exception:
                        t = None
                if t is None:
                    t = int(os.path.getmtime(fp))
                found += 1
                points.append((t, latlon[0], latlon[1], "exif", fp))
            except Exception:
                continue
    log(f"[1b] EXIF points with GPS: {found} (scanned {scanned})")
    return points


# --------------------------------------------------------------------------- #
# Phase 2: offline reverse geocoding
# --------------------------------------------------------------------------- #
def geocode(points):
    import reverse_geocoder as rg
    if not points:
        return []
    log("[2] reverse geocoding (offline)...")
    geo = rg.search([(la, lo) for _, la, lo, _, _ in points])
    rows = []
    for (epoch, la, lo, src, fp), g in zip(points, geo):
        date = dt.datetime.fromtimestamp(epoch, dt.timezone.utc).date()
        rows.append({
            "date": date.isoformat(),
            "lat": round(la, 5), "lon": round(lo, 5),
            "country": g["cc"], "city": g["name"],
            "admin1": g["admin1"], "source": src, "file": fp,
        })
    rows.sort(key=lambda r: r["date"])
    return rows


# --------------------------------------------------------------------------- #
# Phase 3: timeline + trips + absences
# --------------------------------------------------------------------------- #
def day_countries(rows, min_photos: int):
    by_day = defaultdict(Counter)
    for r in rows:
        by_day[r["date"]][r["country"]] += 1
    # drop days whose only evidence is below the noise threshold
    day_cc = {}
    for d, cc in by_day.items():
        if sum(cc.values()) < min_photos:
            continue
        day_cc[d] = cc.most_common(1)[0][0]
    return by_day, day_cc


def collapse(day_cc, by_day, gap: int, home: str | None):
    """Collapse consecutive same-country days into trips (merging short gaps)."""
    trips, cur = [], None
    for d in sorted(day_cc):
        dd = dt.date.fromisoformat(d)
        cc = day_cc[d]
        if home is not None and cc == home:
            cc_key, want = None, False  # home days break foreign runs
        else:
            cc_key, want = cc, True
        if home is None:
            want = True
        if not want:
            if cur:
                trips.append(cur); cur = None
            continue
        photos = sum(by_day[d].values())
        if cur and cur["country"] == cc and (dd - cur["_last"]).days <= gap:
            cur["end"], cur["_last"] = d, dd
            cur["photos"] += photos
        else:
            if cur:
                trips.append(cur)
            cur = {"country": cc, "start": d, "end": d, "_last": dd, "photos": photos}
    if cur:
        trips.append(cur)
    return trips


def days_inclusive(a: str, b: str) -> int:
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days + 1


def write_csv(path, header, rows):
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser(
        description="Reconstruct a travel timeline from a photo archive, fully offline.")
    ap.add_argument("archive", help="path to your photo archive (recursed)")
    ap.add_argument("-o", "--out", default="geotrace_out", help="output directory")
    ap.add_argument("--home", default="GB",
                    help="home country ISO code for absences.csv (default GB; '' to disable)")
    ap.add_argument("--gap", type=int, default=3,
                    help="merge same-country stays separated by <= N days (default 3)")
    ap.add_argument("--min-photos", type=int, default=1,
                    help="ignore days with fewer than N geotagged photos (noise filter)")
    ap.add_argument("--no-exif", action="store_true",
                    help="only read Takeout sidecars, skip the EXIF scan")
    args = ap.parse_args()

    if not os.path.isdir(args.archive):
        ap.error(f"archive not found: {args.archive}")
    os.makedirs(args.out, exist_ok=True)
    home = args.home or None

    points, shadowed = collect_sidecars(args.archive)
    if not args.no_exif:
        points += collect_exif(args.archive, shadowed)
    log(f"[total] geolocated points: {len(points)}")

    rows = geocode(points)
    if not rows:
        log("No geolocated photos found. Nothing to write.")
        return

    write_csv(os.path.join(args.out, "points.csv"),
              ["date", "lat", "lon", "country", "city", "admin1", "source", "file"],
              [[r[k] for k in ("date", "lat", "lon", "country", "city",
                               "admin1", "source", "file")] for r in rows])

    by_day, day_cc = day_countries(rows, args.min_photos)
    write_csv(os.path.join(args.out, "timeline.csv"), ["date", "country", "photos"],
              [[d, day_cc[d], sum(by_day[d].values())] for d in sorted(day_cc)])

    trips = collapse(day_cc, by_day, args.gap, home=None)
    write_csv(os.path.join(args.out, "trips.csv"),
              ["country", "start", "end", "days", "photos"],
              [[t["country"], t["start"], t["end"],
                days_inclusive(t["start"], t["end"]), t["photos"]] for t in trips])

    if home:
        abs_trips = collapse(day_cc, by_day, args.gap, home=home)
        write_csv(os.path.join(args.out, "absences.csv"),
                  ["countries", "from", "to", "days", "photos"],
                  [[t["country"], t["start"], t["end"],
                    days_inclusive(t["start"], t["end"]), t["photos"]] for t in abs_trips])
        log(f"[3] absences from {home}: {len(abs_trips)} trips")

    log(f"[done] wrote CSVs to {args.out}")


if __name__ == "__main__":
    main()
