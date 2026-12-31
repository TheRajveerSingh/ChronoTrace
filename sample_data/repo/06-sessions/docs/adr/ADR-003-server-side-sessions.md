# ADR-003: Use server-side sessions

- Status: Accepted
- Date: 2024-03-04

## Context

Logging out must end a session straight away (PROJ-118). JWT cannot do that. Agreed in the security review on 1 March.

## Decision

Store sessions on the server. This replaces ADR-002.

## Consequences

Every request needs a session lookup.
