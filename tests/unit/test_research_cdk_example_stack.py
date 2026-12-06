import aws_cdk as core
import aws_cdk.assertions as assertions

from research_cdk_example.research_cdk_example_stack import (
    COST_TAG,
    ResearchCdkExampleStack,
)
from research_cdk_example.queue_disabling_budget import (
    BUDGET_REGION,
    QueueDisablingBudgetStack,
)

# example tests. To run these tests, install the dev requirements
# and then run "pytest" in the project root

ACCOUNT = "123456789012"


def make_stacks():
    app = core.App()
    research = ResearchCdkExampleStack(
        app,
        "research-cdk-example",
        env=core.Environment(account=ACCOUNT, region="eu-north-1"),
    )
    budget = QueueDisablingBudgetStack(
        app,
        "research-cdk-example-budget",
        job_queue=research.job_queue,
        cost_tag=COST_TAG,
        cost_tag_value=research.cost_tag_value,
        env=core.Environment(account=ACCOUNT, region=BUDGET_REGION),
    )
    return research, budget


def test_resources_created():
    research, _ = make_stacks()
    template = assertions.Template.from_stack(research)

    template.resource_count_is("AWS::S3::Bucket", 2)

    template.has_resource_properties("AWS::SNS::Subscription", {"Protocol": "email"})

    template.has_resource_properties("AWS::Batch::JobDefinition", {"Type": "container"})

    template.resource_count_is("AWS::Batch::JobQueue", 1)
    template.resource_count_is("AWS::Batch::ComputeEnvironment", 1)
    template.resource_count_is("AWS::Budgets::Budget", 0)
    template.resource_count_is("AWS::SNS::Topic", 1)


def test_budget_stack_disables_remote_queue():
    _, budget = make_stacks()
    template = assertions.Template.from_stack(budget)

    template.resource_count_is("AWS::Budgets::Budget", 1)
    template.resource_count_is("AWS::SNS::Topic", 1)
    template.has_resource_properties(
        "AWS::Lambda::Function",
        {"Environment": {"Variables": {"JOBQUEUE_REGION": "eu-north-1"}}},
    )
