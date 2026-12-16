import { useQueryClient } from "@tanstack/react-query";
import { LayoutTemplate } from "lucide-react";
import { type ComponentType, type ReactNode, useContext, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  CategoryKind,
  HoardDetailLayoutDefinitionOutput,
  HoardDetailLayoutRead,
  HoardLayoutSet,
  HoardListLayoutRead,
  HoardPropertyRead,
  HoardPropertySummary,
  HoardPropertyValueInput,
  RecordKind,
} from "@/api/generated/hoard.schemas";
import {
  getReadLayoutsQueryKey,
  resetLayout,
  saveLayout,
  useReadLayouts,
} from "@/api/generated/layouts/layouts";
import { listMemberNames, searchMemberNames } from "@/api/generated/members/members";
import {
  addPropertyOption,
  createProperty,
  getListPropertiesQueryKey,
  setPropertyValues,
  useListProperties,
} from "@/api/generated/properties/properties";
import { useListSettingsTypes } from "@/api/generated/settings/settings";
import { DataTable, type ShownFrom } from "@/components/DataTable";
import { toast } from "@/components/Toaster";
import { useInitiativeFiles } from "@/features/documents/files";
import { FACT_ROWS } from "@/features/items/ItemHeader";
import type { PagedTable } from "@/features/items/ItemList";
import { useSettingsNames } from "@/features/settings/names";
import { errorMessage } from "@/lib/errors";
import { useIsAdmin, useSeesCosts } from "@/lib/permissions";
import { useSession } from "@/session";
import { Button } from "@/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/ui/dialog";
import { fieldColumn } from "@/ui/layouts/columns";
import { type DetailKind, DetailLayoutView, type ItemHome } from "@/ui/layouts/DetailLayoutView";
import {
  type DetailLayoutSpec,
  detailLayoutSpec,
  LAYOUT_REGIONS,
  missingRequired,
  propertyFilled,
  type Region,
  requiredKeys,
  type StoredRegions,
} from "@/ui/layouts/detailLayout";
import { columnsOf, namedFields } from "@/ui/layouts/draft";
import {
  type FieldSaveState,
  ItemDraftContext,
  type ItemEdit,
  ReadField,
} from "@/ui/layouts/editing";
import { FillRequiredDialog } from "@/ui/layouts/FillRequiredDialog";
import type { ItemSaves, PropertyEnv } from "@/ui/layouts/fieldEditors";
import {
  type FieldDef,
  fieldRenderer,
  isEmptyValue,
  type LayoutEnv,
  propertyFields,
  withDisplays,
} from "@/ui/layouts/fields";
import { type EditableDetail, type EditableLists, LayoutEditor } from "@/ui/layouts/LayoutEditor";
import type { LayoutSet, SaveLayouts } from "@/ui/layouts/layoutSet";
import { Section } from "@/ui/layouts/section";
import { type LayoutContext, type LayoutNode, type Parts, renderNode } from "@/ui/layouts/tree";
import type { AppColumnDef } from "@/ui/lib/table";
import { cn } from "@/ui/lib/utils";
import type { Member, MemberId } from "@/ui/member-picker";
import { listedValue, type PropertyDefinition } from "@/ui/properties/propertyHelpers";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/ui/tabs";

/** Where the words of Hoard's fields are. */
const NAMESPACES = ["fields", "catalog", "hoard", "layouts", "recipes", "declarations"] as const;

/** A record that holds properties: a material, a base, a product, a lot or
 *  a run; the first three of a type, whose page is laid out on its own. */
export type HoardRecord = {
  id: number;
  properties: HoardPropertySummary[];
  updated_at?: string;
  type_id?: number;
};

