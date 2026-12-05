import { type ReactNode, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type ImportChange,
  type ImportCheckRead,
  type ImportCount,
  type JobRead,
  JobState,
} from "@/api/generated/hoard.schemas";
import { useCheckImport, useStartImport } from "@/api/generated/imports/imports";
import { DataTable } from "@/components/DataTable";
import { JobProgress } from "@/components/JobProgress";
import { errorMessage } from "@/lib/errors";
import { useJob } from "@/lib/jobs";
import { useSession } from "@/session";
import { Alert, AlertDescription } from "@/ui/alert";
import { Button } from "@/ui/button";
import { Field } from "@/ui/field";
import { FileDropArea } from "@/ui/file-drop";
import { Input } from "@/ui/input";
import { listFormat, numberFormat } from "@/ui/lib/intl";
import type { AppColumnDef } from "@/ui/lib/table";
import { Switch } from "@/ui/switch";

/** Each importer: the files it takes, each a field of the upload; the one it
 *  needs, if any; whether it can bring stock on hand; and whether it changes
 *  what Hoard holds, rather than only making what is missing. */
const IMPORTERS = {
  stocksmith: {
    files: ["materials", "recipes", "components", "manufactures"],
    needs: "materials",
    stock: true,
    changes: false,
  },
  spreadsheets: {
    files: ["materials", "bases", "products", "recipes"],
    needs: null,
    stock: false,
    changes: true,
  },
} as const;

export type Importer = keyof typeof IMPORTERS;

export function isImporter(id: string): id is Importer {
  return Object.hasOwn(IMPORTERS, id);
}

/** The namespaces a code a row was refused with may be translated in: the
 *  import's own, then those of the write paths it goes through. */
const CODE_NAMESPACES = [
  "import",
  "recipes",
  "catalog",
  "stores",
  "fields",
  "connection",
  "jobs",
  "hoard",
];

/** Where in a file something is: its file, its row and its column. */
type Place = { file?: string | null; row?: number | null; field?: string | null };

/** Something a check or an import found wrong with a row: its code, and the
 *  name the code's words take. */
type Found = Place & { code: string; name?: string | null };

/** The rows of one file that one problem was found in, the same problem
 *  in the same column: listed once, with each row it hit. */
type Grouped = {
  key: string;
  code: string;
  name: string | null;
  file: string | null;
  field: string | null;
  rows: number[];
};

/** How many rows a problem lists before saying how many more it hit. */
const ROWS_LISTED = 20;

/** How many changes a page of the check lists. */
const CHANGES_PAGE = 20;

/** What an import's job did, by kind, and the rows it left out. */
type ImportResult = {
  created?: Record<string, number>;
  changed?: Record<string, number>;
  failed_rows?: (Place & { code: string })[];
};

/** Today, as a date field holds it. */
const today = () => new Date().toISOString().slice(0, 10);

/**
 * Settings › Backup and import › an importer: an admin chooses its files,
 * checks them, and imports them as a job whose progress the page follows. A
 * check names what the import would make and change, each change, and the
 * problems that stop it; changing a file or an option asks for a new check.
 */
