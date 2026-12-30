// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { mutate } from "swr";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import DataPage from "@/components/layout/data-page";
import { ConfirmDeleteDialog } from "@/components/rules/confirm-delete-dialog";
import { CreateRuleDialog } from "@/components/rules/create-rule-dialog";
import { escapeText, fromWholeWords, plainText, readable, wholeWords } from "@/lib/patterns";

vi.mock("next/navigation", () => ({ usePathname: () => "/", useRouter: () => ({ push: vi.fn() }), useSearchParams: () => new URLSearchParams() }));

type Status = { refreshing: boolean; refreshes: number; error: string | null };

let root: Root | undefined;
let container: HTMLDivElement;
let status: Status;
let total: number;
let institutions: string[];
let data: () => Response;
let change: (path: string, init: RequestInit) => Response;
let requests: string[];

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  container = document.createElement("div");
  document.body.append(container);
  status = { refreshing: false, refreshes: 0, error: null };
  total = 1;
  institutions = ["Example Bank"];
  data = () => Response.json({ total });
  change = () => Response.json({});
  requests = [];
  vi.stubGlobal("fetch", async (path: string, init?: RequestInit) => {
    requests.push(path);
    if (init?.method) return change(path, init);
    if (path === "/api/status") return Response.json(status);
    if (path === "/api/filter-options") return Response.json({ institutions, categories: [], accounts: [], merchants: [], isEmpty: !institutions.length });
    return data();
  });
});

