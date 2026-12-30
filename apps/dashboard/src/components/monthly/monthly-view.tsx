import { ArrowDownLeft, ArrowRight, ArrowUpRight, Layers3, Wallet } from "lucide-react";
import HouseholdLine from "@/components/dashboard/household-line";
import KpiCard from "@/components/dashboard/kpi-card";
import CategoryBadge from "@/components/ui/category-badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import ViewLink from "@/components/view-link";
import { useViewApi, type FilterOptions } from "@/lib/api";
import { formatCurrency } from "@/lib/currency";
import { accountName, formatInstitution } from "@/lib/display-names";
import { filtersToSearchParams } from "@/lib/filters";
import { monthlyTransactionUrl, monthlyUrl, monthRange, nonDateFilters } from "@/lib/monthly";
import { count } from "@/lib/statements";
import type { MonthlyCategory, MonthlyOverview } from "@/server/data/types";

export function monthLabel(month: string) {
  return new Intl.DateTimeFormat("en-US", { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(`${month}-15T12:00:00Z`));
}

function dateLabel(date: string) {
  return new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" }).format(new Date(`${date}T12:00:00Z`));
}

function signedCurrency(amount: number) {
  return `${amount > 0 ? "+" : ""}${formatCurrency(amount)}`;
}

function PriorChange({ category }: { category: MonthlyCategory }) {
  if (category.previousDifference === null) return <span className="text-xs text-muted-foreground">No data</span>;
  return (
    <div className="space-y-0.5">
      <div className="font-mono tabular-nums">{signedCurrency(category.previousDifference)}</div>
      <div className="text-xs text-muted-foreground">
        {category.isNew ? "New" : category.previousPercent === null ? "—" : `${category.previousPercent > 0 ? "+" : ""}${category.previousPercent.toFixed(1)}%`}
      </div>
    </div>
  );
}

export function MonthlyScope({ data }: { data: MonthlyOverview }) {
  const accounts = useViewApi<FilterOptions>("/api/filter-options").data?.accounts ?? [];
  const labels: Record<string, string> = { institutions: "Bank", accounts: "Account", categories: "Category", merchants: "Merchant", direction: "In or out", minAmount: "Minimum amount", maxAmount: "Maximum amount", search: "Search", uncategorizedOnly: "Only uncategorized", transferCandidatesOnly: "Only possible transfers", householdTransfersOnly: "Only household transfers" };
  const active = [...filtersToSearchParams(nonDateFilters(data.filters)).entries()];
  if (!active.length) return null;
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs" aria-label="Active monthly filters">
      <span className="font-medium text-muted-foreground">Showing only</span>
      {active.map(([key, value]) => <span key={key} className="max-w-full break-words rounded-md bg-muted px-2 py-1">{labels[key] ?? key}: {key === "accounts" ? value.split(",").map((id) => accountName(accounts, Number(id))).join(", ") : key === "institutions" ? value.split(",").map(formatInstitution).join(", ") : value === "debit" ? "Money out" : value === "credit" ? "Money in" : value}</span>)}
      <ViewLink href={monthlyUrl(data.month, {})} className="rounded-sm underline underline-offset-4 focus-visible:outline-2 focus-visible:outline-ring">Clear filters</ViewLink>
    </div>
  );
}

