
# Archive Purge Authorization Design

## 1. Purpose

Define a secure platform-level authorization architecture
for source-operation purging of verified knowledge upload
archive batches.

Production purge must remain disabled until authorization,
retention policy, approval controls and operational safeguards
are implemented.

## 2. Existing Authorization Architecture

SupportFlow AI currently provides:

- JWT access-token authentication.
- Active and verified user validation.
- User soft deletion.
- WorkspaceMembership roles.
- Workspace-scoped permission checks.
- Transactional archive source-operation purging.
- Disabled-by-default purge CLI.

Existing workspace permissions must not automatically
grant platform-level archive purge permissions.

## 3. Current Security Gaps

- The purge CLI accepts a user-supplied actor UUID.
- The actor UUID provides audit attribution, not authentication.
- The service verifies that the actor user exists but does
  not establish that the executing person owns that identity.
- No dedicated platform-level purge permission exists.
- No approved production retention policy exists.
- No formal production operator approval process exists.

## 4. Platform Operator Permissions

Introduce platform-level permissions independent of
WorkspaceMembership.

Proposed permissions:

- knowledge_archive:purge_preview
- knowledge_archive:purge_execute
- knowledge_archive:purge_approve

Permissions must be explicitly granted and revocable.

Workspace OWNER and ADMIN roles must not automatically
receive platform purge permissions.

## 5. Operator Authentication

The operator must authenticate through a trusted identity source.

The authorization process must verify:

- Token signature.
- Token issuer and audience.
- Token expiration.
- Access-token type.
- User existence.
- Active account status.
- Verified account status.
- Soft-deletion status.
- Active platform permission.
- Token/session revocation status.

Do not trust an arbitrary actor UUID as proof of identity.

Prefer short-lived credentials. Do not expose authentication
tokens through command-line arguments or shell history.

## 6. Purge Execution Authorization

Execution must require:

- Authenticated operator identity.
- Explicit platform purge permission.
- Enabled execution feature flag.
- Approved retention configuration.
- Exact batch confirmation.
- Valid batch eligibility.
- Physical archive integrity verification.
- Transactional deletion.
- Append-only audit event.

The actor UUID recorded in the audit event must be derived
from the authenticated identity.

## 7. Approval and Retention Policy

Define:

- Approved retention duration.
- Eligibility criteria.
- Authorized approver.
- Authorized executor.
- Separation-of-duties requirements.
- Approval expiration.
- Emergency suspension and revocation.

A purge approval must be bound to the exact batch and
must not be reusable for another batch.

The approval process must be finalized before production
execution is enabled.

## 8. Audit and Revocation

Record:

- Authenticated operator identity.
- Permission used.
- Approval reference.
- Target batch UUID.
- Purge outcome.
- Purged record count.
- Execution timestamp.
- Failure reason where applicable.

Platform operator grants must support expiration
and immediate revocation.

Audit history must remain append-only.

## 9. Production Deployment Security

- Keep purge disabled by default.
- Restrict production command execution.
- Restrict production database credentials.
- Protect authentication secrets.
- Prevent unauthorized privilege escalation.
- Do not automatically schedule purge execution.
- Define monitoring and incident response procedures.

## 10. Testing Strategy

Test:

- Missing authentication.
- Invalid and expired credentials.
- Wrong token issuer or audience.
- Inactive users.
- Unverified users.
- Deleted users.
- Missing platform permissions.
- Expired permissions.
- Revoked permissions.
- Workspace administrators without platform grants.
- Actor identity spoofing.
- Unauthorized approval.
- Valid authorized execution.
- Audit insertion failure and transactional rollback.

## 11. Rollout and Operational Restrictions

Implementation must proceed through development,
integration testing and controlled staging validation.

Production purge remains disabled until:

- Authorization implementation is complete.
- Retention policy is approved.
- Approval workflow is operational.
- Security tests pass.
- Production deployment controls are verified.
- Operational procedures are approved.


## 12. Architecture Decisions and Implementation Constraints

### 12.1 Platform Operator Grant Model

Introduce a dedicated PlatformOperatorGrant model.

Proposed fields:

- id
- user_id
- permission
- granted_by_user_id
- granted_at
- expires_at
- revoked_at
- revoked_by_user_id

Platform grants must remain independent of workspace memberships.

The database must enforce valid permissions, user references,
and grant lifecycle constraints.

### 12.2 Grant Administration

Platform operator permissions must only be granted by
an explicitly authorized platform administrator.

Grant and revocation operations must be auditable.

Do not expose an unrestricted public endpoint for granting
platform purge permissions.

### 12.3 Authentication and Identity

The executing operator must authenticate using a trusted
identity mechanism.

The exact identity-provider integration must be selected
based on the production deployment environment.

Credentials must not be accepted through arbitrary
actor UUID arguments.

Do not expose access tokens in command-line arguments
or shell history.

### 12.4 Authorization Enforcement

Authorization must be checked at execution time.

The actor identity must be derived from the verified
authentication context.

The system must verify:

- Active user account.
- Verified user account.
- Non-deleted user account.
- Active platform grant.
- Required purge permission.
- Grant expiration and revocation status.

