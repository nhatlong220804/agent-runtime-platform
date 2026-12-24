import { ApiError } from "../api/client";

export interface DescribedError {
  code: string;
  message: string;
  status: number;
}

export function describeApiError(error: unknown, fallbackMessage: string): DescribedError {
  if (error instanceof ApiError) {
    return { code: error.code, message: error.message, status: error.status };
  }
  return { code: "unknown_error", message: fallbackMessage, status: 0 };
}
