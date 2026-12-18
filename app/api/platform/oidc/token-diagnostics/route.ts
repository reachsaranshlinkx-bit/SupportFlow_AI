
import { NextResponse } from "next/server";
import { auth0 } from "../../../../../lib/auth0";

type JsonObject = Record<string, unknown>;

function decodeJwtPart(part: string): JsonObject {
    const base64 = part
        .replace(/-/g, "+")
        .replace(/_/g, "/")
        .padEnd(Math.ceil(part.length / 4) * 4, "=");

    const value: unknown = JSON.parse(
        Buffer.from(base64, "base64").toString("utf8")
    );

    if (!value || typeof value !== "object" || Array.isArray(value)) {
        throw new Error("Invalid JWT segment");
    }

    return value as JsonObject;
}

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET() {
    // This diagnostic endpoint must never be available in production.
    if (process.env.NODE_ENV !== "development") {
        return NextResponse.json(
            { error: "Not found" },
            { status: 404 }
        );
    }

    try {
        const session = await auth0.getSession();

        if (!session) {
            return NextResponse.json(
                { error: "Auth0 session required" },
                { status: 401 }
            );
        }

        // Retrieve the access token on the server only.
        const { token } = await auth0.getAccessToken();

        const parts = token.split(".");

        if (parts.length !== 3) {
            return NextResponse.json({
                tokenRetrieved: true,
                jwtFormatValid: false,
                signatureVerified: false,
            });
        }

        // Decode only. This is NOT signature verification.
        const header = decodeJwtPart(parts[0]);
        const claims = decodeJwtPart(parts[1]);

        const domain = process.env.AUTH0_DOMAIN
            ?.replace(/^https?:\/\//, "")
            .replace(/\/+$/, "");

        const expectedIssuer = domain
            ? `https://${domain}/`
            : undefined;

        const expectedAudience = process.env.AUTH0_API_AUDIENCE;
        const expectedClientId = process.env.AUTH0_CLIENT_ID;

        const audiences = Array.isArray(claims.aud)
            ? claims.aud
            : [claims.aud];

        const scopes =
            typeof claims.scope === "string"
                ? claims.scope.split(/\s+/)
                : [];

        const checks = {
            algorithmRS256: header.alg === "RS256",

            rfc9068TokenType:
                header.typ === "at+jwt" ||
                header.typ === "application/at+jwt",

            issuerMatches:
                Boolean(expectedIssuer) &&
                claims.iss === expectedIssuer,

            audienceMatches:
                Boolean(expectedAudience) &&
                audiences.includes(expectedAudience),

            clientIdMatches:
                Boolean(expectedClientId) &&
                claims.client_id === expectedClientId,

            jtiPresent:
                typeof claims.jti === "string" &&
                claims.jti.length > 0,

            requiredScopePresent:
                scopes.includes("platform:access"),

            tokenNotExpired:
                typeof claims.exp === "number" &&
                claims.exp > Math.floor(Date.now() / 1000),
        };

        return NextResponse.json({
            tokenRetrieved: true,
            jwtFormatValid: true,
            checks,
            signatureCryptographicallyVerified: false,
            authorizationDecisionMade: false,
            note:
                "Development diagnostic only. Backend cryptographic verification is still required.",
        });
    } catch (error: unknown) {
        const errorName =
            error instanceof Error ? error.name : "UnknownError";

        const errorMessage =
            error instanceof Error ? error.message : "Unknown error";

        // Never log access tokens or JWTs.
        const safeMessage = errorMessage
            .replace(/Bearer\s+\S+/gi, "Bearer [REDACTED]")
            .replace(
                /\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b/g,
                "[JWT REDACTED]"
            )
            .slice(0, 200);

        console.error("[OIDC token diagnostics] Failed:", {
            name: errorName,
            message: safeMessage,
        });

        return NextResponse.json(
            {
                error: "Unable to retrieve or inspect the access token.",
                diagnostic: {
                    name: errorName,
                    message: safeMessage,
                },
            },
            { status: 502 }
        );
    }
}