export interface AuthTokens {
  accessToken: string;
  refreshToken?: string | null;
}

export interface ApiErrorPayload {
  detail?: string;
  error?: {
    code?: string;
    message?: string;
    status_code?: number;
    request_id?: string | null;
    details?: unknown;
  };
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly details: unknown;

  constructor(options: {
    message: string;
    status: number;
    code?: string;
    requestId?: string | null;
    details?: unknown;
  }) {
    super(options.message);
    this.name = "ApiError";
    this.status = options.status;
    this.code = options.code ?? `http_${options.status}`;
    this.requestId = options.requestId ?? null;
    this.details = options.details ?? null;
  }
}

export interface ApiRequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  params?: Record<string, string | number | boolean | undefined | null>;
  skipAuth?: boolean;
  _retried?: boolean;
}

export interface ApiClientConfig {
  baseUrl?: string;
  refreshEndpoint?: string;
  fetchImpl?: typeof fetch;
  storage?: Pick<Storage, "getItem" | "setItem" | "removeItem"> | null;
  onAuthFailure?: () => void;
}

const ACCESS_TOKEN_KEY = "medicore_access_token";
const REFRESH_TOKEN_KEY = "medicore_refresh_token";
export const AUTH_EXPIRED_EVENT = "medicore:auth-expired";

function getDefaultBaseUrl(): string {
  if (typeof process !== "undefined" && process.env?.NEXT_PUBLIC_API_URL) {
    return process.env.NEXT_PUBLIC_API_URL.replace(/\/+$/, "");
  }
  return "/api";
}

function getBrowserStorage(): Pick<
  Storage,
  "getItem" | "setItem" | "removeItem"
