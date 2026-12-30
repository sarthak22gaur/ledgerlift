"use client";

import { useSearchParams } from "next/navigation";
import DataPage from "@/components/layout/data-page";
import type { PaginatedResult, Transaction } from "@/server/data/types";
import UnresolvedTable from "./unresolved-table";

export default function UnresolvedPage() {
  const searchParams = useSearchParams();

  return (
    <DataPage<PaginatedResult<Transaction>> title="Unresolved Transactions" path={`/api/review/unresolved?${searchParams}`}>
      {(result) => (
        <div className="space-y-6">
          <div className="rounded-lg border bg-muted/50 p-4 text-sm text-muted-foreground">
            Transactions without a confirmed category or merchant mapping.
          </div>
          <UnresolvedTable
            transactions={result.data}
            total={result.total}
            page={result.page}
            pageSize={result.pageSize}
          />
        </div>
      )}
    </DataPage>
  );
}