export function ImportPage({ importer }: { importer: Importer }) {
  const { t } = useTranslation("import");
  const { admin } = useSession();
  const shape = IMPORTERS[importer];
  const [files, setFiles] = useState<Record<string, File>>({});
  const [bringStock, setBringStock] = useState(true);
  const [stockDated, setStockDated] = useState(today);
  const [checked, setChecked] = useState<ImportCheckRead | null>(null);
  const [jobId, setJobId] = useState<number | null>(null);
  const check = useCheckImport();
  const start = useStartImport();
  const { data: job } = useJob(jobId);

  const body = () => ({
    ...files,
    ...(shape.stock && {
      options: JSON.stringify({ stock_dated: bringStock ? stockDated : null }),
    }),
  });
  const changed = () => {
    setChecked(null);
    setJobId(null);
  };
  const running = job !== undefined && job.state !== JobState.done && job.state !== JobState.failed;
  const ready = checked !== null && checked.problems.length === 0;
  const chosen = shape.needs ? files[shape.needs] !== undefined : Object.keys(files).length > 0;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-1.5">
        <h2 className="text-lg font-semibold tracking-tight">{t(`importers.${importer}.title`)}</h2>
        <p className="text-sm text-muted-foreground">{t(`importers.${importer}.description`)}</p>
      </div>
      {!admin ? (
        <Alert>
          <AlertDescription>{t("adminOnly")}</AlertDescription>
        </Alert>
      ) : (
        <>
          <div className="grid grid-cols-fill-64/4 gap-4">
            {shape.files.map((name) => (
              <Field
                key={name}
                label={t(`importers.${importer}.files.${name}`)}
                hint={
                  files[name]
                    ? t("files.chosen", { name: files[name]?.name })
                    : t(`importers.${importer}.files.${name}Hint`)
                }
              >
                <FileDropArea
                  accept=".csv,text/csv"
                  prompt={t("files.prompt")}
                  disabled={running}
                  onFile={(file) => {
                    setFiles((held) => ({ ...held, [name]: file }));
                    changed();
                  }}
                />
              </Field>
            ))}
          </div>
          {shape.stock && (
            <div className="flex flex-wrap items-start gap-x-8 gap-y-4">
              <Field label={t("stock.label")} hint={t("stock.hint")} className="max-w-md">
                <div>
                  <Switch
                    checked={bringStock}
                    disabled={running}
                    onCheckedChange={(on) => {
                      setBringStock(on);
                      changed();
                    }}
                  />
                </div>
              </Field>
              {bringStock && (
                <Field label={t("stock.date")}>
                  <Input
                    type="date"
                    required
                    value={stockDated}
                    disabled={running}
                    onChange={(event) => {
                      setStockDated(event.target.value);
                      changed();
                    }}
                  />
                </Field>
              )}
            </div>
          )}
          <div className="flex flex-wrap gap-2">
            <Button
              variant={ready ? "outline" : "default"}
              disabled={!chosen || running || (bringStock && !stockDated)}
              pending={check.isPending}
              onClick={() =>
                check.mutate(
                  { importerId: importer, data: body() },
                  {
                    onSuccess: (found) => {
                      setChecked(found);
                      setJobId(null);
                    },
                    onError: () => setChecked(null),
                  }
                )
              }
            >
              {t("check")}
            </Button>
            <Button
              disabled={!ready || running || jobId !== null}
              pending={start.isPending}
              onClick={() =>
                start.mutate(
                  { importerId: importer, data: body() },
                  { onSuccess: (queued) => setJobId(queued.id) }
                )
              }
            >
              {t("start")}
            </Button>
          </div>
          {check.isError && (
            <p role="alert" className="text-sm text-destructive">
              {errorMessage(check.error, t, "checkFailed")}
            </p>
          )}
          {start.isError && (
            <p role="alert" className="text-sm text-destructive">
              {errorMessage(start.error, t, "startFailed")}
            </p>
          )}
          {job && <ImportProgress job={job} importer={importer} />}
          {checked && !job && <CheckFound checked={checked} importer={importer} />}
        </>
      )}
    </div>
  );
}

/** A file's name as the importer calls it. */
function useFileName(importer: Importer) {
  const { t } = useTranslation("import");
  return (file: string) => t(`importers.${importer}.files.${file}`, { defaultValue: file });
}

/** A column's name in the reader's words. */
function useColumnName() {
  const { t } = useTranslation("import");
  return (field: string) => t(`columns.${field}`, { defaultValue: field });
}

/** Where a problem is: its file, the rows it was found in, and its column
 *  when it names one. Past `ROWS_LISTED` rows, it says how many more. */
function useWhere(importer: Importer) {
  const { t, i18n } = useTranslation("import");
  const fileName = useFileName(importer);
  const columnName = useColumnName();
  // Ungrouped, so a list of row numbers never reads as more rows than it has.
  const number = numberFormat(i18n.resolvedLanguage, { useGrouping: false });
  const list = listFormat(i18n.resolvedLanguage, { style: "short", type: "unit" });
  return ({ file, field, rows }: Pick<Grouped, "file" | "field" | "rows">) => {
    if (!file) return null;
    const named = fileName(file);
    if (rows.length === 0) return named;
    const listed = list.format(rows.slice(0, ROWS_LISTED).map((row) => number.format(row)));
    const more = rows.length - ROWS_LISTED;
    const words = {
      file: named,
      row: listed,
      rows: more > 0 ? t("where.more", { rows: listed, count: more }) : listed,
      column: field ? columnName(field) : "",
    };
    if (rows.length === 1) return t(field ? "where.column" : "where.row", words);
    return t(field ? "where.rowsColumn" : "where.rows", words);
  };
}