/** One kind of record, as its table lists it (`R`) and its page shows it (`I`). */
export interface HoardKind<R extends HoardRecord, I extends R = R> {
  kind: RecordKind;
  /** Its own fields a table can show as columns, which its page shows too. */
  fields: FieldDef<R>[];
  /** Its own fields only its page shows. */
  pageFields: FieldDef<I>[];
  /** The columns a table shows as shipped. */
  columns: string[];
  /** Its fields of what goods cost and sell for, which only a member who
   *  sees costs is shown. */
  costs?: ReadonlySet<string>;
  /** Its page as shipped: for a kind of record laid out per type, its
   *  default type's, which knows every part the kind's pages can place. */
  spec: DetailLayoutSpec;
  /** For a kind laid out per type, the page each shape draws until a type's
   *  layout is changed, by shape. */
  shapes?: Readonly<Record<string, DetailLayoutSpec>>;
  /** Its own parts on its page, beside its fields. */
  parts?: Parts<I>;
  /** The page a record's name opens. */
  href: (item: R) => string;
}

type Regions = Record<Region, LayoutNode[]>;

/** `regions` without the fields `hidden` names, wherever they are placed,
 *  and without a group that held nothing else. */
export const without = (regions: Regions, hidden: readonly string[]): Regions => {
  const kept = (nodes: LayoutNode[]): LayoutNode[] =>
    nodes.flatMap((node) => {
      if (node.type === "field" && hidden.includes(String(node.props?.field))) return [];
      if (!node.children?.length) return [node];
      const children = kept(node.children);
      return children.length ? [{ ...node, children }] : [];
    });
  return { header: kept(regions.header), main: kept(regions.main), side: kept(regions.side) };
};

/** A kind's pages: each shape's as it ships, every one knowing what `knows`
 *  places, so the layout editor offers every part and field the kind has. */
export const shapeSpecs = (
  kind: RecordKind,
  knows: Regions,
  shapes: Readonly<Record<string, Regions>>
): Record<string, DetailLayoutSpec> =>
  Object.fromEntries(
    Object.entries(shapes).map(([shape, shipped]) => [
      shape,
      detailLayoutSpec({ kind, shipped, fieldParts: ["field", "properties"], knows }),
    ])
  );

const TypeName = ({ item }: { item: { type_id: number } }) => useSettingsNames().type(item.type_id);

/** A record's type, as its table lists it and its page shows it. */
export const typeField = <R extends { type_id: number }>(): FieldDef<R> =>
  builtin("type", "catalog:items.type", (record) => record.type_id, TypeName);

/** The page a record of a kind laid out per type is drawn as until its
 *  type's layout is changed: its type's shape's, or the kind's own. */
function useShapeOf<R extends HoardRecord, I extends R>(
  of: HoardKind<R, I>
): (typeId: number | undefined) => DetailLayoutSpec {
  const types = useListSettingsTypes().data?.items;
  const { shapes, spec } = of;
  return useMemo(() => {
    const shapeOf = new Map(types?.map((type) => [type.id, type.shape]));
    return (typeId) => shapes?.[shapeOf.get(typeId ?? 0) ?? ""] ?? spec;
  }, [types, shapes, spec]);
}

/** Every field of a kind's page. */
const pageFields = <R extends HoardRecord, I extends R>(of: HoardKind<R, I>): FieldDef<I>[] => [
  ...of.fields,
  ...of.pageFields,
];

/** A field of a record's own, drawn by `Show`. */
export const builtin = <I,>(
  id: string,
  label: string,
  value: (item: I) => unknown,
  Show: ComponentType<{ item: I }>
): FieldDef<I> => ({
  id,
  label,
  source: "builtin",
  hideable: true,
  requireable: false,
  value,
  render: ({ item }) => <Show item={item} />,
});

/** What a field shown inside another opens: nothing of its own. */
const NO_HREF = () => "";

/** `parts`, fields of a record's own, as the kit's tabs, one shown at a time
 *  and each drawn only once it is opened. */
export function FieldTabs<I>({ parts, item }: { parts: readonly FieldDef<I>[]; item: I }) {
  const env = useLayoutEnv<I>(NO_HREF);
  return (
    <Tabs defaultValue={parts[0]?.id}>
      <TabsList>
        {parts.map((part) => (
          <TabsTrigger key={part.id} value={part.id}>
            {env.t(part.label)}
          </TabsTrigger>
        ))}
      </TabsList>
      {parts.map((part) => {
        const Draw = fieldRenderer(part);
        return (
          <TabsContent key={part.id} value={part.id} className="mt-3">
            <Draw value={part.value(item)} item={item} field={part} variant="detail" env={env} />
          </TabsContent>
        );
      })}
    </Tabs>
  );
}

