"use client";

import { useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Check, ChevronDown, UsersRound } from "lucide-react";
import { Initials } from "@/components/people/initials";
import type { AccountsData } from "@/components/statements/accounts-editor";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuCheckboxItem, DropdownMenuContent, DropdownMenuRadioGroup, DropdownMenuRadioItem,
  DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { useApi } from "@/lib/api";
import { locate } from "@/lib/navigation";
import { usePeople } from "@/lib/people";
import { parseView, switchHref, useView, viewName } from "@/lib/view";

/** Settings are for the whole household. Only what is exported depends on whose numbers are shown. */
function followsView(pathname: string): boolean {
  const { section, page } = locate(pathname);
  return section?.label !== "Settings" || page?.href === "/settings";
}

/** Whose numbers the page shows, or nothing where there is no choice. */
export function useViewTitle(): string | null {
  const people = usePeople();
  const view = useView();
  return followsView(usePathname()) && people.length > 1 ? viewName(people, view) : null;
}

/** Chooses whose numbers to show. A menu, or on phones a sheet from the bottom. */
export function ViewSwitch() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const people = usePeople();
  const title = useViewTitle();
  const accounts = useApi<AccountsData>("/api/rules/accounts").data?.accounts ?? [];
  const [sheetOpen, setSheetOpen] = useState(false);
  if (title === null) return null;

  const view = parseView(searchParams);
  const person = people.find(({ id }) => String(id) === view.person);
  const hasShared = accounts.some((account) => account.ownerId === null);
  const choices = [
    { value: "", label: "Everyone" },
    ...people.map(({ id, name }) => ({ value: String(id), label: name })),
    ...(hasShared || view.person === "shared" ? [{ value: "shared", label: "Shared" }] : []),
  ];
  const show = (value: string, shared: boolean) => (
    router.push(switchHref(pathname, searchParams, { person: value || null, shared: shared && value !== "" && value !== "shared" }))
  );
  const offersShared = hasShared || view.shared;
  const label = `Showing ${title}. Change whose numbers to show`;
  const sign = view.person === null || (!person && view.person !== "shared")
    ? <UsersRound className="size-4" aria-hidden="true" />
    : <Initials people={people} owner={person?.id ?? null} named />;

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger render={<Button variant="outline" className="hidden max-w-56 sm:inline-flex" aria-label={label} />}>
          {sign}<span className="truncate">{title}</span><ChevronDown className="size-3.5 text-muted-foreground" aria-hidden="true" />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-auto min-w-48 max-w-80">
          <DropdownMenuRadioGroup value={view.person ?? ""} onValueChange={(value: string) => show(value, view.shared)}>
            {choices.map(({ value, label }) => <DropdownMenuRadioItem key={value} value={value} closeOnClick>{label}</DropdownMenuRadioItem>)}
          </DropdownMenuRadioGroup>
          {offersShared && (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuCheckboxItem checked={view.shared} disabled={!person} onCheckedChange={(checked) => show(view.person!, checked)}>
                Include shared
              </DropdownMenuCheckboxItem>
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>

      <Sheet open={sheetOpen} onOpenChange={setSheetOpen}>
        <SheetTrigger render={<Button variant="outline" className="px-2 sm:hidden" aria-label={label} />}>
          {sign}<ChevronDown className="size-3.5 text-muted-foreground" aria-hidden="true" />
        </SheetTrigger>
        <SheetContent side="bottom" className="max-h-[85dvh] gap-0 overflow-y-auto pb-4">
          <SheetHeader><SheetTitle>Whose numbers?</SheetTitle></SheetHeader>
          <ul>
            {choices.map(({ value, label }) => {
              const chosen = value === (view.person ?? "");
              return (
                <li key={value}>
                  <button
                    type="button" aria-current={chosen ? "true" : undefined}
                    className="flex min-h-11 w-full items-center gap-3 px-4 text-left text-base hover:bg-muted focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"
                    onClick={() => { setSheetOpen(false); show(value, view.shared); }}
                  >
                    <span className="min-w-0 flex-1 truncate">{label}</span>{chosen && <Check className="size-4 shrink-0" aria-hidden="true" />}
                  </button>
                </li>
              );
            })}
          </ul>
          {offersShared && person && (
            <label className="mt-2 flex min-h-11 cursor-pointer items-center gap-3 border-t px-4 text-base">
              <input type="checkbox" className="size-5 accent-primary" checked={view.shared} onChange={(event) => show(view.person!, event.target.checked)} />
              Include shared
            </label>
          )}
        </SheetContent>
      </Sheet>
    </>
  );
}