/** A code a check or a refused row names, from the first namespace that has it. */
function useCode() {
  const { t } = useTranslation(CODE_NAMESPACES);
  return (code: string, name?: string | null) =>
    t(
      [
        `import:problems.codes.${code}`,
        ...CODE_NAMESPACES.map((namespace) => `${namespace}:errors.${code}`),
        "import:problems.codes.unknown",
      ],
      { name: name ?? "" }
    );
}

/** Problems grouped by what they are and where: the same problem in the same
 *  file and column is one, with each row it hit, in the order first found. */
function grouped(found: Found[]): Grouped[] {
  const groups = new Map<string, Grouped>();
  for (const one of found) {
    const key = [one.code, one.name ?? "", one.file ?? "", one.field ?? ""].join("\u0000");
    const group = groups.get(key) ?? {
      key,
      code: one.code,
      name: one.name ?? null,
      file: one.file ?? null,
      field: one.field ?? null,
      rows: [],
    };
    if (one.row != null && !group.rows.includes(one.row)) group.rows.push(one.row);
    groups.set(key, group);
  }
  return [...groups.values()];
}

/** Problems, or rows left out, each kind once with the rows it hit. */
function ProblemTable({ found, importer }: { found: Found[]; importer: Importer }) {
  const { t } = useTranslation("import");
  const where = useWhere(importer);
  const code = useCode();
  const columns = useMemo<AppColumnDef<Grouped>[]>(
    () => [
      {
        id: "where",
        header: () => t("problems.where"),
        cell: ({ row }) => <span className="font-medium">{where(row.original)}</span>,
      },
      {
        id: "problem",
        header: () => t("problems.problem"),
        cell: ({ row }) => code(row.original.code, row.original.name),
      },
    ],
    [t, where, code]
  );
  const rows = useMemo(() => grouped(found), [found]);
  return (
    <DataTable
      columns={columns}
      data={rows}
      getRowId={(group) => group.key}
      enablePagination={rows.length > CHANGES_PAGE}
      pageSizeOptions={[CHANGES_PAGE]}
    />
  );
}

/** A count, aligned with the others in its column. */
const Count = ({ children }: { children: ReactNode }) => (
  <div className="text-right tabular-nums">{children}</div>
);

/** What a check found: the counts by kind, each change, then the problems or
 *  that there are none. */
