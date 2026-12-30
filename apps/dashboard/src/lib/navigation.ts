import { ArrowLeftRight, ChartNoAxesCombined, FileText, House, ListChecks, Settings } from "lucide-react";

export type Page = { label: string; href: string; /** Which of the review counts its tab shows. */ count?: keyof ReviewCounts };
export type Section = Page & { icon: React.ComponentType<{ className?: string }>; pages?: Page[] };

/** How many transactions each review page has, and how many questions about transfers. */
export type ReviewCounts = { categorization: number; unresolved: number; transfers: number; possibleTransfers: number };

export const SECTIONS: Section[] = [
  { label: "Home", href: "/", icon: House },
  { label: "Transactions", href: "/transactions", icon: ArrowLeftRight },
  {
    label: "Spending", href: "/monthly", icon: ChartNoAxesCombined,
    pages: [
      { label: "Month", href: "/monthly" },
      { label: "Categories", href: "/categories" },
      { label: "Merchants", href: "/merchants" },
      { label: "Calendar", href: "/calendar" },
    ],
  },
  {
    label: "Statements", href: "/statements", icon: FileText,
    pages: [{ label: "Statements", href: "/statements" }, { label: "Accounts", href: "/accounts" }],
  },
  {
    label: "Review", href: "/review/unresolved", icon: ListChecks,
    pages: [
      { label: "Uncategorized", href: "/review/unresolved", count: "unresolved" },
      { label: "Check categories", href: "/review/categorization", count: "categorization" },
      { label: "Transfers", href: "/review/transfers", count: "transfers" },
    ],
  },
  {
    label: "Settings", href: "/rules", icon: Settings,
    pages: [
      { label: "Rules", href: "/rules" },
      { label: "People", href: "/settings/people" },
      { label: "Data", href: "/settings" },
      { label: "Backup", href: "/settings/backup" },
      { label: "About", href: "/settings/about" },
    ],
  },
];

const isWithin = (pathname: string, href: string) => pathname === href || pathname.startsWith(`${href}/`);

/** The section and the page of it that a path belongs to. */
export function locate(path: string): { section?: Section; page?: Page } {
  const pathname = path.replace(/\/+$/, "") || "/";
  for (const section of SECTIONS) {
    const page = (section.pages ?? [section])
      .filter(({ href }) => isWithin(pathname, href))
      .sort((a, b) => b.href.length - a.href.length)[0];
    if (page) return { section, page };
  }
  return {};
}
