import assert from "node:assert/strict";
import test from "node:test";

import {
    type Auth0RuntimeCheckClient,
    runPlatformOidcRuntimeCheck,
} from "./oidc-runtime-check";

function makeAuth0Client(
    overrides: Partial<Auth0RuntimeCheckClient> = {}
): Auth0RuntimeCheckClient {
    return {
        getSession: async () => ({ user: { sub: "auth0|op-1" } }),
        getAccessToken: async () => ({ token: "secret-jwt-sentinel" }),
        ...overrides,
    };
}

test("returns 404 outside development", async () => {
    const res = await runPlatformOidcRuntimeCheck({
        auth0Client: makeAuth0Client(),
        nodeEnv: "production",
        fetchFn: async () => {
            throw new Error("fetch must not be called");
        },
    });
    assert.equal(res.status, 404);
    assert.deepEqual(await res.json(), { ok: false, outcome: "not_found" });
});

test("returns 401 when Auth0 session is missing", async () => {
    const res = await runPlatformOidcRuntimeCheck({
        auth0Client: makeAuth0Client({ getSession: async () => null }),
        nodeEnv: "development",
        fetchFn: async () => {
            throw new Error("fetch must not be called");
        },
    });
    assert.equal(res.status, 401);
    assert.deepEqual(await res.json(), { ok: false, outcome: "unauthenticated" });
});

test("returns 401 when Auth0 session has no user", async () => {
    const res = await runPlatformOidcRuntimeCheck({
        auth0Client: makeAuth0Client({
            getSession: async () => ({}),
        }),
        nodeEnv: "development",
        fetchFn: async () => {
            throw new Error("fetch must not be called");
        },
    });

    assert.equal(res.status, 401);
    assert.deepEqual(await res.json(), {
        ok: false,
        outcome: "unauthenticated",
    });
});

test("returns 401 when access token is missing", async () => {
    const res = await runPlatformOidcRuntimeCheck({
        auth0Client: makeAuth0Client({ getAccessToken: async () => ({ token: "" }) }),
        nodeEnv: "development",
        fetchFn: async () => {
            throw new Error("fetch must not be called");
        },
    });
    assert.equal(res.status, 401);
    assert.deepEqual(await res.json(), { ok: false, outcome: "token_unavailable" });
});

test("distinguishes Auth0 SDK getAccessToken error without leaking message or secrets", async () => {
    const sdkError = Object.assign(
        new Error("secret-jwt-sentinel client_secret=supersecret"),
        { name: "AccessTokenError", code: "missing_refresh_token" }
    );
    const res = await runPlatformOidcRuntimeCheck({
        auth0Client: makeAuth0Client({
            getAccessToken: async () => {
                throw sdkError;
            },
        }),
        nodeEnv: "development",
        fetchFn: async () => {
            throw new Error("fetch must not be called");
        },
    });
    assert.equal(res.status, 401);
    const body = await res.json();
    assert.deepEqual(body, {
        ok: false,
        outcome: "token_retrieval_failed",
        error_name: "AccessTokenError",
        error_code: "missing_refresh_token",
    });
    assert.equal(JSON.stringify(body).includes("secret-jwt-sentinel"), false);
    assert.equal(JSON.stringify(body).includes("supersecret"), false);
});

test("forwards bearer token with no-store and returns sanitized 200 without leaking JWT", async () => {
    let capturedUrl = "";
    let capturedInit: RequestInit | undefined;

    const res = await runPlatformOidcRuntimeCheck({
        auth0Client: makeAuth0Client(),
        nodeEnv: "development",
        fetchFn: async (input, init) => {
            capturedUrl = String(input);
            capturedInit = init;
            return new Response(
                JSON.stringify({
                    user_id: "00000000-0000-0000-0000-000000000001",
                    email: "op@example.com",
                    full_name: "Platform Op",
                    extra_internal: "ignored",
                }),
                { status: 200, headers: { "Content-Type": "application/json" } }
            );
        },
    });

    assert.equal(
        capturedUrl,
        "http://127.0.0.1:8001/api/v1/platform/operators/me"
    );
    assert.equal(capturedInit?.cache, "no-store");
    assert.equal(
        (capturedInit?.headers as Record<string, string>)?.Authorization,
        "Bearer secret-jwt-sentinel"
    );
    assert.equal(res.status, 200);
    const body = await res.json();
    assert.deepEqual(body, {
        ok: true,
        outcome: "operator_authenticated",
        operator: {
            user_id: "00000000-0000-0000-0000-000000000001",
            email: "op@example.com",
            full_name: "Platform Op",
        },
    });
    assert.equal(JSON.stringify(body).includes("secret-jwt-sentinel"), false);
});

test("preserves 401, 403, and 503 upstream statuses", async () => {
    for (const [status, expectedOutcome] of [
        [401, "token_rejected"],
        [403, "access_denied"],
        [503, "verifier_unavailable"],
    ] as const) {
        const res = await runPlatformOidcRuntimeCheck({
            auth0Client: makeAuth0Client(),
            nodeEnv: "development",
            fetchFn: async () => new Response("detail", { status }),
        });
        assert.equal(res.status, status);
        assert.deepEqual(await res.json(), { ok: false, outcome: expectedOutcome });
    }
});

test("returns 502 on network error, timeout, or invalid upstream JSON", async () => {
    const netRes = await runPlatformOidcRuntimeCheck({
        auth0Client: makeAuth0Client(),
        nodeEnv: "development",
        fetchFn: async () => {
            throw new TypeError("fetch failed");
        },
    });
    assert.equal(netRes.status, 502);
    assert.deepEqual(await netRes.json(), {
        ok: false,
        outcome: "upstream_network_error",
    });

    const timeoutRes = await runPlatformOidcRuntimeCheck({
        auth0Client: makeAuth0Client(),
        nodeEnv: "development",
        fetchFn: async () => {
            const err = new Error("aborted");
            err.name = "AbortError";
            throw err;
        },
    });
    assert.equal(timeoutRes.status, 502);
    assert.deepEqual(await timeoutRes.json(), {
        ok: false,
        outcome: "upstream_timeout",
    });

    const badJsonRes = await runPlatformOidcRuntimeCheck({
        auth0Client: makeAuth0Client(),
        nodeEnv: "development",
        fetchFn: async () => new Response("not-json", { status: 200 }),
    });
    assert.equal(badJsonRes.status, 502);
    assert.deepEqual(await badJsonRes.json(), {
        ok: false,
        outcome: "invalid_upstream_response",
    });
});

test("times out while reading the upstream response body", async () => {
    const res = await runPlatformOidcRuntimeCheck({
        auth0Client: makeAuth0Client(),
        nodeEnv: "development",
        timeoutMs: 10,
        fetchFn: async (_input, init) => {
            const signal = init?.signal;

            return {
                status: 200,
                json: () =>
                    new Promise((_, reject) => {
                        if (!signal) {
                            reject(new Error("Missing abort signal"));
                            return;
                        }

                        const abort = () => {
                            const error = new Error("aborted");
                            error.name = "AbortError";
                            reject(error);
                        };

                        // Handle the case where the timeout has already fired.
                        if (signal.aborted) {
                            abort();
                            return;
                        }

                        signal.addEventListener("abort", abort, { once: true });
                    }),
            } as Response;
        },
    });

    assert.equal(res.status, 502);
    assert.deepEqual(await res.json(), {
        ok: false,
        outcome: "upstream_timeout",
    });
});