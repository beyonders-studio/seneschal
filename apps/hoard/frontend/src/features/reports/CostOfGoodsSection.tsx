import { type ReactNode, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type HoardPropertyRead,
  PropertyType,
  RecordKind,
  type ReportBalanceRow,
} from "@/api/generated/hoard.schemas";
import { useListProperties } from "@/api/generated/properties/properties";
import {
  useReadCostOfGoodsReport,
  useReadMassBalanceReport,
} from "@/api/generated/reports/reports";
import { useReadSettings } from "@/api/generated/settings/settings";
import { DataTable, type ShownFrom } from "@/components/DataTable";
import { today } from "@/features/adjustments/labels";
import { useQuantity } from "@/features/items/format";
import { DrawnAgainstCountedReport } from "@/features/reports/UsesReports";
import { errorMessage } from "@/lib/errors";
import { useFeatures } from "@/lib/features";
import { useMoney } from "@/lib/money";
import { useSeesCosts } from "@/lib/permissions";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import type { AppColumnDef } from "@/ui/lib/table";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { StatusMessage } from "@/ui/status-message";

/** The Select value for nothing chosen: no option's value starts with "_". */
const NONE = "_none";

/** A balance row's quantities, in the order its table shows them. */
const MOVEMENTS = ["opening", "received", "made", "used", "sold", "lost", "closing"] as const;

/** What the certified volume shows: what came in against what was sold. */
const VOLUMES = ["received", "made", "sold"] as const;

type Movement = (typeof MOVEMENTS)[number];

interface Period {
  start: string;
  end: string;
}

/** Reports over a period, in Reports: what the goods cost (for those who see
 *  costs), the mass balance, certified volume in against sold, and, where
 *  use is recorded by kit, what uses drew against what was counted. The period runs from the first of the year to today
 *  until the reader picks another. */
export function CostOfGoodsSection() {
  const { t } = useTranslation("reports");
  const seesCosts = useSeesCosts();
  const { kits } = useFeatures();
  const [end, setEnd] = useState(today);
  const [start, setStart] = useState(() => `${end.slice(0, 4)}-01-01`);
  const valid = Boolean(start && end) && start <= end;

  return (
    <section className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <h2 className="text-lg font-semibold tracking-tight">{t("period.title")}</h2>
        <div className="flex flex-wrap gap-3">
          <Field label={t("period.from")}>
            <Input type="date" value={start} onChange={(event) => setStart(event.target.value)} />
          </Field>
          <Field label={t("period.to")}>
            <Input type="date" value={end} onChange={(event) => setEnd(event.target.value)} />
          </Field>
        </div>
      </div>
      {valid ? (
        <>
          <MassBalanceReport start={start} end={end} />
          <div className="grid items-start gap-8 canvas-lg:grid-cols-2">
            {seesCosts && <CostOfGoodsReport start={start} end={end} />}
            <CertifiedVolumeReport start={start} end={end} />
            {kits && <DrawnAgainstCountedReport start={start} end={end} />}
          </div>
        </>
      ) : (
        <p className="text-sm text-muted-foreground">{t("period.invalid")}</p>
      )}
    </section>
  );
}

/** One report: its heading, what it shows, what it is chosen by, then its
 *  table, which is framed on its own. A report of the page's own is a
 *  `level` 2 heading; one over the period sits under the period's. */
export function Report({
  title,
  description,
  actions,
  level = 3,
  children,
}: {
  title: string;
  description: string;
  actions?: ReactNode;
  level?: 2 | 3;
  children: ReactNode;
}) {
  const Heading = level === 2 ? "h2" : "h3";
  return (
    <section aria-label={title} className="flex min-w-0 flex-col gap-3">
      <div className="flex flex-col gap-1.5">
        <Heading className={level === 2 ? "text-lg font-semibold tracking-tight" : "font-semibold"}>
          {title}
        </Heading>
        <p className="text-sm text-muted-foreground">{description}</p>
      </div>
      {actions && <div className="flex flex-wrap items-center gap-3">{actions}</div>}
      {children}
    </section>
  );
}

/** A number in a table, aligned with the others in its column. */
export const Figure = ({ children }: { children: ReactNode }) => (
  <div className="text-right whitespace-nowrap tabular-nums">{children}</div>
);

/** A line of what the goods cost: its words and amount, and whether it is
 *  the total. */
interface CostLine {
  label: string;
  amount: string;
  total?: boolean;
}

