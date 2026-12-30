import useSWR, { mutate, type SWRConfiguration } from "swr";
import { formatAccount } from "./display-names";

export const NOT_RUNNING = "LedgerLift isn't running. Open Terminal and run `ledgerlift`.";

/** The message can be shown to the user as it is. */
export class ApiError extends Error {
  constructor(message: string, readonly notRunning = false) {
    super(message);
  }
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  let body: unknown;
  try {
    response = await fetch(path, init);
    body = await response.json();
  } catch {
    // Only something standing in for the app, such as a proxy, answers with anything but JSON.
    throw new ApiError(NOT_RUNNING, true);
  }
  if (!response.ok) {
    const { error } = body as { error?: { message?: string } };
    throw new ApiError(error?.message ?? `Error ${response.status}`);
  }
  return body as T;
}

export function postJson<T>(path: string, body: unknown, method = "POST"): Promise<T> {
  return request<T>(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function useApi<T>(path: string, options?: SWRConfiguration<T, ApiError>) {
  // Earlier results stay on screen until the ones for a changed filter or page arrive.
  return useSWR<T, ApiError>(path, request, { keepPreviousData: true, ...options });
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
};

/** What the app is doing in the background. Asks every second while there is something. */
export function useRefreshStatus() {
  return useApi<RefreshStatus>("/api/status", {
    refreshInterval: (status) => (status?.refreshing || status?.job ? 1000 : 0),
    dedupingInterval: 500, // the default would skip every other one of those requests
  });
}

export type FilterOptions = {
  institutions: string[];
  categories: string[];
  accounts: string[]; // institution/account
  accountNames?: Record<string, string>; // what people called them
  merchants: string[];
};

/** Returns a function that says what to call an account, given as institution/account. */
export function useAccountLabels(): (account: string) => string {
  const names = useApi<FilterOptions>("/api/filter-options").data?.accountNames;
  return (account) => names?.[account] ?? formatAccount(account);
}
