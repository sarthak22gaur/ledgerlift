import { formatCurrency } from "./currency";
import { filtersToSearchParams } from "./filters";

/** How a statement's balances compare with its transactions. `matches` is null when they can't be compared. */
export type BalanceCheck = { matches: boolean; discrepancy: number } | { matches: null; reason: string };

export type Purchase = {
  date: string;
  description: string;
  amount: number;
  reference: string | null;
  override?: string; // what the user chose for it
};

/** Purchases that may be the same. `override` asks which of the user's own changes to keep. */
export type Question = {
  id: string;
  kind: "same" | "override";
  pairs: { file: Purchase; ledger: Purchase }[];
};

export type Answers = Record<string, string>;

export type NamedAccount = { institution: string; account: string; name: string | null };

export type ImportState =
  | "checking" | "ready" | "needs_answer" | "needs_account" | "duplicate" | "overlap"
  | "unsupported" | "unreadable" | "kept_previous" | "imported";

/** A file that is being added. Which details it has depends on its state. */
export type ImportItem = {
  id: string;
  name: string;
  state: ImportState;
  changed: boolean; // what it would add did, since the user looked at it
  alone: boolean; // it is shown without the other files that wait
  message?: string;
  added_on?: string;
  period?: { start: string | null; end: string };
  transactions?: number;
  account?: NamedAccount & { is_new?: boolean };
  numbers?: string[]; // the last digits of the account's number
  new_numbers?: string[]; // those that the account didn't have so far
  accounts?: NamedAccount[]; // it could belong to
  new_accounts?: { statement_type: string; label: string; name: string }[];
  balance?: BalanceCheck;
  counts?: { total: number; new: number; already: number; missing: number };
  matched?: Purchase[]; // already in the ledger
  questions?: Question[];
};

export type Statement = {
  file_hash: string;
  relative_path: string;
  institution: string;
  account_name: string;
  parse_error: string | null;
  statement_id: string | null;
  statement_start_date: string | null;
  statement_end_date: string | null;
  transaction_count: number;
  balance_check: BalanceCheck | null;
  wrong_dates: boolean; // some can have a wrong year, which reading it again corrects
};

/** Which months of an account have a statement. Months are given as "2025-11". */
export type Coverage = {
  institution: string;
  account_name: string;
  covered_months: string[];
  missing_months: string[]; // only finished ones
};

export type Repeats = {
  institution: string;
  account: string;
  files: number;
  repeated: Purchase[];
  questions: Question[];
  unlinked: { id: string; name: string }[]; // files to read again before they can be compared
};

export function count(n: number, noun: string): string {
  return `${n.toLocaleString("en-US")} ${noun}${n === 1 ? "" : "s"}`;
}

export function balanceText(balance: BalanceCheck): string {
  if (balance.matches === null) return "Can't be checked";
  return balance.matches ? "Matches" : `Off by ${formatCurrency(Math.abs(balance.discrepancy))}`;
}

/** Say what a file adds. Only files that share days with an earlier one repeat anything. */
export function countsText({ state, counts, transactions = 0 }: ImportItem): string {
  if (!counts) return count(transactions, "transaction");
  if (state === "imported") {
    return `${counts.new.toLocaleString("en-US")} added${counts.already ? `, ${counts.already.toLocaleString("en-US")} already in your ledger` : ""}`;
  }
  if (!counts.already) return count(counts.total, "transaction");
  return `${counts.total.toLocaleString("en-US")} in this file: ${counts.already.toLocaleString("en-US")} already in your ledger, ${counts.new.toLocaleString("en-US")} new`;
}

/** Say how the whole list is doing, for people who don't watch each file. */
export function progressText(items: ImportItem[], importing: boolean, reading: string | null): string {
  if (reading) return `${importing ? "Importing" : "Checking"} ${reading}…`;
  const number = (...states: ImportState[]) => items.filter((item) => states.includes(item.state)).length;
  const parts = [
    [number("checking"), "being checked"],
    [number("imported"), "imported"],
    [number("ready"), "ready to import"],
    [number("needs_answer", "needs_account"), "waiting for your answer"],
    [number("duplicate", "overlap"), "already covered"],
    [number("unsupported", "unreadable", "kept_previous"), "not imported"],
  ] as const;
  return parts.filter(([n]) => n > 0).map(([n, text]) => `${n} ${text}`).join(" · ");
}

/** The transactions of an account in a file's period. */
export function transactionsUrl(account: NamedAccount, period?: ImportItem["period"]): string {
  return `/transactions?${filtersToSearchParams({
    accounts: [`${account.institution}/${account.account}`],
    ...(period?.start ? { startDate: period.start, endDate: period.end } : {}),
  })}`;
}
