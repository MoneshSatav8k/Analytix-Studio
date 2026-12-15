# Databricks workload identity: Increment 03

Status: application support implemented and offline-tested; live customer acceptance pending.

## Application behavior

Tenant Admin selects Workload identity (secretless) in Company data connection.
Only deployment profiles bound to that tenant appear. The supplied workspace
must exactly match the profile. Neither a JWT, file path, nor client secret can
be submitted by the tenant. Super Admin remains excluded from connection APIs.

The backend reads a short-lived runtime JWT from an operator-provisioned file
and exchanges it at the workspace /oidc/v1/token endpoint, with a Databricks
service principal client ID and token-exchange grant. No Basic authorization
or client secret is sent. Databricks validates the assertion and federation
policy; local JWT shape validation does not establish trust. Tokens are held
in memory per client, renewed before expiry, with no cross-tenant token cache.
Every client use checks its current deployment profile binding. Environment
configuration changes require process restart in conventional deployments;
Databricks policy revocation and already-issued token lifetimes are separate.

On save, token exchange must succeed before replacing the previous connection.
The new row has secret_ref NULL. An old managed secret is deleted only after
commit; upstream credential revocation remains the customer's responsibility.
The status field credential_configured indicates configured authentication,
not a live health check. Use Check connection to test current source access.

## Deployment activation

1. Customer creates or chooses a dedicated Databricks service principal, grants
   workspace access, warehouse CAN USE, and only necessary Unity Catalog grants.
   If Genie is wanted, approve the Space for the full intended user audience
   and grant the service principal access. Genie remains optional.
2. Customer configures a service principal workload federation policy with the
   exact trusted issuer, audience and subject for the deployment identity.
   Use an issuer with supported signed JWTs and discoverable verification keys.
   Never broaden the subject/audience to make an unsuccessful exchange pass.
3. Deployment operator provisions an identity agent/platform integration that
   obtains and rotates the issuer-signed JWT and mounts its file read-only into
   the backend. This increment does not create that agent, cloud identity,
   policy, or Kubernetes resources. Not every hosting environment supplies a
   compatible assertion automatically. Do not use a manually pasted static JWT.
4. Operator sets ANALYTIX_DATABRICKS_FEDERATION_PROFILES to a JSON object using
   the example below, replacing all placeholders. Use the application's actual
   tenant UUID, workspace host and Databricks service principal application ID.
   Profile keys must use letters, digits, hyphens or underscores, max 128 chars.
   This deployment-owned value must never be editable through tenant APIs.
5. Restart backend instances. Tenant Admin selects the profile, supplies its
   matching workspace and SQL warehouse, and saves. SQL scope is required;
   Genie scope is opt-in. Unsupported scopes fail closed without all-apis or
   PAT fallback. Verify scope support in the target workspace before rollout.
6. Run Check connection, a governed SQL query, token rotation/expiry checks and
   negative tests for revoked trust and a second tenant. Then enable Genie only
   for approved users/Space and test the live Space capability probe and query.

Example deployment value (JSON, not an additional credential file):

```json
{
  "customer-a-runtime": {
    "tenant_id": "REPLACE_WITH_TENANT_UUID",
    "host": "REPLACE_WITH_WORKSPACE.azuredatabricks.net",
    "client_id": "REPLACE-WITH-DATABRICKS-SP-APPLICATION-ID",
    "subject_token_file": "/var/run/analytix-identities/customer-a/token.jwt"
  }
}
```

Use a separate issuer subject/identity for each tenant. A shared process with
multiple mounted identities is still a shared trust boundary: for customers
requiring infrastructure isolation, use a dedicated worker/deployment and its
own identity, network access and profile. Federation removes long-lived client
secrets; the runtime still handles sensitive short-lived assertions and tokens.
Keep JWT/token bodies out of reverse proxy logs, HTTP debug traces and APM.
Protect operator configuration and token mounts with deployment RBAC and file
permissions. This increment is not certification or complete governance.

## Compatibility and governance limits

Apply after Increments 01 and 02. No SQL migration: JSON configuration and the
existing nullable secret_ref are used. No new Python or JS dependency.
Existing PAT and OAuth client-secret methods remain explicitly selectable.
Personal credential precedence in Analytix AI is unchanged. Genie uses the
organization identity only; Analytix row/column policies are not automatically
translated to Genie source permissions. Multiple active sources still require
an explicit selector in a future increment and fail closed for Genie today.

## Validation and rollback

176 backend tests pass, including 26 new federation cases; frontend production
build passes with the existing large-bundle warning. Tests use simulated HTTP
and database fixtures. No live Databricks, production DB or browser UI test was
performed. Complete the activation checks above before production use.

Back up source and connection configuration before applying. Prefer disabling
workload identity and reconnecting with an approved method before reverting the
source commit; older code does not support workload_identity rows. Deleted old
secrets are not recoverable through rollback: supply a new credential if needed.
Customers must revoke obsolete upstream credentials independently.

## Official protocol references

- https://learn.microsoft.com/en-us/azure/databricks/dev-tools/auth/oauth-federation-exchange
- https://learn.microsoft.com/en-us/azure/databricks/dev-tools/auth/oauth-federation-policy
- https://docs.databricks.com/api/authentication/v1/service-principal-federation-policy
