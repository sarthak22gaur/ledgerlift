"use client";

import DataPage from "@/components/layout/data-page";
import { RuleFiles } from "@/components/settings/rule-files";
import RulesEditor, { type RulesData } from "./rules-editor";

export default function RulesPage() {
  return (
    <DataPage<RulesData> title="Settings" path="/api/rules" worksWithoutTransactions household>
      {(rules) => <div className="space-y-4"><RuleFiles /><RulesEditor {...rules} /></div>}
    </DataPage>
  );
}
