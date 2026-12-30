"use client";

import { Moon, Sun } from "lucide-react";
import { Button } from "@/components/ui/button";
import RefreshStatus from "@/components/layout/refresh-status";
import { useViewTitle, ViewSwitch } from "@/components/people/view-switch";

type HeaderProps = {
  pageTitle: string;
  /** Optional slot rendered to the left of the dark-mode toggle. */
  children?: React.ReactNode;
};

export default function Header({ pageTitle, children }: HeaderProps) {
  const shown = useViewTitle();

  function toggle() {
    const dark = document.documentElement.classList.toggle("dark");
    try {
      localStorage.setItem("theme", dark ? "dark" : "light"); // applied before the next page shows
    } catch {
      // The browser doesn't let this page keep anything.
    }
  }

  return (
    <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b bg-background px-4 sm:px-6">
      <h1 className="truncate text-lg font-semibold tracking-tight">{pageTitle}{shown && <span className="sr-only">, {shown}</span>}</h1>

      <div className="flex shrink-0 items-center gap-2">
        <ViewSwitch />
        <RefreshStatus />
        {children}
        <Button variant="ghost" size="icon" onClick={toggle} aria-label="Toggle dark mode">
          <Sun className="hidden size-4 dark:block" />
          <Moon className="size-4 dark:hidden" />
        </Button>
      </div>
    </header>
  );
}
