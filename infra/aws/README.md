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
| Our own code adds an always-on service (OpenSearch, a database, a NAT gateway) | `CostGuard` in `bootstrap.yaml` refuses it to GitHub, and `NoAlwaysOnServices` in `test/test_site_qa_aws.py` fails the pull request |
| Someone adds one by hand in the console | Free plan: AWS can't bill at all. Paid plan: a **project spend limit** of $20 a month (the lowest AWS allows) pauses everything. Set it the same day as any upgrade. |
| Many real questions | $0.25 a day and $5 a month in code, 30 questions per visitor per day, Turnstile |
| A flood of junk requests | More than 300 a minute for one minute: an alarm sets the function's concurrency to 0. AWS then refuses calls without billing them. |
| A forgotten agent | It stops answering 90 days after the last deploy |
| Anything missed | Budget emails at 50% and 100% of $5, and when the forecast passes it. They can lag by hours. |

`CostGuard` can't cover a person's own sign-in, because AWS manages those permissions in this account type.

## The account type matters

The account was made with **Sign up for AWS (new)**: sign-in with a Builder ID, resources in a *project*, no root user, one
home Region that AWS picks (US: Ohio, `us-east-2`), and an organization that AWS manages. So:

- MFA belongs to whatever you sign in with (Google, GitHub, Apple, Amazon, or the Builder ID itself).
- IAM users can't sign in to the console. None are needed.
- We can't write service control policies, or use the budget that blocks Bedrock.
- S3 Vectors isn't on AWS's supported-services list. `access-check.sh` settles it. If it's refused, the search index
  moves into the function itself: about 200 passages is small enough, and it costs nothing.
- Models offered only through cross-Region inference should work (AWS says that is allowed); the check confirms it.
- **Don't activate advanced features.** It can't be undone, needs the paid plan and removes the spend limit.

## One-time setup (by hand)

1. **Access check.** Open CloudShell in the project and paste `access-check.sh`. Fix or design around any FAIL first.
2. **Bootstrap.** CloudFormation > Create stack > Upload `bootstrap.yaml`, stack name `site-qa-bootstrap`, your email for
   alerts. It creates no servers.
3. **GitHub.** Repo Settings > Environments > New environment `aws-dev`, limited to the `main` branch. Add the variable
   `AWS_ROLE_ARN` with the stack's `DeployRoleArn` output.
4. **Turnstile secret.** Systems Manager > Parameter Store > Create parameter `/site-qa/dev/turnstile-secret`, tier
   Standard, type SecureString, default key. The value comes from Cloudflare and never goes in the repo or a chat.

## Run it

Actions > **Site Q&A (AWS)**: `plan`, `deploy`, `eval`, `stop`, `start`. `stop` is the kill switch. `start` also resets a
tripped cost breaker; a deploy does not.

## Before this goes public

- Move to the paid plan (the Free plan closes the account after 6 months, or earlier when the credits run out).
- Set the $20 project spend limit straight after upgrading, and use a second project for prod.
- Own Turnstile widget, a demo page on the site, and a passing eval: safety 100% and at least 78 of 82.
