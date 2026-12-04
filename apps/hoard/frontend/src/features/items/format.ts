import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import { numberFormat } from "@/ui/lib/intl";

/** How a quantity is shown: to two places, or to three figures where that
 *  says more, so a small amount isn't shown as none. Hoard keeps six places;
 *  a reader counting stock needs no more than this. */
export const QUANTITY_SHOWN: Intl.NumberFormatOptions = {
  maximumFractionDigits: 2,
  maximumSignificantDigits: 3,
  roundingPriority: "morePrecision",
};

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

/** What was typed in a field that may be left blank, for the API: null when it was. */
export const orNull = (text: string): string | null => text.trim() || null;

/** Formats a ratio, or anything read beside one, to two places at most. */
export function useRatio(): (amount: string) => string {
  const locale = useTranslation().i18n.resolvedLanguage;
  return useMemo(() => {
    const format = numberFormat(locale, { maximumFractionDigits: 2 });
    return (amount) => format.format(amount as Intl.StringNumericLiteral);
  }, [locale]);
}

/** Formats a share the API sends as a percentage, such as "60.00", as one. */
export function useShare(): (percent: string) => string {
  const locale = useTranslation().i18n.resolvedLanguage;
  return useMemo(() => {
    const format = numberFormat(locale, { style: "percent", maximumFractionDigits: 2 });
    return (percent) => format.format(Number(percent) / 100);
  }, [locale]);
}
