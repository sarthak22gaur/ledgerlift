"use client";

import FilterBar from "@/components/filters/filter-bar";

interface TransactionsClientProps {
  institutions: string[];
  accounts: string[];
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
