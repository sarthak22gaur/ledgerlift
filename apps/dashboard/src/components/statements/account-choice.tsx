"use client";

import { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { groupByOwner, ownerName, usePeople, type Owner } from "@/lib/people";
import type { NamedAccount } from "@/server/data/types";

/** What the API takes: an account that exists, or the type, name and owner of a new one. */
export type ChosenAccount =
  | { id: number }
  | { statement_type?: string; name?: string; owner_id?: Owner };

type NewAccount = { statement_type?: string; label: string; name: string };

type AccountChoiceProps = {
  accounts: NamedAccount[];
  newAccounts: NewAccount[];
  current?: NamedAccount;
  submitLabel: string;
  busy: boolean;
  question?: string;
  hint?: (account: NamedAccount) => string;
  same?: string; // what to call other files that can get the same answer
  onChoose: (account: ChosenAccount, sameForOthers: boolean) => void;
  onCancel?: () => void;
};

/** Pick one of the accounts, or name a new one. With several people, they are listed by whose they are. */
export function AccountChoice({ accounts, newAccounts, current, submitLabel, busy, question, hint, same, onChoose, onCancel }: AccountChoiceProps) {
  const id = useId();
  const people = usePeople();
  const several = people.length > 1;
  const [selected, setSelected] = useState(current ? String(current.id) : "");
  const [names, setNames] = useState(newAccounts.map((account) => account.name));
  const [sameForOthers, setSameForOthers] = useState(false);
  // Without anything to choose between, the new account is chosen already.
  const chosen = selected || (several || accounts.length ? "" : "new-0");

  function submit(event: React.FormEvent) {
    event.preventDefault();
    const account = accounts.find((candidate) => String(candidate.id) === chosen);
    if (account) return onChoose({ id: account.id }, sameForOthers);
    const [, index, owner] = chosen.split("-");
    const name = names[Number(index)].trim();
    onChoose({
      statement_type: newAccounts[Number(index)].statement_type,
      ...(name ? { name } : {}),
      ...(several ? { owner_id: owner === "shared" ? null : Number(owner) } : {}),
    }, sameForOthers);
  }

  function option(value: string, label: string, note?: string) {
    return (
      <label className="flex cursor-pointer items-center gap-2 text-sm">
        <input
          type="radio"
          className="size-4 shrink-0 accent-primary"
          name={id}
          checked={chosen === value}
          onChange={() => setSelected(value)}
        />
        <span className="min-w-0 break-words">{label}{note && <span className="text-muted-foreground"> · {note}</span>}</span>
      </label>
    );
  }

  function newOption(account: NewAccount, index: number, owner?: Owner) {
    const value = owner === undefined ? `new-${index}` : `new-${index}-${owner ?? "shared"}`;
    const kind = newAccounts.length > 1 ? account.label : "account";
    const label = !several ? `A new ${kind}` : owner === null ? `A new shared ${kind}` : `A new ${kind} for ${ownerName(people, owner!)}`;
    return (
      <div key={value} className="space-y-2">
        {option(value, label)}
        {chosen === value && (
          <div className="ml-6 max-w-xs">
            <label htmlFor={`${id}-name`} className="mb-1 block text-xs font-medium text-muted-foreground">What do you want to call it?</label>
            <Input
              id={`${id}-name`}
              value={names[index]}
              placeholder={account.label}
              maxLength={80}
              onChange={(event) => setNames(names.map((name, i) => (i === index ? event.target.value : name)))}
            />
          </div>
        )}
      </div>
    );
  }
  const existing = (account: NamedAccount) => <div key={account.id}>{option(String(account.id), account.name, hint?.(account))}</div>;
  const owned = new Map(groupByOwner(people, accounts, (account) => account.ownerId).map((group) => [group.owner, group.items]));

  return (
    <form onSubmit={submit} className="space-y-3">
      <fieldset className="space-y-2" disabled={busy}>
        <legend className="mb-2 text-sm font-medium">{question ?? (several ? "Whose is this?" : "Which account is this?")}</legend>
        {several ? [...people.map((person) => person.id), null].filter((owner) => newAccounts.length || owned.has(owner)).map((owner) => (
          <fieldset key={owner} className="space-y-2 border-l-2 pl-3">
            <legend className="float-left mb-1 w-full text-xs font-medium text-muted-foreground">{ownerName(people, owner)}</legend>
            <div className="clear-both space-y-2">
              {owned.get(owner)?.map(existing)}
              {newAccounts.map((account, index) => newOption(account, index, owner))}
            </div>
          </fieldset>
        )) : (
          <>
            {accounts.map(existing)}
            {newAccounts.map((account, index) => newOption(account, index))}
          </>
        )}
      </fieldset>
      {several && same && (
        <label className="flex cursor-pointer items-center gap-2 text-sm">
          <input
            type="checkbox" className="size-4 shrink-0 accent-primary" checked={sameForOthers} disabled={busy}
            onChange={(event) => setSameForOthers(event.target.checked)}
          />
          <span className="min-w-0 break-words">Same for {same}</span>
        </label>
      )}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy || !chosen}>{submitLabel}</Button>
        {onCancel && <Button type="button" variant="ghost" disabled={busy} onClick={onCancel}>Cancel</Button>}
      </div>
    </form>
  );
}
