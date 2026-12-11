import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { ApiClient, ApiError } from "../lib/api-client.ts";
import { ensureArray } from "../lib/utils.ts";

class MemoryStorage {
  private readonly store = new Map<string, string>();

  getItem(key: string): string | null {
    return this.store.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.store.set(key, value);
  }

  removeItem(key: string): void {
    this.store.delete(key);
  }
}

function jsonResponse(
  body: unknown,
  status = 200,
  headers: Record<string, string> = {},
): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "content-type": "application/json",
      ...headers,
    },
  });
}

describe("ApiClient", () => {
  it("attaches bearer token and returns parsed JSON payload", async () => {
    const storage = new MemoryStorage();
    const calls: Array<{ url: string; authHeader: string | null }> = [];

    const client = new ApiClient({
      baseUrl: "https://api.example.test/api",
      storage,
      fetchImpl: async (input, init) => {
        const headers = new Headers(init?.headers);
        calls.push({
          url: String(input),
          authHeader: headers.get("Authorization"),
        });
        return jsonResponse({ ok: true, items: [1, 2] });
      },
    });

    client.setAuthTokens({ accessToken: "token-123", refreshToken: "ref-456" });
    const result = await client.get<{ ok: boolean; items: number[] }>(
      "/v1/patients",
      { params: { page: 2, active: true, skipped: undefined } },
    );

    assert.deepEqual(result, { ok: true, items: [1, 2] });
    assert.equal(calls.length, 1);
    assert.equal(
      calls[0].url,
      "https://api.example.test/api/v1/patients?page=2&active=true",
    );
    assert.equal(calls[0].authHeader, "Bearer token-123");
  });

  it("parses backend ApiError envelope with request_id and details", async () => {
    const client = new ApiClient({
      baseUrl: "/api",
      storage: new MemoryStorage(),
      fetchImpl: async () =>
        jsonResponse(
          {
            detail: "Validation failed",
            error: {
              code: "validation_error",
              message: "Invalid patient payload",
              status_code: 422,
              request_id: "req-abc-123",
              details: [{ loc: ["body", "email"], msg: "invalid" }],
            },
          },
          422,
        ),
    });

    await assert.rejects(
      () => client.post("/v1/patients", { email: "bad" }),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.status, 422);
        assert.equal(err.code, "validation_error");
        assert.equal(err.message, "Invalid patient payload");
        assert.equal(err.requestId, "req-abc-123");
        assert.deepEqual(err.details, [{ loc: ["body", "email"], msg: "invalid" }]);
        return true;
      },
    );
  });

  it("refreshes JWT on 401 and retries the original request once", async () => {
    const storage = new MemoryStorage();
    const requestLog: Array<{ url: string; auth: string | null }> = [];
    let refreshCount = 0;

    const client = new ApiClient({
      baseUrl: "/api",
      storage,
      fetchImpl: async (input, init) => {
        const url = String(input);
        const headers = new Headers(init?.headers);
        const auth = headers.get("Authorization");
        requestLog.push({ url, auth });

        if (url === "/api/v1/auth/refresh") {
          refreshCount += 1;
          const payload = JSON.parse(String(init?.body)) as {
            refresh_token: string;
          };
          assert.equal(payload.refresh_token, "refresh-old");
          return jsonResponse({
            access_token: "access-new",
            refresh_token: "refresh-new",
          });
        }

        if (auth === "Bearer access-old") {
          return jsonResponse(
            { error: { code: "token_expired", message: "Expired" } },
            401,
          );
        }

        assert.equal(auth, "Bearer access-new");
        return jsonResponse({ user: "dr-jane" });
      },
    });

    client.setAuthTokens({
      accessToken: "access-old",
      refreshToken: "refresh-old",
    });

    const data = await client.get<{ user: string }>("/v1/auth/me");
    assert.deepEqual(data, { user: "dr-jane" });
    assert.equal(refreshCount, 1);
    assert.equal(client.getAccessToken(), "access-new");
    assert.equal(client.getRefreshToken(), "refresh-new");
    assert.equal(requestLog.length, 3);
  });

  it("deduplicates concurrent 401 responses into a single refresh request", async () => {
    const storage = new MemoryStorage();
    let refreshCalls = 0;

    const client = new ApiClient({
      baseUrl: "/api",
      storage,
      fetchImpl: async (input, init) => {
        const url = String(input);
        const auth = new Headers(init?.headers).get("Authorization");

        if (url === "/api/v1/auth/refresh") {
          refreshCalls += 1;
          await new Promise((resolve) => setTimeout(resolve, 15));
          return jsonResponse({
            access_token: "access-refreshed",
            refresh_token: "refresh-rotated",
          });
        }

        if (auth === "Bearer expired-token") {
          return jsonResponse({ detail: "Unauthorized" }, 401);
        }

        return jsonResponse({ path: url });
      },
    });

    client.setAuthTokens({
      accessToken: "expired-token",
      refreshToken: "valid-refresh",
    });

    const [resA, resB] = await Promise.all([
      client.get<{ path: string }>("/v1/a"),
      client.get<{ path: string }>("/v1/b"),
    ]);

    assert.deepEqual(resA, { path: "/api/v1/a" });
    assert.deepEqual(resB, { path: "/api/v1/b" });
    assert.equal(refreshCalls, 1);
  });

  it("clears tokens and triggers onAuthFailure when refresh fails", async () => {
    const storage = new MemoryStorage();
    let authFailureCount = 0;

    const client = new ApiClient({
      baseUrl: "/api",
      storage,
      onAuthFailure: () => {
        authFailureCount += 1;
      },
      fetchImpl: async (input) => {
        const url = String(input);
        if (url === "/api/v1/auth/refresh") {
          return jsonResponse({ detail: "Refresh token revoked" }, 401);
        }
        return jsonResponse({ detail: "Unauthorized" }, 401);
      },
    });

    client.setAuthTokens({
      accessToken: "expired-access",
      refreshToken: "revoked-refresh",
    });

    await assert.rejects(
      () => client.get("/v1/protected"),
      (err: unknown) => err instanceof ApiError && err.status === 401,
    );

    assert.equal(authFailureCount, 1);
    assert.equal(client.getAccessToken(), null);
    assert.equal(client.getRefreshToken(), null);
  });

  it("skips auth header and refresh when skipAuth is true", async () => {
    const storage = new MemoryStorage();
    let refreshCalls = 0;

    const client = new ApiClient({
      baseUrl: "/api",
      storage,
      fetchImpl: async (input, init) => {
        const url = String(input);
        const auth = new Headers(init?.headers).get("Authorization");
        assert.equal(auth, null);
        if (url === "/api/v1/auth/refresh") {
          refreshCalls += 1;
        }
        return jsonResponse({ detail: "Unauthorized" }, 401);
      },
    });

    client.setAuthTokens({
      accessToken: "some-token",
      refreshToken: "some-refresh",
    });

    await assert.rejects(
      () => client.get("/v1/public-check", { skipAuth: true }),
      (err: unknown) => err instanceof ApiError && err.status === 401,
    );
    assert.equal(refreshCalls, 0);
  });
});

describe("ensureArray", () => {
  it("returns arrays unchanged and normalizes non-array payloads to []", () => {
    assert.deepEqual(ensureArray([1, 2, 3]), [1, 2, 3]);
    assert.deepEqual(ensureArray(null), []);
    assert.deepEqual(ensureArray(undefined), []);
    assert.deepEqual(ensureArray({ sessions: [{ id: "1" }], total: 1 }), []);
    assert.deepEqual(ensureArray("not-an-array"), []);
  });
});
