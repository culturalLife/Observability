import { QueryClient } from "@tanstack/react-query";

import { ApiError } from "@/api/client";

const MAX_RETRIES = 3;

/**
 * A 4xx answer (not signed in, not permitted, not found) stays the same when we ask again at once,
 * so only network and server errors are tried again.
 */
export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
  return failureCount < MAX_RETRIES;
}

export function createQueryClient(): QueryClient {
  return new QueryClient({ defaultOptions: { queries: { retry: shouldRetry } } });
}
