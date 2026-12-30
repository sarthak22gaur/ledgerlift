import ViewLink from "@/components/view-link";
import { formatCurrency } from "@/lib/currency";
import { filtersToSearchParams } from "@/lib/filters";
import type { FilterParams, OverviewMetrics } from "@/server/data/types";

const link = "font-medium tabular-nums text-foreground underline underline-offset-4 focus-visible:outline-2 focus-visible:outline-ring";

/** What went between the accounts shown and others of the household. It is neither income nor spending. */
export default function HouseholdLine({ metrics, filters }: { metrics: OverviewMetrics; filters: FilterParams }) {
  const { householdReceived: received, householdSent: sent } = metrics;
  if (!received && !sent) return null;
  const amount = (value: number, direction: FilterParams["direction"]) => (
    <ViewLink href={`/transactions?${filtersToSearchParams({ ...filters, householdTransfersOnly: true, direction })}`} className={link}>
      {formatCurrency(value)}
    </ViewLink>
  );
  const dot = <span aria-hidden="true" className="hidden sm:inline">·</span>;
  return (
    <section aria-label="Within the household" className="flex flex-col gap-x-2 gap-y-1 rounded-lg border px-4 py-3 text-sm text-muted-foreground sm:flex-row sm:flex-wrap">
      <h2 className="font-semibold text-foreground">Within the household</h2>
      {dot}<p>Received {amount(received, "credit")}</p>
      {dot}<p>Sent {amount(sent, "debit")}</p>
      {dot}<p>Left over after that <span className="font-medium tabular-nums text-foreground">{formatCurrency(metrics.netAfterHousehold)}</span></p>
    </section>
  );
}
