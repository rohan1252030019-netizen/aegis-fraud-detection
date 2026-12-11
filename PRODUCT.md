# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users
Primary: fraud and AML analysts, investigators and their supervisors at a bank, triaging alerts, investigating suspected money-mule accounts and producing compliance dossiers. Secondary, and the audience the console is currently judged by: academic evaluators and competition judges (VIT Pune EDI/ERI, INCURSION 2027) watching a live demo of that analyst tool. Screens must read at a glance on a projector while staying credible as a dense professional tool.

## Product Purpose
AEGIS detects money-mule accounts and coordinated mule rings by combining temporal rules, an Isolation Forest, a calibrated supervised champion, graph correlation, SHAP attribution and evidence fusion that abstains to human review under missing or shifted evidence. Success is an analyst reaching a defensible, explained, auditable decision on an account quickly.

## Positioning
Honest, fail-closed AML console: it runs fully on premise, verifies generated narratives against the ledger, labels runtime scores as an unvalidated risk index, and routes uncertainty to ABSTAIN_HUMAN_REVIEW instead of a confident number.

## Operating Context
Analyst workstation in a bank's network; Next.js web console (also packaged as an Electron desktop app) over a FastAPI backend. Workflows: dashboard overview, alert triage, account and transaction lookup, case investigation with a 12-stage pipeline trace and evidence fusion panel, graph exploration, model registry and lifecycle, data import, audit chain, system health. Four RBAC roles (viewer, analyst, investigator, admin, plus super admin).

## Capabilities and Constraints
- Every number shown must come from the API or clearly labelled demo/mock data; never synthesize risk curves or metrics.
- Risk levels: critical, high, elevated, moderate, low, plus abstain and unknown; rails: bank and XRPL.
- Theme: light by default with a selectable dark theme (user decision, 2026-12-10).
- Must keep all existing functionality, routes, tests (Vitest, Playwright) and RBAC behavior.

## Brand Commitments
- Name AEGIS and the existing logo assets (`apps/web/public/aegis-logo.png`, `aegis-mark.png`).
- User-pinned visual brief (2026-12-10): premium, minimal, enterprise-grade SaaS in the class of Linear, Stripe, Vercel and Notion without copying them. Neutral palette (white, off-white, soft gray, charcoal, muted accents); color only for actions, status and important information. Explicitly banned: purple/blue/pink AI gradients, glow and neon, glassmorphism, decorative blobs, excessive pills and rounded cards, unnecessary icons or emoji, decorative animation, oversized headings, generic AI dashboard layouts, empty-feeling whitespace.

## Evidence on Hand
Release v2.0.0 evidence under `deliverables/incursion-2027/evidence/` and `docs/evaluation/`. ULB benchmark and synthetic V3.1/V4 results are real; no licensed bank mule dataset has been evaluated. Do not invent customers, deployments or accuracy claims.

## Product Principles
1. Honesty over reassurance: unknown is shown as unknown, never as healthy or zero.
2. Every decision is explainable and traceable to evidence and the audit chain.
3. Density with clarity: analysts scan many records; hierarchy comes from type and layout, not color.
4. Human review is a first-class outcome, not a failure state.

## Accessibility & Inclusion
WCAG 2.1 AA contrast in both themes, full keyboard navigation, visible focus states, reduced-motion respected (already implemented globally).
