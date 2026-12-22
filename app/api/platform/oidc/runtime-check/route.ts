import { auth0 } from "@/lib/auth0";
import { runPlatformOidcRuntimeCheck } from "@/lib/platform/oidc-runtime-check";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET() {
    return runPlatformOidcRuntimeCheck({ auth0Client: auth0 });
}
