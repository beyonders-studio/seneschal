import { useMutation } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import type { ItemLotRead, LotRead } from "@/api/generated/hoard.schemas";
import { openLot } from "@/api/generated/lots/lots";
import { today } from "@/features/adjustments/labels";
import { useQuantity } from "@/features/items/format";
import { IdSelect } from "@/features/items/IdSelect";
import { useSettingsNames } from "@/features/settings/names";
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
import { formatDate } from "@/ui/lib/formatDate";

/** Whether some of `lot` may be opened: it holds stock, is sealed and isn't on hold. */
export const opens = (lot: ItemLotRead): boolean =>
  Number(lot.balance) > 0 && lot.opened_on === null && !lot.on_hold;

/** `day`, a date as the API writes it, `count` days later. */
const later = (day: string, count: number): string => {
  const [year, month, date] = day.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, date + count)).toISOString().slice(0, 10);
};

/** When a lot expiring on `expires` expires once opened on `openedOn`, its
 *  item keeping `openDays` after opening; null when it doesn't expire. */
export const expiresOnceOpened = (
  expires: string | null,
  openedOn: string,
  openDays: number | null
): string | null => {
  if (openDays === null) return expires;
  const after = later(openedOn, openDays);
  return expires === null || after < expires ? after : expires;
};

/**
 * Opening some of one of `lots` (a bottle of several, say) into a lot of its
 * own, in a dialog: it keeps the lot's number, expires by the item's
 * `openDays` after opening, and is used before what is still sealed.
 */
export function OpenLotDialog({
  lots,
  openDays,
  unit,
  open,
  onOpenChange,
  onOpened,
}: {
  lots: ItemLotRead[];
  openDays: number | null;
  unit?: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onOpened: (opened: LotRead) => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        {open && (
          <OpenLotForm
            lots={lots.filter(opens)}
            openDays={openDays}
            unit={unit}
            onOpened={(opened) => {
              onOpenChange(false);
              onOpened(opened);
            }}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

function OpenLotForm({
  lots,
  openDays,
  unit,
  onOpened,
}: {
  lots: ItemLotRead[];
  openDays: number | null;
  unit?: string;
  onOpened: (opened: LotRead) => void;
}) {
  const { t } = useTranslation("catalog");
  const quantity = useQuantity();
  const names = useSettingsNames();
  const [lotId, setLotId] = useState<number | null>(lots[0]?.id ?? null);
  const [amount, setAmount] = useState("");
  const [openedOn, setOpenedOn] = useState(today());
  const lot = lots.find((each) => each.id === lotId);
  const withUnit = (value: string) => [quantity(value), unit].filter(Boolean).join(" ");
  const expires = lot && openedOn ? expiresOnceOpened(lot.expires_on, openedOn, openDays) : null;

  const save = useMutation({
    mutationFn: () => openLot(lotId ?? 0, { quantity: amount, opened_on: openedOn || undefined }),
    onSuccess: onOpened,
  });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (lotId !== null) save.mutate();
  };

  return (
    <form onSubmit={submit} className="contents">
      <DialogHeader>
        <DialogTitle>{t("items.opening.title")}</DialogTitle>
      </DialogHeader>
      <DialogBody className="flex flex-col gap-4">
        {lots.length > 1 && (
          <Field label={t("items.lot")}>
            <IdSelect
              value={lotId}
              options={lots.map((each) => ({
                id: each.id,
                name: t("items.opening.lotAt", {
                  number: each.number,
                  left: withUnit(each.balance),
                  location: names.location(each.location_id),
                }),
              }))}
              onChange={setLotId}
            />
          </Field>
        )}
        <div className="grid grid-cols-pair gap-4">
          <Field
            label={t("items.opening.quantity")}
            hint={lot && t("items.move.most", { most: withUnit(lot.balance) })}
          >
            <Input
              required
              inputMode="decimal"
              value={amount}
              onChange={(event) => setAmount(event.target.value)}
            />
          </Field>
          <Field label={t("items.opening.openedOn")}>
            <Input
              type="date"
              required
              value={openedOn}
              onChange={(event) => setOpenedOn(event.target.value)}
            />
          </Field>
        </div>
        {lot && (
          <p className="text-sm">
            {expires === null
              ? t("items.opening.neverExpires")
              : openDays === null || expires === lot.expires_on
                ? t("items.opening.keepsExpiry", { date: formatDate(expires) })
                : t("items.opening.useBy", { date: formatDate(expires) })}
          </p>
        )}
        <p className="text-sm text-muted-foreground">{t("items.opening.hint")}</p>
        {save.isError && (
          <p role="alert" className="text-sm text-destructive">
            {errorMessage(save.error, t, "items.opening.failed")}
          </p>
        )}
      </DialogBody>
      <DialogFooter
        submitLabel={t("items.opening.submit")}
        disabled={lotId === null}
        pending={save.isPending}
        pendingLabel={t("hoard:common.saving")}
      />
    </form>
  );
}
