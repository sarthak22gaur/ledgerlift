// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { mutate } from "swr";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import AccountsPage from "@/app/accounts/page";
import CalendarPage from "@/app/calendar/page";
import CategoriesPage from "@/app/categories/page";
import MerchantsPage from "@/app/merchants/page";
import MonthlyPage from "@/app/monthly/page";
import HomePage from "@/app/page";
import CategorizationPage from "@/app/review/categorization/page";
import TransfersPage from "@/app/review/transfers/page";
import UnresolvedPage from "@/app/review/unresolved/page";
import RulesPage from "@/app/rules/page";
import AboutPage from "@/app/settings/about/page";
import BackupPage from "@/app/settings/backup/page";
import DataSettingsPage from "@/app/settings/page";
import PeoplePage from "@/app/settings/people/page";
import StatementsPage from "@/app/statements/page";
import TransactionsPage from "@/app/transactions/page";
import { LinkTransferButton } from "@/components/transactions/transfer-dialogs";
import { switchHref, viewHref } from "@/lib/view";
import type { Transaction } from "@/server/data/types";

const at = vi.hoisted(() => ({ pathname: "/", search: "" }));
const push = vi.fn();
vi.mock("next/navigation", () => ({
  usePathname: () => at.pathname,
  useRouter: () => ({ push }),
  useSearchParams: () => new URLSearchParams(at.search),
}));
vi.mock("echarts-for-react/lib/core", () => ({ default: () => null }));

const PAT = 1, SAM = 2;
const card = { id: 5, name: "Sam's card", institution: "amex", ownerId: SAM };
const checking = { id: 3, name: "Pat's checking", institution: "chase", ownerId: PAT };
const joint = { id: 4, name: "Joint", institution: "chase", ownerId: null };
const metrics = {
  totalIncome: 500, totalExpenses: 95, netCashflow: 405, uncategorizedSpend: 20, transactionCount: 4,
  transferPairCount: 1, transferAmount: 10, householdReceived: 30, householdSent: 40, netAfterHousehold: 395,
};
const transaction = (id: string) => ({
  transaction_id: id, account: card, account_type: "credit", transaction_date: "2026-01-05", posted_date: "2026-01-06",
  description_raw: "ZELLE", description_normalized: "ZELLE", amount: -40, currency: "USD", direction: "debit",
  category_normalized: "Transfers", subcategory_normalized: null, merchant_normalized: "Zelle", reference_number: null,
  other_account: checking, reviewReasons: [{ kind: "weak-mapping", label: "" }],
});
const paged = (data: unknown[]) => ({ data, total: 150, page: 2, pageSize: 50 });
const month = {
  category: "Dining", amount: 20, count: 1, percentage: 100, comparisonAmount: 20, previousAmount: 10,
  previousDifference: 10, previousPercent: 100, threeMonthAverage: 5, isNew: false,
};

