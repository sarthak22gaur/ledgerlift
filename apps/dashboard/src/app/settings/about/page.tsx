"use client";

import { useId, useState } from "react";
import { mutate } from "swr";
import { X } from "lucide-react";
import DataPage from "@/components/layout/data-page";
import { ErrorText, Panel } from "@/components/settings/panel";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { postJson, useApi } from "@/lib/api";
import type { AppInfo } from "@/lib/app";

type AppSettings = { allowed_addresses: string[] };

function Addresses() {
  const id = useId();
  const settings = useApi<AppSettings>("/api/settings");
  const [added, setAdded] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const addresses = settings.data?.allowed_addresses ?? [];

  async function save(next: string[]) {
    setSaving(true);
    setError(null);
    try {
      await mutate("/api/settings", await postJson<AppSettings>("/api/settings", { allowed_addresses: next }, "PUT"), { revalidate: false });
      setAdded("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "The address couldn't be saved.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Panel
      title="Other addresses"
      description="LedgerLift only opens on this computer. If you set up your own way to reach it from another device, such as Tailscale, add that name here. Most people don't need this."
    >
      <p className="rounded-md border border-amber-500/50 bg-amber-500/10 px-3 py-2 text-sm">
        <strong className="font-semibold">Anyone who can open that address can see and change everything.</strong> LedgerLift has no password.
      </p>
      {addresses.length > 0 && (
        <ul className="divide-y rounded-lg border text-sm">
          {addresses.map((address) => (
            <li key={address} className="flex items-center gap-2 px-3 py-1.5">
              <span className="min-w-0 flex-1 break-all font-mono text-xs">{address}</span>
              <Button size="icon-sm" variant="ghost" disabled={saving} aria-label={`Remove ${address}`} onClick={() => void save(addresses.filter((a) => a !== address))}><X /></Button>
            </li>
          ))}
        </ul>
      )}
      <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => { event.preventDefault(); void save([...addresses, added]); }}>
        <div className="min-w-0 flex-1 basis-60">
          <label htmlFor={id} className="mb-1 block text-xs font-medium text-muted-foreground">Name of the address</label>
          <Input id={id} value={added} placeholder="my-mac.example.ts.net" spellCheck={false} onChange={(event) => setAdded(event.target.value)} />
        </div>
        <Button type="submit" variant="outline" disabled={saving || !added.trim() || !settings.data}>Allow this address</Button>
      </form>
      <ErrorText>{error ?? settings.error?.message}</ErrorText>
    </Panel>
  );
}

function Quit({ onClosed }: { onClosed: () => void }) {
  const [error, setError] = useState<string | null>(null);
  async function quit() {
    try {
      await postJson("/api/quit", {});
      onClosed();
    } catch (e) {
      setError(e instanceof Error ? e.message : "LedgerLift couldn't be closed.");
    }
  }
  return (
    <Panel title="Close LedgerLift" description="It keeps running after you close this tab. Your data is saved either way.">
      <Button variant="outline" onClick={() => void quit()}>Close LedgerLift</Button>
      <ErrorText>{error}</ErrorText>
    </Panel>
  );
}

export default function AboutPage() {
  const [closed, setClosed] = useState(false);
  if (closed) {
    return (
      <div role="status" className="flex flex-1 flex-col items-center justify-center p-8 text-center">
        <h1 className="text-lg font-semibold">LedgerLift is closed</h1>
        <p className="mt-2 text-sm text-muted-foreground">You can close this tab.</p>
      </div>
    );
  }
  return (
    <DataPage<AppInfo> title="Settings" path="/api/info" worksWithoutTransactions household>
      {(info) => (
        <div className="mx-auto max-w-3xl space-y-6">
          <Panel title="LedgerLift" description={`Version ${info.version}`}>
            <p className="text-sm">The log helps to find out what went wrong. It can name your files and merchants, so look through it before you share it.</p>
            <a href="/api/log" download className={buttonVariants({ variant: "outline" })}>Download log</a>
          </Panel>
          <Addresses />
          <Quit onClosed={() => setClosed(true)} />
        </div>
      )}
    </DataPage>
  );
}
