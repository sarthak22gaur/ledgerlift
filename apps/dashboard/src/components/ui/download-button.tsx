"use client";

import { useState } from "react";
import { ErrorText } from "@/components/settings/panel";
import { Button } from "@/components/ui/button";
import { download } from "@/lib/api";

type DownloadButtonProps = Pick<React.ComponentProps<typeof Button>, "variant" | "children"> & { path: string };

/** Saves a file from the app, or says why it can't. */
export function DownloadButton({ path, variant, children }: DownloadButtonProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await download(path);
    } catch (e) {
      setError(e instanceof Error ? e.message : "The file couldn't be saved.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Button type="button" variant={variant} disabled={busy} onClick={() => void save()}>{children}</Button>
      <ErrorText>{error}</ErrorText>
    </>
  );
}
