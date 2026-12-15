# Analytix Studio — Validation & Bug Audit

Date: 2026-10-03

## Fixed in this pass

1. **Frontend build-breaking Admin Users bug**
   - `UsersPage` called `createUser()` with password and role arguments, but `frontend/src/lib/api.ts` only accepted four arguments.
   - The UI also expected `temporary_password`, but the TypeScript return type omitted it.
   - Fixed the API client signature/body/return type to match the backend contract.

2. **Reusable form validation layer added**
   - Added `frontend/src/lib/validation.ts`.
   - Provides required, min/max length, email, password, Databricks host, safe identifier, and first-error helpers.

3. **Login / signup validation**
   - Email format and length.
   - Password 8–128 chars.
   - Signup name/company required, min/max lengths.
   - HTML input max lengths added.

4. **Admin tenant form validation**
   - Company name required and length constrained.
   - Databricks host format validated.
   - Warehouse ID format validated.
   - PAT or secret reference required when configuring Databricks during tenant creation.
   - Input max lengths added.

5. **Admin user form validation**
   - Tenant, display name, valid email, password length, and role validation.
   - Email input changed to `type=email`.
   - Backend validates display name/email/password too.
   - Backend checks that the selected role belongs to the target tenant.

6. **Credentials modal validation**
   - Databricks host, Warehouse ID, PAT required.
   - LLM API key required when user-managed AI mode is selected.
   - Length limits added to host/IDs/catalog/schema/secrets.

7. **Use Case validation**
   - Required fields plus min/max lengths in frontend.
   - Matching server-side validation in FastAPI/Pydantic.

8. **Ask AI / Genie question controls**
   - Added question maximum length.
   - Genie Ask button is disabled when the question is blank/whitespace.

9. **Dashboard sharing validation**
   - Sharing now validates email format before API submission.
   - Added email type and length constraint.

10. **Signup API validation**
    - Server-side display name/company name trimming and length checks.
    - Password min/max checks in the request model.

## Tests executed

- Frontend TypeScript: `npx tsc -b --pretty false` — **PASS**.
- Python bytecode/static import compilation: `python -m compileall -q backend/app` — **PASS**.
- Existing backend tests executed:
  - `test_row_filter_compiler.py` — 4 passed
  - `test_effective_row_scope.py` — 3 passed
  - `test_data_access_precedence.py` — 7 passed
  - `test_row_filter_security.py` — 8 passed
  - `test_intent_context.py` — 2 passed
  - Total: **24 passed**
- Direct validation helper cases — **7 passed**.

## Test-environment limitations

- Full Vite bundle could not be executed in this Linux sandbox because the uploaded ZIP's `node_modules` was created for Windows and does not contain the Linux Rollup native optional binary. TypeScript compilation succeeds.
- A full `npm ci` could not complete because external package network access is unavailable in this environment.
- `tests/security/test_tenant_database_routing.py` could not be collected in this sandbox because `python-jose` is not installed in the sandbox Python environment. The dependency is listed in the project requirements.
- Browser automation testing was prepared using the available Vercel agent-browser testing workflow, but the `agent-browser` executable is not installed in this runtime, so interactive E2E browser execution could not be performed here.

## Additional risks noticed (not release blockers fixed in this pass)

- Several frontend data loads intentionally use empty `.catch(() => {})` handlers. These can hide failed API calls and make screens appear empty instead of showing an error. Recommended next hardening pass: surface non-401 fetch errors consistently.
- Some backend modules intentionally swallow exceptions in fallback/discovery paths. These should be reviewed individually so expected fallback behavior is distinguished from operational errors.
- The project should add a permanent frontend E2E suite (Playwright is a good fit) covering Login → Tenant/User Admin → Ask/Genie → Pin → Dashboard, plus invalid-form cases.

## Modified files

- `frontend/src/lib/validation.ts` (new)
- `frontend/src/lib/api.ts`
- `frontend/src/pages/Login.tsx`
- `frontend/src/pages/AdminPages.tsx`
- `frontend/src/components/CredentialsModal.tsx`
- `frontend/src/pages/UseCasesPage.tsx`
- `frontend/src/pages/ChatPage.tsx`
- `frontend/src/pages/GeniePage.tsx`
- `frontend/src/pages/DashboardPage.tsx`
- `backend/app/routers/admin.py`
- `backend/app/routers/use_cases.py`
- `backend/app/routers/auth.py`
