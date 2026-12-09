"""Chooses TypeScript variable names and CDK construct IDs for services.

The hints, writer prompt and template checks all use these naming rules.
For example, productsTable is the variable the writer uses for the
ProductsTable construct that the checks look for.
"""

import re

from diagram2cdk.schema import Service

# A suffix shows what each variable represents and keeps a service ID like
# "lambda" from clashing with the import alias.
SUFFIXES = {
    "lambda": "Fn",
    "ecs": "Service",
    "ec2": "Instance",
    "s3": "Bucket",
    "dynamodb": "Table",
    "rds": "Db",
    "sqs": "Queue",
    "sns": "Topic",
    "eventbridge": "Bus",
    "step_functions": "StateMachine",
    "kinesis": "Stream",
    "api_gateway": "Api",
    "cloudfront": "Distribution",
    "elb": "Alb",
    "cognito": "UserPool",
}

# The writer uses these aliases to build the imports. The arrow hints and
# API reference use the same names, e.g. apigateway.LambdaIntegration.
MODULES = {
    "cdk": "core",  # Stack and other shared CDK types.
    "apigateway": "aws-apigateway",
    "cloudfront": "aws-cloudfront",
    "cognito": "aws-cognito",
    "dynamodb": "aws-dynamodb",
    "ec2": "aws-ec2",
    "ecs": "aws-ecs",
    "elbv2": "aws-elasticloadbalancingv2",
    "events": "aws-events",
    "iam": "aws-iam",
    "kinesis": "aws-kinesis",
    "lambda": "aws-lambda",
    "rds": "aws-rds",
    "s3": "aws-s3",
    "sfn": "aws-stepfunctions",
    "sns": "aws-sns",
    "sqs": "aws-sqs",
    # CDK modules for wiring services together.
    "elbv2Targets": "aws-elasticloadbalancingv2-targets",
    "lambdaDestinations": "aws-lambda-destinations",
    "lambdaEventSources": "aws-lambda-event-sources",
    "origins": "aws-cloudfront-origins",
    "s3n": "aws-s3-notifications",
    "snsSubscriptions": "aws-sns-subscriptions",
    "targets": "aws-events-targets",
    "tasks": "aws-stepfunctions-tasks",
}


def var_name(service: Service) -> str:
    """Builds a TypeScript variable name from a service ID.

    A Lambda ID of list_products becomes listProductsFn. Keep a suffix
    that's already there, so orders_table becomes ordersTable for DynamoDB.
    If the ID has no ASCII letters or digits, start with resource.

    Args:
        service: The service whose ID and type determine the name.

    Raises:
        KeyError: The service type has no naming suffix, e.g. "unsupported".
    """
    words = re.findall(r"[A-Za-z0-9]+", service.id) or ["resource"]
    name = words[0][0].lower() + words[0][1:]
    name += "".join(word[0].upper() + word[1:] for word in words[1:])
    if name[0].isdigit():
        name = "r" + name  # Make IDs like 3d_jobs valid in TypeScript.
    suffix = SUFFIXES[service.type]
    if not name.lower().endswith(suffix.lower()):
        name += suffix
    return name


def construct_id(service: Service) -> str:
    """Capitalizes the variable name for the CDK construct ID."""
    name = var_name(service)
    return name[0].upper() + name[1:]