export default function MonthlyView({ data }: { data: MonthlyOverview }) {
  const { month, filters, categories } = data;
  const comparisonLabel = data.comparisonDay === null ? "Compared with the months before" : `Compared with the same days of the months before, up to day ${data.comparisonDay}`;
  const largest = categories.find((category) => category.amount > 0);
  const increases = categories.filter((category) => !category.isNew && (category.previousDifference ?? 0) > 0).sort((a, b) => b.previousDifference! - a.previousDifference!).slice(0, 3);
  const newCategories = categories.filter((category) => category.isNew).slice(0, 3);
  const hasPriorData = categories.some((category) => category.previousAmount !== null);
  const needsComparisonAmount = categories.some((category) => Math.abs(category.amount - category.comparisonAmount) > 0.005);
  const categoryLink = (category: string) => monthlyTransactionUrl(month, filters, { category });

  return (
    <div className="space-y-6">
      {data.transactionCount > 0 && <p className="text-sm text-muted-foreground">
        {count(data.transactionCount, "transaction")}
        {data.latestImportedDate && data.latestImportedDate < data.endDate && `. Your latest one is from ${dateLabel(data.latestImportedDate)}.`}
      </p>}
      <MonthlyScope data={data} />

      {data.transactionCount === 0 ? (
        <div className="rounded-xl border border-dashed px-6 py-14 text-center">
          <h2 className="text-lg font-semibold">No transactions in {monthLabel(month)}</h2>
          <p className="mt-2 text-sm text-muted-foreground">Choose another month or change the filters. A statement for this month may still be missing.</p>
        </div>
      ) : (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <KpiCard title="Spending" value={formatCurrency(data.categorySpending)} subtitle="Everything you paid for" icon={Layers3} />
            <KpiCard title="Income" value={formatCurrency(data.metrics.totalIncome)} subtitle="Without money paid back to you" icon={ArrowDownLeft} />
            <KpiCard title="Money out" value={formatCurrency(data.metrics.totalExpenses)} subtitle="After what others paid back" icon={ArrowUpRight} />
            <KpiCard title="Left over" value={formatCurrency(data.metrics.netCashflow)} subtitle="Income minus money out" icon={Wallet} />
          </div>
          <HouseholdLine metrics={data.metrics} filters={{ ...filters, ...monthRange(month) }} />

          <details className="rounded-lg border bg-muted/20 px-4 py-3 text-sm">
            <summary className="cursor-pointer font-medium focus-visible:outline-2 focus-visible:outline-ring">How these totals are calculated</summary>
            <div className="mt-3 max-w-4xl space-y-2 text-xs leading-relaxed text-muted-foreground">
              <p><strong>Spending</strong> adds up everything you paid. Refunds don&apos;t lower it; they count as income.</p>
              <p><strong>Money out</strong> is lower when someone paid you back. It also includes transfers and card payments whose other side isn&apos;t in LedgerLift.</p>
              <p>Transfers and card payments between the accounts you added are left out. A purchase without a category still counts.</p>
              <p>A purchase counts in the month of its own date, not that of the statement. The totals only know the statements you added.</p>
              <p>When you open a category, the list can also show transfers and card payments that are not in these totals.</p>
            </div>
          </details>

          <Card>
            <CardHeader>
              <CardTitle><h2>Spending by category</h2></CardTitle>
              <CardDescription>{comparisonLabel}.</CardDescription>
            </CardHeader>
            <CardContent>
              <Table className="min-w-[760px]" aria-label="Monthly category spending comparison">
                <TableHeader>
                  <TableRow>
                    <TableHead scope="col">Category</TableHead>
                    <TableHead scope="col" className="text-right">Amount</TableHead>
                    <TableHead scope="col" className="text-right">Share</TableHead>
                    <TableHead scope="col" className="text-right">Transactions</TableHead>
                    {needsComparisonAmount && <TableHead scope="col" className="text-right">Up to day {data.comparisonDay}</TableHead>}
                    <TableHead scope="col" className="text-right">Change from last month</TableHead>
                    <TableHead scope="col" className="text-right">Average of last 3 months</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {categories.length === 0 ? <TableRow><TableCell colSpan={needsComparisonAmount ? 7 : 6} className="py-10 text-center text-muted-foreground">No spending in this month.</TableCell></TableRow> : categories.map((category) => (
                    <TableRow key={category.category}>
                      <TableCell><ViewLink href={categoryLink(category.category)} className="inline-flex rounded-full outline-offset-4 hover:underline focus-visible:outline-2 focus-visible:outline-ring" aria-label={`View ${category.category} spending`}><CategoryBadge category={category.category} /></ViewLink></TableCell>
                      <TableCell className="text-right font-mono tabular-nums">{formatCurrency(category.amount)}</TableCell>
                      <TableCell><div className="flex items-center justify-end gap-2"><div className="hidden h-1.5 w-16 overflow-hidden rounded-full bg-muted md:block" aria-hidden="true"><div className="h-full rounded-full bg-primary" style={{ width: `${category.percentage}%` }} /></div><span className="w-12 text-right tabular-nums">{category.percentage.toFixed(1)}%</span></div></TableCell>
                      <TableCell className="text-right tabular-nums">{category.count.toLocaleString()}</TableCell>
                      {needsComparisonAmount && <TableCell className="text-right font-mono tabular-nums">{formatCurrency(category.comparisonAmount)}</TableCell>}
                      <TableCell className="text-right"><PriorChange category={category} /></TableCell>
                      <TableCell className="text-right">{category.threeMonthAverage === null ? <span className="text-xs text-muted-foreground">No data</span> : <span className="font-mono tabular-nums">{formatCurrency(category.threeMonthAverage)}</span>}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>

          <Card>
            <CardHeader><CardTitle><h2>What changed</h2></CardTitle><CardDescription>{comparisonLabel}.</CardDescription></CardHeader>
            <CardContent className="grid gap-6 md:grid-cols-3">
              <div className="space-y-2"><h3 className="text-xs font-medium uppercase tracking-wider text-muted-foreground">Most spent on</h3>{largest ? <><ViewLink href={categoryLink(largest.category)} className="font-medium hover:underline">{largest.category}</ViewLink><p className="text-2xl font-semibold tracking-tight">{formatCurrency(largest.amount)}</p><p className="text-xs text-muted-foreground">{largest.percentage.toFixed(1)}% of this month&apos;s spending</p></> : <p className="text-sm text-muted-foreground">No spending.</p>}</div>
              <div className="space-y-2"><h3 className="text-xs font-medium uppercase tracking-wider text-muted-foreground">Largest increases</h3>{increases.length ? <ul className="space-y-2">{increases.map((category) => <li key={category.category} className="flex items-start justify-between gap-3 text-sm"><ViewLink href={categoryLink(category.category)} className="hover:underline">{category.category}</ViewLink><span className="shrink-0 font-mono tabular-nums">{signedCurrency(category.previousDifference!)}</span></li>)}</ul> : <p className="text-sm text-muted-foreground">{hasPriorData ? "Nothing went up." : "There is no data for the month before."}</p>}</div>
              <div className="space-y-2"><h3 className="text-xs font-medium uppercase tracking-wider text-muted-foreground">New this month</h3>{newCategories.length ? <ul className="space-y-2">{newCategories.map((category) => <li key={category.category} className="flex items-start justify-between gap-3 text-sm"><ViewLink href={categoryLink(category.category)} className="hover:underline">{category.category}</ViewLink><span className="shrink-0 font-mono tabular-nums">{formatCurrency(category.comparisonAmount)}</span></li>)}</ul> : <p className="text-sm text-muted-foreground">{hasPriorData ? "Nothing new." : "There is no data for the month before."}</p>}</div>
            </CardContent>
          </Card>

          {data.merchants.length > 0 && <Card>
            <CardHeader><CardTitle><h2>Top merchants</h2></CardTitle></CardHeader>
            <CardContent><ul className="divide-y">{data.merchants.slice(0, 5).map((merchant) => <li key={merchant.merchant}><ViewLink href={monthlyTransactionUrl(month, filters, { merchant: merchant.merchant })} className="flex items-center justify-between gap-4 rounded-md py-3 text-sm outline-offset-2 hover:bg-muted/40 focus-visible:outline-2 focus-visible:outline-ring"><span className="min-w-0"><span className="block truncate font-medium">{merchant.merchant}</span><span className="text-xs text-muted-foreground">{count(merchant.count, "transaction")}</span></span><span className="flex shrink-0 items-center gap-3"><span className="font-mono tabular-nums">{formatCurrency(Math.abs(merchant.amount))}</span><ArrowRight className="size-4 text-muted-foreground" aria-hidden="true" /></span></ViewLink></li>)}</ul></CardContent>
          </Card>}
        </>
      )}
    </div>
  );
}
