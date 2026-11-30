import {
  type AppIdentity,
  type BarPages,
  SessionGate as SharedSessionGate,
} from "@seneschal/app/session";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { apiClient } from "@/api/mutator";
import { useFeatures } from "@/lib/features";

export { useSession } from "@seneschal/app/session";

/** Hoard, as its session knows it: in Initiative's frame, at its own address,
 *  and as its phone app. */
export const HOARD: AppIdentity = {
  id: "hoard",
  name: "Hoard",
  version: import.meta.env.VITE_APP_VERSION,
  client: apiClient,
  phone: {
    scheme: "hoard",
    cloudOrigin: "https://hoard.initiativetasks.com",
    appsUrl: "https://github.com/beyonders-studio/seneschal/releases",
  },
};

/** The pages Hoard's bar lists outside Initiative's frame, leaving out
 *  Production while the organization doesn't make things and Orders while it
 *  doesn't sell them. */
function useHoardPages(): BarPages {
  const { t } = useTranslation();
  const { making, selling } = useFeatures();
  return {
    initiative: [
      { to: "/stock", label: t("stock.title") },
      ...(making ? [{ to: "/production", label: t("production.title") }] : []),
      ...(selling ? [{ to: "/orders", label: t("orders.title") }] : []),
      { to: "/reports", label: t("reports.title") },
    ],
    community: [{ to: "/settings", label: t("settings.title") }],
  };
}

/** Starts Hoard's session, then shows the page (`@seneschal/app/session`). */
export function SessionGate({ children }: { children: ReactNode }) {
  return (
    <SharedSessionGate app={HOARD} usePages={useHoardPages}>
      {children}
    </SharedSessionGate>
  );
}
