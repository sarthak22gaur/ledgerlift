"use client";

import { useRef, useState } from "react";
import { ArrowDown, ArrowRight } from "lucide-react";
import { FormDialog, useChange } from "@/components/people/people-dialogs";
import { ErrorText } from "@/components/settings/panel";
import { saveTransferAnswer } from "@/components/transactions/transfer-dialogs";
import { Button } from "@/components/ui/button";
import { refetchAll } from "@/lib/api";
import { formatCurrency } from "@/lib/currency";
import { formatDate } from "@/lib/date";
import { ownerName, usePeople } from "@/lib/people";
import { count } from "@/lib/statements";
import type { PossibleTransfer, TransferSide } from "@/server/data/types";

const id = ({ from, to }: PossibleTransfer) => `${from.transaction_id} ${to.transaction_id}`;

/** Payments that may have gone from one person to another. Until answered, both sides count as they are. */
export default function PossibleTransfers({ questions }: { questions: PossibleTransfer[] }) {
  const people = usePeople();
  const heading = useRef<HTMLHeadingElement>(null);
  const [answered, setAnswered] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const change = useChange();
  const open = questions.filter((question) => !answered.includes(id(question)));

  async function answer(chosen: PossibleTransfer[], isTransfer: boolean) {
    setSaving(true);
    setError(null);
    setNotice("");
    try {
      await saveTransferAnswer(chosen.map(({ from, to }) => ({ first: from.transaction_id, second: to.transaction_id })), isTransfer);
      setAnswered((ids) => [...ids, ...chosen.map(id)]);
      setNotice(isTransfer
        ? `Saved. ${count(chosen.length, "transfer")} won't count as income or spending.`
        : "Saved. You won't be asked about these two again.");
      heading.current?.focus(); // the button that had it is gone
    } catch (e) {
      setError(e instanceof Error ? e.message : "Your answer couldn't be saved. Please try again.");
    } finally {
      setSaving(false);
      void refetchAll();
    }
  }

  const side = (label: string, { account, date, description }: TransferSide) => (
    <div className="min-w-0 flex-1">
      <p className="text-xs text-muted-foreground">{label} {ownerName(people, account.ownerId)} · {formatDate(date)}</p>
      <p className="break-words font-medium">{account.name}</p>
      <p className="break-words text-muted-foreground">{description}</p>
    </div>
  );

  if (!questions.length && !notice && !error) return null;
  return (
    <section aria-labelledby="possible-heading" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1 basis-60">
          <h2 id="possible-heading" ref={heading} tabIndex={-1} className="text-base font-semibold outline-none">Could these be transfers between you?</h2>
          <p className="text-sm text-muted-foreground">Until you answer, they count as income and spending.</p>
        </div>
        {open.length > 1 && <Button variant="outline" disabled={saving} onClick={() => setConfirming(true)}>Yes to all {open.length}</Button>}
      </div>
      <p role="status" className="text-sm text-muted-foreground">{notice}</p>
      <ErrorText>{error}</ErrorText>
      {open.length > 0 && (
        <ul className="divide-y rounded-lg border">
          {open.map((question) => {
            const about = <span className="sr-only">: {formatCurrency(question.amount)} from {question.from.account.name} to {question.to.account.name}</span>;
            return (
              <li key={id(question)} className="space-y-3 p-4 text-sm">
                <p className="font-mono text-base font-semibold tabular-nums">{formatCurrency(question.amount)}</p>
                <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:gap-4">
                  {side("From", question.from)}
                  <ArrowDown className="size-4 shrink-0 text-muted-foreground sm:hidden" aria-hidden="true" />
                  <ArrowRight className="hidden size-4 shrink-0 text-muted-foreground sm:block" aria-hidden="true" />
                  {side("To", question.to)}
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button disabled={saving} onClick={() => void answer([question], true)}>Yes, a transfer{about}</Button>
                  <Button variant="outline" disabled={saving} onClick={() => void answer([question], false)}>No{about}</Button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {confirming && (
        <FormDialog
          title={`Yes to all ${open.length}?`} submitLabel="Yes, all are transfers" change={change} onClose={() => setConfirming(false)}
          description={`${count(open.length, "transfer")}, ${formatCurrency(open.reduce((sum, { amount }) => sum + amount, 0))} in total. They stop counting as income and spending. You can undo each of them later under Transactions.`}
          onSubmit={async () => { setConfirming(false); await answer(open, true); }}
        />
      )}
    </section>
  );
}
