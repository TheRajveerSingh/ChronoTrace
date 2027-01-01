# ChronoTrace

Stop guessing and ChronoTrace it. Because every bug has a history.
Context isn't just necessary; it is the lens through which code becomes meaningful.

**ChronoTrace shows you why a piece of code exists.** Point it at a file, and it finds the chat messages, tickets, meetings and decisions behind that file, and lays them out as one timeline. You can explore the timeline in your browser, or let an AI assistant use it to answer your questions.

![A file's history as a timeline: a Slack discussion, a ticket, a decision, the code change, and a later meeting that changed the decision](docs/timeline.png)

**Contents:** [The problem](#the-problem) · [Our solution](#our-solution) · [See it solve real problems](#see-it-solve-real-problems) · [The demo project](#the-demo-project) · [How it works](#how-it-works) · [Does it help?](#does-it-help) · [How the idea developed](#how-the-idea-developed) · [Try it yourself](#try-it-yourself) · [Use it on your own project](#use-it-on-your-own-project) · [Limits](#limits)

## The problem

Imagine you have just joined a small online shop. A customer in Germany complains: they were charged 20% tax, but the German rate is 19%. You open the code:

```python
TAX_RATE = 0.20


def calculate_tax(amount):
    return round(amount * TAX_RATE, 2)
```

Nothing is broken. There is no error, the maths is right, and a debugger will find nothing. So is 20% a mistake, or did somebody choose it? If you change it, what else goes wrong?

**The code tells you what it does. It cannot tell you why.** The answer does exist, but it is scattered:

| Where | What it says |
|---|---|
| Slack, January | "We only sell in the UK for now, so can we keep it simple?" |
| A decision record, January | Charge a flat 20% on every order. Status: **Accepted** |
| A meeting, June | Charge tax by the customer's country instead |
| A Jira ticket, June | Charge tax by customer country. Status: **To Do** |
| Slack, June | "Haven't started PROJ-140. The release is taking all my time, so I'll look into that later." |

Put together, it is obvious: the business changed its mind, and the code never caught up. But nobody sees those five things together. Worse, the official decision record still says the old rule is right.

This hurts two kinds of people:

- **Newcomers**, who can read the code but don't know the story behind it, and spend their first weeks asking around.
- **Experienced developers**, who lose hours on code that is technically right but no longer does what the business wants.

The usual ways to find out each fall short:

| You could... | But... |
|---|---|
| Read the Git history | It says who changed a line and when. The reason is often just "See ADR-001", or "Tweak retries". |
| Search Slack and Jira | You must already know which words to look for, and each tool only knows about itself. |
| Ask a colleague | They may have forgotten, or left. |
| Ask an AI assistant | If it only sees the code, it can only guess, and the guess sounds confident. |

## Our solution

The pieces are already connected, just not by any tool. A commit message mentions a ticket. The ticket mentions a meeting. The meeting mentions a decision record. **ChronoTrace finds those connections and follows them for you.**

It was built around a few problems we had to solve on the way:

| Challenge | What we did |
|---|---|
| The sources don't know about each other | Everything is loaded into one place, and linked where one item names another |
| People don't always name the ticket | If the same person wrote similar words at about the same time, it is linked as a guess |
| A guess can mislead you | Every link shows its reason, and guesses are always marked **Possible link** |
| Chats are full of "thanks" and "lunch?" | Small talk is hidden, but short decisions such as "Approved." are kept |
| People decide things in ordinary words | An AI assistant can read a meeting and save its decisions, each with an exact quote that ChronoTrace checks |
| Sometimes nobody wrote down a reason | It says so, instead of making one up |

## See it solve real problems

These use the sample shop that comes with this repository. The company is fictional, but the screenshots show the real tool.

### 1. "Why was a German customer charged the wrong tax?"

Open `shop/tax.py`, the file from the story above:

![The timeline from the flat tax decision to the June meeting, the unstarted ticket and the Slack message that postponed it](docs/overcharged.png)

**What you learn:** the 20% was chosen on purpose, when the shop only sold in the UK. On 5 June, a meeting decided to charge by country instead. The ticket for it, PROJ-140, is still "To Do", because the release came first.

So this is not a calculation bug. It is a decision that was never carried out. ChronoTrace also puts a **Discussed again later** label on the old decision record, so you don't trust it just because it says "Accepted".

### 2. "Can I delete this file?"

The loyalty points trial failed. Its ticket is closed and the feature is switched off. `shop/loyalty.py` looks like dead code:

![The loyalty file's timeline, ending with a meeting where the team decided to keep the code](docs/delete.png)

**What you learn:** the last event changes everything. In a later meeting, someone asked to delete this code. The answer was yes, and then: *"Hang on, actually, no. Marketing may want to try it again in autumn. Leave it in."* Nobody updated the ticket.

Further down the same page, ChronoTrace shows what would break:

![Two places in shop/orders.py that use the loyalty file](docs/uses.png)

### 3. The same question, asked to an AI assistant

Connect ChronoTrace to an AI assistant, and you can simply ask. This is a real answer:

![An assistant answers "Not yet", names the code that would break, quotes the meeting, and says who to ask](docs/assistant.png)

It doesn't just say no. It names the lines that would break, quotes the decision, notices that "autumn" is long past, and tells you who to ask.

### 4. "Why does this retry seven times?"

![A page that says: No ticket, decision or discussion explains these commits](docs/no-reason.png)

**What you learn:** nobody recorded a reason. That is useful too. You can stop searching, and you know who to ask: Tom, who made the change.

### 5. "Where do I even start?"

Search everything at once, by file name, ticket, person or any word:

![Searching for "login" finds a feature, a file, a decision, commits, a Slack message, a ticket and a meeting](docs/search.png)

## The demo project

The examples above are small. [RideLine](<Demo Project/RideLine/README.md>) is a whole one: a bus ticket company with a working website, and a problem to solve.

![RideLine's cancel page promises free cancellation until 24 hours before departure, but offers only half the money back 30 hours before](<Demo Project/RideLine/pictures/problem.png>)

A passenger is promised a full refund and offered half. The code runs, and its tests pass. There is an obvious one-line fix, and it would break a contract that the code never mentions. ChronoTrace shows why, and what to do instead.

[Read the whole story, or try to solve it yourself](<Demo Project/RideLine/README.md>).

## How it works

```mermaid
flowchart LR
    S[Slack] --> L[Load and link]
    J[Jira] --> L
    M[Meetings] --> L
    G[Git and decision records] --> L
    L --> D[(DuckDB: full text)]
    D --> N[(Neo4j: links)]
    D --> Q[Trace]
    N --> Q
    Q --> A[AI assistant, over MCP]
    Q --> B[Timeline page]
    Q --> C[Command line]
```

1. **Load.** ChronoTrace reads your Git history, decision records, Jira tickets, Slack messages and meeting transcripts.
2. **Link.** It looks for connections between them, and records the reason for each one.
3. **Trace.** You name a file. It starts at the commits that changed the file, and follows the links from there.

Two databases share the work. [DuckDB](https://duckdb.org) keeps the full text and is good at searching it. [Neo4j](https://neo4j.com) keeps only the links and is good at following them from one item to the next.

| A link is made when | Shown as |
|---|---|
| The text names a ticket or decision record, such as PROJ-140 | Certain |
| Two tickets are linked in Jira | Certain |
| The text names a recent meeting by its title | Near certain |
| A reader of a meeting judged which ticket a decision is about | Possible link |
| The same person used similar words within two days | Possible link |

**Your data:** everything is stored on your own computer, and ChronoTrace only reads from Slack, Jira and Git. If you connect an AI assistant, that assistant sees the answers it asks for.

<details>
<summary>New to some of these words?</summary>

- **Commit:** a saved change to the code, with a short message.
- **Jira ticket:** a task or bug report, with a name such as PROJ-140.
- **ADR (architecture decision record):** a short document that records a technical decision and the reasons for it.
- **MCP (Model Context Protocol):** a standard way to give an AI assistant extra tools. ChronoTrace is one such tool.

</details>

## Does it help?

We asked an AI assistant 13 questions about the sample shop, twice each, in three setups:

| The assistant had | Correct answers | Cost per answer |
|---|---|---|
| Only the code and its Git history | 10 of 26 | $0.020 |
| The same, plus all the raw Slack, Jira and meeting files | 26 of 26 | $0.055 |
| The code, plus **ChronoTrace** | **26 of 26** | **$0.025** |

With only the code, it said both times that the outdated tax decision could still be relied on. With ChronoTrace, it got every question right, for about half the cost of reading all the raw files.

This is a small test on a small, fictional project that was written together with the questions. It shows that the missing context matters. It does not show how much time a developer would save. See [the full results and their limits](eval/results.md).

## How the idea developed

It began with one question: why do good programmers take so long to understand, or debug, a codebase they didn't write? The answer was rarely the code itself. It was the missing context around it.

The thinking behind the project is kept in this repository:

1. **Brainstorming.** Is context really needed to debug code? Why look back at old mistakes at all? [These questions](<Initial Documentations/Stage1_Brainstorming/01.2_ChronoTrace_WordDocumentation.pdf>) came first, followed by whether to build [an MCP server or a website](<Initial Documentations/Stage1_Brainstorming/04_MCP or Website.md>).
2. **Planning.** The [full plan](<Initial Documentations/Stage2_Planning/ChronoTrace_Building1.pdf>) describes the problem and the goals. The [architecture](<Initial Documentations/Stage2_Planning/ArchitectureDiagram_ChronoTrace.jpg>) and [data flow](<Initial Documentations/Stage2_Planning/DFD_ChronoTrace.jpg>) diagrams show the first design.
3. **Building.** Most of that design survived: the two databases, the noise filter, and the links between people, tickets, decisions and code. Some of it changed once it met real data.

| The plan | What we built | Why |
|---|---|---|
| A language model inside ChronoTrace decides which database to ask | The AI assistant picks a tool by itself | The assistant already does this well, so a second model would only add cost and delay |
| Only an MCP server, no website | An MCP server, a command line and a local timeline page | Seeing the links makes it easier to judge whether to trust them |
| Remove noisy messages | Hide them, and keep whole threads | "Approved." looks like small talk until you read the question above it |
| Links such as "fixes" or "implements" | Links that say "mentions", with the reason shown | The text shows that two things are connected, but not always how |
| Tell developers that code is safe to delete | Show what uses it, and what was decided | Nobody can promise that it is safe, and a closed ticket doesn't mean unused code |

The plan also set goals, such as cutting debugging time by 70%. Those are still goals. What has been measured so far is in [Does it help?](#does-it-help)

## Try it yourself

### Set it up

You need [uv](https://docs.astral.sh/uv/), Git and Docker Desktop.

1. Copy `.env.example` to `.env` and choose a `NEO4J_PASSWORD` of at least 8 characters.
2. Start Neo4j: `docker compose up -d --wait`
3. Check the connections: `uv run chronotrace doctor`
4. Build the sample shop's Git history: `uv run chronotrace sample`
5. Load the sample shop: `uv run chronotrace load --meetings sample_data/informal_meetings`
6. Open the timeline page: `uv run chronotrace ui shop/tax.py`

You can now follow the first, second, fourth and fifth problems above yourself. In the second, the meeting only appears once its decisions have been saved, as shown under [With an AI assistant](#with-an-ai-assistant).

To load the demo project instead, run `uv run chronotrace demo`.

### The timeline page

`uv run chronotrace ui shop/tax.py` opens a file's story as a timeline. Curves join linked events, and dashed ones are guesses. Click an event to read it in full and see why it is linked. The page is read-only and can only be opened from your own computer.

| Key | Action |
|---|---|
| `/` | Search |
| Up, Down | Move through the timeline |
| Esc | Close the search |

### On the command line

| Command | What it does |
|---|---|
| `uv run chronotrace why shop/tax.py` | Tells the story of a file, ticket, decision, commit or feature |
| `uv run chronotrace impact shop/tax.py` | Shows what uses a Python file or function |
| `uv run chronotrace find tax --since 2024-06-01` | Searches every source |

### With an AI assistant

ChronoTrace works with assistants that support MCP. Add this to your assistant's MCP settings, with the full path to this folder:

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

Then try this:

1. Ask: "Read the release check-in meeting and save its decisions."
2. Ask: "Can I delete shop/loyalty.py?"
3. Open the file again with `uv run chronotrace ui shop/loyalty.py`. The meeting is now part of its story.

## Use it on your own project

### Load a repository

This loads one year of Apache Kafka. It replaces the sample; run `load` with no options to go back.

```
uv run chronotrace load --repo https://github.com/apache/kafka.git --since 2026-01-01 --jira https://issues.apache.org/jira --project KAFKA
```

The first run downloads the whole Git history, which can take 20 minutes. Later runs only fetch what is new.
`--repo` also accepts a local folder, and `--jira` and `--project` can be left out.

### Add your Slack messages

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

### Add your meetings

Put transcripts in a folder, one `.md` file each, and add `--meetings <folder>` to any `load` command. The format is:

```
# Pricing review

Date: 2024-06-05
Attendees: Priya Nair, Marcus Lee

[14:06] Marcus Lee: Decision: charge tax by the customer's country.
```

Lines that start with `Decision:` or `Action:` are picked up by themselves. For everything people say less formally, ask your AI assistant to "read the release check-in meeting and save its decisions". Every saved point must quote the transcript exactly, or it is refused. Which ticket it belongs to is a judgement, so that is shown as a possible link. Notes are kept when you load again.

## Limits

ChronoTrace is in early development.

- It can only find what was written down. A decision made in a hallway is lost.
- Jira sites that need a login are not supported yet, and neither are transcript files straight from Zoom or Teams.
- Slack and Jira are read when you run `load`, not continuously. An AI assistant can also look up single Jira tickets live.
- "What uses this file" works for Python only. The timeline works for any language.
- It never tells you that deleting something is safe. Other projects may use the code without ChronoTrace knowing.

## Tests

Run the tests with `uv run pytest`. The graph tests start a temporary Neo4j of their own, and are skipped if Docker is not running. Stop Neo4j with `docker compose stop`; its data is kept.

## Layout

| Folder or file | Contents |
|---|---|
| `src/chronotrace` | The application |
| `sample_data` | A fictional shop's Slack, Jira, meetings and Git history |
| `sample_data/informal_meetings` | One more meeting, for the demo |
| `eval/questions.toml` | Questions about the shop, with the answers and sources we expect |
| `eval/results.md` | How well an assistant answers them, with and without ChronoTrace |
| `Demo Project` | RideLine, a bus ticket company with a problem to solve |
| `docs` | The pictures on this page |
| `Initial Documentations` | Brainstorming and planning documents |
