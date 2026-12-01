"use client";

import { useEffect, useRef, useState } from "react";

/**
 * Native color input that stays smooth while dragging the wheel: Chrome
 * fires onChange continuously during a drag, and committing every tick to
 * the sandbox store re-renders the whole dashboard (every Highcharts chart
 * included) dozens of times a second — the picker felt "super laggy". The
 * swatch tracks a local value instantly; the expensive commit fires on a
 * trailing debounce, so the dashboard recolors at most ~4x/second and
 * always ends on the final picked value.
 */
export function ColorInput({
  value,
  onCommit,
  className,
  title,
}: Readonly<{ value: string; onCommit: (v: string) => void; className?: string; title?: string }>) {
  const [local, setLocal] = useState(value);
  const timer = useRef<number | null>(null);

  // External resets (e.g. the Reset button) win over stale local state.
  useEffect(() => setLocal(value), [value]);
  useEffect(() => () => {
    if (timer.current) window.clearTimeout(timer.current);
  }, []);

  return (
    <input
      type="color"
      value={local}
      title={title}
      onChange={(e) => {
        const v = e.target.value;
        setLocal(v);
        if (timer.current) window.clearTimeout(timer.current);
        timer.current = window.setTimeout(() => onCommit(v), 250);
      }}
      className={className}
    />
  );
}
