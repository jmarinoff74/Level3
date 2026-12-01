type DateFilters = { dateStart?: string; dateEnd?: string; dateRangeInitialized?: boolean };

function isoDate(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

/** Local calendar dates, including this month; never shift dates via UTC. */
export function presetRange(months: number, now = new Date()): { start: string; end: string } {
  return { start: isoDate(new Date(now.getFullYear(), now.getMonth() - months + 1, 1)), end: isoDate(now) };
}

/** Local calendar dates from the Monday of the ISO week `weeks - 1` weeks before
 * now's week through today, so exactly `weeks` ISO weeks including the current one. */
export function weeksBackRange(weeks: number, now = new Date()): { start: string; end: string } {
  const mondayOffset = (now.getDay() + 6) % 7; // Mon=0 … Sun=6
  const monday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - mondayOffset - 7 * (weeks - 1));
  return { start: isoDate(monday), end: isoDate(now) };
}

export function defaultDashboardDates<T extends DateFilters>(filters: T, now = new Date()): T & DateFilters {
  if (filters.dateRangeInitialized || filters.dateStart || filters.dateEnd) return filters;
  const range = presetRange(12, now);
  return { ...filters, dateStart: range.start, dateEnd: range.end, dateRangeInitialized: true };
}
