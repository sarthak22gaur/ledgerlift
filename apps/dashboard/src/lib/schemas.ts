import { z } from "zod";

export const filterSchema = z.object({
  startDate: z.string().optional(),
  endDate: z.string().optional(),
  institutions: z.array(z.string()).optional(),
  accounts: z.array(z.string()).optional(),
  categories: z.array(z.string()).optional(),
  merchants: z.array(z.string()).optional(),
  direction: z.enum(["debit", "credit"]).optional(),
  minAmount: z.coerce.number().nonnegative().optional(),
  maxAmount: z.coerce.number().nonnegative().optional(),
  search: z.string().optional(),
  uncategorizedOnly: z.coerce.boolean().optional(),
  transferCandidatesOnly: z.coerce.boolean().optional(),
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
    account_name?: string;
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

export type AccountMappingEntry = {
  last4?: string;
  institution: string;
  account: string;
  opened_date?: string;
  closed_date?: string;
};
