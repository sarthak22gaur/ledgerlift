"use client";

import { useSearchParams } from "next/navigation";
import DataPage from "@/components/layout/data-page";
import { cn } from "@/lib/utils";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { useAccountLabels } from "@/lib/api";
import { formatCurrency } from "@/lib/currency";
import { formatInstitution, formatAccountType } from "@/lib/display-names";
import type { AccountSummary } from "@/server/data/types";

export default function AccountsPage() {
  const searchParams = useSearchParams();
  const accountLabel = useAccountLabels();

  return (
    <DataPage<AccountSummary[]> title="Accounts" path={`/api/accounts?${searchParams}`}>
      {(accounts) => (
        <div className="space-y-4">
          {accounts.length === 0 ? (
            <div className="text-center text-muted-foreground py-12">
              No accounts found.
            </div>
          ) : (
            <div className="overflow-x-auto">
              <p className="mb-3 text-xs text-muted-foreground">
                Income and Expenses exclude matched internal transfers between your tracked
                accounts. Credit cards additionally exclude payments received from a linked
                bank account. Unmatched transfers (e.g. wires to/from external accounts
                we don&apos;t track, Zelle to other people) still count as real flows.
              </p>
              <Table className="table-fixed min-w-[750px]">
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-[22%]">Institution</TableHead>
                    <TableHead className="w-[18%]">Account</TableHead>
                    <TableHead className="w-[12%]">Type</TableHead>
                    <TableHead className="w-[10%] text-right">Transactions</TableHead>
                    <TableHead className="w-[14%] text-right">Income</TableHead>
                    <TableHead className="w-[14%] text-right">Expenses</TableHead>
                    <TableHead className="w-[10%] text-right">Net Flow</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {accounts.map((acct) => {
                    const net = acct.total_income - acct.total_expenses;
                    return (
                      <TableRow key={acct.id}>
                        <TableCell className="font-medium">
                          {formatInstitution(acct.institution)}
                        </TableCell>
                        <TableCell className="whitespace-normal break-words">
                          {accountLabel(`${acct.institution}/${acct.account_name}`)}
                        </TableCell>
                        <TableCell>
                          <Badge variant="secondary">
                            {formatAccountType(acct.account_type)}
                          </Badge>
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {acct.transaction_count.toLocaleString()}
                        </TableCell>
                        <TableCell className="text-right font-mono tabular-nums text-emerald-600 dark:text-emerald-400">
                          {formatCurrency(acct.total_income)}
                        </TableCell>
                        <TableCell className="text-right font-mono tabular-nums text-red-600 dark:text-red-400">
                          {formatCurrency(acct.total_expenses)}
                        </TableCell>
                        <TableCell
                          className={cn(
                            "text-right font-mono tabular-nums font-medium",
                            net >= 0
                              ? "text-emerald-600 dark:text-emerald-400"
                              : "text-red-600 dark:text-red-400"
                          )}
                        >
                          {formatCurrency(net)}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
          )}
        </div>
      )}
    </DataPage>
  );
}
