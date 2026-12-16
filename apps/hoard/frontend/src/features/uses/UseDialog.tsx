import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Minus, Plus, Trash2 } from "lucide-react";
import { type FormEvent, useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  UseLot,
  UsePlan,
  UsePreviewLine,
  UseRead,
  UseWrite,
} from "@/api/generated/hoard.schemas";
import { useListKits } from "@/api/generated/kits/kits";
import {
  getListUsesQueryKey,
  getReadUseQueryKey,
  previewUse,
  recordUse,
  updateUse,
} from "@/api/generated/uses/uses";
import { DataTable } from "@/components/DataTable";
import { ItemField } from "@/features/adjustments/fields";
import { LocationField } from "@/features/adjustments/LocationField";
import { today, useMovementLabels } from "@/features/adjustments/labels";
import { fromField, inField, orNull } from "@/features/items/format";
import { ExpiryBadge } from "@/features/items/lots";
import { UnitPicker } from "@/features/items/UnitPicker";
import { useSettingsNames } from "@/features/settings/names";
import { errorMessage } from "@/lib/errors";
import { useSearchMembers } from "@/lib/members";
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
import { formatDate } from "@/ui/lib/formatDate";
import type { AppColumnDef } from "@/ui/lib/table";
import { useDebouncedValue } from "@/ui/lib/useDebouncedValue";
import { MemberPicker } from "@/ui/member-picker";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { Textarea } from "@/ui/textarea";

/** The lot choice that leaves Hoard to choose. */
const ASSUMED = "assumed";

/** Whether `text` is a number above zero, as the API takes one. */
const isPositive = (text: string) => text.trim() !== "" && Number(text) > 0;

/** An extra as it is typed: its item, the name it opened with, how much and
 *  the exact amount it opened with, and its unit: its item's tracking unit
 *  while null. */
type DraftExtra = {
  key: number;
  itemId: number | null;
  name: string | null;
  quantity: string;
  stored: string | null;
  unitId: number | null;
};

/**
 * Recording what was used up, or changing `use`, in a dialog: the day, where,
 * who did them, how many of each kit (a tally to tap through on a phone),
 * and extras. What it would draw is worked out as it is typed, with each
 * item's lot, which can be named instead. Answers the use saved.
 */
