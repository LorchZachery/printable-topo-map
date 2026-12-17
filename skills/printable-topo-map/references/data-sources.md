# Data sources and their limits

The map prints its sources and the date the data was retrieved. Repeat the relevant limits to the user.

## Elevation: Terrain Tiles on AWS (Terrarium format)

- URL: `https://elevation-tiles-prod.s3.amazonaws.com/terrarium/{z}/{x}/{y}.png`, part of the AWS Open Data program, built by Mapzen/Tilezen ("joerd").
- Encoding: elevation in meters = R x 256 + G + B / 256 - 32768.
- Sources merged into the tiles include USGS 3DEP (formerly NED; about 10 m in the contiguous US, 3 m in places), SRTM (30-90 m, 60N to 56S), GMTED2010, ETOPO1 and several national datasets.
- Zoom used: 14 at 1:24,000-1:30,000 (about 7-10 m pixels), 13 up to 1:70,000, 12 up to 1:150,000, then coarser.
- Sea floor and bad data: the tiles include bathymetry (negative values under seas, sea lochs and tidal rivers). Those are set to sea level before contouring and shading, except in known land depressions below sea level (Death Valley, Salton Trough, Dead Sea and Jordan Valley, Caspian, Qattara, Turpan, Danakil, Lake Assal, Lake Eyre, Lake Enriquillo, Gran Bajo de San Julian), where land down to the depression's lowest point is kept. Void pits, blocks raised or sunk behind impossible cliffs, and straight lines where two source datasets meet (one runs along 5 degrees W in Scotland) are filled or smoothed from the surrounding terrain, and the script prints a note. Inside sea, lake and pond areas mapped in OpenStreetMap, the elevation is set to the median level of that water, which removes noise and artifacts over water (Svalbard's fjords carry blobs hundreds of meters high in the source). Tiles that do not match their neighbours at all (seen near 180 degrees in Fiji) cannot be repaired: that sheet is printed without contours, shaded relief or climb figures, and says so.
- Size limits: at most 300 elevation tiles per sheet and 1,500 per map; a larger job stops with exit 1 and advice (smaller scale, or split the route) before anything is downloaded.
- Limits: the tiles are a static snapshot assembled years ago; they do not show recent landslides, glacier retreat, mining or new roads. In areas covered only by SRTM or coarser data, contours are smoothed versions of the real terrain and small cliffs vanish. Forest canopy and buildings can bias radar-derived heights. Steep cliffs can show artifacts.
- No API key is needed. Tiles are cached (see "Cache" below). A tile that fails to decode is deleted and downloaded once more; if the new copy is also bad, the script exits 2 with a "corrupt data" message naming the cache file.

### Required attribution

Source: https://raw.githubusercontent.com/tilezen/joerd/master/docs/attribution.md (the "Required attribution" block, retrieved 2026-12-17). Each map sheet prints "Elevation: Terrain Tiles on AWS (Mapzen/Tilezen): " followed by the regional lines whose area overlaps the sheet (by a generous bounding box) and the two global lines (ETOPO1 and USGS), which always apply. Text of the block, verbatim:

```
* ArcticDEM terrain data DEM(s) were created from DigitalGlobe, Inc., imagery and
  funded under National Science Foundation awards 1043681, 1559691, and 1542736;
* Australia terrain data © Commonwealth of Australia (Geoscience Australia) 2017;
* Austria terrain data © offene Daten Österreichs – Digitales Geländemodell (DGM)
  Österreich;
* Canada terrain data contains information licensed under the Open Government
  Licence – Canada;
* Europe terrain data produced using Copernicus data and information funded by the
  European Union - EU-DEM layers;
* Global ETOPO1 terrain data U.S. National Oceanic and Atmospheric Administration
* Mexico terrain data source: INEGI, Continental relief, 2016;
* New Zealand terrain data Copyright 2011 Crown copyright (c) Land Information New
  Zealand and the New Zealand Government (All rights reserved);
* Norway terrain data © Kartverket;
* United Kingdom terrain data © Environment Agency copyright and/or database right
  2015. All rights reserved;
* United States 3DEP (formerly NED) and global GMTED2010 and SRTM terrain data
  courtesy of the U.S. Geological Survey.
```