let answers: Record<string, unknown>;
let asked: string[];
let root: Root;
let container: HTMLDivElement;

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  answers = {
    "/api/status": { refreshing: false, refreshes: 0, error: null, job: null, jobs: 0, sample: false },
    "/api/people": [{ id: PAT, name: "Pat", statement_names: [], accounts: 1 }, { id: SAM, name: "Sam", statement_names: [], accounts: 1 }],
    "/api/filter-options": { institutions: ["amex"], accounts: [card], categories: ["Dining"], merchants: [], isEmpty: false },
    "/api/rules/accounts": { accounts: [checking, joint, card].map((account) => ({ ...account, numbers: [], statements: 1 })), kinds: [] },
    "/api/rules": { merchantRules: [], categoryRules: [], merchantOverrides: [], categoryOverrides: [], accounts: [], counterparties: [] },
    "/api/info": { version: "1", locations: { ledger: "", statements: "", drop_folder: "", backups: "" }, set_by: null, replace_blocked: null },
    "/api/settings": {},
    "/api/coverage": [{ account: card, covered_months: ["2026-01"], missing_months: ["2026-02"] }],
    "/api/statements": [{
      file_hash: "a", relative_path: "a.pdf", account: card, parse_error: "Broken", statement_id: "s", statement_start_date: "2026-01-01",
      statement_end_date: "2026-01-31", transaction_count: 1, balance_check: null,
    }],
    "/api/imports": { items: [{ id: "f", name: "f.pdf", state: "imported", changed: false, alone: false, account: card, transactions: 3 }] },
    "/api/imports/uncategorized": { count: 2 },
    "/api/review/counts": { categorization: 1, unresolved: 2, transfers: 3, possibleTransfers: 1 },
    "/api/overview": {
      metrics, cashflow: [], categories: [], merchants: [], recentResult: paged([transaction("t")]),
      dateRange: { minDate: "2026-01-01", maxDate: "2026-02-01" }, byPerson: [],
    },
    "/api/monthly": {
      month: "2026-01", startDate: "2026-01-01", endDate: "2026-01-31", filters: { search: "x" }, latestImportedDate: null, selectedLatestDate: null,
      transactionCount: 3, comparisonDay: null, comparisonEndDate: "2026-01-31", categorySpending: 20, categories: [month, { ...month, category: "Gas", isNew: true }],
      merchants: [{ merchant: "Cafe", amount: 20, count: 1, category: "Dining" }], metrics,
    },
    "/api/transactions": paged([transaction("t")]),
    "/api/categories": [{ category: "Dining", amount: 20, count: 1, percentage: 100 }],
    "/api/merchants": paged([{ merchant: "Cafe", amount: 20, count: 1, category: "Dining" }]),
    "/api/accounts": [],
    "/api/calendar": {
      yearSeries: [{ year: "2026", value: 5 }], monthSeries: [{ month: "2026-01", value: 5 }], yearHeatmap: [], dayHeatmap: [],
      dayTransactions: paged([transaction("t")]), dowSeries: [], seasonSeries: [], moySeries: [],
    },
    "/api/review/categorization": paged([transaction("t")]),
    "/api/review/unresolved/groups": { ...paged([{ description: "KIOSK", count: 1, spend: 5, merchant: null, match: null, exact: "KIOSK" }]), transactions: 1, spend: 5 },
    "/api/review/transfers": {
      possible: [{
        amount: 40, from: { transaction_id: "a", account: card, date: "2026-01-05", description: "ZELLE TO P" },
        to: { transaction_id: "b", account: checking, date: "2026-01-06", description: "ZELLE FROM S" },
      }],
      pairs: [], unmatched: paged([transaction("t")]),
    },
  };
  asked = [];
  vi.stubGlobal("fetch", async (path: string) => {
    asked.push(path);
    const answer = answers[path.split("?")[0]];
    return answer instanceof Function ? answer(path) : Response.json(answer ?? {});
  });
  push.mockClear();
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => root.unmount());
  await mutate(() => true, undefined, { revalidate: false });
  container.remove();
  vi.unstubAllGlobals();
});

async function settle() {
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
}

async function open(page: React.ReactNode, pathname: string, search: string) {
  Object.assign(at, { pathname, search });
  await act(async () => { root.render(page); });
  await act(async () => { await mutate(() => true); });
  await settle();
}

const hrefs = () => [...container.querySelectorAll("a")].map((link) => link.getAttribute("href")!);

// Which of the pages' requests are the same whoever is shown.
const HOUSEHOLD = ["/api/status", "/api/people", "/api/rules", "/api/rules/accounts", "/api/info", "/api/settings", "/api/imports"];

