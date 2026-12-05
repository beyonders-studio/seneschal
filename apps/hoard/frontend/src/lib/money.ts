import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import { useReadSettings } from "@/api/generated/settings/settings";
import { numberFormat } from "@/ui/lib/intl";

/** The most places money is shown to. */
const PLACES = 2;

/**
 * `amount`, an exact decimal as the API sends it, as money in `currency` (an
 * ISO 4217 code) for `locale`. A total keeps the currency's own places; an
 * `exact` amount, such as a unit cost, shows up to two even where the
 * currency has none. A whole amount shows no places.
 */
export const formatMoney = (
  amount: string,
  currency: string,
  locale?: string,
  { exact = false }: { exact?: boolean } = {}
): string =>
  numberFormat(locale, {
    style: "currency",
    currency,
    trailingZeroDisplay: "stripIfInteger",
    ...(exact ? { maximumFractionDigits: PLACES } : {}),
  }).format(amount as Intl.StringNumericLiteral);

/**
 * Formats money in the organization's currency, in the reader's language.
 * Until the currency is read, an amount shows as a plain number.
 */
export function useMoney(): (amount: string, options?: { exact?: boolean }) => string {
  const locale = useTranslation().i18n.resolvedLanguage;
  const currency = useReadSettings().data?.currency;
  return useCallback(
    (amount, options) =>
      currency
        ? formatMoney(amount, currency, locale, options)
        : numberFormat(locale, { maximumFractionDigits: PLACES }).format(
            amount as Intl.StringNumericLiteral
          ),
    [currency, locale]
  );
}

/**
 * How many places the organization's currency is written to, such as 2 for
 * dollars and 0 for yen: 2 until the currency is read.
 */
export function useCurrencyPlaces(): number {
  const currency = useReadSettings().data?.currency;
  if (!currency) return 2;
  return (
    numberFormat(undefined, { style: "currency", currency }).resolvedOptions()
      .maximumFractionDigits ?? 2
  );
}
