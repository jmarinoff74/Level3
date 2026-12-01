import { Open_Sans } from "next/font/google";

/** Shared by the QC route and the persistent chat outside its route layout. */
export const qcFont = Open_Sans({ subsets: ["latin"], variable: "--font-qc", display: "swap" });
