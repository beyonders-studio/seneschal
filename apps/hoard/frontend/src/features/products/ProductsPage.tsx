import { keepPreviousData } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { Package } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useListProducts } from "@/api/generated/products/products";
import { LayoutsButton, RecordTable } from "@/features/fields/records";
import { ItemList, useItemSearch } from "@/features/items/ItemList";
import { PRODUCTS } from "@/features/products/fields";
import { ProductDialog } from "@/features/products/ProductDialog";

/** The products list, under Stock. */
export function ProductsPage() {
  const { t } = useTranslation("catalog");
  const navigate = useNavigate();
  const search = useItemSearch();
  const [archived, setArchived] = useState(false);
  const products = useListProducts(
    { ...search.params, ...(archived && { archived }) },
    { query: { placeholderData: keepPreviousData } }
  );
  const [adding, setAdding] = useState(false);

  return (
    <>
      <ItemList
        search={search}
        typed="product"
        list={products}
        searchLabel={t("products.search")}
        addLabel={t("products.add")}
        onAdd={() => setAdding(true)}
        empty={{
          icon: <Package />,
          title: t("products.emptyTitle"),
          description: t("products.emptyBody"),
        }}
        more={<LayoutsButton of={PRODUCTS} rows={products.data?.items ?? []} />}
        archived={{ shown: archived, onShownChange: setArchived }}
      >
        {(table) => <RecordTable of={PRODUCTS} items={products.data?.items ?? []} paged={table} />}
      </ItemList>
      <ProductDialog
        open={adding}
        onOpenChange={setAdding}
        onSaved={(product) =>
          void navigate({
            to: "/stock/products/$productId",
            params: { productId: String(product.id) },
          })
        }
      />
    </>
  );
}
