import { ChevronLeft, ChevronRight } from "lucide-react";
import { Button, buttonVariants } from "@/components/ui/button";
import ViewLink from "@/components/view-link";

type PaginationProps = { page: number; pageSize: number; total: number; href: (page: number) => string };

export default function Pagination({ page, pageSize, total, href }: PaginationProps) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const step = (target: number, content: React.ReactNode) => (
    target >= 1 && target <= pages
      ? <ViewLink href={href(target)} className={buttonVariants({ variant: "outline", size: "sm" })}>{content}</ViewLink>
      : <Button variant="outline" size="sm" disabled>{content}</Button>
  );
  return (
    <nav aria-label="Pages" className="flex flex-wrap items-center justify-between gap-2">
      <p className="text-sm text-muted-foreground">
        {total > 0 ? `Showing ${(page - 1) * pageSize + 1}-${Math.min(page * pageSize, total)} of ${total}` : "No results"}
      </p>
      <div className="flex items-center gap-2">
        {step(page - 1, <><ChevronLeft className="size-4" />Previous</>)}
        <span className="text-sm text-muted-foreground">Page {page} of {pages}</span>
        {step(page + 1, <>Next<ChevronRight className="size-4" /></>)}
      </div>
    </nav>
  );
}