export function UseDialog({
  use,
  open,
  onOpenChange,
  onSaved,
}: {
  use?: UseRead;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSaved?: (saved: UseRead) => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        {open && (
          <UseForm
            use={use}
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

function UseForm({ use, onSaved }: { use?: UseRead; onSaved: (saved: UseRead) => void }) {
  const { t } = useTranslation("kits");
  const queryClient = useQueryClient();
  const searchMembers = useSearchMembers();
  const { item } = useMovementLabels();
  const offered = useListKits().data?.items ?? [];
  const [datedOn, setDatedOn] = useState(use?.dated_on ?? today());
  const [location, setLocation] = useState<number | null>(use?.location_id ?? null);
  const [member, setMember] = useState<string | null>(use?.member_ref ?? null);
  const [notes, setNotes] = useState(use?.notes ?? "");
  const [counts, setCounts] = useState<Record<number, number>>(() =>
    Object.fromEntries((use?.kits ?? []).map((one) => [one.kit_id, one.count]))
  );
  const [extras, setExtras] = useState<DraftExtra[]>(
    () =>
      use?.lines
        .filter((line) => line.kit_id === null)
        .map((line, key) => ({
          key,
          itemId: line.item.id,
          name: item(line.item),
          quantity: inField(line.quantity),
          stored: line.quantity,
          unitId: null,
        })) ?? []
  );
  const [nextKey, setNextKey] = useState(extras.length);
  const [lots, setLots] = useState<Record<number, number>>(() =>
    Object.fromEntries(
      (use?.lines ?? [])
        .filter((line) => line.lot && !line.assumed)
        .map((line) => [line.item.id, line.lot?.id as number])
    )
  );
  // The kits this use counts that are no longer offered (archived), kept
  // so a change doesn't drop them.
  const kits = [
    ...offered.map((one) => ({ id: one.id, name: one.name })),
    ...(use?.kits ?? [])
      .filter((one) => !offered.some((each) => each.id === one.kit_id))
      .map((one) => ({ id: one.kit_id, name: one.name })),
  ];

  const plan = (): UsePlan => ({
    dated_on: datedOn || null,
    location_id: location,
    kits: Object.entries(counts)
      .filter(([, count]) => count > 0)
      .map(([kitId, count]) => ({ kit_id: Number(kitId), count })),
    extras: extras.flatMap((extra) => {
      const quantity = fromField(extra.quantity, extra.stored);
      return extra.itemId === null || !isPositive(quantity)
        ? []
        : [{ item_id: extra.itemId, quantity, unit_id: extra.unitId }];
    }),
    lots: Object.entries(lots).map(([itemId, lotId]) => ({
      item_id: Number(itemId),
      lot_id: lotId,
    })),
  });
  const planned = plan();
  const empty = planned.kits?.length === 0 && planned.extras?.length === 0;
  const drafted = useDebouncedValue(empty ? null : planned, 300);
  const preview = useQuery({
    queryKey: ["uses", "preview", drafted],
    queryFn: ({ signal }) => previewUse(drafted as UsePlan, undefined, signal),
    enabled: drafted !== null && !use,
    placeholderData: keepPreviousData,
  });

  const save = useMutation({
    mutationFn: () => {
      const body: UseWrite = {
        ...plan(),
        member_ref: member,
        notes: orNull(notes),
      };
      return use
        ? updateUse(use.id, {
            ...body,
            dated_on: datedOn,
            location_id: location ?? use.location_id,
          })
        : recordUse(body);
    },
    onSuccess: async (saved) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: getListUsesQueryKey() }),
        queryClient.invalidateQueries({ queryKey: getReadUseQueryKey(saved.id) }),
      ]);
      onSaved(saved);
    },
  });

  const count = (kitId: number, next: number) =>
    setCounts((current) => ({ ...current, [kitId]: Math.max(0, next) }));
  const change = (key: number, edit: Partial<DraftExtra>) =>
    setExtras((current) => current.map((one) => (one.key === key ? { ...one, ...edit } : one)));
  const add = () => {
    setExtras((current) => [
      ...current,
      { key: nextKey, itemId: null, name: null, quantity: "", stored: null, unitId: null },
    ]);
    setNextKey(nextKey + 1);
  };
  const name = (kitId: number) => kits.find((one) => one.id === kitId)?.name ?? "";
  /** Name the lot an item draws, or leave it to Hoard (null). */
  const nameLot = useCallback(
    (itemId: number, lotId: number | null) =>
      setLots((current) => {
        const next = { ...current };
        if (lotId === null) delete next[itemId];
        else next[itemId] = lotId;
        return next;
      }),
    []
  );
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!empty) save.mutate();
  };

  return (
    <form onSubmit={submit} className="contents">
      <DialogHeader>
        <DialogTitle>{use ? t("record.editTitle") : t("record.title")}</DialogTitle>
      </DialogHeader>
      <DialogBody className="flex flex-col gap-4">
        <div className="grid grid-cols-pair gap-4">
          <Field label={t("record.date")}>
            <Input
              type="date"
              required
              value={datedOn}
              onChange={(event) => setDatedOn(event.target.value)}
            />
          </Field>
          <LocationField value={location} onChange={setLocation} />
        </div>
        <Field label={t("record.member")}>
          <MemberPicker<string>
            searchMembers={searchMembers}
            scope={{ type: "community" }}
            placeholder={t("record.memberChoose")}
            emptyMessage={t("record.nobody")}
            value={member}
            onChange={setMember}
          />
        </Field>
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1 text-sm font-medium">{t("record.kits")}</legend>
          <p className="text-xs text-muted-foreground">{t("record.kitsHint")}</p>
          <ul className="flex flex-col divide-y">
            {kits.map((kit) => {
              const done = counts[kit.id] ?? 0;
              return (
                <li key={kit.id} className="flex items-center justify-between gap-3 py-2">
                  <span className="text-sm">{kit.name}</span>
                  <span className="inline-flex items-center gap-1">
                    <Button
                      type="button"
                      variant="outline"
                      size="icon"
                      aria-label={t("record.fewer", { name: kit.name })}
                      disabled={done === 0}
                      onClick={() => count(kit.id, done - 1)}
                    >
                      <Minus aria-hidden />
                    </Button>
                    <Input
                      type="number"
                      min={0}
                      step={1}
                      inputMode="numeric"
                      aria-label={t("record.count", { name: kit.name })}
                      className="w-16 text-center tabular-nums"
                      value={done}
                      onChange={(event) => count(kit.id, Number(event.target.value) || 0)}
                    />
                    <Button
                      type="button"
                      variant="outline"
                      size="icon"
                      aria-label={t("record.more", { name: kit.name })}
                      onClick={() => count(kit.id, done + 1)}
                    >
                      <Plus aria-hidden />
                    </Button>
                  </span>
                </li>
              );
            })}
          </ul>
        </fieldset>
        <fieldset className="flex flex-col gap-3">
          <legend className="mb-1 text-sm font-medium">{t("record.extras")}</legend>
          <p className="text-xs text-muted-foreground">{t("record.extrasHint")}</p>
          {extras.map((extra, index) => (
            <div key={extra.key} className="flex flex-wrap items-end gap-2">
              <div className="min-w-48 flex-1">
                <ItemField
                  kinds={["material", "base", "variation"]}
                  bundles={false}
                  label={t("record.item", { number: index + 1 })}
                  value={extra.itemId}
                  chosen={extra.name}
                  onChange={(itemId) => change(extra.key, { itemId, unitId: null })}
                />
              </div>
              <div className="w-28">
                <Field label={t("record.quantity")}>
                  <Input
                    inputMode="decimal"
                    value={extra.quantity}
                    onChange={(event) => change(extra.key, { quantity: event.target.value })}
                  />
                </Field>
              </div>
              <div className="w-40">
                <Field label={t("record.unit")}>
                  <UnitPicker
                    value={extra.unitId}
                    onChange={(unitId) => change(extra.key, { unitId })}
                  />
                </Field>
              </div>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label={t("record.removeExtra", { number: index + 1 })}
                onClick={() =>
                  setExtras((current) => current.filter((one) => one.key !== extra.key))
                }
              >
                <Trash2 aria-hidden />
              </Button>
            </div>
          ))}
          <Button type="button" variant="outline" size="sm" className="self-start" onClick={add}>
            <Plus aria-hidden />
            {t("record.addExtra")}
          </Button>
        </fieldset>
        {!use && (
          <section className="flex flex-col gap-2">
            <h3 className="text-sm font-medium">{t("record.draws")}</h3>
            <p className="text-xs text-muted-foreground">{t("record.drawsHint")}</p>
            {preview.isError ? (
              <p className="text-sm text-muted-foreground">
                {errorMessage(preview.error, t, "record.previewFailed")}
              </p>
            ) : empty || !preview.data ? (
              <p className="text-sm text-muted-foreground">{t("record.drawsNothing")}</p>
            ) : (
              <DrawsTable lines={preview.data.lines} kitName={name} named={lots} onName={nameLot} />
            )}
          </section>
        )}
        <Field label={t("record.notes")}>
          <Textarea value={notes} onChange={(event) => setNotes(event.target.value)} />
        </Field>
        {save.isError && (
          <p role="alert" className="text-sm text-destructive">
            {errorMessage(save.error, t, "record.saveFailed")}
          </p>
        )}
      </DialogBody>
      <DialogFooter
        submitLabel={t(use ? "record.save" : "record.submit")}
        pending={save.isPending}
        pendingLabel={t("hoard:common.saving")}
        disabled={empty}
      />
    </form>
  );
}

