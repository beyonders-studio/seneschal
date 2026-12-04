import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import { numberFormat } from "@/ui/lib/intl";

/** How a quantity is shown: to two places at most, and a whole one without
 *  any. Hoard keeps six places; a reader needs no more than two. */
export const QUANTITY_SHOWN: Intl.NumberFormatOptions = { maximumFractionDigits: 2 };

/** Formats a quantity, an exact decimal as the API sends it, in the reader's language. */
export function useQuantity(): (amount: string) => string {
  const locale = useTranslation().i18n.resolvedLanguage;
  return useMemo(() => {
    const format = numberFormat(locale, QUANTITY_SHOWN);
    return (amount) => format.format(amount as Intl.StringNumericLiteral);
  }, [locale]);
}

/** Whether `onHand` is at or below a low-stock limit, when there is one. */
export const isLow = (onHand: string, limit: string | null): boolean =>
  limit !== null && Number(onHand) <= Number(limit);

/** How an edit field writes an amount: as the API reads it, to two places. */
const IN_FIELD = numberFormat("en", {
  maximumFractionDigits: 2,
  useGrouping: false,
  signDisplay: "negative",
});

/** A stored amount, an exact decimal as the API sends it, as an edit field
 *  opens with it: to two places at most, and blank when there is none. */
export const inField = (stored: string | null | undefined): string =>
  stored ? IN_FIELD.format(stored as Intl.StringNumericLiteral) : "";

/** What an edit field that opened with `stored` saves: `stored` itself while
 *  the field still shows what it opened with, so a field opened rounded and
 *  left alone keeps every place Hoard holds; otherwise what was typed. */
export const fromField = (text: string, stored: string | null | undefined): string =>
  stored != null && text === inField(stored) ? stored : text;

/** What was typed in a field that may be left blank, for the API: null when it was. */
export const orNull = (text: string): string | null => text.trim() || null;

/** Formats a ratio, or anything read beside one, as a quantity is. */
export const useRatio = useQuantity;

/** Formats a share the API sends as a percentage, such as "60.00", as one. */
export function useShare(): (percent: string) => string {
  const locale = useTranslation().i18n.resolvedLanguage;
  return useMemo(() => {
    const format = numberFormat(locale, { style: "percent", maximumFractionDigits: 2 });
    return (percent) => format.format(Number(percent) / 100);
  }, [locale]);
}
