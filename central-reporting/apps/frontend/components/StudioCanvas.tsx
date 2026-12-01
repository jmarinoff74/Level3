"use client";

/**
 * Studio canvas — backend-driven SDUI surface.
 *
 * The agent ships a JSON widget tree via `update_canvas`; this
 * component just wraps WidgetRenderer with the canvas chrome (header,
 * scroll region) and the text-selection Ask-AI toolbar. There is no
 * chart, table, or markdown rendering logic in this file — that all
 * lives in the generic renderers (`GenericChart`, `GenericTable`,
 * `WidgetRenderer`).
 */

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import jsPDF from "jspdf";
import type Highcharts from "highcharts";
import { BarChart3, ChevronDown, Download, FileText, Pin, SlidersHorizontal, Sparkles, Table2 } from "lucide-react";

import { listPinnableCanvasSections, pinCanvasSectionsToDashboard } from "@/lib/agent-tools";
import { chatPrefill, chatSend } from "@/lib/chat-bridge";
import { setCanvasVerbosity, type CanvasVerbosity, useStudio } from "@/lib/studio-state";
import { type WidgetNode } from "./WidgetRenderer";
import { WidgetRenderer } from "./WidgetRenderer";

type Props = Readonly<{ title: string | null; widget: WidgetNode | null }>;

type ExportKind = "pdf" | "md";

async function exportToPdf(title: string | null, widget: WidgetNode | null) {
  const pdf = new jsPDF({ orientation: "p", unit: "mm", format: "a4" });
  const generatedAt = new Date();
  const ctx: PdfContext = {
    pdf,
    x: 16,
    y: 18,
    pageW: pdf.internal.pageSize.getWidth(),
    pageH: pdf.internal.pageSize.getHeight(),
    margin: 16,
  };

  pdf.setFillColor(250, 246, 236);
  pdf.rect(0, 0, ctx.pageW, ctx.pageH, "F");
  addPdfTitle(ctx, title?.trim() || "Canvas", 18);
  addPdfText(ctx, `Generated from live metric data on ${generatedAt.toLocaleString()}`, { size: 9, color: [111, 101, 87] });
  addPdfGap(ctx, 4);

  if (widget) await renderPdfNode(ctx, widget);
  else addPdfText(ctx, "No canvas content.", { size: 11, color: [111, 101, 87] });

  addPdfFooters(pdf, generatedAt);
  pdf.setProperties({
    title: title?.trim() || "takOS Central Reporting Canvas",
    subject: "takOS Central Reporting live canvas export",
    creator: "takOS Central Reporting",
  });
  pdf.save(`${safeFileName(title ?? "canvas")}.pdf`);
}

type PdfContext = {
  pdf: jsPDF;
  x: number;
  y: number;
  pageW: number;
  pageH: number;
  margin: number;
};

type PdfTextOpts = {
  size?: number;
  color?: [number, number, number];
  style?: "normal" | "bold" | "italic";
};

function addPdfPage(ctx: PdfContext) {
  ctx.pdf.addPage();
  ctx.pdf.setFillColor(250, 246, 236);
  ctx.pdf.rect(0, 0, ctx.pageW, ctx.pageH, "F");
  ctx.y = ctx.margin;
}

function ensurePdfSpace(ctx: PdfContext, needed: number) {
  if (ctx.y + needed > ctx.pageH - ctx.margin) addPdfPage(ctx);
}

function addPdfGap(ctx: PdfContext, mm: number) {
  ctx.y += mm;
}

function addPdfTitle(ctx: PdfContext, text: string, size = 14) {
  ensurePdfSpace(ctx, 12);
  ctx.pdf.setFont("times", "bold");
  ctx.pdf.setFontSize(size);
  ctx.pdf.setTextColor(22, 19, 16);
  const lines = ctx.pdf.splitTextToSize(text, ctx.pageW - ctx.margin * 2);
  ctx.pdf.text(lines, ctx.margin, ctx.y);
  ctx.y += lines.length * (size * 0.36) + 4;
}

function addPdfText(ctx: PdfContext, text: string, opts: PdfTextOpts = {}) {
  const size = opts.size ?? 10.5;
  const color = opts.color ?? [58, 52, 43];
  ctx.pdf.setFont("helvetica", opts.style ?? "normal");
  ctx.pdf.setFontSize(size);
  ctx.pdf.setTextColor(color[0], color[1], color[2]);
  const clean = text.replace(/\s+/g, " ").trim();
  if (!clean) return;
  const lines = ctx.pdf.splitTextToSize(clean, ctx.pageW - ctx.margin * 2);
  ensurePdfSpace(ctx, lines.length * (size * 0.42) + 3);
  ctx.pdf.text(lines, ctx.margin, ctx.y);
  ctx.y += lines.length * (size * 0.42) + 3;
}

function addPdfDivider(ctx: PdfContext) {
  ensurePdfSpace(ctx, 8);
  ctx.pdf.setDrawColor(225, 218, 203);
  ctx.pdf.line(ctx.margin, ctx.y, ctx.pageW - ctx.margin, ctx.y);
  ctx.y += 6;
}

