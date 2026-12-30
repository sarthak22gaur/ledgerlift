"use client";

import { useSearchParams } from "next/navigation";
import DataPage from "@/components/layout/data-page";
import CategoryChart from "@/components/charts/category-chart";
import CategoryFrequencyChart from "@/components/charts/category-frequency-chart";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import CategoryBadge from "@/components/ui/category-badge";
import { getCategoryColor } from "@/lib/category-colors";
import { formatCurrency } from "@/lib/currency";
import type { CategoryBreakdown } from "@/server/data/types";

export default function CategoriesPage() {
  const searchParams = useSearchParams();

  return (
    <DataPage<CategoryBreakdown[]> title="Spending" path={`/api/categories?${searchParams}`}>
      {(categories) => {
        const maxAmount = Math.max(...categories.map((c) => Math.abs(c.amount)), 1);
        return (
          <div className="space-y-6">
            <div className="grid gap-6 lg:grid-cols-2">
              <CategoryChart data={categories} />
              <CategoryFrequencyChart data={categories} />
            </div>

            <div className="overflow-x-auto">
              <Table className="sm:min-w-[600px]">
                <TableHeader>
                  <TableRow>
                    <TableHead>Category</TableHead>
                    <TableHead className="text-right">Amount</TableHead>
                    <TableHead className="hidden text-right sm:table-cell">Transactions</TableHead>
                    <TableHead className="hidden w-[200px] sm:table-cell">Share</TableHead>
                    <TableHead className="text-right">%</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {categories.length === 0 ? (
                    <TableRow>
                      <TableCell colSpan={5} className="text-center text-muted-foreground">
                        No categories found.
                      </TableCell>
                    </TableRow>
                  ) : (
                    categories.map((cat) => {
                      const color = getCategoryColor(cat.category);
                      return (
                        <TableRow key={cat.category}>
                          <TableCell>
                            <CategoryBadge category={cat.category} />
                          </TableCell>
                          <TableCell className="text-right font-mono tabular-nums">
                            {formatCurrency(Math.abs(cat.amount))}
                          </TableCell>
                          <TableCell className="hidden text-right tabular-nums sm:table-cell">
                            {cat.count.toLocaleString()}
                          </TableCell>
                          <TableCell className="hidden sm:table-cell">
                            <div className="flex items-center gap-2">
                              <div className="h-2 flex-1 rounded-full bg-muted">
                                <div
                                  className={`h-2 rounded-full ${color.dot}`}
                                  style={{
                                    width: `${(Math.abs(cat.amount) / maxAmount) * 100}%`,
                                  }}
                                />
                              </div>
                            </div>
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {cat.percentage.toFixed(1)}%
                          </TableCell>
                        </TableRow>
                      );
                    })
                  )}
                </TableBody>
              </Table>
            </div>
          </div>
        );
      }}
    </DataPage>
  );
}