/** A line a use would draw as its table shows it: the line, its words, and
 *  whether its lot is chosen there. */
type DrawRow = {
  line: UsePreviewLine;
  index: number;
  item: string;
  for: string;
  quantity: string;
  /** The first line of its item, which names the lot all of them draw. */
  choosing: boolean;
  /** The lot named for its item, if one is. */
  named: number | undefined;
};

/** What a use would draw: each line's item, what it is for, how much, and
 *  its lot, which the first line of each item lets be named. */
function DrawsTable({
  lines,
  kitName,
  named,
  onName,
}: {
  lines: UsePreviewLine[];
  kitName: (kitId: number) => string;
  named: Record<number, number>;
  onName: (itemId: number, lotId: number | null) => void;
}) {
  const { t } = useTranslation("kits");
  const { item, quantity } = useMovementLabels();
  const { unit } = useSettingsNames();
  const first = new Set<number>();
  const rows = lines.map((line, index): DrawRow => {
    const choosing = !first.has(line.item.id) && line.lots.length > 0;
    first.add(line.item.id);
    return {
      line,
      index,
      item: item(line.item),
      for: line.kit_id === null ? t("uses.lines.extra") : kitName(line.kit_id),
      quantity: [quantity(line.quantity), unit(line.tracking_unit_id)].filter(Boolean).join(" "),
      choosing,
      named: named[line.item.id],
    };
  });
  const columns = useMemo<AppColumnDef<DrawRow>[]>(
    () => [
      { id: "item", header: () => t("uses.lines.item"), cell: ({ row }) => row.original.item },
      { id: "for", header: () => t("uses.lines.for"), cell: ({ row }) => row.original.for },
      {
        id: "quantity",
        header: () => <div className="text-right">{t("uses.lines.quantity")}</div>,
        cell: ({ row }) => <div className="text-right tabular-nums">{row.original.quantity}</div>,
      },
      {
        id: "lot",
        header: () => t("uses.lines.lot"),
        cell: ({ row }) => {
          const { line, choosing, named } = row.original;
          return (
            <span className="inline-flex flex-wrap items-center gap-2">
              {choosing ? (
                <LotChoice line={line} named={named} onName={onName} />
              ) : (
                <span className="text-sm">{line.lot?.number ?? t("record.noLot")}</span>
              )}
              {line.lot?.expiry && <ExpiryBadge expiry={line.lot.expiry} />}
            </span>
          );
        },
      },
    ],
    [t, onName]
  );
  return (
    <DataTable
      shownFrom={{ for: "sm" }}
      columns={columns}
      data={rows}
      // A preview's lines have no ids.
      getRowId={(row) => String(row.index)}
    />
  );
}

