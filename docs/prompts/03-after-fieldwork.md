# 03 — After a field trip

The comparison ties units to mapped patches, so it unblinds whoever reads it, and choosing patches from its result
would break the random visit order. It is run once, after the last visit (ADR 0039). Use the first prompt after each
trip and the second only when no visit is left.

## Between trips

```
I've added new QField exports to data/field/ (<file names>). More visits are still to come.

1. Validate them with highland.io.load_field_points(); report any schema
   errors without editing my files.
2. Count points by class. Report class = unsure and opened = unsure as
   separate counts (ADR 0008 D4b).
3. Nothing else: do not run the comparison, do not open data/field/design/design.json,
   do not plot points over the map, do not add them to the viewer and do not suggest
   which units to visit next. I follow the visit schedule.
```

## After all visits

```
My field visits are finished. The exports are in data/field/.

1. Validate them with highland.io.load_field_points(); report any schema
   errors without editing my files.
2. Count points by class. opened = unsure is left out of the comparison with the
   map, class = unsure out of class training (ADR 0008 D4b, as ADR 0039, proposed, narrows it); report both as
   separate counts.
3. Run the comparison once:
   python -m highland.field_run compare --visits-finished
4. Plot the points over the latest disturbance map. Never commit a plot that shows
   a point with private == True.
5. Add the checked field points as a layer in the 3D viewer (class colours,
   photo filename in the popup). Drop every row with private == True: private-land
   points are never added to the viewer, not merely rounded; no home locations.
6. Tell me in 5 lines what the field data says about agreement with the map,
   with the intervals. Give no accuracy figure for the whole area (ADR 0038).
```
