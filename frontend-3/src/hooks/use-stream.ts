import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/api/client";
import type { ChatCompletionEvent } from "@/types/observability";

/**
 * Polls POST /api/events/search. While `enabled` is false polling pauses but the
 * last fetched page stays on screen.
 */
export function useEventStream(enabled = true, intervalMs = 3000, environment?: string) {
  const query = useQuery({
    queryKey: ["events", "stream", environment ?? "all"],
    queryFn: () => api.searchEvents({ page_size: 50, ...(environment ? { environment } : {}) }),
    refetchInterval: enabled ? intervalMs : false,
    staleTime: intervalMs,
    retry: 1,
  });

  const events = (query.data?.events ?? []) as unknown as ChatCompletionEvent[];

  // Flash only rows that arrive after the first page has been shown.
  const headId = events[0]?.event_id ?? null;
  const prevHead = useRef<string | null>(null);
  const [newestId, setNewestId] = useState<string | null>(null);
  useEffect(() => {
    if (prevHead.current && headId && headId !== prevHead.current) setNewestId(headId);
    prevHead.current = headId;
  }, [headId]);

  return {
    events,
    newestId,
    isLoading: query.isLoading,
    isError: query.isError,
    error: query.error as Error | null,
  };
}
