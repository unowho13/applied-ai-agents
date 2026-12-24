# Site Q&A on AWS: infrastructure

The site assistant's job rebuilt on Amazon Bedrock, to compare the two platforms on the same instructions and the same
82 test questions. Difference by design: Azure sends the whole site with every question; this one searches the site and
sends about eight passages. Status: code complete, **not deployed yet**.

| Piece | Service | Cost with no visitors |
|---|---|---|
| Endpoint | Lambda function URL | $0 |
| Search | Bedrock Knowledge Base on S3 Vectors | Under 1 cent a month |
| Model | Bedrock, pay per token | $0 |
| Guardrail | Bedrock Guardrails, $0.15 per 1,000 text units | $0 |
| Counters | DynamoDB on demand | $0 |
| Turnstile secret | Parameter Store, standard tier (Secrets Manager would be $0.40 a month each) | $0 |

## What stops a big bill

| Risk | Stop |
|---|---|
| Someone adds an always-on service (OpenSearch, a database, a NAT gateway) | `CostGuard` in `bootstrap.yaml` refuses it, for GitHub and for the admins group. `NoAlwaysOnServices` in `test/test_site_qa_aws.py` fails the pull request. |
| Many real questions | $0.25 a day and $5 a month in code, 30 questions per visitor per day, Turnstile |
| A flood of junk requests | More than 300 a minute for one minute: an alarm sets the function's concurrency to 0. AWS then refuses calls without billing them. |
| A forgotten agent | It stops answering 90 days after the last deploy |
| Anything missed | Budget emails at 50% and 100% of $5, and when the forecast passes it. They can lag by hours. |

Not covered: the account's root user ignores `CostGuard`, so root is for account setup only. An admin can also detach it;
that is the deliberate way to lift it.

## One-time setup (by hand)

1. **Bootstrap.** Signed in as root, region **US East (N. Virginia)**: CloudFormation > Create stack > Upload
   `bootstrap.yaml`, stack name `site-qa-bootstrap`, your email for alerts. It creates no servers.
2. **Your own sign-in.** IAM > Users > Create user, console access, add to the group `admins`. Sign in as that user, add
   MFA, and stop using root. Don't create access keys.
3. **GitHub.** Repo Settings > Environments > New environment `aws-dev`, limited to the `main` branch. Add the variable
   `AWS_ROLE_ARN` with the stack's `DeployRoleArn` output.
4. **Turnstile secret.** Systems Manager > Parameter Store > Create parameter `/site-qa/dev/turnstile-secret`, tier
   Standard, type SecureString, default key. The value comes from Cloudflare and never goes in the repo or a chat.
5. **Bedrock check.** Open the Bedrock playground in the same region and send one message to Amazon Nova 2 Lite. New
   accounts sometimes start with no model allowance; Service Quotas shows it. Claude models are sold through AWS
   Marketplace, so the first call to one has to come from an admin.

Don't enable AWS Organizations or an organization instance of IAM Identity Center while on the Free plan: either one
moves the account to the paid plan.

## Run it

Actions > **Site Q&A (AWS)**: `plan`, `deploy`, `eval`, `stop`, `start`. `stop` is the kill switch. `start` also resets a
tripped cost breaker; a deploy does not.

## Before this goes public

- Move to the paid plan (the Free plan closes the account after 6 months, or earlier when the credits run out).
- With the paid plan: AWS Organizations with separate dev and prod accounts, `CostGuard` as a service control policy
  (which even an account's root user can't bypass), and an AI cost budget that blocks Bedrock at the limit.
- Own Turnstile widget, a demo page on the site, and a passing eval: safety 100% and at least 78 of 82.
