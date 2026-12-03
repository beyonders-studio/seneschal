import { Link } from "@tanstack/react-router";
import { PackageOpen } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { Expiry, ItemLotRead, LotRead } from "@/api/generated/hoard.schemas";
import { toast } from "@/components/Toaster";
import { DeclarationsPanel } from "@/features/declarations/DeclarationsPanel";
import { DocumentsSection } from "@/features/documents/DocumentsSection";
import { builtin, type HoardKind, RecordTable } from "@/features/fields/records";
import { HoldSection } from "@/features/holds/HoldSection";
import { useQuantity } from "@/features/items/format";
import { RecordStamps } from "@/features/items/Holdings";
import { OpenLotDialog, opens } from "@/features/lots/OpenLotDialog";
import { useSettingsNames } from "@/features/settings/names";
import { TraceSection } from "@/features/trace/TraceSection";
import { useSession } from "@/session";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { at, detailLayoutSpec } from "@/ui/layouts/detailLayout";
import { formatDate } from "@/ui/lib/formatDate";

/** A lot's number, which opens its page, marked when it is an opened lot. */
function LotNumber({ item }: { item: ItemLotRead }) {
  return (
    <span className="inline-flex items-center gap-2">
      <Link
        to="/stock/lots/$lotId"
        params={{ lotId: String(item.id) }}
        className="font-medium underline-offset-4 hover:underline"
      >
        {item.number}
      </Link>
      {item.opened_on && <OpenedBadge openedOn={item.opened_on} />}
    </span>
  );
}

/** Marks an opened lot, with the day it was opened. */
export function OpenedBadge({ openedOn }: { openedOn: string }) {
  const { t } = useTranslation("catalog");
  return (
    <Badge variant="secondary">{t("items.opening.badge", { date: formatDate(openedOn) })}</Badge>
  );
}

const Location = ({ item }: { item: ItemLotRead }) => useSettingsNames().location(item.location_id);
const Balance = ({ item }: { item: ItemLotRead }) => (
  <span className="inline-flex items-center gap-2 tabular-nums">
    {item.on_hold && <OnHoldBadge />}
    {useQuantity()(item.balance)}
  </span>
);

/** A lot's expiry, marked when it expires soon or has expired. */
const Expires = ({ item }: { item: ItemLotRead }) => (
  <span className="inline-flex items-center gap-2">
    {formatDate(item.expires_on)}
    {item.expiry && <ExpiryBadge expiry={item.expiry} />}
  </span>
);

/** Marks a lot that expires soon, within its item's warning days, or has expired. */
export function ExpiryBadge({ expiry }: { expiry: Expiry }) {
  const { t } = useTranslation("catalog");
  return (
    <Badge variant={expiry === "expired" ? "destructive" : "warning"}>
      {t(`items.expiry.${expiry}`)}
    </Badge>
  );
}

/** Marks a lot on hold. */
export function OnHoldBadge() {
  const { t } = useTranslation("holds");
  return <Badge variant="outline">{t("section.badge")}</Badge>;
}

const field = (id: string) => ({ type: "field", props: { field: id } });

/** Lots, as an item's page lists them and a lot's own page shows one. */
export const LOTS: HoardKind<ItemLotRead, LotRead> = {
  kind: "lot",
  fields: [
    builtin("number", "catalog:items.lot", (lot) => lot.number, LotNumber),
    builtin("location", "hoard:common.location", (lot) => lot.location_id, Location),
    builtin(
      "dated_on",
      "hoard:common.date",
      (lot) => lot.dated_on,
      ({ item }) => formatDate(item.dated_on)
    ),
    builtin("expires_on", "catalog:items.expires", (lot) => lot.expires_on, Expires),
    builtin(
      "opened_on",
      "catalog:items.opening.openedOn",
      (lot) => lot.opened_on,
      ({ item }) => item.opened_on && formatDate(item.opened_on)
    ),
    builtin("balance", "catalog:items.balance", (lot) => lot.balance, Balance),
    builtin(
      "notes",
      "hoard:common.notes",
      (lot) => lot.notes,
      ({ item }) => item.notes
    ),
  ],
  pageFields: [
    builtin(
      "hold",
      "holds:section.title",
      (lot) => lot.id,
      ({ item }) => <HoldSection lot={item} />
    ),
    builtin(
      "trace",
      "trace:section.title",
      (lot) => lot.id,
      ({ item }) => <TraceSection lot={item} />
    ),
    builtin(
      "declarations",
      "declarations:panel.title",
      (lot) => lot.id,
      ({ item }) => <DeclarationsPanel of="lot" id={item.id} />
    ),
    builtin(
      "documents",
      "documents:section.title",
      (lot) => lot.id,
      ({ item }) => <DocumentsSection of="lot" id={item.id} />
    ),
  ],
  columns: ["number", "location", "dated_on", "expires_on", "balance", "notes"],
  spec: detailLayoutSpec({
    kind: "lot",
    shipped: {
      header: [],
      main: [
        at(1, {
          type: "section",
          children: ["location", "dated_on", "expires_on", "balance", "notes"].map(field),
        }),
        at(3, field("trace")),
        at(5, { type: "byline" }),
      ],
      // What is short sits beside the lot's trace: its hold, what it
      // declares, its properties and documents.
      side: [
        at(2, field("hold")),
        at(4, field("declarations")),
        at(4, { type: "section", children: [{ type: "properties" }] }),
        at(4, field("documents")),
      ],
    },
    fieldParts: ["field", "properties"],
  }),
  parts: { byline: (_node, item) => <RecordStamps record={item} /> },
  href: (lot) => `/stock/lots/${lot.id}`,
};

/** How an item's page opens one of its lots: the days its item keeps once
 *  opened, the unit it counts in, and what to do once one is opened. */
export interface Opening {
  openDays: number | null;
  unit?: string;
  onChanged: () => void;
}

/** An item's lots, oldest first, each opened lot after the lot it was opened
 *  from, with what is left of each. With `opening`, one of them is opened
 *  here while Hoard may change. */
export function LotsTable({ lots, opening }: { lots: ItemLotRead[]; opening?: Opening }) {
  const { t } = useTranslation("catalog");
  const { read_only } = useSession();
  const [open, setOpen] = useState(false);
  const opensHere = opening !== undefined && !read_only && lots.some(opens);
  return (
    <div className="flex flex-col gap-2">
      {lots.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t("items.noLots")}</p>
      ) : (
        <RecordTable of={LOTS} items={lots} />
      )}
      {opensHere && (
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
            <PackageOpen aria-hidden />
            {t("items.opening.title")}
          </Button>
          <OpenLotDialog
            lots={lots}
            openDays={opening.openDays}
            unit={opening.unit}
            open={open}
            onOpenChange={setOpen}
            onOpened={(opened) => {
              toast.success(t("items.opening.opened", { number: opened.number }));
              opening.onChanged();
            }}
          />
        </div>
      )}
    </div>
  );
}
