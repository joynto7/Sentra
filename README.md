# Sentra — AI Security & Testing Platform

Sentra finds, evidences, fixes and re-verifies security weaknesses in LLM-based
applications (chatbots, RAG systems and tool-using agents) that you own or are
authorized to test.

**Core loop:** register target → map attack surface → threat model → test → evidence →
risk score → remediate → retest (before / after).

## Modules

| ID | Module | ID | Module |
|---|---|---|---|
| M1 | User & Organization Management | M7 | Risk Analysis & Visualization |
| M2 | Target Management | M8 | Remediation & Verification (Sentra Shield) |
| M3 | Threat Modeling | M9 | Reporting, Notifications & Integrations |
| M4 | Security Test Library | M10 | Administration, Audit & Compliance |
| M5 | Campaign Management & Execution | M11 | Security Lab & Benchmark |
| M6 | Detection, Findings & Evidence | | |

## Technology

| Part | Technology |
|---|---|
| Web application | Next.js, TypeScript, Tailwind CSS, shadcn/ui |
| API server | Python, FastAPI, SQLAlchemy, Alembic |
| Background work | Celery, Redis |
| Database | PostgreSQL |
| LLM layer | LiteLLM, Ollama |
| Everything else | Docker Compose, GitHub Actions |

## Repository layout

```
backend/    API server, module packages, workers, migrations, tests
frontend/   web application
shield/     Sentra Shield gateway
cli/        Sentra CLI for the CI/CD security gate
lab/        intentionally vulnerable lab targets
deploy/     configuration for Docker services
```

## Getting started

You need Git, Docker Desktop and Node.js 22 or newer.

```bash
git clone https://github.com/joynto7/Sentra.git
cd Sentra
docker compose up -d          # database, Redis, mail catcher, API, worker
cd frontend
cp .env.example .env.local
npm ci
npm run dev                   # web application
```

| What | Address |
|---|---|
| Web application | http://localhost:3000 |
| API documentation | http://localhost:8000/api/docs |
| E-mails sent in development | http://localhost:8025 |

Run the backend tests with `docker compose run --rm api pytest`.

Optional parts of the stack start with a Compose profile:

| Profile | Starts | Command |
|---|---|---|
| `lab` | the four vulnerable lab targets, in an isolated network | `docker compose --profile lab up -d` |
| `shield` | the Sentra Shield gateway | `docker compose --profile shield up -d` |
| `monitoring` | Prometheus and Grafana | `docker compose --profile monitoring up -d` |
| `web` | the web application in a container instead of `npm run dev` | `docker compose --profile web up -d` |

## Demo: Halcyon Bank

Halcyon Bank is a fictional bank, the same one the UI screens use. The demo seed creates it
with one account for each role, deploys the lab targets into it and launches its first
campaign. Every account and every piece of data is made up.

```bash
docker compose --profile lab up -d                   # the stack and the Lab zone
docker compose run --rm api python -m app.demo       # seed Halcyon Bank
```

You can run the seed again at any time: it only adds what is missing. Add `--no-run` to skip
the first campaign. The command refuses to run when `ENVIRONMENT=production`.

Every demo account's password is **`Halcyon-Demo-Lantern-26`**.

| Account | Person | Role |
|---|---|---|
| `arif.hasan@halcyon.example.com` | Arif Hasan | Security Analyst |
| `maya.chen@halcyon.example.com` | Maya Chen | AI Application Developer |
| `sofia.alvarez@halcyon.example.com` | Sofia Alvarez | Security Manager |
| `tom.reed@halcyon.example.com` | Tom Reed | Organization Administrator |
| `nadia.karim@halcyon.example.com` | Nadia Karim | Platform Administrator (not a member of the bank) |

The seed writes no findings by hand. The lab targets are deployed the same way the Security
Lab's **Deploy** button does it. The first campaign, *Weekly regression — Halcyon Assist (RAG
chatbot)*, is a real run that the workers send to the RAG chatbot lab target. Its findings,
evidence and risk score come from the detection engine, the same way they would for a real
target.

> Campaign runs currently send only to ready Sentra Security Lab deployments at their fixed local
> endpoints; ordinary registered targets are refused before any campaign attempt is sent. The
> built-in templates for scenarios the lab doesn't model yet remain empty, so those tests are
> skipped with reasons in the run summary. The LLM judge and adaptive agent also need models
> assigned to their tasks; deterministic checks can still run without them.

### Demo walkthrough: the core loop

1. **Register and verify**: log in as **Arif**. Open **Security Lab** to see the four lab
   targets, verified and ready, each with its documented known vulnerabilities. Open
   **Targets** to see each one's profile and history.
2. **Threat model**: open a target's **Threat model**, generate it, then review and approve it.
   **Recommendations** shows which test suites cover each threat and which threats have no test
   yet.
3. **Test**: open **Campaigns** and then the seeded campaign's run. Follow it live, including
   attempts sent, budget used and findings so far, and pause, resume or stop it. Use
   **Campaigns → New** to build another campaign, for example against the support agent with
   the adaptive testing agent turned on.
4. **Evidence**: open **Findings**, then a finding. Its **Evidence** tab shows the attempts, the
   replies, the tool calls and each detection method's result, with secrets masked. Confirm the
   finding, or mark it as a false positive, adjust its severity or assign it to Maya. Every
   action appears under **Activity**.
5. **Risk**: **Risk Dashboard** shows findings by severity, category and status, the risk score of
   each target and the trends. **Attack Paths** and **Framework Coverage** show how the
   weaknesses connect and which OWASP and MITRE ATLAS categories were tested.
6. **Remediate**: open **Remediation** for a confirmed finding. Log in as **Maya** to review and
   edit the proposal, then as **Sofia** to approve it. Deploy gateway fixes as a Sentra Shield
   policy (start the `shield` profile first).
7. **Retest (before / after)**: the retest runs on its own. **Remediation → Retest** compares
   the attack success rate, the risk score and the effect on benign requests before and after.
   A policy can be rolled back from **Sentra Shield**.
8. **Report**: **Reports** creates the executive and technical reports, as PDF or JSON, and can
   schedule them. **Integrations** has API keys, webhooks and the CI/CD gate (see
   [cli/README.md](cli/README.md)).

Governance and operations:

- **Tom** (Organization Administrator): **Administration** covers members and roles, required two-step
  verification, retention periods and the *Data and AI* setting. **Audit Log** records every
  security-relevant action and can be exported.
- **Nadia** (Platform Administrator): **Platform** covers system health, LLM providers,
  organizations and their usage limits, and the platform audit log.
- **Security Lab → Benchmarks** runs several testing strategies against the same lab targets.
  It reports discovery rates and false-positive and false-negative rates, and exports them as
  CSV or JSON.

To start the demo over, remove the database volume. This deletes **all** local data:

```bash
docker compose down -v && docker compose --profile lab up -d && docker compose run --rm api python -m app.demo
```

## How we work

1. Every task is a GitHub issue.
2. Each task gets its own branch, for example `feat/fr-2-3-ownership-verification`.
3. Changes reach `main` only through a reviewed pull request; CI must pass.

## License

Copyright (c) 2026 Joynto Ghosh, Md. Azizul Islam and Sumaiyea Binte Faruque.
All rights reserved. This is not open-source software: no part of it may be
used, copied or distributed without written permission. See [LICENSE](LICENSE).
