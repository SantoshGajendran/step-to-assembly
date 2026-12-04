\# No-Hardcoding Rules (applies to all code and all features)



Nothing may depend on a specific model, part number, part name, prefix,

file name, sub-assembly name, quantity, axis or dimension. Every value

comes from the loaded STEP file or from an editable settings/library file.



\## Forbidden in source code

\- Part-number or name literals and prefixes used for logic, sorting,

&#x20; grouping, roles, step names, labels, icons or search.

\- Fixed axis assumptions (always +Y or always Z-up), fixed model sizes,

&#x20; part counts, step counts or sheet counts.

\- Fixed sub-assembly lists, BOM rows or "known" parts of any sample.

\- Magic numbers for thresholds, tolerances, distances, colours, page

&#x20; sizes or limits inside logic.



\## Required instead

\- Part identity, names, numbers, quantities, hierarchy, transforms,

&#x20; colours and units are read from the STEP file at import and stored in

&#x20; the component index. Search, preview, highlight, sequencing, labels,

&#x20; tables and PDFs read only from that index.

\- Roles, grouping and step names are derived from geometry and the

&#x20; contact graph (bounding boxes, volume, aspect ratio, elevation, contact

&#x20; degree), never from names.

\- Keyword lists live in an editable library file, are empty or generic by

&#x20; default, and are never required for the app to work.

\- All thresholds and tolerances live in one settings object with

&#x20; documented defaults, shown in the UI and saved per project.

\- UI text comes from translation keys.



\## Enforcement (must pass before any milestone is approved)

a) A no-hardcode check script scans source files (excluding /tests,

&#x20;  /samples, /library) for part-number-like literals such as

&#x20;  \[A-Z]{1,4}\\d{3,5}(-\\d+)?, sample file/model names, sample part names,

&#x20;  and axis indices outside the up-axis helper. It fails the build and

&#x20;  lists file and line.

b) Rename test: rename every part to random strings, re-import, and prove

&#x20;  sequencing, grouping, roles, search and highlight give the same

&#x20;  structure.

c) Axis test: rotate the assembly to Z-up and Y-up and prove equivalent

&#x20;  results.

d) Run the full pipeline on at least two other STEP files with no code or

&#x20;  config change.

e) Empty-library test: delete optional keyword libraries; the app still

&#x20;  works.

f) Test fixtures may contain part numbers only inside /tests, loaded

&#x20;  from files.



\## Reporting

After each milestone show the check output, the settings thresholds, and

the rename, axis and second-model test results. Any literal that must

stay is moved into a settings file and explained.

