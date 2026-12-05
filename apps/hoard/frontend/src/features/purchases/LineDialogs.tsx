import { ScanButton, useScanTarget } from "@seneschal/app/scan";
import { Link } from "@tanstack/react-router";
import { type FormEvent, type ReactNode, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type { LastCost, PurchaseLineRead, PurchaseRead } from "@/api/generated/hoard.schemas";
import { setItemGtin } from "@/api/generated/items/items";
import {
  readLastCost,
  useCreatePurchaseLine,
  useReceivePurchaseLine,
  useUpdatePurchaseLine,
} from "@/api/generated/purchases/purchases";
import { scanCode } from "@/api/generated/scans/scans";
import { toast } from "@/components/Toaster";
import { ItemField, type ItemUnits } from "@/features/adjustments/fields";
import { today, useMovementLabels } from "@/features/adjustments/labels";
import { fromField, inField } from "@/features/items/format";
import { SdsMissingBadge } from "@/features/sds/SdsSection";
import { useSettingsNames } from "@/features/settings/names";
import { errorMessage } from "@/lib/errors";
import { useCurrencyPlaces } from "@/lib/money";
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

/** What a dialog on a purchase's line is for: adding one, changing one, or receiving one. */
export type LineAction =
  | { kind: "add" }
  | { kind: "edit"; line: PurchaseLineRead }
  | { kind: "receive"; line: PurchaseLineRead };

/**
 * The dialog `action` opens on `purchase`'s lines. Closing it drops what was
 * typed; `onSaved` takes the purchase as it is after.
 */
export function LineDialog({
  purchase,
  action,
  onClose,
  onSaved,
}: {
  purchase: PurchaseRead;
  action: LineAction | null;
  onClose: () => void;
  onSaved: (saved: PurchaseRead) => void;
}) {
  const { t } = useTranslation("movements");
  const done = (saved: PurchaseRead) => {
    onClose();
    onSaved(saved);
  };
  return (
    <Dialog open={action !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{action ? t(`purchases.lines.${action.kind}Title`) : null}</DialogTitle>
        </DialogHeader>
        {action?.kind === "receive" ? (
          <ReceiveForm purchase={purchase} line={action.line} onSaved={done} />
        ) : action ? (
          <LineForm
            purchase={purchase}
            line={action.kind === "edit" ? action.line : undefined}
            onSaved={done}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function DialogForm({
  onSubmit,
  saving,
  children,
  submitLabel,
}: {
  onSubmit: () => Promise<void>;
  saving: boolean;
  children: ReactNode;
  submitLabel?: string;
}) {
  const { t } = useTranslation("movements");
  return (
    <form
      className="contents"
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        void onSubmit();
      }}
    >
      <DialogBody className="space-y-4">{children}</DialogBody>
      <DialogFooter>
        <Button type="submit" disabled={saving}>
          {saving ? t("hoard:common.saving") : (submitLabel ?? t("hoard:common.save"))}
        </Button>
      </DialogFooter>
    </form>
  );
}

/** The places a unit cost worked out from a total shows, as a field shows any amount. */
const COST_PLACES = 2;

/**
 * `value` to `places`, as an input shows it: blank when it is not a number,
 * as when what it was worked out from is blank or nought.
 */
const shown = (value: number, places: number): string =>
  Number.isFinite(value) ? String(Number(value.toFixed(places))) : "";

/** `typed` as a number: not one when it is blank, so nothing is worked out from it. */
const typedNumber = (typed: string): number => (typed.trim() === "" ? Number.NaN : Number(typed));

function LineForm({
  purchase,
  line,
  onSaved,
}: {
  purchase: PurchaseRead;
  line?: PurchaseLineRead;
  onSaved: (saved: PurchaseRead) => void;
}) {
  const { t } = useTranslation("movements");
  const seesCosts = useSeesCosts();
  const names = useSettingsNames();
  const currencyPlaces = useCurrencyPlaces();
  const { item: itemName, date } = useMovementLabels();
  const [itemId, setItemId] = useState(line?.item.id ?? null);
  // The item picked last, so the last cost of one picked before it is dropped.
  const picked = useRef(itemId);
  const [units, setUnits] = useState<ItemUnits>({
    purchase: line?.purchase_unit_id ?? null,
    tracking: line?.tracking_unit_id ?? null,
  });
  const [quantity, setQuantity] = useState(inField(line?.purchase_quantity));
  const [tracking, setTracking] = useState(inField(line?.tracking_quantity));
  // The cost as typed: of one purchase unit, or of the whole line. The other
  // is worked out from it and the quantity bought. `from` is the purchase it
  // was filled in from, until it is typed over.
  const [cost, setCost] = useState<{ of: "unit" | "total"; value: string; from?: LastCost }>({
    of: "unit",
    value: inField(line?.unit_cost),
  });
  const [receivedOn, setReceivedOn] = useState(line?.received_on ?? "");
  const create = useCreatePurchaseLine();
  const update = useUpdatePurchaseLine();

  // What the unit cost field opened with, or was filled in with, exactly.
  const storedCost = cost.from?.unit_cost ?? line?.unit_cost;
  // Worked out from what each field holds exactly: a field left as it opened
  // stands for the amount Hoard keeps, not its rounding.
  const quantityBought = typedNumber(fromField(quantity, line?.purchase_quantity));
  const unitCost =
    cost.of === "unit" ? cost.value : shown(typedNumber(cost.value) / quantityBought, COST_PLACES);
  const totalCost =
    cost.of === "total"
      ? cost.value
      : shown(typedNumber(fromField(cost.value, storedCost)) * quantityBought, currencyPlaces);
  const purchaseUnit = names.unit(units.purchase);
  const trackingUnit = names.unit(units.tracking);

  /** Pick `id`, filling in what it cost the last time it was bought, unless
   *  a cost has been typed. */
  const chooseItem = async (id: number | null) => {
    setItemId(id);
    picked.current = id;
    if (!seesCosts || (cost.value && !cost.from)) return;
    let last: LastCost | null = null;
    if (id !== null) {
      try {
        last = await readLastCost({ item_id: id });
      } catch {
        // Only a convenience: the cost is left to be typed.
      }
    }
    if (picked.current !== id) return;
    setCost(
      last ? { of: "unit", value: inField(last.unit_cost), from: last } : { of: "unit", value: "" }
    );
  };

  const submit = async () => {
    if (itemId === null) return;
    const bought = fromField(quantity, line?.purchase_quantity);
    const tracked = fromField(tracking, line?.tracking_quantity);
    // A tracking quantity left as it was is made again from a new purchase quantity.
    const amounts = {
      ...(tracked && tracked !== line?.tracking_quantity ? { tracking_quantity: tracked } : {}),
      ...(seesCosts
        ? cost.of === "total" && cost.value
          ? { total_cost: cost.value }
          : { unit_cost: (cost.of === "unit" && fromField(cost.value, storedCost)) || "0" }
        : {}),
    };
    try {
      onSaved(
        line
          ? await update.mutateAsync({
              purchaseId: purchase.id,
              lineId: line.id,
              data: {
                ...(itemId !== line.item.id ? { item_id: itemId } : {}),
                ...(bought !== line.purchase_quantity ? { purchase_quantity: bought } : {}),
                ...(receivedOn !== (line.received_on ?? "") ? { received_on: receivedOn } : {}),
                ...amounts,
              },
            })
          : await create.mutateAsync({
              purchaseId: purchase.id,
              data: { item_id: itemId, purchase_quantity: bought, ...amounts },
            })
      );
    } catch (error) {
      toast.error(errorMessage(error, t, "purchases.saveFailed"));
    }
  };

  return (
    <DialogForm onSubmit={submit} saving={create.isPending || update.isPending}>
      <ItemField
        bought
        label={t("purchases.lines.item")}
        value={itemId}
        chosen={line ? itemName(line.item) : null}
        onChange={(id) => void chooseItem(id)}
        onUnits={setUnits}
      />
      <div className="grid grid-cols-pair gap-4">
        <Field
          label={
            purchaseUnit
              ? t("purchases.lines.purchaseQuantityIn", { unit: purchaseUnit })
              : t("purchases.lines.purchaseQuantity")
          }
        >
          <Input
            required
            inputMode="decimal"
            value={quantity}
            onChange={(event) => setQuantity(event.target.value)}
          />
        </Field>
        <Field
          label={
            trackingUnit
              ? t("purchases.lines.trackingQuantityIn", { unit: trackingUnit })
              : t("purchases.lines.trackingQuantity")
          }
          hint={t("purchases.lines.trackingHint")}
        >
          <Input
            inputMode="decimal"
            value={tracking}
            onChange={(event) => setTracking(event.target.value)}
          />
        </Field>
      </div>
      {seesCosts && (
        <div className="grid grid-cols-pair gap-4">
          <Field
            label={
              purchaseUnit
                ? t("purchases.lines.unitCostPer", { unit: purchaseUnit })
                : t("hoard:common.unitCost")
            }
            hint={
              cost.from
                ? t("purchases.lines.lastCost", {
                    code: cost.from.code,
                    date: date(cost.from.dated_on),
                  })
                : t("purchases.lines.unitCostHint")
            }
          >
            <Input
              inputMode="decimal"
              value={unitCost}
              onChange={(event) => setCost({ of: "unit", value: event.target.value })}
            />
          </Field>
          <Field label={t("purchases.lines.totalCost")} hint={t("purchases.lines.totalCostHint")}>
            <Input
              inputMode="decimal"
              value={totalCost}
              onChange={(event) => setCost({ of: "total", value: event.target.value })}
            />
          </Field>
        </div>
      )}
      {line?.received_on && (
        <ReceivedOnField purchase={purchase} value={receivedOn} onChange={setReceivedOn} />
      )}
    </DialogForm>
  );
}

function ReceiveForm({
  purchase,
  line,
  onSaved,
}: {
  purchase: PurchaseRead;
  line: PurchaseLineRead;
  onSaved: (saved: PurchaseRead) => void;
}) {
  const { t } = useTranslation("movements");
  const { quantity: amount } = useMovementLabels();
  const [receivedOn, setReceivedOn] = useState(today());
  const [quantity, setQuantity] = useState(inField(line.tracking_quantity));
  const [number, setNumber] = useState("");
  const [expiresOn, setExpiresOn] = useState("");
  const [notes, setNotes] = useState("");
  const receive = useReceivePurchaseLine();
  // A GTIN the scanned label carries that no item has yet, offered as this line's.
  const [unknownGtin, setUnknownGtin] = useState<string | null>(null);

  /** Fill the lot number and expiry from a scanned label of this line's item. */
  const scanLabel = async (text: string) => {
    let read: Awaited<ReturnType<typeof scanCode>>;
    try {
      read = await scanCode({ text, item_id: line.item.id });
    } catch (error) {
      toast.error(errorMessage(error, t, "purchases.lines.scanFailed"));
      return;
    }
    if (read.problems.includes("item_mismatch")) {
      toast.error(t("purchases.lines.scanOtherItem", { item: line.item.name }));
      return;
    }
    if (read.problems.includes("ambiguous")) toast.error(t("purchases.lines.scanAmbiguous"));
    const lot = read.kind === "gs1" ? read.lot : read.items.length ? null : read.text;
    if (lot) setNumber(lot);
    if (read.expires_on) setExpiresOn(read.expires_on);
    setUnknownGtin(read.problems.includes("unknown_gtin") ? read.gtin : null);
  };

  useScanTarget((text) => void scanLabel(text));

  const rememberGtin = async (gtin: string) => {
    try {
      await setItemGtin(line.item.id, { gtin });
      toast.success(t("purchases.lines.gtinRemembered", { gtin, item: line.item.name }));
      setUnknownGtin(null);
    } catch (error) {
      toast.error(errorMessage(error, t, "purchases.lines.gtinFailed"));
    }
  };

  const submit = async () => {
    const received = fromField(quantity, line.tracking_quantity);
    try {
      onSaved(
        await receive.mutateAsync({
          purchaseId: purchase.id,
          lineId: line.id,
          data: {
            received_on: receivedOn,
            // Less than the whole line receives that much, the rest staying on order.
            ...(received !== line.tracking_quantity ? { quantity: received } : {}),
            ...(number.trim() ? { number: number.trim() } : {}),
            ...(expiresOn ? { expires_on: expiresOn } : {}),
            ...(notes.trim() ? { notes: notes.trim() } : {}),
          },
        })
      );
    } catch (error) {
      toast.error(errorMessage(error, t, "purchases.receiveFailed"));
    }
  };

  return (
    <DialogForm
      onSubmit={submit}
      saving={receive.isPending}
      submitLabel={t("purchases.lines.receive")}
    >
      {line.sds_missing && <SdsReceiveNote line={line} />}
      <div className="grid grid-cols-pair gap-4">
        <ReceivedOnField purchase={purchase} value={receivedOn} onChange={setReceivedOn} />
        <Field
          label={t("purchases.lines.quantityReceived")}
          hint={t("purchases.lines.quantityReceivedHint", {
            quantity: amount(line.tracking_quantity),
          })}
        >
          <Input
            required
            inputMode="decimal"
            value={quantity}
            onChange={(event) => setQuantity(event.target.value)}
          />
        </Field>
      </div>
      <div className="flex justify-end">
        <ScanButton
          size="sm"
          label={t("purchases.lines.scanLabel")}
          onScan={(text) => void scanLabel(text)}
        />
      </div>
      {unknownGtin && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border p-2 text-sm">
          <span>
            {t("purchases.lines.gtinUnknown", { gtin: unknownGtin, item: line.item.name })}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => void rememberGtin(unknownGtin)}
          >
            {t("purchases.lines.rememberGtin")}
          </Button>
        </div>
      )}
      <Field label={t("purchases.lines.lotNumber")} hint={t("purchases.lines.lotNumberHint")}>
        <Input value={number} onChange={(event) => setNumber(event.target.value)} />
      </Field>
      <Field label={t("purchases.lines.expiresOn")}>
        <Input
          type="date"
          value={expiresOn}
          onChange={(event) => setExpiresOn(event.target.value)}
        />
      </Field>
      <Field label={t("hoard:common.notes")}>
        <Textarea value={notes} onChange={(event) => setNotes(event.target.value)} />
      </Field>
    </DialogForm>
  );
}

/** Asks, while a line is received, for the safety data sheet its material
 *  needs and has none of: the box it came in usually holds one. */
function SdsReceiveNote({ line }: { line: PurchaseLineRead }) {
  const { t } = useTranslation("sds");
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border p-2 text-sm">
      <span className="inline-flex items-center gap-2">
        <SdsMissingBadge />
        {t("receive.missing", { item: line.item.name })}
      </span>
      <Link
        to="/stock/materials/$materialId"
        params={{ materialId: String(line.item.id) }}
        className="font-medium underline-offset-4 hover:underline"
      >
        {t("receive.open")}
      </Link>
    </div>
  );
}

/** The day a line arrived: never before its purchase's date. */
function ReceivedOnField({
  purchase,
  value,
  onChange,
}: {
  purchase: PurchaseRead;
  value: string;
  onChange: (value: string) => void;
}) {
  const { t } = useTranslation("movements");
  return (
    <Field label={t("purchases.lines.receivedOn")}>
      <Input
        type="date"
        required
        min={purchase.dated_on}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </Field>
  );
}
