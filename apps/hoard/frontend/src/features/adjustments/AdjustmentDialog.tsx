import { useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  getListAdjustmentsQueryKey,
  useCreateAdjustment,
  useUpdateAdjustment,
} from "@/api/generated/adjustments/adjustments";
import type { AdjustmentRead } from "@/api/generated/hoard.schemas";
import { useListSettingsReasons } from "@/api/generated/settings/settings";
import { toast } from "@/components/Toaster";
import { ItemField } from "@/features/adjustments/fields";
import { LocationField } from "@/features/adjustments/LocationField";
import { today } from "@/features/adjustments/labels";
import { fromField, inField } from "@/features/items/format";
import { IdSelect } from "@/features/items/IdSelect";
import { useReasonName } from "@/features/settings/names";
import { errorMessage } from "@/lib/errors";
import { useSeesCosts } from "@/lib/permissions";
import { Button } from "@/ui/button";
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
import { Textarea } from "@/ui/textarea";

/** An item a change may be added to from its own page: a material, a base
 *  or a variation, named where a product has several. */
export interface Adjustable {
  id: number;
  name?: string;
}

/**
 * Adds a change to stock by hand, or changes `adjustment`, a manual or
 * starting one. A starting adjustment's unit cost is typed in by a member who
 * sees costs. With `items`, the change is to one of them, as from an item's
 * own page: the one, or a variation picked among several, rather than any
 * item searched for. `onSaved` follows saving it. Closing it drops what was
 * typed.
 */
export function AdjustmentDialog({
  open,
  onOpenChange,
  adjustment,
  items,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  adjustment?: AdjustmentRead;
  items?: Adjustable[];
  onSaved?: () => void;
}) {
  const { t } = useTranslation("movements");
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>
            {adjustment ? t("adjustments.editTitle") : t("adjustments.addTitle")}
          </DialogTitle>
        </DialogHeader>
        <AdjustmentForm
          adjustment={adjustment}
          items={items}
          onSaved={() => {
            onOpenChange(false);
            onSaved?.();
          }}
        />
      </DialogContent>
    </Dialog>
  );
}

function AdjustmentForm({
  adjustment,
  items,
  onSaved,
}: {
  adjustment?: AdjustmentRead;
  items?: Adjustable[];
  onSaved: () => void;
}) {
  const { t } = useTranslation("movements");
  const queries = useQueryClient();
  const seesCosts = useSeesCosts();
  const reasons = useListSettingsReasons().data?.items ?? [];
  const reasonName = useReasonName();
  const [item, setItem] = useState(adjustment?.item.id ?? items?.[0]?.id ?? null);
  const [location, setLocation] = useState(adjustment?.location_id ?? null);
  const [datedOn, setDatedOn] = useState(adjustment?.dated_on ?? today());
  const [change, setChange] = useState(inField(adjustment?.change));
  const [reason, setReason] = useState(adjustment?.reason_id ?? null);
  const [notes, setNotes] = useState(adjustment?.notes ?? "");
  const [unitCost, setUnitCost] = useState(inField(adjustment?.unit_cost));
  const create = useCreateAdjustment();
  const update = useUpdateAdjustment();
  const costed = seesCosts && adjustment?.kind === "starting";

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (item === null) return;
    const fields = {
      ...(location === null ? {} : { location_id: location }),
      dated_on: datedOn,
      change: fromField(change, adjustment?.change),
      reason_id: reason,
      notes: notes.trim() || null,
    };
    try {
      if (adjustment)
        await update.mutateAsync({
          adjustmentId: adjustment.id,
          data: {
            ...fields,
            ...(costed ? { unit_cost: fromField(unitCost, adjustment.unit_cost) || "0" } : {}),
          },
        });
      else await create.mutateAsync({ data: { item_id: item, ...fields } });
      void queries.invalidateQueries({ queryKey: getListAdjustmentsQueryKey() });
      onSaved();
    } catch (error) {
      toast.error(errorMessage(error, t, "adjustments.saveFailed"));
    }
  };

  const saving = create.isPending || update.isPending;
  return (
    <form onSubmit={submit} className="contents">
      <DialogBody className="space-y-4">
        {!adjustment && !items && (
          <ItemField label={t("adjustments.item")} value={item} onChange={setItem} />
        )}
        {!adjustment && items && items.length > 1 && (
          <Field label={t("catalog:products.variation")}>
            <IdSelect
              value={item}
              options={items.map((each) => ({ id: each.id, name: each.name ?? "" }))}
              onChange={setItem}
            />
          </Field>
        )}
        <div className="grid grid-cols-pair gap-4">
          <Field label={t("adjustments.change")} hint={t("adjustments.changeHint")}>
            <Input
              required
              inputMode="decimal"
              value={change}
              onChange={(event) => setChange(event.target.value)}
            />
          </Field>
          <Field label={t("hoard:common.date")}>
            <Input
              type="date"
              required
              value={datedOn}
              onChange={(event) => setDatedOn(event.target.value)}
            />
          </Field>
        </div>
        {costed && (
          <Field label={t("hoard:common.unitCost")}>
            <Input
              inputMode="decimal"
              value={unitCost}
              onChange={(event) => setUnitCost(event.target.value)}
            />
          </Field>
        )}
        <LocationField value={location} onChange={setLocation} />
        <Field label={t("adjustments.reason")}>
          <IdSelect
            value={reason}
            options={reasons.map((named) => ({ id: named.id, name: reasonName(named) }))}
            onChange={setReason}
            none={t("hoard:common.none")}
          />
        </Field>
        <Field label={t("hoard:common.notes")}>
          <Textarea value={notes} onChange={(event) => setNotes(event.target.value)} />
        </Field>
      </DialogBody>
      <DialogFooter>
        <Button type="submit" disabled={saving || item === null}>
          {saving ? t("hoard:common.saving") : t("hoard:common.save")}
        </Button>
      </DialogFooter>
    </form>
  );
}
