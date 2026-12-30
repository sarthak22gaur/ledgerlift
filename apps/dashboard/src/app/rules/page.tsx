"use client";

import DataPage from "@/components/layout/data-page";
import RulesEditor, { type RulesData } from "./rules-editor";

export default function RulesPage() {
  return (
    <DataPage<RulesData> title="Rules" path="/api/rules" worksWithoutTransactions>
      {(rules) => <RulesEditor {...rules} />}
    </DataPage>
  );
}
