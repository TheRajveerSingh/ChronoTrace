# ADR-002: Use JWT for logins

- Status: Superseded by ADR-003
- Date: 2024-01-22

## Context

Customers need to stay logged in (PROJ-104).

## Decision

Issue a signed JWT when a customer logs in.

## Consequences

The server stores nothing, but a token cannot be cancelled before it expires.
