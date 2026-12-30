// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { mutate } from "swr";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import OverlapsPage from "@/app/statements/overlaps/page";
import { AddFiles } from "@/components/statements/add-files";
import { ImportList } from "@/components/statements/import-list";
import { StatementList } from "@/components/statements/statement-list";
import type { ImportItem, Question, Statement } from "@/lib/statements";

vi.mock("next/navigation", () => ({ usePathname: () => "/statements" }));

type Call = { method: string; path: string; body: unknown };

let root: Root;
let container: HTMLDivElement;
let calls: Call[];
let answer: (call: Call) => Response;
let items: ImportItem[];

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  container = document.createElement("div");
  document.body.append(container);
  calls = [];
  items = [];
  answer = () => Response.json({ items });
  vi.stubGlobal("fetch", async (path: string, init?: RequestInit) => {
    if (init?.method) {
      const call = { method: init.method, path, body: typeof init.body === "string" ? JSON.parse(init.body) : init.body };
      calls.push(call);
      return answer(call);
    }
    if (path === "/api/status") return Response.json({ refreshing: false, refreshes: 0, error: null, job: null, jobs: 0 });
    if (path === "/api/filter-options") return Response.json({ institutions: [], categories: [], accounts: [], accountNames: {}, merchants: [] });
    return answer({ method: "GET", path, body: undefined });
  });
});

afterEach(async () => {
  await act(async () => root.unmount());
  await mutate(() => true, undefined, { revalidate: false });
  container.remove();
  vi.unstubAllGlobals();
});

async function mount(element: React.ReactNode) {
  await act(async () => { root = createRoot(container); root.render(element); });
  await act(async () => { await mutate(() => true); });
}
async function click(text: string) {
  const found = [...document.querySelectorAll<HTMLElement>("button, label")].find((el) => el.textContent!.startsWith(text));
  if (!found) throw new Error(`No “${text}” in: ${document.body.textContent}`);
  await act(async () => { found.click(); });
}
const purchase = (description: string) => ({ date: "2026-01-05", description, amount: -4, reference: null });
const question = (id: string, kind: Question["kind"] = "same"): Question => ({
  id, kind, pairs: [{
    ledger: { ...purchase(`Old ${id}`), override: "Gifts" }, file: { ...purchase(`New ${id}`), override: "Home" },
  }],
});
const item = (details: Partial<ImportItem>): ImportItem => ({
  id: "abc", name: "a.csv", state: "ready", changed: false, alone: false, period: { start: "2026-01-01", end: "2026-01-31" }, transactions: 2,
  account: { institution: "chase", account: "credit", name: "My card" },
  accounts: [{ institution: "chase", account: "credit", name: "My card" }],
  new_accounts: [{ statement_type: "chase_credit", label: "Chase credit card", name: "Chase credit card ••1234" }], ...details,
});

describe("saved statements", () => {
  const statement = (name: string, wrong_dates: boolean): Statement => ({
    file_hash: name, relative_path: `amex/credit/2024/${name}`, institution: "amex", account_name: "credit", parse_error: null,
    statement_id: name, statement_start_date: "2023-08-10", statement_end_date: "2024-08-25", transaction_count: 2, balance_check: null, wrong_dates,
  });

  it("names the files with wrong dates and reads only those again", async () => {
    answer = (call) => Response.json(call.path.includes("two") ? { problem: "It is gone." } : { problem: null });
    await mount(<StatementList statements={[statement("one.csv", true), statement("two.csv", true), statement("fine.csv", false)]} accounts={[]} />);
    expect(container.textContent).toContain("again to correct them: one.csv, two.csv");
    await click("Read again");
    expect(calls.map((call) => call.path)).toEqual(["/api/statements/one.csv/reprocess", "/api/statements/two.csv/reprocess"]);
    expect(container.textContent).toContain("two.csv: It is gone.");
  });

  it("says nothing when all dates are right", async () => {
    await mount(<StatementList statements={[statement("fine.csv", false)]} accounts={[]} />);
    expect(container.textContent).not.toContain("wrong year");
  });
});

