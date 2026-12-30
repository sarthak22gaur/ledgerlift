"use client";

import { usePathname, useSearchParams } from "next/navigation";
import { cn } from "@/lib/utils";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import CategoryBadge from "@/components/ui/category-badge";
import Pagination from "@/components/ui/pagination";
import ViewLink from "@/components/view-link";
import { ArrowUpDown, ArrowUp, ArrowDown } from "lucide-react";
import { formatCurrency } from "@/lib/currency";
import type { MerchantSummary } from "@/server/data/types";

type MerchantsTableProps = {
  merchants: MerchantSummary[];
  total: number;
  page: number;
  pageSize: number;
  sortBy: string;
  sortDir: "asc" | "desc";
};

type Column = {
  key: string;
  label: string;
  align?: "left" | "right";
  width: string;
};

const columns: Column[] = [
  { key: "merchant", label: "Merchant", width: "sm:w-[35%]" },
  { key: "category", label: "Category", width: "sm:w-[25%]" },
  { key: "amount", label: "Total Spend", align: "right", width: "sm:w-[22%]" },
  { key: "count", label: "Transactions", align: "right", width: "sm:w-[18%]" },
];

export default function MerchantsTable({
  merchants,
  total,
  page,
  pageSize,
  sortBy,
  sortDir,
}: MerchantsTableProps) {
  const pathname = usePathname();
  const searchParams = useSearchParams();

  function buildHref(overrides: Record<string, string | number>) {
    const params = new URLSearchParams(searchParams.toString());
    for (const [k, v] of Object.entries(overrides)) {
      params.set(k, String(v));
    }
    return `${pathname}?${params.toString()}`;
  }

  function sortHref(column: string) {
    if (sortBy === column) {
      return buildHref({ sortBy: column, sortDir: sortDir === "asc" ? "desc" : "asc", page: 1 });
    }
    return buildHref({ sortBy: column, sortDir: "desc", page: 1 });
  }

  function SortIcon({ column }: { column: string }) {
    if (sortBy !== column) return <ArrowUpDown className="size-3 text-muted-foreground/50" />;
    return sortDir === "asc"
      ? <ArrowUp className="size-3" />
      : <ArrowDown className="size-3" />;
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <p className="text-sm text-muted-foreground">
          {total.toLocaleString()} merchants
        </p>
      </div>

      <div className="overflow-x-auto">
      <Table className="table-fixed sm:min-w-[600px]">
        <TableHeader>
          <TableRow>
            {columns.map((col) => (
              <TableHead key={col.key} className={cn(col.width, col.align === "right" && "text-right", col.key === "category" && "hidden sm:table-cell")}>
                <ViewLink
                  href={sortHref(col.key)}
                  className={cn(
                    "inline-flex items-center gap-1 hover:text-foreground transition-colors",
                    col.align === "right" && "justify-end"
                  )}
                >
                  {col.label}
                  <SortIcon column={col.key} />
                </ViewLink>
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {merchants.length === 0 ? (
            <TableRow>
              <TableCell colSpan={4} className="h-24 text-center text-muted-foreground">
                No merchants found.
              </TableCell>
            </TableRow>
          ) : (
            merchants.map((m) => (
              <TableRow key={m.merchant}>
                <TableCell className="truncate font-medium">{m.merchant}</TableCell>
                <TableCell className="hidden sm:table-cell">
                  {m.category ? (
                    <CategoryBadge category={m.category} />
                  ) : (
                    <span className="text-muted-foreground">--</span>
                  )}
                </TableCell>
                <TableCell className="text-right font-mono tabular-nums">
                  {formatCurrency(Math.abs(m.amount))}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {m.count.toLocaleString()}
                </TableCell>
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
      </div>

      <Pagination page={page} pageSize={pageSize} total={total} href={(target) => buildHref({ page: target })} />
    </div>
  );
}
