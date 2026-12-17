# Printing tips

## Print at 100%

The most common printing mistake is letting the print dialog scale the page. Every printer driver and PDF viewer has a setting such as:

- "Actual size" or "100%" (Adobe Reader, Preview, Chrome, Edge, Firefox): **choose this**;
- "Fit to page", "Shrink oversized pages", "Fit to printable area", "Scale to fit": **turn these off**.

The page already has 0.4 in (10 mm) margins, so nothing is cut off on ordinary printers. After printing, check: measure the scale bar with a ruler. At 1:24,000, 1 inch on the bar = 2,000 ft; one UTM grid square = 1.64 in (4.17 cm). At 1:25,000 a grid square is exactly 4 cm.

Print on the paper size the map was made for (`--paper letter` or `--paper a4`). Printing an A4 map on Letter (or the reverse) at 100% clips a few millimeters; scaling it to fit breaks the scale.

## Color and ink

- Print in color: the track (magenta), water (blue), woods (green) and contours (brown) are distinguished by color.
- Low ink: `--no-hillshade` drops the shaded relief background; the contours still show the shape of the land.
- Black and white printers: the track still shows as a thick dark line with a white casing; woods and water become light gray.
- Laser prints resist water better than inkjet prints. If using inkjet, let the page dry fully.

## Paper and weatherproofing

- Ordinary 20-24 lb (75-90 gsm) paper is fine in a zip bag or map case.
- Waterproof laser or inkjet paper (sold for field notebooks and maps) survives rain without a bag; buy the kind that matches your printer type.
- Fold along the UTM grid lines so a full kilometer square is never split on a fold.

## Multi-page maps

Long routes are split into sheets placed along the route, with about 12 mm of overlap where consecutive sheets meet. Page 1 is an index showing each sheet's outline and number over the route, with the waypoints. Each sheet's margin lists the sheets that overlap it and in which direction (north, north-east, ...). To assemble a large map, trim one edge of each overlapping sheet along a grid line and tape the sheets edge to edge; the grid lines continue across sheets.

## Troubleshooting

| Problem | Fix |
|---|---|
| Scale bar measures wrong | The page was scaled. Reprint at 100% / Actual size. |
| Edges cut off | Paper size mismatch, or a printer with very wide margins. Use the matching `--paper`. |
| Track hard to see | Print in color; `--no-hillshade` makes the background lighter. |
| Too many contours to read | Use a larger interval (`--interval 80` in feet or `--interval 40` in meters) or a larger scale. |
| Map is blank where trails should be | OpenStreetMap download failed (the script prints a note) or the area has no mapped trails. |
| Non-Latin names show "?" | The PDF uses the built-in Helvetica font; only Latin-1 characters print. |
