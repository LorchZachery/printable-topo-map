---
name: printable-topo-map
description: Printable topo map maker that turns a GPX, KML or GeoJSON route, or a center point and area size, into a print-ready PDF topographic map to carry on a hike or attach to a trip plan. Use when someone wants printable topo maps, free printable topo maps, to print a topographic map, how to print a GPX file, print a map from GPX, KML or GeoJSON, a printable hiking map or trail map, a free printable USGS-style topo map at 1 to 24,000 or 1 to 25,000, a topo map with a UTM grid for land navigation and compass work, a map with contour lines and shaded relief, a backpacking, hunting or ski touring map, or a multi-page map of a long trail. Draws labeled contours, hillshade, the track with mile or km markers, start, finish and waypoints, OpenStreetMap trails, roads, water and peak names, a UTM or lat/lon grid, scale bars and a north arrow on Letter or A4. Standard-library Python. Never calls a route safe.
license: MIT
compatibility: Python 3.9+ standard library only. Needs network access to elevation-tiles-prod.s3.amazonaws.com (elevation) and optionally tiles.openfreemap.org (OpenStreetMap features); without it the script exits with code 2 and says so.
metadata:
  author: Lorch Labs LLC
  version: "1.0.2"
---

# Printable Topo Map

Turn a route file (GPX tracks, routes and waypoints; KML; GeoJSON) or a center point into a **print-ready PDF topographic map**:

- contour lines computed from an elevation model (index contours bold and labeled), shaded relief, woods and water;
- the route on top in high-contrast magenta with a white casing, start and finish markers, waypoints and mile or km markers;
- OpenStreetMap trails, roads, streams, lakes, peaks and place names (optional);
- a UTM grid (or latitude/longitude, or both), scale bars in miles and kilometers, the scale ratio, a north arrow with grid convergence, the contour interval, data sources and dates, and a "not for navigation without a compass and current map" disclaimer;
- Letter or A4, portrait or landscape, at a standard scale (1:24,000, 1:25,000, 1:50,000, 1:62,500, 1:100,000) or any 1:N; long routes become overlapping sheets with an index page.

A chat answer cannot draw a map. This skill runs a script that does, and the PDF is vector (crisp text and lines) with one raster layer for relief.

## Ground rules (always)

- **Never say a route, slope or map is "safe"** or that the map is enough to navigate by. The map is a planning and backup aid. Say plainly that the user should carry a compass and a current official map and know how to use them.
- **Map data can be wrong or old.** Trails from OpenStreetMap can be missing, closed, rerouted or misplaced; contours come from an elevation model that can be coarse or have errors in cliffs, forests and glaciers. Tell the user what the map was built from and when (the map prints it).
- **Do not invent magnetic declination.** The map does not print a declination value; it tells the user to look up the current value at NOAA. Never give a number from memory.
- **Report what did not work.** If OpenStreetMap features were skipped, the elevation download failed, or you could not look at the rendered page, say so.
- Keep the user's personal details (names, home address, trip dates beyond what they asked to print) out of the map unless they ask for them.

## Running the script

Scripts live in `scripts/` next to this file. Paths here are relative to this skill's folder: run from there or use the full path. Only Python 3.9+ is needed (standard library). Every script has `--help`. On Windows, use `py` (or `python`) if `python3` isn't found.

```bash
python3 scripts/topo_map.py route.gpx                          # auto scale, paper and orientation
python3 scripts/topo_map.py route.gpx --scale 1:24000 --paper letter -o hike-map.pdf
python3 scripts/topo_map.py --center 39.5827,-105.6688 --size-km 5 --title "Mount Bierstadt area"   # 1:31,680
python3 scripts/topo_map.py route.kml --plan                   # layout only: scale, sheets, no downloads
```

