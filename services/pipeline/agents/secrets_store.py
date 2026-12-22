"""Secrets from SSM Parameter Store, kept in memory while the Lambda stays warm."""
import functools
import os

import boto3


@functools.cache
def _read(path: str) -> str:
    parameter = boto3.client("ssm").get_parameter(Name=path, WithDecryption=True)
    return parameter["Parameter"]["Value"].strip()


def read_secret(env_name: str) -> str:
    """The secret at the SSM path held in `env_name`. Failures raise and are not cached."""
    return _read(os.environ[env_name])