/** A field of a record's page that shows `parts`, each a field of its own
 *  too, as tabs: what is long and read a kind at a time, as its history. */
export const tabbed = <I,>(id: string, label: string, parts: readonly FieldDef<I>[]): FieldDef<I> =>
  builtin(
    id,
    label,
    () => true,
    ({ item }) => <FieldTabs parts={parts} item={item} />
  );

/** A kind's fields by id: its own, its properties, then any `added`. */
const fieldMap = <I extends HoardRecord>(
  own: FieldDef<I>[],
  definitions: PropertyDefinition[],
  added: FieldDef[] = []
): Map<string, FieldDef<I>> =>
  new Map(
    [
      ...own,
      ...propertyFields<I>(definitions, (item, definition) =>
        listedValue(item.properties, definition)
      ),
      ...added,
    ].map((field) => [field.id, field])
  );

const initials = (name: string) =>
  name
    .split(/\s+/)
    .slice(0, 2)
    .map((word) => word.charAt(0).toUpperCase())
    .join("") || "?";

/** What Hoard's property editors read and change: a kind's properties, made
 *  by an admin, the members a person-valued property may name, and the
 *  Initiative files a file-valued one may hold. */
export function usePropertyEnv(kind: RecordKind): PropertyEnv<HoardPropertyRead> {
  const { t } = useTranslation(["fields", "connection"]);
  const admin = useIsAdmin();
  const queryClient = useQueryClient();
  const definitions = useListProperties({ kind }, { query: { select: (read) => read.items } });
  const files = useInitiativeFiles();
  return useMemo(() => {
    const refresh = () =>
      queryClient.invalidateQueries({ queryKey: getListPropertiesQueryKey({ kind }) });
    const told = (error: unknown): never => {
      toast.error(errorMessage(error, t, "saveFailed"));
      throw error;
    };
    return {
      definitions,
      createProperty: async ({ name, type, options, currency, counter }) => {
        if (!admin) {
          toast.error(t("adminOnly"));
          throw new Error("ADMIN_ONLY");
        }
        // The kit's types a plug-in's own fields take; none of them is offered.
        if (type === "link" || type === "badge" || type === "json") throw new Error(type);
        const made = await createProperty({ kind, name, type, options, currency, counter }).catch(
          told
        );
        await refresh();
        return made;
      },
      appendOption: async (definition, label) => {
        const option = await addPropertyOption(definition.id, { label }).catch(told);
        await refresh();
        return option;
      },
      // Hoard knows members by the references its records keep, and finds
      // them among the community's by their handle.
      searchMembers: async (_scope, query): Promise<Member<MemberId>[]> => {
        const { items: named } =
          "search" in query
            ? await searchMemberNames({ search: query.search })
            : query.ids.length
              ? await listMemberNames({ member_ref: query.ids.map(String) })
              : { items: [] };
        return named.map(({ member_ref, name }) => {
          const shown = name ?? t("connection:members.former");
          return { id: member_ref, name: shown, initials: initials(shown) };
        });
      },
      files,
    };
  }, [kind, admin, definitions, files, queryClient, t]);
}

/** What a kind's fields are drawn with. */
function useLayoutEnv<I>(
  href: (item: I) => string,
  properties?: PropertyEnv<HoardPropertyRead>
): LayoutEnv<I> {
  const { t } = useTranslation(NAMESPACES);
  return useMemo(
    () => ({
      t: (key: string, options?: Record<string, unknown>) => t(key, options),
      communityPath: (path: string) => path,
      itemHref: href,
      properties,
    }),
    [t, href, properties]
  );
}

/** The kind's layouts as stored: its table's, and its page's, for a kind
 *  laid out per type a type's, as the kit draws a stored page. */
function useStoredLayouts(kind: RecordKind) {
  const { data } = useReadLayouts(kind);
  const table = data?.layouts.find((each): each is HoardListLayoutRead => each.kind === "table");
  const page = (typeId?: number): StoredRegions | null => {
    const stored = data?.layouts.find(
      (each): each is HoardDetailLayoutRead =>
        each.kind !== "table" && (each.type_id ?? undefined) === typeId
    );
    return stored?.updated_at ? regionsOf(stored.definition) : null;
  };
  return { set: data, table, page };
}

