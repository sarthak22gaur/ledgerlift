"use client";

import { useSearchParams } from "next/navigation";
import { useApi, type FilterOptions } from "@/lib/api";
import DataPage from "@/components/layout/data-page";
import type { CategorizationReviewRow, PaginatedResult } from "@/server/data/types";
import FilterBar from "@/components/filters/filter-bar";
import CategorizationReviewList from "./review-list";

export default function CategorizationPage() {
  const searchParams = useSearchParams();
  // Any category of the household can be chosen, not only those of the person shown.
  const categories = useApi<FilterOptions>("/api/filter-options").data?.categories;

  return (
    <DataPage<PaginatedResult<CategorizationReviewRow>> title="Review" path={`/api/review/categorization?${searchParams}`}>
      {(result, options) => (
        <div className="space-y-6">
          <div className="rounded-lg border bg-muted/40 p-4 text-sm text-muted-foreground">
            <h2 className="mb-1 font-medium text-foreground">A second look, if you like</h2>
            <p>
              These transactions have a category, but LedgerLift isn&apos;t sure about it. Most will be right.
              What you confirm or change here counts only for that transaction.
            </p>
          </div>
          <FilterBar institutions={options.institutions} categories={options.categories} />
          <CategorizationReviewList
            transactions={result.data}
            total={result.total}
            page={result.page}
            pageSize={result.pageSize}
            categories={categories ?? options.categories}
          />
        </div>
      )}
    </DataPage>
  );
}
