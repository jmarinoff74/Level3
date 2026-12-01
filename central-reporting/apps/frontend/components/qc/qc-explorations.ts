import { QC_DOMAIN } from "./qc-model";

const chart = (title: string, chartType: string, dataset: string, x: string, y: string, query: Record<string, unknown>, extra: Record<string, unknown> = {}) => ({
  kind: "dataChart", domain: QC_DOMAIN, title, chartType, x, y, query: { dataset, limit: 5000, ...query }, ...extra,
});
const note = (markdown: string) => ({ kind: "note", markdown });
const count = (column: string, label: string) => ({ column, agg: "count", label });
const sum = (column: string, label: string) => ({ column, agg: "sum", label });

export const QC_EXPLORATIONS = [
  {
    id: "network", title: "QC network performance", description: "A site-by-month heatmap, current workload mix and weighted network trend.", type: "Heatmap · Stacked · Line",
    sections: [
      note("Synthetic QC operations · Nov 2025–25 Oct 2026. October is a partial month. On-time testing counts only completed tests; network rates use combined counts, not an average of site percentages."),
      chart("On-time testing % by site and month", "heatmap", "quality_monthly", "Month", "Site", {
        dimensions: ["Month", "Site", "On Time %"], order: ["Month", "Site"],
      }, { value: "On Time %", colorScale: "higherBetter", colorMin: 0, colorMax: 100 }),
      chart("October test workload by status", "column", "lab_tests", "Site", "Tests", {
        dimensions: ["Site", "Status"], measures: [count("Test ID", "Tests")],
        filters: [{ column: "Month", op: "eq", value: "2026-10" }], order: ["Site", "Status"],
      }, { series: "Status", stacking: "normal" }),
      chart("Network on-time testing % · weighted by completed volume", "line", "network_monthly", "Month", "On Time %", {
        dimensions: ["Month", "On Time %"], order: ["Month"],
      }),
    ],
  },
  {
    id: "turnaround", title: "Lab turnaround and backlog", description: "Compare test-type turnaround, see Rieti’s workload and inspect overdue tests.", type: "Grouped line · Stacked · Table",
    sections: [
      note("Synthetic Rieti lab activity. Turnaround excludes open tests; targets differ by test type. Backlog uses current status by sample month, not historical month-end status."),
      chart("Rieti turnaround hours by test type", "line", "turnaround_monthly", "Month", "Average Turnaround Hours", {
        dimensions: ["Month", "Test Type", "Average Turnaround Hours"], filters: [{ column: "Site", op: "eq", value: "Rieti" }], order: ["Month", "Test Type"],
      }, { series: "Test Type" }),
      chart("Rieti test status by sample month", "column", "lab_tests", "Month", "Tests", {
        dimensions: ["Month", "Status"], measures: [count("Test ID", "Tests")],
        filters: [{ column: "Site", op: "eq", value: "Rieti" }], order: ["Month", "Status"],
      }, { series: "Status", stacking: "normal" }),
      { kind: "dataTable", domain: QC_DOMAIN, title: "Oldest overdue Rieti tests · top 30",
        query: { dataset: "lab_tests", dimensions: ["Test ID", "Lot Number", "Test Type", "Status", "Sample Date", "Age Hours", "Target Hours", "Instrument ID"],
          filters: [{ column: "Site", op: "eq", value: "Rieti" }, { column: "Overdue", op: "eq", value: true }], order: ["-Age Hours"], limit: 30 } },
    ],
  },
  {
    id: "environment", title: "Environmental monitoring", description: "Find recurring rooms and compare excursion patterns across sites.", type: "Heatmap · Stacked · Line",
    sections: [
      note("Synthetic active-air readings only. Counts are action-limit excursions; every site/room is present, including zero excursions. Limits are illustrative site limits, not regulatory standards. Recurrence does not establish a common cause."),
      chart("Active-air action excursions by site and room", "heatmap", "em_readings", "Room", "Site", {
        dimensions: ["Room", "Site"], measures: [sum("Excursions", "Excursions")],
        filters: [{ column: "Sample Type", op: "eq", value: "Active air" }], order: ["Site", "Room"],
      }, { value: "Excursions", colorScale: "lowerBetter", colorMin: 0 }),
      chart("Active-air readings by status", "bar", "em_readings", "Site", "Readings", {
        dimensions: ["Site", "Status"], measures: [count("Reading ID", "Readings")],
        filters: [{ column: "Sample Type", op: "eq", value: "Active air" }], order: ["Site", "Status"],
      }, { series: "Status", stacking: "normal" }),
      chart("Active-air action excursions over time", "line", "em_readings", "Month", "Excursions", {
        dimensions: ["Month", "Site"], measures: [sum("Excursions", "Excursions")],
        filters: [{ column: "Sample Type", op: "eq", value: "Active air" }], order: ["Month", "Site"],
      }, { series: "Site" }),
    ],
  },
  {
    id: "capa", title: "CAPA and repeat findings", description: "See action status by root-cause category and where effectiveness checks failed.", type: "Stacked bar · Bar · Table",
    sections: [
      note("Synthetic CAPA register. Failed effectiveness is a signal for review; these records do not prove the root cause of a current exception."),
      chart("CAPA status by root-cause category", "bar", "capa_actions", "Root Cause Category", "CAPAs", {
        dimensions: ["Root Cause Category", "Status"], measures: [count("CAPA ID", "CAPAs")], order: ["Root Cause Category", "Status"],
      }, { series: "Status", stacking: "normal" }),
      chart("Failed effectiveness checks by site", "bar", "capa_actions", "Site", "Failed checks", {
        dimensions: ["Site"], measures: [count("CAPA ID", "Failed checks")],
        filters: [{ column: "Effectiveness Outcome", op: "eq", value: "Fail" }], order: ["-Failed checks"],
      }),
      { kind: "dataTable", domain: QC_DOMAIN, title: "Overdue open actions",
        query: { dataset: "capa_actions", dimensions: ["CAPA ID", "Site", "Root Cause Category", "Status", "Days Overdue", "Owner"],
          filters: [{ column: "Days Overdue", op: "gt", value: 0 }], order: ["-Days Overdue"], limit: 30 } },
    ],
  },
  {
    id: "instruments", title: "Instrument capacity", description: "Compare downtime and planned capacity, then inspect certificate gaps.", type: "Stacked column · Bar · Table",
    sections: [
      note("Synthetic instrument/workstation hours. Planned = available + downtime. October is partial; compare ratios or completed months rather than raw October totals. A missing certificate is not evidence of instrument failure."),
      chart("October available instrument hours by department", "column", "instrument_monthly", "Site", "Hours", {
        dimensions: ["Site", "Department"], measures: [sum("Available Hours", "Hours")],
        filters: [{ column: "Month", op: "eq", value: "2026-10" }], order: ["Site", "Department"],
      }, { series: "Department", stacking: "normal" }),
      chart("October instrument downtime hours", "bar", "instrument_monthly", "Site", "Downtime Hours", {
        dimensions: ["Site"], measures: [sum("Downtime Hours", "Downtime Hours")],
        filters: [{ column: "Month", op: "eq", value: "2026-10" }], order: ["-Downtime Hours"],
      }),
      { kind: "dataTable", domain: QC_DOMAIN, title: "Certificate verification outstanding",
        query: { dataset: "instruments", dimensions: ["Instrument ID", "Site", "Department", "Calibration Due", "Certificate State", "Owner"],
          filters: [{ column: "Certificate State", op: "ne", value: "Verified" }], limit: 30 } },
    ],
  },
] as const;

export function qcExploration(id: string) {
  return QC_EXPLORATIONS.find(exploration => exploration.id === id);
}
