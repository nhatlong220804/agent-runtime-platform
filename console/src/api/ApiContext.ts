import { createContext, useContext } from "react";

import type { ApiClient } from "./client";

export const ApiContext = createContext<ApiClient | null>(null);

export function useApiClient(): ApiClient {
  const client = useContext(ApiContext);
  if (client === null) {
    throw new Error("ApiClient is not configured.");
  }
  return client;
}
