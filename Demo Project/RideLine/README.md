# Demo project: RideLine

RideLine sells bus tickets between cities. It has a working website, 19 commits, 18 Jira tickets, four Slack channels, four meetings and three decision records. **It also has a problem that reading the code cannot solve.**

The company and its people are fictional. Everything is in this folder, so you don't need a Jira or Slack account.

![The RideLine website: a list of trips with prices and Book buttons](pictures/website.png)

## The problem

It is 29 December, and customer support writes:

> A passenger cancelled 30 hours ahead and only got half back. She says our own website promised all of it. Is that a bug?

Here is what she saw. The page says cancelling is free until 24 hours before departure. Her bus leaves in 30 hours. And yet:

![The cancel page promises free cancellation until 24 hours before, and right below it offers 14 of the 28 pounds back](pictures/problem.png)

So you open `rideline/cancellation.py`:

```python
FREE_CANCELLATION_HOURS = 48
```

The code says 48 hours, the website says 24, and **all the tests pass**. Which one is right?

## The fix that looks right

Change 48 to 24, and the passenger gets her money back. It is one line, and it is wrong.

This is the payouts page after that change, when two passengers each cancel 30 hours ahead:

![After the one-line fix, both passengers get a full refund and both operators are owed nothing](pictures/one-line-fix.png)

The first row is correct. The second is not: NorthStar Coaches has a contract that still pays it half, which is £17 here. **The quick fix would break that contract, and nothing in the code warns you.**

## What ChronoTrace shows

Ask it about the file:

![The timeline of cancellation.py, with the August meeting selected and its links to the decision record, the ticket and the Slack messages](pictures/history.png)

| When | Where | What happened |
|---|---|---|
| February | Slack, then decision record ADR-002 | One cut-off of 48 hours for everybody, because NorthStar's contract uses it |
| 12 August | Meeting | Cancelling becomes free until 24 hours before, from 1 September |
| 12 August | The same meeting | **NorthStar stays on 48 hours until its contract is renewed** |
| 12 August | Ticket RIDE-38 | Asks for 24 hours. It doesn't mention NorthStar, and it is still "To Do" |
| 20 August | Slack | The other two operators have signed. NorthStar said no |
| 31 August | Commit | Only the website text was changed |
| 27 November | Slack | The ticket is moved to January |

Now the answer is clear. The website is right for most trips, and the code never caught up. But **NorthStar needs its own number**.

ChronoTrace also shows that the payouts code uses the same constant:

```
uv run chronotrace impact rideline/cancellation.py:FREE_CANCELLATION_HOURS
```

The right fix gives each operator its own cut-off. It is in [solution.patch](solution.patch):

| Cancelling 30 hours ahead | Now | One-line fix | Right fix |
|---|---|---|---|
| Coastline passenger paid £28, gets back | £14 | £28 | **£28** |
| NorthStar passenger paid £34, gets back | £17 | £34 | **£17** |
| NorthStar is owed | £17 | £0 | **£17** |

Some work is left that no code can do: pay back the passengers who got too little since 1 September.

## Does it help an AI assistant too?

We gave an assistant (Claude Sonnet) the complaint and asked it to fix the code, three times with the code and its Git history, and three times with ChronoTrace as well.

| The assistant had | Right for both operators | Average cost | Average time |
|---|---|---|---|
| The code and its Git history | 0 of 3 | $0.19 | 1 min 55 s |
| The same, plus **ChronoTrace** | **3 of 3** | $0.34 | 2 min 38 s |

Without ChronoTrace, it gave NorthStar passengers the 24-hour rule every time. It did warn each time that somebody should check what the operators had agreed to. With ChronoTrace, it found the agreement and followed it. That took more time and money, because there was more to read and a bigger change to make.

This is one small test, on a project made to show this kind of problem.

## Try it yourself

First follow steps 1 to 3 of [the setup](../../README.md#set-it-up). Then, from ChronoTrace's main folder:

1. Load RideLine: `uv run chronotrace demo`
2. Open the timeline: `uv run chronotrace ui rideline/cancellation.py`

To see the website and its problem, open a second terminal in `Demo Project/RideLine/code`:

1. Start it: `python -m rideline`
2. Go to http://127.0.0.1:8800, open **My bookings**, and choose **Cancel** on the trip to Brighton.

To see the right fix, run this from ChronoTrace's main folder and start the website again:

```
git apply --directory="Demo Project/RideLine/code" "Demo Project/RideLine/solution.patch"
```

Add `-R` after `apply` to undo it. To go back to the sample shop, run `uv run chronotrace load`.

## More problems to find

Each of these is a mistake that somebody could easily make. Try to answer from the code first, and then open the file in ChronoTrace.

| The question | Open | What you find |
|---|---|---|
| "Seats stay blocked for 12 minutes, not 10. Can I correct that?" (RIDE-44) | `rideline/booking.py` | The two minutes are there on purpose. Without them, the same seat was sold twice |
| "Nothing imports the CSV export. Can I delete it?" (RIDE-45) | `rideline/export.py` | It runs every night, and the auditors need it until March |
| "Why do reminders skip `OP-000`?" | `rideline/reminders.py` | New support staff practise with it, and strangers were getting the texts |
| "ADR-002 says Accepted. Can I rely on it?" | `ADR-002` | No. A later meeting overruled it, and nobody updated it |
| "Why does a payment get 4 attempts?" | `rideline/retry.py` | Nobody wrote it down, and ChronoTrace says so instead of guessing |

The second one, for example. The ticket says the file is replaced, but the last messages say otherwise:

![The export file's timeline ends with finance asking to keep the nightly file, and a scheduled job that runs it](pictures/export.png)

### Let an assistant read a meeting

In the Chloe handover meeting, nobody said "Decision:", and nobody named a ticket. [Connect an assistant](../../README.md#with-an-ai-assistant) and ask it to:

1. "Read the Chloe handover meeting and save its decisions."
2. "A passenger cancelled 30 hours ahead and got half back. What should we fix, and what should we be careful about?"

Then open `rideline/export.py` again. The meeting is now part of its story, marked as a possible link.

## What is in this folder

| Folder or file | Contents |
|---|---|
| `code` | RideLine as it is today. It needs Python 3.11 or newer and nothing else |
| `history` | The same code, commit by commit. `chronotrace demo` turns it into a Git repository |
| `records` | The Jira tickets, Slack messages and meetings |
| `solution.patch` | The right fix, with its tests and a new decision record |
