"""Puts services/pipeline on sys.path so tests import modules as the Lambdas do."""
from pathlib import Path

import boto3
import pytest
import yaml
from moto import mock_aws

CORE_STACK = Path(__file__).resolve().parents[2] / "infra" / "stacks" / "core.yaml"


class _CfnLoader(yaml.SafeLoader):
    """Reads CloudFormation YAML, ignoring tags such as !Sub."""


_CfnLoader.add_multi_constructor("!", lambda loader, suffix, node: getattr(node, "value", None))


@pytest.fixture
def tables(monkeypatch):
    """Every DynamoDB table in core.yaml, faked by moto and keyed by logical id."""
    for name, value in {"AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test",
                        "AWS_SESSION_TOKEN": "test", "AWS_DEFAULT_REGION": "ap-south-1"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    resources = yaml.load(CORE_STACK.read_text(encoding="utf-8"), _CfnLoader)["Resources"]
    copied = ("BillingMode", "AttributeDefinitions", "KeySchema", "GlobalSecondaryIndexes")
    with mock_aws():
        dynamodb = boto3.resource("dynamodb")
        yield {
            logical_id: dynamodb.create_table(
                TableName=logical_id,
                **{k: r["Properties"][k] for k in copied if k in r["Properties"]})
            for logical_id, r in resources.items() if r["Type"] == "AWS::DynamoDB::Table"
        }
