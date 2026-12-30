"use client";

import { useSearchParams } from "next/navigation";
import DataPage from "@/components/layout/data-page";
import MonthlyControls from "@/components/monthly/monthly-controls";
import MonthlyView, { monthLabel } from "@/components/monthly/monthly-view";
import { parseMonth } from "@/lib/monthly";
import type { MonthlyOverview } from "@/server/data/types";

export default function MonthlyPage() {
  const searchParams = useSearchParams();
  const requestedMonth = parseMonth(searchParams.get("month"));

  return (
    <DataPage<MonthlyOverview> title="Spending" path={`/api/monthly?${searchParams}`}>
      {(data, options) => (
        <div className="mx-auto max-w-7xl space-y-6">
          <div className="flex flex-col justify-between gap-5 xl:flex-row xl:items-end">
            <div><h2 className="text-3xl font-semibold tracking-tight">{monthLabel(data.month)}</h2><p className="mt-2 text-sm text-muted-foreground">Where spending went, and how it changed.</p></div>
            <MonthlyControls month={requestedMonth ?? data.month} filters={data.filters} institutions={options.institutions} accounts={options.accounts} />
          </div>
          <MonthlyView data={data} />
        </div>
      )}
    </DataPage>
  );
}
