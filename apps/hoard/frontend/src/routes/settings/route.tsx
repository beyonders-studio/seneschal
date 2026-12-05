import { createFileRoute, Outlet, useLocation } from "@tanstack/react-router";
import { Coins, Database, Library, type LucideIcon, MapPin, Plug, Settings } from "lucide-react";
import { useTranslation } from "react-i18next";

import { HoardPage } from "@/components/HoardPage";
import { SectionNav } from "@/components/SectionNav";
import { useFeatures } from "@/lib/features";

/** Each of Settings' groups, and the page it opens. */
const GROUPS = {
  general: "/settings/general",
  money: "/settings/money",
  catalogue: "/settings/catalogue",
  places: "/settings/places",
  connections: "/settings/connections",
  data: "/settings/data",
} as const;

type Group = keyof typeof GROUPS;

/** Each group's icon. */
const ICONS: Record<Group, LucideIcon> = {
  general: Settings,
  money: Coins,
  catalogue: Library,
  places: MapPin,
  connections: Plug,
  data: Database,
};

/** Settings, opened at community level, which Initiative opens only to the
 *  community's admins: a page for each group of settings. */
export const Route = createFileRoute("/settings")({ component: SettingsPage });

function SettingsPage() {
  const { t } = useTranslation();
  const { selling } = useFeatures();
  const section = useLocation({ select: (location) => location.pathname.split("/")[2] ?? "" });
  // An import is opened from Backup and import, and stays under it.
  const current = section === "import" ? "data" : section;
  // Without stores, the group holds only the tasks.
  const label = (group: Group) =>
    group === "connections" && !selling
      ? t("settings.groups.tasks")
      : t(`settings.groups.${group}`);
  return (
    <HoardPage
      title={t("settings.title")}
      nav={
        <SectionNav
          label={t("settings.tabs")}
          current={current}
          groups={[
            {
              sections: (Object.keys(GROUPS) as Group[]).map((group) => ({
                id: group,
                to: GROUPS[group],
                label: label(group),
                icon: ICONS[group],
              })),
            },
          ]}
        />
      }
    >
      <Outlet />
    </HoardPage>
  );
}
