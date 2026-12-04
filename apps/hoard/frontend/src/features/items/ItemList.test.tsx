import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { usePaging } from "@/features/items/ItemList";
import { host } from "@/ui/host";

describe("usePaging", () => {
  it("opens a list at the size last chosen for its kind, from the first page", () => {
    const chosen = renderHook(() => usePaging("chosen"));
    expect(chosen.result.current.params).toEqual({ offset: 0, limit: 20 });
    act(() => chosen.result.current.setPage(3));
    act(() => chosen.result.current.setSize(50));
    expect(chosen.result.current.params).toEqual({ offset: 0, limit: 50 });

    expect(renderHook(() => usePaging("chosen")).result.current.size).toBe(50);
    expect(renderHook(() => usePaging("other", 10)).result.current.size).toBe(10);
  });

  it("opens at its first size when what is kept isn't a size", () => {
    host.storage.setItem("hoard.pageSize.odd", "5000");
    expect(renderHook(() => usePaging("odd")).result.current.size).toBe(20);
  });
});
