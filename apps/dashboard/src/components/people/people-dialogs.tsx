"use client";

import { useId, useState } from "react";
import { OwnerSelect } from "@/components/people/owner-select";
import { ErrorText } from "@/components/settings/panel";
import type { AccountsData } from "@/components/statements/accounts-editor";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { postJson, refetchAll, request } from "@/lib/api";
import type { Owner, Person } from "@/lib/people";
import type { Account } from "@/lib/schemas";
import { count } from "@/lib/statements";

/** Runs a change, and keeps the reason if it was refused. */
export function useChange() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function run(work: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError(e instanceof Error ? e.message : "That didn't work.");
    } finally {
      setBusy(false);
      void refetchAll();
    }
  }
  return { busy, error, run };
}

type FormProps = {
  title: string;
  description?: string;
  submitLabel: string;
  cancelLabel?: string;
  destructive?: boolean;
  ready?: boolean;
  change: ReturnType<typeof useChange>;
  onSubmit: () => Promise<void>;
  onClose: () => void;
  children?: React.ReactNode;
};

export function FormDialog({
  title, description, submitLabel, cancelLabel = "Cancel", destructive, ready = true, change, onSubmit, onClose, children,
}: FormProps) {
  return (
    <Dialog open onOpenChange={(open) => { if (!open && !change.busy) onClose(); }}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-md" showCloseButton={false}>
        <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); void change.run(onSubmit); }}>
          <DialogHeader>
            <DialogTitle className="break-words">{title}</DialogTitle>
            {description && <DialogDescription>{description}</DialogDescription>}
          </DialogHeader>
          {children}
          <ErrorText>{change.error}</ErrorText>
          <DialogFooter>
            <Button type="button" variant="outline" disabled={change.busy} onClick={onClose}>{cancelLabel}</Button>
            <Button type="submit" variant={destructive ? "destructive" : "default"} disabled={change.busy || !ready}>{submitLabel}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function NameField({ label, value, onChange }: { label: string; value: string; onChange: (name: string) => void }) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-xs font-medium text-muted-foreground">{label}</label>
      <Input id={id} value={value} maxLength={60} autoComplete="off" onChange={(event) => onChange(event.target.value)} />
    </div>
  );
}

