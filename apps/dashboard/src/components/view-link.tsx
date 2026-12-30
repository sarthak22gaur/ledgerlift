"use client";

import Link from "next/link";
import { useView, viewHref, type View } from "@/lib/view";

type ViewLinkProps = Omit<React.ComponentProps<typeof Link>, "href"> & {
  href: string;
  view?: View; // to show someone else's numbers there
};

/** A link inside the app. It keeps showing the same person. */
export default function ViewLink({ href, view, ...props }: ViewLinkProps) {
  const current = useView();
  return <Link href={viewHref(href, view ?? current)} {...props} />;
}