/** A kind's layouts as the kit's editor reads them: a type's page names its
 *  type as a task type's does. */
const kitSet = (set: HoardLayoutSet): LayoutSet => ({
  layouts: set.layouts.map((layout) =>
    "type_id" in layout ? { ...layout, task_type_id: layout.type_id } : layout
  ),
});

/** A stored part, as a tree's node. */
const nodeOf = (
  part: NonNullable<HoardDetailLayoutDefinitionOutput["main"]>[number]
): LayoutNode => ({
  type: part.type,
  ...("props" in part && part.props ? { props: { ...part.props } } : {}),
  ...("children" in part && part.children ? { children: part.children.map(nodeOf) } : {}),
});

const regionsOf = (definition: HoardDetailLayoutDefinitionOutput): StoredRegions => ({
  header: definition.header?.map(nodeOf) ?? null,
  main: definition.main?.map(nodeOf) ?? null,
  side: definition.side?.map(nodeOf) ?? null,
});

/** The editor's tree as the regions a page draws. */
const treeRegions = (tree: LayoutNode): StoredRegions => ({
  header: tree.children?.[0]?.children ?? [],
  main: tree.children?.[1]?.children ?? [],
  side: tree.children?.[2]?.children ?? [],
});

/** The kit's table of a kind's records: each record, its `columns` in
 *  order. A field drawn as its value alone (`plain`, as a picture is) names
 *  its column to a screen reader only, and takes none while no record shown
 *  holds it. While the table is laid out, each column is marked for the
 *  editor. With `paged`, the table is a list the server pages, and searches
 *  in the table's own search box. */
/** The narrowest width each built-in column of a kind's table shows at,
 *  where a phone has no room for it: what the record is, how much is on
 *  hand and what it costs stay. A property's column shows from `md`. */
const SHOWN_FROM: ShownFrom = {
  status: "sm",
  type: "sm",
  sku: "md",
  category: "md",
  low_stock_limit: "md",
  location: "sm",
  dated_on: "md",
  notes: "md",
};

function Rows<I extends HoardRecord>({
  items,
  columns,
  fields,
  env,
  laidOut = false,
  paged,
}: {
  items: I[];
  columns: string[];
  fields: ReadonlyMap<string, FieldDef<I>>;
  env: LayoutEnv<I>;
  laidOut?: boolean;
  paged?: PagedTable;
}) {
  const shown = useMemo(
    () =>
      columns.flatMap((id): AppColumnDef<I>[] => {
        const field = fields.get(id);
        if (!field) return [];
        if (field.plain && !laidOut && items.every((item) => isEmptyValue(field.value(item))))
          return [];
        const label = field.source === "builtin" ? env.t(field.label) : field.label;
        if (!laidOut) {
          const column = fieldColumn(field, env);
          return field.plain
            ? [
                {
                  ...column,
                  header: () => <span className="sr-only">{label}</span>,
                } as AppColumnDef<I>,
              ]
            : [column];
        }
        const mark = (children: ReactNode) => (
          <div className="contents" data-layout-node={`column:${field.id}`}>
            <div>{children}</div>
          </div>
        );
        const Draw = fieldRenderer(field);
        const column = fieldColumn(field, env, {
          cell: ({ row }) =>
            mark(
              <Draw
                value={field.value(row.original)}
                item={row.original}
                field={field}
                variant="cell"
                env={env}
              />
            ),
        });
        return [{ ...column, header: () => mark(label) } as AppColumnDef<I>];
      }),
    [columns, fields, env, laidOut, items]
  );
  // The layout editor shows every column it lays out, however narrow.
  const shownFrom = useMemo(
    (): ShownFrom | undefined =>
      laidOut
        ? undefined
        : Object.fromEntries(
            columns.flatMap((id) => {
              const least =
                SHOWN_FROM[id] ?? (fields.get(id)?.source === "property" ? "md" : undefined);
              return least ? [[id, least]] : [];
            })
          ),
    [columns, fields, laidOut]
  );
  return (
    <DataTable
      columns={shown}
      data={items}
      getRowId={(item) => String(item.id)}
      shownFrom={shownFrom}
      {...paged}
    />
  );
}

