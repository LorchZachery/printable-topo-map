# Scales and contour intervals

## What the scale means

A scale of 1:24,000 means 1 unit on paper is 24,000 of the same units on the ground: 1 inch = 2,000 feet, 1 cm = 240 m. A bigger second number is a *smaller* scale (less detail, more area).

| Scale | 1 inch on paper | 1 cm on paper | Letter page covers about* | Typical use |
|---|---|---|---|---|
| 1:24,000 | 2,000 ft (0.38 mi) | 240 m | 4.5 x 4.9 km (2.8 x 3.0 mi) | US hiking detail (USGS 7.5-minute quads) |
| 1:25,000 | 2,083 ft | 250 m | 4.7 x 5.1 km | Hiking detail outside the US (UK OS Explorer, many European maps) |
| 1:50,000 | 0.79 mi | 500 m | 9.3 x 10.2 km | Multi-day trips, overview with usable detail |
| 1:62,500 | about 1 mi | 625 m | 11.7 x 12.7 km | Historic USGS 15-minute quads; long day trips |
| 1:100,000 | 1.58 mi | 1 km | 18.6 x 20.3 km | Approaches, driving, regional overview |

*Map frame inside the margins, portrait; landscape is wider and a little shorter. Run `topo_map.py --plan` for the exact frame.

The script picks the most detailed standard scale that fits the route on one page, so a short hike gets 1:24,000 (or 1:25,000 in meters) and a long route gets 1:62,500 / 1:50,000 or 1:100,000. For a `--center` area it also considers 1:31,680 (2 inches = 1 mile, a US standard) and 1:40,000, so a 5 km square is not printed at 1:62,500 covering 12 km. Force a scale with `--scale`. Any 1:N between 1:1,000 and 1:1,000,000 is accepted, but standard scales are easier to measure with a map ruler or romer.

## Contour interval

The contour interval is the height difference between neighboring contour lines. Every 5th line (every 4th for 25 m intervals) is an **index contour**: drawn bolder and labeled with its elevation.

Starting points (the same choices national mapping agencies use):

| Scale | Feet | Meters |
|---|---|---|
| 1:24,000 / 1:25,000 | 40 ft (20 ft in gentle terrain) | 20 m (10 m in gentle terrain) |
| 1:50,000 | 80 ft | 20 m |
| 1:62,500 | 80 ft | 25 m |
| 1:100,000 | 200 ft | 50 m |

The script then adjusts to the terrain on the map:

- **Steep terrain**: if the steepest 5% of the ground would put lines closer than about 0.45 mm on paper, it steps up to the next interval (e.g. 40 to 80 ft) so cliffs do not turn into a solid brown band.
- **Gentle terrain**: if the map's total relief would show fewer than about 6 lines, it steps down (at most two steps, e.g. 40 to 10 ft).

Override with `--interval` in the map's units. The interval and index interval are printed in the margin.

## Reading contours (for explaining to users)

- Lines close together = steep; far apart = gentle.
- Contour "V"s point **uphill** in valleys and gullies (the stream runs down the middle) and **downhill** on ridges and spurs.
- Closed rings are summits or, with tick marks on a real survey map, depressions. This map does not mark depressions.
- A saddle (pass) sits between two closed rings of the same height on a ridge.
- Spot elevations of named summits come from OpenStreetMap and are printed in the map's units.

## Limits

Contours here are computed from a gridded elevation model (about 7-10 m cells at 1:24,000 in the US, coarser elsewhere), smoothed lightly. They will not show small cliffs, boulders, cornices or features smaller than a few grid cells, and they can be off by several meters to tens of meters in steep, forested or glaciated terrain. See `data-sources.md`.