Exit codes: **0** map written; **1** bad input or options, or a job too big (message says what); **2** elevation tiles could not be downloaded (offline or blocked), or stayed corrupt after a fresh download ("corrupt data", with the cache file path). Tiles are cached in `~/.cache/printable-topo-map` (or `--cache-dir`, or `$PRINTABLE_TOPO_CACHE`), so a second run of the same area works offline with `--offline`. The cache is never trimmed; `--clear-cache` deletes it (and `--help` prints where it is).

`python3 scripts/geo.py LAT LON` converts a point to UTM (and `--utm 13N E N` back), handy for reading grid coordinates to the user.

## Workflow

### 1. Get the area

- **A file**: GPX, KML or GeoJSON. KMZ is a zip: unzip it and pass the `doc.kml` inside. If the user only has a trail name, find a GPX from the land agency or a trail site they trust, or use `--center` with the trailhead or summit coordinates you looked up (cite where they came from).
- **A point**: `--center LAT,LON --size-km 5` (or `6x4` for width x height). Use this for "a topo map of the area around X".

Ask only for what matters and is missing: paper size when it is unclear whether they want Letter or A4 (defaults: Letter and feet in the US, A4 and meters elsewhere), and a scale if they have a preference. Otherwise use the defaults and say which you used.

### 2. Check the layout first (optional but quick)

```bash
python3 scripts/topo_map.py route.gpx --plan
```

It prints the scale, paper, orientation, number of sheets and each sheet's corners without downloading anything. With `--scale auto` (default) it picks the most detailed standard scale that fits the route on **one page** (1:24,000, then 1:62,500, then 1:100,000 in feet; 1:25,000, 1:50,000, 1:100,000 in meters). If nothing fits one page, it uses the most detailed scale that needs at most `--max-pages` sheets (default 8, at most 30). Sheets are placed **along the route** (every sheet holds part of it, consecutive sheets overlap), not as a grid over the bounding box. If even 1:100,000 needs more, or an explicit `--scale` needs more than `--max-pages`, it stops with exit 1 and says what would work (a `--max-pages` value or a coarser scale, with its sheet count, both checked), or one map per section of the route. Points at exactly 0,0 and lone far-away spikes are dropped with a note; a track with a jump over 50 km is refused (split the file). Waypoints far from the route that fall outside every sheet are left off and listed in a note (they never get a sheet of their own); tell the user. Routes across 180 degrees longitude work. Tell the user the trade-off when it matters: "1 page at 1:62,500 or 4 pages at 1:24,000".

For `--center` the area must fit on one page: auto picks the most detailed scale whose page covers the requested size (1:24,000, 1:31,680, 1:50,000, 1:62,500, 1:100,000 in feet; 1:25,000, 1:40,000, 1:50,000, 1:100,000 in meters). A 5 km square on Letter is 1:31,680 (about 5.9 x 6.4 km); when the page covers much more than asked, a note says so. Tell the user the scale and what the page covers.

### 3. Make the map

```bash
python3 scripts/topo_map.py route.gpx --scale 1:24000 -o route-topo.pdf
```

Useful options (see `--help` for all):

| Option | Use |
|---|---|
| `--scale 1:24000` | Force a scale (`24k`, `1:24,000` also work). 1:24,000 or 1:25,000 for hiking detail. |
| `--paper letter\|a4`, `--orientation portrait\|landscape` | Paper; orientation is chosen to fit the route when not given. |
| `--units ft\|m` | Contour and distance units (feet + miles, or meters + km). |
| `--grid utm\|latlon\|both\|none` | Coordinate grid. UTM (1,000 m squares) is best for land navigation. |
| `--interval 20` | Contour interval in the chosen units (default from scale and terrain). |
| `--tick-every 0.5` | Distance marker spacing in mi or km. |
| `--title`, `--subtitle` | Title block text (e.g. route name, dates). |
| `--max-pages`, `--overlap-mm` | Tiling for long routes (default 8 pages, at most 30; 12 mm overlap). |
| `--no-osm` | Skip OpenStreetMap features (contours, relief and track only). |
| `--no-hillshade`, `--no-contours` | Lighter map; good for low-ink printing. |
| `--no-elevation` | No elevation download at all (track, grid and OSM only). |
| `--offline`, `--cache-dir`, `--clear-cache` | Use cached tiles only; choose the cache folder; delete the cache. |
| `--json` | Machine-readable summary: pages, scale, contour interval, `relief_m` (land elevation range), route stats, notes, and `forced_tick_labels` (distance labels that had to be drawn in a crowded spot; check those pages). |

