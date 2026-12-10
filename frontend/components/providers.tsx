"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useEffect, useState, type ReactNode } from "react";
import { ApiError, apiClient } from "@/lib/api-client";

const NON_RETRYABLE_STATUSES = new Set([400, 401, 403, 404, 422]);

/** Create a configured TanStack QueryClient with API error retry rules. */
export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        refetchOnWindowFocus: false,
        retry: (failureCount, error) => {
          if (error instanceof ApiError && NON_RETRYABLE_STATUSES.has(error.status)) {
            return false;
          }
          return failureCount < 1;
        },
      },
      mutations: {
        retry: false,
      },
    },
  });
}

/** Client-side application providers including TanStack React Query. */
export function Providers({ children }: { children: ReactNode }) {
  const [queryClient] = useState(() => createQueryClient());

  useEffect(() => {
    apiClient.setOnAuthFailure(() => {
      queryClient.clear();
    });
    return () => {
      apiClient.setOnAuthFailure(undefined);
    };
  }, [queryClient]);

  return (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
}
