"use client";

import { useState } from "react";
import DataPage from "@/components/layout/data-page";
import { ErrorText, Panel } from "@/components/settings/panel";
import { ReplaceLedger } from "@/components/settings/replace-ledger";
import { Button } from "@/components/ui/button";
import { postJson, request, useIsSample } from "@/lib/api";
import { formatSize, type AppInfo, type Counts, type Prepared } from "@/lib/app";
import { count } from "@/lib/statements";

type Backup = { id: string; size: number; counts: Counts };

function MakeBackup() {
  const [busy, setBusy] = useState(false);
  const [backup, setBackup] = useState<Backup | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function make() {
    setBusy(true);
    setBackup(null);
    setError(null);
    try {
      const made = await postJson<Backup>("/api/backup", {});
      const link = document.createElement("a");
      link.href = `/api/backup?id=${made.id}`;
      link.download = "";
      link.click();
      setBackup(made);
    } catch (e) {
      setError(e instanceof Error ? e.message : "The backup couldn't be made.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Panel
      title="Make a backup"
      description="One file with your whole ledger: statements, transactions, accounts, rules and your changes. It isn't locked with a password, so keep it somewhere private and off this computer, such as an external drive."
    >
      <Button disabled={busy} onClick={() => void make()}>{busy ? "Making the backup…" : "Download backup"}</Button>
      <p role="status" className="text-sm text-muted-foreground">
        {backup && `Your browser is saving the backup: ${count(backup.counts.transactions, "transaction")} and ${count(backup.counts["raw files"], "statement file")}, ${formatSize(backup.size)}.`}
      </p>
      <ErrorText>{error}</ErrorText>
    </Panel>
  );
}

function Restore({ blocked }: { blocked: string | null }) {
  const [file, setFile] = useState<File | null>(null);
  if (blocked) return <Panel title="Restore a backup"><p className="break-words text-sm">{blocked}</p></Panel>;
  return (
    <Panel title="Restore a backup" description="Choose a backup file to see what is in it. Nothing changes until you confirm.">
      <ReplaceLedger
        submitLabel="Check this backup"
        busyLabel="Checking the backup…"
        confirmLabel="Restore this backup"
        ready={!!file}
        prepare={() => request<Prepared>("/api/restore", { method: "POST", body: file })}
      >
        <label htmlFor="backup-file" className="mb-1 block text-xs font-medium text-muted-foreground">Backup file</label>
        <input
          id="backup-file" type="file" accept=".zip"
          className="block w-full max-w-md rounded-lg border border-input text-sm text-muted-foreground file:mr-3 file:border-0 file:bg-muted file:px-3 file:py-2 file:text-sm file:font-medium file:text-foreground focus-visible:outline-2 focus-visible:outline-ring"
          onChange={(event) => setFile(event.target.files?.[0] ?? null)}
        />
      </ReplaceLedger>
    </Panel>
  );
}

export default function BackupPage() {
  const sample = useIsSample();
  return (
    <DataPage<AppInfo> title="Settings" path="/api/info" worksWithoutTransactions household>
      {(info) => (
        <div className="mx-auto max-w-3xl space-y-6">
          {sample ? (
            <Panel title="Backup"><p className="text-sm">There is nothing to back up in the sample data. Exit it to back up your own ledger.</p></Panel>
          ) : (
            <><MakeBackup /><Restore blocked={info.replace_blocked} /></>
          )}
        </div>
      )}
    </DataPage>
  );
}
