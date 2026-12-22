"""Short text and choices from Groq, with a deterministic fallback.

Scores, matches and quantities always come from code. The model writes text for people to
read, and may pick from a fixed list. Text that contains a number we did not give the model
is discarded.
"""
import asyncio
import json
import logging
import os
import re

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from groq import AsyncGroq

log = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)

DEFAULT_MODEL = "openai/gpt-oss-20b"
TIMEOUT_SECONDS = 8.0
# Covers the model's hidden reasoning as well as about 60 words of answer.
MAX_TOKENS = 500
MAX_CHARS = 1_000
_RULES = ("Use only the facts given. Do not add numbers, names, places or promises that are not "
          "in them.")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def load_api_key() -> str | None:
    """Read the key from SSM. No key is normal: every agent then uses its fallback."""
    path = os.environ.get("GROQ_API_KEY_PARAM_PATH")
    if not path:
        return None
    try:
        parameter = boto3.client("ssm").get_parameter(Name=path, WithDecryption=True)
    except (BotoCoreError, ClientError) as err:
        log.warning("no Groq key: %s", type(err).__name__)
        return None
    key = parameter["Parameter"]["Value"].strip()
    return key if key.startswith("gsk_") else None


def new_client(api_key: str | None) -> AsyncGroq | None:
    # No retries: the free plan allows 10 requests a minute, so waiting rarely helps.
    return AsyncGroq(api_key=api_key, timeout=TIMEOUT_SECONDS, max_retries=0) if api_key else None


def _numbers(text: str) -> set[float]:
    return {float(n) for n in _NUMBER.findall(text)}


class Llm:
    def __init__(self, client: AsyncGroq | None, model: str | None = None):
        self._client = client
        self._model = model or os.environ.get("GROQ_MODEL") or DEFAULT_MODEL

    async def write(self, *, role: str, facts: str, fallback: str) -> tuple[str, bool]:
        """Return (text, simulated). `facts` is everything the model may use."""
        answer = await self._ask(f"{role} Write at most 2 short sentences of plain text. "
                                 f"{_RULES}", facts)
        text = self._checked(answer, facts)
        return (fallback, True) if text is None else (text, False)

    async def choose(self, *, role: str, facts: str, choices: tuple[str, ...],
                     fallback: tuple[str, str]) -> tuple[str, str, bool]:
        """Return (choice, reason, simulated). The choice is always one of `choices`.

        Needs a model with strict structured outputs, such as the default one.
        """
        schema = {
            "type": "object", "additionalProperties": False, "required": ["choice", "reason"],
            "properties": {"choice": {"type": "string", "enum": list(choices)},
                           "reason": {"type": "string"}}}
        answer = await self._ask(
            f"{role} Give the reason in at most 2 short sentences. {_RULES}", facts,
            response_format={"type": "json_schema", "json_schema": {
                "name": "recommendation", "strict": True, "schema": schema}})
        try:
            data = json.loads(answer)
            choice, reason = data["choice"], self._checked(data["reason"], facts)
        except (KeyError, TypeError, ValueError):
            choice = reason = None
        if choice not in choices or reason is None:
            return *fallback, True
        return choice, reason, False

    @staticmethod
    def _checked(text: str | None, facts: str) -> str | None:
        """The text on one line, or None if it cannot be shown."""
        if not isinstance(text, str):
            return None
        text = " ".join(text.split())
        if not text or len(text) > MAX_CHARS:
            return None
        if not _numbers(text) <= _numbers(facts):
            log.warning("Groq answer discarded: it contained numbers we did not provide")
            return None
        return text

    async def _ask(self, system: str, facts: str, **options) -> str | None:
        """The raw answer, or None if there is no key or the call failed or was cut off."""
        if self._client is None:
            return None
        if self._model.startswith("openai/gpt-oss"):
            options |= {"reasoning_effort": "low", "include_reasoning": False}
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                answer = await self._client.chat.completions.create(
                    model=self._model, temperature=0.3, max_completion_tokens=MAX_TOKENS,
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": facts}],
                    **options)
            choice = answer.choices[0]
        except Exception as err:  # any AI failure must leave the SOS unaffected
            log.warning("Groq call failed: %s", type(err).__name__)
            return None
        if choice.finish_reason != "stop":
            log.warning("Groq answer cut off: %s", choice.finish_reason)
            return None
        return choice.message.content
