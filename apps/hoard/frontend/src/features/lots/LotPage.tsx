import { useMutation } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { ArrowLeft, PackageOpen, Undo2 } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { LotRead } from "@/api/generated/hoard.schemas";
import { undoLotOpening, useReadLot } from "@/api/generated/lots/lots";
import { toast } from "@/components/Toaster";
import { useMovementLabels } from "@/features/adjustments/labels";
import { LayoutsButton, RecordDetail } from "@/features/fields/records";
import { ExpiryBadge, LOTS, OnHoldBadge, OpenedBadge } from "@/features/items/lots";
import { OpenLotDialog, opens } from "@/features/lots/OpenLotDialog";
import { errorMessage } from "@/lib/errors";
import { useSession } from "@/session";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { StatusMessage } from "@/ui/status-message";

/** The page a lot is of: its item's, a variation's being its product's. */
function ItemLink({ lot }: { lot: LotRead }) {
  const { item } = lot;
  const label = useMovementLabels().item(item);
  const className = "inline-flex items-center gap-1 text-sm text-muted-foreground hover:underline";
  const content = (
    <>
      <ArrowLeft aria-hidden className="size-4" />
      {label}
    </>
  );
  if (item.kind === "material")
    return (
      <Link
        to="/stock/materials/$materialId"
        params={{ materialId: String(item.id) }}
        className={className}
      >
        {content}
      </Link>
    );
  if (item.kind === "base")
    return (
      <Link to="/stock/bases/$baseId" params={{ baseId: String(item.id) }} className={className}>
        {content}
      </Link>
    );
  return (
    <Link
      to="/stock/products/$productId"
      params={{ productId: String(lot.product_id) }}
      className={className}
    >
      {content}
    </Link>
  );
}

/** The lot an opened lot was opened from, opening its page. */
function OpenedFrom({ lot }: { lot: LotRead }) {
  const { t } = useTranslation("catalog");
  if (lot.opened_from_id === null) return null;
  return (
    <Link
      to="/stock/lots/$lotId"
      params={{ lotId: String(lot.opened_from_id) }}
      className="text-sm text-muted-foreground underline-offset-4 hover:underline"
    >
      {t("items.opening.from", { number: lot.number })}
    </Link>
  );
}

/** Opening some of a sealed lot, which goes to the opened lot's page; and
 *  undoing an opened lot's opening while nothing else names it, which goes
 *  back to the lot it was opened from. Nothing while Hoard is read-only. */
function OpeningActions({ lot, onChanged }: { lot: LotRead; onChanged: () => void }) {
  const { t } = useTranslation("catalog");
  const { read_only } = useSession();
  const navigate = useNavigate();
  const [opening, setOpening] = useState(false);
  const [undoing, setUndoing] = useState(false);
  const undo = useMutation({ mutationFn: () => undoLotOpening(lot.id) });
  if (read_only) return null;
  const toLot = (lotId: number) =>
    void navigate({ to: "/stock/lots/$lotId", params: { lotId: String(lotId) } });
  return (
    <>
      {opens(lot) && (
        <>
          <Button variant="outline" size="sm" onClick={() => setOpening(true)}>
            <PackageOpen aria-hidden />
            {t("items.opening.title")}
          </Button>
          <OpenLotDialog
            lots={[lot]}
            openDays={lot.open_days}
            open={opening}
            onOpenChange={setOpening}
            onOpened={(opened) => {
              toast.success(t("items.opening.opened", { number: opened.number }));
              onChanged();
              toLot(opened.id);
            }}
          />
        </>
      )}
      {lot.opening_undoable && (
        <>
          <Button variant="outline" size="sm" onClick={() => setUndoing(true)}>
            <Undo2 aria-hidden />
            {t("items.opening.undo")}
          </Button>
          <ConfirmDialog
            open={undoing}
            onOpenChange={setUndoing}
            title={t("items.opening.undoTitle", { number: lot.number })}
            description={t("items.opening.undoBody")}
            confirmLabel={t("items.opening.undo")}
            isLoading={undo.isPending}
            onConfirm={async () => {
              try {
                await undo.mutateAsync();
                toast.success(t("items.opening.undone"));
                if (lot.opened_from_id !== null) toLot(lot.opened_from_id);
              } catch (error) {
                setUndoing(false);
                toast.error(errorMessage(error, t, "items.opening.undoFailed"));
              }
            }}
          />
        </>
      )}
    </>
  );
}

/** One lot, under Stock: its fields and properties, its hold, its trace, its
 *  declarations and its documents, where its layout puts them. */
export function LotPage({ lotId }: { lotId: number }) {
  const { t } = useTranslation("fields");
  const { data: lot, error, refetch } = useReadLot(lotId);

  if (error)
    return (
      <StatusMessage
        title={errorMessage(error, t, "hoard:errors.NOT_FOUND")}
        onRetry={() => void refetch()}
      />
    );
  if (!lot) return <p className="text-sm text-muted-foreground">{t("hoard:common.loading")}</p>;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <ItemLink lot={lot} />
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-xl font-semibold tracking-tight">
              {t("lot", { number: lot.number })}
            </h2>
            {lot.opened_on && <OpenedBadge openedOn={lot.opened_on} />}
            {lot.expiry && <ExpiryBadge expiry={lot.expiry} />}
            {lot.on_hold && <OnHoldBadge />}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <OpeningActions lot={lot} onChanged={() => void refetch()} />
            <LayoutsButton of={LOTS} rows={[lot]} page={lot} />
          </div>
        </div>
        <OpenedFrom lot={lot} />
      </div>
      <RecordDetail of={LOTS} item={lot} onSaved={() => void refetch()} />
    </div>
  );
}
