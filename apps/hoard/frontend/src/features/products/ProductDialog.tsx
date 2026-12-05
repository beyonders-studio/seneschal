import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type HoardPropertyValueInput,
  ItemStatus,
  type ProductDetail,
  type ProductWrite,
} from "@/api/generated/hoard.schemas";
import {
  createProduct,
  getListProductsQueryKey,
  getReadProductQueryKey,
  readProduct,
  updateProduct,
} from "@/api/generated/products/products";
import { saveMoved, useTypeChoice } from "@/features/fields/records";
import { CureDaysField, days } from "@/features/items/CureDaysField";
import { fromField, inField, orNull } from "@/features/items/format";
import { IdSelect } from "@/features/items/IdSelect";
import { StatusField } from "@/features/items/ItemList";
import { OpenDaysField } from "@/features/items/OpenDaysField";
import { TypePicker } from "@/features/items/TypePicker";
import { WarnDaysField } from "@/features/items/WarnDaysField";
import { PRODUCTS } from "@/features/products/fields";
import {
  changedInStore,
  storeVersions,
  useListedIn,
  useRefreshStoreProducts,
} from "@/features/products/storeVersions";
import { useSettingsNames } from "@/features/settings/names";
import { errorMessage } from "@/lib/errors";
import { useSeesCosts } from "@/lib/permissions";
import { Checkbox } from "@/ui/checkbox";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";

/**
 * Adding a product, or editing `product`, in a dialog. Closing it drops what
 * was typed. Its default price is a field only for a member who sees costs.
 * A new name or status of a product a synced store lists is written to the
 * store first; when the store's product changed since the page read it,
 * nothing is saved and the page shows the store's version.
 */
export function ProductDialog({
  product,
  name,
  open,
  onOpenChange,
  onSaved,
}: {
  product?: ProductDetail;
  /** The name a new product starts with, such as what was searched for. */
  name?: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSaved?: (product: ProductDetail) => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        {open && (
          <ProductForm
            product={product}
            name={name}
            onSaved={(saved) => {
              onOpenChange(false);
              onSaved?.(saved);
            }}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

function ProductForm({
  product,
  name: startName,
  onSaved,
}: {
  product?: ProductDetail;
  name?: string;
  onSaved: (product: ProductDetail) => void;
}) {
  const { t } = useTranslation("catalog");
  const queryClient = useQueryClient();
  const seesCosts = useSeesCosts();
  const { categoriesOf } = useSettingsNames();
  const [name, setName] = useState(product?.name ?? startName ?? "");
  const [status, setStatus] = useState<ItemStatus>(product?.status ?? ItemStatus.active);
  const [categoryId, setCategoryId] = useState(product?.category_id ?? null);
  const [lowStockLimit, setLowStockLimit] = useState(inField(product?.low_stock_limit));
  const [defaultPrice, setDefaultPrice] = useState(inField(product?.default_price));
  const [cureDays, setCureDays] = useState(product?.cure_days?.toString() ?? "");
  const [warnDays, setWarnDays] = useState(product?.warn_days?.toString() ?? "");
  const [openDays, setOpenDays] = useState(product?.open_days?.toString() ?? "");
  const [traceabilityList, setTraceabilityList] = useState(product?.traceability_list ?? false);
  const [rinseOff, setRinseOff] = useState(product?.rinse_off ?? false);
  const listedIn = useListedIn();
  const refresh = useRefreshStoreProducts();
  const type = useTypeChoice(PRODUCTS, product);
  const save = useMutation({
    mutationFn: async ({
      body,
      moved,
    }: {
      body: ProductWrite;
      moved: HoardPropertyValueInput[];
    }) => {
      if (!product) return createProduct(body);
      const saved = await updateProduct(product.id, body);
      await saveMoved("product", product.id, moved);
      return moved.length ? readProduct(product.id) : saved;
    },
    onSuccess: async (saved) => {
      queryClient.setQueryData(getReadProductQueryKey(saved.id), saved);
      await queryClient.invalidateQueries({ queryKey: getListProductsQueryKey() });
      if (product) await refresh(product);
      onSaved(saved);
    },
    onError: (error) => {
      if (product && changedInStore(error)) void refresh(product);
    },
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const body: ProductWrite = {
      name: name.trim(),
      status,
      category_id: categoryId,
      low_stock_limit: orNull(fromField(lowStockLimit, product?.low_stock_limit)),
      cure_days: days(cureDays),
      warn_days: days(warnDays),
      open_days: days(openDays),
      traceability_list: traceabilityList,
      rinse_off: rinseOff,
      ...(seesCosts
        ? { default_price: orNull(fromField(defaultPrice, product?.default_price)) }
        : {}),
      ...type.body,
      ...(product ? { store_versions: storeVersions(product) } : {}),
    };
    type.move((moved) => save.mutate({ body, moved }));
  };

  return (
    <form onSubmit={submit} className="contents">
      <DialogHeader>
        <DialogTitle>{product ? t("products.edit") : t("products.add")}</DialogTitle>
      </DialogHeader>
      <DialogBody className="flex flex-col gap-4">
        <Field label={t("hoard:common.name")}>
          <Input value={name} onChange={(event) => setName(event.target.value)} required />
        </Field>
        <div className="grid grid-cols-pair gap-4">
          <Field label={t("hoard:common.category")}>
            <IdSelect
              value={categoryId}
              options={categoriesOf("product")}
              onChange={(next) => {
                setCategoryId(next);
                type.category(next);
              }}
              none={t("hoard:common.none")}
            />
          </Field>
          <Field label={t("items.type")}>
            <TypePicker kind="product" value={type.typeId} onChange={type.choose} />
          </Field>
          <StatusField value={status} onChange={setStatus} />
          <Field label={t("hoard:common.lowStockLimit")}>
            <Input
              inputMode="decimal"
              value={lowStockLimit}
              onChange={(event) => setLowStockLimit(event.target.value)}
            />
          </Field>
          <WarnDaysField value={warnDays} onChange={setWarnDays} />
          <OpenDaysField value={openDays} onChange={setOpenDays} />
          {seesCosts && (
            <Field label={t("products.defaultPrice")}>
              <Input
                inputMode="decimal"
                value={defaultPrice}
                onChange={(event) => setDefaultPrice(event.target.value)}
              />
            </Field>
          )}
          <CureDaysField value={cureDays} onChange={setCureDays} />
        </div>
        {(
          [
            [
              "product-traceability-list",
              "products.traceabilityList",
              traceabilityList,
              setTraceabilityList,
            ],
            ["product-rinse-off", "products.rinseOff", rinseOff, setRinseOff],
          ] as const
        ).map(([id, label, checked, setChecked]) => (
          <div key={id} className="flex items-center gap-2">
            <Checkbox
              id={id}
              checked={checked}
              onCheckedChange={(next) => setChecked(next === true)}
            />
            <Label htmlFor={id}>{t(label)}</Label>
          </div>
        ))}
        {save.isError && (
          <p role="alert" className="text-sm text-destructive">
            {product && changedInStore(save.error)
              ? t("products.changedInStore", { store: listedIn(product) })
              : errorMessage(save.error, t, "products.saveFailed")}
          </p>
        )}
        {type.dialog}
      </DialogBody>
      <DialogFooter
        submitLabel={t("hoard:common.save")}
        pending={save.isPending}
        pendingLabel={t("hoard:common.saving")}
        disabled={!name.trim()}
      />
    </form>
  );
}
