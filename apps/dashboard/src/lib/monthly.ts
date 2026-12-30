import { filtersToSearchParams } from "./filters";
import type { FilterParams } from "@/server/data/types";

export function parseMonth(value: string | null | undefined): string | null {
  return value && /^[1-9]\d{3}-(0[1-9]|1[0-2])$/.test(value) ? value : null;
}

export function shiftMonth(month: string, offset: number): string {
  const date = new Date(`${month}-01T00:00:00Z`);
  date.setUTCMonth(date.getUTCMonth() + offset);
  return date.toISOString().slice(0, 7);
}

export function monthRange(month: string): { startDate: string; endDate: string } {
  const last = new Date(`${month}-01T00:00:00Z`);
  last.setUTCMonth(last.getUTCMonth() + 1, 0);
  return { startDate: `${month}-01`, endDate: last.toISOString().slice(0, 10) };
}

export function nonDateFilters(filters: FilterParams): FilterParams {
  const { startDate: _start, endDate: _end, ...scope } = filters;
  void _start;
  void _end;
  return scope;
}

export function monthlyUrl(month: string, filters: FilterParams): string {
  const params = filtersToSearchParams(nonDateFilters(filters));
  params.set("month", month);
  return `/monthly?${params}`;
}

/** Transaction results retain ordinary ledger rows, including excluded transfers. */
export function monthlyTransactionUrl(month: string, filters: FilterParams, detail: { category?: string; merchant?: string } = {}): string {
  const scope = { ...nonDateFilters(filters), ...monthRange(month), direction: "debit" as const };
  if (detail.category !== undefined) {
    delete scope.categories;
    delete scope.uncategorizedOnly;
    if (detail.category === "Uncategorized") scope.uncategorizedOnly = true;
    else scope.categories = [detail.category];
  }
  if (detail.merchant !== undefined) scope.merchants = [detail.merchant];
  return `/transactions?${filtersToSearchParams(scope)}`;
}
