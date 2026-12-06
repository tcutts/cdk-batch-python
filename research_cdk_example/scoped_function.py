from constructs import Construct
from aws_cdk import (
    RemovalPolicy,
    aws_iam as _iam,
    aws_lambda as _lambda,
    aws_logs as _logs,
)


def scoped_function(scope: Construct, id: str, **kwargs) -> _lambda.Function:
    """A Lambda function whose role may only write to its own log group,
    instead of using the AWSLambdaBasicExecutionRole managed policy."""
    log_group = _logs.LogGroup(
        scope,
        f"{id}Logs",
        retention=_logs.RetentionDays.ONE_MONTH,
        removal_policy=RemovalPolicy.DESTROY,
    )
    role = _iam.Role(
        scope,
        f"{id}Role",
        assumed_by=_iam.ServicePrincipal("lambda.amazonaws.com"),
    )
    role.add_to_policy(
        _iam.PolicyStatement(
            actions=["logs:CreateLogStream", "logs:PutLogEvents"],
            resources=[log_group.log_group_arn],
        )
    )
    return _lambda.Function(scope, id, role=role, log_group=log_group, **kwargs)
