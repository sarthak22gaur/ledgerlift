"use client";

import { DollarSign, TrendingUp, TrendingDown, CircleHelp, ArrowRightLeft } from "lucide-react";
import type { OverviewMetrics } from "@/server/data/types";
import { formatCurrency } from "@/lib/currency";
import KpiCard from "@/components/dashboard/kpi-card";
import { usePeople } from "@/lib/people";
import { useView, viewAccounts } from "@/lib/view";

type KpiGridProps = {
  metrics: OverviewMetrics;
};

export default function KpiGrid({ metrics }: KpiGridProps) {
  const net = metrics.netCashflow;
  const people = usePeople();
  const view = useView();

  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
      <KpiCard
        title="Income"
        value={formatCurrency(metrics.totalIncome)}
        icon={TrendingUp}
      />
      <KpiCard
        title="Expenses"
        value={formatCurrency(metrics.totalExpenses)}
        icon={TrendingDown}
      />
      <KpiCard
        title="Left over"
        value={formatCurrency(net)}
        icon={DollarSign}
        subtitle={net >= 0 ? "Income minus expenses" : "You spent more than came in"}
      />
      {metrics.transferPairCount > 0 ? (
        <KpiCard
          title={`Between ${viewAccounts(people, view)}`}
          value={formatCurrency(metrics.transferAmount)}
          icon={ArrowRightLeft}
          subtitle="Not counted as income or expenses"
        />
      ) : (
        <KpiCard
          title="Uncategorized"
          value={formatCurrency(metrics.uncategorizedSpend)}
          icon={CircleHelp}
          subtitle={metrics.uncategorizedSpend > 0 ? "Spending without a category" : "Everything has a category"}
        />
      )}
    </div>
  );
}