describe("files being added", () => {
  it("sends the answers only once every question has one", async () => {
    items = [item({ state: "needs_answer", questions: [question("q1"), question("q2")] })];
    await mount(<ImportList />);
    expect(container.textContent).toContain("2 transactions might already be in your ledger");
    await click("Same purchase");
    await click("Continue");
    expect(calls).toEqual([]);
    const second = container.querySelectorAll("fieldset")[1].querySelectorAll("input")[1];
    await act(async () => { second.click(); });
    await click("Continue");
    expect(calls).toEqual([{ method: "PATCH", path: "/api/imports/abc", body: { answers: { q1: "same", q2: "different" } } }]);
  });

  it("asks for the account and creates a new one with the suggested name", async () => {
    items = [item({ state: "needs_account", account: undefined })];
    await mount(<ImportList />);
    await click("Use this account");
    expect(calls).toEqual([]); // nothing was picked
    await click("A new account");
    await click("Use this account");
    expect(calls[0].body).toEqual({ account: { statement_type: "chase_credit", name: "Chase credit card ••1234" } });
  });

  it("imports only the chosen file, and says so when it adds only some of its transactions", async () => {
    items = [item({ counts: { total: 2, new: 1, already: 1, missing: 0 } }), item({ id: "def" })];
    await mount(<ImportList />);
    await click("Add only new transactions");
    expect(calls[0].path).toBe("/api/imports/start?id=abc");
    await click("Import 2 files");
    expect(calls[1].path).toBe("/api/imports/start");
  });

  it("says when the number is new for the account, and when a file adds something else on its own", async () => {
    items = [item({ new_numbers: ["7777"] }), item({ id: "def", changed: true, alone: true })];
    await mount(<ImportList />);
    expect(container.textContent).toContain("Account number ends in 7777, new for this account");
    expect(container.textContent).toContain("without your other new files, this one adds something else");
  });

  it("skips an overlapping statement unless told otherwise", async () => {
    items = [item({ state: "overlap", name: "a.pdf" })];
    await mount(<ImportList />);
    await click("Import anyway");
    await click("Skip");
    expect(calls.map(({ method, body }) => [method, body])).toEqual([["PATCH", { import_anyway: true }], ["DELETE", undefined]]);
  });

  it("shows why a change was refused", async () => {
    items = [item({})];
    await mount(<ImportList />);
    answer = (call) => call.method === "GET" ? Response.json({ items })
      : Response.json({ error: { code: "not_possible", message: "This file is no longer in the list." } }, { status: 409 });
    await click("Remove");
    expect(container.querySelector('[role="alert"]')?.textContent).toBe("This file is no longer in the list.");
  });
});

describe("adding files", () => {
  it("sends them one by one, and one refused file doesn't stop the others", async () => {
    await mount(<AddFiles kinds={[]} />);
    answer = ({ path }) => path.includes("bad")
      ? Response.json({ error: { code: "not_possible", message: "This file is empty." } }, { status: 409 }) : Response.json({}, { status: 201 });
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(input, "files", { value: [new File([""], "bad.csv"), new File(["x"], "ü & b.csv")] });
    await act(async () => { input.dispatchEvent(new Event("change", { bubbles: true })); });
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
    expect(calls.map((call) => call.path)).toEqual(["/api/imports/files?name=bad.csv", "/api/imports/files?name=%C3%BC%20%26%20b.csv"]);
    expect(container.textContent).toContain("bad.csvThis file is empty.");
    expect(container.textContent).not.toContain("ü & b.csv");
  });
});

describe("overlap check", () => {
  it("sends earlier answers again when an answer leads to another question", async () => {
    const account = (questions: Question[], repeated = [purchase("Coffee")]) => (
      { accounts: [{ institution: "amex", account: "credit", files: 2, repeated, questions, unlinked: [] }] }
    );
    answer = () => Response.json(account([question("q1")]));
    await mount(<OverlapsPage />);
    expect(container.textContent).toContain("1 purchase counted twice");
    await click("Same purchase");
    answer = (call) => Response.json(call.method === "POST" ? account([question("q2", "override")]) : { accounts: [] });
    await click("Count each purchase once");
    await click("Keep “Gifts”");
    answer = (call) => Response.json(call.method === "POST" ? account([]) : { accounts: [] });
    await click("Count each purchase once");
    expect(calls.map((call) => call.body)).toEqual([{ answers: { q1: "same" } }, { answers: { q1: "same", q2: "first" } }]);
    // Nothing was merged while a question was open, so the purchase counts once here.
    expect(container.textContent).toContain("1 purchase is no longer counted twice");
  });

  it("has a file read again before it is compared", async () => {
    const unlinked = [{ id: "h1", name: "old.csv" }];
    const account = { institution: "amex", account: "credit", files: 1, repeated: [], questions: [], unlinked };
    answer = () => Response.json({ accounts: [account] });
    await mount(<OverlapsPage />);
    expect(container.textContent).toContain("old.csv");
    expect(container.textContent).not.toContain("Count each purchase once");
    answer = (call) => Response.json(call.method === "POST" ? { problem: null } : { accounts: [{ ...account, unlinked: [], repeated: [purchase("Coffee")] }] });
    await click("Read again");
    expect(calls.map((call) => call.path)).toEqual(["/api/statements/h1/reprocess"]);
    expect(container.textContent).toContain("1 purchase counted twice");
  });
});
