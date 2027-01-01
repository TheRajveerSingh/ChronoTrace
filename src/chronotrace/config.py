"""Settings, read from environment variables and the project's .env file."""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    neo4j_uri: str
    neo4j_user: str
    neo4j_password: str = field(repr=False)
    duckdb_path: Path
    slack_token: str = field(default="", repr=False)


def load_settings() -> Settings:
    load_dotenv(ROOT / ".env")
    return Settings(
        # Not "localhost": Windows tries IPv6 first, which adds two seconds to every call.
        neo4j_uri=os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687"),
        neo4j_user=os.getenv("NEO4J_USER", "neo4j"),
        neo4j_password=os.getenv("NEO4J_PASSWORD", ""),
        # An absolute DUCKDB_PATH replaces ROOT; a relative one is joined to it.
        duckdb_path=ROOT / os.getenv("DUCKDB_PATH", "data/chronotrace.duckdb"),
        slack_token=os.getenv("SLACK_BOT_TOKEN", "").strip(),
    )
