BA Tools - Clash Detective review workflow

Recommended precast coordination workflow
1. Choose the actual categories and linked files for Set A and Set B. Use
   Assemblies in Set A to test the full panel, or select individual categories.
   Members of the same assembly are grouped under their actual panel name.
2. Start with the needed linked models only. Turn off model ghost generation
   when a fast initial review is more useful than full model context.
3. Run the test. Set A element / panel grouping is the default. Pick a panel
   from the group list and review largest overlaps first. Search supports IDs,
   names, source labels, level, owner and comments. All search words must match.
4. Use Previous / Next, A/B visibility and the existing isolate control.
   Save camera stores the current orbit/pan/zoom for that clash. Auto restore
   restores it when that same element pair is selected again.
5. Enter an owner and action under Review owner / comment. Save review details,
   or move to another clash to save the edits automatically. The owner is a
   local note, not an assignment or notification sent to another person.
6. Reviewed means the issue was examined; it does not mean it is fixed.
   Reviewed + Next affects the focused clash and advances in the visible list.
   Select visible group selects ALL currently visible rows; the status buttons
   apply to the selected rows. Pick a specific panel first to limit that action.
7. Resolved is a manual decision. If the same pair still clashes on rerun, its
   old Resolved state is reopened to Active. Ignored and Reviewed decisions are
   retained. Missing results are NOT automatically considered resolved because
   a different scope, unloaded link, cancellation or limit can exclude them.
8. CSV exports the current filtered/grouped list, including panel, owner,
   comments, location and stable element-pair key. CSV has no image files or paths.
9. Click HTML's dropdown beside CSV to choose selected clashes, the current
   filtered list, or all test clashes, then click EXPORT HTML in the dropdown.
   These options are inline in the main interface; no extra options window opens.
   HTML offers selected clashes, the current filtered list, or all test clashes
   across all statuses. Include clash snapshots is optional and on by default.
   Each clash entry starts with its embedded image, then its review details.
   The images show only Set A (orange) and Set B (blue), regardless of viewer
   visibility toggles, with no ghost model or surrounding context.
   Images focus on the local clash area using the current section-box margin.
   The default camera is isometric; optionally use each saved camera direction.
   Camera framing is automatic. Exporting does not move the live preview camera.
   No PNG folder is created: images are embedded in the one HTML file.
   Export progress is shown in the summary; Cancel export stops the job.
   Reports are written to a temporary HTML file and published only on completion;
   cancellation leaves an existing report intact and removes the temporary file.
   If geometry is unavailable, that clash retains its details with a clear
   snapshot-unavailable message. Larger exports take longer and produce bigger files.

Review history
Status, owner, comment and saved camera are stored locally in the existing
%APPDATA%\ClashDetective\[project title].json file. Legacy status-only files
are read automatically. Writes use a temporary file and a backup (.bak).
The clash result list itself is not a frozen saved model snapshot: rerun the
test after reopening to rediscover element pairs and load their review notes.

Limits and next useful additions
This remains a solid-intersection hard-clash tool. Overlap volume sorts issues;
it is not a penetration-depth measurement or a clearance-distance test.
The most useful later additions are named saved test sets, validated clearance
rules, and BCF viewpoints/screenshots for coordination exchanges. They require
separate scope, geometry and interoperability validation.
For elements inside the same linked file, independent A/B visibility works in
the embedded preview; native Revit isolation operates on that link instance.
No wall, opening, family or other design element is modified by the review UI.

Workflow references
https://help.autodesk.com/cloudhelp/2026/ENU/Navisworks-Clash-Detective/files/GUID-FCC9E5E1-2717-48D2-8DBE-2055CF2DC61E.htm
https://help.autodesk.com/cloudhelp/2023/ENU/Navisworks-Clash-Detective/files/GUID-F0BC94C0-5AAE-4FD1-80F9-5B2376094F5A.htm
https://help.autodesk.com/cloudhelp/2026/ENU/Navisworks-Clash-Detective/files/GUID-A9899852-57FF-4A0C-99E6-169E9D01B1BA.htm
