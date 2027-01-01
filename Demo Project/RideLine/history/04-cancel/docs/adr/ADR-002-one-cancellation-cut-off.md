# ADR-002: Use one cancellation cut-off

- Status: Accepted
- Date: 2026-02-24

## Context

Passengers can cancel (RIDE-7), and operators are paid for late cancellations. Both need a cut-off.

## Decision

Use 48 hours everywhere. Refunds and operator payouts share one constant.

## Consequences

The two sides can never disagree. We cannot give one operator different terms.
