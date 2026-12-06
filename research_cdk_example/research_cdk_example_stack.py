from aws_cdk import (
    Stack,
    Size,
    Duration,
    CfnOutput,
    CfnParameter,
    RemovalPolicy, Tags, Token,
    Validations,
    Acknowledgment,
    aws_s3 as _s3,
    aws_s3_notifications as _s3n,
    aws_lambda as _lambda,
    aws_batch as _batch,
    aws_ec2 as _ec2,
    aws_ecs as _ecs,
    aws_iam as _iam,
    aws_sns as _sns,
    aws_events as _events,
    aws_events_targets as _targets,
)
from constructs import Construct
from .scoped_function import scoped_function

COST_TAG="research-stack-id"

class ResearchCdkExampleStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # Create a VPC for everything to go in
        vpc = _ec2.Vpc(self, "ResearchVPC", 
            max_azs=1
        )
        vpc.add_flow_log("FlowLog")

        # Create an EC2 compute resource
        compute_environment = _batch.ManagedEc2EcsComputeEnvironment(
            self,
            "ComputeEnvironment",
            vpc=vpc,
            instance_classes=[_ec2.InstanceClass.C6A],
        )

        Validations.of(compute_environment).acknowledge(Acknowledgment(
            id="AwsSolutions-IAM4[Policy::arn:<AWS::Partition>:iam::aws:policy/service-role/AmazonEC2ContainerServiceforEC2Role]",
            reason="AWS Batch's documented instance role policy for ECS container instances.",
        ))

        compute_environment.tags.set_tag(key=COST_TAG, value=self.node.addr,
                                         apply_to_launched_instances=True)

        # Create a job queue connected to the Compute Environment
        job_queue = _batch.JobQueue(self, "ResearchQueue")
        job_queue.add_compute_environment(compute_environment=compute_environment,
                                          order=1)

        # Create a role for jobs to assume as they run; this role will be needed
        # to access the input and output buckets
        job_role = _iam.Role(
            self,
            "JobRole",
            assumed_by=_iam.ServicePrincipal("ecs-tasks.amazonaws.com"),
        )

        # Create a job definition for the word_count container
        container = _batch.EcsEc2ContainerDefinition(self, "ContainerDefinition",
            image=_ecs.ContainerImage.from_asset("job_definitions/word_count"),
            memory=Size.mebibytes(1000),
            cpu=1,
            job_role=job_role,
        )
        Validations.of(container.execution_role).acknowledge(
            Acknowledgment(
                id="AwsSolutions-IAM5[Resource::*]",
                reason="ecr:GetAuthorizationToken does not support resource-level permissions.",
            ),
            Acknowledgment(
                id=f"AwsSolutions-IAM5[Resource::{self._nag_arn('logs', 'log-group:/aws/batch/job:*')}]",
                reason="AWS Batch writes job logs to streams in the /aws/batch/job log group.",
            ),
        )

        job_def = _batch.EcsJobDefinition(
            self,
            "WordCountJob",
            container=container,
            retry_attempts=3,
            timeout=Duration.days(1),
        )

        # Create input and output buckets. Auto_delete_objects
        # is set to true because this is an example, but is not
        # advisable in production.
        input_bucket = _s3.Bucket(
            self,
            "InputBucket",
            encryption=_s3.BucketEncryption.S3_MANAGED,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
            enforce_ssl=True,
        )

        output_bucket = _s3.Bucket(
            self,
            "OutputBucket",
            encryption=_s3.BucketEncryption.S3_MANAGED,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
            enforce_ssl=True,
        )

        for bucket in (input_bucket, output_bucket):
            Validations.of(bucket).acknowledge(Acknowledgment(
                id="AwsSolutions-S1",
                reason="Example stack; server access logging not required.",
            ))

        # Create the lambda function which will respond to files arriving
        bucket_arrival_function = scoped_function(
            self,
            "BucketArrival",
            runtime=_lambda.Runtime.PYTHON_3_15,
            code=_lambda.Code.from_asset("lambda/bucket_arrival"),
            handler="bucket_arrival.handler",
            # Environment variables tell the lambda where to submit jobs
            # and place output
            environment={
                "JOBDEF": job_def.job_definition_arn,
                "JOBQUEUE": job_queue.job_queue_name,
                "OUTPUT_BUCKET": output_bucket.bucket_name,
            },
        )

        # Send object creation notifications from the input bucket
        # to the lambda function
        input_bucket.add_object_created_notification(
            _s3n.LambdaDestination(bucket_arrival_function),
        )

        # Allow lambda function to submit jobs
        job_def.grant_submit_job(bucket_arrival_function, job_queue)

        # The job reads one input object and writes one output object, so
        # grant only those actions. Object keys are not known in advance.
        job_role.add_to_policy(_iam.PolicyStatement(
            actions=["s3:GetObject"],
            resources=[input_bucket.arn_for_objects("*")],
        ))
        job_role.add_to_policy(_iam.PolicyStatement(
            actions=["s3:PutObject"],
            resources=[output_bucket.arn_for_objects("*")],
        ))
        Validations.of(job_role).acknowledge(*[
            Acknowledgment(
                id=f"AwsSolutions-IAM5[Resource::<{self.get_logical_id(bucket.node.default_child)}.Arn>/*]",
                reason="Jobs process arbitrary object keys uploaded by users.",
            )
            for bucket in (input_bucket, output_bucket)
        ])

        # CDK's singleton handler that configures S3 bucket notifications
        notifications_handler = self.node.try_find_child(
            "BucketNotificationsHandler050a0587b7544547bf325f094a3db834"
        )
        Validations.of(notifications_handler).acknowledge(Acknowledgment(
            id="AwsSolutions-IAM4[Policy::arn:<AWS::Partition>:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole]",
            reason="CDK-managed custom resource handler; its role is not configurable.",
        ))

        # Specify email destination as parameter
        email = CfnParameter(
            self,
            "Notification Email",
            description="Email adress job success/failures will be sent to",
            allowed_pattern=r"\w+(\w+\.)*\w*@(\w+\.)+(\w+)",
        )

        # Create an SNS topic for notifications
        topic = _sns.Topic(self, "JobCompletionTopic", enforce_ssl=True)

        if email.value_as_string != "":
            # Subscribe to it
            _sns.Subscription(
                self,
                "NotifyMe",
                topic=topic,
                protocol=_sns.SubscriptionProtocol.EMAIL,
                endpoint=email.value_as_string,
            )

        # EventBridge between Batch and topic, for success and failure
        _events.Rule(
            self,
            "BatchEvents",
            event_pattern=_events.EventPattern(
                source=["aws.batch"],
                detail_type=["Batch Job State Change"],
                detail={"status": _events.Match.any_of(["SUCCEEDED", "FAILED"])},
            ),
            targets=[_targets.SnsTopic(topic)],
        )

        # Exposed so a QueueDisablingBudgetStack can track and disable this stack
        self.job_queue = job_queue
        self.cost_tag_value = self.node.addr
        Tags.of(self).add(key=COST_TAG, value=self.cost_tag_value)

        # Print out the bucket names
        CfnOutput(self, "InputBucketName", value=input_bucket.bucket_name)
        CfnOutput(self, "OutputBucketName", value=output_bucket.bucket_name)
        CfnOutput(self, "QueueName", value=job_queue.job_queue_name)

    def _nag_arn(self, service: str, resource: str) -> str:
        """Render an ARN in this stack the way cdk-nag prints it in finding IDs."""
        def show(value: str, pseudo: str) -> str:
            return f"<AWS::{pseudo}>" if Token.is_unresolved(value) else value

        partition = show(self.partition, "Partition")
        region = show(self.region, "Region")
        account = show(self.account, "AccountId")
        return f"arn:{partition}:{service}:{region}:{account}:{resource}"
