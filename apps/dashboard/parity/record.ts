/**
 * Records what the data layer returns, so the Python port can be compared with it.
 * Started by `python -m tests.parity.record`, which builds the made-up databases.
 */
import fs from "node:fs";
import { NextRequest } from "next/server";
import { expect, it, vi } from "vitest";
import * as accountsRoute from "@/app/api/rules/accounts/route";
import * as categoriesImpactRoute from "@/app/api/rules/categories/impact/route";
import * as categoriesRoute from "@/app/api/rules/categories/route";
import * as categoryOverridesImpactRoute from "@/app/api/rules/category-overrides/impact/route";
import * as categoryOverridesRoute from "@/app/api/rules/category-overrides/route";
import * as counterpartiesRoute from "@/app/api/rules/counterparties/route";
import * as merchantOverridesImpactRoute from "@/app/api/rules/merchant-overrides/impact/route";
import * as merchantOverridesRoute from "@/app/api/rules/merchant-overrides/route";
import * as merchantsImpactRoute from "@/app/api/rules/merchants/impact/route";
import * as merchantsRoute from "@/app/api/rules/merchants/route";
import { parseFilters } from "@/lib/filters";
import { parseMonthlyFilters } from "@/lib/monthly";
import { query } from "@/server/data/db";
import * as reads from "@/server/data/repository";
import type { FilterParams, PaginatedResult } from "@/server/data/types";
import * as rules from "@/server/rules/repository";

type Call = { fn: string; args: unknown[] };
type Handler = (request: NextRequest) => Promise<Response>;
type AnyFunction = (...args: unknown[]) => unknown;

const ROUTES: Record<string, Record<string, unknown>> = {
  "/api/rules/accounts": accountsRoute,
  "/api/rules/categories": categoriesRoute,
  "/api/rules/categories/impact": categoriesImpactRoute,
  "/api/rules/category-overrides": categoryOverridesRoute,
  "/api/rules/category-overrides/impact": categoryOverridesImpactRoute,
  "/api/rules/counterparties": counterpartiesRoute,
  "/api/rules/merchant-overrides": merchantOverridesRoute,
  "/api/rules/merchant-overrides/impact": merchantOverridesImpactRoute,
  "/api/rules/merchants": merchantsRoute,
  "/api/rules/merchants/impact": merchantsImpactRoute,
};

const RULE_TABLES = [
  "merchant_rules", "category_rules", "merchant_overrides", "category_overrides",
  "accounts", "internal_counterparties",
];

/** Fetch every page and one past the end. */
async function walk(fetchPage: (page: number) => Promise<PaginatedResult<unknown>>) {
  const pages = [await fetchPage(1)];
  const last = Math.ceil(pages[0].total / pages[0].pageSize);
  for (let page = 2; page <= last + 1; page++) pages.push(await fetchPage(page));
  return pages;
}

async function request(method: string, url: string, body: string | null) {
  const target = new URL(url, "http://localhost");
  const handler = ROUTES[target.pathname][method] as Handler;
  const response = await handler(new NextRequest(target, { method, ...(body === null ? {} : { body }) }));
  // Error messages are worded differently in Python, so only the status is recorded.
  return { status: response.status, body: response.ok ? await response.json() : null };
}

const SPECIAL: Record<string, AnyFunction> = {
  parseFilters: (search) => parseFilters(new URLSearchParams(search as string)),
  parseMonthlyFilters: (search) => parseMonthlyFilters(new URLSearchParams(search as string)),
  getMonthlyOverview: (month, filters, today) => {
    const [year, monthNumber, day] = (today as string).split("-").map(Number);
    return reads.getMonthlyOverview(
      month as string | null, filters as FilterParams, new Date(year, monthNumber - 1, day, 12));
  },
  walkTransactions: (filters, size, sortBy, sortDir) => walk((page) =>
    reads.getTransactions(filters as FilterParams, page, size as number, sortBy as string, sortDir as "asc" | "desc")),
  walkMerchants: (filters, size, sortBy, sortDir) => walk((page) =>
    reads.getAllMerchants(filters as FilterParams, page, size as number, sortBy as string, sortDir as "asc" | "desc")),
  walkUnresolved: (filters, size) => walk((page) =>
    reads.getUnresolvedTransactions(filters as FilterParams, page, size as number)),
  walkTransferCandidates: (filters, size) => walk((page) =>
    reads.getTransferCandidates(filters as FilterParams, page, size as number)),
  walkCategorizationReview: (filters, size) => walk((page) =>
    reads.getCategorizationReview(filters as FilterParams, page, size as number)),
  request: (method, url, body) => request(method as string, url as string, body as string | null),
  ruleTables: async () => Object.fromEntries(await Promise.all([
    ...RULE_TABLES.map(async (table) => [table, await query(`SELECT * FROM ${table}`)]),
    ["dirty", await query("SELECT value FROM pipeline_meta WHERE key = 'enrichment_dirty'")],
  ])),
};

/** Store each transaction once and refer to it by position. */
class Transactions {
  columns: string[] = [];
  rows: unknown[][] = [];
  private positions = new Map<string, number>();

  compact(value: unknown): unknown {
    if (Array.isArray(value)) return value.map((item) => this.compact(item));
    if (value === null || typeof value !== "object") return value;
    const object = value as Record<string, unknown>;
    if (!("source_file_hash" in object && "transaction_id" in object)) {
      return Object.fromEntries(Object.entries(object).map(([key, item]) => [key, this.compact(item)]));
    }
    const { reviewReasons, ...row } = object;
    const id = row.transaction_id as string;
    let position = this.positions.get(id);
    if (position === undefined) {
      if (!this.columns.length) this.columns = Object.keys(row);
      position = this.rows.push(this.columns.map((column) => row[column])) - 1;
      this.positions.set(id, position);
    }
    expect(Object.fromEntries(this.columns.map((column, i) => [column, this.rows[position][i]]))).toEqual(row);
    return reviewReasons === undefined ? { $: position } : { $: position, reviewReasons };
  }
}

it("records every call", { timeout: 600_000 }, async () => {
  const { LEDGERLIFT_DB: db, PARITY_CALLS: callsPath, PARITY_RESULTS: resultsPath } = process.env;
  if (!db?.endsWith(".synthetic.sqlite") || !fs.existsSync(db) || !callsPath || !resultsPath) {
    throw new Error("Refusing to run without a made-up database. Use: python -m tests.parity.record");
  }
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2025-03-15T12:00:00Z") });
  const functions = { ...reads, ...rules, ...SPECIAL } as unknown as Record<string, AnyFunction>;
  const transactions = new Transactions();
  const results = [];
  for (const { fn, args } of JSON.parse(fs.readFileSync(callsPath, "utf8")) as Call[]) {
    results.push({ fn, args, result: transactions.compact(await functions[fn](...args)) });
  }
  fs.writeFileSync(resultsPath, JSON.stringify({
    columns: transactions.columns, rows: transactions.rows, results,
  }));
});
