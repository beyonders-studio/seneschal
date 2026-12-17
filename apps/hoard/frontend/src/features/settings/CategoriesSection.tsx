import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import {
  CategoryKind,
  LotScan,
  Picking,
  type SettingsCategoryRead,
} from "@/api/generated/hoard.schemas";
import {
  createSettingsCategory,
  deleteSettingsCategory,
  getListSettingsCategoriesQueryKey,
  updateSettingsCategory,
  useListSettingsCategories,
  useReadSettings,
} from "@/api/generated/settings/settings";
import { NamedList } from "@/features/settings/NamedList";
import { useSettingsNames } from "@/features/settings/names";
import { SettingChoice } from "@/features/settings/SettingChoice";
import { SettingsSection } from "@/features/settings/SettingsSection";
import { errorMessage } from "@/lib/errors";
import { useKinds } from "@/lib/features";

/** The value that stands for no default type, which a select item cannot carry as empty. */
const NO_TYPE = "none";
/** The value that stands for taking the organization's warning days. */
const OWN_DAYS = "organization";
/** The warning days a category is offered, beside the organization's. */
const WARN_DAYS = [0, 7, 14, 30, 60, 90, 180, 365];

/** The categories materials, bases and products are sorted into, each kind
 *  its own, with which of each one's lots goes first, the type a record made
 *  in it takes, and how many days before its items' lots expire they are
 *  flagged. */
export function CategoriesSection() {
  const { t } = useTranslation(["catalog", "holds"]);
  const categories = useListSettingsCategories().data?.items;
  const { typesOf } = useSettingsNames();
  const settings = useReadSettings().data;
  const kinds = useKinds();
  const queryKey = getListSettingsCategoriesQueryKey();
  const warnChoices = (held: number | null) => [
    {
      value: OWN_DAYS,
      label: t("settings.categories.organizationWarnDays", { count: settings?.warn_days ?? 30 }),
    },
    ...[...new Set([...WARN_DAYS, ...(held === null ? [] : [held])])]
      .sort((one, other) => one - other)
      .map((days) => ({
        value: String(days),
        label:
          days === 0
            ? t("settings.categories.warnOnceExpired")
            : t("items.warnDaysValue", { count: days }),
      })),
  ];
  const picking = (category: SettingsCategoryRead) => (
    <SettingChoice
      label={t("holds:picking.label", { name: category.name })}
      value={category.picking}
      choices={Object.values(Picking).map((rule) => ({
        value: rule,
        label: t(`holds:picking.rules.${rule}`),
      }))}
      save={(rule) => updateSettingsCategory(category.id, { picking: rule })}
      queryKey={queryKey}
      failed={(error) => errorMessage(error, t, "holds:picking.failed")}
    />
  );
  const lotScan = (category: SettingsCategoryRead) => (
    <SettingChoice
      label={t("holds:lotScan.label", { name: category.name })}
      value={category.lot_scan}
      choices={Object.values(LotScan).map((rule) => ({
        value: rule,
        label: t(`holds:lotScan.rules.${rule}`),
      }))}
      save={(rule) => updateSettingsCategory(category.id, { lot_scan: rule })}
      queryKey={queryKey}
      failed={(error) => errorMessage(error, t, "holds:lotScan.failed")}
    />
  );
  const defaultType = (category: SettingsCategoryRead) => (
    <SettingChoice
      label={t("settings.categories.defaultType", { name: category.name })}
      value={category.default_type_id === null ? NO_TYPE : String(category.default_type_id)}
      choices={[
        { value: NO_TYPE, label: t("settings.categories.noDefaultType") },
        ...typesOf(category.kind).map((type) => ({ value: String(type.id), label: type.name })),
      ]}
      save={(chosen) =>
        updateSettingsCategory(category.id, {
          default_type_id: chosen === NO_TYPE ? null : Number(chosen),
        })
      }
      queryKey={queryKey}
      failed={(error) => errorMessage(error, t, "settings.saveFailed")}
    />
  );
  const warnDays = (category: SettingsCategoryRead) => (
    <SettingChoice
      label={t("settings.categories.warnDays", { name: category.name })}
      value={category.warn_days === null ? OWN_DAYS : String(category.warn_days)}
      choices={warnChoices(category.warn_days)}
      save={(chosen) =>
        updateSettingsCategory(category.id, {
          warn_days: chosen === OWN_DAYS ? null : Number(chosen),
        })
      }
      queryKey={queryKey}
      failed={(error) => errorMessage(error, t, "settings.saveFailed")}
    />
  );
  const needsSds = (category: SettingsCategoryRead) => (
    <SettingChoice
      label={t("settings.categories.needsSds", { name: category.name })}
      value={category.needs_sds ? "yes" : "no"}
      choices={[
        { value: "no", label: t("settings.categories.sdsNo") },
        { value: "yes", label: t("settings.categories.sdsYes") },
      ]}
      save={(chosen) => updateSettingsCategory(category.id, { needs_sds: chosen === "yes" })}
      queryKey={queryKey}
      failed={(error) => errorMessage(error, t, "settings.saveFailed")}
    />
  );
  const column = (id: string, cell: (category: SettingsCategoryRead) => ReactNode) => ({
    id,
    header: t(`settings.categories.columns.${id}`),
    cell,
  });
  const columns = (kind: CategoryKind) => [
    column("picking", picking),
    column("lotScan", lotScan),
    column("defaultType", defaultType),
    column("warnDays", warnDays),
    ...(kind === CategoryKind.material ? [column("needsSds", needsSds)] : []),
  ];
  return (
    <SettingsSection
      id="categories"
      title={t("settings.categories.title")}
      description={
        <div className="flex flex-col gap-1">
          <p>{t("holds:picking.hint")}</p>
          <p>{t("holds:lotScan.hint")}</p>
          <p>{t("settings.categories.typeHint")}</p>
          <p>{t("settings.categories.warnHint")}</p>
        </div>
      }
      tables
    >
      {kinds.map((kind) => (
        <div key={kind} className="flex flex-col gap-2">
          <h3 className="text-sm font-medium">{t(`settings.categories.${kind}`)}</h3>
          <NamedList
            words={`categories.${kind}s`}
            items={categories?.filter((category) => category.kind === kind)}
            queryKey={queryKey}
            add={(name) => createSettingsCategory({ kind, name })}
            rename={(category, name) => updateSettingsCategory(category.id, { name })}
            remove={(category) => deleteSettingsCategory(category.id)}
            columns={columns(kind)}
          />
        </div>
      ))}
    </SettingsSection>
  );
}
