"use client";

import { useSearchParams } from "next/navigation";
import DataPage from "@/components/layout/data-page";
import CalendarClient from "./calendar-client";
import DrilldownChart from "@/components/calendar/drilldown-chart";
import DrilldownBreadcrumb from "@/components/calendar/drilldown-breadcrumb";
import CalendarHeatmap from "@/components/calendar/calendar-heatmap";
import YearHeatmap from "@/components/calendar/year-heatmap";
import DayTransactions from "./day-transactions";
import DayOfWeekPanel from "@/components/calendar/day-of-week-panel";
import SeasonPanel from "@/components/calendar/season-panel";
import type { CalendarData } from "@/server/data/types";

function NoMatches() {
  return (
    <div className="flex flex-col items-center justify-center rounded-lg border border-dashed p-12 text-center">
      <h2 className="text-lg font-semibold">Nothing to show for these filters</h2>
      <p className="mt-2 text-sm text-muted-foreground">Change or clear the filters to see your calendar.</p>
    </div>
  );
}

export default function CalendarPage() {
  const searchParams = useSearchParams();
  const metric = searchParams.get("metric") === "net" ? "net" : "expenses";
  // The API ignores the same invalid values.
  const valid = (key: string, pattern: RegExp) => {
    const value = searchParams.get(key);
    return value !== null && pattern.test(value) ? value : undefined;
  };
  const year = valid("year", /^\d{4}$/);
  const month = valid("month", /^(0[1-9]|1[0-2])$/);
  const day = valid("day", /^\d{4}-\d{2}-\d{2}$/);

  return (
    <DataPage<CalendarData> title="Spending" path={`/api/calendar?${searchParams}`}>
      {(data, options) => {
        const hasData = data.yearSeries.length > 0;
        return (
          <div className="space-y-6">
            <CalendarClient
              institutions={options.institutions}
              categories={options.categories}
              metric={metric}
            />

            {!hasData ? (
              <NoMatches />
            ) : (
              <div className="space-y-6">
                {year == null ? (
                  <DrilldownChart
                    mode="year"
                    data={data.yearSeries}
                    metric={metric}
                  />
                ) : month == null ? (
                  <div className="space-y-6">
                    <DrilldownBreadcrumb year={year} />
                    <YearHeatmap
                      data={data.yearHeatmap ?? []}
                      year={year}
                      metric={metric}
                    />
                    {day != null && data.dayTransactions != null && (
                      <DayTransactions
                        day={day}
                        transactions={data.dayTransactions.data}
                        total={data.dayTransactions.total}
                      />
                    )}
                    <DrilldownChart
                      mode="month"
                      data={data.monthSeries ?? []}
                      metric={metric}
                      year={year}
                    />
                  </div>
                ) : (
                  <div className="space-y-6">
                    <DrilldownBreadcrumb year={year} month={month} />
                    <CalendarHeatmap
                      data={data.dayHeatmap ?? []}
                      year={year}
                      month={month}
                      metric={metric}
                    />
                    {day != null && data.dayTransactions != null && (
                      <DayTransactions
                        day={day}
                        transactions={data.dayTransactions.data}
                        total={data.dayTransactions.total}
                      />
                    )}
                  </div>
                )}

                <DayOfWeekPanel data={data.dowSeries} metric={metric} />
                <SeasonPanel
                  seasonData={data.seasonSeries}
                  moyData={data.moySeries}
                  metric={metric}
                />
              </div>
            )}
          </div>
        );
      }}
    </DataPage>
  );
}
