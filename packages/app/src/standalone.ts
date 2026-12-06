/**
 * An app at its own address: nobody frames it, so the reader signs in with
 * their Initiative account (Sign in with Initiative), and their session is
 * renewed from the renewal the backend keeps in a cookie of its own. The
 * sign-in reaches every place the reader may open the app in, and the session
 * is open in one of them at a time, which the reader picks.
 *
 * A renewal is spent once, and one presented again ends the whole sign-in.
 * So renewing, and opening the session in another place, happens one at a
 * time across every tab of the app the reader has open
 * (the Web Locks API), and a tab that waited first looks whether another tab
 * already renewed: their cookies are the same.
 */

import { type AxiosInstance, type InternalAxiosRequestConfig, isAxiosError } from "axios";

import { auth, type Me, type Place, type PlacePick, type SignedIn } from "./auth";
import { browser } from "./browser";

const SIGN_IN = "/api/v1/auth/sign-in/start";
const AUTH = "/api/v1/auth/";
const LOCK = "seneschal:session:renew";
const SIGN_IN_ERROR = "sign_in_error";

const unauthorized = (error: unknown) => isAxiosError(error) && error.response?.status === 401;

/** Runs `work` while no other tab of the app renews. */
const oneAtATime = <T>(work: () => Promise<T>): Promise<T> =>
  typeof navigator !== "undefined" && navigator.locks
    ? navigator.locks.request(LOCK, work)
    : work();

/** Where the reader stands: as a renewal answered, or as the session still
 *  open says, which names no places (null). */
export interface Standing {
  me: Me | null;
  places: Place[] | null;
}

/** Spend the renewal with `renewal`: null when the reader must sign in again. */
async function spend(renewal: () => Promise<SignedIn>): Promise<SignedIn | null> {
  try {
    return await renewal();
  } catch (error) {
    if (unauthorized(error)) return null;
    throw error;
  }
}

let renewing: Promise<Standing | null> | null = null;

/**
 * Where the reader stands, renewing the session when it has ended. Null when
 * the reader must sign in again; throws when the app or Initiative couldn't
 * answer, which leaves the sign-in as it was.
 */
export function renewSession(): Promise<Standing | null> {
  renewing ??= oneAtATime(async () => {
    try {
      return { me: await auth.readMe(), places: null };
    } catch (error) {
      if (!unauthorized(error)) throw error;
    }
    return spend(auth.refresh);
  }).finally(() => {
    renewing = null;
  });
  return renewing;
}

/**
 * Spend the renewal for a session in `place`, or in the place it keeps open,
 * and learn every place the reader may open the app in. Null when the reader
 * must sign in again; throws as {@link renewSession} does.
 */
export const renew = (place?: PlacePick): Promise<SignedIn | null> =>
  oneAtATime(() => spend(() => (place ? auth.place(place) : auth.refresh())));

/** This page's address on the app's site. */
export const here = () => `${window.location.pathname}${window.location.search}`;

/** Where the reader signs in, to come back to `next` (this page, by default). */
export const signInAddress = (next = here()) => `${SIGN_IN}?${new URLSearchParams({ next })}`;

/** Send the reader to Initiative to sign in, and back here after. */
export const goToSignIn = (next?: string) => browser.go(signInAddress(next));

/**
 * Why the reader just failed to sign in, which the backend puts in the
 * address it sends them back to; null when they didn't.
 */
export const signInError = (): string | null =>
  new URL(window.location.href).searchParams.get(SIGN_IN_ERROR);

/** Take why out of the address, so a reload doesn't say it again. */
export function forgetSignInError(): void {
  const address = new URL(window.location.href);
  if (!address.searchParams.has(SIGN_IN_ERROR)) return;
  address.searchParams.delete(SIGN_IN_ERROR);
  window.history.replaceState(window.history.state, "", address);
}

type Retried = InternalAxiosRequestConfig & { _renewed?: boolean };

/**
 * Renew once when a call finds the session ended, then make the call again.
 * `renew` answers whether it renewed. Returns the undo.
 */
export function retryWhenRenewed(client: AxiosInstance, renew: () => Promise<boolean>): () => void {
  const id = client.interceptors.response.use(undefined, async (error: unknown) => {
    const config = isAxiosError(error) ? (error.config as Retried | undefined) : undefined;
    if (!unauthorized(error) || !config || config._renewed || config.url?.startsWith(AUTH)) {
      throw error;
    }
    if (!(await renew())) throw error;
    return client({ ...config, _renewed: true } as Retried);
  });
  return () => client.interceptors.response.eject(id);
}
