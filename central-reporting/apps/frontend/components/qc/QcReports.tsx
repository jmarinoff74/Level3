"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ChevronRight, FileBarChart2, LayoutGrid, List, Search } from "lucide-react";
import { listReports, REPORTS_DOMAIN, type ReportSummary } from "@/lib/reports-api";
import { QcFrame, QcState } from "./QcFrame";
import styles from "./QcReports.module.css";
import qc from "./QcWorkspace.module.css";

export const reportHref = (id: string) => `/qc/reports/view?id=${encodeURIComponent(id)}`;

const dateFormat = new Intl.DateTimeFormat("en-GB", { dateStyle: "medium", timeZone: "UTC" });

function reportMetadata(report: ReportSummary) {
  const owner = report.catalog?.owner;
  return [owner, `Updated ${dateFormat.format(new Date(report.updated_at))}`].filter(Boolean).join(" · ");
}

export function QcReports() {
  const [reports, setReports] = useState<ReportSummary[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [attempt, setAttempt] = useState(0);
  const [view, setView] = useState<"cards" | "table">("cards");
  const [sort, setSort] = useState<"updated" | "title">("updated");
  const [search, setSearch] = useState("");
  const [site, setSite] = useState("");
  const [reportFunction, setReportFunction] = useState("");
  useEffect(() => {
    let live = true;
    setError(null);
    listReports(REPORTS_DOMAIN).then((r) => { if (live) setReports(r); }, (e) => { if (live) setError(e); });
    return () => { live = false; };
  }, [attempt]);

  const sites = [...new Set(reports?.flatMap((report) => report.catalog?.site ? [report.catalog.site] : []))].sort();
  const functions = [...new Set(reports?.flatMap((report) => report.catalog?.functions ?? []))].sort();
  const query = search.trim().toLocaleLowerCase();
  const filtered = reports?.filter((report) =>
    (!site || report.catalog?.site === site) &&
    (!reportFunction || report.catalog?.functions?.includes(reportFunction)) &&
    (!query || [report.title, report.catalog?.owner].some((value) => value?.toLocaleLowerCase().includes(query))),
  ).sort((a, b) => sort === "title" ? a.title.localeCompare(b.title) : b.updated_at.localeCompare(a.updated_at));

  return <QcFrame>
    <header className={styles.catalogHeader}>
      <h1 className={qc.title}>My Reports</h1>
      <div className={styles.catalogActions}>
        <div className={styles.viewToggle} role="group" aria-label="Report layout">
          <button type="button" aria-pressed={view === "cards"} onClick={() => setView("cards")}><LayoutGrid size={15} /> Cards</button>
          <button type="button" aria-pressed={view === "table"} onClick={() => setView("table")}><List size={15} /> Table</button>
        </div>
        <label className={styles.sortControl}>Sort by
          <select value={sort} onChange={(event) => setSort(event.target.value === "title" ? "title" : "updated")}>
            <option value="updated">Recently updated</option>
            <option value="title">Name</option>
          </select>
        </label>
      </div>
    </header>
    <QcState error={error} loading={!reports && !error} message="My Reports could not be loaded." retry={() => setAttempt((n) => n + 1)} />
    {filtered && <section aria-label="Published reports">
      <div className={styles.catalogFilters}>
        <label className={styles.catalogSearch}>Search
          <span><Search size={16} /><input type="search" value={search} placeholder="Search reports" onChange={(event) => setSearch(event.target.value)} /></span>
        </label>
        {sites.length > 0 && <label>Site
          <select value={site} onChange={(event) => setSite(event.target.value)}>
            <option value="">All sites</option>
            {sites.map((item) => <option key={item}>{item}</option>)}
          </select>
        </label>}
        {functions.length > 0 && <label>Function
          <select value={reportFunction} onChange={(event) => setReportFunction(event.target.value)}>
            <option value="">All functions</option>
            {functions.map((item) => <option key={item}>{item}</option>)}
          </select>
        </label>}
        <button type="button" className={styles.clearCatalogFilters} disabled={!search && !site && !reportFunction} onClick={() => { setSearch(""); setSite(""); setReportFunction(""); }}>Clear all</button>
      </div>
      <p className={styles.catalogCount} role="status">{filtered.length} {filtered.length === 1 ? "report" : "reports"}</p>
      {filtered.length === 0 ? <p className={qc.empty}>{reports?.length ? "No reports match your filters." : "No published reports yet."}</p>
        : view === "cards" ? <div className={styles.reportList}>
          {filtered.map((report) => <Link key={report.id} href={reportHref(report.id)} className={styles.reportCard} aria-label={`Open ${report.title}`}>
            <div className={styles.catalogCardBody}>
              <div className={styles.catalogCardTop}>
                <span className={styles.catalogIcon}><FileBarChart2 size={19} /></span>
                <span className={styles.published}>Published</span>
              </div>
              <h2>{report.title}</h2>
              <p>{reportMetadata(report)}</p>
              {(report.catalog?.site || report.catalog?.functions?.length) && <div className={styles.catalogTags}>
                {report.catalog.functions?.[0] && <span>{report.catalog.functions[0]}</span>}
                {report.catalog.site && <span>{report.catalog.site}</span>}
              </div>}
            </div>
            <div className={styles.catalogCardFooter}><span>{report.pages.length} {report.pages.length === 1 ? "page" : "pages"}</span><span>Open <ChevronRight size={15} /></span></div>
          </Link>)}
        </div> : <div className={styles.catalogTableWrap}>
          <table className={styles.catalogTable}>
            <thead><tr><th scope="col">Report</th><th scope="col">Site</th><th scope="col">Function</th><th scope="col">Updated</th><th scope="col">Pages</th><th scope="col"><span className="sr-only">Open report</span></th></tr></thead>
            <tbody>{filtered.map((report) => <tr key={report.id}>
              <th scope="row">{report.title}{report.catalog?.owner && <small>{report.catalog.owner}</small>}</th>
              <td>{report.catalog?.site ?? "—"}</td>
              <td>{report.catalog?.functions?.[0] ?? "—"}</td>
              <td>{dateFormat.format(new Date(report.updated_at))}</td>
              <td>{report.pages.length}</td>
              <td><Link href={reportHref(report.id)} aria-label={`Open ${report.title}`}>Open <ChevronRight size={15} /></Link></td>
            </tr>)}</tbody>
          </table>
        </div>
      }
    </section>}
  </QcFrame>;
}
