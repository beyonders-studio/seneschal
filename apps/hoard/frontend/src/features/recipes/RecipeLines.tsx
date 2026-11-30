import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  RecipeCost,
  RecipeCreate,
  RecipeLineRead,
  RecipeLineWriteInput,
} from "@/api/generated/hoard.schemas";
import { previewRecipe } from "@/api/generated/recipes/recipes";
import { ItemField } from "@/features/adjustments/fields";
import { useMovementLabels } from "@/features/adjustments/labels";
import { useQuantity, useRatio, useShare } from "@/features/items/format";
import { StatusBadge } from "@/features/items/ItemList";
import { UnitPicker } from "@/features/items/UnitPicker";
import { IncludeArchived } from "@/features/search/records";
import { useSettingsNames } from "@/features/settings/names";
import { useMoney } from "@/lib/money";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { useDebouncedValue } from "@/ui/lib/useDebouncedValue";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/ui/table";

/** A line as it is typed: the item it holds, the name it opened with, the
 *  number written (its amount, or its parts of a ratio), and its unit: its
 *  item's tracking unit while null. */
export type DraftLine = {
  key: number;
  itemId: number | null;
  name: string | null;
  written: string;
  unitId: number | null;
};

/** Whether `text` is a number above zero, as the API takes one. */
export const isPositive = (text: string) => text.trim() !== "" && Number(text) > 0;

/** A line with nothing in it yet. */
export const emptyLine = (key: number): DraftLine => ({
  key,
  itemId: null,
  name: null,
  written: "",
  unitId: null,
});

/** Saved lines as a draft starts from them; one empty line for none. */
export function useDraftLines(saved: RecipeLineRead[] | undefined): DraftLine[] {
  const { item } = useMovementLabels();
  return (
    saved?.map((line, key) => ({
      key,
      itemId: line.item.id,
      name: item(line.item),
      written: line.written,
      unitId: line.unit_id,
    })) ?? [emptyLine(0)]
  );
}

/** The lines of a draft that are filled in, as the API takes them. */
export const writtenLines = (lines: DraftLine[]): RecipeLineWriteInput[] =>
  lines.flatMap((line) =>
    line.itemId === null || !isPositive(line.written)
      ? []
      : [{ item_id: line.itemId, written: line.written, unit_id: line.unitId }]
  );

/** Hoard's working out of `draft` as it is typed, settled for a moment
 *  first, and each of its lines by item; none while `draft` is null. */
export function useRecipePreview(draft: RecipeCreate | null) {
  const drafted = useDebouncedValue(draft, 300);
  const preview = useQuery({
    queryKey: ["recipes", "preview", drafted],
    queryFn: ({ signal }) => previewRecipe(drafted as RecipeCreate, undefined, signal),
    enabled: drafted !== null,
    placeholderData: keepPreviousData,
  });
  const worked = new Map<number, RecipeLineRead>(
    preview.isError ? [] : (preview.data?.lines ?? []).map((line) => [line.item.id, line])
  );
  return { preview, worked };
}

/**
 * A draft's lines under `legend`, each an item, its number and its unit, as
 * a recipe's or a kit's are typed, with `worked` (``useRecipePreview``)
 * telling each line's unit apart. A bundle's lines are variations counted
 * whole, so they take no unit. With `measures`, each line shows its other
 * column (its ratio, or by ratio its amount) and its share by weight.
 */