/** A kind's records in its table, its columns as its layout says. With
 *  `paged`, the table is a list the server pages. */
export function RecordTable<R extends HoardRecord, I extends R>({
  of,
  items,
  paged,
}: {
  of: HoardKind<R, I>;
  items: R[];
  paged?: PagedTable;
}) {
  const definitions = useListProperties({ kind: of.kind });
  const env = useLayoutEnv(of.href);
  const { table } = useStoredLayouts(of.kind);
  const seesCosts = useSeesCosts();
  // Made once per change, so the table keeps its columns between renders.
  const { fields, columns } = useMemo(() => {
    const definition = table?.definition ?? {};
    const fields = withDisplays(
      fieldMap(of.fields, definitions.data?.items ?? []),
      definition.displays
    );
    const shape = { card: { type: "card" }, columns: of.columns, columnFields: new Set<string>() };
    const columns = columnsOf(definition, fields, shape).filter(
      (id) => seesCosts || !of.costs?.has(id)
    );
    return { fields, columns };
  }, [of, definitions.data, table, seesCosts]);
  return <Rows items={items} columns={columns} fields={fields} env={env} paged={paged} />;
}

/** The fields of Hoard's pages that hold a table, a list or a passage: in a
 *  section they take a whole row. */
const WIDE: ReadonlySet<string> = new Set([
  "notes",
  "picture",
  "images",
  "glance",
  "profit",
  "pricing",
  "variations",
  "recipe",
  "auto_manufacture",
  "stock",
  "lots",
  "usage",
  "used_in",
  "declarations",
  "history",
  "runs",
  "orders",
  "purchases",
  "adjustments",
  "stocktakes",
  "documents",
  "stores",
  "sds",
  "hold",
  "trace",
]);

/** Whether a part of a section takes a place in its rows: a field that
 *  holds one value, as a property's does. */
const inRow = (node: LayoutNode) => node.type === "field" && !WIDE.has(String(node.props?.field));

/** A section of a record's page: its fields in rows, as many to a row as
 *  fit, and anything wider across a row of its own. A field that holds
 *  nothing takes no place. */
const section = <I,>(node: LayoutNode, item: I, view: LayoutContext<I>, parts: Parts<I>) => (
  <Section
    title={typeof node.props?.title === "string" ? node.props.title : undefined}
    collapsed={node.props?.collapsed === true}
  >
    <div className={FACT_ROWS}>
      {node.children?.map((child, index) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: keyed by place, as a tree is fixed for the life of a view
        <div key={index} className={cn("min-w-0 empty:hidden", !inRow(child) && "col-span-full")}>
          {renderNode(child, item, view, parts)}
        </div>
      ))}
      {view.editing && !node.children?.length && (
        <div className="col-span-full flex min-h-10 items-center justify-center rounded-md border border-dashed px-2 text-center text-xs text-muted-foreground">
          {view.env.t("layouts:emptyGroup")}
        </div>
      )}
    </div>
  </Section>
);

/** Where a record shown on its page lives: how its values are saved, whether
 *  they can be changed, and what can be done with it. */
type Home<I> = ItemHome<I, never>;

/** A kind's page, as the kit draws it: for a kind laid out per type, each
 *  record's type's, drawn as `shapeOf` says until it is changed. What a
 *  layout requires is a property, which a record fills by holding a value. */