Region boxes used (south, west, north, east): ArcticDEM north of 60N; Australia -44.5, 112, -9, 154.5; Austria 46.3, 9.5, 49.1, 17.2; Canada 41.6, -141.1, 84, -52.5; Europe 34, -32, 72, 45; Mexico 14.4, -118.5, 32.8, -86.6; New Zealand -47.5, 166, -34, 179 plus the Chatham Islands; Norway 57.9, 4.5, 71.3, 31.2; United Kingdom 49.8, -8.7, 60.9, 1.8. The boxes are generous on purpose: printing a notice that does not apply is harmless, missing one is not. The table is in `scripts/attribution.py`.

## Map features: OpenStreetMap via OpenFreeMap

- TileJSON: `https://tiles.openfreemap.org/planet`; vector tiles in the OpenMapTiles schema, zoom 0-14, rebuilt from OpenStreetMap regularly (the tile set's date is in its URL). Decoded by a built-in Mapbox Vector Tile (protobuf) reader.
- Used layers: `transportation` and `transportation_name` (roads, tracks, trails and their names), `waterway`, `water`, `water_name`, `landcover` (woods, ice), `park` (park, forest and wilderness boundaries), `mountain_peak` (summits, passes, elevations) and `place` (towns, villages, localities).
- Attribution printed on the map: "Map features (c) OpenStreetMap contributors (ODbL), vector tiles by OpenFreeMap (OpenMapTiles schema)". Keep it on any printed or shared copy.
- Limits: OpenStreetMap is volunteer-made. Trails can be missing, misplaced by tens of meters, closed, rerouted, seasonal or on private land; social trails may be mapped as official ones. Access rules, closures, fire restrictions and permits are not on the map: check the land agency.
- Downloaded per sheet (each sheet's own area), at most 900 tiles per job; on a job past that limit the sheets left without features are named in a note and in their margins.
- `--no-osm` skips this layer entirely. If the download fails, or a tile is malformed even after one fresh download (the bad file is deleted from the cache), the map is still made without these features and the script prints a note.
- Ferry, rail, transit and aerial lifts (`transportation` classes) are left off, together with their names.
- A lake or river area is cut into many tile pieces, each with its own name point; the same water name is printed at most once within max(3 km, 0.15 x scale) on the ground, about 15 cm of paper at 1:62,500.

## The route

Your GPX/KML/GeoJSON is drawn as given (no snapping to trails), with two exceptions that the script reports as notes: points at exactly 0,0 (a common GPS or app glitch) are dropped, and so is a single point more than 50 km from both of its neighbors. A track that still jumps more than 50 km between two consecutive points is refused (exit 1): it is probably several trips merged into one file, so split it. XML files that declare entities (`<!DOCTYPE` with `<!ENTITY`) are refused before parsing. Routes that cross 180 degrees longitude (Fiji, the Aleutians, Chukotka) are handled: longitudes are unwrapped around the map center, so only the tiles near the route are downloaded, and the elevation profile is sampled along the route on the map grid (not across the whole globe). The elevation source itself is defective near 180 degrees in parts of Fiji (see above).

## Cache

Downloaded tiles are kept in `~/.cache/printable-topo-map` (or `$XDG_CACHE_HOME/printable-topo-map`, `$PRINTABLE_TOPO_CACHE`, or `--cache-dir`), in the subfolders `terrarium/` and `openfreemap/`. A 1:24,000 sheet uses about 20-40 elevation tiles (60-120 KB each). The cache is never trimmed automatically: `topo_map.py --clear-cache` deletes those subfolders and prints how many files and MB were removed (other files in the folder are left alone); `--help` shows the location. Delete it after a big job on a small disk. Distances use great-circle distance along the points; elevation gain, loss and high point use the elevation model sampled every 20 m with a 3 m threshold, so they can differ from GPS or published numbers.

## What the map does not show

- Magnetic declination (look it up at NOAA: https://www.ngdc.noaa.gov/geomag/calculators/magcalc.shtml).
- Land ownership, closures, permits, hazards, avalanche terrain ratings, water reliability, current snow.
- Survey-grade detail: cliffs smaller than a grid cell, depressions, vegetation types other than woods and ice.

## Official alternatives

- USGS US Topo and historical 7.5-minute quads are free to download from the USGS (The National Map, topoView) and are the official US topographic maps. National mapping agencies elsewhere (Ordnance Survey, swisstopo, IGN, Kartverket, LINZ and others) publish official maps, many free online. Suggest them when the user needs an official map; this skill's value is a custom map centered on their route with the track printed on it.
