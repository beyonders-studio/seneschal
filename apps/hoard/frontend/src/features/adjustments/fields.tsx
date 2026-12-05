import { X } from "lucide-react";
import { Suspense, useState } from "react";
import { useTranslation } from "react-i18next";

import { useListBases } from "@/api/generated/bases/bases";
import type {
  ItemKind,
  ItemStatus,
  MaterialDetail,
  ProductDetail,
} from "@/api/generated/hoard.schemas";
import { useListMaterials } from "@/api/generated/materials/materials";
import { readProduct, useListProducts } from "@/api/generated/products/products";
import { toast } from "@/components/Toaster";
import { IdSelect } from "@/features/items/IdSelect";
import { MaterialDialog } from "@/features/materials/MaterialDialog";
import { ProductDialog } from "@/features/products/ProductDialog";
import { useVariationName } from "@/features/products/variations";
import { IncludeArchived } from "@/features/search/records";
import { errorMessage } from "@/lib/errors";
import { useSession } from "@/session";
import { Button } from "@/ui/button";
import { Combobox, type ComboboxItem } from "@/ui/combobox";
import { Field } from "@/ui/field";

/** The most materials, bases and products the item picker lists, each, for a search. */
const MATCHES = 50;

/** The units an item's quantities are in as a purchase buys it: the unit it
 *  is bought in, and the unit its stock is counted in. A material bought in
 *  its tracking unit is bought in that; a variation counts in units of
 *  itself, and is bought one at a time unless it names a purchase unit. */
export type ItemUnits = { purchase: number | null; tracking: number | null };

/** What the item picker can add: a material, or a product with its default variation. */
type AddableKind = "material" | "product";

/** Every kind of item. */
const EVERY_KIND: readonly ItemKind[] = ["material", "base", "variation"];
/** The kinds a purchase buys. */
const BOUGHT_KINDS: readonly ItemKind[] = ["material", "variation"];

/**
 * An item to move: a material, a base or a product's variation, of `kinds`;
 * or, with `bought`, what a purchase buys: any material, one that keeps no
 * stock included, or a variation of a product that is not a bundle. Without
 * `bundles`, a bundle's variations are left out, a bundle having no stock of
 * its own; they are offered unless `bought`. A product
 * with several variations is picked first, then one of them; a product with
 * one is that one. `chosen` names `value` when the field opens with it set;
 * `clearLabel` offers picking none, as that button's name. Archived items
 * are left out unless asked for: by the field's own switch, or by
 * `archived` from a switch its caller holds for several fields. `onUnits`
 * takes the units of each item picked. The search offers adding a material or
 * a product, of the kinds it lists and unless the session is read-only, named
 * what was typed; once saved it is picked.
 */
