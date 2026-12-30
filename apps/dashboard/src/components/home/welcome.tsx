"use client";

import { useState } from "react";
import { ReplaceLedger } from "@/components/settings/replace-ledger";
import { AddFiles } from "@/components/statements/add-files";
import { ImportList } from "@/components/statements/import-list";
import type { AccountsData } from "@/components/statements/accounts-editor";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import ViewLink from "@/components/view-link";
import { postJson, useApi } from "@/lib/api";
import type { AppInfo, Prepared } from "@/lib/app";
import type { ImportItem } from "@/lib/statements";

function TrySample() {
  const [opening, setOpening] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function open() {
    setOpening(true);
    setError(null);
    try {
      await postJson("/api/demo", {});
      window.location.assign("/");
    } catch (e) {
      setError(e instanceof Error ? e.message : "The sample data couldn't be opened.");
      setOpening(false);
    }
  }

  return (
    <section className="space-y-3 rounded-lg border p-4">
      <h2 className="font-semibold">Just looking?</h2>
      <p className="text-sm text-muted-foreground">Explore LedgerLift with a made-up household. It is kept apart from your own data.</p>
      <Button variant="outline" disabled={opening} onClick={() => void open()}>{opening ? "Opening…" : "Try sample data"}</Button>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    </section>
  );
}

function BringOver() {
  const [open, setOpen] = useState(false);
  const [path, setPath] = useState("");
  return (
    <section className="space-y-3 rounded-lg border p-4">
      <h2 className="font-semibold">Used LedgerLift before?</h2>
      <p className="text-sm text-muted-foreground">
        Copy a ledger from another folder on this computer. The original stays as it is. If you have a backup file,{" "}
        <ViewLink href="/settings/backup" className="underline underline-offset-4 hover:text-foreground">restore it</ViewLink> instead.
      </p>
      {open ? (
        <ReplaceLedger
          submitLabel="Look for the ledger"
          busyLabel="Looking…"
          confirmLabel="Copy this ledger"
          ready={!!path.trim()}
          prepare={() => postJson<Prepared>("/api/adopt", { path })}
        >
          <label htmlFor="old-ledger" className="mb-1 block text-xs font-medium text-muted-foreground">Folder of the old ledger</label>
          <Input id="old-ledger" value={path} autoFocus placeholder="~/ledgerlift" spellCheck={false} onChange={(event) => setPath(event.target.value)} />
        </ReplaceLedger>
      ) : (
        <Button variant="outline" onClick={() => setOpen(true)}>Bring over a ledger</Button>
      )}
    </section>
  );
}

/** What someone without any data sees first. */
export default function Welcome() {
  const kinds = useApi<AccountsData>("/api/rules/accounts").data?.kinds ?? [];
  const adding = !!useApi<{ items: ImportItem[] }>("/api/imports").data?.items.length;
  const info = useApi<AppInfo>("/api/info").data;
  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div className="space-y-1 pt-2 text-center">
        <h2 className="text-2xl font-semibold tracking-tight">Welcome to LedgerLift</h2>
        <p className="text-muted-foreground">See where your money goes. Your statements stay on this computer.</p>
      </div>
      <AddFiles kinds={kinds.map((kind) => kind.label)} />
      <ImportList />
      <p className="text-center text-sm text-muted-foreground">
        Tracking money for more than one person?{" "}
        <ViewLink href="/settings/people" className="font-medium underline underline-offset-4 hover:text-foreground">Add people</ViewLink>
      </p>
      {!adding && (
        <div className="grid items-start gap-4 sm:grid-cols-2">
          <TrySample />
          {info && !info.replace_blocked && <BringOver />}
        </div>
      )}
    </div>
  );
}
