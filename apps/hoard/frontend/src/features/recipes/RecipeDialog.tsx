import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import type { RecipeCreate, RecipeRead, RecipeWriteOutput } from "@/api/generated/hoard.schemas";
import {
  createRecipe,
  getListRecipesQueryKey,
  getReadRecipeQueryKey,
  updateRecipe,
} from "@/api/generated/recipes/recipes";
import { fromField, inField, orNull } from "@/features/items/format";
import { UnitPicker } from "@/features/items/UnitPicker";
import {
  type DraftLine,
  isPositive,
  lineWritten,
  RecipeLinesField,
  useDraftLines,
  useRecipePreview,
  writtenLines,
} from "@/features/recipes/RecipeLines";
import { errorMessage } from "@/lib/errors";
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
import { Switch } from "@/ui/switch";
import { Textarea } from "@/ui/textarea";

/** What a new recipe makes: one variation, one base, or one bundle product. */
export type RecipeOutputOf = Pick<RecipeCreate, "variation_id" | "base_id" | "product_id">;

/** What the switch between amount and ratio changes: how the lines are
 *  written, a ratio's ingredients total, and what a batch makes, each total
 *  beside the exact one its field opened with. */
type Draft = {
  byRatio: boolean;
  total: string;
  totalStored: string | null;
  totalUnitId: number | null;
  makes: string;
  makesStored: string | null;
  lines: DraftLine[];
};

/**
 * Adding a recipe for `output`, or editing `recipe`, in a dialog titled
 * `title`: how much a batch makes and how long it takes, and its lines in
 * order, written by amount or by ratio. Hoard works the draft out as it is
 * typed, so each line shows its other column and its share by weight. Its
 * lines are materials, bases and variations of products that are not
 * bundles; a bundle's are variations, and it makes one of itself. `unitId`
 * is the unit a new recipe's output is counted in.
 */
