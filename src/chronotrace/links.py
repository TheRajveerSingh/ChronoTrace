"""Find links between sources and record why we believe each one.

method          confidence  meaning
explicit_id     1.0         the text names a ticket or ADR, such as PROJ-101
jira_link       1.0         the tickets are linked in Jira (added when tickets are loaded)
meeting_title   0.9         the text names a recent meeting by its title
shared_context  0.5         a guess: same person, close in time, and similar words
meeting_note    0.6         a reader of the meeting judged what a decision is about (notes.py)
"""

import re
from datetime import timedelta

MEETING_WINDOW = timedelta(days=90)
CONTEXT_WINDOW = timedelta(days=2)
MIN_SHARED_WORDS = 2
STOPWORDS = set(
    "a an and are as at be but by can do does for from has have if in is it its not of on or "
    "our out so that the their them then this to up use was we were when will with you".split()
)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", text.lower()) if len(w) > 1 and w not in STOPWORDS}


def _explicit_ids(items: list[tuple]) -> list[tuple]:
    known = {item_id for item_id, *_ in items}
    # Only look for project keys we have, so "UTF-8" is not mistaken for a ticket.
    projects = {i.removeprefix("jira:").rsplit("-", 1)[0] for i in known if i.startswith("jira:")}
    patterns = [("adr", re.compile(r"\bADR-\d+\b"))]
    if projects:
        names = "|".join(sorted(map(re.escape, projects)))
        patterns.append(("jira", re.compile(rf"\b(?:{names})-\d+\b")))

    rows = []
    for item_id, _, content, _ in items:
        for kind, pattern in patterns:
            for key in sorted(set(pattern.findall(content))):
                target = f"{kind}:{key}"
                if target != item_id:
                    rows.append((item_id, target, "explicit_id", 1.0, key, target in known))
    return rows


def _meeting_titles(items: list[tuple]) -> list[tuple]:
    # A one-word title, such as "Standup", is too common a word to mean that meeting.
    meetings = [
        (i, title, when)
        for i, title, _, when in items
        if i.startswith("meeting:") and len(title.split()) > 1
    ]
    rows = []
    for item_id, _, content, when in items:
        latest = {}
        for meeting_id, title, held_at in sorted(meetings, key=lambda m: m[2]):
            # ADRs carry a date without a time, so compare whole days.
            age = when.date() - held_at.date()
            recent = timedelta(0) <= age <= MEETING_WINDOW
            named = re.search(rf"\b{re.escape(title)}\b", content, re.IGNORECASE)
            if meeting_id != item_id and recent and named:
                latest[title.lower()] = (meeting_id, title)
        rows += [(item_id, m, "meeting_title", 0.9, title, True) for m, title in latest.values()]
    return rows


def _shared_context(con, linked: set[tuple[str, str]]) -> list[tuple]:
    """Guess which earlier discussion led to a ticket, or to a commit that names no ticket."""
    results = con.execute(
        """
        SELECT id, title, reporter, created_at FROM jira_tickets
        UNION ALL
        SELECT id, split_part(message, chr(10), 1), author, committed_at FROM commits
        WHERE id NOT IN (SELECT source_id FROM refs)
        """
    ).fetchall()
    discussions = con.execute(
        """
        SELECT thread_id, string_agg(text, ' ' ORDER BY sent_at), list(DISTINCT author),
               min(sent_at)
        FROM slack_messages WHERE NOT is_noise GROUP BY thread_id
        UNION ALL
        SELECT m.id, transcript, list(p.id), held_at
        FROM meetings m JOIN people p ON list_contains(attendees, p.name)
        GROUP BY m.id, transcript, held_at
        """
    ).fetchall()
    rows = []
    for item_id, title, person, when in results:
        for discussion_id, text, people, started in discussions:
            if (item_id, discussion_id) in linked or person not in people:
                continue
            shared = _words(title) & _words(text)
            if timedelta(0) <= when - started <= CONTEXT_WINDOW and len(shared) >= MIN_SHARED_WORDS:
                evidence = ", ".join(sorted(shared))
                rows.append((item_id, discussion_id, "shared_context", 0.5, evidence, True))
    return rows


def find_links(con) -> None:
    """Fill the refs table. Named tickets that do not exist are kept and marked."""
    items = con.execute(
        "SELECT id, title, content, happened_at FROM all_sources WHERE NOT is_noise ORDER BY id"
    ).fetchall()
    insert = "INSERT INTO refs VALUES (?, ?, ?, ?, ?, ?)"
    certain = _explicit_ids(items) + _meeting_titles(items)
    if certain:
        con.executemany(insert, certain)
    guesses = _shared_context(con, {(row[0], row[1]) for row in certain})
    if guesses:
        con.executemany(insert, guesses)
