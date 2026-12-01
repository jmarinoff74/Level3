/** Plotting starters shared by the QC Spaces landing page and chat. */
export const QC_SPACE_PROMPTS = [
  {
    label: "Plot on-time testing heatmap",
    prompt: "Create a heatmap of on-time testing percentage by site and month in Spaces. Use all available months and keep the months in chronological order.",
    icon: "lucide:activity",
  },
  {
    label: "Chart lab turnaround trends",
    prompt: "Plot Rieti’s average lab turnaround hours by month, with a separate line for each test type, in Spaces.",
    icon: "lucide:line-chart",
  },
  {
    label: "Compare test workload by site",
    prompt: "Create a stacked bar chart of October 2026 lab test counts by site, split by test status, in Spaces.",
    icon: "lucide:boxes",
  },
  {
    label: "Plot assay against specification",
    prompt: "Plot QC-001 assay observations over time with both specification limits, and add its supporting evidence table to Spaces.",
    icon: "lucide:line-chart",
  },
];
