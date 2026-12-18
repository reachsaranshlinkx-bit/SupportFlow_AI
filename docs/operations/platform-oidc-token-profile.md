# Platform OIDC Token Profile

## Decision Status

Status: Auth0 provider and CLI access-token profile validated.
Production runtime activation: Pending.

A successful Auth0 Device Flow and CLI dry-run
were completed on 2026-12-18.

No database provisioning was performed during
the dry-run.

## Identity Provider

Provider: Auth0

Issuer:
https://supportflowi.jp.auth0.com/

Discovery URL:
https://supportflowi.jp.auth0.com/.well-known/openid-configuration

## OAuth Clients

Native CLI client:
PLATFORM_OPERATOR_BOOTSTRAP_CLIENT_ID

Backend runtime client:
PLATFORM_OIDC_CLIENT_ID

These are separate client configurations.
Do not interchange their client IDs.

## Access Token

Format: JWT

Accepted token type:
at+jwt
application/at+jwt

Expected audience:
https://supportflow-ai.example/platform-operator

Signing algorithm:
RS256

Required claims:
- iss
- sub
- aud
- exp
- iat
- client_id
- jti
- scope

Required scope:
platform:access

Optional claim:
nbf

## ID Token Validation

- Verify signature using trusted JWKS.
- Verify issuer.
- Verify expiration and issued-at time.
- Verify audience against Native CLI client ID.
- Validate authorized party when present.
- Require verified email.
- Reject access tokens as ID tokens.

## JWKS

Source:
JWKS URI returned by trusted OIDC discovery metadata.

The verifier must use the configured trusted JWKS manager.
Do not accept a token-provided key URL.

## Verification Results

CLI Device Flow: Passed.
Access-token profile: Passed.
ID-token validation: Passed.
Dry-run: Passed.
Database provisioning: Not performed.

Backend runtime OIDC:
Disabled in the inspected local configuration.

Production runtime activation:
Pending separate verification.