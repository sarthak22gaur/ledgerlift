"use client";

import { useEffect, useId, useState } from "react";
import { FormDialog, useChange } from "@/components/people/people-dialogs";
import { ErrorText } from "@/components/settings/panel";
import { AccountChoice } from "@/components/statements/account-choice";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { postJson, request } from "@/lib/api";
import { formatCurrency } from "@/lib/currency";
import { formatDate } from "@/lib/date";
import { count } from "@/lib/statements";
import type { NamedAccount, Transaction, TransferSide } from "@/server/data/types";

type Choice = {
  account: NamedAccount;
  payments: TransferSide[];
  reason: "statement" | "taken" | null; // why there are none, if it is known
};

export function saveTransferAnswer(transfers: { first: string; second: string }[], isTransfer: boolean) {
  return postJson("/api/review/transfers/answers", { transfers, is_transfer: isTransfer });
}

/** Lets the user say which transaction in another account is the other side of this one. */
export function LinkTransferDialog({ transaction: txn, onClose }: { transaction: Transaction; onClose: () => void }) {
  const id = useId();
  const [choices, setChoices] = useState<Choice[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [accountId, setAccountId] = useState<number | null>(null);
  const [selecting, setSelecting] = useState(true); // the account, then the payment
  const [chosen, setChosen] = useState<string | null>(null);
  const change = useChange();

  useEffect(() => {
    request<Choice[]>(`/api/review/transfers/choices?${new URLSearchParams({ transaction: txn.transaction_id })}`)
      .then(setChoices, (e: Error) => setLoadError(e.message));
  }, [txn.transaction_id]);

  const out = txn.direction === "debit";
  const amount = formatCurrency(Math.abs(txn.amount));
  const fitting = (choices ?? []).filter(({ payments }) => payments.length > 0);
  const only = choices?.length === 1 ? choices[0] : fitting.length === 1 ? fitting[0] : undefined;
  const choice = choices?.find(({ account }) => account.id === accountId);
  const payments = choice?.payments ?? [];
  const payment = chosen ?? (payments.length === 1 ? payments[0].transaction_id : null);

  function nothingFits({ account, reason }: Choice): string {
    if (reason === "statement") return `There is no statement of ${account.name} for ${formatDate(txn.transaction_date)} yet. Add it, then try again.`;
    if (reason === "taken") return `What would fit in ${account.name} already belongs to another transfer. If that one is wrong, choose “Not a transfer” there first.`;
    return `${account.name} has no payment of ${amount} ${out ? "in" : "out"} within 60 days of this one. A statement may still be missing.`;
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open && !change.busy) onClose(); }}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-md" showCloseButton={false}>
        <DialogHeader>
          <DialogTitle>This was a transfer</DialogTitle>
          <DialogDescription className="break-words">
            {amount} {out ? "out of" : "into"} {txn.account.name} on {formatDate(txn.transaction_date)}: {txn.description_normalized || txn.description_raw}
          </DialogDescription>
        </DialogHeader>
        <ErrorText>{loadError ?? change.error}</ErrorText>
        {choices?.length && (selecting || !choice) ? (
          <AccountChoice
            question={out ? "Which account did it go to?" : "Which account did it come from?"}
            accounts={choices.map(({ account }) => account)} newAccounts={[]} current={choice?.account ?? only?.account}
            hint={(account) => {
              const found = choices.find((other) => other.account.id === account.id)!.payments.length;
              return found ? count(found, "payment") + (found === 1 ? " fits" : " fit") : "nothing fits";
            }}
            submitLabel="Next" busy={false} onCancel={onClose}
            onChoose={(account) => {
              if (!("id" in account)) return;
              if (account.id !== accountId) setChosen(null);
              setAccountId(account.id);
              setSelecting(false);
            }}
          />
        ) : choice ? (
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              if (!payment) return;
              void change.run(async () => {
                await saveTransferAnswer([{ first: txn.transaction_id, second: payment }], true);
                onClose();
              });
            }}
          >
            {payments.length === 0 ? <p className="text-sm">{nothingFits(choice)}</p> : (
              <fieldset disabled={change.busy} className="space-y-1">
                <legend className="mb-2 text-sm font-medium">Which payment in {choice.account.name}?</legend>
                {payments.map((side, index) => (
                  <label key={side.transaction_id} className="flex min-h-11 cursor-pointer items-center gap-3 rounded-md px-2 py-1.5 text-sm hover:bg-muted">
                    <input
                      type="radio" name={id} className="size-4 shrink-0 accent-primary" autoFocus={index === 0}
                      checked={payment === side.transaction_id} onChange={() => setChosen(side.transaction_id)}
                    />
                    <span className="min-w-0">
                      <span className="block text-xs text-muted-foreground">{formatDate(side.date)}</span>
                      <span className="block break-words">{side.description}</span>
                    </span>
                  </label>
                ))}
              </fieldset>
            )}
            {payments.length > 0 && <p className="text-sm text-muted-foreground">Both sides stop counting as income and spending. You can undo this later.</p>}
            <DialogFooter>
              <Button type="button" variant="outline" disabled={change.busy} autoFocus={!payments.length} onClick={() => setSelecting(true)}>Back</Button>
              {payments.length > 0
                ? <Button type="submit" disabled={change.busy || !payment}>Save as transfer</Button>
                : <Button type="button" onClick={onClose}>Close</Button>}
            </DialogFooter>
          </form>
        ) : (
          <>
            {choices
              ? <p className="text-sm">There is no other account yet. Add a statement of the other one first.</p>
              : !loadError && <p role="status" className="text-sm text-muted-foreground">Loading…</p>}
            <DialogFooter><Button type="button" variant="outline" onClick={onClose}>Close</Button></DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

type Pair = { first: string; second: string; amount: number; from: string; to: string }; // names of the accounts

/** Takes a matched transfer apart, whether LedgerLift or the user put it together. */
export function UndoTransferDialog({ pair, onClose }: { pair: Pair; onClose: () => void }) {
  const change = useChange();
  return (
    <FormDialog
      title="Not a transfer?" submitLabel="Not a transfer" change={change} onClose={onClose}
      description={`${formatCurrency(pair.amount)} from ${pair.from} to ${pair.to}. Both sides count as income and spending again. LedgerLift won't match these two again by itself, but you can.`}
      onSubmit={async () => { await saveTransferAnswer([{ first: pair.first, second: pair.second }], false); onClose(); }}
    />
  );
}

/** The two sides of a matched transaction, or null if it has no other side. */
export function pairOf(txn: Transaction): Pair | null {
  if (!txn.other_account || !txn.other_transaction_id) return null;
  const [from, to] = txn.direction === "debit" ? [txn.account, txn.other_account] : [txn.other_account, txn.account];
  return { first: txn.transaction_id, second: txn.other_transaction_id, amount: Math.abs(txn.amount), from: from.name, to: to.name };
}

export function LinkTransferButton({ transaction }: { transaction: Transaction }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button size="sm" variant="outline" className="text-xs" onClick={() => setOpen(true)}>
        This was a transfer<span className="sr-only">: {transaction.description_normalized || transaction.description_raw}</span>
      </Button>
      {open && <LinkTransferDialog transaction={transaction} onClose={() => setOpen(false)} />}
    </>
  );
}

export function UndoTransferButton({ pair }: { pair: Pair }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button size="sm" variant="outline" className="text-xs" onClick={() => setOpen(true)}>
        Not a transfer<span className="sr-only">: {formatCurrency(pair.amount)} from {pair.from} to {pair.to}</span>
      </Button>
      {open && <UndoTransferDialog pair={pair} onClose={() => setOpen(false)} />}
    </>
  );
}
