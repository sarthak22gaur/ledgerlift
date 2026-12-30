"use client";

import { usePathname, useSearchParams } from "next/navigation";
import type { Transaction } from "@/server/data/types";
import { cn } from "@/lib/utils";
import { formatCurrency } from "@/lib/currency";
import { formatDate } from "@/lib/date";
import { ownerName, usePeople } from "@/lib/people";
import { isInView, useView } from "@/lib/view";
import { Initials } from "@/components/people/initials";
import CategoryBadge from "@/components/ui/category-badge";
import Pagination from "@/components/ui/pagination";
import {
  Table,
  TableHeader,
  TableBody,
  TableHead,
  TableRow,
  TableCell,
} from "@/components/ui/table";
import ViewLink from "@/components/view-link";
import { ArrowUpDown, ArrowUp, ArrowDown } from "lucide-react";

type Column = {
  key: string;
  label: string;
  align?: "left" | "right";
  sortable?: boolean;
  width?: string; // of the rest, the description takes what is left
  wide?: boolean; // left out on phones
};

const columns: Column[] = [
  { key: "transaction_date", label: "Date", sortable: true, width: "w-[100px] sm:w-[112px]" },
  { key: "description_normalized", label: "Description", sortable: true },
  { key: "merchant_normalized", label: "Merchant", sortable: true, width: "w-[13%]", wide: true },
  { key: "category_normalized", label: "Category", sortable: true, width: "w-[17%]", wide: true },
  { key: "amount", label: "Amount", align: "right", sortable: true, width: "w-[104px]" },
  { key: "account", label: "Account", sortable: true, width: "w-[13%]", wide: true },
];

type TransactionTableProps = {
  transactions: Transaction[];
  total: number;
  page: number;
  pageSize: number;
  sortBy?: string;
  sortDir?: "asc" | "desc";
  actions?: (txn: Transaction) => React.ReactNode;
};

export default function TransactionTable({
  transactions,
  total,
  page,
  pageSize,
  sortBy,
  sortDir,
  actions,
}: TransactionTableProps) {
  const pathname = usePathname();
  const searchParams = useSearchParams();

  const people = usePeople();
  const view = useView();
  const showOwners = people.length > 1 && view.person === null;

  const sortable = sortBy != null;

  /** The category, or for a transfer with someone else in the household who that is. */
  function category({ other_account: other, category_normalized, direction }: Transaction) {
    if (!other || isInView(other.ownerId, view)) return <CategoryBadge category={category_normalized} />;
    return (
      <span className="block whitespace-normal break-words">
        {direction === "debit" ? "To" : "From"} {ownerName(people, other.ownerId)}
        <span className="block text-xs text-muted-foreground">{other.name}</span>
      </span>
    );
  }

  function buildHref(overrides: Record<string, string | number>) {
    const params = new URLSearchParams(searchParams.toString());
    for (const [k, v] of Object.entries(overrides)) {
      params.set(k, String(v));
    }
    return `${pathname}?${params.toString()}`;
  }

  function pageHref(targetPage: number) {
    return buildHref({ page: targetPage });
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
      <div className="overflow-x-auto">
      <Table className={cn("table-fixed", actions ? "sm:min-w-[900px]" : "sm:min-w-[700px]")}>
        <TableHeader>
          <TableRow>
            {columns.map((col) => (
              <TableHead key={col.key} className={cn(col.width, col.align === "right" && "text-right", col.wide && "hidden sm:table-cell")}>
                {sortable && col.sortable ? (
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
                ) : (
                  col.label
                )}
              </TableHead>
            ))}
            {actions && (
              <TableHead className="hidden w-[172px] sm:table-cell"><span className="sr-only">Actions</span></TableHead>
            )}
          </TableRow>
        </TableHeader>
        <TableBody>
          {transactions.map((txn) => (
            <TableRow key={txn.transaction_id}>
              <TableCell className="text-muted-foreground">
                {formatDate(txn.transaction_date)}
              </TableCell>
              <TableCell className="font-medium">
                <p className="line-clamp-2 whitespace-normal break-words">{txn.description_normalized || txn.description_raw}</p>
                <div className="mt-1 space-y-1.5 sm:hidden">
                  <div className="flex items-center gap-1.5">
                    {showOwners && <Initials people={people} owner={txn.account.ownerId} />}
                    {category(txn)}
                  </div>
                  {actions?.(txn)}
                </div>
              </TableCell>
              <TableCell className="hidden truncate text-muted-foreground sm:table-cell">
                {txn.merchant_normalized ?? "-"}
              </TableCell>
              <TableCell className="hidden sm:table-cell">
                {category(txn)}
              </TableCell>
              <TableCell
                className={cn(
                  "text-right font-mono tabular-nums",
                  txn.direction === "credit"
                    ? "text-emerald-700 dark:text-emerald-400"
                    : "text-red-700 dark:text-red-400"
                )}
              >
                {txn.direction === "credit" ? "+" : "-"}
                {formatCurrency(Math.abs(txn.amount))}
              </TableCell>
              <TableCell className="hidden whitespace-normal break-words text-muted-foreground sm:table-cell">
                {showOwners && <><Initials people={people} owner={txn.account.ownerId} />{" "}</>}
                {txn.account.name}
              </TableCell>
              {actions && (
                <TableCell className="hidden sm:table-cell">{actions(txn)}</TableCell>
              )}
            </TableRow>
          ))}

          {transactions.length === 0 && (
            <TableRow>
              <TableCell colSpan={actions ? 7 : 6} className="h-24 text-center text-muted-foreground">
                No transactions found.
              </TableCell>
            </TableRow>
          )}
        </TableBody>
      </Table>
      </div>

      <Pagination page={page} pageSize={pageSize} total={total} href={pageHref} />
    </div>
  );
}
