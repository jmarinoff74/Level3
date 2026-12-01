"use client";

import { memo } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

const PROSE = [
  "text-[13.5px] leading-[1.6] text-[var(--bone-soft)] break-words",
  "[&>*:first-child]:mt-0 [&>*:last-child]:mb-0",
  "[&_p]:my-2 [&_ul]:my-2 [&_ol]:my-2",
  "[&_h1]:mt-3 [&_h1]:mb-1.5 [&_h1]:text-[15px] [&_h1]:font-semibold [&_h1]:text-[var(--bone)]",
  "[&_h2]:mt-3 [&_h2]:mb-1.5 [&_h2]:text-[14px] [&_h2]:font-semibold [&_h2]:text-[var(--bone)]",
  "[&_h3]:mt-2.5 [&_h3]:mb-1 [&_h3]:text-[13.5px] [&_h3]:font-semibold [&_h3]:text-[var(--bone)]",
  "[&_strong]:font-semibold [&_strong]:text-[var(--bone)]",
  "[&_ul]:list-disc [&_ul]:pl-5 [&_ol]:list-decimal [&_ol]:pl-5 [&_li]:my-0.5",
  "[&_code]:rounded [&_code]:bg-[var(--surface-hi)] [&_code]:px-1 [&_code]:py-0.5 [&_code]:font-mono [&_code]:text-[12px] [&_code]:text-[var(--mint)]",
  "[&_pre]:my-2 [&_pre]:overflow-x-auto [&_pre]:rounded-[var(--r-sm)] [&_pre]:border [&_pre]:border-[var(--line)] [&_pre]:bg-[var(--ink)] [&_pre]:p-3",
  "[&_pre_code]:bg-transparent [&_pre_code]:p-0 [&_pre_code]:text-[var(--bone-soft)]",
  "[&_a]:text-[var(--mint)] [&_a]:underline [&_a]:underline-offset-2",
  "[&_blockquote]:my-2 [&_blockquote]:border-l-2 [&_blockquote]:border-[var(--line-hi)] [&_blockquote]:pl-3 [&_blockquote]:text-[var(--muted-hi)]",
  "[&_hr]:my-3 [&_hr]:border-[var(--line)]",
  "[&_table]:w-full [&_table]:border-collapse [&_table]:text-[12px] [&_table]:tabular-nums",
  "[&_th]:border-b [&_th]:border-[var(--line-hi)] [&_th]:px-2 [&_th]:py-1.5 [&_th]:text-left [&_th]:font-mono [&_th]:text-[10px] [&_th]:uppercase [&_th]:tracking-[0.12em] [&_th]:text-[var(--muted-hi)]",
  "[&_td]:border-b [&_td]:border-[var(--line)] [&_td]:px-2 [&_td]:py-1.5 [&_td]:align-top",
].join(" ");

const COMPONENTS: Components = {
  // Wide tables scroll inside the message instead of widening the dock.
  table: ({ children }) => (
    <div className="my-2 overflow-x-auto rounded-[var(--r-sm)] border border-[var(--line)]">
      <table>{children}</table>
    </div>
  ),
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  ),
};

/** Agent Markdown in the app's type scale. Raw HTML is not rendered. */
export const ChatMarkdown = memo(function ChatMarkdown({ text, className = "" }: Readonly<{ text: string; className?: string }>) {
  return (
    <div className={`${PROSE} ${className}`}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={COMPONENTS}>
        {text}
      </ReactMarkdown>
    </div>
  );
});
