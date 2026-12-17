import { useQueries } from "@tanstack/react-query";
import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import type { ItemListMemberName, MemberName } from "@/api/generated/hoard.schemas";
import {
  getListMemberNamesQueryOptions,
  listMemberNames,
  searchMemberNames,
} from "@/api/generated/members/members";
import type { Member, SearchMembers } from "@/ui/member-picker";

/** The most references one lookup names (the API's bound). */
const PER_LOOKUP = 100;
/** How long a name is used before it is asked for again. */
const NAMES_FRESH_MS = 5 * 60_000;

/**
 * Names for the members `refs` name, as Hoard's records keep them: by
 * Initiative's reference for each, or null for Hoard itself. Answers a
 * function giving each one's name: the name they go by in the community, "former
 * member" for a reference that no longer names anyone, "Hoard" for null, and
 * "a member" when Initiative could not be asked. Blank while names load.
 */
export function useMemberNames(
  refs: ReadonlyArray<string | null | undefined>
): (ref: string | null | undefined) => string {
  const { t } = useTranslation("connection");
  const wanted = [...new Set(refs.filter((ref): ref is string => !!ref))].sort();
  // Combined by the query itself, so the answer stays the same function until
  // a lookup or the language changes, and a table naming members keeps its cells.
  const combine = useCallback(
    (lookups: { data?: ItemListMemberName; isError: boolean }[]) => {
      const named = new Map<string, MemberName>();
      for (const lookup of lookups)
        for (const member of lookup.data?.items ?? []) named.set(member.member_ref, member);
      const failed = lookups.some((lookup) => lookup.isError);
      return (ref: string | null | undefined) => {
        if (!ref) return t("members.hoard");
        const member = named.get(ref);
        if (member) return member.name ?? t("members.former");
        return failed ? t("members.unknown") : "";
      };
    },
    [t]
  );
  return useQueries({
    queries: Array.from({ length: Math.ceil(wanted.length / PER_LOOKUP) }, (_, index) =>
      getListMemberNamesQueryOptions(
        { member_ref: wanted.slice(index * PER_LOOKUP, (index + 1) * PER_LOOKUP) },
        { query: { staleTime: NAMES_FRESH_MS } }
      )
    ),
    combine,
  });
}

/** Finds the community's members by name, known by the references Hoard keeps. */
export function useSearchMembers(): SearchMembers<string, string> {
  const { t } = useTranslation("connection");
  return useCallback<SearchMembers<string, string>>(
    async (_scope, query) => {
      const { items: named } =
        "search" in query
          ? await searchMemberNames({ search: query.search })
          : query.ids.length
            ? await listMemberNames({ member_ref: query.ids })
            : { items: [] };
      return named.map(({ member_ref, name }): Member<string> => {
        const shown = name ?? t("members.former");
        return { id: member_ref, name: shown, initials: shown.slice(0, 2).toUpperCase() };
      });
    },
    [t]
  );
}
