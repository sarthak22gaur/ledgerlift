"use client";

import { useSearchParams } from "next/navigation";
import DataPage from "@/components/layout/data-page";
import { AccountsEditor, type AccountsData } from "@/components/statements/accounts-editor";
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
import { useApi } from "@/lib/api";
import { formatCurrency } from "@/lib/currency";
import { formatInstitution, formatAccountType } from "@/lib/display-names";
import type { AccountSummary } from "@/server/data/types";

export default function AccountsPage() {
  const searchParams = useSearchParams();
  // Read here and not only below: a page isn't rendered again for a field it never read.
  const { data: editable, error } = useApi<AccountsData>("/api/rules/accounts");

  return (
    <DataPage<AccountSummary[]> title="Statements" path={`/api/accounts?${searchParams}`} worksWithoutTransactions>
      {(accounts) => (
        <div className="mx-auto max-w-5xl space-y-8">
          {error && <p role="alert" className="text-sm text-destructive">{error.message}</p>}
          {editable && <AccountsEditor {...editable} />}
          {accounts.length > 0 && (
            <section aria-labelledby="flows-heading" className="overflow-x-auto">
              <h2 id="flows-heading" className="mb-1 text-base font-semibold">Money in and out</h2>
              <p className="mb-3 text-xs text-muted-foreground">
                Transfers and card payments between the accounts you added are left out. Money sent
                to other people or accounts counts.
              </p>
              <Table className="table-fixed min-w-[750px]">
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-[22%]">Bank</TableHead>
                    <TableHead className="w-[18%]">Account</TableHead>
                    <TableHead className="w-[12%]">Type</TableHead>
                    <TableHead className="w-[10%] text-right">Transactions</TableHead>
                    <TableHead className="w-[14%] text-right">Income</TableHead>
                    <TableHead className="w-[14%] text-right">Expenses</TableHead>
                    <TableHead className="w-[10%] text-right">Left over</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {accounts.map((acct) => {
                    const net = acct.total_income - acct.total_expenses;
                    return (
                      <TableRow key={`${acct.account.id} ${acct.account_type}`}>
                        <TableCell className="font-medium">
                          {formatInstitution(acct.account.institution)}
                        </TableCell>
                        <TableCell className="whitespace-normal break-words">
                          {acct.account.name}
                        </TableCell>
                        <TableCell>
                          <Badge variant="secondary">
                            {formatAccountType(acct.account_type)}
                          </Badge>
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {acct.transaction_count.toLocaleString()}
                        </TableCell>
                        <TableCell className="text-right font-mono tabular-nums text-emerald-700 dark:text-emerald-400">
                          {formatCurrency(acct.total_income)}
                        </TableCell>
                        <TableCell className="text-right font-mono tabular-nums text-red-700 dark:text-red-400">
                          {formatCurrency(acct.total_expenses)}
                        </TableCell>
                        <TableCell
                          className={cn(
                            "text-right font-mono tabular-nums font-medium",
                            net >= 0
                              ? "text-emerald-700 dark:text-emerald-400"
                              : "text-red-700 dark:text-red-400"
                          )}
                        >
                          {formatCurrency(net)}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </section>
          )}
        </div>
      )}
    </DataPage>
  );
}
