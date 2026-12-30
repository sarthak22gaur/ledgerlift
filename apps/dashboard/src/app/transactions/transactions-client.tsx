"use client";

import FilterBar from "@/components/filters/filter-bar";
import type { NamedAccount } from "@/server/data/types";

interface TransactionsClientProps {
  institutions: string[];
  accounts: NamedAccount[];
  categories: string[];
}

export default function TransactionsClient({
  institutions,
  accounts,
  categories,
}: TransactionsClientProps) {
  return (
    <FilterBar institutions={institutions} accounts={accounts} categories={categories} />
  );
}