async function renderPdfNode(ctx: PdfContext, node: WidgetNode): Promise<void> {
  switch (node.type) {
    case "Card":
    case "Box":
    case "Row":
    case "Col":
      for (const child of node.children ?? []) await renderPdfNode(ctx, child);
      return;
    case "Title":
      addPdfTitle(ctx, node.value, 14);
      return;
    case "Text":
      addPdfText(ctx, node.value, { size: node.size === "xl" ? 16 : node.size === "lg" ? 12 : 10.5 });
      return;
    case "Markdown":
      renderMarkdownText(ctx, node.value);
      return;
    case "Badge":
      addPdfText(ctx, node.value, { size: 9, color: [13, 122, 96], style: "bold" });
      return;
    case "Divider":
      addPdfDivider(ctx);
      return;
    case "Chart":
      await renderPdfChart(ctx, node);
      return;
    case "Table":
      renderPdfTable(ctx, node.columns, node.rows);
      return;
  }
}

function renderMarkdownText(ctx: PdfContext, markdown: string) {
  markdown.split(/\n+/).forEach((line) => {
    const trimmed = line.trim();
    if (!trimmed) {
      addPdfGap(ctx, 2);
      return;
    }
    if (trimmed.startsWith("#")) {
      addPdfTitle(ctx, trimmed.replace(/^#+\s*/, ""), 13);
    } else {
      addPdfText(ctx, trimmed.replace(/^[-*]\s+/, "• "), { size: 10.5 });
    }
  });
}

async function renderPdfChart(ctx: PdfContext, node: Extract<WidgetNode, { type: "Chart" }>) {
  const title = getChartText(node.options.title);
  if (title) addPdfTitle(ctx, title, 12);

  try {
    const image = await renderHighchartsImage(node.options);
    ensurePdfSpace(ctx, image.heightMm + 12);
    ctx.pdf.addImage(image.dataUrl, "PNG", ctx.margin, ctx.y, image.widthMm, image.heightMm);
    ctx.y += image.heightMm + 4;
    addPdfText(ctx, chartSummary(node.options), { size: 8.5, color: [111, 101, 87] });
    return;
  } catch (err) {
    console.warn("High-fidelity chart export failed; using vector fallback", err);
  }

  renderPdfChartFallback(ctx, node);
}

function renderPdfChartFallback(ctx: PdfContext, node: Extract<WidgetNode, { type: "Chart" }>) {
  const categories = getXAxisCategories(node.options);
  const numericSeries = getNumericSeries(node.options);

  if (numericSeries.length === 0) {
    addPdfText(ctx, "Chart included in canvas. Export Markdown + tables for chart metadata.", { size: 9.5, color: [111, 101, 87] });
    return;
  }

  ensurePdfSpace(ctx, 58);
  const chartX = ctx.margin;
  const chartY = ctx.y;
  const chartW = ctx.pageW - ctx.margin * 2;
  const chartH = 46;
  ctx.pdf.setDrawColor(225, 218, 203);
  ctx.pdf.rect(chartX, chartY, chartW, chartH);

  const all = numericSeries.flatMap((s) => s.data);
  const min = Math.min(...all);
  const max = Math.max(...all);
  const span = max - min || 1;
  const colors: [number, number, number][] = [[13, 122, 96], [111, 101, 87], [185, 52, 31], [85, 53, 144]];
  numericSeries.slice(0, 4).forEach((s, seriesIndex) => {
    ctx.pdf.setDrawColor(...colors[seriesIndex % colors.length]);
    const points = s.data.map((value, i) => {
      const px = chartX + 4 + (i / Math.max(1, s.data.length - 1)) * (chartW - 8);
      const py = chartY + 4 + (1 - (value - min) / span) * (chartH - 8);
      return { x: px, y: py };
    });
    points.slice(1).forEach((point, i) => {
      const prev = points[i];
      ctx.pdf.line(prev.x, prev.y, point.x, point.y);
    });
  });
  ctx.y += chartH + 5;
  addPdfText(ctx, numericSeries.map((s) => s.name).join(", "), { size: 8.5, color: [111, 101, 87] });
  if (categories.length) {
    addPdfText(ctx, `Range: ${categories[0]} to ${categories[categories.length - 1]}`, { size: 8.5, color: [111, 101, 87] });
  }
}

async function renderHighchartsImage(options: Highcharts.Options): Promise<{ dataUrl: string; widthMm: number; heightMm: number }> {
  const HighchartsModule = await import("highcharts");
  await Promise.all([
    import("highcharts/highcharts-more"),
    import("highcharts/modules/heatmap"),
    import("highcharts/modules/solid-gauge"),
  ]);

  const highcharts = HighchartsModule.default;
  const widthPx = 900;
  const heightPx = 430;
  const holder = document.createElement("div");
  holder.style.position = "fixed";
  holder.style.left = "-10000px";
  holder.style.top = "0";
  holder.style.width = `${widthPx}px`;
  holder.style.height = `${heightPx}px`;
  holder.style.background = "#faf6ec";
  holder.style.pointerEvents = "none";
  holder.style.opacity = "0";
  document.body.appendChild(holder);

  let chart: Highcharts.Chart | null = null;
  try {
    chart = highcharts.chart(holder, prepareChartForExport(options, widthPx, heightPx));
    await new Promise((resolve) => requestAnimationFrame(resolve));
    const svg = holder.querySelector("svg");
    if (!svg) throw new Error("Chart SVG was not rendered");
    const dataUrl = await svgToPngDataUrl(svg.outerHTML, widthPx, heightPx);
    return { dataUrl, widthMm: 178, heightMm: 85 };
  } finally {
    chart?.destroy();
    holder.remove();
  }
}

function prepareChartForExport(options: Highcharts.Options, width: number, height: number): Highcharts.Options {
  const next = sanitizeChartOptions(options);
  next.chart = {
    ...(next.chart ?? {}),
    width,
    height,
    backgroundColor: "#faf6ec",
    animation: false,
    styledMode: false,
  };
  next.credits = { ...(next.credits ?? {}), enabled: false };
  next.exporting = { ...(next.exporting ?? {}), enabled: false };
  next.title = normalizeTextOption(next.title, "#161310");
  next.subtitle = normalizeTextOption(next.subtitle, "#6f6557");
  next.legend = {
    ...(next.legend ?? {}),
    itemStyle: {
      ...((next.legend as Highcharts.LegendOptions | undefined)?.itemStyle ?? {}),
      color: "#6f6557",
      fontWeight: "normal",
    },
  };
  next.xAxis = normalizeAxis(next.xAxis);
  next.yAxis = normalizeAxis(next.yAxis);
  next.colorAxis = normalizeAxis(next.colorAxis);
  return next;
}

function sanitizeChartOptions(options: Highcharts.Options): Highcharts.Options {
  return JSON.parse(JSON.stringify(options), (_key, value) => {
    if (typeof value !== "string") return value;
    if (value.includes("var(") || value.includes("oklab") || value.includes("color-mix")) return undefined;
    return value;
  }) as Highcharts.Options;
}

function normalizeTextOption<T extends Highcharts.TitleOptions | Highcharts.SubtitleOptions | undefined>(
  option: T,
  color: string,
): T {
  return {
    ...(option ?? {}),
    style: { ...((option as { style?: Record<string, unknown> } | undefined)?.style ?? {}), color },
  } as T;
}

function normalizeAxis<T>(axis: T | T[] | undefined): T | T[] | undefined {
  if (!axis) return axis;
  if (Array.isArray(axis)) return axis.map((item) => normalizeAxisItem(item));
  return normalizeAxisItem(axis);
}

function normalizeAxisItem<T>(axis: T): T {
  if (!axis || typeof axis !== "object") return axis;
  const current = axis as Record<string, any>;
  return {
    ...current,
    gridLineColor: "#e1dacb",
    lineColor: "#d6cebe",
    tickColor: "#d6cebe",
    labels: {
      ...(current.labels ?? {}),
      style: { ...(current.labels?.style ?? {}), color: "#6f6557" },
    },
    title: {
      ...(current.title ?? {}),
      style: { ...(current.title?.style ?? {}), color: "#6f6557" },
    },
  } as T;
}

function svgToPngDataUrl(svg: string, width: number, height: number): Promise<string> {
  return new Promise((resolve, reject) => {
    const blob = new Blob([svg], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const image = new Image();
    image.onload = () => {
      try {
        const canvas = document.createElement("canvas");
        canvas.width = width * 2;
        canvas.height = height * 2;
        const ctx = canvas.getContext("2d");
        if (!ctx) throw new Error("Could not create export canvas");
        ctx.scale(2, 2);
        ctx.fillStyle = "#faf6ec";
        ctx.fillRect(0, 0, width, height);
        ctx.drawImage(image, 0, 0, width, height);
        resolve(canvas.toDataURL("image/png"));
      } catch (err) {
        reject(err);
      } finally {
        URL.revokeObjectURL(url);
      }
    };
    image.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("Could not rasterize chart SVG"));
    };
    image.src = url;
  });
}

function chartSummary(options: Highcharts.Options): string {
  const series = getSeriesNames(options);
  const categories = getXAxisCategories(options);
  const parts = [
    series.length ? `Series: ${series.join(", ")}` : null,
    categories.length ? `Range: ${categories[0]} to ${categories[categories.length - 1]}` : null,
  ].filter(Boolean);
  return parts.join(" · ") || "Rendered chart exported from live canvas.";
}

function getSeriesNames(options: Highcharts.Options): string[] {
  return Array.isArray(options.series)
    ? options.series
        .map((s) => "name" in s && typeof s.name === "string" && s.name.trim() ? s.name.trim() : null)
        .filter((name): name is string => !!name)
    : [];
}

function getNumericSeries(options: Highcharts.Options): { name: string; data: number[] }[] {
  const series = Array.isArray(options.series) ? options.series : [];
  return series
    .map((s) => {
      const name = "name" in s && typeof s.name === "string" ? s.name : "Series";
      const data = "data" in s && Array.isArray(s.data)
        ? s.data.map((point) => Array.isArray(point) ? Number(point[1]) : Number(point)).filter(Number.isFinite)
        : [];
      return { name, data };
    })
    .filter((s) => s.data.length > 0);
}

function getXAxisCategories(options: Highcharts.Options): string[] {
  return Array.isArray(options.xAxis)
    ? []
    : Array.isArray(options.xAxis?.categories)
      ? options.xAxis.categories.map(String)
      : [];
}

function addPdfFooters(pdf: jsPDF, generatedAt: Date) {
  const pages = pdf.getNumberOfPages();
  const pageW = pdf.internal.pageSize.getWidth();
  const pageH = pdf.internal.pageSize.getHeight();
  for (let i = 1; i <= pages; i += 1) {
    pdf.setPage(i);
    pdf.setFont("helvetica", "normal");
    pdf.setFontSize(7.5);
    pdf.setTextColor(111, 101, 87);
    pdf.text(`Generated from live metric data on ${generatedAt.toLocaleString()}`, 16, pageH - 8);
    pdf.text(`${i}/${pages}`, pageW - 16, pageH - 8, { align: "right" });
  }
}

function renderPdfTable(ctx: PdfContext, columns: { key: string; label?: string }[], rows: Record<string, unknown>[]) {
  if (!columns.length) return;
  const visibleCols = columns.slice(0, 6);
  const colW = (ctx.pageW - ctx.margin * 2) / visibleCols.length;
  const rowH = 7;
  const drawHeader = () => {
    ensurePdfSpace(ctx, rowH * 2);
    ctx.pdf.setFont("helvetica", "bold");
    ctx.pdf.setFontSize(7.5);
    ctx.pdf.setTextColor(74, 66, 56);
    visibleCols.forEach((col, i) => {
      ctx.pdf.text(cleanTableCell(col.label ?? col.key).slice(0, 18), ctx.margin + i * colW, ctx.y);
    });
    ctx.y += rowH;
    ctx.pdf.setDrawColor(225, 218, 203);
    ctx.pdf.line(ctx.margin, ctx.y - 3, ctx.pageW - ctx.margin, ctx.y - 3);
  };

  drawHeader();
  ctx.pdf.setFont("helvetica", "normal");
  rows.forEach((row) => {
    if (ctx.y + rowH > ctx.pageH - ctx.margin) {
      addPdfPage(ctx);
      drawHeader();
      ctx.pdf.setFont("helvetica", "normal");
    }
    visibleCols.forEach((col, i) => {
      ctx.pdf.text(cleanTableCell(row[col.key]).slice(0, 22), ctx.margin + i * colW, ctx.y);
    });
    ctx.y += rowH;
  });
  if (columns.length > visibleCols.length) {
    addPdfText(ctx, `Table includes ${visibleCols.length} of ${columns.length} columns in this PDF layout. Export Markdown + tables for all columns.`, { size: 8.5, color: [111, 101, 87] });
  }
  addPdfGap(ctx, 3);
}

function exportToMarkdown(title: string | null, widget: WidgetNode | null) {
  const markdown = widgetToMarkdown(widget, title);
  downloadText(`${safeFileName(title ?? "canvas")}.md`, markdown, "text/markdown;charset=utf-8");
}

function safeFileName(value: string) {
  const cleaned = value
    .trim()
    .replace(/[^\w\s.-]+/g, "")
    .replace(/\s+/g, "-")
    .replace(/-+/g, "-")
    .slice(0, 80);
  return cleaned || "canvas";
}

function downloadText(fileName: string, text: string, type: string) {
  const blob = new Blob([text], { type });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = fileName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function widgetToMarkdown(widget: WidgetNode | null, title: string | null): string {
  const lines = [`# ${title?.trim() || "Canvas"}`, ""];
  if (!widget) {
    lines.push("_No canvas content._");
  } else {
    lines.push(...nodeToMarkdown(widget, 2));
  }
  lines.push("", `_Exported ${new Date().toISOString()}_`, "");
  return lines.join("\n");
}

function nodeToMarkdown(node: WidgetNode, headingLevel: number): string[] {
  switch (node.type) {
    case "Card":
    case "Box":
    case "Row":
    case "Col":
      return (node.children ?? []).flatMap((child) => nodeToMarkdown(child, headingLevel));

    case "Title":
      return ["", `${"#".repeat(Math.min(headingLevel, 6))} ${node.value}`, ""];

    case "Text":
      return [node.value, ""];

    case "Markdown":
      return [node.value, ""];

    case "Badge":
      return [`**${node.value}**`, ""];

    case "Divider":
      return ["---", ""];

    case "Chart": {
      const chartTitle = getChartText(node.options.title);
      const subtitle = getChartText(node.options.subtitle);
      const series = getSeriesNames(node.options);
      const categories = getXAxisCategories(node.options);
      return [
        chartTitle ? `### ${chartTitle}` : "### Chart",
        subtitle ? subtitle : "",
        series.length ? `Series: ${series.join(", ")}` : "",
        categories.length ? `Range: ${categories[0]} to ${categories[categories.length - 1]}` : "",
        "_Chart visuals are not embedded in Markdown. Use PDF report for rendered charts._",
        "",
      ].filter((line) => line !== "");
    }

    case "Table":
      return tableToMarkdown(node.columns, node.rows);

    default:
      return [`\`\`\`json\n${JSON.stringify(node, null, 2)}\n\`\`\``, ""];
  }
}

function getChartText(value: unknown): string | null {
  if (!value || typeof value !== "object") return null;
  const text = (value as { text?: unknown }).text;
  return typeof text === "string" && text.trim() ? text.trim() : null;
}

function tableToMarkdown(columns: { key: string; label?: string }[], rows: Record<string, unknown>[]): string[] {
  if (!columns.length) return ["_Empty table._", ""];
  const headers = columns.map((col) => cleanTableCell(col.label ?? col.key));
  const body = rows.map((row) => columns.map((col) => cleanTableCell(row[col.key])));
  return [
    `| ${headers.join(" | ")} |`,
    `| ${headers.map(() => "---").join(" | ")} |`,
    ...body.map((cells) => `| ${cells.join(" | ")} |`),
    "",
  ];
}

function cleanTableCell(value: unknown): string {
  if (value === null || value === undefined || value === "") return "-";
  return String(value).replace(/\|/g, "\\|").replace(/\s+/g, " ").trim();
}

type Selection = {
  text: string;
  rect: DOMRect;
};

export function StudioCanvas({ title, widget }: Props) {
  const articleRef = useRef<HTMLDivElement | null>(null);
  const studio = useStudio();
  const [selection, setSelection] = useState<Selection | null>(null);
  const [exporting, setExporting] = useState<ExportKind | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  // Surface the Ask-AI toolbar only AFTER a selection has settled — on
  // mouseup / keyup — instead of on every selectionchange. The latter
  // fires continuously during a drag (including transient empty/collapsed
  // states), which causes the toolbar to flicker.
  useEffect(() => {
    const capture = () => {
      const sel = window.getSelection();
      const root = articleRef.current;
      if (!sel || sel.isCollapsed || !root) {
        setSelection(null);
        return;
      }
      const text = sel.toString();
      if (!text.trim()) {
        setSelection(null);
        return;
      }
      const range = sel.getRangeAt(0);
      const node = range.commonAncestorContainer;
      const within = node === root || (node.nodeType === Node.ELEMENT_NODE
        ? root.contains(node as Node)
        : root.contains(node.parentNode));
      if (!within) {
        setSelection(null);
        return;
      }
      setSelection({ text, rect: range.getBoundingClientRect() });
    };

    const deferredCapture = () => requestAnimationFrame(capture);

    const onMouseDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      const root = articleRef.current;
      if (!root || !target) return;
      const toolbar = (e.target as Element).closest?.(".selection-pop");
      if (toolbar) return;
      if (!root.contains(target)) setSelection(null);
    };

    document.addEventListener("mouseup", deferredCapture);
    document.addEventListener("keyup", deferredCapture);
    document.addEventListener("mousedown", onMouseDown);
    return () => {
      document.removeEventListener("mouseup", deferredCapture);
      document.removeEventListener("keyup", deferredCapture);
      document.removeEventListener("mousedown", onMouseDown);
    };
  }, []);

  const handlePdfExport = async () => {
    if (!widget) return;
    setExportError(null);
    setExporting("pdf");
    try {
      await exportToPdf(title, widget);
    } catch (err) {
      console.error("PDF export failed", err);
      setExportError("PDF report export failed. Try Markdown + tables.");
    } finally {
      setExporting(null);
    }
  };

  const handleMarkdownExport = () => {
    if (!widget) return;
    setExportError(null);
    setExporting("md");
    try {
      exportToMarkdown(title, widget);
    } catch (err) {
      console.error("Markdown export failed", err);
      setExportError("Markdown export failed.");
    } finally {
      setExporting(null);
    }
  };

  return (
    <div className="h-full w-full flex flex-col bg-[var(--ink-soft)] relative">
      <Header
        hasContent={!!widget}
        exporting={exporting}
        exportError={exportError}
        onExportPdf={handlePdfExport}
        onExportMarkdown={handleMarkdownExport}
      />
      <div className="flex-1 min-h-0 overflow-auto">
        <div
          ref={articleRef}
          className="max-w-[860px] mx-auto px-8 py-6 canvas-prose"
        >
          {widget ? (
            <WidgetRenderer node={widget} />
          ) : (
            <p className="text-[var(--muted-hi)] text-[13px]">
              The canvas is empty. Ask the agent to show or plot something.
            </p>
          )}
        </div>
      </div>

      {/* Portal so the toolbar escapes any ancestor with a transform (the
          dock wrapper uses animation-fill-mode: both which retains an
          identity transform that would capture position: fixed). */}
      {selection && typeof document !== "undefined" && createPortal(
        <SelectionToolbar
          selection={selection}
          title={title}
          onDismiss={() => setSelection(null)}
        />,
        document.body,
      )}
      <CanvasShortcutRail
        title={title}
        level={studio.verbosity}
        hasContent={!!widget}
      />
    </div>
  );
}

function Header({
  hasContent,
  exporting,
  exportError,
  onExportPdf,
  onExportMarkdown,
}: Readonly<{
  hasContent: boolean;
  exporting: "pdf" | "md" | null;
  exportError: string | null;
  onExportPdf: () => void;
  onExportMarkdown: () => void;
}>) {
  const disabled = !hasContent || exporting !== null;
  const [open, setOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!menuRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const runExport = (kind: ExportKind) => {
    setOpen(false);
    if (kind === "pdf") onExportPdf();
    else onExportMarkdown();
  };

  // Solid + raised for the same reason as ChatDock's canvasHeader: the
  // translucent /35 background let scrolling canvas cards bleed through
  // the toolbar.
  return (
    <div className="relative z-10 px-6 py-3 border-b border-[var(--line)] bg-[var(--surface)] shrink-0">
      <div className="flex items-center justify-end gap-3">
        <PinToDashboardMenu hasContent={hasContent} />
        <div ref={menuRef} className="relative flex items-center gap-1.5">
          {exportError && (
            <span className="max-w-[260px] truncate text-[11px] text-[var(--coral)]" title={exportError}>
              {exportError}
            </span>
          )}
          <button
            type="button"
            onClick={() => setOpen((value) => !value)}
            disabled={disabled}
            title="Export canvas"
            className="flex items-center gap-1.5 px-2.5 py-1 rounded border border-[var(--line-hi)] text-[10.5px] font-mono tracking-[0.16em] uppercase text-[var(--muted-hi)] hover:text-[var(--bone)] hover:border-[var(--mint)]/50 hover:bg-[var(--surface-hi)] disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
          >
            <Download size={11} />
            {exporting === "pdf" ? "Exporting..." : exporting === "md" ? "Preparing..." : "Export"}
            <ChevronDown size={11} className={`transition-transform ${open ? "rotate-180" : ""}`} />
          </button>
          {open && (
            <div className="absolute right-0 top-[calc(100%+8px)] z-40 w-[270px] overflow-hidden rounded-lg border border-[var(--line-hi)] bg-[var(--surface)]/98 backdrop-blur-md shadow-[0_18px_50px_-20px_rgba(0,0,0,0.55)]">
              <button
                type="button"
                onClick={() => runExport("pdf")}
                className="flex w-full items-start gap-2.5 px-3 py-3 text-left hover:bg-[var(--surface-hi)] transition-colors"
              >
                <Download size={15} className="mt-0.5 shrink-0 text-[var(--mint)]" />
                <span className="min-w-0">
                  <span className="block text-[12.5px] font-medium text-[var(--bone)]">Download PDF report</span>
                  <span className="mt-0.5 block text-[11px] leading-snug text-[var(--muted-hi)]">
                    Best for sharing. Includes rendered charts, tables, narrative, and export timestamp.
                  </span>
                </span>
              </button>
              <div className="h-px bg-[var(--line)]" />
              <button
                type="button"
                onClick={() => runExport("md")}
                className="flex w-full items-start gap-2.5 px-3 py-3 text-left hover:bg-[var(--surface-hi)] transition-colors"
              >
                <FileText size={15} className="mt-0.5 shrink-0 text-[var(--muted-hi)]" />
                <span className="min-w-0">
                  <span className="block text-[12.5px] font-medium text-[var(--bone)]">Export Markdown + tables</span>
                  <span className="mt-0.5 block text-[11px] leading-snug text-[var(--muted-hi)]">
                    Text-first export with table rows and chart metadata. Chart visuals stay in PDF.
                  </span>
                </span>
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

/** "Pin to dashboard" — the direct-UI counterpart of the agent's
 * promote_canvas_section_to_dashboard tool: a popover listing the open
 * canvas's sections, each pinnable one addable to the active dashboard as a
 * LIVE widget with one click (plus "Pin all"). Notes/narrative sections show
 * as not pinnable rather than silently vanishing. */
function PinToDashboardMenu({ hasContent }: Readonly<{ hasContent: boolean }>) {
  const [open, setOpen] = useState(false);
  const [sections, setSections] = useState<Array<{ index: number; kind: string; title: string; pinnable: boolean }> | null>(null);
  const [pinned, setPinned] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!menuRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const toggle = async () => {
    if (open) {
      setOpen(false);
      return;
    }
    setOpen(true);
    setNotice(null);
    setSections(null);
    setPinned(new Set());
    const data = await listPinnableCanvasSections();
    if (!data) {
      setSections([]);
      setNotice("No saved canvas is open yet — ask the agent to put something on the canvas first.");
      return;
    }
    setSections(data.sections);
  };

  const pin = async (which: number[] | "all") => {
    if (busy) return;
    setBusy(true);
    try {
      const res = await pinCanvasSectionsToDashboard(which);
      if (res.ok) {
        setNotice(`Added ${res.added} live widget${res.added === 1 ? "" : "s"} to “${res.dashboardTitle}”.`);
        setPinned((prev) => {
          const next = new Set(prev);
          const indices = which === "all"
            ? (sections ?? []).filter((s) => s.pinnable).map((s) => s.index)
            : which;
          indices.forEach((i) => next.add(i));
          return next;
        });
      } else {
        setNotice(res.error ?? "Nothing here converts to a dashboard widget.");
      }
    } finally {
      setBusy(false);
    }
  };

  const pinnableCount = (sections ?? []).filter((s) => s.pinnable).length;
  const sectionIcon = (kind: string) =>
    kind.toLowerCase().includes("table") || kind === "metrics" || kind === "entities"
      ? <Table2 size={13} className="shrink-0 text-[var(--muted-hi)]" />
      : <BarChart3 size={13} className="shrink-0 text-[var(--muted-hi)]" />;

  return (
    <div ref={menuRef} className="relative">
      <button
        type="button"
        onClick={toggle}
        disabled={!hasContent}
        title="Pin canvas charts/tables to the active dashboard as live widgets"
        className="flex items-center gap-1.5 px-2.5 py-1 rounded border border-[var(--line-hi)] text-[10.5px] font-mono tracking-[0.16em] uppercase text-[var(--muted-hi)] hover:text-[var(--bone)] hover:border-[var(--mint)]/50 hover:bg-[var(--surface-hi)] disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
      >
        <Pin size={11} />
        Pin to dashboard
      </button>
      {open && (
        <div className="absolute right-0 top-[calc(100%+8px)] z-40 w-[320px] overflow-hidden rounded-lg border border-[var(--line-hi)] bg-[var(--surface)]/98 backdrop-blur-md shadow-[0_18px_50px_-20px_rgba(0,0,0,0.55)]">
          <div className="flex items-center justify-between px-3 py-2 border-b border-[var(--line)]">
            <span className="font-mono text-[10px] tracking-[0.16em] uppercase text-[var(--muted)]">Canvas sections</span>
            {pinnableCount > 1 && (
              <button
                type="button"
                disabled={busy}
                onClick={() => pin("all")}
                className="font-mono text-[10px] tracking-[0.14em] uppercase text-[var(--mint)] hover:underline disabled:opacity-40"
              >
                Pin all ({pinnableCount})
              </button>
            )}
          </div>
          <div className="max-h-[300px] overflow-auto">
            {sections === null && <div className="px-3 py-3 text-[11.5px] text-[var(--muted-hi)]">Reading canvas…</div>}
            {sections?.map((section) => (
              <div key={section.index} className="flex items-center gap-2.5 px-3 py-2 border-b border-[var(--line)] last:border-b-0">
                {sectionIcon(section.kind)}
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[12px] text-[var(--bone)]">{section.title}</span>
                  <span className="block font-mono text-[9.5px] uppercase tracking-wider text-[var(--muted)]">{section.kind}</span>
                </span>
                {section.pinnable ? (
                  pinned.has(section.index) ? (
                    <span className="font-mono text-[10px] uppercase tracking-wider text-[var(--mint)]">Added ✓</span>
                  ) : (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => pin([section.index])}
                      className="rounded border border-[var(--line-hi)] px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider text-[var(--muted-hi)] hover:border-[var(--mint)]/50 hover:text-[var(--bone)] disabled:opacity-40 transition-colors"
                    >
                      Pin
                    </button>
                  )
                ) : (
                  <span className="font-mono text-[9.5px] uppercase tracking-wider text-[var(--muted)]" title="Narrative/note sections stay on the canvas">
                    canvas only
                  </span>
                )}
              </div>
            ))}
          </div>
          {notice && (
            <div className="px-3 py-2 text-[11px] leading-snug text-[var(--muted-hi)] border-t border-[var(--line)]">
              {notice}{" "}
              {notice.startsWith("Added") && (
                <Link href="/spaces" className="text-[var(--mint)] hover:underline">Open Spaces →</Link>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Canvas shortcut rail.
//
// This mirrors the shape of ChatGPT Canvas shortcuts without mutating the DOM
// directly. The durable source of truth is still saved section specs, so
// verbosity changes ask the agent to regenerate the current canvas with
// replaced narrative notes while preserving visual sections.
// ---------------------------------------------------------------------------

const VERBOSITY_OPTIONS: Record<CanvasVerbosity, {
  label: string;
  short: string;
  description: string;
  prompt: string;
}> = {
  brief: {
    label: "Brief",
    short: "B",
    description: "Tighter executive readout",
    prompt:
      "Reduce narrative to a concise executive readout. Keep charts, tables, selected metrics, filters, and scope intact. Replace existing narrative notes instead of adding duplicates.",
  },
  standard: {
    label: "Standard",
    short: "S",
    description: "Balanced reporting detail",
    prompt:
      "Use balanced reporting detail: headline, key metric/slice context, caveat, and next action. Keep charts, tables, selected metrics, filters, and scope intact. Replace existing narrative notes instead of adding duplicates.",
  },
  detailed: {
    label: "Detailed",
    short: "D",
    description: "More context and caveats",
    prompt:
      "Expand narrative detail with metric, OPU, site, brand, range, category, entity/slice context, interpretation, caveats, and recommended follow-up. Keep charts, tables, selected metrics, filters, and scope intact. Replace existing narrative notes instead of adding duplicates.",
  },
};

function CanvasShortcutRail({
  title,
  level,
  hasContent,
}: Readonly<{
  title: string | null;
  level: CanvasVerbosity;
  hasContent: boolean;
}>) {
  const [open, setOpen] = useState(false);

  const applyLevel = (nextLevel: CanvasVerbosity) => {
    setCanvasVerbosity(nextLevel);
    setOpen(false);
    if (!hasContent) return;

    const meta = VERBOSITY_OPTIONS[nextLevel];
    const subject = title?.trim() ? ` "${title.trim()}"` : "";
    const instruction = [
      `Set the current canvas${subject} to ${meta.label.toLowerCase()} verbosity.`,
      meta.prompt,
      'Use inspect_canvas first, then update_canvas with target="current" and replaceNotes=true so this edits the open canvas instead of creating a new one. Include the replacement narrative notes; the app will retain the saved visual/table sections.',
    ].join(" ");

    if (!chatSend(instruction)) chatPrefill(instruction);
  };

  const current = VERBOSITY_OPTIONS[level];

  return (
    <div className="absolute right-4 bottom-24 z-30 flex items-end gap-2">
      {open && (
        <div className="w-[230px] rounded-lg border border-[var(--line-hi)] bg-[var(--surface)]/95 backdrop-blur-md shadow-[0_18px_50px_-20px_rgba(0,0,0,0.55)] p-2">
          <div className="px-2 py-1.5">
            <div className="font-mono text-[10px] tracking-[0.22em] uppercase text-[var(--muted-hi)]">
              Verbosity
            </div>
            <div className="mt-0.5 text-[12px] text-[var(--bone-soft)]">
              Adjust reporting detail for this canvas.
            </div>
          </div>
          <div className="mt-1 grid gap-1">
            {(Object.keys(VERBOSITY_OPTIONS) as CanvasVerbosity[]).map((option) => {
              const meta = VERBOSITY_OPTIONS[option];
              const active = option === level;
              return (
                <button
                  key={option}
                  type="button"
                  onClick={() => applyLevel(option)}
                  className={`flex items-center gap-2 rounded-md px-2.5 py-2 text-left transition-colors ${
                    active
                      ? "bg-[var(--mint)]/12 text-[var(--bone)]"
                      : "text-[var(--muted-hi)] hover:bg-[var(--surface-hi)] hover:text-[var(--bone)]"
                  }`}
                >
                  <span className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full border font-mono text-[10px] ${
                    active ? "border-[var(--mint)] text-[var(--mint)]" : "border-[var(--line-hi)]"
                  }`}>
                    {meta.short}
                  </span>
                  <span className="min-w-0">
                    <span className="block text-[12.5px] font-medium">{meta.label}</span>
                    <span className="block truncate text-[11px] text-[var(--muted-hi)]">
                      {meta.description}
                    </span>
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      )}
      <div className="flex flex-col items-center rounded-full border border-[var(--line-hi)] bg-[var(--surface)]/92 backdrop-blur-md p-1 shadow-[0_18px_46px_-22px_rgba(0,0,0,0.55)]">
        <button
          type="button"
          onClick={() => setOpen((value) => !value)}
          disabled={!hasContent}
          title={`Canvas verbosity: ${current.label}`}
          className="flex h-10 w-10 items-center justify-center rounded-full text-[var(--muted-hi)] hover:bg-[var(--surface-hi)] hover:text-[var(--mint)] disabled:cursor-not-allowed disabled:opacity-35 transition-colors"
        >
          <span className="relative flex h-5 w-5 items-center justify-center">
            <SlidersHorizontal size={18} />
            <span className="absolute -right-1 -bottom-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-[var(--mint)] text-[9px] font-semibold text-[#15352d]">
              {current.short}
            </span>
          </span>
        </button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Selection toolbar — single Ask-AI action.
//
// We intentionally do NOT offer bold/italic here. Wrapping the selection
// would mutate the canvas, which would force a re-render and re-mount
// every embedded chart. The canvas is read-only by design — edits go
// through the agent (prefill the composer with the snippet).
// ---------------------------------------------------------------------------

function SelectionToolbar({
  selection,
  title,
  onDismiss,
}: Readonly<{
  selection: Selection;
  title: string | null;
  onDismiss: () => void;
}>) {
  const askAI = () => {
    const snippet = selection.text.trim().replace(/\s+/g, " ").slice(0, 360);
    const ctx = title ? ` (from canvas: ${title})` : " (from canvas)";
    chatPrefill(`Regarding "${snippet}"${ctx}: `);
    window.getSelection()?.removeAllRanges();
    onDismiss();
  };

  const TOOLBAR_W = 112;
  const TOOLBAR_H = 32;
  const left = Math.max(
    8,
    Math.min(
      window.innerWidth - TOOLBAR_W - 8,
      selection.rect.left + selection.rect.width / 2 - TOOLBAR_W / 2,
    ),
  );
  const top = Math.max(8, selection.rect.top - TOOLBAR_H - 10);

  return (
    <div
      className="fixed z-[60] flex items-center px-0.5 py-0.5 rounded-md border border-[var(--line-hi)] bg-[var(--surface)] backdrop-blur-md shadow-[0_12px_32px_-12px_rgba(0,0,0,0.6)] selection-pop"
      style={{ left, top, width: TOOLBAR_W, height: TOOLBAR_H }}
      onMouseDown={(e) => e.preventDefault() /* keep the browser selection alive */}
    >
      <button
        onClick={askAI}
        className="w-full h-full flex items-center justify-center gap-1.5 rounded text-[11px] tracking-[0.16em] uppercase font-mono text-[var(--mint)] hover:text-[var(--bone)] hover:bg-[var(--surface-hi)] transition-colors"
        title="Ask the AI about this selection"
      >
        <Sparkles size={12} />
        Ask AI
      </button>
      <style jsx>{`
        .selection-pop {
          animation: sel-pop 140ms cubic-bezier(0.16, 1, 0.3, 1);
        }
        @keyframes sel-pop {
          from { opacity: 0; transform: translateY(4px); }
          to   { opacity: 1; transform: translateY(0); }
        }
      `}</style>
    </div>
  );
}
