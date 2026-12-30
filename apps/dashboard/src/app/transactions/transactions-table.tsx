"use client";

import { useState } from "react";
import { EllipsisVertical } from "lucide-react";
import TransactionTable from "@/components/transactions/transaction-table";
import { CreateRuleDialog } from "@/components/rules/create-rule-dialog";
import { LinkTransferDialog, pairOf, UndoTransferDialog } from "@/components/transactions/transfer-dialogs";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { formatDate } from "@/lib/date";
import type { Transaction } from "@/server/data/types";

type Props = {
  transactions: Transaction[];
  total: number;
  page: number;
  pageSize: number;
  sortBy?: string;
  sortDir?: "asc" | "desc";
};

export default function TransactionsTable({
  transactions,
  total,
  page,
  pageSize,
  sortBy,
  sortDir,
}: Props) {
  const [chosen, setChosen] = useState<Transaction | null>(null); // to link with its other side, or to separate from it
  const pair = chosen && pairOf(chosen);
  const close = () => setChosen(null);

  function actions(txn: Transaction) {
    return (
      <div className="flex items-center gap-1">
        <CreateRuleDialog
          mode={{
            kind: "merchant-rule",
            initial: { canonical_merchant: txn.merchant_normalized ?? "", category: txn.category_normalized === "Uncategorized" ? "" : txn.category_normalized ?? "" },
            from: { description: txn.description_normalized || txn.description_raw },
          }}
          trigger={
            <Button size="sm" variant="outline" className="text-xs">
              Rule
            </Button>
          }
        />
        <CreateRuleDialog
          mode={{
            kind: "category-override",
            initial: { transaction_id: txn.transaction_id },
            about: `“${txn.description_normalized || txn.description_raw}” on ${formatDate(txn.transaction_date)}`,
          }}
          trigger={
            <Button size="sm" variant="outline" className="text-xs">
              Change
            </Button>
          }
        />
        {(!txn.transfer_pair_id || pairOf(txn)) && (
          <DropdownMenu>
            <DropdownMenuTrigger render={<Button size="icon-sm" variant="ghost" aria-label={`More for ${txn.description_normalized || txn.description_raw}`} />}>
              <EllipsisVertical />
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-auto">
              <DropdownMenuItem onClick={() => setChosen(txn)}>{txn.transfer_pair_id ? "Not a transfer" : "This was a transfer"}</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </div>
    );
  }

  return (
    <>
    <TransactionTable
      transactions={transactions}
      total={total}
      page={page}
      pageSize={pageSize}
      sortBy={sortBy}
      sortDir={sortDir}
      actions={actions}
    />
    {chosen && (pair ? <UndoTransferDialog pair={pair} onClose={close} /> : <LinkTransferDialog transaction={chosen} onClose={close} />)}
    </>
  );
}