function detailOf<R extends HoardRecord, I extends R>(
  of: HoardKind<R, I>,
  shapeOf: (typeId: number | undefined) => DetailLayoutSpec
): DetailKind<I, Home<I>, never, object, HoardPropertyRead> {
  const kind: DetailKind<I, Home<I>, never, object, HoardPropertyRead> = {
    spec: of.spec,
    ...(of.shapes && {
      typed: { typeOf: (item: I) => item.type_id ?? 0, spec: (item: I) => shapeOf(item.type_id) },
    }),
    filled: (item, key) => propertyFilled(item.properties, key),
    fields: (definitions, added) => fieldMap(pageFields(of), definitions, added),
    namespaces: NAMESPACES,
    editors: {},
    parts: { section, ...of.parts },
    home: (_item, home) => home,
    useExtension: () => {
      const properties = usePropertyEnv(of.kind);
      const env = useLayoutEnv<I>(of.href, properties);
      const seesCosts = useSeesCosts();
      return useMemo(
        () => ({
          env,
          fields: [],
          more: [],
          parts: {},
          // A field of the record's own that holds nothing, or a cost
          // without costs, is left out.
          field: (field: FieldDef<I>, item: I) => {
            if (isEmptyValue(field.value(item)) || (!seesCosts && of.costs?.has(field.id)))
              return null;
            const Draw = fieldRenderer(field);
            return (
              <ReadField label={env.t(field.label)}>
                <Draw
                  value={field.value(item)}
                  item={item}
                  field={field}
                  variant="detail"
                  env={env}
                />
              </ReadField>
            );
          },
          wrap: (_tree: LayoutNode, children: ReactNode) => children,
        }),
        [env, seesCosts]
      );
    },
  };
  return kind;
}

/** One property field's save of a record's values: into the draft, while
 *  a record's values are asked for before a change (`FillRequiredDialog`). */
function useValueSave<I>(kind: RecordKind, id: number, onSaved: () => void) {
  const { t } = useTranslation("fields");
  const drafting = useContext(ItemDraftContext);
  const [state, setState] = useState<FieldSaveState>("idle");
  const last = useRef<ItemEdit<I, never> | null>(null);
  if (drafting) {
    return {
      state,
      retry: () => {},
      save: async (edit: ItemEdit<I, never>) => {
        drafting.edit(edit as ItemEdit<unknown, unknown>);
        return true;
      },
    };
  }
  const save = async (edit: ItemEdit<I, never>) => {
    if (!("properties" in edit)) return false;
    last.current = edit;
    setState("saving");
    try {
      await setPropertyValues(kind, id, edit.properties);
    } catch (error) {
      setState("error");
      toast.error(errorMessage(error, t, "saveFailed"));
      return false;
    }
    setState("saved");
    onSaved();
    return true;
  };
  return {
    state,
    save,
    retry: () => {
      if (last.current) void save(last.current);
    },
  };
}

/** How a record's values are saved, each change on its own. */
const savesOf = <I extends HoardRecord>(
  kind: RecordKind,
  item: I,
  onSaved: () => void
): ItemSaves<I, never> => ({
  useSave: () => useValueSave<I>(kind, item.id, onSaved),
  useShown: (properties) => properties,
});

/** A record's page: its fields, properties and parts where its layout puts
 *  them, its values changed in place while Hoard may change. */
export function RecordDetail<R extends HoardRecord, I extends R>({
  of,
  item,
  onSaved,
}: {
  of: HoardKind<R, I>;
  item: I;
  /** Told once a value is saved, to read the record again. */
  onSaved: () => void;
}) {
  const { read_only } = useSession();
  const shapeOf = useShapeOf(of);
  const detail = useMemo(() => detailOf(of, shapeOf), [of, shapeOf]);
  const saves = savesOf(of.kind, item, onSaved);
  const { page } = useStoredLayouts(of.kind);
  const home: Home<I> = { saves, readOnly: read_only, canOpen: { tool: of.kind, id: item.id } };
  return (
    <DetailLayoutView detail={detail} item={item} context={home} layout={page(item.type_id)} />
  );
}

/**
 * Whether a record's page, for a record of the type `typeId`, places the
 * field `id`: the type's layout as it was changed, region by region, else as
 * its shape ships. A dialog asks only for a field the reader's layout shows,
 * so a field hidden from the page is not asked for either.
 */
export function usePagePlaces<R extends HoardRecord, I extends R>(
  of: HoardKind<R, I>
): (typeId: number | undefined, id: string) => boolean {
  const shapeOf = useShapeOf(of);
  const { page } = useStoredLayouts(of.kind);
  return (typeId, id) => {
    const stored = page(typeId);
    const { shipped } = shapeOf(typeId);
    const nodes = LAYOUT_REGIONS.flatMap((region) => stored?.[region] ?? shipped[region]);
    return namedFields({ type: "section", children: nodes }).has(id);
  };
}

