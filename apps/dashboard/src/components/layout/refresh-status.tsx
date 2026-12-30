"use client";

import { useEffect, useRef } from "react";
import { LoaderCircle } from "lucide-react";
import { refetchAll, useRefreshStatus } from "@/lib/api";

/** Says that categories are being updated, and loads the page's data again afterwards. */
export default function RefreshStatus() {
  const { data } = useRefreshStatus();
  const finished = data?.refreshes;
  const seen = useRef(finished);

  useEffect(() => {
    if (seen.current !== undefined && finished !== undefined && finished !== seen.current) void refetchAll();
    seen.current = finished ?? seen.current;
  }, [finished]);

  return (
    <span role="status" className="flex shrink-0 items-center gap-1.5 text-xs text-muted-foreground">
      {data?.refreshing && (
        <>
          <LoaderCircle className="size-3 animate-spin" aria-hidden="true" />
          Updating categories…
        </>
      )}
    </span>
  );
}

export function RefreshError() {
  const { data } = useRefreshStatus();
  if (!data?.error || data.refreshing) return null;
  return (
    <p role="alert" className="border-b bg-destructive/5 px-6 py-2 text-xs text-destructive">{data.error}</p>
  );
}
