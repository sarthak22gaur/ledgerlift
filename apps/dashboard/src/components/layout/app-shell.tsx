"use client";

import { useState } from "react";
import { Menu } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetTrigger,
  SheetContent,
} from "@/components/ui/sheet";
import Sidebar from "@/components/layout/sidebar";
import Header from "@/components/layout/header";
import { RefreshError } from "@/components/layout/refresh-status";
import SampleBar from "@/components/layout/sample-bar";
import SectionTabs from "@/components/layout/section-tabs";

type AppShellProps = {
  pageTitle: string;
  children: React.ReactNode;
};

export default function AppShell({ pageTitle, children }: AppShellProps) {
  const [mobileOpen, setMobileOpen] = useState(false);

  return (
    <div className="flex h-dvh overflow-hidden bg-background">
      {/* Desktop sidebar */}
      <div className="hidden lg:block">
        <Sidebar />
      </div>

      {/* Mobile sidebar (sheet) */}
      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
          <Header pageTitle={pageTitle}>
            <SheetTrigger
              render={
                <Button
                  variant="ghost"
                  size="icon"
                  className="lg:hidden"
                  aria-label="Open navigation"
                />
              }
            >
              <Menu className="size-4" />
            </SheetTrigger>
          </Header>

          <SampleBar />
          <RefreshError />
          <SectionTabs />
          <main tabIndex={0} className="flex-1 overflow-y-auto p-4 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring sm:p-6">{children}</main>
        </div>

        <SheetContent side="left" className="w-60 p-0" aria-label="Navigation">
          <Sidebar className="border-r-0" onNavigate={() => setMobileOpen(false)} />
        </SheetContent>
      </Sheet>
    </div>
  );
}
