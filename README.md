# Printable Topo Map Maker: Free Printable Topo Maps from a GPX, KML or GeoJSON File (PDF)

**Make printable topo maps from a GPX, KML or GeoJSON file.** An agent skill (Claude Code, Claude.ai, ChatGPT, Codex and other Agent Skills clients) that turns your route, or a center point and size, into a print-ready PDF topographic map: contour lines and shaded relief computed from elevation data, your track with mile or kilometer markers, OpenStreetMap trails, roads, water and peak names, a UTM grid for land navigation, scale bars and a north arrow, on Letter or A4 at 1:24,000, 1:25,000, 1:50,000, 1:62,500 or 1:100,000.

**[Printable topo map guide and FAQ on lorchlabs.com](https://lorchlabs.com/skills/printable-topo-map)**

A chatbot can describe a map. It cannot draw one. This skill ships a standard-library Python script that does.

[![Mount Bierstadt topo map at 1:24,000 on Letter paper](examples/mount-bierstadt-topo.png)](examples/mount-bierstadt-topo.pdf)

*Example: [examples/mount-bierstadt-topo.pdf](examples/mount-bierstadt-topo.pdf), made from a GPX of the Mount Bierstadt trail (Colorado) at 1:24,000 on Letter paper. Not for navigation.*

## Install

### Claude Code, Codex, Cursor, GitHub Copilot, Gemini CLI and other agents

```bash
npx skills add LorchZachery/printable-topo-map
```

This uses the open-source [`skills`](https://github.com/vercel-labs/skills) installer (needs Node.js) and asks which agents to install for.

### Claude Code plugin

```text
/plugin marketplace add LorchZachery/printable-topo-map
/plugin install printable-topo-map@printable-topo-map
```

### Claude.ai and the Claude desktop app

1. Download `printable-topo-map.zip` from this repo's [Releases](https://github.com/LorchZachery/printable-topo-map/releases) page.
2. In Claude, open **Customize > Skills** (on some plans and versions this is under **Settings**), choose **Add**, then **Upload skill**, and select the zip.
3. Turn the skill on. Skills need code execution enabled; on Team and Enterprise plans an admin may need to allow uploads. The map script also needs internet access from the code sandbox to `elevation-tiles-prod.s3.amazonaws.com` and `tiles.openfreemap.org`; if your sandbox blocks them, the script says so (exit code 2) and you can run it on your own computer instead.

### ChatGPT

1. Download `printable-topo-map.zip` from [Releases](https://github.com/LorchZachery/printable-topo-map/releases).
2. In ChatGPT, open **Skills** (at the time of writing: **Plugins** in the sidebar, then the **Skills** tab), choose **Add**, then **Upload from your computer**.
3. Skills in ChatGPT are currently available on Business, Enterprise, Healthcare and Edu workspaces, and a workspace admin may need to enable skill uploads. Menu names change; check OpenAI's help center if yours differ.

### Remote MCP server: ChatGPT, Claude and other apps, nothing to install

The same scripts also run as a free remote MCP server. No account, no sign-in:

```text
https://topo-mcp.lorchlabs.com/mcp
```

- **ChatGPT**: open **Plugins**, choose **+**, then **Add custom MCP server**, paste the URL and pick **No authentication**.
- **Claude**: **Customize > Connectors > Add custom connector**, paste the URL, choose **No sign-in**.
- **Claude Code**: `claude mcp add --transport http printable-topo-map https://topo-mcp.lorchlabs.com/mcp`
- **Codex**: `codex mcp add printable-topo-map --url https://topo-mcp.lorchlabs.com/mcp`

Files are processed in memory and deleted when the tool finishes. Setup for VS Code, Cursor and other clients: [lorchlabs.com/mcp](https://lorchlabs.com/mcp).

### Manual install

Copy the `skills/printable-topo-map` folder into your agent's skills folder (for example `~/.claude/skills/` for Claude Code).

## How to use it

Then ask, for example: *"Make a printable topo map of this GPX at 1:24,000"*, *"Print a topographic map of the area around Mount Whitney, 6 km across, on A4"*, or *"Turn my KML into a map I can print for my trip plan."*

## Printable topo maps from your GPX file

Give the skill a GPX (tracks, routes and waypoints), KML (LineString, gx:Track, placemarks) or GeoJSON file. It picks the most detailed standard scale that fits your route on one page, chooses portrait or landscape, and draws:

- **Contour lines** computed with marching squares from an elevation model; the interval follows the scale and terrain (for example 40 ft or 20 m at 1:24,000, wider in cliffs, closer in gentle terrain), with bold, labeled index contours;
- **Shaded relief** (hillshade) as a light background, tinted green for woods and blue for water;
- **Your route** in magenta with a white casing, start and finish markers, waypoints with names, and mile or km markers (merged on out-and-back routes, like "1, 6");
- **OpenStreetMap features**: trails, tracks and roads, streams and lakes, park and wilderness boundaries, summits with elevations, passes and place names;
- **Margin furniture**: title and route stats, scale ratio and scale bars in miles and kilometers, north arrow with grid convergence, contour interval, UTM zone and datum, map corner coordinates, data sources and dates, a magnetic declination note that sends you to NOAA (no made-up numbers), and "Not for navigation without a compass and current map".

## How to print a GPX file (and keep the scale true)

1. Run the skill on your GPX to get a PDF.
2. Print it **at 100% / Actual size**. Turn off "Fit to page" and "Shrink to fit", or the 1:24,000 scale and the grid squares will be wrong.
3. Check with a ruler: at 1:24,000 one inch on the scale bar is 2,000 feet and a UTM grid square is 4.17 cm.

More tips (paper, waterproofing, low-ink printing, taping sheets together) are in [references/printing.md](skills/printable-topo-map/references/printing.md).

## Print a map from GPX for a long trail (multi-page)

When the route does not fit one page at the chosen scale, the map is split into overlapping sheets (12 mm overlap by default) placed along the route and numbered in route order, plus an **index page** showing where each sheet falls. Every sheet lists its neighbors. With `--scale auto`, you get one page at 1:62,500 or 1:100,000 if that fits, otherwise the most detailed scale that needs at most 8 sheets (`--max-pages`, up to 30). Bigger jobs stop with a message instead of downloading thousands of tiles; it names a `--max-pages` value or a smaller scale that works, or make one map per section. A sheet that reaches into the next UTM zone gets a bold note telling GPS users which zone to set.

## Printable hiking maps with a UTM grid for land navigation

The default grid is UTM (WGS84) with 1,000 m squares and USGS-style labels, ideal for reading grid references with a romer or a GPS set to UTM. Choose `--grid latlon` or `--grid both` for latitude/longitude lines. The UTM math is the Krueger series (millimeter accuracy) and is tested against published values. See [references/utm-and-grid-reading.md](skills/printable-topo-map/references/utm-and-grid-reading.md).

## Free printable USGS topo maps vs. this skill

The USGS publishes official US Topo and historical 7.5-minute quadrangle maps for free download (The National Map and topoView), and other countries' mapping agencies do the same. Use those when you need the official map. This skill is for a **custom map centered on your route, with your track printed on it**, at the scale and paper size you want, anywhere in the world between 80S and 84N. Its US elevation data includes USGS 3DEP; elsewhere it uses SRTM and other public datasets.

## Printable topo maps free: what it costs

Nothing. No account, no API key. Data comes from public open sources:

- Elevation: [Terrain Tiles on AWS](https://registry.opendata.aws/terrain-tiles/) (Terrarium PNG), cached on disk after the first download in `~/.cache/printable-topo-map` (`--help` shows the path; `--clear-cache` deletes it).
- Map features: [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, via [OpenFreeMap](https://openfreemap.org) vector tiles (decoded by a built-in protobuf reader).

## Command line

The skill's agent runs this for you, but it works on its own too (Python 3.9+, no packages to install):

```bash
python3 skills/printable-topo-map/scripts/topo_map.py route.gpx
python3 skills/printable-topo-map/scripts/topo_map.py route.gpx --scale 1:24000 --paper letter -o hike.pdf
python3 skills/printable-topo-map/scripts/topo_map.py --center 46.8529,-121.7604 --size-km 6 --units m --paper a4
python3 skills/printable-topo-map/scripts/topo_map.py route.kml --plan     # scale, paper, sheets; no downloads
```

| Script | What it does |
|---|---|
| `topo_map.py` | Builds the PDF: input parsing, scale and paper fitting, tiling, elevation download, contours, hillshade, OSM features, labels, grid and margin notes. `--help` lists all options. |
| `geo.py` | WGS84 latitude/longitude to UTM and back from the command line. |
| `pdfgen.py`, `terrain.py`, `contours.py`, `mvt.py`, `osm.py`, `layout.py`, `routes.py`, `render.py`, `net.py` | The pieces: a hand-written PDF writer, PNG decoder and DEM sampling, marching squares, Mapbox Vector Tile decoder, page layout, file readers. |

Exit codes: 0 map written, 1 bad input or a job too big, 2 elevation data could not be downloaded or stayed corrupt (offline or blocked; the message says what to do, and `--no-elevation` makes a map without contours).

Run the tests (no network needed; downloads are mocked):

```bash
python3 -m pytest -q          # or: python3 -m unittest discover -s tests
```

## FAQ

**What scale should I print a hiking map at?**
1:24,000 (US) or 1:25,000 (most other countries) for hiking detail: 1 inch is 2,000 feet, 4 cm is 1 km. Use 1:50,000 or 1:62,500 for long trips and 1:100,000 for an overview. See [references/scales-and-contours.md](skills/printable-topo-map/references/scales-and-contours.md).

**Can I print a topographic map of an area without a GPX?**
Yes: give a center point and a size, for example "a topo map centered on 44.27, -71.30, 5 km across".

**Does it print magnetic declination?**
No, on purpose. Declination changes every year and a wrong value is worse than none. The map prints the link to NOAA's calculator with the map center's coordinates so you can look up today's value.

**How accurate are the contours and trails?**
Contours come from a gridded elevation model (about 10 m in the US, 30 m or coarser in many other places) and can miss small cliffs or be off in steep or forested terrain. Trails come from OpenStreetMap and can be missing, closed or misplaced. The map says where its data came from and when it was retrieved.

**Does it work outside the US?**
Yes, anywhere from 80S to 84N. Outside the US it defaults to meters, kilometers and A4 paper.

**Can I use it on paper sizes other than Letter and A4?**
Not yet. Letter and A4 cover nearly all home and office printers.

## Safety

This map is a planning aid and a backup, not a substitute for an official map, a compass, navigation skills or current local information. It never says a route is safe. Map data can be wrong or out of date; check trail conditions, closures and the weather with the land agency before you go, and carry the Ten Essentials.

## License

[MIT](LICENSE). Map data (c) OpenStreetMap contributors (ODbL); elevation from Terrain Tiles on AWS (see [data sources](skills/printable-topo-map/references/data-sources.md) for attribution).

More free skills from Lorch Labs: [Backcountry trip planner (hiking time calculator)](https://github.com/LorchZachery/backcountry-trip-planner) · [GPX file fixer (merge GPX files, FIT and KML to GPX)](https://github.com/LorchZachery/gpx-file-fixer) · [App store age verification (Texas SB 2420, California AB 1043)](https://github.com/LorchZachery/app-store-age-verification) · [App business review (legal review and launch checklist)](https://github.com/LorchZachery/app-business-review) · [Android developer verification (package name and signing key)](https://github.com/LorchZachery/android-developer-verification)

<sub>Made by Lorch Labs LLC · [lorchlabs.com](https://lorchlabs.com) · [admin@lorchlabs.com](mailto:admin@lorchlabs.com)</sub>
