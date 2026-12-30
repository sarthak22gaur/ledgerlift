"use client";

import { usePathname } from "next/navigation";
import { BarChart3 } from "lucide-react";
import ViewLink from "@/components/view-link";
import { useReviewCounts } from "@/lib/api";
import { locate, SECTIONS } from "@/lib/navigation";
import { cn } from "@/lib/utils";

export default function Sidebar({ className, onNavigate }: { className?: string; onNavigate?: () => void }) {
  const { section: current } = locate(usePathname());
  const counts = useReviewCounts();

  return (
    <aside className={cn("flex h-full w-60 flex-col border-r bg-background", className)}>
      <div className="flex h-14 items-center gap-2 border-b px-4">
        <BarChart3 className="size-5 text-primary" aria-hidden="true" />
        <span className="text-base font-semibold tracking-tight">LedgerLift</span>
      </div>

      <nav aria-label="Main" className="flex flex-1 flex-col gap-1 overflow-y-auto p-3">
        {SECTIONS.map((section) => {
          const Icon = section.icon;
          const active = section === current;
          // Only what the user has to settle. The other pages of Review are double-checks.
          const count = section.label === "Review" ? counts?.unresolved ?? 0 : 0;
          return (
            <ViewLink
              key={section.href}
              href={section.href}
              onClick={onNavigate}
              aria-current={active ? "true" : undefined}
              className={cn(
                "flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-ring",
                active ? "bg-muted text-foreground" : "text-muted-foreground hover:bg-muted/50 hover:text-foreground"
              )}
            >
              <Icon className="size-4 shrink-0" />
              <span className="flex-1">{section.label}</span>
              {count > 0 && (
                <span className="rounded-full bg-secondary px-2 py-0.5 text-xs tabular-nums text-secondary-foreground">
                  {count.toLocaleString("en-US")}<span className="sr-only"> without a category</span>
                </span>
              )}
            </ViewLink>
          );
        })}
      </nav>
    </aside>
  );
}
