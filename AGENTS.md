# Engineering Agent Instructions — Universal Intelligence Engine (UIE)

These instructions apply to every AI coding agent and human contributor working in this repository. They adapt Andrej Karpathy's publicly discussed LLM-coding observations into enforceable repository practices; this file is a project policy, not an official Karpathy-authored artifact.

## Core operating principles

1. **Think before coding.** Inspect the relevant modules, call graph, provider adapters, schemas, persistence, tests, configuration, and git diff before proposing a change. Identify the actual failure mode and intended outcome; do not guess at architecture.
2. **Simplicity first.** Prefer the smallest complete solution. Reuse established interfaces and provider abstractions. Avoid speculative frameworks, duplicate orchestration paths, unnecessary dependencies, and broad refactors.
3. **Surgical changes.** Change only what the task requires. Preserve public API contracts, provider routing semantics, fallback behavior, tenant boundaries, RBAC, and backward compatibility unless explicitly tasked otherwise.
4. **Goal-driven execution.** Define observable acceptance criteria before implementation. Run relevant unit, integration, type, lint, and security checks as appropriate. Report actual commands and outcomes; never claim a check passed unless it ran and passed.

## Required workflow

- Establish repository, branch, working-tree state, and target environment before editing.
- Read README, pyproject/tool configuration, architecture notes, and relevant tests first.
- Trace requests end-to-end: API entry point, validation, authorization, orchestration, provider adapter, response normalization, and persistence/telemetry.
- For bugs, reproduce or isolate the failure and identify the root cause before editing.
- Keep diffs focused and reviewable; add regression tests for changed behavior.
- Review the final diff for accidental edits, secrets, unsafe logging, debug code, generated artifacts, and unrelated formatting.
- If a required check cannot run, state why and mark it **not verified**. Do not substitute assumptions for evidence.

## UIE architecture, clinical safety, and data boundaries

- UIE is the shared intelligence/orchestration layer; vertical applications such as Oralyn integrate through explicit, versioned contracts rather than duplicating core reasoning logic.
- Enforce authentication, tenant isolation, role-based access, and authorization server-side on every protected route and tool.
- Clinical reasoning and patient-context workflows are Doctor-only. Never expose clinical AI or diagnosis to Patient-facing surfaces.
- Use synthetic, non-identifying data for tests, examples, demos, and provider smoke tests. Never transmit real patient records to unapproved providers or external evaluation services.
- Treat provider output and retrieved content as untrusted data. Validate and normalize outputs; do not allow model text to override system policy, authorization, or tool permissions.
- Keep provider credentials in environment/secret management. Never commit secrets or print them in logs, traces, exception messages, or test output.
- Preserve safe fallback behavior, explicit provider capability checks, timeouts, rate limits, and failure handling. Do not silently downgrade safety or claim a provider is available without a successful health check.
- Do not change production configuration, secrets, database contents, migrations, deployment settings, or live services without explicit authorization.

## Definition of done

A change is complete only when:
- The requested behavior is implemented behind the correct API and authorization boundary.
- Relevant tests and static checks have been run, with results recorded.
- Tenant isolation, provider failure modes, and clinical data boundaries have been checked for affected paths.
- API/schema compatibility and fallback behavior have been considered.
- No unrelated files or behaviors were changed.
- The final diff has been reviewed and limitations are disclosed.

## Communication

Before non-trivial implementation, summarize the observed cause and minimal plan. At completion, report files changed, behavior changed, tests actually run, results, and any remaining unverified items. Be direct; do not report progress as completion.