export function RecipeDialog({
  recipe,
  output,
  unitId,
  title,
  open,
  onOpenChange,
}: {
  recipe?: RecipeRead;
  output?: RecipeOutputOf;
  unitId?: number | null;
  title: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        {open && (
          <RecipeForm
            recipe={recipe}
            output={output}
            unitId={unitId}
            title={title}
            onSaved={() => onOpenChange(false)}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

function RecipeForm({
  recipe,
  output,
  unitId,
  title,
  onSaved,
}: {
  recipe?: RecipeRead;
  output?: RecipeOutputOf;
  unitId?: number | null;
  title: string;
  onSaved: () => void;
}) {
  const { t } = useTranslation("recipes");
  const queryClient = useQueryClient();
  const saved = useDraftLines(recipe?.lines);
  const bundle = recipe ? recipe.output === "bundle" : output?.product_id != null;
  const outputOf: RecipeOutputOf = recipe
    ? {
        variation_id: recipe.output === "variation" ? recipe.output_id : null,
        base_id: recipe.output === "base" ? recipe.output_id : null,
        product_id: bundle ? recipe.output_id : null,
      }
    : (output ?? {});
  const [minutes, setMinutes] = useState(recipe?.minutes?.toString() ?? "");
  const [notes, setNotes] = useState(recipe?.notes ?? "");
  const [draft, setDraft] = useState<Draft>({
    byRatio: recipe?.by_ratio ?? false,
    total: inField(recipe?.total),
    totalStored: recipe?.total ?? null,
    totalUnitId: recipe?.total_unit_id ?? null,
    makes: inField(recipe?.batch_quantity ?? "1"),
    makesStored: recipe?.batch_quantity ?? null,
    lines: saved,
  });
  // The draft as it was before the switch was last turned, which turning it
  // back restores until the recipe is saved.
  const [switchedFrom, setSwitchedFrom] = useState<Draft | null>(null);
  const { byRatio, lines, makes } = draft;
  const total = fromField(draft.total, draft.totalStored);
  const batch = fromField(makes, draft.makesStored);
  // A base's ingredients total and what a batch of it makes start equal, and
  // what it makes follows the total, while both count in the base's unit,
  // until what it makes is changed on its own, as for what making loses.
  const base = recipe ? recipe.output === "base" : output?.base_id != null;
  const outputUnitId = recipe ? recipe.unit_id : (unitId ?? null);
  const [linked, setLinked] = useState(
    base &&
      (!recipe ||
        (recipe.by_ratio &&
          recipe.total_unit_id === recipe.unit_id &&
          Number(recipe.total) === Number(recipe.batch_quantity)))
  );
  const following = (next: Draft): Draft =>
    linked && next.byRatio && next.total && next.totalUnitId === outputUnitId
      ? { ...next, makes: next.total, makesStored: next.totalStored }
      : next;

  const body = (): RecipeCreate => ({
    ...outputOf,
    batch_quantity: bundle ? "1" : batch,
    minutes: bundle || !minutes.trim() ? null : Number(minutes),
    by_ratio: byRatio,
    total: byRatio && isPositive(total) ? total : null,
    total_unit_id: byRatio ? draft.totalUnitId : null,
    lines: writtenLines(lines),
  });
  const { preview, worked } = useRecipePreview(bundle || !isPositive(batch) ? null : body());

  const save = useMutation({
    mutationFn: () => {
      const saved = { ...body(), notes: bundle ? null : orNull(notes) };
      return recipe ? updateRecipe(recipe.id, saved) : createRecipe(saved);
    },
    onSuccess: async (saved) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: getListRecipesQueryKey() }),
        queryClient.invalidateQueries({ queryKey: getReadRecipeQueryKey(saved.id) }),
      ]);
      onSaved();
    },
  });

  const changeLines = (update: (lines: DraftLine[]) => DraftLine[]) =>
    setDraft((current) => ({ ...current, lines: update(current.lines) }));

  /** The draft written the other way, as Hoard worked it out. */
  const fromSwitched = (switched: RecipeWriteOutput): Draft => ({
    byRatio: switched.by_ratio ?? false,
    total: inField(switched.total),
    totalStored: switched.total ?? null,
    totalUnitId: switched.total_unit_id ?? null,
    makes,
    makesStored: draft.makesStored,
    lines: lines.map((line) => {
      const other = switched.lines.find((each) => each.item_id === line.itemId);
      return other
        ? {
            ...line,
            written: inField(other.written),
            stored: other.written,
            unitId: other.unit_id ?? null,
          }
        : line;
    }),
  });
  const turn = (toRatio: boolean) => {
    const switched = preview.data?.switched;
    const next =
      switchedFrom?.byRatio === toRatio
        ? switchedFrom
        : switched && !preview.isError
          ? fromSwitched(switched)
          : toRatio && linked
            ? {
                ...draft,
                byRatio: true,
                ...(draft.total ? {} : { total: makes, totalStored: draft.makesStored }),
                totalUnitId: draft.totalUnitId ?? outputUnitId,
              }
            : { ...draft, byRatio: toRatio };
    setSwitchedFrom(draft);
    setDraft(following(next));
  };

  const complete =
    lines.every((line) => line.itemId !== null && isPositive(lineWritten(line))) &&
    (!byRatio || (isPositive(total) && draft.totalUnitId !== null));

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (complete) save.mutate();
  };

  return (
    <form onSubmit={submit} className="contents">
      <DialogHeader>
        <DialogTitle>{title}</DialogTitle>
      </DialogHeader>
      <DialogBody className="flex flex-col gap-4">
        {!bundle && (
          <>
            <Field label={t("dialog.byRatio")} hint={t("dialog.byRatioHint")}>
              <Switch checked={byRatio} onCheckedChange={turn} />
            </Field>
            <div className="grid grid-cols-pair gap-4">
              {byRatio && (
                <Field label={t("dialog.total")} hint={t("dialog.totalHint")}>
                  <div className="flex gap-2">
                    <Input
                      required
                      inputMode="decimal"
                      value={draft.total}
                      onChange={(event) =>
                        setDraft(following({ ...draft, total: event.target.value }))
                      }
                    />
                    <div className="w-40 shrink-0">
                      <UnitPicker
                        aria-label={t("dialog.totalUnit")}
                        value={draft.totalUnitId}
                        onChange={(totalUnitId) => setDraft(following({ ...draft, totalUnitId }))}
                      />
                    </div>
                  </div>
                </Field>
              )}
              <Field
                label={t(byRatio ? "dialog.makes" : "dialog.batchQuantity")}
                hint={t(byRatio ? "dialog.makesHint" : "dialog.batchQuantityHint")}
              >
                <Input
                  required
                  inputMode="decimal"
                  value={makes}
                  onChange={(event) => {
                    setLinked(false);
                    setDraft({ ...draft, makes: event.target.value });
                  }}
                />
              </Field>
              <Field label={t("dialog.minutes")}>
                <Input
                  inputMode="numeric"
                  value={minutes}
                  onChange={(event) => setMinutes(event.target.value)}
                />
              </Field>
            </div>
            <Field label={t("dialog.notes")} hint={t("dialog.notesHint")}>
              <Textarea value={notes} onChange={(event) => setNotes(event.target.value)} />
            </Field>
          </>
        )}
        <RecipeLinesField
          lines={lines}
          onChange={changeLines}
          worked={worked}
          legend={bundle ? t("dialog.holds") : t("dialog.lines")}
          hint={
            bundle || outputOf.variation_id != null
              ? t(bundle ? "dialog.holdsHint" : "dialog.linesHint")
              : undefined
          }
          bundle={bundle}
          byRatio={byRatio}
        />
        {preview.isError && (
          <p className="text-sm text-muted-foreground">
            {errorMessage(preview.error, t, "dialog.previewFailed")}
          </p>
        )}
        {save.isError && (
          <p role="alert" className="text-sm text-destructive">
            {errorMessage(save.error, t, "dialog.saveFailed")}
          </p>
        )}
      </DialogBody>
      <DialogFooter
        submitLabel={t("hoard:common.save")}
        pending={save.isPending}
        pendingLabel={t("hoard:common.saving")}
        disabled={!complete || (!bundle && !makes.trim())}
      />
    </form>
  );
}
