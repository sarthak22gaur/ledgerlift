import { z } from "zod";
import type { NamedAccount } from "@/server/data/types";

export const filterSchema = z.object({
  startDate: z.string().optional(),
  endDate: z.string().optional(),
  institutions: z.array(z.string()).optional(),
  accounts: z.array(z.coerce.number().int().nonnegative()).optional(),
  categories: z.array(z.string()).optional(),
  merchants: z.array(z.string()).optional(),
  direction: z.enum(["debit", "credit"]).optional(),
  minAmount: z.coerce.number().nonnegative().optional(),
  maxAmount: z.coerce.number().nonnegative().optional(),
  search: z.string().optional(),
  uncategorizedOnly: z.coerce.boolean().optional(),
  transferCandidatesOnly: z.coerce.boolean().optional(),
  householdTransfersOnly: z.coerce.boolean().optional(),
});

// The API validates rule changes. These are the shapes it takes and returns.

export type MerchantRuleEntry = {
  rule_id?: number;
  id: string;
  priority: number;
  match: { type: "regex" | "contains" | "prefix" | "exact"; pattern: string };
  canonical_merchant: string;
  category?: string;
  subcategory?: string;
};

export type CategoryRuleEntry = {
  rule_id?: number;
  id: string;
  priority: number;
  when: {
    merchant_normalized?: string[];
    description_regex?: string;
    transaction_type?: string[];
    direction?: "debit" | "credit";
    institution?: string;
    account_id?: number;
  };
  assign: { category: string; subcategory?: string; confidence?: number };
};

export type MerchantRuleWithSource = MerchantRuleEntry & { rule_id: number; source: "base" | "user" };
export type CategoryRuleWithSource = CategoryRuleEntry & { rule_id: number; source: "base" | "user" };

export type OverrideEntry = {
  id: string;
  pattern?: string;
  transaction_id?: string;
  merchant?: string;
  category?: string;
  subcategory?: string;
};

/** Without `id`, a new one of that type is added. */
export type AccountEntry = {
  id?: number;
  owner_id?: number | null; // of a new account, if there are several people. Null: shared
  statement_type?: string;
  display_name?: string;
  numbers: string[];
  opened_date?: string;
  closed_date?: string;
};

export type Account = Omit<AccountEntry, "owner_id"> & NamedAccount & {
  statements: number;
  savings_of?: number; // the account whose statements have this one too
};

/** One ID per transaction, so that a later choice of its category replaces the earlier one on every screen. */
export function categoryChoiceId(transactionId: string): string {
  return `category-review:${transactionId}`;
}
