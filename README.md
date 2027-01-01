Stop guessing and ChronoTrace it. Because every bug has a history.
Context isn't just necessary; it is the lens through which code becomes meaningful.

## Status

Early development. You can load the sample data, search it, trace code to the decisions behind it on the command line or in the browser, and ask questions through an MCP server. It works with the sample shop, or with a real Git repository and a public Jira site.

## Does it help?

On the sample shop, an assistant with only the code answered 10 of 26 questions correctly. With ChronoTrace it answered all 26. Giving it the raw Slack, Jira and meeting files worked equally well, but cost about twice as much. See [the results and their limits](eval/results.md).

## Setup

You need [uv](https://docs.astral.sh/uv/), Git and Docker Desktop.

1. Copy `.env.example` to `.env` and choose a `NEO4J_PASSWORD` of at least 8 characters.
2. Start Neo4j: `docker compose up -d --wait`
3. Check the connections: `uv run chronotrace doctor`
4. Build the sample shop's Git history: `uv run chronotrace sample`
5. Load everything into DuckDB and Neo4j: `uv run chronotrace load`
6. Search it: `uv run chronotrace find tax --since 2024-06-01 --until 2024-06-30`
7. Ask about a file: `uv run chronotrace why shop/tax.py`
8. See what uses it: `uv run chronotrace impact shop/tax.py`
9. Explore it all in your browser: `uv run chronotrace ui`

## The timeline page

`uv run chronotrace ui shop/tax.py` opens a file's story as a timeline. Curves join linked events, and dashed ones are guesses. Click an event to read it in full and see why it is linked. The page is read-only and can only be opened from your own computer.

| Key | Action |
|---|---|
| `/` | Search |
| Up, Down | Move through the timeline |
| Esc | Close the search |

## Load a real project

This loads one year of Apache Kafka. It replaces the sample; run `load` with no options to go back.

```
uv run chronotrace load --repo https://github.com/apache/kafka.git --since 2026-01-01 --jira https://issues.apache.org/jira --project KAFKA
```

The first run downloads the whole Git history, which can take 20 minutes. Later runs only fetch what is new.
`--repo` also accepts a local folder, and `--jira` and `--project` can be left out.

## Add your Slack messages

1. At [api.slack.com/apps](https://api.slack.com/apps), create an app from a manifest, using the one below.
2. Install it to your workspace, and copy its Bot User OAuth Token into `.env` as `SLACK_BOT_TOKEN`.
3. In each channel you want to load, send `/invite @ChronoTrace`.
4. Add `--slack` to any `load` command, such as `uv run chronotrace load --slack`.

```yaml
display_information:
  name: ChronoTrace
features:
  bot_user:
    display_name: ChronoTrace
oauth_config:
  scopes:
    bot: [channels:read, channels:history, users:read, users:read.email]
```

The app can only read, and only public channels it was invited to. Messages are stored on your computer. Run `load` again to fetch new ones. With `--since`, threads that started before that day are left out. Slack's free plan only gives access to the last 90 days.

## Add your meetings

Put transcripts in a folder, one `.md` file each, and add `--meetings <folder>` to any `load` command. The format is:

```
# Pricing review

Date: 2024-06-05
Attendees: Priya Nair, Marcus Lee

[14:06] Marcus Lee: Decision: charge tax by the customer's country.
```

Lines that start with `Decision:` or `Action:` are picked up by themselves. For everything people say less formally, ask your MCP client to "read the release check-in meeting and save its decisions". Every saved point must quote the transcript exactly, or it is refused. Which ticket it belongs to is a judgement, so that is shown as a possible link. Notes are kept when you load again.

To try it: `uv run chronotrace load --meetings sample_data/informal_meetings`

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
| `get_blast_radius` | What uses a Python file, function or class |
| `read_meeting` | A meeting's transcript, or a list of meetings |
| `save_meeting_notes` | Saving the decisions found in a meeting |
| `get_jira_live` | Tickets as they are in Jira right now, by key or JQL |

## Tests

Run the tests with `uv run pytest`. The graph tests start a temporary Neo4j of their own, and are skipped if Docker is not running. Stop Neo4j with `docker compose stop`; its data is kept.

## Layout

| Folder | Contents |
|---|---|
| `src/chronotrace` | The application |
| `sample_data` | A fictional shop's Slack, Jira, meetings and Git history |
| `eval/questions.toml` | Questions about the shop, with the answers and sources we expect |
| `eval/results.md` | How well an assistant answers them, with and without ChronoTrace |
| `Initial Documentations` | Brainstorming and planning documents |
