import { qcFont } from "@/components/qc/qc-font";

export default function QcLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <div className={qcFont.variable}>{children}</div>;
}