it.each([
  ["/", HomePage, 12], ["/transactions", TransactionsPage, 13], ["/monthly", MonthlyPage, 14], ["/categories", CategoriesPage, 10],
  ["/merchants", MerchantsPage, 14], ["/calendar", CalendarPage, 11], ["/statements", StatementsPage, 10], ["/accounts", AccountsPage, 8],
  ["/review/unresolved", UnresolvedPage, 12], ["/review/categorization", CategorizationPage, 11], ["/review/transfers", TransfersPage, 9],
  ["/rules", RulesPage, 11], ["/settings", DataSettingsPage, 11], ["/settings/people", PeoplePage, 11],
  ["/settings/backup", BackupPage, 11], ["/settings/about", AboutPage, 11],
] as const)("%s keeps the person in every link and request", async (pathname, Page, atLeast) => {
  await open(<Page />, pathname, "person=2&shared=1&page=2");
  const links = hrefs().filter((href) => href.startsWith("/") && !href.startsWith("/api/"));
  expect(links.length).toBeGreaterThanOrEqual(atLeast); // the page did load
  expect(links.filter((href) => {
    const params = new URL(href, "http://localhost").searchParams;
    return params.get("person") !== "2" || params.get("shared") !== "1";
  })).toEqual([]);
  const settings = pathname === "/rules" || pathname.startsWith("/settings/");
  for (const path of asked.filter((path) => !HOUSEHOLD.includes(path.split("?")[0]))) {
    // Any category can be chosen for a transaction, also one that only others use.
    if (path === "/api/filter-options" && (settings || pathname === "/review/categorization")) continue;
    expect(path).toContain("person=2&shared=1");
  }
});

it("never shows one person's numbers while those of another load", async () => {
  await open(<HomePage />, "/", "person=2");
  expect(container.textContent).toContain("$95.00");
  let release = () => {};
  const waiting = new Promise<void>((resolve) => { release = resolve; });
  const other = { ...answers["/api/overview"] as object, metrics: { ...metrics, totalExpenses: 11 } };
  answers["/api/overview"] = async () => { await waiting; return Response.json(other); };
  at.search = "person=1";
  await act(async () => { root.render(<HomePage key="same" />); });
  await settle();
  expect(container.textContent).not.toContain("$95.00");
  release();
  await settle();
  expect(container.textContent).toContain("$11.00");
});

it("keeps earlier results on screen only for a changed filter of the same person", async () => {
  await open(<TransactionsPage />, "/transactions", "person=2");
  answers["/api/transactions"] = () => new Promise(() => {});
  at.search = "person=2&search=x";
  const page = () => <TransactionsPage />;
  await act(async () => { root.render(page()); });
  expect(container.textContent).toContain("ZELLE");
  at.search = "person=1&search=x";
  await act(async () => { root.render(page()); });
  await settle();
  expect(container.textContent).not.toContain("ZELLE");
});

it("says when a person is gone, and offers everyone", async () => {
  const gone = () => Response.json({ error: { code: "unknown_person", message: "That person is no longer in this ledger." } }, { status: 404 });
  answers["/api/overview"] = gone;
  answers["/api/filter-options"] = gone;
  await open(<HomePage />, "/", "person=9");
  expect(container.querySelector('[role="alert"]')!.textContent).toContain("no longer in this ledger");
  expect([...container.querySelectorAll("a")].find((link) => link.textContent === "Show everyone")!.getAttribute("href")).toBe("/");
});

it("tells someone without transactions from an empty ledger", async () => {
  answers["/api/filter-options"] = { institutions: [], accounts: [], categories: [], merchants: [], isEmpty: false };
  await open(<HomePage />, "/", "person=2");
  expect(container.textContent).toContain("Nothing for Sam yet");
  expect(container.textContent).not.toContain("Welcome");
});

