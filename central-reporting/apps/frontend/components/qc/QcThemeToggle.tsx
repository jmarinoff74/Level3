"use client";

import { Moon } from "lucide-react";
import { useTheme } from "@/lib/theme-state";
import { qcAsset } from "./qc-model";
import styles from "./QcWorkspace.module.css";

/** Use the shared preference so charts, the rail and the chat change together. */
export function QcThemeToggle() {
  const [theme, setTheme] = useTheme();
  const next = theme === "dark" ? "light" : "dark";
  return <button type="button" className={styles.themeToggle} aria-label={`Switch to ${next} mode`} title={`Switch to ${next} mode`} onClick={() => setTheme(next)}>
    {theme === "dark"
      // Figma's native 24px theme icon, exported with the QC design assets.
      // eslint-disable-next-line @next/next/no-img-element
      ? <img src={qcAsset("sun.svg")} width={24} height={24} alt="" />
      : <Moon size={24} aria-hidden="true" />}
  </button>;
}
