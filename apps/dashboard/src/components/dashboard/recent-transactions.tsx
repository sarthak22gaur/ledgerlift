import type { Transaction } from "@/server/data/types";
import { cn } from "@/lib/utils";
import { formatCurrency } from "@/lib/currency";
import { formatDate } from "@/lib/date";
import {
  Card,
  CardHeader,
  CardTitle,
  CardAction,
  CardContent,
} from "@/components/ui/card";
import {
  Table,
  TableHeader,
  TableBody,
  TableHead,
  TableRow,
  TableCell,
} from "@/components/ui/table";
import { Button } from "@/components/ui/button";
import ViewLink from "@/components/view-link";
import { ArrowRight } from "lucide-react";

type RecentTransactionsProps = {
  transactions: Transaction[];
};

export default function RecentTransactions({ transactions }: RecentTransactionsProps) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Recent Transactions</CardTitle>
        <CardAction>
          <ViewLink href="/transactions">
            <Button variant="ghost" size="sm" className="gap-1 text-xs">
              View all
              <ArrowRight className="size-3" />
            </Button>
          </ViewLink>
        </CardAction>
      </CardHeader>
      <CardContent>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Date</TableHead>
              <TableHead>Description</TableHead>
              <TableHead className="text-right">Amount</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {transactions.slice(0, 10).map((txn) => (
              <TableRow key={txn.transaction_id}>
                <TableCell className="text-muted-foreground">
                  {formatDate(txn.transaction_date)}
                </TableCell>
                <TableCell className="max-w-[240px] truncate font-medium">
                  {txn.description_normalized || txn.description_raw}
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
              </TableRow>
            ))}

            {transactions.length === 0 && (
              <TableRow>
                <TableCell colSpan={3} className="h-16 text-center text-muted-foreground">
                  No transactions yet.
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  );
}
