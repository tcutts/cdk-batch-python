from constructs import Construct
from .scoped_function import scoped_function
from aws_cdk import (
    CfnParameter,
    CfnOutput,
    Stack,
    aws_budgets as _budgets,
    aws_lambda as _lambda,
    aws_batch as _batch,
    aws_sns as _sns,
    aws_lambda_event_sources as _les,
    aws_iam as _iam,
)

# CloudFormation supports AWS::Budgets::Budget in only some regions, so the
# budget lives in its own stack in a region that supports it.
BUDGET_REGION = "us-east-1"


# This stack creates a Budget which:
#     * Emails the user when the budget reaches 95%
#     * Disables a job queue (in any region) so that no further work can be submitted
class QueueDisablingBudgetStack(Stack):
    def __init__(
        self,
        scope: Construct,
        id: str,
        job_queue: _batch.JobQueue,
        cost_tag: str,
        cost_tag_value: str,
        **kwargs,
    ):
        super().__init__(scope, id, cross_region_references=True, **kwargs)

        email = CfnParameter(
            self,
            "NotificationEmail",
            description="Email address budget alerts will be sent to",
            allowed_pattern=r"\w+(\w+\.)*\w*@(\w+\.)+(\w+)",
        )
        budgetlimit = CfnParameter(self, "BudgetLimit", default=5, min_value=0, type="Number")

        # Create an SNS topic for budget alerts to go to
        budget_topic = _sns.Topic(self, "BudgetTopic", enforce_ssl=True)
        # Allow Budgets to send to the topic
        budget_topic.grant_publish(
            _iam.ServicePrincipal(
                "budgets.amazonaws.com",
                conditions={
                    "StringEquals": {"aws:SourceAccount": self.account},
                    "ArnLike": {"aws:SourceArn": f"arn:aws:budgets::{self.account}:*"},
                },
            )
        )

        _budgets.CfnBudget(
            self,
            "Budget",
            budget=_budgets.CfnBudget.BudgetDataProperty(
                budget_name=self.stack_name,
                budget_type="COST",
                time_unit="MONTHLY",
                budget_limit=_budgets.CfnBudget.SpendProperty(
                    amount=budgetlimit.value_as_number, unit="USD"
                ),
                # The budget only applies to resources carrying the cost tag:
                cost_filters={"TagKeyValue": [f"user:{cost_tag}${cost_tag_value}"]},
            ),
            notifications_with_subscribers=[
                _budgets.CfnBudget.NotificationWithSubscribersProperty(
                    notification=_budgets.CfnBudget.NotificationProperty(
                        comparison_operator="GREATER_THAN",
                        notification_type="ACTUAL",
                        threshold=95,
                        threshold_type="PERCENTAGE",
                    ),
                    subscribers=[
                        _budgets.CfnBudget.SubscriberProperty(
                            subscription_type="EMAIL", address=email.value_as_string
                        ),
                        _budgets.CfnBudget.SubscriberProperty(
                            subscription_type="SNS", address=budget_topic.topic_arn
                        ),
                    ],
                )
            ],
        )

        # This lambda function will inactivate the queue, preventing further jobs from arriving
        budget_alert_function = scoped_function(
            self,
            "BudgetExceeded",
            runtime=_lambda.Runtime.PYTHON_3_15,
            code=_lambda.Code.from_asset("lambda/budget_exceeded"),
            handler="budget_exceeded.handler",
            environment={
                "JOBQUEUE": job_queue.job_queue_arn,
                "JOBQUEUE_REGION": job_queue.env.region,
            },
        )
        budget_alert_function.add_to_role_policy(
            _iam.PolicyStatement(
                actions=["batch:UpdateJobQueue"],
                resources=[job_queue.job_queue_arn],
            )
        )
        budget_alert_function.add_event_source(_les.SnsEventSource(budget_topic))

        CfnOutput(self, "BudgetAlertTopic", value=budget_topic.topic_name)
