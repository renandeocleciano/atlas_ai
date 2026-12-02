"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import type { TraceEvent } from "@/lib/api/types";

const BATCH = 1000;

/**
 * Trace events, fetched incrementally: each poll asks only for events after the last seq already
 * held, and appends them. Polls every 2 s while the investigation is live.
 */
export function useTrace(id: string, live: boolean) {
  const queryClient = useQueryClient();
  const key = ["trace", id] as const;
  return useQuery({
    queryKey: key,
    queryFn: async () => {
      let events = queryClient.getQueryData<TraceEvent[]>(key) ?? [];
      for (;;) {
        const after = events.length ? events[events.length - 1].seq : 0;
        const batch = await api.trace(id, after, BATCH);
        if (batch.length) events = [...events, ...batch];
        if (batch.length < BATCH) return events;
      }
    },
    refetchInterval: live ? 2_000 : false,
    staleTime: live ? 0 : 30_000,
  });
}
