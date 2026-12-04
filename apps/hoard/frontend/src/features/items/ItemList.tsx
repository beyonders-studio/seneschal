import { Plus } from "lucide-react";
import { type ComponentProps, type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { type CategoryKind, ItemStatus } from "@/api/generated/hoard.schemas";
import { IdSelect } from "@/features/items/IdSelect";
import { useSettingsNames } from "@/features/settings/names";
import { useSession } from "@/session";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import type { DataTable } from "@/ui/data-table";
import { Field } from "@/ui/field";
import { host } from "@/ui/host";
import { Label } from "@/ui/label";
import { useDebouncedValue } from "@/ui/lib/useDebouncedValue";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { StatusMessage } from "@/ui/status-message";
import { Switch } from "@/ui/switch";

/** How many rows a list the server pages shows at first, as the kit's
 *  tables do; the person may choose another of the kit's sizes. */
export const PAGE_SIZE = 20;

/** The most rows a page may hold: the kit's largest size. */
const MOST_ROWS = 100;

/** The page size kept as `kept`, or `first` when none is kept or what is
 *  kept isn't a size. */
const keptSize = (kept: string, first: number): number => {
  const size = Number(host.storage.getItem(kept));
  return Number.isInteger(size) && size >= 1 && size <= MOST_ROWS ? size : first;
};

/** Which page of a list the server pages is shown, counted from 1, and how
 *  many rows a page holds: the size last chosen for lists of this kind
 *  (`kind`), kept as a preference between visits, else `first`. */
export function usePaging(kind = "list", first = PAGE_SIZE) {
  const kept = `hoard.pageSize.${kind}`;
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(() => keptSize(kept, first));
  return {
    page,
    setPage,
    size,
    /** Another size starts again from the first page. */
    setSize: (value: number) => {
      setSize(value);
      setPage(1);
      try {
        host.storage.setItem(kept, String(value));
      } catch {
        // A browser that refuses storage keeps the size for this list alone.
      }
    },
    params: { offset: (page - 1) * size, limit: size },
  };
}

export type Paging = ReturnType<typeof usePaging>;

/** What the kit's table takes to show a list the server pages, and searches
 *  where it can. */
export type PagedTable = Pick<
  ComponentProps<typeof DataTable>,
  | "enableFilterInput"
  | "filterInputPlaceholder"
  | "filterValue"
  | "onFilterValueChange"
  | "enablePagination"
  | "manualPagination"
  | "pageCount"
  | "rowCount"
  | "pageIndex"
  | "onPaginationChange"
  | "initialState"
>;

/**
 * The kit's table as the page `paging` holds of a list of `total` rows the
 * server pages, with the kit's pager and its choice of page size.
 * With `search`, its search box sits in the table's frame and hands what is
 * typed to the caller to ask the server: the table's own filter would narrow
 * only the page in hand.
 */
export const pagedTable = ({
  paging,
  total,
  search,
}: {
  paging: Paging;
  total: number;
  search?: { value: string; onChange: (value: string) => void; placeholder: string };
}): PagedTable => ({
  ...(search && {
    enableFilterInput: true,
    filterInputPlaceholder: search.placeholder,
    filterValue: search.value,
    onFilterValueChange: search.onChange,
  }),
  enablePagination: true,
  manualPagination: true,
  pageCount: Math.max(1, Math.ceil(total / paging.size)),
  rowCount: total,
  pageIndex: paging.page - 1,
  onPaginationChange: (next) =>
    next.pageSize === paging.size
      ? paging.setPage(next.pageIndex + 1)
      : paging.setSize(next.pageSize),
  initialState: { pagination: { pageIndex: paging.page - 1, pageSize: paging.size } },
});

/** What a list of items is searched for, of which type, and which page of
 *  it is shown. */
export function useItemSearch() {
  const [search, setSearch] = useState("");
  const [typeId, setTypeId] = useState<number | null>(null);
  const paging = usePaging();
  const q = useDebouncedValue(search.trim());
  return {
    search,
    /** Searching starts again from the first page. */
    setSearch: (value: string) => {
      setSearch(value);
      paging.setPage(1);
    },
    typeId,
    /** So does choosing a type. */
    setTypeId: (value: number | null) => {
      setTypeId(value);
      paging.setPage(1);
    },
    paging,
    params: { q: q || undefined, type_id: typeId ?? undefined, ...paging.params },
  };
}

/** Whether a list shows its archived items too, and turning that on and off. */
export interface ShowArchived {
  shown: boolean;
  onShownChange: (shown: boolean) => void;
}

/** A page of a list as the server answered it: still the last page while
 *  the next loads (`isPlaceholderData`), so the table and its search box stay. */
export interface ListAnswer {
  data?: { total: number };
  isError: boolean;
  isPlaceholderData: boolean;
  refetch: () => unknown;
}

/**
 * A list of items: a filter by type (for a kind of record with types,
 * `typed`), a switch to show archived items too (when it has `archived`),
 * what else can be done with it (`more`) and its button to add one while
 * Hoard may change (when it has `onAdd`), in a row above the table, which
 * `children` draws with the search box (saying `searchLabel`) and pager the
 * table is given. Until there is anything to list, `empty` shows in its place.
 */
export function ItemList({
  search,
  list,
  searchLabel,
  addLabel,
  onAdd,
  empty,
  more,
  archived,
  typed,
  children,
}: {
  search: ReturnType<typeof useItemSearch>;
  list: ListAnswer;
  searchLabel: string;
  addLabel?: string;
  onAdd?: () => void;
  empty: { icon: ReactNode; title: string; description: string };
  /** What else can be done with the list, before adding to it. */
  more?: ReactNode;
  archived?: ShowArchived;
  typed?: CategoryKind;
  children: (table: PagedTable) => ReactNode;
}) {
  const { t } = useTranslation();
  const { read_only } = useSession();
  const types = useSettingsNames().typesOf(typed ?? "material");
  const add = !read_only && onAdd && (
    <Button onClick={onAdd}>
      <Plus aria-hidden />
      {addLabel}
    </Button>
  );
  const showArchived = archived && (
    <div className="flex items-center gap-2">
      <Switch
        id="show-archived"
        checked={archived.shown}
        onCheckedChange={(shown) => {
          archived.onShownChange(shown);
          search.paging.setPage(1);
        }}
      />
      <Label htmlFor="show-archived">{t("catalog:items.showArchived")}</Label>
    </div>
  );
  if (list.isError) return <StatusMessage onRetry={() => void list.refetch()} />;
  if (
    list.data?.total === 0 &&
    !list.isPlaceholderData &&
    !search.params.q &&
    search.typeId === null &&
    !archived?.shown
  )
    return (
      <StatusMessage
        {...empty}
        action={
          (add || showArchived) && (
            <div className="flex flex-wrap items-center justify-center gap-4">
              {add}
              {showArchived}
            </div>
          )
        }
      />
    );
  return (
    <div className="flex flex-col gap-3">
      {(typed || showArchived || more || add) && (
        <div className="flex flex-wrap items-center justify-end gap-2">
          {typed && (
            <div className="w-48">
              <IdSelect
                aria-label={t("catalog:items.type")}
                value={search.typeId}
                options={types}
                onChange={search.setTypeId}
                none={t("catalog:items.allTypes")}
              />
            </div>
          )}
          {showArchived}
          {more}
          {add}
        </div>
      )}
      {list.data ? (
        children(
          pagedTable({
            paging: search.paging,
            total: list.data.total,
            search: { value: search.search, onChange: search.setSearch, placeholder: searchLabel },
          })
        )
      ) : (
        <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
      )}
    </div>
  );
}

/** Marks stock at or below its low-stock limit. */
export function LowStockBadge() {
  const { t } = useTranslation("catalog");
  return <Badge variant="warning">{t("items.low")}</Badge>;
}

/** Marks an archived product, material or base; an active one carries no mark. */
export function StatusBadge({ status }: { status: ItemStatus }) {
  const { t } = useTranslation("catalog");
  if (status === "active") return null;
  return <Badge variant="outline">{t(`items.statuses.${status}`)}</Badge>;
}

/** Whether a product, material or base is active or archived. */
export function StatusField({
  value,
  onChange,
}: {
  value: ItemStatus;
  onChange: (status: ItemStatus) => void;
}) {
  const { t } = useTranslation("catalog");
  return (
    <Field label={t("items.status")}>
      <Select value={value} onValueChange={(next) => onChange(next as ItemStatus)}>
        <SelectTrigger>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {Object.values(ItemStatus).map((status) => (
            <SelectItem key={status} value={status}>
              {t(`items.statuses.${status}`)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </Field>
  );
}
