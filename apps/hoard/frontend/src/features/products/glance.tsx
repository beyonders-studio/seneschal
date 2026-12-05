import { type ReactNode, useMemo } from "react";
import { useTranslation } from "react-i18next";

import type { ProductDetail, SalesGroupRead } from "@/api/generated/hoard.schemas";
import { DataTable } from "@/components/DataTable";
import { useQuantity, useShare } from "@/features/items/format";
import { FACT_ROWS } from "@/features/items/ItemHeader";
import { useMoney } from "@/lib/money";
import { useSeesCosts } from "@/lib/permissions";
import { Badge } from "@/ui/badge";
import { ReadField } from "@/ui/layouts/editing";
import { Section } from "@/ui/layouts/section";
import type { AppColumnDef } from "@/ui/lib/table";
import { cn } from "@/ui/lib/utils";

/** A titled group of figures, in rows as a record's facts are; one left
 *  out (false) takes no place. */
function Figures({ title, figures }: { title: string; figures: (false | [string, ReactNode])[] }) {
  return (
    <Section title={title}>
      <div className={FACT_ROWS}>
        {figures.map(
          (figure) =>
            figure && (
              <ReadField key={figure[0]} label={figure[0]}>
                <span className="tabular-nums">{figure[1]}</span>
              </ReadField>
            )
        )}
      </div>
    </Section>
  );
}

/**
 * A product at a glance, its variations added up: its stock (on hand, what
 * consignees hold, once they hold some, what open orders commit, what is
 * available, what its recipe could make and what is on order) and, to date,
 * what it made, sold and shipped. A bundle holds no stock of its own: what is
 * available of it is what its contents make together.
 */
export function Glance({ product }: { product: ProductDetail }) {
  const { t } = useTranslation("catalog");
  const quantity = useQuantity();
  const { totals, bundle } = product;
  return (
    <div className="flex flex-col gap-4">
      <Figures
        title={t("products.glance.stock")}
        figures={[
          !bundle && [t("hoard:common.onHand"), quantity(product.on_hand)],
          Number(totals.consigned) > 0 && [t("items.consigned"), quantity(totals.consigned)],
          [t("products.glance.committed"), quantity(totals.committed)],
          [t("products.glance.available"), quantity(totals.available)],
          !bundle &&
            totals.potential !== null && [t("items.potential"), quantity(totals.potential)],
          !bundle && [
            t("items.onOrder"),
            <span key="on_order" className="inline-flex items-center gap-2">
              {quantity(totals.on_order)}
              {totals.overdue && (
                <Badge variant="warning">{t("movements:purchases.overdue")}</Badge>
              )}
            </span>,
          ],
        ]}
      />
      <Figures
        title={t("products.glance.toDate")}
        figures={[
          !bundle && [t("items.made"), quantity(totals.made)],
          [t("products.glance.sold"), quantity(totals.sold)],
          [t("products.glance.shipped"), quantity(totals.shipped)],
        ]}
      />
    </div>
  );
}

/**
 * What a product sold, its variations added up, to retail and wholesale
 * customers apart, or in one row while nobody bought wholesale. To a member
 * who sees costs, also what each earned and what what they shipped cost: the
 * revenue, the gross profit left and its share of the revenue, marked when it
 * is a loss. It says when a shipment went out with no cost, and how many
 * orders in another currency it leaves out.
 */
export function Profitability({ product }: { product: ProductDetail }) {
  const { t } = useTranslation("catalog");
  const quantity = useQuantity();
  const money = useMoney();
  const share = useShare();
  const { totals } = product;
  const profit = useSeesCosts() ? totals.profit : null;
  const groups: SalesGroup[] = totals.wholesale
    ? [
        { label: t("products.profit.retail"), group: totals.retail },
        { label: t("products.profit.wholesale"), group: totals.wholesale },
      ]
    : [{ label: t("products.profit.all"), group: totals.retail }];
  const columns = useMemo((): AppColumnDef<SalesGroup>[] => {
    /** A figure of what a group earned, marked while it is a loss. */
    const earning = (group: SalesGroupRead, figure: ReactNode) => {
      const earned = group.profit;
      const loss = earned !== null && Number(earned.profit) < 0;
      return (
        <div
          className={cn("text-right whitespace-nowrap tabular-nums", loss && "text-destructive")}
        >
          {figure}
        </div>
      );
    };
    return [
      {
        id: "group",
        header: () => t("products.profit.group"),
        cell: ({ row }) => row.original.label,
      },
      {
        id: "sold",
        header: () => <div className="text-right">{t("products.glance.sold")}</div>,
        cell: ({ row }) => (
          <div className="text-right whitespace-nowrap tabular-nums">
            {quantity(row.original.group.sold)}
          </div>
        ),
      },
      {
        id: "revenue",
        header: () => <div className="text-right">{t("products.profit.revenue")}</div>,
        cell: ({ row }) => {
          const earned = row.original.group.profit;
          return (
            <div className="text-right whitespace-nowrap tabular-nums">
              {earned && money(earned.revenue)}
            </div>
          );
        },
      },
      {
        id: "profit",
        header: () => <div className="text-right">{t("products.profit.profit")}</div>,
        cell: ({ row }) => {
          const earned = row.original.group.profit;
          return earning(row.original.group, earned && money(earned.profit));
        },
      },
      {
        id: "share",
        header: () => <div className="text-right">{t("products.profit.share")}</div>,
        cell: ({ row }) => {
          const earned = row.original.group.profit;
          return earning(
            row.original.group,
            earned?.share == null ? (
              <span className="text-muted-foreground">{t("products.pricing.unknown")}</span>
            ) : (
              share(earned.share)
            )
          );
        },
      },
    ];
  }, [t, quantity, money, share]);
  return (
    <div className="flex flex-col gap-3">
      {profit && <p className="text-sm text-muted-foreground">{t("products.profit.hint")}</p>}
      <DataTable
        shownFrom={{ revenue: "sm", share: "sm" }}
        columns={columns}
        data={groups}
        getRowId={(row) => row.label}
        columnVisibility={{ revenue: !!profit, profit: !!profit, share: !!profit }}
      />
      {profit && profit.uncosted > 0 && (
        // The kit's badge is a block, which a paragraph can't hold.
        <div className="inline-flex items-center gap-2 text-sm">
          <Badge variant="warning">{t("products.profit.uncostedMark")}</Badge>
          {t("products.profit.uncosted", { count: profit.uncosted })}
        </div>
      )}
      {profit && profit.left_out > 0 && (
        <p className="text-sm text-muted-foreground">
          {t("products.profit.leftOut", { count: profit.left_out })}
        </p>
      )}
    </div>
  );
}

/** What one group of customers bought, under its name. */
type SalesGroup = { label: string; group: SalesGroupRead };
