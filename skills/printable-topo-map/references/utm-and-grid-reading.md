# UTM grid and coordinates

## What the grid is

UTM (Universal Transverse Mercator) divides the world into 60 zones, each 6 degrees of longitude wide, numbered 1-60 eastward from 180 degrees W. Inside a zone, positions are measured in **meters**:

- **Easting** (mE): meters east of a false origin 500,000 m west of the zone's central meridian. Numbers are 6 digits, roughly 166,000 to 834,000 near the equator.
- **Northing** (mN): meters north of the equator (northern hemisphere). In the southern hemisphere the equator is 10,000,000 mN, so northings count down toward the south.

The map draws grid lines every 1,000 m (2,000 m at 1:100,000), so each square is 1 km on a side. Labels follow the USGS style: the full value is printed once (`4 39 000mE`) and the other lines show the large "principal digits" (`40`, `41`, ...), which are the kilometer numbers.

The script uses WGS84 and the exact Krueger series (Karney 2011), which is accurate to well under a millimeter inside a zone. It is tested against published values (GeographicLib's GeoConvert example, the Wikipedia CN Tower example, and the WGS84 meridian arc).

## Reading a grid reference

1. Find the vertical grid line to the **left** of the point: read its easting (e.g. 441 = 441,000 mE).
2. Estimate tenths across the square to the point (e.g. 6/10 = 600 m): easting 441,600.
3. Find the horizontal line **below** the point: northing (e.g. 4382 = 4,382,000 mN), and estimate tenths up (e.g. 3/10): northing 4,382,300.
4. Write it as zone, easting, northing: **13N 441600 4382300** (or the 6-figure reference `416 823` within the known 100 km square).

"Read right, then up." Many baseplate compasses have 1:24,000 or 1:25,000 romer scales to measure the tenths exactly.

To set a GPS to match the map: position format UTM/UPS, datum WGS84 (NAD83 is within about 1-2 m in North America, fine for this map). Older USGS quads use NAD27, which can differ by tens of meters to more than 100 m: do not mix them without converting.

`python3 scripts/geo.py LAT LON` prints the UTM coordinates of a point; `python3 scripts/geo.py --utm 13N 441600 4382300` converts back.

## Zone letters vs hemisphere

The map prints the zone with **N or S for the hemisphere** (e.g. 13N). Military (MGRS) notation uses a latitude-band letter instead (e.g. 13S for Colorado, where S is a band in the northern hemisphere). When a GPS shows a band letter, the zone number and the eastings and northings are the same.

## Grid north, true north, magnetic north

- **Grid north**: the direction of the vertical grid lines, the top of each page.
- **True north**: toward the geographic pole. It differs from grid north by the **grid convergence**, which is zero on the zone's central meridian and grows with distance from it (about 2-3 degrees at a zone edge at mid and high latitudes). The map prints the convergence at its center.
- **Magnetic north**: where a compass points. The difference from true north is the **magnetic declination**, which varies by place and changes every year (by a few tenths of a degree over a few years in many places). The map deliberately does **not** print a declination value: look it up for the map center at NOAA's calculator, https://www.ngdc.noaa.gov/geomag/calculators/magcalc.shtml, and set it on an adjustable compass.

When taking a bearing off this map with a compass whose declination is set, align the compass meridian lines with the **grid lines**; the error from using grid north instead of true north is the convergence printed on the map (usually under 1-2 degrees). For exact work, add or subtract it.

## Latitude/longitude option

`--grid latlon` (or `both`) draws latitude and longitude lines (every 1' at 1:24,000, 2.5' at 1:50,000 and 1:62,500, 5' at 1:100,000) as dashed blue lines with labels. On a UTM-oriented map these lines are slightly tilted and curved: that is correct. The map corners are printed in decimal degrees in the margin either way.
