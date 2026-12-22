import { NextResponse } from "next/server";

const DEFAULT_SUPPORTFLOW_API_URL = "http://127.0.0.1:8001";
const REQUEST_TIMEOUT_MS = 8_000;

export interface Auth0RuntimeCheckClient {
    getSession: () => Promise<{ user?: unknown } | null>;
    getAccessToken: () => Promise<{ token?: string } | null>;
}

export interface RuntimeCheckDependencies {
    auth0Client: Auth0RuntimeCheckClient;
    fetchFn?: typeof fetch;
    nodeEnv?: string;
    apiBaseUrl?: string;
    timeoutMs?: number;
}

function resolveApiBaseUrl(rawUrl: string | undefined): string | null {
    const candidate = (rawUrl ?? DEFAULT_SUPPORTFLOW_API_URL).trim().replace(/\/+$/, "");
    if (!candidate) {
        return DEFAULT_SUPPORTFLOW_API_URL;
    }
    try {
        const parsed = new URL(candidate);
        if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
            return null;
        }
        return parsed.origin + parsed.pathname.replace(/\/+$/, "");
    } catch {
        return null;
    }
}

export async function runPlatformOidcRuntimeCheck({
    auth0Client,
    fetchFn = fetch,
    nodeEnv = process.env.NODE_ENV,
    apiBaseUrl = process.env.SUPPORTFLOW_API_URL,
    timeoutMs = REQUEST_TIMEOUT_MS,
}: RuntimeCheckDependencies): Promise<NextResponse> {
    if (nodeEnv !== "development") {
        return NextResponse.json(
            { ok: false, outcome: "not_found" },
            { status: 404, headers: { "Cache-Control": "no-store" } }
        );
    }

    const resolvedBaseUrl = resolveApiBaseUrl(apiBaseUrl);
    if (!resolvedBaseUrl) {
        return NextResponse.json(
            { ok: false, outcome: "invalid_api_url" },
            { status: 502, headers: { "Cache-Control": "no-store" } }
        );
    }

    let session: { user?: unknown } | null = null;
    try {
        session = await auth0Client.getSession();
    } catch {
        return NextResponse.json(
            { ok: false, outcome: "session_error" },
            { status: 401, headers: { "Cache-Control": "no-store" } }
        );
    }

    if (
        !session ||
        typeof session.user !== "object" ||
        session.user === null ||
        Array.isArray(session.user)
    ) {
        return NextResponse.json(
            { ok: false, outcome: "unauthenticated" },
            { status: 401, headers: { "Cache-Control": "no-store" } }
        );
    }

    let accessToken: string | undefined;
    try {
        const tokenResult = await auth0Client.getAccessToken();
        accessToken =
            typeof tokenResult?.token === "string"
                ? tokenResult.token.trim()
                : undefined;
    } catch (error) {
        const errorName =
            error instanceof Error && error.name ? error.name : "UnknownError";
        const rawCode =
            typeof error === "object" && error !== null && "code" in error
                ? (error as { code?: unknown }).code
                : undefined;
        const errorCode =
            typeof rawCode === "string" && /^[A-Za-z0-9_.:-]+$/.test(rawCode)
                ? rawCode
                : undefined;
        return NextResponse.json(
            {
                ok: false,
                outcome: "token_retrieval_failed",
                error_name: errorName,
                ...(errorCode ? { error_code: errorCode } : {}),
            },
            { status: 401, headers: { "Cache-Control": "no-store" } }
        );
    }

    if (!accessToken) {
        return NextResponse.json(
            { ok: false, outcome: "token_unavailable" },
            { status: 401, headers: { "Cache-Control": "no-store" } }
        );
    }

    const controller = new AbortController();
    const timeoutId = setTimeout(
        () => controller.abort(),
        timeoutMs
    );

    let upstreamResponse: Response;
    let payload: unknown = undefined;
    let invalidUpstreamJson = false;

    try {
        upstreamResponse = await fetchFn(
            `${resolvedBaseUrl}/api/v1/platform/operators/me`,
            {
                method: "GET",
                headers: {
                    Authorization: `Bearer ${accessToken}`,
                    Accept: "application/json",
                },
                cache: "no-store",
                signal: controller.signal,
            }
        );

        // Keep the timeout active while reading the response body.
        if (upstreamResponse.status === 200) {
            try {
                payload = await upstreamResponse.json();
            } catch (error) {
                if (
                    controller.signal.aborted ||
                    (error instanceof Error && error.name === "AbortError")
                ) {
                    throw error;
                }

                invalidUpstreamJson = true;
            }
        }
    } catch (error) {
        const isTimeout =
            controller.signal.aborted ||
            (error instanceof Error && error.name === "AbortError");

        return NextResponse.json(
            {
                ok: false,
                outcome: isTimeout
                    ? "upstream_timeout"
                    : "upstream_network_error",
            },
            { status: 502, headers: { "Cache-Control": "no-store" } }
        );
    } finally {
        clearTimeout(timeoutId);
    }

    if (invalidUpstreamJson) {
        return NextResponse.json(
            { ok: false, outcome: "invalid_upstream_response" },
            { status: 502, headers: { "Cache-Control": "no-store" } }
        );
    }

    if (upstreamResponse.status === 200) {
        if (
            typeof payload !== "object" ||
            payload === null ||
            typeof (payload as Record<string, unknown>).user_id !== "string"
        ) {
            return NextResponse.json(
                { ok: false, outcome: "invalid_upstream_response" },
                { status: 502, headers: { "Cache-Control": "no-store" } }
            );
        }

        const record = payload as Record<string, unknown>;

        return NextResponse.json(
            {
                ok: true,
                outcome: "operator_authenticated",
                operator: {
                    user_id: record.user_id,
                    email:
                        typeof record.email === "string"
                            ? record.email
                            : null,
                    full_name:
                        typeof record.full_name === "string"
                            ? record.full_name
                            : null,
                },
            },
            { status: 200, headers: { "Cache-Control": "no-store" } }
        );
    }
    if (upstreamResponse.status === 401) {
        return NextResponse.json(
            { ok: false, outcome: "token_rejected" },
            { status: 401, headers: { "Cache-Control": "no-store" } }
        );
    }

    if (upstreamResponse.status === 403) {
        return NextResponse.json(
            { ok: false, outcome: "access_denied" },
            { status: 403, headers: { "Cache-Control": "no-store" } }
        );
    }

    if (upstreamResponse.status === 503) {
        return NextResponse.json(
            { ok: false, outcome: "verifier_unavailable" },
            { status: 503, headers: { "Cache-Control": "no-store" } }
        );
    }

    return NextResponse.json(
        { ok: false, outcome: "upstream_error" },
        { status: 502, headers: { "Cache-Control": "no-store" } }
    );
}