/**
 * The type a record's dialog writes, for a kind laid out per type: the one
 * chosen; else the record's; else, for a new record, its category's default
 * type once a category is chosen (`category`), or its kind's default.
 *
 * Moving `item` to another type asks first for the properties the new type's
 * page requires that it leaves empty, each filled in a dialog (`dialog`):
 * `move` goes ahead at once when nothing is missing, and otherwise once the
 * dialog is filled, handing `then` the values to save with the move.
 */
export function useTypeChoice<R extends HoardRecord, I extends R>(
  of: HoardKind<R, I>,
  item: I | undefined
) {
  const { t } = useTranslation("layouts");
  const names = useSettingsNames();
  const kind = of.kind as CategoryKind;
  const [chosen, setChosen] = useState(item?.type_id ?? null);
  const typeId = chosen ?? names.typesOf(kind)[0]?.id ?? null;
  const definitions = useListProperties({ kind: of.kind }).data?.items;
  const shapeOf = useShapeOf(of);
  const detail = useMemo(() => detailOf(of, shapeOf), [of, shapeOf]);
  const { page } = useStoredLayouts(of.kind);
  const [asking, setAsking] = useState<{
    typeId: number;
    keys: string[];
    then: (values: HoardPropertyValueInput[]) => void;
  } | null>(null);
  const move = (then: (values: HoardPropertyValueInput[]) => void) => {
    const keys =
      item && typeId !== null && typeId !== item.type_id
        ? missingRequired(
            requiredKeys(page(typeId)),
            (key) => propertyFilled(item.properties, key),
            definitions
          )
        : [];
    if (typeId === null || keys.length === 0) then([]);
    else setAsking({ typeId, keys, then });
  };
  return {
    typeId,
    choose: setChosen,
    category: (categoryId: number | null) => {
      const preferred = names
        .categoriesOf(kind)
        .find((each) => each.id === categoryId)?.default_type_id;
      if (!item && preferred) setChosen(preferred);
    },
    /** What a write sends of it: nothing while the types load. */
    body: typeId === null ? {} : { type_id: typeId },
    move,
    dialog:
      item && asking ? (
        <FillRequiredDialog
          open
          onOpenChange={(open) => !open && setAsking(null)}
          detail={detail}
          item={{ ...item, type_id: asking.typeId }}
          context={{
            saves: savesOf(of.kind, item, () => {}),
            readOnly: false,
            canOpen: { tool: of.kind, id: item.id },
          }}
          definitions={definitions}
          keys={asking.keys}
          title={t("required.retypeTitle", { type: names.type(asking.typeId) })}
          onConfirm={(written) => {
            setAsking(null);
            asking.then(written.properties);
          }}
        />
      ) : null,
  };
}

/** Saves the values a record moved to another type was asked for. */
export const saveMoved = (kind: RecordKind, id: number, values: HoardPropertyValueInput[]) =>
  values.length > 0 ? setPropertyValues(kind, id, { values }) : Promise.resolve();

/** For an admin, a button that opens the kit's layout editor on a kind's
 *  table, drawn with `rows`, and, given a record, on its page drawn with it. */
export function LayoutsButton<R extends HoardRecord, I extends R>({
  of,
  rows,
  page,
}: {
  of: HoardKind<R, I>;
  rows: R[];
  page?: I;
}) {
  const { t } = useTranslation("fields");
  const admin = useIsAdmin();
  const { read_only } = useSession();
  const [open, setOpen] = useState(false);
  if (!admin || read_only) return null;
  return (
    <>
      <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
        <LayoutTemplate aria-hidden />
        {t("layouts")}
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="flex h-[90vh] max-w-[95vw] flex-col gap-0 overflow-hidden p-0 sm:max-w-[95vw]">
          <DialogTitle className="sr-only">
            {t("layoutsTitle", { kind: t(`kinds.${of.kind}`) })}
          </DialogTitle>
          {open && <Editor of={of} rows={rows} page={page} onClose={() => setOpen(false)} />}
        </DialogContent>
      </Dialog>
    </>
  );
}

