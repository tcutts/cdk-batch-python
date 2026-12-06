#!/usr/bin/env python3
import os

import aws_cdk as cdk
from cdk_nag import AwsSolutionsChecks
from research_cdk_example.research_cdk_example_stack import (
    COST_TAG,
    ResearchCdkExampleStack,
)
from research_cdk_example.queue_disabling_budget import (
    BUDGET_REGION,
    QueueDisablingBudgetStack,
)

app = cdk.App()
account = os.getenv("CDK_DEFAULT_ACCOUNT")

# Cross-region references to the budget stack need explicit environments
research_stack = ResearchCdkExampleStack(
    app,
    "ResearchCdkExampleStack",
    env=cdk.Environment(account=account, region=os.getenv("CDK_DEFAULT_REGION")),
)

QueueDisablingBudgetStack(
    app,
    "ResearchCdkExampleBudget",
    job_queue=research_stack.job_queue,
    cost_tag=COST_TAG,
    cost_tag_value=research_stack.cost_tag_value,
    env=cdk.Environment(account=account, region=BUDGET_REGION),
)

cdk.Validations.of(app).add_plugins(AwsSolutionsChecks(app, verbose=True))
app.synth()
