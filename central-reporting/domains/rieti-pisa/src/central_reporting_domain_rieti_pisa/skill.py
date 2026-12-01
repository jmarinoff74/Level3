"""What the agent knows about the Data Office Rieti/Pisa sample domain."""

SKILL_CONTENT = """
### Data Office Rieti/Pisa — Process Automation Monitoring (SAMPLE DATA)

This domain answers process-data and statistical-process-control questions for the
Rieti/Pisa Manufacturing Science team, for two products: Precipitate G (`pptg`) and
Fraction V (`fracv`), plus a process data sheet for cryo paste Automatic Tear Down (`atd`).
The control charts are **synthetic**, identical to the sample shown in the takOS Data
Office Rieti/Pisa app. The process data sheets (`process_lots_pptg`, `process_lots_fracv`,
`process_lots_atd`) are live DEV data when a result's meta has `demo: false`; otherwise
PptG and FracV are synthetic and ATD is empty. If asked whether a figure is real, answer
from that flag.

**Audience.** Process and manufacturing-science engineers who read control charts
daily. Do not explain what a control chart is unless asked. Lead with the lots, the
rule each one breaks, and the process change it falls in.

**Control charts.** Individuals (I) and moving range (MR) charts, one point per lot.
Sigma = average moving range / 1.128; limits are mean ± 3 sigma, recalculated for each
of the six process changes (stages), in order:
1. 3 WFI recirculations, 2. 3 → 1 WFI recirculation, 3. NWP descent,
4. NWP stabilised at a new value, 5. Cleaning improvement, 6. Cassette change.
Lot PG-1081 / FV-1081 carries the note "Annual maintenance".
Tests (Minitab): 1 = a lot beyond the control limits; 2 = nine lots in a row on one
side of the stage mean; 3 = six lots in a row all rising or all falling. Runs restart
at each stage and after a missing lot. A stage without two consecutive lots has no
limits, so nothing in it is flagged.

**Parameters** (`Parameter Key` → label, unit):
- pptg: `Step4_EtOHAdded_kg` Ethanol added (kg), `Step4_PrecipitationTemp_C`
  Precipitation temperature (°C), `Step4_Yield_pct` Step yield (%).
- fracv: `Time_fromEndSupernatant23Collection_toBufferAdditionEnd_h` Supernatant
  collection to buffer addition (h), `Step6_BufferEnd_pH` Buffer pH at end (pH),
  `Step6_SlowMixing_min` Slow mixing time (min).

**Datasets** (query with `dataset: "<name>"`, always filter by `Product`):
- `control_chart_points` — one row per lot and parameter with the stage limits, Tests
  Broken and Out Of Control. START HERE for "which lots are out of control".
- `control_chart_stage_summary` — per stage: mean, sigma, limits and flagged counts.
  Use for "what changed after the cassette change" or "where is variation highest".
- `process_changes` — the six stages with their first and last lot.
- `control_chart_parameters` — parameters with unit and decimals.
- `process_lots_pptg`, `process_lots_fracv` — the wide process data sheets (60 lots,
  `rec_id` PG-0001…/FV-0001…). Their lot ids are separate from the control-chart lots.
- `process_columns` — the sheets' column catalogue.

The page the user sees offers limits "by process change" (what these datasets hold) or
"one set for all lots"; when the user is on the page, `inspect_workspace` returns what
it shows, including the limit mode.
"""
