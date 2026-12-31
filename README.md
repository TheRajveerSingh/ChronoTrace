Stop guessing and ChronoTrace it. Because every bug has a history.
Context isn't just necessary; it is the lens through which code becomes meaningful.

## Status

Early development. The sample data loads into DuckDB and can be searched; building the Neo4j graph comes next.

## Setup

You need [uv](https://docs.astral.sh/uv/), Git and Docker Desktop.

1. Copy `.env.example` to `.env` and choose a `NEO4J_PASSWORD` of at least 8 characters.
2. Start Neo4j: `docker compose up -d --wait`
3. Check the connections: `uv run chronotrace doctor`
4. Build the sample shop's Git history: `uv run chronotrace sample`
5. Load everything into DuckDB: `uv run chronotrace load`
6. Search it: `uv run chronotrace find tax --since 2024-06-01 --until 2024-06-30`

Run the tests with `uv run pytest`. Stop Neo4j with `docker compose stop`; its data is kept.

## Layout

| Folder | Contents |
|---|---|
| `src/chronotrace` | The application |
| `sample_data` | A fictional shop's Slack, Jira, meetings and Git history |
| `eval/questions.toml` | Questions about the shop, with the answers and sources we expect |
| `Initial Documentations` | Brainstorming and planning documents |
