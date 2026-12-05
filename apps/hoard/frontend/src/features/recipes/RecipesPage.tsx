import { keepPreviousData } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { ScrollText } from "lucide-react";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import type { RecipeRead } from "@/api/generated/hoard.schemas";
import { useListRecipes } from "@/api/generated/recipes/recipes";
import { DataTable } from "@/components/DataTable";
import { useMovementLabels } from "@/features/adjustments/labels";
import { useQuantity } from "@/features/items/format";
import { ItemList, useItemSearch } from "@/features/items/ItemList";
import { useSettingsNames } from "@/features/settings/names";
import type { AppColumnDef } from "@/ui/lib/table";

/** What a recipe makes, as a link to its page. */
export function OutputLink({
  recipe,
}: {
  recipe: Pick<RecipeRead, "output" | "output_id" | "product_id" | "name" | "attributes">;
}) {
  const { item } = useMovementLabels();
  const name = item(recipe);
  if (recipe.output === "base")
    return (
      <Link
        to="/stock/bases/$baseId"
        params={{ baseId: String(recipe.output_id) }}
        className="hover:underline"
      >
        {name}
      </Link>
    );
  return (
    <Link
      to="/stock/products/$productId"
      params={{ productId: String(recipe.product_id) }}
      className="hover:underline"
    >
      {name}
    </Link>
  );
}

/** The recipes list, under Production: what each makes, and how much a batch
 *  makes of it. Recipes are added on a base's or a product's page. */
export function RecipesPage() {
  const { t } = useTranslation("recipes");
  const search = useItemSearch();
  const recipes = useListRecipes(search.params, {
    query: { placeholderData: keepPreviousData },
  });
  const quantity = useQuantity();
  const { unit } = useSettingsNames();
  const columns = useMemo<AppColumnDef<RecipeRead>[]>(
    () => [
      {
        id: "output",
        header: () => t("recipes.output"),
        cell: ({ row }) => <OutputLink recipe={row.original} />,
      },
      {
        id: "kind",
        header: () => t("recipes.kind"),
        cell: ({ row }) => t(`recipes.kinds.${row.original.output}`),
      },
      {
        id: "batch",
        header: () => <div className="text-right">{t("recipes.batch")}</div>,
        cell: ({ row }) => (
          <div className="text-right whitespace-nowrap tabular-nums">
            {row.original.output !== "bundle" &&
              [
                quantity(row.original.batch_quantity),
                row.original.unit_id && unit(row.original.unit_id),
              ]
                .filter(Boolean)
                .join(" ")}
          </div>
        ),
      },
      {
        id: "lines",
        header: () => <div className="text-right">{t("recipes.lines")}</div>,
        cell: ({ row }) => (
          <div className="text-right tabular-nums">{row.original.lines.length}</div>
        ),
      },
    ],
    [t, quantity, unit]
  );

  return (
    <ItemList
      search={search}
      list={recipes}
      searchLabel={t("recipes.search")}
      empty={{
        icon: <ScrollText />,
        title: t("recipes.emptyTitle"),
        description: t("recipes.emptyBody"),
      }}
    >
      {(table) => (
        <DataTable
          shownFrom={{ kind: "sm", lines: "sm" }}
          columns={columns}
          data={recipes.data?.items ?? []}
          getRowId={(recipe) => String(recipe.id)}
          {...table}
        />
      )}
    </ItemList>
  );
}
