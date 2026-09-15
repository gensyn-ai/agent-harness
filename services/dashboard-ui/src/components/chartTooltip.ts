/** Shared Recharts tooltip styles — theme-aware (fixes dark-on-dark black boxes). */

export const chartTooltipStyles = {
  contentStyle: {
    background: "var(--surface-elev)",
    border: "1px solid var(--border)",
    borderRadius: 0,
    color: "var(--text)",
    fontSize: 12,
    fontFamily: "var(--font-body)",
  },
  labelStyle: { color: "var(--text-muted)" },
  // Recharts defaults item text to near-black; force theme text in both modes.
  itemStyle: { color: "var(--text)" },
} as const;
