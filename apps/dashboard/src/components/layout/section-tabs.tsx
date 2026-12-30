"use client";

import { usePathname } from "next/navigation";
import ViewLink from "@/components/view-link";
import { useReviewCounts } from "@/lib/api";
import { locate } from "@/lib/navigation";
import { cn } from "@/lib/utils";

/** The pages of the section that is open. */
export default function SectionTabs() {
  const { section, page: current } = locate(usePathname());
  const counts = useReviewCounts();
  if (!section?.pages) return null;
  return (
    <nav aria-label={section.label} className="shrink-0 overflow-x-auto border-b px-4 sm:px-6">
      <ul className="flex min-w-max gap-5">
        {section.pages.map((page) => {
          const count = page.count && counts?.[page.count];
          return (
            <li key={page.href}>
              <ViewLink
                href={page.href}
                aria-current={page === current ? "page" : undefined}
                className={cn(
                  "block border-b-2 py-2.5 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring",
                  page === current ? "border-foreground text-foreground" : "border-transparent text-muted-foreground hover:text-foreground"
                )}
              >
                {page.label}
                {!!count && <span className="ml-1.5 text-xs font-normal tabular-nums text-muted-foreground">{count.toLocaleString("en-US")}</span>}
              </ViewLink>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