export function ItemField({
  label,
  value,
  onChange,
  chosen = null,
  bought = false,
  kinds = bought ? BOUGHT_KINDS : EVERY_KIND,
  bundles = !bought,
  clearLabel,
  archived,
  onUnits,
}: {
  label: string;
  value: number | null;
  onChange: (itemId: number | null) => void;
  chosen?: string | null;
  bought?: boolean;
  kinds?: readonly ItemKind[];
  bundles?: boolean;
  clearLabel?: string;
  archived?: boolean;
  onUnits?: (units: ItemUnits) => void;
}) {
  const { t } = useTranslation("movements");
  const { read_only } = useSession();
  const variationName = useVariationName();
  const [open, setOpen] = useState(false);
  // What a new item is named while the search asks which kind to add, and
  // the kind being added in its dialog.
  const [naming, setNaming] = useState<string | null>(null);
  const [adding, setAdding] = useState<{ kind: AddableKind; name: string } | null>(null);
  const addable: AddableKind[] = read_only
    ? []
    : [
        ...(kinds.includes("material") ? (["material"] as const) : []),
        ...(kinds.includes("variation") ? (["product"] as const) : []),
      ];
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState<ComboboxItem | null>(
    value === null ? null : { value: `m${value}`, label: chosen ?? "" }
  );
  const [product, setProduct] = useState<ProductDetail | null>(null);
  const [ownArchived, setOwnArchived] = useState(false);
  const withArchived = archived ?? ownArchived;
  const params = {
    q: search || undefined,
    limit: MATCHES,
    ...(withArchived && { archived: true }),
  };
  const archivedMark = (status: ItemStatus) =>
    status === "archived" ? t("catalog:items.statuses.archived") : undefined;
  const found = useListMaterials(params, {
    query: { enabled: open && kinds.includes("material") },
  });
  const bases = useListBases(params, { query: { enabled: open && kinds.includes("base") } });
  const products = useListProducts(params, {
    query: { enabled: open && kinds.includes("variation") },
  });
  const choices: ComboboxItem[] = [
    ...(found.data?.items ?? [])
      .filter((material) => bought || material.inventoriable)
      .map((material) => ({
        value: `m${material.id}`,
        label: material.name,
        hint: t("item.kinds.material"),
        sublabel: archivedMark(material.status),
      })),
    ...(bases.data?.items ?? []).map((base) => ({
      value: `b${base.id}`,
      label: base.name,
      hint: t("item.kinds.base"),
      sublabel: archivedMark(base.status),
    })),
    ...(products.data?.items ?? [])
      .filter((one) => bundles || !one.bundle)
      .map((one) => ({
        value: `p${one.id}`,
        label: one.name,
        hint: t("item.kinds.variation"),
        sublabel: archivedMark(one.status),
      })),
  ];

  const choose = async (next: string) => {
    const choice = choices.find((one) => one.value === next);
    if (!choice) return;
    setPicked(choice);
    setProduct(null);
    const id = Number(next.slice(1));
    if (!next.startsWith("p")) {
      const material = found.data?.items.find((one) => one.id === id);
      if (material && next.startsWith("m"))
        onUnits?.({
          purchase: material.purchase_unit_id ?? material.tracking_unit_id,
          tracking: material.tracking_unit_id,
        });
      return onChange(id);
    }
    onChange(null);
    try {
      pickProduct(await readProduct(id));
    } catch (error) {
      toast.error(errorMessage(error, t, "item.loadFailed"));
    }
  };

  /** Pick a product's one variation, or ask which of its several. */
  const pickProduct = (detail: ProductDetail) => {
    if (detail.variations.length === 1) chooseVariation(detail, detail.variations[0].id);
    else setProduct(detail);
  };

  const chooseVariation = (detail: ProductDetail, id: number | null) => {
    const variation = detail.variations.find((one) => one.id === id);
    if (variation) onUnits?.({ purchase: variation.purchase_unit_id, tracking: null });
    onChange(id);
  };

  /** Start adding an item named `typed`: of the one kind the search lists,
   *  or once it is asked which. */
  const add = (typed: string) => {
    if (addable.length === 1) {
      setOpen(false);
      setAdding({ kind: addable[0], name: typed });
    } else {
      setNaming(typed);
    }
  };

  const addKind = (kind: AddableKind) => {
    setOpen(false);
    setAdding({ kind, name: naming ?? "" });
    setNaming(null);
  };

  /** Pick a material just added, when the field may hold it. */
  const added = (material: MaterialDetail) => {
    if (!bought && !material.inventoriable) return;
    setPicked({ value: `m${material.id}`, label: material.name });
    setProduct(null);
    onUnits?.({
      purchase: material.purchase_unit_id ?? material.tracking_unit_id,
      tracking: material.tracking_unit_id,
    });
    onChange(material.id);
  };

  /** Pick a product just added, when the field may hold it. */
  const addedProduct = (detail: ProductDetail) => {
    if (!bundles && detail.bundle) return;
    setPicked({ value: `p${detail.id}`, label: detail.name });
    setProduct(null);
    onChange(null);
    pickProduct(detail);
  };

  const clear = () => {
    setPicked(null);
    setProduct(null);
    onChange(null);
  };

  return (
    <>
      <div className="flex items-end gap-1">
        <Field label={label}>
          <Combobox
            items={choices}
            onSearchChange={setSearch}
            open={open}
            onOpenChange={(next) => {
              setOpen(next);
              if (!next) setNaming(null);
            }}
            typedLabel={(typed) =>
              addable.length === 0
                ? ""
                : typed
                  ? t("item.add", { name: typed })
                  : t(addable.length === 1 ? `item.addNew.${addable[0]}` : "item.addNew.either")
            }
            onCreate={add}
            loading={found.isLoading || bases.isLoading || products.isLoading}
            loadingLabel={t("hoard:common.loading")}
            value={picked?.value ?? null}
            selectedLabel={picked?.label ?? null}
            onValueChange={(next) => void choose(next)}
            placeholder={t("item.choose")}
            searchPlaceholder={t("hoard:common.search")}
            emptyMessage={t("item.none")}
          >
            {naming !== null && (
              <div className="space-y-2 p-2">
                <p className="text-sm">
                  {naming ? t("item.addAs", { name: naming }) : t("item.addWhich")}
                </p>
                <div className="flex gap-2">
                  <Button size="sm" variant="outline" onClick={() => addKind("material")}>
                    {t("item.kinds.material")}
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => addKind("product")}>
                    {t("item.kinds.variation")}
                  </Button>
                </div>
              </div>
            )}
          </Combobox>
        </Field>
        {clearLabel && picked && (
          <Button variant="ghost" size="icon" aria-label={clearLabel} onClick={clear}>
            <X aria-hidden />
          </Button>
        )}
      </div>
      {archived === undefined && (
        <IncludeArchived checked={ownArchived} onCheckedChange={setOwnArchived} />
      )}
      {product && (
        <Field label={t("catalog:products.variation")}>
          <IdSelect
            value={value}
            options={product.variations.map((variation) => ({
              id: variation.id,
              name: variationName(variation),
            }))}
            onChange={(id) => chooseVariation(product, id)}
          />
        </Field>
      )}
      {/* A dialog whose words haven't loaded yet waits here, so the page it opens
          over stays as it is: hidden and shown again around it, a dialog
          already open would take the place above it, and it couldn't be used. */}
      <Suspense fallback={null}>
        <MaterialDialog
          name={adding?.name}
          open={adding?.kind === "material"}
          onOpenChange={(next) => !next && setAdding(null)}
          onSaved={added}
        />
        <ProductDialog
          name={adding?.name}
          open={adding?.kind === "product"}
          onOpenChange={(next) => !next && setAdding(null)}
          onSaved={addedProduct}
        />
      </Suspense>
    </>
  );
}
