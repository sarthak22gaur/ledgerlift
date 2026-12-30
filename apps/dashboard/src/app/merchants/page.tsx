"use client";

import { useSearchParams } from "next/navigation";
import DataPage from "@/components/layout/data-page";
import type { MerchantSummary, PaginatedResult } from "@/server/data/types";
import MerchantsTable from "./merchants-table";

export default function MerchantsPage() {
  const searchParams = useSearchParams();
  const sortBy = searchParams.get("sortBy") ?? "amount";
  const sortDir = searchParams.get("sortDir") === "asc" ? "asc" : "desc";

  return (
    <DataPage<PaginatedResult<MerchantSummary>> title="Merchants" path={`/api/merchants?${searchParams}`}>
      {(result) => (
        <div className="space-y-6">
          <MerchantsTable
            merchants={result.data}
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
