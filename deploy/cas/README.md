# Turbo EA × KIAM CAS wrapper

Deployment-side CAS integration for Turbo EA. It keeps the official images and
adds:

- a backend wrapper (`cas_boot:app`) that imports the official app, adds
  `GET /api/v1/auth/cas/login.html`, patches the auth cookies with the
  `turboea_signed_in` UX marker, and rewrites `/api/v1/auth/sso/config` to
  advertise the CAS logout URL;
- a copy of the frontend nginx config with the marker check;
- a compose override, a CAS simulator, file logging, read-only diagnostics
  endpoints and tests.

> **Status: local-account model (A1), 2026-12-11.** Every Turbo EA user is a
> local account created by an administrator. CAS only verifies the fingerprint
> identity: its verified email is matched against `users.email`; an active
> match gets the normal Turbo EA JWT, an unknown/inactive user is refused, and
> nothing is auto-created. Role mapping, bootstrap admins and `sso_subject_id`
> are gone. The official `/login` password form remains as the A1 fallback.
> 80 unit/API/UI tests pass in the official `2.201.2` backend image; the
> simulator E2E passes on a clean database; real KIAM login, real CAS logout and
> the browser test matrix are still required before production sign-off.

## Quick start

```bash
cp deploy/cas/config/cas.env.example deploy/cas/config/cas.env
vi deploy/cas/config/cas.env      # fill this deployment's IP/DNS, CAS URLs, tag
./deploy/cas/up-cas.sh
```

`up-cas.sh` sources `cas.env`, then runs:

```bash
docker compose -f docker-compose.yml \
  -f deploy/cas/config/docker-compose.cas.yml up -d backend frontend
```

The official `docker-compose.yml` is untouched; the override only adds the
backend command/env/`/opt/cas` mount and the frontend nginx config mount.
`db` and `edge` are not recreated. No image is rebuilt.

The compose override refuses to start without `CAS_LOGIN_URL`,
`CAS_VALIDATE_URL` and `TURBO_EA_CAS_ALLOWED_DOMAINS`. The service URL is
derived as `TURBO_EA_CAS_PUBLIC_URL` (falling back to `TURBO_EA_PUBLIC_URL`) +
the fixed `/api/v1/auth/cas/login.html`.

Then:

- `https://turbo-ea.example.com/` without the marker → 302 to the CAS login
  page, then back to the original path after CAS success;
- `https://turbo-ea.example.com/login` → local break-glass admin page (A1;
  never redirected to CAS);
- `https://turbo-ea.example.com/api/v1/auth/cas/login.html` → the CAS entry point.

## Layout

```text
deploy/cas/
  src/
    cas_boot.py                 # thin uvicorn entry point
    turboea_cas/                # package, split by responsibility
      config.py                 # env parsing / validation
      models.py                 # CasValidation, CasIdentity
      reasons.py                # canonical reason codes
      urls.py                   # service/login URL + next guard
      parsing.py                # CAS JSON parsing
      identity.py               # email/login/display mapping, domain check
      client.py                 # CAS-2 HTTP client
      cas_log.py                # JSONL file logger
      state.py                  # state store + rate limiter
      cookies.py                # auth marker patch + CAS cookies
      middleware.py             # SSO config response rewrite
      errors.py                 # error page
      runtime.py                # runtime object
      routes.py                 # CAS endpoint branches
      login.py                  # local-account match + session issue
      diagnostics.py            # JSONL log filtering (pure)
      diagnostic_routes.py      # admin-only /diagnostics endpoints
      boot.py                   # wiring into the official app
  config/
    frontend-nginx.conf         # frontend nginx copy + marker check
    docker-compose.cas.yml      # compose override (only deltas)
    cas.env.example             # template; copy to cas.env, never commit
    .gitignore                  # ignores cas.env
  up-cas.sh                     # source cas.env + compose -f ...
  tests/                        # unittest suite (80) + e2e_login.py + Phase 1 spike
  simulator/                    # CAS-1/CAS-2 simulator, certs, control API
  tools/
    probe.py                    # CAS attribute probe (masked by default)
    verify-upgrade.sh           # upgrade verification: compat check + 80 tests
    architecture_gen.py         # design diagram generator
  design/                       # design set; start with 16-implementation-plan.md
  README.md
  UPGRADE.md                    # post-upgrade CAS verification procedure

.github/workflows/cas-tests.yml # independent CAS CI (unit + Postgres/simulator E2E)
```

