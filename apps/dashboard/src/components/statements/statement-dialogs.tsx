"use client";

import { useEffect, useState } from "react";
import { AccountChoice, type ChosenAccount } from "@/components/statements/account-choice";
import { Questions } from "@/components/statements/questions";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { postJson, refetchAll, request } from "@/lib/api";
import { usePeople } from "@/lib/people";
import type { Account } from "@/lib/schemas";
import { count, type Answers, type Question, type Statement } from "@/lib/statements";

type DialogProps = {
  statement: Statement;
  title: string; // the period or the file's name
  onClose: () => void;
};

function ErrorText({ children }: { children: string | null }) {
  return children && <p role="alert" className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive">{children}</p>;
}

/** Move a statement to another account. Asks first if some of its purchases may be there already. */
export function ChangeAccountDialog({ statement, title, accounts, onClose }: DialogProps & { accounts: Account[] }) {
  const [chosen, setChosen] = useState<ChosenAccount | null>(null);
  const [questions, setQuestions] = useState<Question[]>([]);
  const [answers, setAnswers] = useState<Answers>({});
  const [covered, setCovered] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [emptied, setEmptied] = useState<Account | null>(null);
  const people = usePeople();
  const current = accounts.find((a) => a.id === statement.account.id);
  const others = accounts.filter((a) => a !== current && a.statement_type && a.statement_type === current?.statement_type);

  async function move(account: ChosenAccount, given: Answers, anyway = false) {
    setBusy(true);
    setError(null);
    setChosen(account);
    setAnswers(given);
    try {
      const result = await postJson<{ questions: Question[]; covered: boolean }>(
        `/api/statements/${statement.file_hash}`, { account, answers: given, ...(anyway ? { anyway } : {}) }, "PATCH",
      );
      setQuestions(result.questions);
      setCovered(result.covered);
      if (!result.questions.length && !result.covered) {
        if (people.length > 1 && current?.statements === 1) setEmptied(current); // this was its only one
        else onClose();
        void refetchAll();
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "This statement couldn't be moved.");
    } finally {
      setBusy(false);
    }
  }

  async function removeAccount(account: Account) {
    setBusy(true);
    setError(null);
    try {
      await request(`/api/rules/accounts?id=${account.id}`, { method: "DELETE" });
      void refetchAll();
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "The account couldn't be removed.");
      setBusy(false);
    }
  }

  if (emptied) {
    return (
      <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
        <DialogContent className="sm:max-w-md" showCloseButton={false}>
          <DialogHeader>
            <DialogTitle>Remove the empty account?</DialogTitle>
            <DialogDescription>The statement was moved. “{emptied.name}” has no statements now.</DialogDescription>
          </DialogHeader>
          <ErrorText>{error}</ErrorText>
          <DialogFooter>
            <Button variant="outline" disabled={busy} onClick={onClose}>Keep it</Button>
            <Button disabled={busy} onClick={() => void removeAccount(emptied)}>Remove account</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    );
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Change account</DialogTitle>
          <DialogDescription>{title}. Later statements with the same account number will go there too.</DialogDescription>
        </DialogHeader>
        <ErrorText>{error}</ErrorText>
        {questions.length > 0 && chosen ? (
          <>
            <p className="text-sm">Some of these purchases might already be in that account.</p>
            <Questions
              key={questions.map((question) => question.id).join()}
              questions={questions}
              sides={{ ledger: "In that account", file: "In this statement" }}
              submitLabel="Move statement"
              busy={busy}
              onAnswer={(given) => void move(chosen, { ...answers, ...given })}
            />
          </>
        ) : covered && chosen ? (
          <>
            <p className="text-sm">
              That account already has a statement covering these dates. If it is the same statement, its transactions would count twice.
            </p>
            <DialogFooter>
              <Button variant="outline" disabled={busy} onClick={onClose}>Cancel</Button>
              <Button disabled={busy} onClick={() => void move(chosen, answers, true)}>Move anyway</Button>
            </DialogFooter>
          </>
        ) : (
          <AccountChoice
            accounts={others}
            newAccounts={[{ label: "e.g. Travel card", name: "" }]}
            submitLabel="Move statement"
            busy={busy}
            onChoose={(account) => void move(account, {})}
            onCancel={onClose}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

type Removal = { deleted: number; kept: number; overrides: number };

export function RemoveDialog({ statement, title, onClose }: DialogProps) {
  const path = `/api/statements/${statement.file_hash}`;
  const [effect, setEffect] = useState<Removal | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    request<Removal>(`${path}/removal`).then(setEffect, (e: Error) => setError(e.message));
  }, [path]);

  async function remove() {
    setBusy(true);
    try {
      await request(path, { method: "DELETE" });
      void refetchAll();
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "This statement couldn't be removed.");
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="sm:max-w-md" showCloseButton={false}>
        <DialogHeader>
          <DialogTitle>Remove this statement?</DialogTitle>
          <DialogDescription>{title}</DialogDescription>
        </DialogHeader>
        {effect ? (
          <ul className="list-disc space-y-1 pl-5 text-sm">
            <li>{count(effect.deleted, "transaction")} will leave your ledger.</li>
            {effect.kept > 0 && <li>{count(effect.kept, "transaction")} will stay, because another file has {effect.kept === 1 ? "it" : "them"} too.</li>}
            {effect.overrides > 0 && <li>{count(effect.overrides, "change")} you made to {effect.overrides === 1 ? "one of these transactions" : "these transactions"} will no longer apply.</li>}
            <li>The file itself is not deleted. It moves to LedgerLift&apos;s “removed” folder.</li>
          </ul>
        ) : (
          !error && <p role="status" className="text-sm text-muted-foreground">Checking what this changes…</p>
        )}
        <ErrorText>{error}</ErrorText>
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
          <Button variant="destructive" onClick={() => void remove()} disabled={busy || !effect}>{busy ? "Removing…" : "Remove statement"}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
