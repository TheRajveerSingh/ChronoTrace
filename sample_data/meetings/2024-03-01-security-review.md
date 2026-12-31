# Security review

Date: 2024-03-01
Attendees: Marcus Lee, Tom Alvarez, Sofia Rossi

[10:00] Marcus Lee: Morning. Did everyone survive the train strike?
[10:01] Sofia Rossi: Barely. Two hours.
[10:02] Tom Alvarez: So, tokens. We can't cancel a JWT once it's issued.
[10:05] Sofia Rossi: We could keep a block list, but then we're storing state anyway.
[10:07] Marcus Lee: Decision: move logins to server-side sessions.
[10:08] Marcus Lee: Action: Tom writes the ADR and makes the change.
