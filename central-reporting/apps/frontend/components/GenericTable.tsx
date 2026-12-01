"use client";

/**
 * One-time table renderer.
 *
 * Backend ships `{type: "Table", columns, rows}`. Frontend just renders
 * an HTML table. Column-level formatting hints (mono, align) come from
 * the backend in the column spec.
 *
 * Plenty fast for the demo's 500-row ceiling. If we ever cross ~2000
 * rows we'll wrap the tbody in @tanstack/react-virtual — same wire
 * format, no agent prompt changes.
 */

export type ColumnSpec = Readonly<{
  key: string;
  label: string;
  align?: "left" | "right" | "center";
  mono?: boolean;
}>;

type Row = Record<string, unknown>;

type Props = Readonly<{
  columns: readonly ColumnSpec[];
  rows: readonly Row[];
}>;

function fmt(v: unknown): string {
  if (v == null) return "—";
  if (typeof v === "number") {
    return Number.isInteger(v) ? v.toLocaleString() : v.toLocaleString(undefined, { maximumFractionDigits: 2 });
  }
  return String(v);
}

export function GenericTable({ columns, rows }: Props) {
  return (
    <div className="my-4 overflow-x-auto rounded-md border border-[var(--line)] max-h-[520px] overflow-y-auto">
      <table className="w-full text-[13.5px] tabular">
        <thead className="sticky top-0 bg-[var(--surface)]/95 backdrop-blur-sm">
          <tr>
            {columns.map((c) => (
              <th
                key={c.key}
                className={`px-3 py-2 border-b border-[var(--line)] font-mono text-[10.5px] tracking-wider uppercase text-[var(--muted-hi)] text-${c.align ?? "left"}`}
              >
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="hover:bg-[var(--surface-hi)]/30">
              {columns.map((c) => {
                const cls = `px-3 py-1.5 border-t border-[var(--line)] text-[var(--bone-soft)] text-${c.align ?? "left"} ${c.mono ? "font-mono text-[12px] tracking-wider uppercase" : ""}`;
                return <td key={c.key} className={cls}>{fmt(r[c.key])}</td>;
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
