import { createSavedCanvas, deleteSavedCanvas, fetchSavedCanvases, renderSavedCanvas, updateSavedCanvas, type CanvasSection, type SavedCanvasDetail } from "@/lib/api";
import { qcSections, QC_DOMAIN } from "./qc-model";
import { qcExploration } from "./qc-explorations";

export type QcSpace = { id: string; title: string };
/** Name a fresh space from its first titled visualization, in the same save. */
export function qcSpaceUpdate(title: string, sections: CanvasSection[]) {
  const first = sections.find(s => s.kind !== "note" && typeof s.title === "string" && s.title.trim());
  const suggestion = typeof first?.title === "string" ? first.title.replace(/^QC · /, "").trim().slice(0, 195) : "";
  return { sections, ...(/^QC · (Untitled canvas|New exploration)$/.test(title) && suggestion ? { title: `QC · ${suggestion}` } : {}) };
}
export async function renameQcSpace(space: QcSpace, name: string) {
  const title = name.trim().replace(/^QC · /, "").trim();
  if (!space.title.startsWith("QC · ")) throw new Error("This Space belongs to another workspace.");
  if (!title || title.length > 195) throw new Error("Use a name between 1 and 195 characters.");
  return updateSavedCanvas(space.id, { title: `QC · ${title}` });
}
export async function deleteQcSpace(space: QcSpace) {
  if (!space.title.startsWith("QC · ")) throw new Error("This Space belongs to another workspace.");
  return deleteSavedCanvas(space.id);
}
export function isQcCanvas(sections: CanvasSection[], title = ""): boolean {
  const data = sections.filter(s => s.kind !== "note");
  return data.every(s => s.domain === QC_DOMAIN) && (data.length > 0 || title.startsWith("QC · "));
}

/** Restore explicitly requested limit lines on earlier QC starter canvases. */
export function upgradeQcSections(sections: CanvasSection[]): CanvasSection[] {
  return sections.map(section => {
    if (section.kind === "note" && !section.markdown && typeof section.text === "string") return { ...section, markdown: section.text };
    const query = section.query && typeof section.query === "object" ? section.query as Record<string, unknown> : {};
    const columns = Array.isArray(query.measures) ? query.measures.map(m => m && typeof m === "object" && "column" in m ? m.column : null) : [];
    if (section.domain === QC_DOMAIN && section.kind === "dataChart" && query.dataset === "observations" && section.y === "Actual" && !section.series && !section.values && ["Actual", "Lower Limit", "Upper Limit"].every(c => columns.includes(c))) {
      return { ...section, values: ["Actual", "Lower Limit", "Upper Limit"] };
    }
    return section;
  });
}

export async function openQcSpace(id: string, title: string): Promise<SavedCanvasDetail> {
  const name = `QC · ${title}`;
  const existing = (await fetchSavedCanvases()).find(s => s.title === name);
  if (existing) {
    const saved = await renderSavedCanvas(existing.id);
    if (isQcCanvas(saved.sections)) {
      const sections = upgradeQcSections(saved.sections);
      if (sections.some((s, i) => s !== saved.sections[i])) {
        await updateSavedCanvas(saved.id, { sections });
        return renderSavedCanvas(saved.id);
      }
      return saved;
    }
  }
  const exploration = qcExploration(id);
  const saved = await createSavedCanvas({ title: name, sections: exploration ? [...exploration.sections] : qcSections(id) });
  return saved;
}
