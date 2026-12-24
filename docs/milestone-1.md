# Milestone 1: where canopy has been opened

**Draft: not yet checked in the field.**

[Live 3D viewer](https://sahanaka.github.io/canopy-tracker/). 3D is for viewing, never for measuring. The viewer opens at 1<!--n:viewer.exaggeration-->× vertical exaggeration. Every number on this page comes from the 2D analysis, not from a 3D view.

**Field observers: do not open the viewer before your visits.** The same goes for the decision records (ADRs) 0024, 0025, 0026, 0027, 0028, 0029, 0031, 0032, 0034 and 0035, the plans `docs/plans/M1.6.md`, `M1.7.md`, `M1.8.md`, `M1.9.md` and `M1.11.md`, and `data/field/design/design.json`. They show or describe what you are there to judge. What you need for the visits is in [`field/form.md`](field/form.md).

## What the map is

This project supports restoring pine and turpentine plantations in Sri Lanka's central highlands to native forest. This first milestone looks for places where canopy may have been removed, in about 100<!--n:aoi.km2--> km² of the Bandarawela–Haputale belt.

The map shows something narrower than that: **a severe fall in NBR, on ground green enough in 2000<!--n:ls.baseline_first--> to 2003<!--n:ls.baseline_last--> to be treated as forest (which can include tea and dense grass), in stands of any species.**

- **NBR** (normalised burn ratio) compares near-infrared with shortwave-infrared light in a satellite image. It is high over green, moist canopy and falls when canopy is cut or burnt.
- A **season-year** runs from December to November and is named after the year in which it ends.

**Nothing yet shows that any detection is pine or turpentine** ([ADR 0009](decisions/0009-aoi-selection.md)). Telling species apart is Milestone 2.

How it works, in short:

- Free Landsat images (30<!--n:grid.res_m--> m cells) give one middle (median) NBR value per cell for each season-year from 2000<!--n:ls.first_year--> to 2026<!--n:ls.last_year-->.
- Only cells green enough to count as forest in 2000<!--n:ls.baseline_first--> to 2003<!--n:ls.baseline_last--> are searched: 78,028<!--n:m16.mask_cells--> of 110,889<!--n:grid.cells--> cells, or 70.37<!--n:mask.share--> % of the area.
- Falls are searched in season-years 2005<!--n:drop.first_year--> to 2026<!--n:ls.last_year-->. A cell counts when its largest fall, after removing the typical shift of all searched cells between those two years, is at least 11.5<!--n:m16.k--> times the usual noise of that year pair. That is a fall of 0.31<!--n:m16.nbr_lo--> to 0.54<!--n:m16.nbr_hi--> in NBR in most years, and up to about 0.60<!--n:m16.nbr_boundary_hi--> in years when the mix of Landsat sensors changed.
- Touching cells with the same year are grouped. Groups smaller than 13<!--n:m17.min_cells--> cells (1.17<!--n:floor.ha--> ha) are not kept as patches.

## What works

"Works" means that the code runs and can be rerun. It does not mean that the map has been shown to be right.

- The whole chain runs on one computer from free public data, with no Google Earth Engine and no paid imagery. It uses 662<!--n:ls.scenes--> Landsat acquisitions.
- It detects 1,164<!--n:m16.cells--> cells, 104.76<!--n:m16.ha--> ha: **22<!--n:m17.kept--> kept patches (71.37<!--n:m17.kept_ha--> ha)** and 136<!--n:m17.dropped--> smaller groups that are not kept (33.39<!--n:m17.dropped_ha--> ha).
- We chose a target: an estimated false-discovery rate of 10<!--n:m16.fdr_target--> % at most. Given that choice, the threshold comes from the data. Random noise should make NBR rise about as often as fall, so large rises show how many large falls are likely to be noise. Computed on the 958<!--n:m16.n_drop--> detections outside the years when sensors changed, the **estimate** is about 9<!--n:fdr.percent--> %. It covers random noise only: a real fall from fire, tea pruning or building is not counted as false. It is not an accuracy, and it has not been checked on the ground.

![Clear Landsat observations per cell for each season-year](milestone-1/clear_observations.png)

*How much cloud-free data each season-year has. Bars: the middle cell. Dots: one cell in ten has this many or fewer.*

![Estimated false-discovery rate against the threshold](milestone-1/false_discovery.png)

*Why the threshold sits where it does. This is an estimate, not a measured error rate. Zero on the right means there are no large rises left to count, not that there are no false alarms. Years when sensors changed are left out. A higher threshold finds fewer openings.*

## Agreement with field points

Not available yet. No field visit has been made, so this page gives no accuracy figure. The sample is drawn (94<!--n:design.units--> units, ADR 0034) and the comparison is written and tested on synthetic points only ([ADR 0038](decisions/0038-field-verdicts-and-estimation.md)).

A unit is one mapped patch, one smaller group, or one cell where nothing was detected (a control). The visits follow a fixed random order and stop after the first 43<!--n:visit.units--> units ([ADR 0039](decisions/0039-milestone-write-up.md), proposed). A unit that cannot be reached counts as a missing answer and is not replaced. By proportion that should include about 10<!--n:visit.kept--> kept patches and 11<!--n:visit.ctl_lo--> or 12<!--n:visit.ctl_hi--> units in each of the two control groups. The comparison is run once, after the visits are finished.

The heading says "agreement" and not "accuracy" because of how the sample was built. Some groups are sampled far more heavily than others, patches are judged at one chosen spot, and controls and small groups are drawn only inside an access zone around mapped roads and paths.

What the results will say:

- the share of patches confirmed at their target cell;
- the share of non-detected forest found severely opened (inside the access zone).

Each share will come with its 95<!--n:stats.level--> % limits, and with the range it could take if the missing answers had gone either way. A partial opening counts as not confirmed in these shares, because the map only looks for severe falls. Partial openings are also listed separately. The terrain-shadow flag marks 0<!--n:shadow.flagged--> of the 94<!--n:design.units--> sampled targets in any of 27<!--n:shadow.years--> season-years. So results with and without it are the same for the whole sample. This says nothing about lighting.

What they cannot say: how accurate the map is over the whole area, or how much it missed. **This sample cannot show that little was missed.** Even if none of all 50<!--n:design.controls--> control cells turns out to be opened, the upper 95<!--n:stats.level--> % limit of opened, non-detected forest is about 916<!--n:design.upper_ha--> ha. That is 8.7<!--n:design.upper_ratio--> times all the mapped change (104.8<!--n:design.mapped_ha--> ha). After the first 43<!--n:visit.units--> units, if every visited control gives a usable answer, that limit is about 1,700<!--n:visit.upper_ha_lo--> to 1,800<!--n:visit.upper_ha_hi--> ha. Missing answers make it larger.

## Known failure modes

| What goes wrong | ADR |
|---|---|
| Species is unknown. The area is not confirmed to hold known pine or turpentine stands. | 0009 |
| Thinning and partial opening are not detected: the fall in NBR must reach 0.31<!--n:m16.nbr_lo--> to 0.54<!--n:m16.nbr_hi--> in most years, and up to about 0.60<!--n:m16.nbr_boundary_hi--> when sensors changed. | 0025 |
| Openings in 2004<!--n:drop.unsearched_year--> or earlier are not searched. Stands already sparse in 2000<!--n:ls.baseline_first--> to 2003<!--n:ls.baseline_last--> are missed. | 0021, 0023 |
| A year label means "the event was in that season-year or the one before". The first date a cell is seen low is not the date the work began. | 0024 |
| Fire, tea pruning, crop cycles and construction can look like an opening. What grows back may be native, planted, invasive or grass. | 0018, 0025, 0026, 0029 |
| Some detections may be short-lived changes, such as burning and regreening, not lasting canopy loss. | 0025, 0026 |
| Each year's value mixes seasons differently, because clouds decide which dates are usable. A seasonal change can look like a fall, or hide one. 2012<!--n:ls.slc_off_year--> rests only on Landsat 7 images with missing stripes. | 0021, 0022, 0024 |
| The forest mask keeps 52.81<!--n:mask.grass_kept--> % of the pixels that the WorldCover map shows as grass in both of its years, and some of these may be old grass. It leaves 23.82<!--n:mask.tree_unsearched--> % of the area (tree cover in the WorldCover map, but low greenness early on) unsearched. | 0023 |
| The false-discovery estimate rests on noise being symmetric. It is weaker for 2026<!--n:ls.last_year-->, which has no following year; 63<!--n:m16.no_mirror--> detected cells cannot be tested this way. | 0025 |
| The 13<!--n:m17.min_cells-->-cell minimum is weakly supported (2<!--n:floor.rises--> rises against 20<!--n:floor.drops--> falls). A year without patches is not a year without openings. | 0028 |
| 3<!--n:weak.n--> of the 22<!--n:m17.kept--> kept patches are weakly supported. 7<!--n:unconfirmed.n--> of the 22<!--n:m17.kept--> are mostly not confirmed when the same seasons are compared, a test that misfires for events in the middle of a year. | 0024, 0029, 0034 |
| The Landsat sensors are not adjusted to each other, and 2013<!--n:era.step_year--> shows a step. Thin cirrus cloud is masked on Landsat 8 and 9 only. | 0019, 0020, 0024 |
| Some cloud slips through the cloud masks. 153<!--n:ls.no_valid--> of the 662<!--n:ls.scenes--> acquisitions had no clear pixel, and in the thinnest season-years the middle cell has only 4<!--n:ls.min_median_obs--> clear observations. | 0011, 0012, 0013, 0019, 0021 |
| The terrain-shadow flag almost never fires, so "with and without" has no power. This does not show that lighting on slopes is harmless. | 0016, 0022, 0029 |
| Slope comes from a surface model that includes the canopy. Elevation layers may be off by up to about one cell. 16<!--n:m17.at_mask_edge--> of the 22<!--n:m17.kept--> kept patches touch the edge of the forest mask, so most areas are lower bounds. | 0015, 0016, 0029 |
| The viewer image is a middle value over five months. Neighbouring years have similar colours. | 0031, 0032 |
| The field check covers only the access zone around mapped roads and paths. Phone GPS under canopy is uncertain. Old openings may be unreadable on the ground. | 0034, 0035, 0036, 0038 |

The decision records are in [`docs/decisions/`](decisions/).

## How to rerun

1. Create the environment as the [README](../README.md) describes.
2. Run the notebooks `01` to `08` in [`notebooks/`](../notebooks/) in order. They need the network and write to `outputs/`. **Field observers: do not run notebooks `06` to `08` before your visits.** Notebook `08` stops if new OpenStreetMap data would change the sample.
3. Run `python -m highland.milestone check`. It recomputes only the numbers that come from files; the rest are checked against quoted sentences of the decision records. `python -m highland.milestone figures` redraws the two figures.

A new run may not match exactly. The public catalogues add and reprocess images ([ADR 0010](decisions/0010-availability-audit-definitions.md)), and OpenStreetMap changes (ADR 0035).

## Credits

- Landsat Collection 2 Level-2, U.S. Geological Survey: [10.5066/P9IAXOVV](https://doi.org/10.5066/P9IAXOVV), [10.5066/P9C7I13B](https://doi.org/10.5066/P9C7I13B), [10.5066/P9OGBGM6](https://doi.org/10.5066/P9OGBGM6).
- ESA WorldCover, [CC-BY-4.0](https://planetarycomputer.microsoft.com/api/stac/v1/collections/esa-worldcover).
- Terrain produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.
- The organisations in charge of the Copernicus programme by law or by delegation do not incur any liability for any use of the Copernicus WorldDEM-30.
- Contains modified Copernicus Sentinel data 2026.
- Roads and paths: map data from [OpenStreetMap](https://www.openstreetmap.org/copyright), Open Database License.
- All satellite data were read from the Microsoft Planetary Computer.