Authorization must fail closed.

### 12.5 Approval Workflow

Purge approvals must be associated with:

- Exact archive batch UUID.
- Requested operation.
- Approver identity.
- Approval timestamp.
- Expiration timestamp.
- Approval status.

The approval must not be reusable for another batch.

A separate approver and executor are recommended
for production purge operations.

### 12.6 CLI Credential Handling

Preview and execution must have explicitly defined
authorization requirements.

Execution must use authenticated operator identity
rather than a caller-supplied actor UUID.

Use a secure authentication flow appropriate to the
selected production environment.

### 12.7 Revocation and Expiration

Revoked or expired grants must immediately prevent
subsequent purge execution.

Revocation checks must use authoritative current
authorization state rather than relying exclusively
on long-lived token claims.

### 12.8 Atomic Execution and Audit

The approval must be validated against the exact
batch before execution.

The approval and purge execution must prevent
concurrent reuse.

Purge completion and its audit event must remain
transactionally consistent.

### 12.9 Unresolved Architecture Decisions

The following decisions must be finalized before
production authorization implementation:

- Production deployment environment.
- Trusted identity provider.
- Platform administrator bootstrap process.
- Approval and separation-of-duties policy.
- Approved retention duration.
- Production database access policy.

Production purge must remain disabled until these
decisions and implementation requirements are satisfied.


## 13. Confirmed Deployment and Authentication Decisions

### 13.1 Initial Production Deployment

- Initial production environment: VPS.
- Container orchestration: Docker Compose.
- Deployment architecture must not depend on purchasing a custom domain.
- Production API traffic carrying authentication credentials must use HTTPS with a certificate trusted by clients.
- SSH access must be restricted to authorized administrators.
- Production database access must not be publicly exposed.
- Purge execution remains disabled until all authorization and operational safeguards are implemented.

### 13.2 Provider-Independent OIDC Architecture

- Operator authentication uses OpenID Connect.
- The OIDC provider will be selected separately.
- Application authentication must use standard OIDC discovery and token-validation interfaces.
- Provider-specific implementation details must be isolated behind an authentication adapter.
- The application must not depend on provider-specific user IDs, SDKs, or proprietary role systems.

### 13.3 CLI Authentication Flow

- The purge CLI is a public native client.
- Use Authorization Code Flow with PKCE.
- Open the operator's default system browser for authentication.
- Use a temporary loopback callback, such as:
  `http://127.0.0.1:<ephemeral-port>/callback`.
- Generate and validate state and PKCE values for each authentication attempt.
- Validate the OIDC nonce when validating the ID token.
- Do not embed a client secret in the CLI.
- Do not place access tokens, refresh tokens, or authorization codes in command-line arguments or logs.
- Store credentials in memory or an appropriate operating-system credential store.

### 13.4 Backend Credential Verification

- The CLI sends an access token intended for the SupportFlow API.
- The backend validates the access token before accepting operator identity.
- Never accept an unverified token or trust decoded JWT claims without cryptographic validation.
- Verify the configured issuer, signature or trusted introspection result, API audience, expiry, applicable not-before claim, allowed signing algorithm, and required subject.
- Use OIDC discovery and the provider's trusted key information where applicable.
- Support provider-specific token verification behind a common interface.
- Reject credentials that fail validation.

### 13.5 External Identity Mapping

- Map a verified external identity to a SupportFlow user.
- Use the issuer and subject pair as the external identity key.
- Do not automatically link accounts based only on email address.
- Reject identities without an approved mapping.
- Require the mapped SupportFlow user to be active, verified, and not soft-deleted.

### 13.6 Platform Authorization

- Use database-backed PlatformOperatorGrant records.
- Check the current grant on every sensitive operation.
- Enforce exact permissions:
  - knowledge_archive:purge_preview
  - knowledge_archive:purge_execute
  - knowledge_archive:purge_approve
- Workspace OWNER or ADMIN roles do not grant platform purge permissions.
- Grant creation and revocation must be restricted and auditable.

### 13.7 Approval and Execution

- Require approval for a specific batch and specific purge operation.
- Approval must have an expiry and a one-time consumption mechanism.
- Prevent concurrent or repeated use of the same approval.
- Enforce the approval check and consumption transactionally with purge execution.
- Require separation between approver and executor unless an explicitly documented policy permits otherwise.
- Derive the audit actor from the authenticated SupportFlow user.
- Remove reliance on a caller-supplied actor UUID.

### 13.8 CLI and Backend Responsibility

- The CLI is an authenticated API client.
- Production purge operations must be executed by the backend after authentication, authorization, approval, and integrity checks.
- The operator CLI must not connect directly to the production database for purge execution.
- Existing transactional purge-service protections must remain in place.

### 13.9 VPS Operational Security

- Restrict SSH to approved administrators and use key-based authentication.
- Do not expose PostgreSQL publicly.
- Keep secrets outside Git and container images.
- Restrict production database credentials to the permissions required by each service.
- Keep purge disabled by default.
- Require an explicit controlled production deployment procedure before enabling purge.
