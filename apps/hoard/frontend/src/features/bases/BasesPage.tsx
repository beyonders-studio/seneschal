import { keepPreviousData } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { CookingPot } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useListBases } from "@/api/generated/bases/bases";
import { BaseDialog } from "@/features/bases/BaseDialog";
import { BASES } from "@/features/bases/fields";
import { LayoutsButton, RecordTable } from "@/features/fields/records";
import { ItemList, useItemSearch } from "@/features/items/ItemList";

/** The bases list, under Stock. */
export function BasesPage() {
  const { t } = useTranslation("catalog");
  const navigate = useNavigate();
  const search = useItemSearch();
  const [archived, setArchived] = useState(false);
  const bases = useListBases(
    { ...search.params, ...(archived && { archived }) },
    { query: { placeholderData: keepPreviousData } }
  );
  const [adding, setAdding] = useState(false);

  return (
    <>
      <ItemList
        search={search}
        typed="base"
        list={bases}
        searchLabel={t("bases.search")}
        addLabel={t("bases.add")}
        onAdd={() => setAdding(true)}
        empty={{
          icon: <CookingPot />,
          title: t("bases.emptyTitle"),
          description: t("bases.emptyBody"),
        }}
        more={<LayoutsButton of={BASES} rows={bases.data?.items ?? []} />}
        archived={{ shown: archived, onShownChange: setArchived }}
      >
        {(table) => <RecordTable of={BASES} items={bases.data?.items ?? []} paged={table} />}
      </ItemList>
      <BaseDialog
        open={adding}
        onOpenChange={setAdding}
        onSaved={(base) =>
          void navigate({ to: "/stock/bases/$baseId", params: { baseId: String(base.id) } })
        }
      />
    </>
  );
}