export function RecipeLinesField({
  lines,
  onChange,
  worked,
  legend,
  hint,
  bundle = false,
  byRatio = false,
  measures = !bundle,
}: {
  lines: DraftLine[];
  onChange: (update: (lines: DraftLine[]) => DraftLine[]) => void;
  worked: Map<number, RecipeLineRead>;
  legend: string;
  hint?: string;
  bundle?: boolean;
  byRatio?: boolean;
  measures?: boolean;
}) {
  const { t } = useTranslation("recipes");
  const quantity = useQuantity();
  const ratio = useRatio();
  const share = useShare();
  const { unit } = useSettingsNames();
  const [archived, setArchived] = useState(false);
  const change = (key: number, edit: Partial<DraftLine>) =>
    onChange((current) => current.map((line) => (line.key === key ? { ...line, ...edit } : line)));
  const add = () =>
    onChange((current) => [
      ...current,
      emptyLine(Math.max(-1, ...current.map((line) => line.key)) + 1),
    ]);
  const remove = (key: number) => onChange((current) => current.filter((line) => line.key !== key));

  return (
    <fieldset className="flex flex-col gap-3">
      <legend className="mb-2 text-sm font-medium">{legend}</legend>
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
      <IncludeArchived checked={archived} onCheckedChange={setArchived} />
      {lines.map((line, index) => {
        const figures = line.itemId === null ? undefined : worked.get(line.itemId);
        return (
          <div key={line.key} className="flex flex-wrap items-end gap-2">
            <div className="min-w-48 flex-1">
              <ItemField
                kinds={bundle ? ["variation"] : ["material", "base", "variation"]}
                bundles={bundle}
                label={t("dialog.item", { number: index + 1 })}
                value={line.itemId}
                chosen={line.name}
                archived={archived}
                onChange={(itemId) => change(line.key, { itemId, unitId: null })}
              />
            </div>
            <div className="w-28">
              <Field label={t(byRatio ? "dialog.parts" : "dialog.quantity")}>
                <Input
                  required={line.itemId !== null}
                  inputMode="decimal"
                  value={line.written}
                  onChange={(event) => change(line.key, { written: event.target.value })}
                />
              </Field>
            </div>
            {!bundle && (
              <div className="w-40">
                <Field label={t("dialog.unit")}>
                  <UnitPicker
                    value={line.unitId ?? figures?.unit_id ?? null}
                    like={figures?.tracking_unit_id}
                    onChange={(unitId) => change(line.key, { unitId })}
                  />
                </Field>
              </div>
            )}
            {measures && (
              <>
                <dl className="flex min-w-24 flex-col pb-2 text-sm">
                  <dt className="text-muted-foreground">
                    {t(byRatio ? "card.amount" : "card.ratio")}
                  </dt>
                  <dd className="tabular-nums">
                    {figures &&
                      (byRatio
                        ? [quantity(figures.amount), unit(figures.unit_id)].join(" ")
                        : ratio(figures.ratio))}
                  </dd>
                </dl>
                <dl className="flex min-w-16 flex-col pb-2 text-sm">
                  <dt className="text-muted-foreground">{t("card.share")}</dt>
                  <dd
                    className="tabular-nums"
                    title={figures?.percent === null ? t("card.notWeighed") : undefined}
                  >
                    {figures && (figures.percent === null ? "–" : share(figures.percent))}
                  </dd>
                </dl>
              </>
            )}
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label={t("dialog.removeLine", { number: index + 1 })}
              onClick={() => remove(line.key)}
            >
              <Trash2 aria-hidden />
            </Button>
          </div>
        );
      })}
      <Button type="button" variant="outline" size="sm" className="self-start" onClick={add}>
        <Plus aria-hidden />
        {t("dialog.addLine")}
      </Button>
    </fieldset>
  );
}

/**
 * A recipe's or a kit's lines as Hoard works them out: each item, with
 * `measures` its ratio and share by weight, its amount in the unit it was
 * written in, and what is on hand of it. With `cost`, each line's cost and
 * the labour its `minutes` take.
 */
export function RecipeLinesTable({
  lines,
  cost,
  minutes,
  measures = true,
}: {
  lines: RecipeLineRead[];
  cost: RecipeCost | null;
  minutes: number | null;
  measures?: boolean;
}) {
  const { t } = useTranslation("recipes");
  const { unit } = useSettingsNames();
  const { item } = useMovementLabels();
  const quantity = useQuantity();
  const ratio = useRatio();
  const share = useShare();
  const money = useMoney();
  const withUnit = (amount: string, unitId: number | null) =>
    [quantity(amount), unitId === null ? "" : unit(unitId)].filter(Boolean).join(" ");

  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>{t("card.item")}</TableHead>
          {measures && <TableHead className="text-end">{t("card.ratio")}</TableHead>}
          <TableHead className="text-end">{t("card.amount")}</TableHead>
          {measures && <TableHead className="text-end">{t("card.share")}</TableHead>}
          <TableHead className="text-end">{t("hoard:common.onHand")}</TableHead>
          {cost && <TableHead className="text-end">{t("hoard:common.cost")}</TableHead>}
        </TableRow>
      </TableHeader>
      <TableBody>
        {lines.map((line) => (
          <TableRow key={line.item.id}>
            <TableCell>
              <span className="inline-flex items-center gap-2">
                {item(line.item)}
                <StatusBadge status={line.item.archived ? "archived" : "active"} />
              </span>
            </TableCell>
            {measures && (
              <TableCell className="text-end tabular-nums">{ratio(line.ratio)}</TableCell>
            )}
            <TableCell className="text-end tabular-nums">
              {withUnit(line.amount, line.unit_id)}
            </TableCell>
            {measures && (
              <TableCell
                className="text-end tabular-nums"
                title={line.percent === null ? t("card.notWeighed") : undefined}
              >
                {line.percent === null ? "–" : share(line.percent)}
              </TableCell>
            )}
            <TableCell className="text-end tabular-nums">
              {withUnit(line.on_hand, line.tracking_unit_id)}
            </TableCell>
            {cost && (
              <TableCell className="text-end tabular-nums">
                {line.cost?.amount ? (
                  <span
                    className="inline-flex items-center gap-2"
                    title={line.cost.last_known ? t("card.lastKnownHint") : undefined}
                  >
                    {line.cost.last_known && <Badge variant="outline">{t("card.lastKnown")}</Badge>}
                    {money(line.cost.amount)}
                  </span>
                ) : (
                  <Badge variant="warning">{t("card.noCost")}</Badge>
                )}
              </TableCell>
            )}
          </TableRow>
        ))}
        {cost?.labour && (
          <TableRow>
            <TableCell colSpan={measures ? 5 : 3}>
              {t("card.labour", { count: minutes ?? 0 })}
            </TableCell>
            <TableCell className="text-end tabular-nums">{money(cost.labour)}</TableCell>
          </TableRow>
        )}
      </TableBody>
    </Table>
  );
}
