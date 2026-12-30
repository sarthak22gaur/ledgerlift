import type { Coverage } from "@/lib/statements";
import { formatMonth } from "@/lib/date";
import { cn } from "@/lib/utils";

const MONTHS = [..."JFMAMJJASOND"];

/** Which months of an account have a statement, by year. */
export function MonthGrid({ coverage }: { coverage: Coverage }) {
  const covered = new Set(coverage.covered_months);
  const missing = new Set(coverage.missing_months);
  const years = [...new Set([...covered, ...missing].map((month) => month.slice(0, 4)))].sort().reverse();
  if (!years.length) return null;
  return (
    <div className="space-y-2 px-4 py-3">
      <table className="text-center text-xs">
        <caption className="sr-only">Months with a statement</caption>
        <thead>
          <tr className="text-muted-foreground">
            <th scope="col"><span className="sr-only">Year</span></th>
            {MONTHS.map((letter, index) => <th key={index} scope="col" className="w-5 font-normal sm:w-6"><abbr title={formatMonth(`2000-${String(index + 1).padStart(2, "0")}`).slice(0, 3)} className="no-underline">{letter}</abbr></th>)}
          </tr>
        </thead>
        <tbody>
          {years.map((year) => (
            <tr key={year}>
              <th scope="row" className="pr-2 font-normal tabular-nums text-muted-foreground">{year}</th>
              {MONTHS.map((_, index) => {
                const month = `${year}-${String(index + 1).padStart(2, "0")}`;
                const state = missing.has(month) ? "Missing" : covered.has(month) ? "Statement" : "";
                return (
                  <td key={month} className="p-0.5" title={state && `${formatMonth(month)}: ${state}`}>
                    <span className={cn(
                      "mx-auto block size-4 rounded-sm",
                      state === "Statement" && "bg-emerald-600 dark:bg-emerald-500",
                      state === "Missing" && "border-2 border-dashed border-amber-600 dark:border-amber-400",
                    )}>
                      <span className="sr-only">{state || "Not expected"}</span>
                    </span>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <p aria-hidden="true" className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
        <span className="flex items-center gap-1.5"><span className="size-3 rounded-sm bg-emerald-600 dark:bg-emerald-500" />Statement</span>
        {missing.size > 0 && <span className="flex items-center gap-1.5"><span className="size-3 rounded-sm border-2 border-dashed border-amber-600 dark:border-amber-400" />Missing</span>}
      </p>
    </div>
  );
}
