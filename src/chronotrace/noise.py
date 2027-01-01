"""Decide which Slack messages are noise.

A message is noise only when every word in it is filler, so short decisions such as
"Approved" or "Use Postgres" are always kept.
"""

import re

FILLER = set(
    "all back bye brb cheers coffee cool everyone good great hello hey hi lol lunch morning "
    "nice night ok okay team thank thanks thx ty welcome yay you".split()
)
EMOJI = re.compile(r":[a-z0-9_+'-]+:")


def noise_reason(text: str, is_bot: bool, first_names: set[str]) -> str | None:
    if is_bot:
        return "bot"
    words = re.findall(r"\w+", EMOJI.sub(" ", text).lower())
    if not words:
        return "emoji only"
    if all(word in FILLER or word in first_names for word in words):
        return "small talk"
    return None
