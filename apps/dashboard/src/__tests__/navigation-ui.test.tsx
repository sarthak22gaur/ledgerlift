// @vitest-environment jsdom

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { mutate } from "swr";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import HomePage from "@/app/page";
import DateRangeSlider from "@/components/dashboard/date-range-slider";
import FilterBar from "@/components/filters/filter-bar";
import Sidebar from "@/components/layout/sidebar";
import { download, forgetLedger, postJson, request } from "@/lib/api";
import { monthRanges } from "@/lib/months";
import { locate } from "@/lib/navigation";

let search = "";
const push = vi.fn((url: string) => { search = url.split("?")[1] ?? ""; });
vi.mock("next/navigation", () => ({
  usePathname: () => "/transactions/",
  useRouter: () => ({ push }),
  useSearchParams: () => new URLSearchParams(search),
}));

let root: Root | undefined;
let container: HTMLDivElement;

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  container = document.createElement("div");
  document.body.append(container);
  search = "";
  push.mockClear();
  forgetLedger();
});

afterEach(async () => {
  await act(async () => root?.unmount());
  root = undefined;
  await mutate(() => true, undefined, { revalidate: false });
  container.remove();
  vi.unstubAllGlobals();
});

async function render(element: React.ReactNode) {
  await act(async () => { root ??= createRoot(container); root.render(element); });
}

describe("sections", () => {
  it.each([
    ["/", "Home", "Home"], ["/monthly/", "Spending", "Month"], ["/calendar", "Spending", "Calendar"],
    ["/statements/", "Statements", "Statements"], ["/accounts/", "Statements", "Accounts"],
    ["/review/unresolved/", "Review", "Uncategorized"], ["/rules/", "Settings", "Rules"],
    ["/settings/", "Settings", "Data"], ["/settings/people/", "Settings", "People"], ["/settings/backup/", "Settings", "Backup"],
  ])("%s belongs to %s, %s", (path, section, page) => {
    const found = locate(path);
    expect([found.section?.label, found.page?.label]).toEqual([section, page]);
  });
});

it("joins missing months across years, newest first", () => {
  expect(monthRanges(["2025-01", "2024-12", "2025-06"])).toEqual(["Jun 2025", "Dec 2024 – Jan 2025"]);
});

describe("filters follow the address", () => {
  const box = () => container.querySelector<HTMLInputElement>('input[aria-label="Search"]')!;

  it("empties the boxes on Clear, also of text that wasn't applied", async () => {
    vi.stubGlobal("fetch", async () => Response.json({}));
    search = "search=coffee&minAmount=5";
    await render(<FilterBar />);
    expect(box().value).toBe("coffee");
    container.querySelector<HTMLInputElement>('input[aria-label="Maximum amount"]')!.value = "9";
    const clear = [...container.querySelectorAll("button")].find((button) => button.textContent?.includes("Clear"))!;
    await act(async () => { clear.click(); });
    await render(<FilterBar />);
    expect(push).toHaveBeenLastCalledWith("/transactions/");
    expect([...container.querySelectorAll("input")].map((input) => input.value).join("")).toBe("");
  });

  it("moves the date slider when the range changes elsewhere", async () => {
    const slider = () => <DateRangeSlider minDate="2025-01-05" maxDate="2025-12-20" />;
    await render(slider());
    expect(container.textContent).toContain("Jan 2025—Dec 2025");
    search = "startDate=2025-03-01&endDate=2025-04-30";
    await render(slider());
    expect(container.textContent).toContain("Mar 2025—Apr 2025");
  });
});

it("says which ledger a change is for", async () => {
  const sent: (string | null)[] = [];
  vi.stubGlobal("fetch", async (_: string, init?: RequestInit) => {
    sent.push(new Headers(init?.headers).get("X-Ledger"));
    return Response.json({}, { headers: { "X-Ledger": "own-1" } });
  });
  await request("/api/rules");
  await postJson("/api/rules/counterparties", { name: "x" });
  expect(sent).toEqual([null, "own-1"]);
});

describe("home", () => {
  function serve(answers: Record<string, unknown>) {
    vi.stubGlobal("fetch", async (path: string) => {
      const [name] = path.split("?");
      return Response.json(answers[name] ?? {});
    });
  }
  const none = {
    "/api/status": { refreshing: false, refreshes: 0, error: null, job: null, jobs: 0, sample: false },
    "/api/filter-options": { institutions: [], accounts: [], categories: [], merchants: [], isEmpty: true },
    "/api/imports": { items: [] },
    "/api/people": [{ id: 1, name: "Me", statement_names: [], accounts: 0 }],
    "/api/rules/accounts": { accounts: [], kinds: [] },
  };
  async function open() {
    await render(<HomePage />);
    await act(async () => { await mutate(() => true); });
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
  }

  it("welcomes someone without data, and offers only what works here", async () => {
    serve({ ...none, "/api/info": { replace_blocked: null } });
    await open();
    expect(container.textContent).toContain("Welcome to LedgerLift");
    expect(container.textContent).toContain("Bring over a ledger");
    serve({ ...none, "/api/info": { replace_blocked: "Your ledger is in a folder you chose yourself." } });
    await act(async () => { await mutate(() => true); });
    expect(container.textContent).not.toContain("Bring over a ledger");
    expect(container.textContent).toContain("Try sample data");
  });
});

it("puts only what the user has to settle on the badge, with a link to it", async () => {
  vi.stubGlobal("fetch", async () => Response.json({ categorization: 40, unresolved: 3, transfers: 7 }));
  await render(<Sidebar />);
  await act(async () => { await mutate(() => true); });
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });
  const review = [...container.querySelectorAll("a")].find((link) => link.textContent?.startsWith("Review"))!;
  expect(review.textContent).toBe("Review3 without a category");
  expect(review.getAttribute("href")).toBe("/review/unresolved");
});

it("downloads only from the ledger this page shows, and says why it can't", async () => {
  const asked: string[] = [];
  vi.stubGlobal("fetch", async (url: string | URL) => {
    asked.push(String(url));
    if (asked.length === 1) return Response.json({}, { headers: { "X-Ledger": "own-1" } });
    return Response.json({ error: { message: "Nothing was saved." } }, { status: 409, headers: { "X-Ledger": "own-1" } });
  });
  await request("/api/rules");
  await expect(download("/api/export?format=csv")).rejects.toThrow("Nothing was saved.");
  expect(new URL(asked[1]).searchParams.get("ledger")).toBe("own-1");
});
