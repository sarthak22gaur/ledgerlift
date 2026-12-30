"use client";

import FilterBar from "@/components/filters/filter-bar";
import { usePeople } from "@/lib/people";
import { useView } from "@/lib/view";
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
  const several = usePeople().length > 1;
  const { person } = useView();
  return (
    <FilterBar institutions={institutions} accounts={accounts} categories={categories} householdTransfers={several && person !== null} />
  );
}
