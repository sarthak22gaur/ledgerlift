"use client";

import { useId, useState } from "react";
import { Pencil, Plus, Trash2 } from "lucide-react";
import { OwnerSelect } from "@/components/people/owner-select";
import { ChangeOwnerDialog } from "@/components/people/people-dialogs";
import { ConfirmDeleteDialog } from "@/components/rules/confirm-delete-dialog";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { postJson, refetchAll } from "@/lib/api";
import { formatDate } from "@/lib/date";
import { groupByOwner, usePeople, type Owner } from "@/lib/people";
import type { Account, AccountEntry } from "@/lib/schemas";
import { count } from "@/lib/statements";
import { isInView, useView } from "@/lib/view";

export type AccountsData = { accounts: Account[]; kinds: { id: string; label: string }[] };

type FormProps = { initial?: Account; kinds: AccountsData["kinds"]; onClose: () => void };

function AccountForm({ initial, kinds, onClose }: FormProps) {
  const id = useId();
  const people = usePeople();
  const asksOwner = !initial && people.length > 1;
  const [owner, setOwner] = useState<Owner | undefined>(undefined);
  const [kind, setKind] = useState(initial?.statement_type ?? "");
  const [name, setName] = useState(initial?.display_name ?? "");
  const [numbers, setNumbers] = useState(initial?.numbers.join(", ") ?? "");
  const [opened, setOpened] = useState(initial?.opened_date ?? "");
  const [closed, setClosed] = useState(initial?.closed_date ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(event: React.FormEvent) {
    event.preventDefault();
    const digits = numbers.split(/[\s,]+/).filter(Boolean);
    if (digits.some((number) => !/^[0-9A-Za-z-]{1,8}$/.test(number))) return setError("Enter only the last 4 digits of each number.");
    setSaving(true);
    setError(null);
    const entry: AccountEntry = {
      ...(initial ? { id: initial.id } : {}),
      ...(asksOwner ? { owner_id: owner } : {}),
      ...(kind ? { statement_type: kind } : {}),
      ...(name.trim() ? { display_name: name.trim() } : {}),
      numbers: digits,
      ...(opened ? { opened_date: opened } : {}),
      ...(closed ? { closed_date: closed } : {}),
    };
    try {
      await postJson("/api/rules/accounts", entry);
      void refetchAll();
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "The account couldn't be saved.");
      setSaving(false);
    }
  }

  const label = (field: string, text: string) => (
    <label htmlFor={`${id}-${field}`} className="mb-1 block text-xs font-medium text-muted-foreground">{text}</label>
  );

  return (
    <form onSubmit={save} className="space-y-3">
      {!initial && (
        <div>
          {label("kind", "Bank and kind of account *")}
          <Select value={kind} onValueChange={(value) => setKind(value ?? "")}>
            <SelectTrigger id={`${id}-kind`} className="w-full">
              <SelectValue>{(value: string) => kinds.find((k) => k.id === value)?.label ?? "Choose one"}</SelectValue>
            </SelectTrigger>
            <SelectContent>
              {kinds.map((k) => <SelectItem key={k.id} value={k.id}>{k.label}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
      )}
      {asksOwner && (
        <div>
          {label("owner", "Whose is it? *")}
          <OwnerSelect id={`${id}-owner`} people={people} value={owner} onChange={setOwner} className="w-full" />
        </div>
      )}
      <div>
        {label("name", "Name")}
        <Input id={`${id}-name`} value={name} maxLength={80} placeholder="e.g. Everyday card" onChange={(e) => setName(e.target.value)} />
      </div>
      <div>
        {label("numbers", "Last 4 digits")}
        <Input id={`${id}-numbers`} value={numbers} placeholder="e.g. 1234, 5678" aria-describedby={`${id}-numbers-help`} onChange={(e) => setNumbers(e.target.value)} />
        <p id={`${id}-numbers-help`} className="mt-1 text-xs text-muted-foreground">
          New statements with one of these numbers go to this account. Add a second one if your card was replaced.
        </p>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <div>
          {label("opened", "Opened")}
          <Input id={`${id}-opened`} type="date" value={opened} onChange={(e) => setOpened(e.target.value)} />
        </div>
        <div>
          {label("closed", "Closed")}
          <Input id={`${id}-closed`} type="date" value={closed} onChange={(e) => setClosed(e.target.value)} />
        </div>
      </div>
      {error && <p role="alert" className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onClose} disabled={saving}>Cancel</Button>
        <Button type="submit" disabled={saving || (!initial && !kind) || (asksOwner && owner === undefined)}>{saving ? "Saving…" : "Save account"}</Button>
      </DialogFooter>
    </form>
  );
}

function AccountDialog({ trigger, ...form }: Omit<FormProps, "onClose"> & { trigger: React.ReactElement }) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger render={trigger} />
      <DialogContent className="sm:max-w-lg" showCloseButton={false}>
        <DialogHeader><DialogTitle>{form.initial ? "Edit account" : "New account"}</DialogTitle></DialogHeader>
        <AccountForm {...form} onClose={() => setOpen(false)} />
      </DialogContent>
    </Dialog>
  );
}

