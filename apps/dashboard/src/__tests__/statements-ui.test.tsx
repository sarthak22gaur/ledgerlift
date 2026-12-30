// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { mutate } from "swr";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AccountsPage from "@/app/accounts/page";
import PeoplePage from "@/app/settings/people/page";
import { AddFiles } from "@/components/statements/add-files";
import { ImportList } from "@/components/statements/import-list";
import { StatementList } from "@/components/statements/statement-list";
import type { Person } from "@/lib/people";
import type { ImportItem, Question, Statement } from "@/lib/statements";

vi.mock("next/navigation", () => ({ usePathname: () => "/statements", useRouter: () => ({ push: vi.fn() }), useSearchParams: () => new URLSearchParams() }));

type Call = { method: string; path: string; body: unknown };

let root: Root;
let container: HTMLDivElement;
let calls: Call[];
let answer: (call: Call) => Response;
let items: ImportItem[];
let people: Person[];
const person = (id: number, name: string): Person => ({ id, name, statement_names: [], accounts: 1 });

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  container = document.createElement("div");
  document.body.append(container);
  calls = [];
  items = [];
  people = [person(1, "Pat")];
  answer = () => Response.json({ items });
  vi.stubGlobal("fetch", async (path: string, init?: RequestInit) => {
    if (init?.method) {
      const call = { method: init.method, path, body: typeof init.body === "string" ? JSON.parse(init.body) : init.body };
      calls.push(call);
      return answer(call);
    }
    if (path === "/api/status") return Response.json({ refreshing: false, refreshes: 0, error: null, job: null, jobs: 0 });
    if (path === "/api/people") return Response.json(people);
    if (path === "/api/filter-options") return Response.json({ institutions: [], categories: [], accounts: [], merchants: [], isEmpty: true });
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
const myCard = { id: 7, name: "My card", institution: "chase", ownerId: 1 };
const item = (details: Partial<ImportItem>): ImportItem => ({
  id: "abc", name: "a.csv", state: "ready", changed: false, alone: false, period: { start: "2026-01-01", end: "2026-01-31" }, transactions: 2,
  account: myCard, accounts: [myCard],
  new_accounts: [{ statement_type: "chase_credit", label: "Chase credit card", name: "Chase credit card ••1234" }], ...details,
});

describe("saved statements", () => {
  const statement = (name: string, id: number, account: string): Statement => ({
    file_hash: name, relative_path: `amex/credit/2024/${name}`, account: { id, name: account, institution: "amex", ownerId: 1 }, parse_error: null,
    statement_id: name, statement_start_date: "2023-08-10", statement_end_date: "2024-08-25", transaction_count: 2, balance_check: null,
  });

  it("keeps accounts with the same name apart", async () => {
    await mount(<StatementList statements={[statement("one.csv", 1, "Card"), statement("two.csv", 1, "Card"), statement("three.csv", 2, "Card")]} accounts={[]} />);
    expect([...container.querySelectorAll("summary")].map((summary) => summary.textContent)).toEqual(["Card · 2 files", "Card · 1 file"]);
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

  it("sends the ID of an account that exists", async () => {
    items = [item({ state: "needs_account", account: undefined })];
    await mount(<ImportList />);
    await click("My card");
    await click("Use this account");
    expect(calls[0].body).toEqual({ account: { id: 7 } });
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

describe("with several people", () => {
  beforeEach(() => { people = [person(1, "Pat"), person(2, "Sam")]; });
  const unclear = (details: Partial<ImportItem> = {}) => item({ state: "needs_account", account: undefined, ...details });

  it("asks whose a file is, and gives other files with the same question the same answer", async () => {
    items = [unclear(), unclear({ id: "def" }), unclear({ id: "other", numbers: ["9999"] }), item({ id: "ready" })];
    await mount(<ImportList />);
    expect(container.textContent).toContain("Whose is this?");
    await click("A new account for Sam");
    await click("Same for the 1 other file like this");
    await click("Use this account");
    expect(calls[0].body).toEqual({
      account: { statement_type: "chase_credit", name: "Chase credit card ••1234", owner_id: 2 }, same_for: ["def"],
    });
  });

  it("chooses nothing by itself, and can share a new account", async () => {
    items = [unclear({ accounts: [] })];
    await mount(<ImportList />);
    await click("Use this account");
    expect(calls).toEqual([]);
    await click("A new shared account");
    await click("Use this account");
    expect(calls[0].body).toMatchObject({ account: { owner_id: null } });
  });

  it("says that the account number went before the choice", async () => {
    items = [item({ by_number: "1234" })];
    await mount(<ImportList />);
    expect(container.textContent).toContain("Account number ••1234 belongs to Pat, so this file goes there.");
  });

  it("uses the choice for the files of one drop only", async () => {
    await mount(<AddFiles kinds={[]} />);
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(input, "files", { value: [new File(["x"], "a.csv"), new File(["y"], "b.csv")] });
    await click("Sam");
    for (let drop = 0; drop < 2; drop++) {
      await act(async () => { input.dispatchEvent(new Event("change", { bubbles: true })); });
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
    }
    expect(calls.map((call) => call.path.split("name=")[1])).toEqual(["a.csv&person=2", "b.csv&person=2", "a.csv", "b.csv"]);
  });
});

describe("the accounts page", () => {
  it("shows the accounts whichever answer arrives last", async () => {
    const editor = { accounts: [{ ...myCard, statement_type: "chase_credit", numbers: ["1234"], statements: 1 }], kinds: [] };
    answer = ({ path }) => Response.json(path === "/api/rules/accounts" ? editor : []);
    await act(async () => { root = createRoot(container); root.render(<AccountsPage />); });
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
    expect(container.textContent).toContain("New account");
    expect(container.textContent).toContain("My card");
  });
});

it("asks for both names and then whose the accounts are when a second person is added", async () => {
  people = [person(1, "Me")];
  answer = ({ method, path }) => {
    if (method === "POST") people = [person(1, "Pat"), person(2, "Sam")];
    return Response.json(path === "/api/rules/accounts" ? { accounts: [{ ...myCard, numbers: [], statements: 1 }], kinds: [] } : people);
  };
  await mount(<PeoplePage />);
  expect(container.textContent).not.toContain("Remove");
  await click("Add someone");
  for (const [index, name] of ["Pat", "Sam"].entries()) {
    const input = document.querySelectorAll<HTMLInputElement>('[role="dialog"] input')[index];
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, name);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
  }
  const submit = [...document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')].find((button) => button.textContent === "Add")!;
  await act(async () => { submit.click(); });
  expect(calls).toEqual([{ method: "POST", path: "/api/people", body: { name: "Sam", first_name: "Pat" } }]);
  expect(document.body.textContent).toContain("Whose are these accounts?");
  expect(document.querySelector('[aria-label="Owner of My card"]')?.textContent).toContain("Pat");
  await click("Later");
  expect(document.body.textContent).not.toContain("Whose are these accounts?");
  expect(container.textContent).toContain("Sam");
});
