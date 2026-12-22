"""Short display text from Groq, with a deterministic fallback.

The model never decides anything: scores, matches and quantities come from code, and the text
is only shown to people. Text that contains a number we did not give the model is discarded.
"""
import asyncio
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
        if self._client is None:
            return fallback, True
        options = {}
        if self._model.startswith("openai/gpt-oss"):
            options = {"reasoning_effort": "low", "include_reasoning": False}
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                answer = await self._client.chat.completions.create(
                    model=self._model, temperature=0.3, max_completion_tokens=MAX_TOKENS,
                    messages=[
                        {"role": "system", "content": f"{role} Write at most 2 short sentences of "
                         "plain text. Use only the facts given. Do not add numbers, names, "
                         "places or promises that are not in them."},
                        {"role": "user", "content": facts}],
                    **options)
            choice = answer.choices[0]
            text = " ".join((choice.message.content or "").split())
        except Exception as err:  # any AI failure must leave the SOS unaffected
            log.warning("Groq call failed: %s", type(err).__name__)
            return fallback, True
        if not text or choice.finish_reason != "stop" or len(text) > MAX_CHARS:
            log.warning("Groq answer unusable: finish=%s chars=%d", choice.finish_reason, len(text))
            return fallback, True
        if not _numbers(text) <= _numbers(facts):
            log.warning("Groq answer discarded: it contained numbers we did not provide")
            return fallback, True
        return text, False
