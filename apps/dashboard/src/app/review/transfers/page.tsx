"use client";

import { useSearchParams } from "next/navigation";
import DataPage from "@/components/layout/data-page";
import { formatCurrency } from "@/lib/currency";
import { formatDate } from "@/lib/date";
import { count } from "@/lib/statements";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Table,
  TableHeader,
  TableBody,
  TableHead,
  TableRow,
  TableCell,
} from "@/components/ui/table";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import { ArrowRightLeft, CircleAlert } from "lucide-react";
import TransactionTable from "@/components/transactions/transaction-table";
import { LinkTransferButton, UndoTransferButton } from "@/components/transactions/transfer-dialogs";
import type { TransferReview } from "@/server/data/types";
import PossibleTransfers from "./possible-transfers";

/** The bank of one side can have booked it some days later. */
function dayGap(first: string, second: string): string {
  const days = Math.abs(Math.round((new Date(second).getTime() - new Date(first).getTime()) / 86400000));
  return `(${count(days, "day")} apart)`;
}

export default function TransfersPage() {
  const searchParams = useSearchParams();

  return (
    <DataPage<TransferReview> title="Review" path={`/api/review/transfers?${searchParams}`}>
      {({ possible, pairs, unmatched }) => {
        const ccPaymentPairs = pairs.filter((p) => p.is_internal_payment);
        const matchedAmount = pairs.reduce((sum, p) => sum + p.amount, 0);

        // The query already filters to unpaired candidates; trust the total
        // (data is just the current page slice).
        const unmatchedData = unmatched.data;
        const unmatchedTotal = unmatched.total;

        return (
          <div className="space-y-6">
            <PossibleTransfers questions={possible} />
            {/* Summary cards */}
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
              <Card>
                <CardContent className="flex items-start justify-between">
                  <div className="space-y-1">
                    <p className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
                      Matched transfers
                    </p>
                    <p className="text-2xl font-semibold">{pairs.length}</p>
                    <p className="text-xs text-muted-foreground">
                      {formatCurrency(matchedAmount)}, not counted twice
                    </p>
                  </div>
                  <div className="rounded-lg bg-muted p-2">
                    <ArrowRightLeft className="size-5 text-muted-foreground" />
                  </div>
                </CardContent>
              </Card>
              <Card>
                <CardContent className="flex items-start justify-between">
                  <div className="space-y-1">
                    <p className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
                      Card payments
                    </p>
                    <p className="text-2xl font-semibold">{ccPaymentPairs.length}</p>
                    <p className="text-xs text-muted-foreground">Not counted as spending or income</p>
                  </div>
                </CardContent>
              </Card>
              <Card>
                <CardContent className="flex items-start justify-between">
                  <div className="space-y-1">
                    <p className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
                      Other side not found
                    </p>
                    <p className="text-2xl font-semibold">{unmatchedTotal}</p>
                    <p className="text-xs text-muted-foreground">
                      {unmatchedTotal > 0 ? "May count as spending or income" : "Every transfer is matched"}
                    </p>
                  </div>
                  {unmatchedTotal > 0 && (
                    <div className="rounded-lg bg-muted p-2">
                      <CircleAlert className="size-5 text-amber-500" />
                    </div>
                  )}
                </CardContent>
              </Card>
            </div>

            {/* Tabbed lists: Unmatched (actionable) by default, Matched for audit */}
            {(pairs.length > 0 || unmatchedTotal > 0) && (
              <Tabs defaultValue={unmatchedTotal > 0 ? "unmatched" : "matched"}>
                <TabsList>
                  <TabsTrigger value="unmatched">
                    Other side not found ({unmatchedTotal})
                  </TabsTrigger>
                  <TabsTrigger value="matched">
                    Matched ({pairs.length})
                  </TabsTrigger>
                </TabsList>

                <TabsContent value="unmatched">
                  {unmatchedTotal === 0 ? (
                    <Card>
                      <CardContent className="py-8 text-center text-sm text-muted-foreground">
                        Every transfer is matched. There is nothing to do here.
                      </CardContent>
                    </Card>
                  ) : (
                    <Card>
                      <CardHeader>
                        <CardTitle>Transfers with only one side</CardTitle>
                      </CardHeader>
                      <CardContent>
                        <p className="mb-4 text-sm text-muted-foreground">
                          These look like transfers between your accounts, but the other side isn&apos;t in
                          LedgerLift. Usually a statement of the other account is missing. If it is there, choose
                          <strong className="font-medium"> This was a transfer</strong>.
                        </p>
                        <TransactionTable
                          transactions={unmatchedData.slice(0, 50)}
                          total={unmatchedTotal}
                          page={1}
                          pageSize={50}
                          actions={(transaction) => <LinkTransferButton transaction={transaction} />}
                        />
                      </CardContent>
                    </Card>
                  )}
                </TabsContent>

                <TabsContent value="matched">
                  {pairs.length === 0 ? (
                    <Card>
                      <CardContent className="py-8 text-center text-sm text-muted-foreground">
                        No matched transfers yet.
                      </CardContent>
                    </Card>
                  ) : (
                    <Card>
                      <CardHeader>
                        <CardTitle>Matched transfers and card payments</CardTitle>
                      </CardHeader>
                      <CardContent>
                        <div className="overflow-x-auto">
                          <Table className="min-w-[650px]">
                            <TableHeader>
                              <TableRow>
                                <TableHead>Date</TableHead>
                                <TableHead>Amount</TableHead>
                                <TableHead>From</TableHead>
                                <TableHead>To</TableHead>
                                <TableHead>Type</TableHead>
                                <TableHead><span className="sr-only">Actions</span></TableHead>
                              </TableRow>
                            </TableHeader>
                            <TableBody>
                              {pairs.map((pair) => {
                                const fromAcct = pair.direction1 === "debit" ? pair.account1 : pair.account2;
                                const toAcct = pair.direction1 === "debit" ? pair.account2 : pair.account1;
                                const fromDate = pair.direction1 === "debit" ? pair.date1 : pair.date2;

                                return (
                                  <TableRow key={pair.transfer_pair_id}>
                                    <TableCell className="text-muted-foreground">
                                      {formatDate(fromDate)}
                                      {pair.date1 !== pair.date2 && (
                                        <span className="ml-1 text-xs text-muted-foreground">
                                          {dayGap(pair.date1, pair.date2)}
                                        </span>
                                      )}
                                    </TableCell>
                                    <TableCell className="font-mono tabular-nums font-medium">
                                      {formatCurrency(pair.amount)}
                                    </TableCell>
                                    <TableCell>{fromAcct.name}</TableCell>
                                    <TableCell>{toAcct.name}</TableCell>
                                    <TableCell>
                                      {pair.is_internal_payment ? (
                                        <Badge variant="secondary">Card payment</Badge>
                                      ) : (
                                        <Badge variant="outline">Transfer</Badge>
                                      )}
                                    </TableCell>
                                    <TableCell className="text-right">
                                      <UndoTransferButton pair={{ first: pair.transaction1, second: pair.transaction2, amount: pair.amount, from: fromAcct.name, to: toAcct.name }} />
                                    </TableCell>
                                  </TableRow>
                                );
                              })}
                            </TableBody>
                          </Table>
                        </div>
                      </CardContent>
                    </Card>
                  )}
                </TabsContent>
              </Tabs>
              )}
          </div>
        );
      }}
    </DataPage>
  );
}
