"use client";

import { useSearchParams } from "next/navigation";
import DataPage from "@/components/layout/data-page";
import type { PaginatedResult, Transaction } from "@/server/data/types";
import TransactionsTable from "./transactions-table";
import TransactionsClient from "./transactions-client";

export default function TransactionsPage() {
  const searchParams = useSearchParams();
  const sortBy = searchParams.get("sortBy") ?? "transaction_date";
  const sortDir = searchParams.get("sortDir") === "asc" ? "asc" : "desc";

  return (
    <DataPage<PaginatedResult<Transaction>> title="Transactions" path={`/api/transactions?${searchParams}`}>
      {(result, options) => (
        <div className="space-y-6">
          <TransactionsClient
            institutions={options.institutions}
            accounts={options.accounts}
            categories={options.categories}
          />
          <TransactionsTable
            transactions={result.data}
            total={result.total}
            page={result.page}
            pageSize={result.pageSize}
            sortBy={sortBy}
            sortDir={sortDir}
          />
        </div>
      )}
    </DataPage>
  );
}
