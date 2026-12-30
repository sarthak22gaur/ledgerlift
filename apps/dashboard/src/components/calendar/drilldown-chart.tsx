"use client";

import ReactEChartsCore from "echarts-for-react/lib/core";
import * as echarts from "echarts/core";
import { BarChart } from "echarts/charts";
import {
  GridComponent,
  TooltipComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { useRouter, usePathname, useSearchParams } from "next/navigation";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card";
import { useChartColors } from "@/components/charts/use-chart-colors";
import ViewLink from "@/components/view-link";
import { formatCurrency, formatCompactCurrency } from "@/lib/currency";
import { formatMonth } from "@/lib/date";

echarts.use([BarChart, GridComponent, TooltipComponent, CanvasRenderer]);

type YearPoint = { year: string; value: number };
type MonthPoint = { month: string; value: number };

type DrilldownChartProps =
  | { mode: "year"; data: YearPoint[]; metric: "expenses" | "net" }
  | { mode: "month"; data: MonthPoint[]; metric: "expenses" | "net"; year: string };

type EChartsParam = { dataIndex: number; name: string; value: number };

const MONTH_LABELS = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];

function zeroFillMonths(data: MonthPoint[]): number[] {
  const byMonth: Record<string, number> = {};
  for (const d of data) byMonth[d.month] = d.value;
  return Array.from({ length: 12 }, (_, i) => {
    const key = String(i + 1).padStart(2, "0");
    return byMonth[key] ?? 0;
  });
}

export default function DrilldownChart(props: DrilldownChartProps) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const c = useChartColors();

  const isEmpty = props.data.length === 0;

  function buildHref(overrides: Record<string, string>, drop: string[] = []) {
    const params = new URLSearchParams(searchParams.toString());
    for (const key of drop) params.delete(key);
    for (const [k, v] of Object.entries(overrides)) params.set(k, v);
    return `${pathname}?${params.toString()}`;
  }

  const isNet = props.metric === "net";

  function barColor(value: number) {
    if (isNet) {
      return value >= 0
        ? new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: "#34d399" },
            { offset: 1, color: "#10b981" },
          ])
        : new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: "#f87171" },
            { offset: 1, color: "#ef4444" },
          ]);
    }
    return new echarts.graphic.LinearGradient(0, 0, 0, 1, [
      { offset: 0, color: "#f87171" },
      { offset: 1, color: "#ef4444" },
    ]);
  }

  let categories: string[];
  let values: number[];
  let title: string;

  if (props.mode === "year") {
    categories = props.data.map((d) => d.year);
    values = props.data.map((d) => d.value);
    title = props.metric === "net" ? "Net by Year" : "Expenses by Year";
  } else {
    categories = MONTH_LABELS;
    values = zeroFillMonths(props.data);
    title = props.metric === "net"
      ? `Net by Month — ${props.year}`
      : `Expenses by Month — ${props.year}`;
  }

  const option: echarts.EChartsCoreOption = {
    backgroundColor: "transparent",
    grid: { top: 24, right: 16, bottom: 40, left: 64, containLabel: false },
    tooltip: {
      trigger: "axis",
      backgroundColor: c.tooltipBg,
      borderColor: c.tooltipBorder,
      textStyle: { color: c.tooltipText, fontSize: 12 },
      formatter(params: EChartsParam | EChartsParam[]) {
        const item = Array.isArray(params) ? params[0] : params;
        const label =
          props.mode === "year"
            ? item.name
            : formatMonth(`${(props as { year: string }).year}-${String(item.dataIndex + 1).padStart(2, "0")}`);
        return `<div style="font-weight:600;margin-bottom:4px">${label}</div>
          <div style="font-variant-numeric:tabular-nums">${formatCurrency(item.value)}</div>`;
      },
    },
    xAxis: {
      type: "category",
      data: categories,
      axisLabel: { color: c.mutedForeground, fontSize: 11 },
      axisLine: { show: false },
      axisTick: { show: false },
    },
    yAxis: {
      type: "value",
      axisLabel: {
        formatter: (v: number) => formatCompactCurrency(v),
        color: c.mutedForeground,
        fontSize: 11,
      },
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { lineStyle: { color: c.border } },
    },
    series: [
      {
        type: "bar",
        data: values.map((v) => ({
          value: v,
          itemStyle: { color: barColor(v), borderRadius: [3, 3, 0, 0] },
          emphasis: { itemStyle: { shadowBlur: 8, shadowColor: "rgba(0,0,0,0.2)" } },
        })),
        barMaxWidth: 40,
        animationDuration: 600,
        animationEasing: "cubicOut",
      },
    ],
  };

  // Bars can only be clicked, so each of them also has a link.
  const targets = props.mode === "year"
    ? props.data.map(({ year }) => ({ label: year, href: buildHref({ year }, ["month", "day"]) }))
    : MONTH_LABELS.map((label, index) => ({ label, href: buildHref({ month: String(index + 1).padStart(2, "0") }, ["day"]) }));

  function handleClick(param: EChartsParam) {
    const target = targets[param.dataIndex];
    if (target) router.push(target.href);
  }

  if (isEmpty) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>{title}</CardTitle>
        </CardHeader>
        <CardContent>
          <p className="py-8 text-center text-sm text-muted-foreground">
            No transactions for this period.
          </p>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <CardContent>
        <ReactEChartsCore
          echarts={echarts}
          option={option}
          style={{ height: 300 }}
          notMerge
          opts={{ renderer: "canvas" }}
          onEvents={{ click: handleClick }}
        />
        <nav aria-label={props.mode === "year" ? "Years" : "Months"} className="mt-2 flex flex-wrap justify-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
          {targets.map(({ label, href }) => (
            <ViewLink key={label} href={href} className="underline underline-offset-4 hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring">{label}</ViewLink>
          ))}
        </nav>
      </CardContent>
    </Card>
  );
}
