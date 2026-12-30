"use client";

import { useSearchParams } from "next/navigation";
import { NeedsAttention, WhatsMissing } from "@/components/home/to-do";
import Welcome from "@/components/home/welcome";
import DataPage, { NothingYet } from "@/components/layout/data-page";
import HouseholdLine from "@/components/dashboard/household-line";
import KpiGrid from "@/components/dashboard/kpi-grid";
import SpendingByPerson from "@/components/dashboard/spending-by-person";
import CashflowChart from "@/components/charts/cashflow-chart";
import CategoryChart from "@/components/charts/category-chart";
import RecentTransactions from "@/components/dashboard/recent-transactions";
import TopMerchants from "@/components/dashboard/top-merchants";
import DateRangeSlider from "@/components/dashboard/date-range-slider";
import { AddFiles } from "@/components/statements/add-files";
import { ImportList } from "@/components/statements/import-list";
import { Card, CardContent } from "@/components/ui/card";
import { useIsSample } from "@/lib/api";
import { parseFilters } from "@/lib/filters";
import type { Overview } from "@/server/data/types";

export default function HomePage() {
  const searchParams = useSearchParams();
  const sample = useIsSample();

  return (
    <DataPage<Overview> title="Home" path={`/api/overview?${searchParams}`} worksWithoutTransactions>
      {(data, options) => options.isEmpty ? <Welcome /> : options.institutions.length === 0 ? <NothingYet /> : (
        <div className="space-y-6">
          {!sample && <><AddFiles compact /><ImportList /></>}
          <div className="grid gap-6 lg:grid-cols-2">
            <WhatsMissing />
            <NeedsAttention />
          </div>
          <DateRangeSlider minDate={data.dateRange.minDate} maxDate={data.dateRange.maxDate} />
          <KpiGrid metrics={data.metrics} />
          <HouseholdLine metrics={data.metrics} filters={parseFilters(searchParams)} />
          <SpendingByPerson spending={data.byPerson} />

          <div className="grid gap-6 lg:grid-cols-2">
            <CashflowChart data={data.cashflow} />
            <Card>
              <CardContent>
                <CategoryChart data={data.categories} />
              </CardContent>
            </Card>
          </div>

          <div className="grid gap-6 lg:grid-cols-2">
            <TopMerchants merchants={data.merchants} />
            <RecentTransactions transactions={data.recentResult.data} />
          </div>
        </div>
      )}
    </DataPage>
  );
}
