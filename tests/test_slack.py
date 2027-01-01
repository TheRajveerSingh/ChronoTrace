import duckdb
import httpx
import pytest

from chronotrace import slack as slack_module
from chronotrace.errors import ChronoTraceError
from chronotrace.load import load
from chronotrace.noise import noise_reason
from chronotrace.sample import SAMPLE_DIR, build_sample_repo
from chronotrace.slack import Slack, plain_text

ANA = {"id": "U1", "name": "ana", "profile": {"real_name": "Ana Diaz", "email": "ana@example.com"}}
GUEST = {"id": "U2", "name": "guest", "profile": {"real_name": "Bo Li"}}


def message(ts, text, user="U1", **more):
    return {"type": "message", "ts": ts, "text": text, "user": user, **more}


def workspace(history, replies=(), channels=None):
    """A pretend Slack. The history comes one message per page."""
    channels = channels or [
        {"id": "C1", "name": "payments", "is_member": True},
        {"id": "C2", "name": "random", "is_member": False},
    ]

    def handler(request):
        params = request.url.params
        assert request.headers["Authorization"] == "Bearer xoxb-test"
        match request.url.path.removeprefix("/api/"):
            case "users.list":
                return httpx.Response(200, json={"ok": True, "members": [ANA, GUEST]})
            case "conversations.list":
                return httpx.Response(200, json={"ok": True, "channels": channels})
            case "conversations.history":
                assert params["channel"] == "C1"
                at = int(params.get("cursor", 0))
                cursor = str(at + 1) if at + 1 < len(history) else ""
                body = {"ok": True, "messages": history[at : at + 1]}
                body["response_metadata"] = {"next_cursor": cursor}
                return httpx.Response(200, json=body)
            case "conversations.replies":
                return httpx.Response(200, json={"ok": True, "messages": list(replies)})

    return Slack("xoxb-test", transport=httpx.MockTransport(handler))


def test_messages_join_the_story(tmp_path):
    question = message("1798782835.1", "Is this PROJ-147?", reply_count=1, thread_ts="1798782835.1")
    answer = message("1798782900.1", "Yes, <@U1>. See PROJ-140", "U2", thread_ts="1798782835.1")
    joined = message("1798782800.1", "<@U1> has joined", subtype="channel_join")
    with workspace([message("1798783016.1", "lunch?"), question, joined], [question, answer]) as s:
        data = s.fetch()
    assert data.not_joined == 1
    assert [m["text"] for m in data.channels["payments"]] == [
        "Is this PROJ-147?",
        "Yes, @Ana Diaz. See PROJ-140",
        "lunch?",
    ]

    build_sample_repo(tmp_path / "repo")
    db = tmp_path / "test.duckdb"
    before = load(db, SAMPLE_DIR, tmp_path / "repo")
    after = load(db, SAMPLE_DIR, tmp_path / "repo", slack=data)
    assert after.counts["slack"] == before.counts["slack"] + 3
    assert (after.noise, after.duplicates) == (before.noise + 1, before.duplicates)
    with duckdb.connect(str(db)) as con:
        row = con.execute(
            "SELECT author, thread_id FROM slack_messages WHERE id = 'slack:payments/1798782900.1'"
        ).fetchone()
        assert row == ("slack:U2", "slack:payments/1798782835.1")
        linked = con.execute(
            "SELECT target_id FROM refs WHERE source_id = 'slack:payments/1798782835.1'"
        ).fetchall()
        assert ("jira:PROJ-147",) in linked


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("<@U1> ask <#C9|ops>", "@Ana Diaz ask #ops"),
        ("<@U404> and <!here>", "@someone and @here"),
        ("<https://x.example/browse/PROJ-1>", "https://x.example/browse/PROJ-1"),
        ("<https://x.example/a|the plan>", "the plan (https://x.example/a)"),
        ("a &lt; b &amp;&amp; c", "a < b && c"),
    ],
)
def test_slack_markup_is_made_readable(raw, shown):
    assert plain_text(raw, {"U1": "Ana Diaz"}) == shown


def test_lunch_is_noise_but_a_decision_about_it_is_not():
    assert noise_reason("lunch?", False, set())
    assert not noise_reason("Move the release to after lunch", False, set())


def test_a_busy_slack_is_retried(monkeypatch):
    waits = []
    monkeypatch.setattr(slack_module.time, "sleep", waits.append)
    answers = [
        httpx.Response(429, headers={"Retry-After": "7"}),
        httpx.Response(200, json={"ok": True, "team": "Test"}),
    ]
    with Slack("t", transport=httpx.MockTransport(lambda request: answers.pop(0))) as slack:
        assert slack.team() == "Test"
    assert waits == [7]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"error": "invalid_auth"}, "rejected the token"),
        ({"error": "missing_scope", "needed": "channels:history"}, "channels:history"),
    ],
)
def test_slack_errors_are_explained_without_the_token(body, expected):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": False, **body}))
    with Slack("xoxb-secret", transport=transport) as slack:
        with pytest.raises(ChronoTraceError, match=expected) as error:
            slack.team()
    assert "secret" not in str(error.value)


def test_an_app_in_no_channel_is_explained():
    with workspace([], channels=[{"id": "C2", "name": "random", "is_member": False}]) as slack:
        with pytest.raises(ChronoTraceError, match="/invite"):
            slack.fetch()