function Editor<R extends HoardRecord, I extends R>({
  of,
  rows,
  page: item,
  onClose,
}: {
  of: HoardKind<R, I>;
  rows: R[];
  page?: I;
  onClose: () => void;
}) {
  const { t } = useTranslation(NAMESPACES);
  const queryClient = useQueryClient();
  const propertyEnv = usePropertyEnv(of.kind);
  const env = useLayoutEnv(of.href, propertyEnv);
  const { set } = useStoredLayouts(of.kind);
  const shapeOf = useShapeOf(of);
  const detail = useMemo(() => detailOf(of, shapeOf), [of, shapeOf]);
  const types = useSettingsNames().typesOf(of.kind as CategoryKind);
  // A record's page drawn with nothing to change: the editor's preview.
  const home: Home<I> = {
    saves: {
      useSave: () => ({ state: "idle", save: async () => false, retry: () => {} }),
      useShown: (shown) => shown,
    },
    readOnly: true,
    canOpen: { tool: of.kind, id: item?.id ?? 0 },
  };
  if (!set) return null;

  const save: SaveLayouts = async (changes) => {
    let stored: HoardLayoutSet | undefined = set;
    try {
      for (const change of changes) {
        // A kind has one table, which it always opens on.
        if ("save" in change) {
          const { task_type_id, ...layout } = change.save as typeof change.save & {
            task_type_id?: number | null;
          };
          stored = await saveLayout(of.kind, {
            ...layout,
            ...(task_type_id ? { type_id: task_type_id } : {}),
          } as Parameters<typeof saveLayout>[1]);
        } else if ("reset" in change) {
          stored = await resetLayout(
            of.kind,
            change.reset,
            change.taskTypeId ? { type_id: change.taskTypeId } : undefined
          );
        }
      }
    } catch (error) {
      toast.error(errorMessage(error, t, "fields:saveFailed"));
      throw error;
    } finally {
      await queryClient.invalidateQueries({ queryKey: getReadLayoutsQueryKey(of.kind) });
    }
    return stored && kitSet(stored);
  };
  const lists: EditableLists<HoardPropertyRead> = {
    fields: (definitions, plugins) => fieldMap(of.fields, definitions, plugins),
    shape: {
      card: { type: "card" },
      columns: of.columns,
      columnFields: new Set(of.fields.map((field) => field.id)),
    },
    preview: ({ layout, fields, frame }) =>
      frame(
        <Rows
          items={rows}
          columns={columnsOf(layout.definition, fields, layout.shape)}
          fields={withDisplays(fields, layout.definition.displays)}
          env={env}
          laidOut
        />
      ),
    help: () => "fields:tableHelp",
  };
  // A page per type for a kind laid out per type, each previewing the record
  // as one of that type; one page for any other kind.
  const pageLayout = (type?: { id: number; name: string }): EditableDetail<HoardPropertyRead> => ({
    spec: type ? shapeOf(type.id) : of.spec,
    taskTypeId: type?.id,
    typeName: type?.name,
    words: {
      name: type ? `fields:typePages.${of.kind}` : `fields:pages.${of.kind}`,
      help: "fields:pageHelp",
      shipped: "fields:shipped",
      titleHelp: "fields:titleHelp",
      hiddenHelp: "fields:hiddenHelp",
      parts: "fields:",
    },
    fields: (definitions, plugins) => fieldMap(pageFields(of), definitions, plugins),
    preview: (tree) =>
      item ? (
        <DetailLayoutView
          detail={detail}
          item={type ? { ...item, type_id: type.id } : item}
          context={home}
          layout={treeRegions(tree)}
          editing
        />
      ) : null,
  });
  const pages = !item ? [] : of.shapes ? types.map(pageLayout) : [pageLayout()];
  return (
    <LayoutEditor
      t={env.t}
      lists={lists}
      details={pages}
      propertyEnv={propertyEnv}
      layouts={kitSet(set)}
      save={save}
      initialKind={!item ? "table" : of.shapes ? `${of.kind}:${item.type_id}` : of.kind}
      metadataHref="/settings#settings-properties"
      onClose={onClose}
    />
  );
}
