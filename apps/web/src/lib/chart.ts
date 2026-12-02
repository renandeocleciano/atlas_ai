/** Shared Recharts styling, matched to the CSS palette. */
export const CHART = {
  grid: "#24364a",
  axis: "#2c4058",
  tick: { fill: "#8aa0b6", fontSize: 11 },
  tooltip: {
    background: "#1b2a3d",
    border: "1px solid #2c4058",
    borderRadius: 6,
    fontSize: 12,
    color: "#dce6f0",
  },
  series: ["#4fd1c5", "#6aa8f0", "#a78bfa", "#f2b544", "#f06a6a", "#5fd38d"],
} as const;
