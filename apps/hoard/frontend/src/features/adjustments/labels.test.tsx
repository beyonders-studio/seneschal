import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it } from "vitest";

import "@/i18n";
import { useMovementLabels } from "@/features/adjustments/labels";
import { answerApi } from "@/testing";

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    {children}
  </QueryClientProvider>
);

describe("useMovementLabels", () => {
  // A table's cells are drawn again from scratch whenever its columns change,
  // and its columns are made from these labels.
  it("answers the same labels from one render to the next", async () => {
    answerApi({
      "GET /api/v1/settings/locations": {
        status: 200,
        data: { items: [{ id: 1, name: "Shop", main: true, contact_id: null }] },
      },
    });

    const { result, rerender } = renderHook(() => useMovementLabels(), { wrapper });
    await waitFor(() => expect(result.current.location(1)).toBe("Shop"));
    const first = result.current;
    rerender();

    expect(result.current).toBe(first);
    expect(result.current.location).toBe(first.location);
  });
});