it("compares spending in Everyone, with a bar only for what was spent", async () => {
  answers["/api/overview"] = {
    ...answers["/api/overview"] as object,
    byPerson: [{ ownerId: PAT, expenses: 100 }, { ownerId: SAM, expenses: -5 }, { ownerId: null, expenses: 50 }],
  };
  await open(<HomePage />, "/", "startDate=2026-01-01&page=2");
  const rows = [...container.querySelectorAll("a")].filter((link) => /^(Pat|Sam|Shared).*\$/.test(link.textContent!));
  expect(rows.map((row) => [row.textContent, row.getAttribute("href"), row.querySelector<HTMLElement>("[style]")?.style.width])).toEqual([
    ["Pat$100.00", "/?startDate=2026-01-01&person=1", "100%"],
    ["Sam-$5.00", "/?startDate=2026-01-01&person=2", undefined],
    ["Shared$50.00", "/?startDate=2026-01-01&person=shared", "50%"],
  ]);
});

it("names the other side of a household transfer in a person's view only", async () => {
  await open(<TransactionsPage />, "/transactions", "person=2");
  expect(container.textContent).toContain("To PatPat's checking");
  await open(<TransactionsPage key="everyone" />, "/transactions", "");
  expect(container.textContent).not.toContain("To Pat");
  expect(container.textContent).toContain("Sam: ");
});

