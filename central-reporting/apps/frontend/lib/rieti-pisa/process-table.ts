/**
 * Process data sheet helpers for the Rieti/Pisa Data tab — ported from takOS
 * process-table.util.ts (formatting, search and paging), without the Angular table definitions.
 */

export type ProcessColumnKind = "text" | "number" | "timestamp";
export type ProcessColumn = { key: string; kind: ProcessColumnKind; unit: string | null };
export type ProcessCellValue = string | number | null;
export type ProcessRow = Readonly<Record<string, ProcessCellValue>>;

export const LOT_ID_KEY = "rec_id";
export const PAGE_SIZE = 25;
export const SEARCH_DEBOUNCE_MS = 250;
/** The site's time zone: timestamps arrive as ISO-8601 instants and are shown in local time. */
export const SITE_TIME_ZONE = "Europe/Rome";
const EMPTY_CELL = "—";

const timestampFormat = new Intl.DateTimeFormat("en-GB", {
  timeZone: SITE_TIME_ZONE,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

// Plain decimal digits without grouping, so values stay copy-pasteable.
const numberFormat = new Intl.NumberFormat("en-GB", { useGrouping: false, maximumFractionDigits: 6 });

/** `2026-02-12T09:06:00Z` becomes `12-02-2026 10:06` (Europe/Rome); anything unparsable is kept. */
export function formatTimestamp(value: string): string {
  const instant = new Date(value);
  if (Number.isNaN(instant.getTime())) return value;
  const parts = Object.fromEntries(
    timestampFormat.formatToParts(instant).map(({ type, value: part }) => [type, part]),
  ) as Record<string, string>;
  return `${parts.day}-${parts.month}-${parts.year} ${parts.hour}:${parts.minute}`;
}

export function formatCell(value: ProcessCellValue | undefined, kind: ProcessColumnKind = "text"): string {
  if (value === null || value === undefined || value === "") return EMPTY_CELL;
  if (kind === "timestamp" && typeof value === "string") return formatTimestamp(value);
  return typeof value === "number" ? numberFormat.format(value) : String(value);
}

export function columnHeader(column: ProcessColumn): string {
  if (column.key === LOT_ID_KEY) return "Lot";
  return column.unit ? `${column.key} (${column.unit})` : column.key;
}

/** One lowercase searchable text per row, built from what the user sees. */
export function buildSearchIndex(columns: readonly ProcessColumn[], rows: readonly ProcessRow[]): string[] {
  return rows.map((row) =>
    columns
      .map(({ key, kind }) => {
        const value = row[key];
        return value === null || value === undefined ? "" : formatCell(value, kind).toLowerCase();
      })
      .join("\n"),
  );
}

/** Case-insensitive match of every whitespace-separated term against any cell of the row. */
export function filterRows(rows: readonly ProcessRow[], searchIndex: readonly string[], query: string): ProcessRow[] {
  const terms = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (terms.length === 0) return [...rows];
  return rows.filter((_, index) => terms.every((term) => (searchIndex[index] ?? "").includes(term)));
}

export function pageCount(total: number, pageSize: number): number {
  return Math.max(1, Math.ceil(total / pageSize));
}

export function rangeLabel(pageIndex: number, total: number, pageSize = PAGE_SIZE): string {
  if (total === 0) return "0 lots";
  const start = pageIndex * pageSize;
  return `${start + 1}–${Math.min(start + pageSize, total)} of ${total} ${total === 1 ? "lot" : "lots"}`;
}
