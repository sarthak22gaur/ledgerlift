"use client";

import { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useAccountLabels } from "@/lib/api";
import type { NamedAccount } from "@/lib/statements";

/** What the API takes: an account that exists, or the type and name of a new one. */
export type ChosenAccount =
  | { institution: string; account: string }
  | { statement_type?: string; name?: string };

type AccountChoiceProps = {
  accounts: NamedAccount[];
  newAccounts: { statement_type?: string; label: string; name: string }[];
  current?: NamedAccount;
  submitLabel: string;
  busy: boolean;
  onChoose: (account: ChosenAccount) => void;
  onCancel?: () => void;
};

/** Pick one of the user's accounts, or name a new one. */
export function AccountChoice({ accounts, newAccounts, current, submitLabel, busy, onChoose, onCancel }: AccountChoiceProps) {
  const id = useId();
  const accountLabel = useAccountLabels();
  const key = (account: NamedAccount) => `${account.institution}/${account.account}`;
  const [selected, setSelected] = useState(current ? key(current) : accounts.length ? "" : "new-0");
  const [names, setNames] = useState(newAccounts.map((account) => account.name));

  function submit(event: React.FormEvent) {
    event.preventDefault();
    const account = accounts.find((candidate) => key(candidate) === selected);
    if (account) return onChoose({ institution: account.institution, account: account.account });
    const index = Number(selected.replace("new-", ""));
    const name = names[index].trim();
    onChoose({ statement_type: newAccounts[index].statement_type, ...(name ? { name } : {}) });
  }

  function option(value: string, label: string) {
    return (
      <label className="flex cursor-pointer items-center gap-2 text-sm">
        <input
          type="radio"
          className="size-4 shrink-0 accent-primary"
          name={id}
          checked={selected === value}
          onChange={() => setSelected(value)}
        />
        <span className="min-w-0 break-words">{label}</span>
      </label>
    );
  }

  return (
    <form onSubmit={submit} className="space-y-3">
      <fieldset className="space-y-2" disabled={busy}>
        <legend className="mb-2 text-sm font-medium">Which account is this?</legend>
        {accounts.map((account) => <div key={key(account)}>{option(key(account), account.name ?? accountLabel(key(account)))}</div>)}
        {newAccounts.map((account, index) => (
          <div key={index} className="space-y-2">
            {option(`new-${index}`, newAccounts.length > 1 ? `A new ${account.label}` : "A new account")}
            {selected === `new-${index}` && (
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
        ))}
      </fieldset>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy || !selected}>{submitLabel}</Button>
        {onCancel && <Button type="button" variant="ghost" disabled={busy} onClick={onCancel}>Cancel</Button>}
      </div>
    </form>
  );
}
