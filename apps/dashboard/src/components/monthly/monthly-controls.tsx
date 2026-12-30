"use client";

import { useTransition } from "react";
import { useRouter } from "next/navigation";
import { ChevronDown, ChevronLeft, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { accountName, formatInstitution } from "@/lib/display-names";
import { monthlyUrl, parseMonth, shiftMonth } from "@/lib/monthly";
import { useView, viewHref } from "@/lib/view";
import type { FilterParams, NamedAccount } from "@/server/data/types";

type MonthlyControlsProps = {
  month: string;
  filters: FilterParams;
  institutions: string[];
  accounts: NamedAccount[];
};

export default function MonthlyControls({ month, filters, institutions, accounts }: MonthlyControlsProps) {
  const router = useRouter();
  const view = useView();
  const [pending, startTransition] = useTransition();
  function navigate(nextMonth: string, nextFilters = filters) {
    startTransition(() => router.push(viewHref(monthlyUrl(nextMonth, nextFilters), view)));
  }

  return (
    <div className="flex flex-wrap items-end gap-3" aria-busy={pending}>
      <div className="space-y-1.5">
        <label htmlFor="monthly-month" className="text-xs font-medium text-muted-foreground">Month</label>
        <div className="flex items-center gap-1.5">
          <Button variant="outline" size="icon-lg" aria-label="Previous month" disabled={pending || month === "1000-01"} onClick={() => navigate(shiftMonth(month, -1))}>
            <ChevronLeft className="size-4" />
          </Button>
          <Input id="monthly-month" type="month" min="1000-01" max="9999-12" value={month} disabled={pending} className="h-9 w-44" onChange={(event) => {
            const nextMonth = parseMonth(event.target.value);
            if (nextMonth) navigate(nextMonth);
          }} />
          <Button variant="outline" size="icon-lg" aria-label="Next month" disabled={pending || month === "9999-12"} onClick={() => navigate(shiftMonth(month, 1))}>
            <ChevronRight className="size-4" />
          </Button>
        </div>
      </div>
      {([
        { key: "institutions", label: "Banks", options: institutions, name: formatInstitution },
        { key: "accounts", label: "Accounts", options: accounts.map(({ id }) => String(id)), name: (id: string) => accountName(accounts, Number(id)) },
      ] as const).map(({ key, label, options, name }) => {
        const selected = (filters[key] ?? []).map(String);
        const chosen = selected.length ? `${selected.length} selected` : `All ${label.toLowerCase()}`;
        const choices = [...new Set([...options, ...selected])];
        const choose = (next: string[]) => navigate(month, {
          ...filters, [key]: next.length ? (key === "accounts" ? next.map(Number) : next) : undefined,
        });
        return (
          <div className="space-y-1.5" key={key}>
            <span className="block text-xs font-medium text-muted-foreground">{label}</span>
            <DropdownMenu>
              <DropdownMenuTrigger render={<Button variant="outline" size="lg" disabled={pending} aria-label={`${label}: ${chosen}`} />}>
                {chosen}
                <ChevronDown className="size-3.5 text-muted-foreground" />
              </DropdownMenuTrigger>
              <DropdownMenuContent className="min-w-56 max-w-80">
                <DropdownMenuItem onClick={() => choose([])}>All {label.toLowerCase()}</DropdownMenuItem>
                {choices.map((option) => (
                  <DropdownMenuCheckboxItem key={option} checked={selected.includes(option)} onCheckedChange={(checked) => {
                    choose(checked ? [...selected, option] : selected.filter((value) => value !== option));
                  }}>{name(option)}</DropdownMenuCheckboxItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        );
      })}
      <span role="status" className="sr-only">{pending ? "Updating…" : ""}</span>
    </div>
  );
}
