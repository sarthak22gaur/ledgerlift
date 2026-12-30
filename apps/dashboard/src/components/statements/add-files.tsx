"use client";

import { useEffect, useRef, useState } from "react";
import { mutate } from "swr";
import { FileUp, LoaderCircle, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { request } from "@/lib/api";
import { cn } from "@/lib/utils";

type Upload = { id: number; name: string; error?: string };

/** Where statements are dropped or picked. Files can be dropped anywhere on the page. */
export function AddFiles({ kinds = [], compact = false }: { kinds?: string[]; compact?: boolean }) {
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [uploads, setUploads] = useState<Upload[]>([]);
  const nextId = useRef(0);
  const queue = useRef(Promise.resolve());

  useEffect(() => {
    async function upload(id: number, file: File) {
      try {
        await request(`/api/imports/files?name=${encodeURIComponent(file.name)}`, { method: "POST", body: file });
        await Promise.all([mutate("/api/imports"), mutate("/api/status")]);
        setUploads((current) => current.filter((item) => item.id !== id));
      } catch (e) {
        const error = e instanceof Error ? e.message : "This file couldn't be added.";
        setUploads((current) => current.map((item) => (item.id === id ? { ...item, error } : item)));
      }
    }

    function add(files: File[], folders: string[] = []) {
      const added = files.map((file) => ({ id: nextId.current++, file }));
      const refused = folders.map((name) => (
        { id: nextId.current++, name, error: "This is a folder. Open it and drop the files inside." }
      ));
      setUploads((current) => [...current, ...refused, ...added.map(({ id, file }) => ({ id, name: file.name }))]);
      for (const { id, file } of added) queue.current = queue.current.then(() => upload(id, file));
    }

    const hasFiles = (event: DragEvent) => event.dataTransfer?.types.includes("Files");
    function over(event: DragEvent) {
      if (!hasFiles(event)) return;
      event.preventDefault(); // without it, the browser would open the file instead
      setDragging(true);
    }
    function leave(event: DragEvent) {
      if (!event.relatedTarget) setDragging(false); // left the window
    }
    function drop(event: DragEvent) {
      if (!hasFiles(event)) return;
      event.preventDefault();
      setDragging(false);
      const entries = [...event.dataTransfer!.items].map((item) => item.webkitGetAsEntry?.());
      const folders = entries.filter((entry) => entry?.isDirectory).map((entry) => entry!.name);
      add([...event.dataTransfer!.files].filter((file) => !folders.includes(file.name)), folders);
    }
    const picker = input.current!;
    function pick() {
      add([...picker.files!]);
      picker.value = ""; // so that the same file can be picked again
    }

    window.addEventListener("dragover", over);
    window.addEventListener("dragleave", leave);
    window.addEventListener("drop", drop);
    picker.addEventListener("change", pick);
    return () => {
      window.removeEventListener("dragover", over);
      window.removeEventListener("dragleave", leave);
      window.removeEventListener("drop", drop);
      picker.removeEventListener("change", pick);
    };
  }, []);

  return (
    <section aria-label="Add statements" className="space-y-3">
      <div
        className={cn(
          "flex rounded-lg border border-dashed transition-colors",
          compact ? "flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3" : "flex-col items-center p-8 text-center",
          dragging && "border-primary bg-muted/50",
        )}
      >
        <FileUp className={cn("size-6 text-muted-foreground", compact ? "hidden sm:block" : "mb-3")} aria-hidden="true" />
        <div className={cn(compact && "min-w-0 flex-1 basis-60")}>
          <h2 className={cn("font-semibold", !compact && "text-lg")}>{dragging ? "Drop them here" : "Add statements"}</h2>
          <p id="add-files-help" className={cn("max-w-lg text-sm text-muted-foreground", !compact && "mt-1")}>
            {compact ? "Drop new PDF or CSV files anywhere on this page." : "Drop PDF or CSV files from your bank here, as many as you like. They stay on this computer."}
          </p>
        </div>
        <Button className={cn(!compact && "mt-4")} aria-describedby="add-files-help" onClick={() => input.current?.click()}>Choose files</Button>
        <input ref={input} type="file" multiple accept=".pdf,.csv" className="hidden" aria-label="Statement files" />
        {kinds.length > 0 && (
          <details className="mt-4 max-w-lg text-xs text-muted-foreground">
            <summary className="cursor-pointer hover:text-foreground">Which banks work?</summary>
            <p className="mt-2">{kinds.join(", ")}.</p>
          </details>
        )}
      </div>
      {uploads.length > 0 && (
        <ul className="space-y-1 text-sm" aria-live="polite">
          {uploads.map((upload) => (
            <li key={upload.id} className="flex items-center gap-2 rounded-lg border px-3 py-2">
              {!upload.error && <LoaderCircle className="size-3.5 shrink-0 animate-spin text-muted-foreground" aria-hidden="true" />}
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium">{upload.name}</span>
                <span className={upload.error ? "text-destructive" : "sr-only"}>{upload.error ?? "Adding…"}</span>
              </span>
              {upload.error && (
                <Button
                  size="icon-sm" variant="ghost" aria-label={`Dismiss ${upload.name}`}
                  onClick={() => setUploads((current) => current.filter((item) => item.id !== upload.id))}
                >
                  <X />
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
