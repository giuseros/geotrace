# geotrace

Reconstruct a travel timeline from your photo archive — **fully offline**.

`geotrace` reads the location + time metadata your photos already carry and turns
a messy folder of thousands of images into a clean day-by-day record of which
country you were in, and a list of trips abroad. It was born out of a real need:
filling in the "list all your absences from the country" section of a passport /
residency application from years of accumulated photos.

It reads location data from two sources:

- **Google Photos Takeout sidecars** — the `<image>.json` files (`geoData` +
  `photoTakenTime`), which keep GPS even when the JPEG's own EXIF was stripped.
- **Image EXIF** — `GPSInfo` + `DateTimeOriginal`, for everything else
  (camera roll, etc.).

Coordinates are resolved to country/city with a **bundled offline dataset**
([`reverse_geocoder`](https://github.com/thampiman/reverse-geocoder)).

## Privacy

geotrace makes **no network requests**. Your photos and your coordinates never
leave your machine. The only thing that touches the disk is the CSV output.

## Install

```bash
git clone https://github.com/<you>/geotrace.git
cd geotrace
pip install -r requirements.txt   # Pillow, pillow-heif, reverse_geocoder, numpy
```

## Usage

```bash
python geotrace.py /path/to/your/photo/archive --home GB -o geotrace_out
```

| Flag | Default | Meaning |
|------|---------|---------|
| `archive` | — | folder to scan (recursively) |
| `-o, --out` | `geotrace_out` | output directory |
| `--home` | `GB` | home country ISO code for `absences.csv` (`''` to disable) |
| `--gap` | `3` | merge same-country stays separated by ≤ N days |
| `--min-photos` | `1` | ignore days with fewer than N geotagged photos (noise filter) |
| `--no-exif` | off | only read Takeout sidecars, skip the EXIF scan (much faster) |

## Output

All CSV, in `--out`:

| File | One row per | Columns |
|------|-------------|---------|
| `points.csv` | geolocated photo | date, lat, lon, country, city, admin1, source, file |
| `timeline.csv` | day | date, country, photos |
| `trips.csv` | contiguous country stay | country, start, end, days, photos |
| `absences.csv` | trip away from `--home` | countries, from, to, days, photos |

## Caveats — read before relying on this

- **It's an aid, not proof.** Trip dates are the *first and last geotagged photo*
  of the stay; real entry/exit can be a day or two wider if you took no photos on
  travel days. Cross-check against boarding passes / bank statements for anything
  official.
- **Coverage starts at your earliest geotagged photo.** Older photos with no GPS
  won't appear.
- **Stripped metadata = invisible.** Some apps (e.g. WhatsApp) remove GPS; those
  photos can't contribute a location.
- **Single-photo foreign days** are worth eyeballing — a stray timestamp or a
  cached GPS fix can invent a one-day "trip". Use `--min-photos` to filter them.

## License

MIT — see [LICENSE](LICENSE).
