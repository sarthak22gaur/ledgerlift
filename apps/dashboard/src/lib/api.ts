import { useState } from "react";
import useSWR, { mutate, type SWRConfiguration } from "swr";
import type { NamedAccount } from "@/server/data/types";
import type { ReviewCounts } from "./navigation";
import { useView, viewHref, type View } from "./view";

export const NOT_RUNNING = "LedgerLift isn't running. Open Terminal and run `ledgerlift`.";

/** The message can be shown to the user as it is. */
export class ApiError extends Error {
  constructor(message: string, readonly notRunning = false, readonly code?: string) {
    super(message);
  }
}

const LEDGER_HEADER = "X-Ledger";
let ledger: string | null = null; // the one this page shows

/** Accept that another ledger is open now. Call after this page opened it itself. */
export function forgetLedger() {
  ledger = null;
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  let body: unknown;
  try {
    // The app refuses a change that was meant for another ledger.
    if (init.method && ledger) init = { ...init, headers: { ...init.headers, [LEDGER_HEADER]: ledger } };
    response = await fetch(path, init);
    body = await response.json();
  } catch {
    // Only something standing in for the app, such as a proxy, answers with anything but JSON.
    throw new ApiError(NOT_RUNNING, true);
  }
  const answeredBy = response.headers.get(LEDGER_HEADER);
  if (answeredBy) {
    // Another tab opened or closed the sample data, or restored a backup. Nothing here is right any more.
    if (ledger && ledger !== answeredBy) window.location.reload();
    ledger = answeredBy;
  }
  if (!response.ok) {
    const { error } = body as { error?: { message?: string; code?: string } };
    throw new ApiError(error?.message ?? `Error ${response.status}`, false, error?.code);
  }
  return body as T;
}

/** Save a file from the app, but only if it still has the ledger open that this page shows. */
export async function download(path: string): Promise<void> {
  const url = new URL(path, window.location.origin);
  if (ledger) url.searchParams.set("ledger", ledger);
  let response: Response;
  try {
    response = await fetch(url);
  } catch {
    throw new ApiError(NOT_RUNNING, true);
  }
  if (!response.ok) {
    const answeredBy = response.headers.get(LEDGER_HEADER);
    if (ledger && answeredBy && answeredBy !== ledger) window.location.reload();
    const body = await response.json().catch(() => ({})) as { error?: { message?: string } };
    throw new ApiError(body.error?.message ?? "The file couldn't be saved.");
  }
  const link = document.createElement("a");
  link.href = URL.createObjectURL(await response.blob());
  link.download = /filename="?([^";]+)/.exec(response.headers.get("Content-Disposition") ?? "")?.[1] ?? "ledgerlift";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
}

export function postJson<T>(path: string, body: unknown, method = "POST"): Promise<T> {
  return request<T>(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

/** Without a path, nothing is asked. */
export function useApi<T>(path: string | null, options?: SWRConfiguration<T, ApiError>) {
  // Earlier results stay on screen until the ones for a changed filter or page arrive.
  return useSWR<T, ApiError>(path, request, { keepPreviousData: true, ...options });
}

/** Like useApi, for what depends on whose numbers the page shows. */
export function useViewApi<T>(path: string) {
  return useApiFor<T>(path, useView());
}

export function useApiFor<T>(path: string, whose: View) {
  const key = viewHref(path, whose);
  const view = viewHref("", whose);
  const result = useSWR<T, ApiError>(key, request);
  // Earlier results may stay on screen, but never those of someone else.
  const [last, setLast] = useState<{ view: string; data: T }>();
  if (result.data !== undefined && (last?.data !== result.data || last.view !== view)) {
    setLast({ view, data: result.data });
  }
  return { data: result.data ?? (last?.view === view ? last.data : undefined), error: result.error };
}

/** Load everything on the page again, for example after a change was saved. */
export function refetchAll() {
  return mutate((key) => typeof key === "string" && key.startsWith("/api/"));
}

/** Slow work the app does one after the other, such as checking files. */
export type Job = { kind: string; done: number; total: number; name: string | null };

export type RefreshStatus = {
  refreshing: boolean;
  refreshes: number;
  error: string | null;
  job?: Job | null;
  jobs?: number; // how many have finished
  sample?: boolean; // the made-up ledger is open
};

/** What the app is doing in the background. Asks every second while there is something. */
export function useRefreshStatus() {
  return useApi<RefreshStatus>("/api/status", {
    refreshInterval: (status) => (status?.refreshing || status?.job ? 1000 : 0),
    dedupingInterval: 500, // the default would skip every other one of those requests
  });
}

/** Whether the made-up ledger is open. It has no files, so nothing can be added to it. */
export function useIsSample(): boolean {
  return !!useRefreshStatus().data?.sample;
}

export function useReviewCounts(): ReviewCounts | undefined {
  return useViewApi<ReviewCounts>("/api/review/counts").data;
}

export type FilterOptions = {
  institutions: string[];
  categories: string[];
  accounts: NamedAccount[]; // those with transactions
  merchants: string[];
  isEmpty: boolean; // the whole ledger, not only what is shown
};
