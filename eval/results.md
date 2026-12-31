# Does ChronoTrace help?

Measured on 31 December 2026 with Claude Sonnet, on the sample shop. Each of the 13 questions in
[questions.toml](questions.toml) was asked twice in three setups, which makes 26 answers per setup.
Answers were graded by the same model, which saw the expected answer but not the setup.

| Setup | Correct | Partly | Unknown | Wrong | Model time | Tool calls | Cost |
|---|---|---|---|---|---|---|---|
| Code and Git history only | 10/26 | 6 | 4 | 6 | 8 s | 3 | $0.020 |
| The same, plus raw Slack, Jira and meeting files | 26/26 | 0 | 0 | 0 | 14 s | 6 | $0.055 |
| The same as the first, plus ChronoTrace | 26/26 | 0 | 0 | 0 | 10 s | 4 | $0.025 |

Time, tool calls and cost are medians per answer.

## What this shows

- **The missing context is what matters.** With code alone, fewer than half the answers were
  correct. Asked whether ADR-001 (the flat 20% tax) can still be relied on, the assistant said yes
  both times. The business had decided otherwise in a meeting.
- **ChronoTrace was not more accurate than the raw files.** Both got everything right. Over all 26
  answers, ChronoTrace used about half the cost ($0.68 against $1.32) and 31% less model time.

## What this does not show

- The sample is tiny: 46 records fit easily in one conversation. Real exports would not, so the gap
  to the raw files may be larger on a real project. That has not been measured.
- The sample, the questions and the linking rules were written together, which favours ChronoTrace.
- 13 questions is a small number, and only one model was tested.
- It measures an assistant's answers, not how much time a developer saves.
- Grading varies a little. In a trial run, the code-only setup scored 7/13 because two answers later
  graded "partly" were graded "correct". The other two setups scored 13/13.

To repeat it, see [run.py](run.py).