function CostOfGoodsReport({ start, end }: Period) {
  const { t } = useTranslation("reports");
  const money = useMoney();
  const taxed = useReadSettings().data?.purchase_tax_in_cost;
  const { kits } = useFeatures();
  const { data, error, isError, refetch } = useReadCostOfGoodsReport({ start, end });
  const columns = useMemo<AppColumnDef<CostLine>[]>(() => {
    const bold = (line: CostLine, text: string) =>
      line.total ? <span className="font-semibold">{text}</span> : text;
    return [
      {
        id: "line",
        header: () => t("costOfGoods.line"),
        cell: ({ row }) => bold(row.original, row.original.label),
      },
      {
        id: "amount",
        header: () => <Figure>{t("costOfGoods.amount")}</Figure>,
        cell: ({ row }) => <Figure>{bold(row.original, row.original.amount)}</Figure>,
      },
    ];
  }, [t]);

  let body: ReactNode;
  if (isError) {
    body = (
      <StatusMessage description={errorMessage(error, t, "loadError")} onRetry={() => refetch()} />
    );
  } else if (!data) {
    body = <p className="text-sm text-muted-foreground">{t("hoard:common.loading")}</p>;
  } else {
    const lines: CostLine[] = [
      { label: t("costOfGoods.opening"), amount: money(data.opening) },
      { label: t("costOfGoods.starting"), amount: money(data.starting) },
      { label: t("costOfGoods.purchases"), amount: money(data.purchases) },
      { label: t("costOfGoods.personalUse"), amount: money(data.personal_use) },
      ...(kits || Number(data.supplies_used) !== 0
        ? [{ label: t("costOfGoods.suppliesUsed"), amount: money(data.supplies_used) }]
        : []),
      { label: t("costOfGoods.closing"), amount: money(data.closing) },
      { label: t("costOfGoods.total"), amount: money(data.cost_of_goods), total: true },
    ];
    body = (
      <div className="flex flex-col gap-4">
        <DataTable columns={columns} data={lines} getRowId={(line) => line.label} />
        <p className="text-sm text-muted-foreground">
          {t("costOfGoods.shipped", { amount: money(data.shipped) })}
        </p>
        {Number(data.supplies_used) !== 0 && (
          <p className="text-sm text-muted-foreground">{t("costOfGoods.suppliesHint")}</p>
        )}
        {data.uncosted_runs > 0 && (
          <p className="text-sm text-destructive">
            {t("costOfGoods.uncosted", { count: data.uncosted_runs })}
          </p>
        )}
      </div>
    );
  }
  return (
    <Report
      title={t("costOfGoods.title")}
      description={t(taxed ? "costOfGoods.descriptionTaxed" : "costOfGoods.description")}
    >
      {body}
    </Report>
  );
}

/** The lot properties a balance splits by: the selects. */
function useLotSelects(): HoardPropertyRead[] {
  const { data } = useListProperties({ kind: RecordKind.lot });
  return (data?.items ?? []).filter((property) => property.type === PropertyType.select);
}

