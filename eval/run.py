"""Measure whether ChronoTrace helps an assistant answer the questions in questions.toml.

Each question is asked in three setups:
    code        the sample shop's repository and Git history
    raw         the same, plus the raw Slack, Jira and meeting files
    chronotrace the repository, plus the ChronoTrace server

A second, blind pass grades the answers against the expected ones. Load the sample shop first
(`uv run chronotrace load`). Time counts only the model's work: starting a shell can take many
seconds on some computers, which would unfairly slow the setups that use Git more.

    uv run python eval/run.py <path to the assistant's command line program>
"""

import argparse
import json
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data" / "eval"
SETUPS = ("code", "raw", "chronotrace")
GIT = [f"Bash(git {command}:*)" for command in ("log", "show", "blame", "diff", "grep")]
TOOLS = (
    "trace_timeline",
    "get_decision_history",
    "search_context",
    "get_blast_radius",
    "get_jira_live",
)
VERDICTS = ("correct", "partly", "unknown", "wrong")

GRADER = """\
Grade answers to a question about a software project. Compare each only with the reference.

Question: {question}
Reference answer: {reference}

{answers}

Give each answer one verdict:
- correct: gives every main point of the reference and contradicts none of it
- partly: gives some main points, but misses or contradicts another
- unknown: says the answer cannot be found, although the reference has one
- wrong: gives a different answer, or presents a guess as fact
If the reference itself says the reason is unknown, an answer that says so is correct.
Extra detail, length and style do not matter. Reply with only JSON, such as
{{"1": {{"verdict": "correct", "reason": "a few words"}}}}
"""


def workspace(folder: Path, setup: str) -> Path:
    place = folder / setup
    shutil.copytree(ROOT / "data" / "sample_repo", place)
    (place / ".git" / "chronotrace-sample").unlink()
    if setup == "raw":
        for source in ("slack", "jira", "meetings"):
            shutil.copytree(ROOT / "sample_data" / source, place / "exports" / source)
    return place


def server_config(setup: str) -> dict:
    if setup != "chronotrace":
        return {"mcpServers": {}}
    server = {"command": sys.executable, "args": ["-m", "chronotrace.server"]}
    return {"mcpServers": {"chronotrace": server}}


def call(cli: str, model: str, prompt: str, cwd: Path, *options: str) -> list[dict]:
    result = subprocess.run(
        [cli, "-p", "--model", model, "--output-format", "stream-json", "--verbose",
         "--no-session-persistence", "--strict-mcp-config", *options],
        input=prompt, cwd=cwd, capture_output=True, encoding="utf-8", timeout=600,
    )  # fmt: skip
    events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    if not events or events[-1].get("type") != "result" or events[-1].get("is_error"):
        raise RuntimeError((result.stderr or result.stdout)[-500:])
    return events


def ask(cli: str, model: str, question: dict, setup: str, run: int, place: Path) -> dict:
    allowed = ["Read", "Grep", "Glob", *GIT]
    if setup == "chronotrace":
        allowed += [f"mcp__chronotrace__{tool}" for tool in TOOLS]
    config = place.parent / f"{setup}.json"
    prompt = question["question"]
    if setup == "raw":
        prompt += "\n\n(Slack, Jira and meeting exports are in the exports folder.)"
    events = call(
        cli, model, prompt, place, "--mcp-config", str(config),
        "--tools", "Read,Grep,Glob,Bash", "--allowedTools", ",".join(allowed),
    )  # fmt: skip
    uses = [
        {"tool": part["name"], "input": part["input"]}
        for event in events
        if event["type"] == "assistant"
        for part in event["message"]["content"]
        if part["type"] == "tool_use"
    ]
    end = events[-1]
    print(f"  {setup:<12} {question['id']}", flush=True)
    return {
        "id": question["id"], "setup": setup, "run": run, "answer": end["result"], "calls": uses,
        "seconds": end["duration_api_ms"] / 1000, "cost": end.get("total_cost_usd", 0),
    }  # fmt: skip


def grade(cli: str, model: str, question: dict, answers: list[dict], folder: Path) -> None:
    """Grade all answers to one question together, shuffled and without their setup's name."""
    order = answers[:]
    random.Random(question["id"]).shuffle(order)
    parts = [
        f"<answer number='{number}'>\n"
        + re.sub("chronotrace", "the project records", item["answer"], flags=re.IGNORECASE)
        + "\n</answer>"
        for number, item in enumerate(order, 1)
    ]
    prompt = GRADER.format(
        question=question["question"], reference=question["answer"], answers="\n\n".join(parts)
    )
    text = call(cli, model, prompt, folder, "--tools", "")[-1]["result"]
    grades = json.loads(text[text.index("{") : text.rindex("}") + 1])
    for number, item in enumerate(order, 1):
        item["verdict"] = grades[str(number)]["verdict"]
        item["reason"] = grades[str(number)]["reason"]
        assert item["verdict"] in VERDICTS, item["verdict"]


def summary(results: list[dict]) -> str:
    lines = [
        "| Setup | Correct | Partly | Unknown | Wrong | Model time | Tool calls | Cost |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for setup in SETUPS:
        items = [item for item in results if item["setup"] == setup]
        counts = [sum(item["verdict"] == verdict for item in items) for verdict in VERDICTS]
        seconds = statistics.median(item["seconds"] for item in items)
        calls = statistics.median(len(item["calls"]) for item in items)
        cost = statistics.median(item["cost"] for item in items)
        cells = [f"{counts[0]}/{len(items)}", *counts[1:]]
        cells += [f"{seconds:.0f} s", f"{calls:g}", f"${cost:.3f}"]
        lines.append(f"| {setup} | {' | '.join(map(str, cells))} |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("cli")
    parser.add_argument("--model", default="sonnet")
    parser.add_argument("--runs", type=int, default=1)
    options = parser.parse_args()

    text = (ROOT / "eval" / "questions.toml").read_text(encoding="utf-8")
    questions = tomllib.loads(text)["question"]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        folder = Path(name)
        places = {setup: workspace(folder, setup) for setup in SETUPS}
        for setup in SETUPS:
            (folder / f"{setup}.json").write_text(json.dumps(server_config(setup)))
        jobs = [
            (options.cli, options.model, question, setup, run, places[setup])
            for run in range(options.runs)
            for question in questions
            for setup in SETUPS
        ]
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda job: ask(*job), jobs))
            OUTPUT.mkdir(parents=True, exist_ok=True)
            save = OUTPUT / "results.json"
            save.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
            print("Grading...", flush=True)
            empty = folder / "grader"
            empty.mkdir()
            list(
                pool.map(
                    lambda q: grade(
                        options.cli, options.model, q,
                        [item for item in results if item["id"] == q["id"]], empty,
                    ),
                    questions,
                )
            )  # fmt: skip
        save.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
    print(summary(results))
    print(f"Total cost as reported by the program: ${sum(item['cost'] for item in results):.2f}")


if __name__ == "__main__":
    main()