| File | Purpose |
|---|---|
| `src/cas_boot.py` | Uvicorn entry point (`uvicorn cas_boot:app`) |
| `src/turboea_cas/` | Wrapper package, one module per responsibility |
| `config/frontend-nginx.conf` | Copy of `frontend/nginx.conf` + marker check and exemptions |
| `config/docker-compose.cas.yml` | Compose override (command/env/volumes) |
| `config/cas.env.example` | Environment template; copy to `cas.env` and fill the deployment IP/DNS |
| `up-cas.sh` | Sources `cas.env` and runs the base compose + CAS override |
| `tools/probe.py` | Developer probe for CAS attributes (masked by default; `--raw` for test) |
| `src/turboea_cas/diagnostics_ui.{html,css,js}` | Live operations console assets, inlined by `diagnostic_page.py` under a CSP nonce |
| `tools/diagnostics-prototype.html` | Static design reference for the console (sample data, not served by the app) |
| `tests/` | 80 tests: pure unit, backend-image, simulator, frontend-nginx config, diagnostics, the fixed callback path; plus `e2e_login.py` |
| `simulator/` | CAS-1/CAS-2 simulator and cert generator |
| `design/` | Full design set; start with `design/16-implementation-plan.md` |

## Environment

The full table is in [`design/10-deployment-and-operations.md`](design/10-deployment-and-operations.md).
The important ones:

| Variable | Default | Meaning |
|---|---|---|
| `CAS_LOGIN_URL` | — | CAS-1 `/sso/login` (browser-facing) |
| `CAS_VALIDATE_URL` | — | CAS-2 `/sso/p3/serviceValidate` (backend-facing) |
| `TURBO_EA_CAS_PUBLIC_URL` | `TURBO_EA_PUBLIC_URL` | Public origin of Turbo EA (`scheme://host[:port]`, no path). The service URL is derived as this + `/api/v1/auth/cas/login.html`; register that full address in CAS |
| `CAS_LOGOUT_URL` | — | CAS-1 `/sso/logout`; enables the app-logout redirect |
| `TURBO_EA_CAS_ALLOWED_DOMAINS` | — | **Required**; comma-separated exact domains; EMAIL is the local-account key |
| `TURBO_EA_CAS_ENABLED` | `true` | Kill switch; `false` returns 503 from the CAS route and keeps local login |
| `TURBO_EA_CAS_REQUIRED` | `true` (this package) | Deployment gate: when CAS is enabled but unavailable, `/api/health` returns 503 and the container is unhealthy. Do not turn this off to get a green healthcheck; adapt the wrapper instead |
| `TURBO_EA_CAS_STATE_IN_SERVICE` | `true` (code) / `false` (this package) | Put `?state=` in the service URL. Keep `false` for KIAM: it appends `?ticket=ST-...` blindly, so a service URL with `?state=` produces `...?state=xxx?ticket=...` and swallows the ticket |
| `TURBO_EA_CAS_LOG_DIR` | `/app/data/logs/cas` | JSONL log directory (inside the backend data volume) |
| `TURBO_EA_CAS_LOG_RAW` | `false` | Debug only: also write the raw ticket and the raw CAS-2 response, including attribute values |

## Diagnostics endpoints

Read-only, served by the wrapper. Access is either a Turbo EA admin with
`admin.events`, or `TURBO_EA_CAS_DIAG_TOKEN` (for debug staff without a Turbo EA
account). In a browser, open the base URL and use the token login form; the
form sets a one-hour HttpOnly cookie. API clients may send the token as the
`X-CAS-Diag-Token` header:

```text
GET /api/v1/auth/cas/diagnostics
GET /api/v1/auth/cas/diagnostics/logs?trace_id=C-...&level=WARNING&q=bob&since=24h&limit=200
GET /api/v1/auth/cas/diagnostics/trace/C-...
```

`GET /diagnostics` returns config/log-file summary. `logs` returns the most recent
matching JSONL entries (newest first). `trace` returns one `trace_id` in
chronological order, merging `cas.log` rows with `audit_log` rows matched on
`details.context.trace_id`; every entry carries `source` (`cas.log` or
`audit_log`). With `TURBO_EA_CAS_LOG_RAW=false` the log holds no ticket and no
raw CAS response; with `true` it holds both, so treat the log and the
diagnostics token as secrets. A browser gets the token login page, then the
live console: it fetches `/logs` and `/trace/{id}` with the same HttpOnly
cookie, showing the trace list, event timeline, parsed CAS response, raw JSON
per event, logout activity (masked user plus login trace; older rows derive it from the login trace), filters (including unreturned attempts) and the result distribution. Displayed times are UTC+8; raw JSON `ts` stays UTC. `curl`/Postman get JSON. A signed-in Turbo EA admin
can open the URL directly because the httpOnly `access_token` cookie is sent by
the browser. Top-level `cas.*` fields keep emails masked (`b***@example.com`);
raw debug fields may contain the full address and attribute values.

Every `cas.*` entry is written by the Turbo EA wrapper, not by CAS-1 or CAS-2.
CAS-internal TGT/TGC/ST issuance is never observed: `cas.callback` means the
browser returned a ticket, `cas.validate.ok` means CAS-2 answered
`authenticationSuccess`, and `ticket_hash` is a hash of the callback ticket.
The trace cannot explain why CAS chose not to show a login form; that is a
CAS/browser-session fact outside Turbo EA’s observation. `auth.sso.*` is the
Turbo EA audit log; the trace endpoint merges it by `trace_id` and labels it
`source=audit_log`, so the two sources stay distinguishable.

