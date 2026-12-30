import { formatMonth } from "./date";
import { shiftMonth } from "./monthly";

/** Describe months such as "2025-11" as ranges, with the newest first. */
export function monthRanges(months: string[]): string[] {
  const ranges: [string, string][] = [];
  for (const month of [...months].sort()) {
    const last = ranges.at(-1);
    if (last && shiftMonth(last[1], 1) === month) last[1] = month;
    else ranges.push([month, month]);
  }
  return ranges.reverse().map(([first, last]) => (
    first === last ? formatMonth(first) : `${formatMonth(first)} – ${formatMonth(last)}`
  ));
}
