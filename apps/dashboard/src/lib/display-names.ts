// Human-friendly display names for institutions and kinds of account.

import type { NamedAccount } from "@/server/data/types";

const INSTITUTION_NAMES: Record<string, string> = {
  chase: "Chase",
  amex: "American Express",
  capitalone: "Capital One",
  sofi: "SoFi",
  wealthfront: "Wealthfront",
  deserve: "Deserve",
};

const ACCOUNT_TYPE_NAMES: Record<string, string> = {
  checking: "Checking",
  credit: "Credit Card",
  bank: "Bank",
  cash: "Cash",
  cash_greendot: "Cash",
  savings: "Savings",
};

export function formatInstitution(raw: string): string {
  return INSTITUTION_NAMES[raw] ?? raw.charAt(0).toUpperCase() + raw.slice(1);
}

/** What to call an account that is only known by its ID, as in a filter. */
export function accountName(accounts: NamedAccount[], id: number): string {
  return accounts.find((account) => account.id === id)?.name ?? "Unknown account";
}

export function formatAccountType(raw: string): string {
  return ACCOUNT_TYPE_NAMES[raw] ?? raw.charAt(0).toUpperCase() + raw.slice(1);
}
