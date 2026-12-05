import { keepPreviousData, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Store } from "lucide-react";
import { type ReactNode, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { ListingRead } from "@/api/generated/hoard.schemas";
import {
  getListListingsQueryKey,
  useLinkListing,
  useListListings,
} from "@/api/generated/listings/listings";
import { getListStoresQueryKey } from "@/api/generated/stores/stores";
import { DataTable } from "@/components/DataTable";
import { toast } from "@/components/Toaster";
import { ItemField } from "@/features/adjustments/fields";
import { type PagedTable, pagedTable, usePaging } from "@/features/items/ItemList";
import { errorMessage } from "@/lib/errors";
import { useSession } from "@/session";
import { Button } from "@/ui/button";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import type { AppColumnDef } from "@/ui/lib/table";
import { useDebouncedValue } from "@/ui/lib/useDebouncedValue";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { StatusMessage } from "@/ui/status-message";

/** Which listings the page shows: every one, or only those linked or not. */
const SHOWN = { all: undefined, unlinked: false, linkedOnly: true } as const;
type Shown = keyof typeof SHOWN;
const isShown = (value: string): value is Shown => value in SHOWN;

/** The stores' listings, each with the item it sells, under Orders. */
export function ListingsPage() {
  const { t } = useTranslation("stores");
  const paging = usePaging();
  const [search, setSearch] = useState("");
  const [shown, setShown] = useState<Shown>("all");
  const [linking, setLinking] = useState<ListingRead | null>(null);
  const q = useDebouncedValue(search.trim());
  const listings = useListListings(
    { q: q || undefined, linked: SHOWN[shown], ...paging.params },
    { query: { placeholderData: keepPreviousData } }
  );
  const filtered = q !== "" || shown !== "all";

  let body: ReactNode;
  if (listings.isError) body = <StatusMessage onRetry={() => void listings.refetch()} />;
  else if (!listings.data)
    body = <p className="text-muted-foreground">{t("hoard:common.loading")}</p>;
  else if (listings.data.total === 0 && !filtered && !listings.isPlaceholderData)
    body = (
      <StatusMessage
        icon={<Store />}
        title={t("listings.emptyTitle")}
        description={t("listings.emptyBody")}
      />
    );
  else
    body = (
      <ListingsTable
        listings={listings.data.items}
        onLink={setLinking}
        paged={pagedTable({
          paging,
          total: listings.data.total,
          search: {
            value: search,
            onChange: (value) => {
              setSearch(value);
              paging.setPage(1);
            },
            placeholder: t("listings.search"),
          },
        })}
      />
    );

  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-end gap-2">
        <Select
          value={shown}
          onValueChange={(value) => {
            if (isShown(value)) setShown(value);
            paging.setPage(1);
          }}
        >
          <SelectTrigger aria-label={t("listings.show")} className="w-48">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {(Object.keys(SHOWN) as Shown[]).map((each) => (
              <SelectItem key={each} value={each}>
                {t(`listings.${each}`)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      {body}
      <Dialog open={linking !== null} onOpenChange={(open) => !open && setLinking(null)}>
        <DialogContent>
          {linking && <LinkForm listing={linking} onDone={() => setLinking(null)} />}
        </DialogContent>
      </Dialog>
    </section>
  );
}

/** The stores' listings, each with the item it sells and how it was linked,
 *  and linking one by hand. With `paged`, a list the server pages and
 *  searches. */
function ListingsTable({
  listings,
  onLink,
  paged,
}: {
  listings: ListingRead[];
  onLink: (listing: ListingRead) => void;
  paged?: PagedTable;
}) {
  const { t } = useTranslation("stores");
  const { read_only } = useSession();
  const columns = useMemo<AppColumnDef<ListingRead>[]>(
    () => [
      {
        id: "title",
        header: () => t("listings.title"),
        cell: ({ row }) => (
          <span className="font-medium">{row.original.title ?? row.original.product_id}</span>
        ),
      },
      { id: "sku", header: () => t("hoard:common.sku"), cell: ({ row }) => row.original.sku },
      {
        id: "store",
        header: () => t("listings.store"),
        cell: ({ row }) => t(`channels.${row.original.channel}`),
      },
      {
        id: "sells",
        header: () => t("listings.sells"),
        cell: ({ row }) => <ItemName listing={row.original} />,
      },
      {
        id: "matched_by",
        header: () => t("listings.matchedBy"),
        cell: ({ row }) =>
          row.original.matched_by ? t(`listings.matched.${row.original.matched_by}`) : null,
      },
      {
        id: "link",
        header: () => <span className="sr-only">{t("listings.link")}</span>,
        cell: ({ row }) => (
          <div className="text-right">
            <Button
              variant="outline"
              size="sm"
              disabled={read_only}
              aria-label={t("listings.linkTitle", {
                title: row.original.title ?? row.original.product_id,
              })}
              onClick={() => onLink(row.original)}
            >
              {t("listings.link")}
            </Button>
          </div>
        ),
      },
    ],
    [t, read_only, onLink]
  );
  return (
    <DataTable
      shownFrom={{ sku: "sm", store: "sm", matched_by: "md" }}
      columns={columns}
      data={listings}
      getRowId={(listing) => String(listing.id)}
      {...paged}
    />
  );
}

/** The item a listing sells, opening its page. */
function ItemName({ listing }: { listing: ListingRead }) {
  const { t } = useTranslation("stores");
  const style = "underline-offset-4 hover:underline";
  if (listing.item_id === null || !listing.item_name)
    return <span className="text-muted-foreground">{t("listings.sellsNothing")}</span>;
  if (listing.item_product_id !== null)
    return (
      <Link
        to="/stock/products/$productId"
        params={{ productId: String(listing.item_product_id) }}
        className={style}
      >
        {listing.item_name}
      </Link>
    );
  return (
    <Link
      to="/stock/materials/$materialId"
      params={{ materialId: String(listing.item_id) }}
      className={style}
    >
      {listing.item_name}
    </Link>
  );
}

/** Choosing the item a listing sells, or that it sells nothing. */
function LinkForm({ listing, onDone }: { listing: ListingRead; onDone: () => void }) {
  const { t } = useTranslation("stores");
  const queryClient = useQueryClient();
  const [item, setItem] = useState<number | null>(listing.item_id);
  const link = useLinkListing({
    mutation: {
      onSuccess: async () => {
        await queryClient.invalidateQueries({ queryKey: getListListingsQueryKey() });
        await queryClient.invalidateQueries({ queryKey: getListStoresQueryKey() });
        toast.success(t("listings.saved"));
        onDone();
      },
      onError: (error) => toast.error(errorMessage(error, t, "listings.saveFailed")),
    },
  });
  // Not a form: the item field's own buttons would submit one.
  return (
    <>
      <DialogHeader>
        <DialogTitle>
          {t("listings.linkTitle", { title: listing.title ?? listing.product_id })}
        </DialogTitle>
      </DialogHeader>
      <DialogBody className="space-y-4">
        <ItemField
          label={t("listings.item")}
          value={item}
          chosen={listing.item_name}
          kinds={["variation", "material"]}
          clearLabel={t("listings.clear")}
          onChange={setItem}
        />
      </DialogBody>
      <DialogFooter>
        <Button
          pending={link.isPending}
          onClick={() => link.mutate({ listingId: listing.id, data: { item_id: item } })}
        >
          {t("hoard:common.save")}
        </Button>
      </DialogFooter>
    </>
  );
}
