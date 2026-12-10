CREATE ASSEMBLY - BA TOOLS

Location: BA_Tools(Precast) > Assembly > Create Assembly.
This is a separate combined button. The existing Create and Origin buttons remain available.

1. Choose the wall Comments groups in the familiar creation interface.
2. Click LOAD PANELS, select the panels, then click CREATE ASSEMBLY.
   The button shows the number selected. Searches preserve selections, including
   rows hidden by the current search. Clear all clears hidden selections too.
   Already assembled panels are marked and cannot be selected for creation.
   After changing the wall groups, click LOAD PANELS again before creating.
3. Each new assembly is named from the wall Comments and includes eligible related elements
   found by the existing creation logic. Elements already in another assembly are excluded.
4. The origin alignment runs automatically, without a second Origin interface.

The direction logic matches the existing Origin tool: prefer an erection-mark family,
fall back to a family/type containing mark, use its host-face normal (then facing/local
axes if needed), and rotate the assembly origin about global Z so its Y axis points
opposite to that direction. This preserves the existing reverse-direction convention.
The wall, erection mark and other assembly members are not physically rotated.

Walls already in an assembly are skipped. If no usable erection mark is included,
the assembly is still created with its current origin and that result is reported.
If naming or origin rotation fails for a panel, that panel's creation is rolled back.
Successful panels are grouped into one Revit Undo entry. No views or sheets are created.
