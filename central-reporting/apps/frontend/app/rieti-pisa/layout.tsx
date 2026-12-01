import { qcFont } from "@/components/qc/qc-font";

// Open Sans, as in takOS: the page runs under the takOS-style QC palette.
export default function RietiPisaLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <div className={qcFont.variable}>{children}</div>;
}