it("doesn't mention people while there is one", async () => {
  answers["/api/people"] = [{ id: PAT, name: "Pat", statement_names: [], accounts: 2 }];
  await open(<HomePage />, "/", "");
  expect(container.textContent).not.toMatch(/Pat\b(?!'s)|Everyone|Shared/);
  expect(container.querySelector('button[aria-label^="Showing"]')).toBeNull();
  expect(container.querySelector("h1")!.textContent).toBe("Home");
});

/** Collects what is saved from now on. */
function collect(): unknown[] {
  const sent: unknown[] = [];
  const serve = fetch;
  vi.stubGlobal("fetch", async (path: string, init?: RequestInit) => {
    if (init?.method === "POST") { sent.push([path, JSON.parse(init.body as string)]); return Response.json({}); }
    return serve(path);
  });
  return sent;
}
async function press(text: string) {
  const buttons = [...document.querySelectorAll<HTMLButtonElement>("button")].filter((button) => button.textContent!.startsWith(text));
  await act(async () => { buttons.at(-1)!.click(); });
  await settle();
}
const dialog = () => document.querySelector('[role="dialog"]');
const picked = () => [...dialog()!.querySelectorAll<HTMLInputElement>("input")].map((input) => input.checked);
const side = (id: string, account: object) => ({ transaction_id: id, account, date: "2026-01-20", description: `PAYMENT ${id}` });

it("puts a transfer together by hand, with a single choice made already", async () => {
  answers["/api/review/transfers/choices"] = [
    { account: checking, payments: [side("x", checking)], reason: null }, { account: joint, payments: [], reason: "statement" },
  ];
  await open(<LinkTransferButton transaction={transaction("t") as unknown as Transaction} />, "/transactions", "");
  const sent = collect();
  await press("This was a transfer");
  expect(dialog()!.textContent).toContain("Pat's checking · 1 payment fits");
  expect(picked()).toEqual([true, false]);
  await act(async () => { dialog()!.querySelectorAll<HTMLInputElement>("input")[1].click(); });
  await press("Next");
  expect(dialog()!.textContent).toContain("There is no statement of Joint for Jan 5, 2026 yet");
  await press("Back");
  await act(async () => { dialog()!.querySelectorAll<HTMLInputElement>("input")[0].click(); });
  await press("Next");
  expect(picked()).toEqual([true]);
  await press("Save as transfer");
  expect(sent).toEqual([["/api/review/transfers/answers", { transfers: [{ first: "t", second: "x" }], is_transfer: true }]]);
  expect(dialog()).toBeNull();
});

it("chooses none of several payments by itself", async () => {
  answers["/api/review/transfers/choices"] = [{ account: checking, payments: [side("x", checking), side("y", checking)], reason: null }];
  await open(<LinkTransferButton transaction={transaction("t") as unknown as Transaction} />, "/transactions", "");
  await press("This was a transfer");
  await press("Next");
  expect(picked()).toEqual([false, false]);
  expect([...dialog()!.querySelectorAll("button")].find((button) => button.textContent === "Save as transfer")!.disabled).toBe(true);
});

it("takes a matched transfer apart after saying what that does", async () => {
  answers["/api/review/transfers"] = {
    possible: [], unmatched: { data: [], total: 0, page: 1, pageSize: 50 },
    pairs: [{
      transfer_pair_id: "p", transaction1: "a", transaction2: "b", confidence: 1, date1: "2026-01-05", date2: "2026-01-05", amount: 40,
      account1: card, account2: checking, description1: "", description2: "", direction1: "debit", direction2: "credit", is_internal_payment: false,
    }],
  };
  await open(<TransfersPage />, "/review/transfers", "");
  const sent = collect();
  await press("Not a transfer");
  expect(dialog()!.textContent).toContain("Both sides count as income and spending again");
  expect(sent).toEqual([]);
  await press("Not a transfer");
  expect(sent).toEqual([["/api/review/transfers/answers", { transfers: [{ first: "a", second: "b" }], is_transfer: false }]]);
});

it("confirms a yes to all with the number and the total", async () => {
  const review = answers["/api/review/transfers"] as { possible: object[] };
  review.possible.push({ amount: 2.5, from: side("c", card), to: side("d", checking) });
  await open(<TransfersPage />, "/review/transfers", "");
  const sent = collect();
  await press("Yes to all 2");
  expect(dialog()!.textContent).toContain("2 transfers, $42.50 in total");
  expect(dialog()!.textContent).toContain("undo each");
  expect(sent).toEqual([]);
  await press("Yes, all are transfers");
  expect((sent as [string, { transfers: unknown[] }][])[0][1].transfers).toHaveLength(2);
});

it("asks about possible transfers and saves the answer", async () => {
  await open(<TransfersPage />, "/review/transfers", "person=2");
  const sent = collect();
  expect(container.textContent).toContain("Could these be transfers between you?");
  const yes = [...container.querySelectorAll("button")].find((button) => button.textContent!.startsWith("Yes, a transfer"))!;
  await act(async () => { yes.click(); });
  await settle();
  expect(sent).toEqual([["/api/review/transfers/answers", { transfers: [{ first: "a", second: "b" }], is_transfer: true }]]);
  expect(container.textContent).not.toContain("Yes, a transfer");
  expect(container.textContent).toContain("1 transfer won't count as income or spending");
});

it("chooses a person in the header, and says who it is", async () => {
  await open(<TransactionsPage />, "/transactions", "person=2&accounts=5&page=2&search=x");
  expect(container.querySelector("h1")!.textContent).toBe("Transactions, Sam");
  const phone = [...container.querySelectorAll<HTMLButtonElement>('button[aria-label^="Showing Sam"]')].at(-1)!;
  await act(async () => { phone.click(); });
  const choice = (text: string) => [...document.querySelectorAll<HTMLElement>('[role="dialog"] button, [role="dialog"] label')].find((el) => el.textContent === text)!;
  await act(async () => { choice("Include shared").querySelector("input")!.click(); });
  expect(push).toHaveBeenLastCalledWith("/transactions?search=x&person=2&shared=1");
  await act(async () => { choice("Shared").click(); });
  expect(push).toHaveBeenLastCalledWith("/transactions?search=x&person=shared");
});

it("adds the person to a link unless it names one, and drops what means nothing for others", () => {
  const sam = { person: "2", shared: false };
  expect(viewHref("/x?a=1#b", sam)).toBe("/x?a=1&person=2#b");
  expect(viewHref("/x?person=shared", sam)).toBe("/x?person=shared");
  const current = new URLSearchParams("person=2&shared=1&accounts=5&page=3&startDate=2026-01-01&householdTransfersOnly=true");
  expect(switchHref("/t", current, { person: "1", shared: false })).toBe("/t?startDate=2026-01-01&householdTransfersOnly=true&person=1");
  expect(switchHref("/t", current, { person: null, shared: false })).toBe("/t?startDate=2026-01-01");
});
