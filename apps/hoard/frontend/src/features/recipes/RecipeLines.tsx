import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { type ReactNode, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  RecipeCost,
  RecipeCreate,
  RecipeLineRead,
  RecipeLineWriteInput,
} from "@/api/generated/hoard.schemas";
import { previewRecipe } from "@/api/generated/recipes/recipes";
import { DataTable } from "@/components/DataTable";
import { ItemField } from "@/features/adjustments/fields";
import { useMovementLabels } from "@/features/adjustments/labels";
import { fromField, inField, useQuantity, useRatio, useShare } from "@/features/items/format";
import { StatusBadge } from "@/features/items/ItemList";
import { UnitPicker } from "@/features/items/UnitPicker";
import { IncludeArchived } from "@/features/search/records";
import { useSettingsNames } from "@/features/settings/names";
import { useMoney } from "@/lib/money";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { ReadField } from "@/ui/layouts/editing";
import type { AppColumnDef } from "@/ui/lib/table";
import { useDebouncedValue } from "@/ui/lib/useDebouncedValue";

/** A line as it is typed: the item it holds, the name it opened with, the
 *  number written (its amount, or its parts of a ratio) and the exact one it
 *  opened with, and its unit: its item's tracking unit while null. */
export type DraftLine = {
  key: number;
  itemId: number | null;
  name: string | null;
  written: string;
  stored: string | null;
  unitId: number | null;
};

/** The number a line saves: what it opened with, unless it was changed. */
export const lineWritten = (line: DraftLine): string => fromField(line.written, line.stored);

/** Whether `text` is a number above zero, as the API takes one. */
export const isPositive = (text: string) => text.trim() !== "" && Number(text) > 0;

/** A line with nothing in it yet. */
export const emptyLine = (key: number): DraftLine => ({
  key,
  itemId: null,
  name: null,
  written: "",
  stored: null,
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
      written: inField(line.written),
      stored: line.written,
      unitId: line.unit_id,
    })) ?? [emptyLine(0)]
  );
}

/** The lines of a draft that are filled in, as the API takes them. */
export const writtenLines = (lines: DraftLine[]): RecipeLineWriteInput[] =>
  lines.flatMap((line) => {
    const written = lineWritten(line);
    return line.itemId === null || !isPositive(written)
      ? []
      : [{ item_id: line.itemId, written, unit_id: line.unitId }];
  });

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
                <div className="min-w-24 pb-2 text-sm">
                  <ReadField label={t(byRatio ? "card.amount" : "card.ratio")}>
                    <span className="tabular-nums">
                      {figures &&
                        (byRatio
                          ? [quantity(figures.amount), unit(figures.unit_id)].join(" ")
                          : ratio(figures.ratio))}
                    </span>
                  </ReadField>
                </div>
                <div className="min-w-16 pb-2 text-sm">
                  <ReadField label={t("card.share")}>
                    <span
                      className="tabular-nums"
                      title={figures?.percent === null ? t("card.notWeighed") : undefined}
                    >
                      {figures && (figures.percent === null ? "–" : share(figures.percent))}
                    </span>
                  </ReadField>
                </div>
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

/** A row of a recipe's or a kit's table: one of its lines, or the labour a
 *  batch takes. */
type LinesRow = { kind: "line"; line: RecipeLineRead } | { kind: "labour"; cost: string };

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
  const columns = useMemo((): AppColumnDef<LinesRow>[] => {
    const withUnit = (amount: string, unitId: number | null) =>
      [quantity(amount), unitId === null ? "" : unit(unitId)].filter(Boolean).join(" ");
    /** A line's figure, right-aligned; the labour's row holds none. */
    const figure =
      (show: (line: RecipeLineRead) => ReactNode) =>
      ({ row }: { row: { original: LinesRow } }) =>
        row.original.kind === "line" && (
          <div className="text-right whitespace-nowrap tabular-nums">{show(row.original.line)}</div>
        );
    return [
      {
        id: "item",
        header: () => t("card.item"),
        cell: ({ row }) =>
          row.original.kind === "labour" ? (
            t("card.labour", { count: minutes ?? 0 })
          ) : (
            <span className="inline-flex items-center gap-2">
              {item(row.original.line.item)}
              <StatusBadge status={row.original.line.item.archived ? "archived" : "active"} />
            </span>
          ),
      },
      {
        id: "ratio",
        header: () => <div className="text-right">{t("card.ratio")}</div>,
        cell: figure((line) => ratio(line.ratio)),
      },
      {
        id: "amount",
        header: () => <div className="text-right">{t("card.amount")}</div>,
        cell: figure((line) => withUnit(line.amount, line.unit_id)),
      },
      {
        id: "share",
        header: () => <div className="text-right">{t("card.share")}</div>,
        cell: figure((line) =>
          line.percent === null ? <span title={t("card.notWeighed")}>–</span> : share(line.percent)
        ),
      },
      {
        id: "on_hand",
        header: () => <div className="text-right">{t("hoard:common.onHand")}</div>,
        cell: figure((line) => withUnit(line.on_hand, line.tracking_unit_id)),
      },
      {
        id: "cost",
        header: () => <div className="text-right">{t("hoard:common.cost")}</div>,
        cell: ({ row }) => {
          if (row.original.kind === "labour")
            return (
              <div className="text-right whitespace-nowrap tabular-nums">
                {money(row.original.cost)}
              </div>
            );
          const { cost } = row.original.line;
          return (
            <div className="text-right whitespace-nowrap tabular-nums">
              {cost?.amount ? (
                <span
                  className="inline-flex items-center gap-2"
                  title={cost.last_known ? t("card.lastKnownHint") : undefined}
                >
                  {cost.last_known && <Badge variant="outline">{t("card.lastKnown")}</Badge>}
                  {money(cost.amount)}
                </span>
              ) : (
                <Badge variant="warning">{t("card.noCost")}</Badge>
              )}
            </div>
          );
        },
      },
    ];
  }, [t, unit, item, quantity, ratio, share, money, minutes]);
  const rows: LinesRow[] = [
    ...lines.map((line) => ({ kind: "line" as const, line })),
    ...(cost?.labour ? [{ kind: "labour" as const, cost: cost.labour }] : []),
  ];

  return (
    <DataTable
      shownFrom={{ ratio: "sm", share: "sm", on_hand: "md" }}
      columns={columns}
      data={rows}
      getRowId={(row) => (row.kind === "line" ? String(row.line.item.id) : "labour")}
      columnVisibility={{ ratio: measures, share: measures, cost: cost !== null }}
    />
  );
}
