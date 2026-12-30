"use client";

import { accountName, formatInstitution } from "@/lib/display-names";
import { useCallback, useEffect, useRef, useState, useTransition } from "react";
import { useSearchParams, useRouter, usePathname } from "next/navigation";
import { format, parse } from "date-fns";
import { Search, CalendarIcon, DollarSign, X } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Popover, PopoverTrigger, PopoverContent } from "@/components/ui/popover";
import { Calendar } from "@/components/ui/calendar";
import {
  Select,
  SelectTrigger,
  SelectContent,
  SelectItem,
  SelectValue,
} from "@/components/ui/select";
import { getActiveFilterCount, parseFilters } from "@/lib/filters";
import { parseView, viewHref } from "@/lib/view";
import type { NamedAccount } from "@/server/data/types";

type FilterInputProps = Omit<React.ComponentProps<typeof Input>, "value" | "defaultValue"> & {
  value: string;
  onApply: (value: string) => void;
};

/** Applies what was typed on Enter or when it loses focus, and follows the filter when that changes elsewhere. */
function FilterInput({ value, onApply, ...props }: FilterInputProps) {
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { input.current!.value = value; }, [value]);
  return (
    <Input
      ref={input}
      defaultValue={value}
      onKeyDown={(e) => { if (e.key === "Enter") onApply(e.currentTarget.value); }}
      onBlur={(e) => { if (e.target.value !== value) onApply(e.target.value); }}
      {...props}
    />
  );
}

type FilterBarProps = {
  institutions?: string[];
  accounts?: NamedAccount[];
  categories?: string[];
  /** Offer to list only transfers with others of the household. */
  householdTransfers?: boolean;
};

