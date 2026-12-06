import { Loader2 } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/ui/command";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/ui/dialog";
import { host } from "@/ui/host";
import { StatusMessage } from "@/ui/status-message";

import type { Place } from "./auth";
import { useAppIdentity, useOwnSession } from "./session";

/** A page the bar lists: where it is, and its name as people read it. */
export interface BarPage {
  to: string;
  label: string;
}

/**
 * Every place the reader may open the app in, by community: the community as
 * a whole, when it is one of them, then its initiatives.
 */
export function PlaceList({ places, onPick }: { places: Place[]; onPick: (place: Place) => void }) {
  const { t } = useTranslation("app");
  const communities = new Map<number, Place[]>();
  for (const place of places) {
    const community = communities.get(place.organization_id) ?? [];
    if (place.initiative_id === null) community.unshift(place);
    else community.push(place);
    communities.set(place.organization_id, community);
  }
  return (
    <Command className="max-w-sm border text-left">
      <CommandInput placeholder={t("session.findPlace")} />
      <CommandList>
        <CommandEmpty>{t("session.noPlaceFound")}</CommandEmpty>
        {[...communities].map(([id, community]) => (
          <CommandGroup key={id} heading={community[0].community_name}>
            {community.map((place) => {
              const name =
                place.initiative_id === null
                  ? t("session.wholeCommunity")
                  : (place.initiative_name ?? "");
              const value = `${id}:${place.initiative_id}`;
              return (
                <CommandItem
                  key={value}
                  value={value}
                  keywords={[name, community[0].community_name ?? ""]}
                  onSelect={() => onPick(place)}
                >
                  {name}
                </CommandItem>
              );
            })}
          </CommandGroup>
        ))}
      </CommandList>
    </Command>
  );
}

/**
 * What Initiative's frame gives an app's pages, outside it: the app's pages,
 * a way to open the app in another place, and signing out. The session is
 * open in one place at a time, an initiative or the community, and switching
 * opens it in another place the sign-in reaches.
 */
export function StandaloneBar({ pages }: { pages: BarPage[] }) {
  const { t } = useTranslation("app");
  const app = useAppIdentity();
  const own = useOwnSession();
  const [leaving, setLeaving] = useState(false);
  const [switching, setSwitching] = useState(false);
  const [unreachable, setUnreachable] = useState(false);
  const { Link } = host;

  return (
    <header className="flex flex-wrap items-center gap-2 border-b px-4 py-2 pt-[max(0.5rem,env(safe-area-inset-top))] sm:px-6">
      <nav
        aria-label={t("session.pages", { app: app.name })}
        className="flex min-w-0 flex-1 gap-1 overflow-x-auto"
      >
        {pages.map(({ to, label }) => (
          <Button key={to} asChild variant="ghost" size="sm">
            <Link to={to}>{label}</Link>
          </Button>
        ))}
      </nav>
      {own && (
        <div className="flex gap-1">
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setSwitching(true);
              setUnreachable(false);
              if (!own.places) own.learnPlaces().catch(() => setUnreachable(true));
            }}
          >
            {t("session.switchPlace")}
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={leaving}
            onClick={() => {
              setLeaving(true);
              void own.signOut().finally(() => setLeaving(false));
            }}
          >
            {t("session.signOut")}
          </Button>
          <Dialog open={switching} onOpenChange={setSwitching}>
            <DialogContent aria-describedby={undefined}>
              <DialogHeader>
                <DialogTitle>{t("session.switchPlace")}</DialogTitle>
              </DialogHeader>
              {own.places ? (
                <PlaceList places={own.places} onPick={own.openPlace} />
              ) : (
                <StatusMessage
                  icon={unreachable ? undefined : <Loader2 className="animate-spin" />}
                  title={t(unreachable ? "errors.INITIATIVE_UNAVAILABLE" : "session.connecting", {
                    app: app.name,
                  })}
                />
              )}
            </DialogContent>
          </Dialog>
        </div>
      )}
    </header>
  );
}