function CheckFound({ checked, importer }: { checked: ImportCheckRead; importer: Importer }) {
  const { t, i18n } = useTranslation("import");
  const fileName = useFileName(importer);
  const columnName = useColumnName();
  const changes = IMPORTERS[importer].changes;
  const counts = useMemo<AppColumnDef<ImportCount>[]>(() => {
    const number = numberFormat(i18n.resolvedLanguage);
    return [
      {
        id: "kind",
        header: () => t("counts.kind"),
        cell: ({ row }) =>
          t(`counts.kinds.${row.original.kind}`, { defaultValue: row.original.kind }),
      },
      {
        id: "new",
        header: () => <Count>{t("counts.new")}</Count>,
        cell: ({ row }) => <Count>{number.format(row.original.new)}</Count>,
      },
      ...(changes
        ? [
            {
              id: "changed",
              header: () => <Count>{t("counts.changed")}</Count>,
              cell: ({ row }) => <Count>{number.format(row.original.changed ?? 0)}</Count>,
            } satisfies AppColumnDef<ImportCount>,
          ]
        : []),
      {
        id: "unchanged",
        header: () => <Count>{t("counts.unchanged")}</Count>,
        cell: ({ row }) => <Count>{number.format(row.original.unchanged)}</Count>,
      },
    ];
  }, [t, i18n.resolvedLanguage, changes]);
  const changeColumns = useMemo<AppColumnDef<ImportChange>[]>(
    () => [
      {
        id: "where",
        header: () => t("changes.where"),
        cell: ({ row }) =>
          t("where.row", { file: fileName(row.original.file), row: row.original.row }),
      },
      { id: "name", header: () => t("changes.record"), cell: ({ row }) => row.original.name },
      {
        id: "column",
        header: () => t("changes.column"),
        cell: ({ row }) => columnName(row.original.field),
      },
      {
        id: "was",
        header: () => t("changes.was"),
        cell: ({ row }) => row.original.was || t("changes.empty"),
      },
      {
        id: "now",
        header: () => t("changes.now"),
        cell: ({ row }) => row.original.now || t("changes.empty"),
      },
    ],
    [t, fileName, columnName]
  );
  return (
    <div className="flex flex-col gap-8">
      <div className="grid items-start gap-8 canvas-lg:grid-cols-2">
        <section aria-labelledby="import-counts" className="flex min-w-0 flex-col gap-3">
          <h3 id="import-counts" className="font-semibold">
            {t("counts.title")}
          </h3>
          <DataTable columns={counts} data={checked.counts} getRowId={(count) => count.kind} />
          <p className="text-xs text-muted-foreground">{t(`importers.${importer}.countsNote`)}</p>
        </section>
        {checked.problems.length === 0 ? (
          <p role="status" className="text-sm">
            {t("problems.none")}
          </p>
        ) : (
          <section aria-labelledby="import-problems" className="flex min-w-0 flex-col gap-3">
            <h3 id="import-problems" className="font-semibold text-destructive">
              {t("problems.title")}
            </h3>
            <ProblemTable found={checked.problems} importer={importer} />
          </section>
        )}
      </div>
      {checked.changes.length > 0 && (
        <section aria-labelledby="import-changes" className="flex min-w-0 flex-col gap-3">
          <h3 id="import-changes" className="font-semibold">
            {t("changes.title")}
          </h3>
          <DataTable
            shownFrom={{ where: "sm" }}
            columns={changeColumns}
            data={checked.changes}
            getRowId={(change) => `${change.file}-${change.row}-${change.field}`}
            enablePagination={checked.changes.length > CHANGES_PAGE}
            pageSizeOptions={[CHANGES_PAGE]}
          />
        </section>
      )}
    </div>
  );
}

/** The import's job: its progress, what it made and changed once done, and
 *  the rows it left out; or why it failed. */
function ImportProgress({ job, importer }: { job: JobRead; importer: Importer }) {
  const { t, i18n } = useTranslation(CODE_NAMESPACES);
  const number = numberFormat(i18n.resolvedLanguage);
  if (job.state === JobState.failed) {
    const keys = job.error ? CODE_NAMESPACES.map((ns) => `${ns}:errors.${job.error}`) : [];
    return (
      <p role="alert" className="text-sm text-destructive">
        {t([...keys, "jobs:failed"])}
      </p>
    );
  }
  if (job.state !== JobState.done) return <JobProgress job={job} />;
  const result = (job.result ?? {}) as ImportResult;
  const counted = [
    ...Object.entries(result.created ?? {}).map(([kind, count]) => ({ kind, count, made: true })),
    ...Object.entries(result.changed ?? {}).map(([kind, count]) => ({ kind, count, made: false })),
  ];
  const left = result.failed_rows ?? [];
  return (
    <div className="grid items-start gap-8 canvas-lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
      <section aria-labelledby="import-done" className="flex flex-col gap-2">
        <h3 id="import-done" className="font-semibold">
          {t("import:done.title")}
        </h3>
        {counted.length === 0 ? (
          <p className="text-sm">{t("import:done.nothing")}</p>
        ) : (
          <ul className="flex flex-col gap-1 text-sm">
            {counted.map(({ kind, count, made }) => (
              <li key={`${kind}-${made}`}>
                {t(made ? "import:done.made" : "import:done.changed", {
                  kind: t(`import:counts.kinds.${kind}`, { defaultValue: kind }),
                  count: number.format(count),
                })}
              </li>
            ))}
          </ul>
        )}
      </section>
      {left.length > 0 && (
        <section aria-labelledby="import-left" className="flex min-w-0 flex-col gap-3">
          <h3 id="import-left" className="font-semibold text-destructive">
            {t("import:done.leftOut")}
          </h3>
          <ProblemTable found={left} importer={importer} />
        </section>
      )}
    </div>
  );
}
