Stop guessing and ChronoTrace it. Because every bug has a history.
Context isn't just necessary; it is the lens through which code becomes meaningful.

## Status

Early development. You can load the sample data, search it, trace code to the decisions behind it, and ask questions through an MCP server. It works with the sample shop, or with a real Git repository and a public Jira site.

## Setup

You need [uv](https://docs.astral.sh/uv/), Git and Docker Desktop.

1. Copy `.env.example` to `.env` and choose a `NEO4J_PASSWORD` of at least 8 characters.
2. Start Neo4j: `docker compose up -d --wait`
3. Check the connections: `uv run chronotrace doctor`
4. Build the sample shop's Git history: `uv run chronotrace sample`
5. Load everything into DuckDB and Neo4j: `uv run chronotrace load`
6. Search it: `uv run chronotrace find tax --since 2024-06-01 --until 2024-06-30`
7. Ask about a file: `uv run chronotrace why shop/tax.py`

## Load a real project

This loads one year of Apache Kafka. It replaces the sample; run `load` with no options to go back.

```
uv run chronotrace load --repo https://github.com/apache/kafka.git --since 2026-01-01 --jira https://issues.apache.org/jira --project KAFKA
```

The first run downloads the whole Git history, which can take 20 minutes. Later runs only fetch what is new.
`--repo` also accepts a local folder, and `--jira` and `--project` can be left out.

## Use it from an MCP client

Add this server to your client's MCP settings, with the full path to this folder:

```json
{
  "mcpServers": {
    "chronotrace": {
      "command": "uv",
      "args": ["run", "--no-sync", "--directory", "<path to this folder>", "python", "-m", "chronotrace.server"]
    }
  }
}
```

| Tool | Use it for |
|---|---|
| `trace_timeline` | The story behind a file, ticket, ADR, commit or feature |
| `get_decision_history` | Only the ADRs, meeting decisions and tickets |
| `search_context` | A word, phrase or person, with optional dates |
| `get_jira_live` | Tickets as they are in Jira right now, by key or JQL |

## Tests

Run the tests with `uv run pytest`. The graph tests start a temporary Neo4j of their own, and are skipped if Docker is not running. Stop Neo4j with `docker compose stop`; its data is kept.

## Layout

| Folder | Contents |
|---|---|
| `src/chronotrace` | The application |
| `sample_data` | A fictional shop's Slack, Jira, meetings and Git history |
| `eval/questions.toml` | Questions about the shop, with the answers and sources we expect |
| `Initial Documentations` | Brainstorming and planning documents |
