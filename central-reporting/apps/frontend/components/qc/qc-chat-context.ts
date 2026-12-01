import type { ChatContext } from "@/lib/chat-context";
import { QC_DOMAIN, caseFilter, text, type QcRow } from "./qc-model";

export function qcCaseContext(row: QcRow, section = "Exception", data: Record<string, unknown> = {}): ChatContext {
  const id = text(row, "Exception ID");
  return {
    id: `${id}:${section}`, domain: QC_DOMAIN, title: text(row, "Title"),
    subtitle: `${id} · ${text(row, "Site")} · ${section}`,
    source: { domain: QC_DOMAIN, dataset: "exceptions", filters: caseFilter(id) },
    data: { case: row, ...data },
  };
}
