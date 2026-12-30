"use client";

import { useSearchParams } from "next/navigation";
import ViewLink from "@/components/view-link";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { formatCurrency } from "@/lib/currency";
import { ownerColor, ownerName, usePeople } from "@/lib/people";
import { cn } from "@/lib/utils";
import { switchHref, viewOf } from "@/lib/view";
import type { Overview } from "@/server/data/types";

/** Whose expenses make up the total. Each row leads to that person's numbers. */
export default function SpendingByPerson({ spending }: { spending: Overview["byPerson"] }) {
  const people = usePeople();
  const searchParams = useSearchParams();
  if (!spending.length) return null;
  const most = Math.max(...spending.map(({ expenses }) => expenses));
  return (
    <Card>
      <CardHeader><CardTitle><h2>Spending by person</h2></CardTitle></CardHeader>
      <CardContent>
        <ul className="-mx-2 space-y-1">
          {spending.map(({ ownerId, expenses }) => (
            <li key={ownerId}>
              <ViewLink
                href={switchHref("/", searchParams, viewOf(ownerId))}
                className="grid grid-cols-[1fr_auto] items-center gap-x-4 gap-y-1.5 rounded-md px-2 py-1.5 text-sm hover:bg-muted focus-visible:outline-2 focus-visible:outline-ring sm:grid-cols-[8rem_1fr_7rem]"
              >
                <span className="truncate font-medium">{ownerName(people, ownerId)}</span>
                <span className="text-right font-mono tabular-nums sm:order-last">{formatCurrency(expenses)}</span>
                <span aria-hidden="true" className="col-span-2 h-2 sm:col-span-1">
                  {expenses > 0 && <span className={cn("block h-full rounded-full", ownerColor(people, ownerId))} style={{ width: `${(expenses / most) * 100}%` }} />}
                </span>
              </ViewLink>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}
