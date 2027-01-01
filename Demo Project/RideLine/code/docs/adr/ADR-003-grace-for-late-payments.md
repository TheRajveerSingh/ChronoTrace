# ADR-003: Give late payments two extra minutes

- Status: Accepted
- Date: 2026-05-13

## Context

The same seat was sold twice (RIDE-21). A passenger paid in the last seconds of the hold, the bank
took a minute to answer, and by then the seat had gone to somebody else.

## Decision

Tell passengers they have 10 minutes, but keep the seat for 12. Refuse a payment after that.

## Consequences

Unpaid seats stay blocked a little longer. This replaces ADR-001.