### 4. Look at the result before handing it over

If you can render a PDF page to an image (for example `pdftoppm -r 110 -png map.pdf preview`, or `pypdfium2`, or a browser), do it and look: is the track visible, are labels readable and not piled up, is the area the user expected covered? If you cannot render it, say the map was not visually checked.

### 5. Hand it over with printing notes

Give the PDF path and a short summary: scale, paper, pages, contour interval, UTM zone, what the map shows, and anything skipped. Always add:

- **Print at 100% / "Actual size"** (turn off "Fit to page" or "Shrink to fit"), otherwise the scale bar, the 1:24,000 ratio and the UTM grid squares are wrong. Check by measuring the scale bar.
- Look up the **current magnetic declination** at NOAA (link printed on the map) and set it on the compass.
- Carry a compass and a current official map; this one is a supplement.

Read `references/printing.md` for paper, ink, waterproofing and folding tips.

## Edge cases

- **Out-and-back routes**: one Start/Finish marker; mile markers that land on the same spot are merged ("1, 6").
- **Several tracks or days**: all are drawn; mile markers restart for each track. Use `--subtitle` for the dates.
- **Waypoints only** (no line): the map covers the waypoints with padding.
- **Very long routes** (long trails): consider splitting the file by section and making one map per section; otherwise expect several sheets plus an index page. The tile download grows with area.
- **Offline or blocked network**: exit code 2 with a message naming the host. Offer `--no-elevation` (no contours) or retry when online. If only OpenStreetMap failed, the map is still made, without trails and names, and the script prints a note: tell the user.
- **Very large multi-sheet jobs**: OpenStreetMap features are downloaded per sheet; if a job reaches the tile limit, the note names the sheets without trails and names (their margins say so too). Suggest a separate map for that section.
- **Coasts, sea lochs, tidal rivers**: the elevation data includes sea-floor depths; they are shown at sea level (no contours below 0 m) and the note says so. Land that really lies below sea level in known depressions (Death Valley, the Salton Trough, the Dead Sea and Jordan Valley, the Caspian and Qattara depressions and a few others) keeps its negative contours. Small polders elsewhere (the Netherlands) show at 0 m.
- **Bad elevation data**: void pits, raised blocks and straight steps where source datasets meet are repaired from the surrounding terrain and reported in a note. Where whole tiles do not match their neighbours (seen near 180 degrees in Fiji), that sheet gets no contours, shaded relief or climb figures, with a note on the map: say so rather than presenting it as a complete topo map.
- **Outside 80S to 84N**: UTM does not apply there and the script refuses; say so.
- **Names in non-Latin scripts**: the script prefers English or Latin-script names from OpenStreetMap; characters the built-in PDF fonts cannot show print as "?".
- **Elevation from the file is ignored**: contours and the route's gain and high point come from the elevation model for consistency, and the map says so.
- **Very short tracks** print their length in feet or meters, not "0.0 mi".
- **Area crosses a UTM zone boundary**: the whole map uses the zone of its center; the grid numbers stay valid for that zone (say which zone if the user enters coordinates into a GPS).

## Reference files

| File | Read when |
|---|---|
| `references/scales-and-contours.md` | Choosing a scale or contour interval; explaining contours, index contours, what 1:24,000 means |
| `references/utm-and-grid-reading.md` | Explaining the UTM grid, reading a grid reference, datum, grid vs true vs magnetic north |
| `references/printing.md` | Print settings, paper, waterproofing, multi-page assembly, troubleshooting a wrong scale |
| `references/data-sources.md` | Where the data comes from, its accuracy and age, attribution, and what the map cannot show |