export default function FilterBar({
  institutions = [],
  accounts = [],
  categories = [],
  householdTransfers = false,
}: FilterBarProps) {
  const searchParams = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const [, startTransition] = useTransition();

  const filters = parseFilters(searchParams);
  const account = String(filters.accounts?.[0] ?? "");
  const activeCount = getActiveFilterCount(filters);

  const updateParam = useCallback(
    (key: string, value: string | null) => {
      const params = new URLSearchParams(searchParams.toString());
      if (value != null && value !== "") {
        params.set(key, value);
      } else {
        params.delete(key);
      }
      params.delete("page");
      startTransition(() => {
        router.push(`${pathname}?${params.toString()}`);
      });
    },
    [searchParams, router, pathname, startTransition]
  );

  const bar = useRef<HTMLDivElement>(null);
  const clearAll = useCallback(() => {
    // Text that was typed but not applied yet isn't in the URL.
    bar.current!.querySelectorAll("input").forEach((input) => { input.value = ""; });
    startTransition(() => {
      router.push(viewHref(pathname, parseView(searchParams)));
    });
  }, [router, pathname, searchParams, startTransition]);

  const startDate = filters.startDate
    ? parse(filters.startDate, "yyyy-MM-dd", new Date())
    : undefined;
  const endDate = filters.endDate
    ? parse(filters.endDate, "yyyy-MM-dd", new Date())
    : undefined;

  const [startOpen, setStartOpen] = useState(false);
  const [endOpen, setEndOpen] = useState(false);

  return (
    <div ref={bar} className="flex flex-wrap items-center gap-2">
      {/* Search — full width on mobile, constrained on desktop */}
      <div className="relative w-full lg:max-w-xs lg:flex-1">
        <Search className="absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
        <FilterInput
          placeholder="Search..."
          aria-label="Search"
          value={filters.search ?? ""}
          className="pl-8 h-9 text-sm"
          onApply={(value) => updateParam("search", value)}
        />
      </div>

      {/* Date pickers */}
      <Popover open={startOpen} onOpenChange={setStartOpen}>
        <PopoverTrigger className="inline-flex flex-1 lg:flex-none items-center gap-1.5 h-9 px-3 text-sm font-normal rounded-md border border-input bg-background hover:bg-accent hover:text-accent-foreground justify-start focus-visible:outline-2 focus-visible:outline-ring">
          <CalendarIcon className="size-3.5 text-muted-foreground" />
          {startDate ? format(startDate, "MMM d, yyyy") : <span className="text-muted-foreground">From</span>}
        </PopoverTrigger>
        <PopoverContent className="w-auto p-0" align="start">
          <Calendar mode="single" selected={startDate} onSelect={(date) => { updateParam("startDate", date ? format(date, "yyyy-MM-dd") : ""); setStartOpen(false); }} defaultMonth={startDate} />
        </PopoverContent>
      </Popover>

      <Popover open={endOpen} onOpenChange={setEndOpen}>
        <PopoverTrigger className="inline-flex flex-1 lg:flex-none items-center gap-1.5 h-9 px-3 text-sm font-normal rounded-md border border-input bg-background hover:bg-accent hover:text-accent-foreground justify-start focus-visible:outline-2 focus-visible:outline-ring">
          <CalendarIcon className="size-3.5 text-muted-foreground" />
          {endDate ? format(endDate, "MMM d, yyyy") : <span className="text-muted-foreground">To</span>}
        </PopoverTrigger>
        <PopoverContent className="w-auto p-0" align="start">
          <Calendar mode="single" selected={endDate} onSelect={(date) => { updateParam("endDate", date ? format(date, "yyyy-MM-dd") : ""); setEndOpen(false); }} defaultMonth={endDate} />
        </PopoverContent>
      </Popover>

      {/* Selects */}
      <Select value={filters.institutions?.[0] ?? ""} onValueChange={(v) => updateParam("institutions", v)}>
        <SelectTrigger aria-label="Bank" className="h-9 flex-1 lg:flex-none lg:w-auto text-sm"><SelectValue>{(v: string) => (v ? formatInstitution(v) : <span className="text-muted-foreground">Bank</span>)}</SelectValue></SelectTrigger>
        <SelectContent alignItemWithTrigger={false}>
          <SelectItem value="">All banks</SelectItem>
          {institutions.map((i) => <SelectItem key={i} value={i}>{formatInstitution(i)}</SelectItem>)}
        </SelectContent>
      </Select>

      <Select value={account} onValueChange={(v) => updateParam("accounts", v)}>
        <SelectTrigger aria-label="Account" className="h-9 flex-1 lg:flex-none lg:w-auto text-sm">
          <SelectValue>{(v: string) => (v ? accountName(accounts, Number(v)) : <span className="text-muted-foreground">Account</span>)}</SelectValue>
        </SelectTrigger>
        <SelectContent alignItemWithTrigger={false} className="w-auto">
          <SelectItem value="">All accounts</SelectItem>
          {[...new Set([...accounts.map(({ id }) => String(id)), account])].filter(Boolean).map((a) => <SelectItem key={a} value={a}>{accountName(accounts, Number(a))}</SelectItem>)}
        </SelectContent>
      </Select>

      <Select value={filters.categories?.[0] ?? ""} onValueChange={(v) => updateParam("categories", v)}>
        <SelectTrigger aria-label="Category" className="h-9 flex-1 lg:flex-none lg:w-auto text-sm"><SelectValue placeholder="Category" /></SelectTrigger>
        <SelectContent alignItemWithTrigger={false}>
          <SelectItem value="">All categories</SelectItem>
          {categories.map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}
        </SelectContent>
      </Select>

      <Select value={filters.direction ?? ""} onValueChange={(v) => updateParam("direction", v)}>
        <SelectTrigger aria-label="Money in or out" className="h-9 flex-1 lg:flex-none lg:w-auto text-sm"><SelectValue>{(v: string) => ({ debit: "Money out", credit: "Money in" })[v] ?? <span className="text-muted-foreground">In or out</span>}</SelectValue></SelectTrigger>
        <SelectContent alignItemWithTrigger={false}>
          <SelectItem value="">In or out</SelectItem>
          <SelectItem value="debit">Money out</SelectItem>
          <SelectItem value="credit">Money in</SelectItem>
        </SelectContent>
      </Select>

      {/* Min/Max amount — new row on mobile, inline on desktop */}
      <div className="flex w-full lg:w-auto items-center gap-1.5">
        <DollarSign className="hidden lg:block size-3.5 text-muted-foreground shrink-0" />
        <div className="relative flex-1 lg:w-24 lg:flex-none">
          <FilterInput
            type="number"
            placeholder="Min"
            aria-label="Minimum amount"
            value={filters.minAmount != null ? String(filters.minAmount) : ""}
            className="h-9 text-sm tabular-nums"
            onApply={(value) => updateParam("minAmount", value)}
          />
        </div>
        <span className="text-xs text-muted-foreground">–</span>
        <div className="relative flex-1 lg:w-24 lg:flex-none">
          <FilterInput
            type="number"
            placeholder="Max"
            aria-label="Maximum amount"
            value={filters.maxAmount != null ? String(filters.maxAmount) : ""}
            className="h-9 text-sm tabular-nums"
            onApply={(value) => updateParam("maxAmount", value)}
          />
        </div>
      </div>

      {householdTransfers && (
        <Button
          variant={filters.householdTransfersOnly ? "secondary" : "outline"} aria-pressed={!!filters.householdTransfersOnly} className="h-9 font-normal"
          onClick={() => updateParam("householdTransfersOnly", filters.householdTransfersOnly ? null : "true")}
        >
          Household transfers
        </Button>
      )}

      {activeCount > 0 && (
        <Button variant="ghost" size="sm" onClick={clearAll} className="h-9 gap-1 text-xs text-muted-foreground shrink-0">
          <X className="size-3" /> Clear
        </Button>
      )}
    </div>
  );
}
