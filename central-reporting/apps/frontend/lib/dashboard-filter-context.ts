import type { BridgeFilterContext } from "./bridge-api";
import type { Dashboard, Widget } from "./sandbox-store";

/** Stable request values only: changing returned options must not refetch. */
export function dashboardFilterContext(dashboard: Dashboard, widgets: readonly Widget[]): BridgeFilterContext {
  const context: BridgeFilterContext = {
    family: widgets.some((w) => "pack" in w && w.pack?.startsWith("ud_")) ? "ud" : "md",
    basis: dashboard.daysLateBasis ?? "orig",
    date_start: dashboard.filters.dateStart,
    date_end: dashboard.filters.dateEnd,
  };
  const fields = {
    cf_brand: "brand", cf_stage: "stage", cf_plant: "plant_nm",
    cf_plant_id: "plant_id", cf_batch: "batch", cf_status: "status",
  } as const;
  for (const [id, field] of Object.entries(fields)) {
    const value = dashboard.customFilters?.find((filter) => filter.id === id)?.value;
    if (value) context[field] = value;
  }
  return context;
}