> | null {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isBodyInit(value: unknown): value is BodyInit {
  if (typeof value === "string") return true;
  if (typeof FormData !== "undefined" && value instanceof FormData) return true;
  if (typeof URLSearchParams !== "undefined" && value instanceof URLSearchParams) {
    return true;
  }
  if (typeof Blob !== "undefined" && value instanceof Blob) return true;
  if (typeof ArrayBuffer !== "undefined" && value instanceof ArrayBuffer) {
    return true;
  }
  return false;
}

export class ApiClient {
  private readonly baseUrl: string;
  private readonly refreshEndpoint: string;
  private readonly fetchImpl: typeof fetch;
  private readonly storageOverride:
    | Pick<Storage, "getItem" | "setItem" | "removeItem">
    | null
    | undefined;
  private memoryAccessToken: string | null = null;
  private memoryRefreshToken: string | null = null;
  private refreshPromise: Promise<string | null> | null = null;
  private authFailureHandler: (() => void) | undefined;

  constructor(config: ApiClientConfig = {}) {
    this.baseUrl = (config.baseUrl ?? getDefaultBaseUrl()).replace(/\/+$/, "");
    this.refreshEndpoint = config.refreshEndpoint ?? "/v1/auth/refresh";
    this.fetchImpl = config.fetchImpl ?? ((...args) => fetch(...args));
    this.storageOverride = config.storage;
    this.authFailureHandler = config.onAuthFailure;
  }

  private getStorage(): Pick<
    Storage,
    "getItem" | "setItem" | "removeItem"
  > | null {
    if (this.storageOverride !== undefined) {
      return this.storageOverride;
    }
    return getBrowserStorage();
  }

  setOnAuthFailure(handler: (() => void) | undefined): void {
    this.authFailureHandler = handler;
  }

  getAccessToken(): string | null {
    if (this.memoryAccessToken) {
      return this.memoryAccessToken;
    }
    const storage = this.getStorage();
    if (!storage) return null;
    const stored = storage.getItem(ACCESS_TOKEN_KEY);
    if (stored) {
      this.memoryAccessToken = stored;
    }
    return stored;
  }

  getRefreshToken(): string | null {
    if (this.memoryRefreshToken) {
      return this.memoryRefreshToken;
    }
    const storage = this.getStorage();
    if (!storage) return null;
    const stored = storage.getItem(REFRESH_TOKEN_KEY);
    if (stored) {
      this.memoryRefreshToken = stored;
    }
    return stored;
  }

  setAuthTokens(tokens: AuthTokens): void {
    this.memoryAccessToken = tokens.accessToken;
    const storage = this.getStorage();
    if (storage) {
      storage.setItem(ACCESS_TOKEN_KEY, tokens.accessToken);
    }

    if (tokens.refreshToken !== undefined) {
      this.memoryRefreshToken = tokens.refreshToken;
      if (storage) {
        if (tokens.refreshToken) {
          storage.setItem(REFRESH_TOKEN_KEY, tokens.refreshToken);
        } else {
          storage.removeItem(REFRESH_TOKEN_KEY);
        }
      }
    }
  }

  clearAuthTokens(): void {
    this.memoryAccessToken = null;
    this.memoryRefreshToken = null;
    const storage = this.getStorage();
    if (storage) {
      storage.removeItem(ACCESS_TOKEN_KEY);
      storage.removeItem(REFRESH_TOKEN_KEY);
    }
  }

  private notifyAuthFailure(): void {
    this.clearAuthTokens();
    this.authFailureHandler?.();
    if (typeof window !== "undefined" && typeof CustomEvent !== "undefined") {
      window.dispatchEvent(new CustomEvent(AUTH_EXPIRED_EVENT));
    }
  }

  private buildUrl(
    path: string,
    params?: Record<string, string | number | boolean | undefined | null>,
  ): string {
    const normalizedPath = path.startsWith("/") ? path : `/${path}`;
    const url = path.startsWith("http://") || path.startsWith("https://")
      ? path
      : `${this.baseUrl}${normalizedPath}`;

    if (!params) {
      return url;
    }

    const searchParams = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== null) {
        searchParams.set(key, String(value));
      }
    }
    const query = searchParams.toString();
    if (!query) {
      return url;
    }
    return url.includes("?") ? `${url}&${query}` : `${url}?${query}`;
  }

  private async parseError(response: Response): Promise<ApiError> {
    let message = response.statusText || `Request failed (${response.status})`;
    let code = `http_${response.status}`;
    let requestId = response.headers.get("x-request-id");
    let details: unknown = null;

    try {
      const contentType = response.headers.get("content-type") ?? "";
      if (contentType.includes("application/json")) {
        const payload = (await response.json()) as ApiErrorPayload;
        if (isRecord(payload)) {
          if (isRecord(payload.error)) {
            if (typeof payload.error.message === "string") {
              message = payload.error.message;
            }
            if (typeof payload.error.code === "string") {
              code = payload.error.code;
            }
            if (typeof payload.error.request_id === "string") {
              requestId = payload.error.request_id;
            }
            if (payload.error.details !== undefined) {
              details = payload.error.details;
            }
          } else if (typeof payload.detail === "string") {
            message = payload.detail;
          }
        }
      } else {
        const text = await response.text();
        if (text) {
          message = text;
        }
      }
    } catch {
      // Ignore parse failures and keep HTTP status metadata.
    }

    return new ApiError({
      message,
      status: response.status,
      code,
      requestId,
      details,
    });
  }

  private async refreshAccessToken(): Promise<string | null> {
    if (this.refreshPromise) {
      return this.refreshPromise;
    }

    const refreshToken = this.getRefreshToken();
    if (!refreshToken) {
      return null;
    }

    this.refreshPromise = (async () => {
      try {
        const response = await this.fetchImpl(
          this.buildUrl(this.refreshEndpoint),
          {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
            },
            body: JSON.stringify({ refresh_token: refreshToken }),
            cache: "no-store",
          },
        );

        if (!response.ok) {
          return null;
        }

        const data = (await response.json()) as Record<string, unknown>;
        const nextAccessToken =
          (typeof data.access_token === "string" && data.access_token) ||
          (typeof data.accessToken === "string" && data.accessToken) ||
          null;

        if (!nextAccessToken) {
          return null;
        }

        const nextRefreshToken =
          (typeof data.refresh_token === "string" && data.refresh_token) ||
          (typeof data.refreshToken === "string" && data.refreshToken) ||
          undefined;

        this.setAuthTokens({
          accessToken: nextAccessToken,
          refreshToken: nextRefreshToken,
        });

        return nextAccessToken;
      } catch {
        return null;
      } finally {
        this.refreshPromise = null;
      }
    })();

    return this.refreshPromise;
  }

  async request<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
    const {
      body,
      params,
      skipAuth = false,
      _retried = false,
      headers: rawHeaders,
      cache = "no-store",
      ...restInit
    } = options;

    const headers = new Headers(rawHeaders);

    if (!skipAuth && !headers.has("Authorization")) {
      const accessToken = this.getAccessToken();
      if (accessToken) {
        headers.set("Authorization", `Bearer ${accessToken}`);
      }
    }

    let serializedBody: BodyInit | undefined;
    if (body !== undefined) {
      if (isBodyInit(body)) {
        serializedBody = body;
      } else {
        if (!headers.has("Content-Type")) {
          headers.set("Content-Type", "application/json");
        }
        serializedBody = JSON.stringify(body);
      }
    }

    const response = await this.fetchImpl(this.buildUrl(path, params), {
      ...restInit,
      headers,
      body: serializedBody,
      cache,
    });

    const isRefreshCall = path === this.refreshEndpoint ||
      path.endsWith(this.refreshEndpoint);

    if (
      response.status === 401 &&
      !skipAuth &&
      !_retried &&
      !isRefreshCall
    ) {
      const nextToken = await this.refreshAccessToken();
      if (nextToken) {
        const retryHeaders = new Headers(rawHeaders);
        retryHeaders.set("Authorization", `Bearer ${nextToken}`);
        return this.request<T>(path, {
          ...options,
          headers: retryHeaders,
          _retried: true,
        });
      }
      if (this.getAccessToken() || this.getRefreshToken()) {
        this.notifyAuthFailure();
      }
    }

    if (!response.ok) {
      throw await this.parseError(response);
    }

    if (response.status === 204) {
      return undefined as T;
    }

    const contentType = response.headers.get("content-type") ?? "";
    if (contentType.includes("application/json")) {
      return (await response.json()) as T;
    }

    return (await response.text()) as T;
  }

  get<T>(
    path: string,
    options?: Omit<ApiRequestOptions, "method" | "body">,
  ): Promise<T> {
    return this.request<T>(path, { ...options, method: "GET" });
  }

  post<T>(
    path: string,
    body?: unknown,
    options?: Omit<ApiRequestOptions, "method" | "body">,
  ): Promise<T> {
    return this.request<T>(path, { ...options, method: "POST", body });
  }

  put<T>(
    path: string,
    body?: unknown,
    options?: Omit<ApiRequestOptions, "method" | "body">,
  ): Promise<T> {
    return this.request<T>(path, { ...options, method: "PUT", body });
  }

  patch<T>(
    path: string,
    body?: unknown,
    options?: Omit<ApiRequestOptions, "method" | "body">,
  ): Promise<T> {
    return this.request<T>(path, { ...options, method: "PATCH", body });
  }

  delete<T>(
    path: string,
    options?: Omit<ApiRequestOptions, "method" | "body">,
  ): Promise<T> {
    return this.request<T>(path, { ...options, method: "DELETE" });
  }
}

export const apiClient = new ApiClient();

export function getAccessToken(): string | null {
  return apiClient.getAccessToken();
}

export function getRefreshToken(): string | null {
  return apiClient.getRefreshToken();
}

export function setAuthTokens(tokens: AuthTokens): void {
  apiClient.setAuthTokens(tokens);
}

export function clearAuthTokens(): void {
  apiClient.clearAuthTokens();
}
