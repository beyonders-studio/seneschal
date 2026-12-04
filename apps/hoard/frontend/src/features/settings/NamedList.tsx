import { type QueryKey, useMutation, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import {
  createContext,
  type FormEvent,
  type ReactNode,
  useContext,
  useMemo,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import { toast } from "@/components/Toaster";
import { errorMessage } from "@/lib/errors";
import { useIsAdmin } from "@/lib/permissions";
import { useSession } from "@/session";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { DataTable } from "@/ui/data-table";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import type { AppColumn, AppColumnDef, AppRow } from "@/ui/lib/table";
import { RowActionsMenu } from "@/ui/row-actions-menu";

interface Named {
  id: number;
  name: string | null;
}

/** A column a list shows of each item beside its name. */
export interface NamedColumn<T> {
  id: string;
  header: string;
  cell: (item: T) => ReactNode;
}

/** How a list draws each item's cells, which its cells read here: drawn by
 *  the same components on every render, a control in a cell keeps its focus
 *  when the list is read again. */
interface Drawn<T> {
  nameOf: (item: T) => string;
  columns: NamedColumn<T>[];
  actions: (item: T) => ReactNode;
}

const DrawnContext = createContext<Drawn<Named> | null>(null);

function NameCell<T extends Named>({ row }: { row: AppRow<T> }) {
  return useContext(DrawnContext)?.nameOf(row.original);
}

function ColumnCell<T extends Named>({ row, column }: { row: AppRow<T>; column: AppColumn<T> }) {
  const drawn = useContext(DrawnContext);
  return drawn?.columns.find((each) => each.id === column.id)?.cell(row.original);
}

function ActionsCell<T extends Named>({ row }: { row: AppRow<T> }) {
  return useContext(DrawnContext)?.actions(row.original);
}

/** Whether the reader may change Hoard's settings: an admin, while Hoard may change. */
export function useChangesSettings(): boolean {
  const admin = useIsAdmin();
  const { read_only } = useSession();
  return admin && !read_only;
}

/**
 * A list of named settings, such as units, that an admin adds to, renames
 * and removes; everyone else reads it. Its words are `settings.<words>.*` in
 * the catalog namespace: `add`, `empty` and `name`, which heads the column
 * of names.
 */
export function NamedList<T extends Named>({
  words,
  items,
  queryKey,
  nameOf = (item) => item.name ?? "",
  add,
  rename,
  remove,
  removable = () => true,
  fixed = () => false,
  columns = [],
}: {
  words: string;
  items: T[] | undefined;
  /** The list's query, which every change refreshes. */
  queryKey: QueryKey;
  nameOf?: (item: T) => string;
  add: (name: string) => Promise<unknown>;
  rename: (item: T, name: string) => Promise<unknown>;
  remove: (item: T) => Promise<unknown>;
  removable?: (item: T) => boolean;
  /** Whether an item is neither renamed nor removed. */
  fixed?: (item: T) => boolean;
  /** What else a row shows of its item, beside its name. */
  columns?: NamedColumn<T>[];
}) {
  const { t } = useTranslation("catalog");
  const changes = useChangesSettings();
  const queryClient = useQueryClient();
  const [naming, setNaming] = useState<T | "new" | null>(null);
  const [removing, setRemoving] = useState<T | null>(null);
  const change = useMutation({
    mutationFn: (work: () => Promise<unknown>) => work(),
    onSuccess: () => queryClient.invalidateQueries({ queryKey }),
  });

  const removeChosen = () => {
    if (!removing) return;
    change.mutate(() => remove(removing), {
      onError: (error) => toast.error(errorMessage(error, t, "settings.removeFailed")),
    });
  };

  const columnKey = columns.map((column) => `${column.id}:${column.header}`).join("|");
  // biome-ignore lint/correctness/useExhaustiveDependencies: the columns are drawn again only when their headers change
  const table = useMemo<AppColumnDef<T>[]>(
    () => [
      { id: "name", header: () => t(`settings.${words}.name`), cell: NameCell },
      ...columns.map(
        (column): AppColumnDef<T> => ({
          id: column.id,
          header: () => column.header,
          cell: ColumnCell,
        })
      ),
      { id: "actions", header: () => null, cell: ActionsCell },
    ],
    [t, words, columnKey]
  );
  const drawn: Drawn<T> = {
    nameOf,
    columns,
    actions: (item) => (
      <RowActionsMenu subject={nameOf(item)}>
        {changes && !fixed(item) && (
          <DropdownMenuItem onSelect={() => setNaming(item)}>
            {t("settings.rename")}
          </DropdownMenuItem>
        )}
        {changes && !fixed(item) && removable(item) && (
          <DropdownMenuItem className="text-destructive" onSelect={() => setRemoving(item)}>
            {t("hoard:common.delete")}
          </DropdownMenuItem>
        )}
      </RowActionsMenu>
    ),
  };

  return (
    <div className="flex flex-col gap-2">
      {items?.length === 0 && (
        <p className="text-sm text-muted-foreground">{t(`settings.${words}.empty`)}</p>
      )}
      {!!items?.length && (
        <DrawnContext value={drawn as unknown as Drawn<Named>}>
          <DataTable columns={table} data={items} getRowId={(item) => String(item.id)} />
        </DrawnContext>
      )}
      {changes && (
        <div>
          <Button variant="outline" size="sm" onClick={() => setNaming("new")}>
            <Plus aria-hidden />
            {t(`settings.${words}.add`)}
          </Button>
        </div>
      )}
      <Dialog open={naming !== null} onOpenChange={(open) => !open && setNaming(null)}>
        <DialogContent>
          {naming !== null && (
            <NameForm
              title={naming === "new" ? t(`settings.${words}.add`) : t("settings.rename")}
              label={t(`settings.${words}.name`)}
              initial={naming === "new" ? "" : nameOf(naming)}
              pending={change.isPending}
              save={(name, done) =>
                change.mutate(() => (naming === "new" ? add(name) : rename(naming, name)), {
                  onSuccess: () => setNaming(null),
                  onError: (error) => done(errorMessage(error, t, "settings.saveFailed")),
                })
              }
            />
          )}
        </DialogContent>
      </Dialog>
      <ConfirmDialog
        open={removing !== null}
        onOpenChange={(open) => !open && setRemoving(null)}
        title={t("settings.removeTitle", { name: removing ? nameOf(removing) : "" })}
        confirmLabel={t("hoard:common.delete")}
        destructive
        onConfirm={removeChosen}
      />
    </div>
  );
}

/** The one field a named setting has, in its dialog. */
export function NameForm({
  title,
  label,
  initial,
  pending,
  save,
}: {
  title: string;
  label: string;
  initial: string;
  pending: boolean;
  /** Saves `name`; `done` takes why it could not be. */
  save: (name: string, done: (error: string) => void) => void;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState(initial);
  const [error, setError] = useState<string>();
  const submit = (event: FormEvent) => {
    event.preventDefault();
    save(name.trim(), setError);
  };
  return (
    <form onSubmit={submit} className="contents">
      <DialogHeader>
        <DialogTitle>{title}</DialogTitle>
      </DialogHeader>
      <DialogBody>
        <Field label={label} error={error}>
          <Input value={name} onChange={(event) => setName(event.target.value)} required />
        </Field>
      </DialogBody>
      <DialogFooter
        submitLabel={t("common.save")}
        pending={pending}
        pendingLabel={t("common.saving")}
        disabled={!name.trim()}
      />
    </form>
  );
}
