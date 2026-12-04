import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  createBase,
  getListBasesQueryKey,
  getReadBaseQueryKey,
  readBase,
  updateBase,
} from "@/api/generated/bases/bases";
import {
  type BaseCreate,
  type BaseDetail,
  type HoardPropertyValueInput,
  ItemStatus,
} from "@/api/generated/hoard.schemas";
import { BASES } from "@/features/bases/fields";
import { saveMoved, usePagePlaces, useTypeChoice } from "@/features/fields/records";
import { CureDaysField, days } from "@/features/items/CureDaysField";
import { fromField, inField, orNull } from "@/features/items/format";
import { IdSelect } from "@/features/items/IdSelect";
import { StatusField } from "@/features/items/ItemList";
import { withPicture } from "@/features/items/ItemPicture";
import { OpenDaysField } from "@/features/items/OpenDaysField";
import { NO_START, StartFields, startBody } from "@/features/items/start";
import { TypePicker } from "@/features/items/TypePicker";
import { UnitPicker } from "@/features/items/UnitPicker";
import { WarnDaysField } from "@/features/items/WarnDaysField";
import { useSettingsNames } from "@/features/settings/names";
import { errorMessage } from "@/lib/errors";
import { useSeesCosts } from "@/lib/permissions";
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

/**
 * Adding a base, with its picture, bin and starting stock, or editing `base`,
 * in a dialog. Closing it drops what was typed; saving answers the base as
 * Hoard keeps it.
 */
export function BaseDialog({
  base,
  open,
  onOpenChange,
  onSaved,
}: {
  base?: BaseDetail;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSaved?: (base: BaseDetail) => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        {open && (
          <BaseForm
            base={base}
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

function BaseForm({ base, onSaved }: { base?: BaseDetail; onSaved: (base: BaseDetail) => void }) {
  const { t } = useTranslation("catalog");
  const queryClient = useQueryClient();
  const seesCosts = useSeesCosts();
  const { categoriesOf, unit } = useSettingsNames();
  const [name, setName] = useState(base?.name ?? "");
  const [status, setStatus] = useState<ItemStatus>(base?.status ?? ItemStatus.active);
  const [notes, setNotes] = useState(base?.notes ?? "");
  const [start, setStart] = useState(NO_START);
  const [sku, setSku] = useState(base?.sku ?? "");
  const [categoryId, setCategoryId] = useState(base?.category_id ?? null);
  const [trackingUnitId, setTrackingUnitId] = useState(base?.tracking_unit_id ?? null);
  const [lowStockLimit, setLowStockLimit] = useState(inField(base?.low_stock_limit));
  const [cureDays, setCureDays] = useState(base?.cure_days?.toString() ?? "");
  const [warnDays, setWarnDays] = useState(base?.warn_days?.toString() ?? "");
  const [openDays, setOpenDays] = useState(base?.open_days?.toString() ?? "");
  const type = useTypeChoice(BASES, base);
  // Asked for only where the base's page shows it, or once it has one.
  const places = usePagePlaces(BASES);
  const [gtin, setGtin] = useState(base?.gtin ?? "");
  const asksGtin = Boolean(base?.gtin) || places(type.typeId ?? undefined, "gtin");
  const save = useMutation({
    mutationFn: async ({ body, moved }: { body: BaseCreate; moved: HoardPropertyValueInput[] }) => {
      if (base) {
        const saved = await updateBase(base.id, body);
        await saveMoved("base", base.id, moved);
        return moved.length ? readBase(base.id) : saved;
      }
      const made = await createBase(body);
      return start.picture ? withPicture(made, start.picture, t) : made;
    },
    onSuccess: async (saved) => {
      queryClient.setQueryData(getReadBaseQueryKey(saved.id), saved);
      await queryClient.invalidateQueries({ queryKey: getListBasesQueryKey() });
      onSaved(saved);
    },
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (trackingUnitId === null) return;
    const body: BaseCreate = {
      name: name.trim(),
      status,
      notes: orNull(notes),
      sku: orNull(sku),
      ...(asksGtin ? { gtin: orNull(gtin) } : {}),
      category_id: categoryId,
      tracking_unit_id: trackingUnitId,
      low_stock_limit: orNull(fromField(lowStockLimit, base?.low_stock_limit)),
      cure_days: days(cureDays),
      warn_days: days(warnDays),
      open_days: days(openDays),
      ...type.body,
      ...(base ? {} : { start: startBody(start, true, seesCosts) }),
    };
    type.move((moved) => save.mutate({ body, moved }));
  };

  return (
    <form onSubmit={submit} className="contents">
      <DialogHeader>
        <DialogTitle>{base ? t("bases.edit") : t("bases.add")}</DialogTitle>
      </DialogHeader>
      <DialogBody className="flex flex-col gap-4">
        <Field label={t("hoard:common.name")}>
          <Input value={name} onChange={(event) => setName(event.target.value)} required />
        </Field>
        <div className="grid grid-cols-pair gap-4">
          <Field label={t("hoard:common.sku")}>
            <Input value={sku} onChange={(event) => setSku(event.target.value)} />
          </Field>
          {asksGtin && (
            <Field label={t("items.gtin")} hint={t("items.gtinHint")}>
              <Input
                value={gtin}
                inputMode="numeric"
                autoComplete="off"
                onChange={(event) => setGtin(event.target.value)}
              />
            </Field>
          )}
          <Field label={t("hoard:common.category")}>
            <IdSelect
              value={categoryId}
              options={categoriesOf("base")}
              onChange={(next) => {
                setCategoryId(next);
                type.category(next);
              }}
              none={t("hoard:common.none")}
            />
          </Field>
          <Field label={t("items.type")}>
            <TypePicker kind="base" value={type.typeId} onChange={type.choose} />
          </Field>
          <Field label={t("materials.trackingUnit")}>
            <UnitPicker value={trackingUnitId} onChange={setTrackingUnitId} />
          </Field>
          <Field label={t("hoard:common.lowStockLimit")}>
            <Input
              inputMode="decimal"
              value={lowStockLimit}
              onChange={(event) => setLowStockLimit(event.target.value)}
            />
          </Field>
          <WarnDaysField value={warnDays} onChange={setWarnDays} />
          <OpenDaysField value={openDays} onChange={setOpenDays} />
          <CureDaysField value={cureDays} onChange={setCureDays} />
          {base && <StatusField value={status} onChange={setStatus} />}
        </div>
        <Field label={t("hoard:common.notes")}>
          <Textarea value={notes} onChange={(event) => setNotes(event.target.value)} />
        </Field>
        {!base && <StartFields value={start} onChange={setStart} unit={unit(trackingUnitId)} />}
        {save.isError && (
          <p role="alert" className="text-sm text-destructive">
            {errorMessage(save.error, t, "bases.saveFailed")}
          </p>
        )}
        {type.dialog}
      </DialogBody>
      <DialogFooter
        submitLabel={t("hoard:common.save")}
        pending={save.isPending}
        pendingLabel={t("hoard:common.saving")}
        disabled={!name.trim() || trackingUnitId === null}
      />
    </form>
  );
}