/** Add someone. The second person also gets the question whose the accounts so far are. */
export function AddPersonDialog({ people, onClose }: { people: Person[]; onClose: () => void }) {
  const [first] = useState(people.length === 1 ? people[0] : null); // who was alone until now
  const [firstName, setFirstName] = useState(first && first.name !== "Me" ? first.name : "");
  const [name, setName] = useState("");
  const [asked, setAsked] = useState<{ people: Person[]; accounts: Account[] } | null>(null);
  const [owners, setOwners] = useState<Map<number, Owner>>(new Map());
  const change = useChange();

  async function add() {
    const listed = await postJson<Person[]>("/api/people", { name, ...(first ? { first_name: firstName } : {}) });
    const accounts = first ? (await request<AccountsData>("/api/rules/accounts")).accounts.filter((account) => !account.savings_of) : [];
    if (accounts.length) setAsked({ people: listed, accounts });
    else onClose();
  }
  async function share() {
    if (owners.size) {
      await postJson("/api/people/owners", { accounts: [...owners].map(([id, owner]) => ({ id, owner_id: owner })) }, "PUT");
    }
    onClose();
  }

  if (asked) {
    return (
      <FormDialog
        title="Whose are these accounts?" description="Each account keeps all of its history. You can change this later under Accounts."
        submitLabel="Save" cancelLabel="Later" change={change} onSubmit={share} onClose={onClose}
      >
        <ul className="divide-y rounded-lg border text-sm">
          {asked.accounts.map((account) => (
            <li key={account.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
              <span className="min-w-0 flex-1 basis-40 break-words">{account.name}</span>
              <OwnerSelect
                label={`Owner of ${account.name}`} people={asked.people} disabled={change.busy}
                value={owners.has(account.id) ? owners.get(account.id)! : account.ownerId}
                onChange={(owner) => setOwners(new Map(owners).set(account.id, owner))}
              />
            </li>
          ))}
        </ul>
      </FormDialog>
    );
  }
  return (
    <FormDialog
      title="Add someone" submitLabel="Add" change={change} onSubmit={add} onClose={onClose}
      description={first ? "Then you can say which accounts are yours, theirs or shared." : undefined}
      ready={!!name.trim() && (!first || !!firstName.trim())}
    >
      {first && <NameField label="Your name" value={firstName} onChange={setFirstName} />}
      <NameField label={first ? "The other person's name" : "Name"} value={name} onChange={setName} />
    </FormDialog>
  );
}

type PersonDialogProps = { person: Person; people: Person[]; onClose: () => void };

export function RenameDialog({ person, onClose }: PersonDialogProps) {
  const [name, setName] = useState(person.name);
  const change = useChange();
  return (
    <FormDialog
      title={`Rename ${person.name}`} submitLabel="Save" ready={!!name.trim()} change={change} onClose={onClose}
      onSubmit={async () => { await postJson(`/api/people/${person.id}`, { name }, "PATCH"); onClose(); }}
    >
      <NameField label="Name" value={name} onChange={setName} />
    </FormDialog>
  );
}

export function StatementNamesDialog({ person, onClose }: PersonDialogProps) {
  const id = useId();
  const [names, setNames] = useState(person.statement_names.join("\n"));
  const change = useChange();
  return (
    <FormDialog
      title={`${person.name}: names on statements`} submitLabel="Save" change={change} onClose={onClose}
      description="How banks write this person's name, for example in a Zelle payment."
      onSubmit={async () => { await postJson(`/api/people/${person.id}`, { statement_names: names.split("\n") }, "PATCH"); onClose(); }}
    >
      <div>
        <label htmlFor={id} className="mb-1 block text-xs font-medium text-muted-foreground">One name per line</label>
        <Textarea id={id} rows={4} value={names} placeholder="SAM EXAMPLE" onChange={(event) => setNames(event.target.value)} />
      </div>
    </FormDialog>
  );
}

export function RemovePersonDialog({ person, people, onClose }: PersonDialogProps) {
  const id = useId();
  const others = people.filter((other) => other.id !== person.id);
  const [to, setTo] = useState<Owner | undefined>(undefined);
  const change = useChange();
  const asks = others.length > 1 && person.accounts > 0;
  const query = asks ? `?to=${to ?? "shared"}` : "";
  return (
    <FormDialog
      title={`Remove ${person.name}?`} submitLabel="Remove" destructive ready={!asks || to !== undefined} change={change} onClose={onClose}
      description={`No statement is deleted.${others.length === 1 ? ` Every account will belong to ${others[0].name}, also the shared ones.` : ""}`}
      onSubmit={async () => { await request(`/api/people/${person.id}${query}`, { method: "DELETE" }); onClose(); }}
    >
      {asks && (
        <div>
          <label htmlFor={id} className="mb-1 block text-sm font-medium">Who gets the {count(person.accounts, "account")} of {person.name}?</label>
          <OwnerSelect id={id} people={others} value={to} onChange={setTo} disabled={change.busy} />
        </div>
      )}
    </FormDialog>
  );
}

/** Give an account to somebody else, after saying what that does. */
export function ChangeOwnerDialog({ account, owner, people, onClose }: { account: Account; owner: Owner; people: Person[]; onClose: () => void }) {
  const change = useChange();
  const name = people.find((person) => person.id === owner)?.name;
  return (
    <FormDialog
      title={name ? `Give “${account.name}” to ${name}?` : `Share “${account.name}”?`}
      description={`This moves all of its history ${name ? `to ${name}` : "to Shared"}.${account.institution === "sofi" ? " SoFi checking and savings go together." : ""} Your categories stay as they are.`}
      submitLabel="Change owner" change={change} onClose={onClose}
      onSubmit={async () => { await postJson("/api/people/owners", { accounts: [{ id: account.id, owner_id: owner }] }, "PUT"); onClose(); }}
    />
  );
}
