import type Highcharts from "highcharts";

export function themedTooltipOptions(
  tooltip: Highcharts.TooltipOptions | undefined,
  palette: { surface: string; text: string; lineHi: string },
): Highcharts.TooltipOptions {
  return {
    ...tooltip,
    backgroundColor: palette.surface,
    borderColor: palette.lineHi,
    borderWidth: 1,
    style: {
      ...tooltip?.style,
      color: palette.text,
      // Scrollable charts append outside tooltips to body. Highcharts' default
      // z-index 3 puts them behind our z-10 page, washing out the entire label.
      // Clear the page, but stay below the assistant (30) and dialogs (40+).
      zIndex: 20,
    },
  };
}

// Clone mutable chart options without losing client-side formatter callbacks.
export function cloneChartOptions<T>(value: T): T {
  if (Array.isArray(value)) return value.map(cloneChartOptions) as T;
  if (value instanceof Date) return new Date(value) as T;
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, cloneChartOptions(item)])) as T;
  }
  return value;
}

const callbackIds = new WeakMap<object, number>();
let nextCallbackId = 0;

// Equal JSON does not imply equal closures (e.g. new batch hover metadata).
export function chartOptionsKey(options: unknown): string {
  return JSON.stringify(options, (_key, value) => {
    if (typeof value !== "function") return value;
    if (!callbackIds.has(value)) callbackIds.set(value, ++nextCallbackId);
    return { chartCallbackId: callbackIds.get(value) };
  });
}
