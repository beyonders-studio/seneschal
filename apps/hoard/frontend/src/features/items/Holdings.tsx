import { ArrowRightLeft, Diff, MapPin, Pencil } from "lucide-react";
import { Suspense, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { ItemStockRead } from "@/api/generated/hoard.schemas";
import { DataTable } from "@/components/DataTable";
import { AdjustmentDialog } from "@/features/adjustments/AdjustmentDialog";
import { useMovementLabels } from "@/features/adjustments/labels";
import { BinDialog, useBinLabel } from "@/features/items/bins";
import { useQuantity } from "@/features/items/format";
import { type Movable, TransferDialog } from "@/features/items/transfer";
import { useSettingsNames } from "@/features/settings/names";
import { useMemberNames } from "@/lib/members";
import { useSession } from "@/session";
import { Button } from "@/ui/button";
import type { AppColumnDef } from "@/ui/lib/table";
import { RelativeTime } from "@/ui/relative-time";

/** A row of stock, and the variation it is of on a product's page. */
type OfVariation<T> = T & { variation?: string };

type StockRow = OfVariation<ItemStockRead>;

/**
 * What is on hand at each location: of one item, or of each of a product's
 * variations, with what of it consignees hold, when a stocktake last counted
 * it there and, for an item with a recipe, what it could make there. With
 * `bins`, each location's bin for the item too, which is set here while Hoard
 * may change; with `moves`, stock of those items is adjusted by hand, and
 * moved between locations once there is some, here.
 */
export function StockTable({
  stock,
  unit,
  bins,
  moves,
}: {
  stock: StockRow[];
  unit?: string;
  bins?: { itemId: number; onChanged: () => void };
  moves?: { items: Movable[]; onChanged: () => void };
}) {
  const { t } = useTranslation("catalog");
  const quantity = useQuantity();
  const { date } = useMovementLabels();
  const binLabel = useBinLabel();
  const { read_only } = useSession();
  const { location } = useSettingsNames();
  // The row whose bin is being set, or null for a location picked in the dialog.
  const [binning, setBinning] = useState<ItemStockRead | null | undefined>(undefined);
  const [moving, setMoving] = useState(false);
  const [adjusting, setAdjusting] = useState(false);
  const adjustsStock = moves !== undefined && !read_only;
  const editsBins = bins !== undefined && !read_only;
  const movesStock = adjustsStock && stock.some((row) => Number(row.quantity) > 0);
  const columns = useMemo((): AppColumnDef<StockRow>[] => {
    const withUnit = (amount: string) => [quantity(amount), unit].filter(Boolean).join(" ");
    return [
      {
        id: "variation",
        header: () => t("products.variation"),
        cell: ({ row }) => row.original.variation,
      },
      {
        id: "location",
        header: () => t("hoard:common.location"),
        cell: ({ row }) => location(row.original.location_id),
      },
      {
        id: "bin",
        header: () => t("items.bin.title"),
        cell: ({ row }) => (
          <span className="inline-flex items-center gap-1">
            {binLabel(row.original.bin)}
            {editsBins && (
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={t("items.bin.edit", { location: location(row.original.location_id) })}
                onClick={() => setBinning(row.original)}
              >
                <Pencil aria-hidden />
              </Button>
            )}
          </span>
        ),
      },
      {
        id: "on_hand",
        header: () => <div className="text-right">{t("hoard:common.onHand")}</div>,
        cell: ({ row }) => (
          <div className="text-right whitespace-nowrap tabular-nums">
            {withUnit(row.original.quantity)}
          </div>
        ),
      },
      {
        id: "consigned",
        header: () => <div className="text-right">{t("items.consigned")}</div>,
        cell: ({ row }) => (
          <div className="text-right whitespace-nowrap tabular-nums">
            {Number(row.original.consigned) > 0 && withUnit(row.original.consigned)}
          </div>
        ),
      },
      {
        id: "could_make",
        header: () => <div className="text-right">{t("items.couldMake")}</div>,
        cell: ({ row }) => (
          <div className="text-right whitespace-nowrap tabular-nums">
            {row.original.could_make !== null && withUnit(row.original.could_make)}
          </div>
        ),
      },
      {
        id: "last_stocktake",
        header: () => t("items.lastStocktake"),
        cell: ({ row }) => row.original.last_stocktake && date(row.original.last_stocktake),
      },
    ];
  }, [t, quantity, unit, date, binLabel, location, editsBins]);
  return (
    <div className="flex flex-col gap-2">
      {stock.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t("items.noStock")}</p>
      ) : (
        <DataTable
          shownFrom={{ bin: "sm", consigned: "md", could_make: "md", last_stocktake: "md" }}
          columns={columns}
          data={stock}
          getRowId={(row) => `${row.variation}-${row.location_id}`}
          columnVisibility={{
            variation: stock.some((row) => row.variation !== undefined),
            bin: bins !== undefined,
            consigned: stock.some((row) => Number(row.consigned) > 0),
            could_make: stock.some((row) => row.could_make !== null),
          }}
        />
      )}
      {(editsBins || adjustsStock) && (
        <div className="flex flex-wrap gap-2">
          {editsBins && (
            <Button variant="outline" size="sm" onClick={() => setBinning(null)}>
              <MapPin aria-hidden />
              {t("items.bin.add")}
            </Button>
          )}
          {adjustsStock && (
            <Button variant="outline" size="sm" onClick={() => setAdjusting(true)}>
              <Diff aria-hidden />
              {t("items.adjust")}
            </Button>
          )}
          {movesStock && (
            <Button variant="outline" size="sm" onClick={() => setMoving(true)}>
              <ArrowRightLeft aria-hidden />
              {t("items.move.title")}
            </Button>
          )}
        </div>
      )}
      {/* Its words load apart from the page's; until they do, the table stays as it is. */}
      {adjustsStock && (
        <Suspense fallback={null}>
          <AdjustmentDialog
            items={moves.items}
            open={adjusting}
            onOpenChange={setAdjusting}
            onSaved={moves.onChanged}
          />
        </Suspense>
      )}
      {moves && (
        <TransferDialog
          items={moves.items}
          unit={unit}
          open={moving}
          onOpenChange={setMoving}
          onMoved={moves.onChanged}
        />
      )}
      {editsBins && (
        <BinDialog
          itemId={bins.itemId}
          location={binning?.location_id ?? null}
          bin={binning?.bin ?? null}
          open={binning !== undefined}
          onOpenChange={(open) => !open && setBinning(undefined)}
          onSaved={bins.onChanged}
        />
      )}
    </div>
  );
}

interface Stamped {
  created_at: string;
  created_by: string | null;
  updated_at: string;
  updated_by: string | null;
}

/** Who added a record and when, and who last changed it and when. */
export function RecordStamps({ record }: { record: Stamped }) {
  const { t } = useTranslation();
  const name = useMemberNames([record.created_by, record.updated_by]);
  return (
    <p className="text-xs text-muted-foreground">
      {t("common.createdBy", { name: name(record.created_by) })}{" "}
      <RelativeTime date={record.created_at} />
      {" · "}
      {t("common.updatedBy", { name: name(record.updated_by) })}{" "}
      <RelativeTime date={record.updated_at} />
    </p>
  );
}
