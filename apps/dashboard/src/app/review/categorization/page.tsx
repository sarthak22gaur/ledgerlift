"use client";

import { useSearchParams } from "next/navigation";
import DataPage from "@/components/layout/data-page";
import type { CategorizationReviewRow, PaginatedResult } from "@/server/data/types";
import FilterBar from "@/components/filters/filter-bar";
import CategorizationReviewList from "./review-list";

export default function CategorizationPage() {
  const searchParams = useSearchParams();

  return (
    <DataPage<PaginatedResult<CategorizationReviewRow>> title="Categorization" path={`/api/review/categorization?${searchParams}`}>
      {(result, options) => (
        <div className="space-y-6">
          <div className="rounded-lg border bg-muted/40 p-4 text-sm text-muted-foreground">
            <h2 className="mb-1 font-medium text-foreground">A second look at categorized transactions</h2>
            <p>
              These transactions are worth reviewing because of their retailer, mapping, or amount.
              The signals do not establish a category error. Transactions with more signals appear first;
              amounts are ranked within each currency.
            </p>
            <p className="mt-2">
              Confirming or changing a category saves a choice for that transaction only.
              Categories and totals update by themselves after each choice.
            </p>
          </div>
          <FilterBar institutions={options.institutions} categories={options.categories} />
          <CategorizationReviewList
            transactions={result.data}
            total={result.total}
            page={result.page}
            pageSize={result.pageSize}
            categories={options.categories}
          />
        </div>
      )}
    </DataPage>
  );
}
