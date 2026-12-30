import { describe, expect, it } from "vitest";
import { balanceText, countsText, progressText, transactionsUrl, type ImportItem } from "@/lib/statements";

const item = (details: Partial<ImportItem>): ImportItem => ({ id: "1", name: "a.csv", state: "ready", changed: false, alone: false, ...details });

describe("what a file adds", () => {
  it("only mentions repeats when there are some", () => {
    expect(countsText(item({ transactions: 1 }))).toBe("1 transaction");
    expect(countsText(item({ counts: { total: 42, new: 42, already: 0, missing: 0 } }))).toBe("42 transactions");
    const counts = { total: 42, new: 12, already: 30, missing: 0 };
    expect(countsText(item({ counts }))).toBe("42 in this file: 30 already in your ledger, 12 new");
    expect(countsText(item({ counts, state: "imported" }))).toBe("12 added, 30 already in your ledger");
  });
});

describe("balance check", () => {
  it("has three results", () => {
    expect(balanceText({ matches: true, discrepancy: 0 })).toBe("Matches");
    expect(balanceText({ matches: false, discrepancy: -12.4 })).toBe("Off by $12.40");
    expect(balanceText({ matches: null, reason: "No balances" })).toBe("Can't be checked");
  });
});

describe("progress", () => {
  it("names the file that is being worked on, then sums up", () => {
    const items = [item({}), item({ state: "needs_account" }), item({ state: "needs_answer" }), item({ state: "unreadable" })];
    expect(progressText(items, false, "2 of 5: a.csv")).toBe("Checking 2 of 5: a.csv…");
    expect(progressText(items, false, null)).toBe("1 ready to import · 2 waiting for your answer · 1 not imported");
  });
});

describe("accounts", () => {
  it("link to a file's transactions", () => {
    const url = new URL(transactionsUrl({ id: 12, name: "My card", institution: "chase", ownerId: 1 }, { start: "2026-01-01", end: "2026-01-31" }), "http://x");
    expect(Object.fromEntries(url.searchParams)).toEqual({ accounts: "12", startDate: "2026-01-01", endDate: "2026-01-31" });
  });
});
