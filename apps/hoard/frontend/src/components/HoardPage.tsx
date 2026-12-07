import { Lock } from "lucide-react";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { SearchField } from "@/features/search/SearchField";
import { IndustryPicker } from "@/features/setups/IndustryPicker";
import { useSession } from "@/session";
import { Alert, AlertDescription, AlertTitle } from "@/ui/alert";
import { cn } from "@/ui/lib/utils";

/** One of Hoard's pages: its title, for screen readers alone since
 *  Initiative's tabs already show it, the search field, a notice while Hoard
 *  is read-only, the question of which kind of business this is the first
 *  time Hoard is opened, and what the page holds.
 *
 *  A page with sections (`nav`) lists them in a column beside it once there
 *  is room, under the search field; otherwise both stand above it. What the
 *  page holds is laid out by its own width, not the screen's. */
export function HoardPage({
  title,
  nav,
  children,
}: {
  title: string;
  nav?: ReactNode;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const { read_only } = useSession();
  return (
    // Room at the foot of the page, so what it ends with scrolls clear of the
    // buttons Initiative floats over the frame's bottom corner.
    <div
      className={cn(
        "flex min-h-full flex-col gap-4 p-4 pb-24 sm:p-6 sm:pb-24",
        nav && "canvas-md:flex-row canvas-md:items-start canvas-md:gap-8"
      )}
    >
      <h1 className="sr-only">{title}</h1>
      {/* Above what the page holds, whose tables keep their headers at z-10,
          so the search field's suggestions open over them. */}
      <div
        className={cn(
          "relative z-30 flex flex-col gap-4",
          nav && "canvas-md:sticky canvas-md:top-6 canvas-md:w-52 canvas-md:shrink-0"
        )}
      >
        <SearchField />
        {nav}
      </div>
      <div className="@container flex min-w-0 flex-1 flex-col gap-4">
        {read_only && (
          <Alert>
            <Lock aria-hidden />
            <AlertTitle>{t("readOnly.title")}</AlertTitle>
            <AlertDescription>{t("readOnly.body")}</AlertDescription>
          </Alert>
        )}
        <IndustryPicker />
        {children}
      </div>
    </div>
  );
}