function Choice({
  label,
  none,
  value,
  onChange,
  choices,
}: {
  label: string;
  none: string;
  value: string;
  onChange: (value: string) => void;
  choices: { value: string; label: string }[];
}) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger className="w-48" aria-label={label}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={NONE}>{none}</SelectItem>
        {choices.map((choice) => (
          <SelectItem key={choice.value} value={choice.value}>
            {choice.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

const propertyChoices = (properties: HoardPropertyRead[]) =>
  properties.map((property) => ({ value: String(property.id), label: property.name }));

/** A balance's rows, or those under `only` of the property it is split by,
 *  with `columns`; or what to show while they load, or when there are none. */
function BalanceTable({
  period,
  split,
  only,
  columns,
  empty,
}: {
  period: Period;
  split: HoardPropertyRead | undefined;
  only?: string;
  columns: readonly Movement[];
  empty: string;
}) {
  const { t } = useTranslation("reports");
  const { data, error, isError, refetch } = useReadMassBalanceReport({
    ...period,
    split_by: split?.id,
  });

  if (isError) {
    return (
      <StatusMessage description={errorMessage(error, t, "loadError")} onRetry={() => refetch()} />
    );
  }
  if (!data) return <p className="text-sm text-muted-foreground">{t("hoard:common.loading")}</p>;
  const rows = only === undefined ? data.items : data.items.filter((row) => row.option === only);
  if (rows.length === 0) return <p className="text-sm text-muted-foreground">{empty}</p>;
  // The option shows unless every row is the one chosen.
  const shown = only === undefined ? split : undefined;
  return <BalanceRows rows={rows} split={shown} columns={columns} />;
}

/** A balance's rows in a table: each item's name, the option of the
 *  property it is split by (`split`), its unit and `columns`. */
function BalanceRows({
  rows,
  split,
  columns,
}: {
  rows: ReportBalanceRow[];
  split: HoardPropertyRead | undefined;
  columns: readonly Movement[];
}) {
  const { t } = useTranslation("reports");
  const quantity = useQuantity();
  const table = useMemo<AppColumnDef<ReportBalanceRow>[]>(
    () => [
      {
        id: "name",
        header: () => t("hoard:common.name"),
        cell: ({ row }) => {
          const attributes = Object.values(row.original.attributes).join(", ");
          return (
            <>
              {row.original.name}
              {attributes && (
                <span className="ms-2 text-sm text-muted-foreground">{attributes}</span>
              )}
            </>
          );
        },
      },
      ...(split
        ? [
            {
              id: "option",
              header: () => split.name,
              cell: ({ row }) =>
                split.options?.find((option) => option.value === row.original.option)?.label ??
                row.original.option ??
                t("massBalance.noOption"),
            } satisfies AppColumnDef<ReportBalanceRow>,
          ]
        : []),
      {
        id: "unit",
        header: () => t("massBalance.unit"),
        cell: ({ row }) => row.original.unit ?? t("massBalance.each"),
      },
      ...columns.map(
        (column): AppColumnDef<ReportBalanceRow> => ({
          id: column,
          header: () => <Figure>{t(`massBalance.${column}`)}</Figure>,
          cell: ({ row }) => <Figure>{quantity(row.original[column])}</Figure>,
        })
      ),
    ],
    [t, quantity, split, columns]
  );
  // A phone shows where each item started and ended; what moved between, from `sm`.
  const shownFrom = useMemo(
    (): ShownFrom =>
      Object.fromEntries(columns.slice(1, -1).map((column) => [column, "sm"] as const)),
    [columns]
  );
  return (
    <DataTable
      columns={table}
      data={rows}
      getRowId={(row) => `${row.item_id}-${row.option ?? NONE}`}
      shownFrom={shownFrom}
    />
  );
}

function MassBalanceReport(period: Period) {
  const { t } = useTranslation("reports");
  const properties = useLotSelects();
  const [splitBy, setSplitBy] = useState(NONE);
  const split = properties.find((property) => String(property.id) === splitBy);

  return (
    <Report
      title={t("massBalance.title")}
      description={t("massBalance.description")}
      actions={
        properties.length > 0 && (
          <Choice
            label={t("massBalance.splitBy")}
            none={t("massBalance.notSplit")}
            value={split ? splitBy : NONE}
            onChange={setSplitBy}
            choices={propertyChoices(properties)}
          />
        )
      }
    >
      <BalanceTable
        period={period}
        split={split}
        columns={MOVEMENTS}
        empty={t("massBalance.empty")}
      />
    </Report>
  );
}

function CertifiedVolumeReport(period: Period) {
  const { t } = useTranslation("reports");
  const properties = useLotSelects();
  const [propertyId, setPropertyId] = useState(NONE);
  const [optionValue, setOptionValue] = useState(NONE);
  const property = properties.find((one) => String(one.id) === propertyId);
  const option = property?.options?.find((one) => one.value === optionValue);

  let body: ReactNode;
  if (properties.length === 0) {
    body = <p className="text-sm text-muted-foreground">{t("certifiedVolume.noProperties")}</p>;
  } else if (!property || !option) {
    body = <p className="text-sm text-muted-foreground">{t("certifiedVolume.choose")}</p>;
  } else {
    body = (
      <BalanceTable
        period={period}
        split={property}
        only={option.value}
        columns={VOLUMES}
        empty={t("certifiedVolume.empty")}
      />
    );
  }
  return (
    <Report
      title={t("certifiedVolume.title")}
      description={t("certifiedVolume.description")}
      actions={
        properties.length > 0 && (
          <>
            <Choice
              label={t("certifiedVolume.property")}
              none={t("certifiedVolume.chooseProperty")}
              value={property ? propertyId : NONE}
              onChange={(next) => {
                setPropertyId(next);
                setOptionValue(NONE);
              }}
              choices={propertyChoices(properties)}
            />
            {property && (
              <Choice
                label={t("certifiedVolume.option")}
                none={t("certifiedVolume.chooseOption")}
                value={option ? optionValue : NONE}
                onChange={setOptionValue}
                choices={property.options ?? []}
              />
            )}
          </>
        )
      }
    >
      {body}
    </Report>
  );
}