/** The lot a line will draw, named among those of its item, or left for
 *  Hoard to choose. */
function LotChoice({
  line,
  named,
  onName,
}: {
  line: UsePreviewLine;
  /** The lot named for its item, if one is. */
  named: number | undefined;
  onName: (itemId: number, lotId: number | null) => void;
}) {
  const { t } = useTranslation("kits");
  const { quantity } = useMovementLabels();
  const lotName = (lot: UseLot) =>
    lot.expires_on
      ? t("record.lotExpires", {
          number: lot.number,
          balance: quantity(lot.balance),
          date: formatDate(lot.expires_on),
        })
      : t("record.lotOption", { number: lot.number, balance: quantity(lot.balance) });
  return (
    <Select
      value={String(named ?? ASSUMED)}
      onValueChange={(next) => onName(line.item.id, next === ASSUMED ? null : Number(next))}
    >
      <SelectTrigger
        aria-label={t("uses.lines.lot")}
        className="min-w-36 text-left whitespace-normal"
      >
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={ASSUMED}>
          {t("record.assumeLot")}
          {line.assumed && line.lot ? ` (${line.lot.number})` : ""}
        </SelectItem>
        {line.lots.map((lot) => (
          <SelectItem key={lot.id} value={String(lot.id)}>
            {lotName(lot)}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