afterEach(async () => {
  await act(async () => root?.unmount());
  root = undefined;
  await mutate(() => true, undefined, { revalidate: false });
  container.remove();
  await vi.advanceTimersByTimeAsync(5000); // past the time in which SWR reuses a request
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

async function mount(element: React.ReactNode) {
  await act(async () => { root = createRoot(container); root.render(element); });
  await wait(100); // SWR waits for a frame before the first request
}
const page = (
  <DataPage<{ total: number }> title="Example" path="/api/example">{(loaded) => <p>Total {loaded.total}</p>}</DataPage>
);
function button(text: string) {
  return [...document.querySelectorAll<HTMLButtonElement>("button")].find((el) => el.textContent === text)!;
}
async function wait(ms: number) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
}

describe("page states", () => {
  it("shows the data", async () => {
    await mount(page);
    expect(container.textContent).toContain("Total 1");
  });

  it("says when nothing was imported yet, without calling it an error", async () => {
    institutions = [];
    await mount(page);
    expect(container.textContent).toContain("No data yet");
    expect(container.querySelector('[role="alert"]')).toBeNull();
  });

  it("shows why a page couldn't be loaded and recovers", async () => {
    data = () => Response.json({ error: { code: "internal_error", message: "The log has the details." } }, { status: 500 });
    await mount(page);
    expect(container.querySelector('[role="alert"]')?.textContent).toContain("couldn't be loaded");
    expect(container.textContent).toContain("The log has the details.");
    expect(container.textContent).not.toContain("No data yet");
    data = () => Response.json({ total });
    await act(async () => { button("Try again").click(); });
    expect(container.textContent).toContain("Total 1");
  });

  it("says how to start the app when it doesn't answer", async () => {
    data = () => { throw new TypeError("Failed to fetch"); };
    await mount(page);
    expect(container.textContent).toContain("LedgerLift isn't running");
    expect(container.textContent).toContain("Open Terminal and run ledgerlift.");
  });
});

describe("category updates", () => {
  it("asks every second while updating, loads the new data, then stops asking", async () => {
    status = { refreshing: true, refreshes: 0, error: null };
    await mount(page);
    expect(container.textContent).toContain("Updating categories…");
    expect(container.textContent).toContain("Total 1");
    status = { refreshing: false, refreshes: 1, error: null };
    total = 2;
    await wait(1000);
    expect(container.textContent).not.toContain("Updating categories…");
    expect(container.textContent).toContain("Total 2");
    const asked = requests.length;
    await wait(10_000);
    expect(requests).toHaveLength(asked);
  });

  it("notices an update that finished before it was seen running", async () => {
    await mount(page);
    status = { refreshing: false, refreshes: 1, error: null };
    total = 2;
    await act(async () => { await mutate("/api/status"); });
    await wait(0);
    expect(container.textContent).toContain("Total 2");
  });

  it("shows why an update failed", async () => {
    status = { refreshing: false, refreshes: 1, error: "Categories couldn't be updated." };
    await mount(page);
    expect(container.querySelector('[role="alert"]')?.textContent).toContain("Categories couldn't be updated.");
    expect(container.textContent).toContain("Total 1");
  });
});

describe("rule dialogs", () => {
  const rejected = () => Response.json(
    { error: { code: "invalid_request", message: "This is not a valid regular expression: missing )" } }, { status: 400 },
  );
  const rule = {
    rule_id: 7, id: "rent", priority: 60,
    when: { description_regex: "rent", institution: "chase", account_id: 3, transaction_type: ["ach"] },
    assign: { category: "Housing" },
  };

  it("shows the reason a rule was rejected", async () => {
    change = rejected;
    await mount(<CreateRuleDialog mode={{ kind: "category-rule", initial: rule }} trigger={<button>Edit</button>} />);
    await act(async () => { button("Edit").click(); });
    await act(async () => { button("Save").click(); });
    expect(document.body.textContent).toContain("not a valid regular expression: missing )");
  });

  it("changes the edited rule in place and keeps conditions the form doesn't show", async () => {
    let body: unknown;
    change = (_, init) => { body = JSON.parse(String(init.body)); return Response.json({}); };
    await mount(<CreateRuleDialog mode={{ kind: "category-rule", initial: rule }} trigger={<button>Edit</button>} />);
    await act(async () => { button("Edit").click(); });
    await act(async () => { button("Save").click(); });
    expect(body).toEqual(rule);
  });

  async function type(label: string, value: string) {
    const field = [...document.querySelectorAll("label")].find((el) => el.textContent === label)!;
    const input = document.getElementById(field.htmlFor) as HTMLInputElement;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
  }

  it("shows what a rule covers before it can be saved, and saves what was shown", async () => {
    const sent: [string, Record<string, unknown>][] = [];
    change = (path, init) => {
      sent.push([path, JSON.parse(String(init.body))]);
      return Response.json({ priority: 91, count: 3, similar: 0, changed: 2, renamed: 3, more: 0, examples: [{ description: "TEA SHOP", category: "Dining", merchant: "Tea Shop", count: 3 }] });
    };
    await mount(<CreateRuleDialog mode={{ kind: "merchant-rule", from: { description: "TEA HOUSE 12", match: "tea", needsCategory: true } }} trigger={<button>New</button>} />);
    await act(async () => { button("New").click(); });
    expect(button("Save").disabled).toBe(true);
    await type("Merchant name", "Tea");
    await type("Category", "Dining");
    await wait(400);
    expect(document.body.textContent).toContain("covers 3 transactions. It changes the merchant name of 3 and the category of 2");
    expect(document.body.textContent).toContain("TEA SHOP (now Tea Shop, Dining)");
    await act(async () => { button("Save").click(); });
    const match = { type: "regex", pattern: "(?<!\\w)tea(?!\\w)" };
    expect(sent.at(-2)).toEqual(["/api/rules/merchants/preview", { match, merchant: "Tea", category: "Dining", group: "TEA HOUSE 12" }]);
    expect(sent.at(-1)).toEqual(["/api/rules/merchants", { id: "tea", priority: 91, match, canonical_merchant: "Tea", category: "Dining" }]);
  });

  it("gives each correction its own ID, so that none replaces another", async () => {
    const ids: string[] = [];
    change = (_, init) => { ids.push(JSON.parse(String(init.body)).id); return Response.json({}); };
    await mount(<CreateRuleDialog mode={{ kind: "category-override", initial: { pattern: "a" }, about: "a" }} trigger={<button>Set</button>} />);
    for (let i = 0; i < 2; i++) {
      await act(async () => { button("Set").click(); });
      await type("Category", "Dining");
      await act(async () => { button("Save").click(); });
      await wait(10);
    }
    expect(new Set(ids).size).toBe(2);
  });

  it("shows the reason a deletion failed", async () => {
    change = rejected;
    await mount(<ConfirmDeleteDialog endpoint="/api/rules/categories" params={{ rule_id: "7" }} title="Delete?" trigger={<button>Remove</button>} />);
    await act(async () => { button("Remove").click(); });
    await act(async () => { button("Delete").click(); });
    expect(document.body.textContent).toContain("not a valid regular expression: missing )");
  });
});

it("reads back the text that rules were made from", () => {
  for (const text of ["joe's (bar) & grill", "a.b*c", "#4417", "tea"]) {
    expect(fromWholeWords(wholeWords(text))).toBe(text);
    expect(plainText(escapeText(text))).toBe(text);
  }
  expect(plainText("whole ?foods|wfm")).toBeNull();
  expect(readable("^(?:CHECK\\ 12|A\\|B)$")).toBe("CHECK 12 or A|B");
  expect(readable("(?i)(official checks? charge|thank.*you|\\bwhole\\s+foods)")).toBe("official check(s) charge or thank … you or whole foods");
  expect(readable("a(b|c)+")).toBe("a(b|c)+");
});
