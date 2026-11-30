import { useTranslation } from "react-i18next";

import { CategoryKind } from "@/api/generated/hoard.schemas";
import { useReadSettings } from "@/api/generated/settings/settings";
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from "@/ui/empty";

/** What an organization may turn on or off in Settings (the backend's `Feature`). */
export type Feature = "making" | "selling" | "kits";

/**
 * What the organization is for: whether it makes things (bases, recipes and
 * runs) and sells things (products, orders and stores), each on until an
 * admin turns it off, and while Settings loads; and whether it records what
 * is used up by kit, off until an admin turns it on.
 */
export function useFeatures(): Record<Feature, boolean> {
  const settings = useReadSettings().data;
  return {
    making: settings?.making !== false,
    selling: settings?.selling !== false,
    kits: settings?.kits === true,
  };
}

/** What a page that is turned off shows: why, and who turns it back on. */
export function FeatureOff({ feature }: { feature: Feature }) {
  const { t } = useTranslation();
  return (
    <Empty>
      <EmptyHeader>
        <EmptyTitle>{t(`features.${feature}.offTitle`)}</EmptyTitle>
        <EmptyDescription>{t(`features.${feature}.offBody`)}</EmptyDescription>
      </EmptyHeader>
    </Empty>
  );
}

/** The kinds of record an organization keeps: bases only while it makes
 *  things, products only while it sells them. */
export function useKinds(): CategoryKind[] {
  const { making, selling } = useFeatures();
  return Object.values(CategoryKind).filter(
    (kind) => (kind !== CategoryKind.base || making) && (kind !== CategoryKind.product || selling)
  );
}