function Actions({ account, kinds }: { account: Account; kinds: AccountsData["kinds"] }) {
  return (
    <div className="flex items-center justify-end gap-1">
      <AccountDialog
        initial={account} kinds={kinds}
        trigger={<Button size="icon-sm" variant="ghost" aria-label={`Edit ${account.name}`}><Pencil /></Button>}
      />
      <ConfirmDeleteDialog
        endpoint="/api/rules/accounts"
        params={{ id: String(account.id) }}
        title={`Delete “${account.name}”?`}
        trigger={
          <Button size="icon-sm" variant="ghost" className="text-destructive hover:bg-destructive/10 hover:text-destructive" aria-label={`Delete ${account.name}`}>
            <Trash2 />
          </Button>
        }
      />
    </div>
  );
}

/** The accounts of a household, by whose they are. */
function OwnedAccounts({ accounts, kinds }: AccountsData) {
  const people = usePeople();
  const [change, setChange] = useState<{ account: Account; owner: Owner } | null>(null);
  const details = (account: Account) => [
    kinds.find((kind) => kind.id === account.statement_type)?.label,
    account.numbers.length > 0 && account.numbers.map((number) => `••${number}`).join(", "),
    !account.savings_of && count(account.statements, "file"),
    account.opened_date && `Opened ${formatDate(account.opened_date)}`,
    account.closed_date && `Closed ${formatDate(account.closed_date)}`,
  ].filter(Boolean).join(" · ");
  return (
    <div className="space-y-5">
      {accounts.length === 0 && <p className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">No accounts yet.</p>}
      {groupByOwner(people, accounts, (account) => account.ownerId).map((group) => (
        <section key={group.owner} aria-label={group.name} className="space-y-2">
          <h2 className="text-base font-semibold">{group.name}</h2>
          <ul className="divide-y rounded-lg border text-sm">
            {group.items.map((account) => (
              <li key={account.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
                <div className="min-w-0 flex-1 basis-60">
                  <p className="break-words font-medium">{account.name}</p>
                  <p className="break-words text-xs text-muted-foreground">{details(account)}</p>
                </div>
                <div className="flex items-center gap-2">
                  <span aria-hidden="true" className="text-xs text-muted-foreground">Owner</span>
                  <OwnerSelect
                    label={`Owner of ${account.name}`} people={people} value={account.ownerId}
                    onChange={(owner) => { if (owner !== account.ownerId) setChange({ account, owner }); }}
                  />
                </div>
                <Actions account={account} kinds={kinds} />
              </li>
            ))}
          </ul>
        </section>
      ))}
      {change && <ChangeOwnerDialog {...change} people={people} onClose={() => setChange(null)} />}
    </div>
  );
}

export function AccountsEditor({ accounts, kinds }: AccountsData) {
  const several = usePeople().length > 1;
  const view = useView();
  const shown = accounts.filter((account) => isInView(account.ownerId, view));
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        <p className="text-sm text-muted-foreground">Accounts are added when you import their first statement.</p>
        <AccountDialog kinds={kinds} trigger={<Button><Plus className="size-4" />New account</Button>} />
      </div>
      {several ? <OwnedAccounts accounts={shown} kinds={kinds} /> : (
        <div className="overflow-x-auto rounded-lg border">
          <Table>
            <TableHeader className="bg-muted/40">
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead className="hidden sm:table-cell">Kind</TableHead>
                <TableHead>Last 4 digits</TableHead>
                <TableHead className="text-right">Files</TableHead>
                <TableHead className="hidden md:table-cell">Opened</TableHead>
                <TableHead className="hidden md:table-cell">Closed</TableHead>
                <TableHead><span className="sr-only">Actions</span></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {accounts.length === 0 && (
                <TableRow><TableCell colSpan={7} className="h-24 text-center text-muted-foreground">No accounts yet.</TableCell></TableRow>
              )}
              {accounts.map((account) => {
                const { name } = account;
                return (
                  <TableRow key={account.id}>
                    <TableCell className="whitespace-normal break-words font-medium">{name}</TableCell>
                    <TableCell className="hidden text-muted-foreground sm:table-cell">{kinds.find((k) => k.id === account.statement_type)?.label ?? "—"}</TableCell>
                    <TableCell className="font-mono">{account.numbers.join(", ") || "—"}</TableCell>
                    <TableCell className="text-right tabular-nums">{account.statements}</TableCell>
                    <TableCell className="hidden text-muted-foreground md:table-cell">{account.opened_date ? formatDate(account.opened_date) : "—"}</TableCell>
                    <TableCell className="hidden text-muted-foreground md:table-cell">{account.closed_date ? formatDate(account.closed_date) : "—"}</TableCell>
                    <TableCell>
                      <Actions account={account} kinds={kinds} />
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </div>
      )}
    </div>
  );
}
