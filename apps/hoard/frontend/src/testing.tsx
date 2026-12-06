import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory, RouterProvider } from "@tanstack/react-router";
import { render, screen } from "@testing-library/react";
import { AxiosError, type AxiosResponse, type InternalAxiosRequestConfig } from "axios";
import { vi } from "vitest";

import type { JobRead, Me, Place } from "@/api/generated/hoard.schemas";
import { apiClient } from "@/api/mutator";
import { createAppRouter } from "@/router";

/** Who `/auth/me` says is signed in: a member opening Hoard in an initiative. */
export const signedIn = (overrides: Partial<Me> = {}): Me => ({
  member_ref: "member-ref",
  community_ref: "community-ref",
  initiative_id: 7,
  page: "stock",
  admin: false,
  permissions: ["use"],
  theme: "light",
  locale: "en",
  read_only: false,
  plan: "standard",
  ...overrides,
});

/** Where a sign-in at Hoard's own address reaches: one community as a whole
 *  and an initiative in it, and an initiative in another. */
export const reach = (): Place[] => [
  {
    organization_id: 1,
    community_name: "Riverside",
    initiative_id: 7,
    initiative_name: "Blending",
  },
  { organization_id: 1, community_name: "Riverside", initiative_id: null, initiative_name: null },
  { organization_id: 2, community_name: "Hilltop", initiative_id: 3, initiative_name: "Packing" },
];

/** A job as `GET /jobs/{id}` reads it: an export, queued. */
export const buildJob = (overrides: Partial<JobRead> = {}): JobRead => ({
  id: 5,
  kind: "export",
  started_by: "member-ref",
  args: {},
  state: "queued",
  step: null,
  done: null,
  total: null,
  attempts: 0,
  error: null,
  result: null,
  file_name: null,
  created_at: "2026-11-15T09:00:00Z",
  finished_at: null,
  ...overrides,
});

export interface Answer {
  status: number;
  data?: unknown;
}

/** Answers Hoard's API by `"<METHOD> <path>"` (without the query); returns the
 *  requests it was asked. */
export function answerApi(answers: Record<string, Answer>): InternalAxiosRequestConfig[] {
  const asked: InternalAxiosRequestConfig[] = [];
  apiClient.defaults.adapter = async (config) => {
    asked.push(config);
    const { status, data } = answers[`${config.method?.toUpperCase()} ${config.url}`] ?? {
      status: 404,
    };
    const response: AxiosResponse = { data, status, statusText: "", headers: {}, config };
    if (status >= 400) throw new AxiosError("refused", undefined, config, null, response);
    return response;
  };
  return asked;
}

/** Opens Hoard at `path`. Each opening has a cache of its own, and a failed
 *  read is not tried again. */
export function openPageAt(path: string) {
  const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queries}>
      <RouterProvider router={createAppRouter(createMemoryHistory({ initialEntries: [path] }))} />
    </QueryClientProvider>
  );
}

/** Opens Hoard at `path`, framed in Initiative, and waits until it asks for the handoff. */
export async function openPage(path: string) {
  openPageAt(path);
  await screen.findByText("Connecting to Initiative…");
}

/** A browser whose camera reads `label`, so the Scan buttons are drawn
 *  (`@seneschal/app/scan`) and a scan reads it. */
export function cameraReads(label: string) {
  vi.stubGlobal(
    "BarcodeDetector",
    class {
      detect = async () => [{ rawValue: label }];
    }
  );
  vi.stubGlobal("navigator", {
    ...navigator,
    mediaDevices: { getUserMedia: vi.fn(async () => ({ getTracks: () => [] })) },
  });
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
}

/** Sends Initiative's handoff, as its plug-in page does. */
export const sendHandoff = (fields: Record<string, unknown> = {}) =>
  post({ type: "initiative-plugin:handoff", handoff_token: "handoff", locale: "en", ...fields });

/** A message from Initiative. */
export const post = (data: Record<string, unknown>) =>
  window.dispatchEvent(new MessageEvent("message", { data }));

/** Opens Hoard at `path` with the session `/auth/me` gives, answering the
 *  page's other calls from `answers`; returns the requests it was asked. */
export async function openSignedIn(
  path: string,
  me: Me = signedIn(),
  answers: Record<string, Answer> = {}
) {
  const asked = answerApi({
    "POST /api/v1/auth/handoff/exchange": { status: 200, data: me },
    "GET /api/v1/auth/me": { status: 200, data: me },
    ...answers,
  });
  await openPage(path);
  sendHandoff();
  return asked;
}