```bash
cd ~/tool/turbo-ea-2.201.2
TOKEN=$(curl -sS -H 'Content-Type: application/json' \
  -d '{"email":"admin@example.com","password":"..."}' \
  http://127.0.0.1/api/v1/auth/login \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')

curl -sS -H "Authorization: Bearer $TOKEN" \
  'http://127.0.0.1/api/v1/auth/cas/diagnostics/logs?level=WARNING&limit=20'

# Or, for a debugger without a Turbo EA account:
curl -sS -H "X-CAS-Diag-Token: $TURBO_EA_CAS_DIAG_TOKEN" \
  'http://127.0.0.1/api/v1/auth/cas/diagnostics/logs?level=WARNING&limit=20'
```

The token-login console is implemented; log export and the CAS-2 connectivity
check in `design/15` are not implemented yet.

## Probe

Before setting attribute names, run the probe on a host that can reach both CAS
servers. Values are masked by default; `--raw` is for a test environment.

```bash
python deploy/cas/tools/probe.py \
  --service http://<internal-ip>:8765/login.jsp \
  --cas-login https://ssl.xxx.net:10443/sso/login \
  --cas-validate http://172.18.3.111:27080/sso/p3/serviceValidate
```

## Tests

Pure unit tests (no backend image, no database):

```bash
python3 -m unittest discover -s deploy/cas/tests -t deploy/cas -v
```

Wrapper tests inside the official backend image. The image name below is the
public GHCR one; on the target LAN replace it with the mirror
(`ghcr.1ms.run/vincentmakes/turbo-ea/backend:latest`).

```bash
docker run --rm -v "$PWD/deploy/cas:/opt/cas:ro" \
  -e CAS_LOGIN_URL=https://cas.example/sso/login \
  -e CAS_VALIDATE_URL=http://cas2.example/sso/p3/serviceValidate \
  -e TURBO_EA_CAS_PUBLIC_URL=https://ea.example \
  -e TURBO_EA_CAS_ALLOWED_DOMAINS=corp.local \
  -e TURBO_EA_CAS_LOG_DIR=/tmp/caslogs \
  ghcr.io/vincentmakes/turbo-ea/backend:2.201.2 \
  python -m unittest discover -s /opt/cas/tests -t /opt/cas -v
```

## Upgrade

The full post-upgrade verification procedure is in [`UPGRADE.md`](UPGRADE.md).
The one-command check is a **hard gate**, not advice:

```bash
./deploy/cas/tools/verify-upgrade.sh
```

In a repository checkout it mounts the latest `backend/app` over the image's
app, runs the compatibility spike and the 80-test suite, then checks the
frontend nginx copy. On a package-only machine it tests the image instead; use
`--image-only` to force that, or `--source /path/to/turbo-ea` to mount a
checkout. Pass the on-site registry image (for the intranet:
`ghcr.1ms.run/vincentmakes/turbo-ea/backend:<tag>`). Any failure blocks the
upgrade; adapt the wrapper per `UPGRADE.md` section 6.

1. Pull the new images with `TURBO_EA_TAG` pinned;
2. run the wrapper self-check (it logs `cas.config.loaded` /
   `cas.boot.dependencies_missing`);
3. diff the new frontend image's `/etc/nginx/conf.d/default.conf` against
   `config/frontend-nginx.conf` and merge only the marker block;
4. run the tests and a CAS smoke login.

## Security prerequisites

- Create every user through **Users → Create user** (the first admin may use
  the one-time Register page, then close self-registration in
  **Settings → Authentication**).
- Keep one **local break-glass admin** with a strong password; the local
  `/login` path stays exempt from the marker check (A1 fallback).
- `EMAIL` is required by default; an empty domain allowlist denies every login.
- CAS never creates users and never changes roles. An unknown email is sent to
  `/login`; a disabled/expired account is refused.

## Deployment-level ops page exception

`design/15` describes a future diagnostics HTML page; the current wrapper ships JSON diagnostics endpoints instead. It is a
deliberate exception to the "all UI uses MUI + i18n" rule: it is a deployment
ops page, not a product screen, and it ships outside the React build. It must
carry its own CSP, HTML escaping and `admin.events` authorization.

## Design

- [`design/README.md`](design/README.md) — index and key decisions
- [`design/16-implementation-plan.md`](design/16-implementation-plan.md) — phases, gates, tests, rollback
- [`design/07-provisioning-and-rbac.md`](design/07-provisioning-and-rbac.md) — local-account model, admin-created users, A1 fallback
- [`design/15-cas-logging-and-diagnostics.md`](design/15-cas-logging-and-diagnostics.md) — log file, reason codes, diagnostics
