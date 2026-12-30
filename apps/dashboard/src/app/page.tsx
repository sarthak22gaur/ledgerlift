"use client";

import { useSearchParams } from "next/navigation";
import DataPage from "@/components/layout/data-page";
import KpiGrid from "@/components/dashboard/kpi-grid";
import CashflowChart from "@/components/charts/cashflow-chart";
import CategoryChart from "@/components/charts/category-chart";
import RecentTransactions from "@/components/dashboard/recent-transactions";
import TopMerchants from "@/components/dashboard/top-merchants";
import DateRangeSlider from "@/components/dashboard/date-range-slider";
import { Card, CardContent } from "@/components/ui/card";
import type { Overview } from "@/server/data/types";

export default function OverviewPage() {
  const searchParams = useSearchParams();

  return (
    <DataPage<Overview> title="Overview" path={`/api/overview?${searchParams}`}>
      {(data) => (
        <div className="space-y-6">
          <DateRangeSlider minDate={data.dateRange.minDate} maxDate={data.dateRange.maxDate} />
          <KpiGrid metrics={data.metrics} />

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
