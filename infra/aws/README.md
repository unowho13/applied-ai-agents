# Site Q&A on AWS: infrastructure

The site assistant's job rebuilt on Amazon Bedrock, to compare the two platforms on the same instructions and the same
82 test questions. Difference by design: Azure sends the whole site with every question; this one searches the site and
sends about twelve passages. Status: [live](https://applied-ai-center.com/demos/aws-site-qa/) since 2026-12-26, with Amazon Ergo 1.0.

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
- S3 Vectors isn't on AWS's supported-services list, but it works (checked 2026-12-24), as do models offered only through
  cross-Region inference.
- **Don't activate advanced features.** It can't be undone, needs the paid plan and removes the spend limit.

## One-time setup (by hand)

1. **Access check.** In CloudShell, run `access-check.sh`. Done 2026-12-24 in `us-east-2`: everything passed except Claude
   Haiku 5.5, which AWS doesn't offer to this account yet. Amazon's Nova models work.
2. **Setup.** In CloudShell, run `setup.sh`. It creates the `bootstrap.yaml` stack (no servers) and a placeholder for the
   Turnstile secret, which keeps the endpoint closed to visitors until a real one is stored.
3. **GitHub.** Repo Settings > Environments > New environment `aws-dev`, limited to the `main` branch. Add the secret
   `AWS_ROLE_ARN` with the value `setup.sh` prints. It is no password, but the repo's logs are public and it holds the account number.
4. **Before a web page uses it:** store the real Turnstile secret in Parameter Store, `/site-qa/dev/turnstile-secret`. It
   comes from Cloudflare and never goes in the repo or a chat.

## Run it

Actions > **Site Q&A (AWS)**: `plan`, `deploy`, `eval`, `stop`, `start`. `stop` is the kill switch. `start` also resets a
tripped cost breaker; a deploy does not.

## Prod (the live demo page)

Same account and same code as dev, with its own resources (`site-qa-prod-*`), state file, Turnstile widget and GitHub
sign-in. Each sign-in is refused on the other environment's resources, and a prod run waits for approval.

1. **Cloudflare.** A Turnstile widget for `applied-ai-center.com`, mode Invisible.
2. **CloudShell.** Run `setup-prod.sh`. It asks for the widget's secret key and prints the value for step 3.
3. **GitHub.** Environment `aws-prod`: branch `main` only, a required reviewer, and the secret `AWS_ROLE_ARN`.
4. **Deploy.** Actions > Site Q&A (AWS), `env: prod`, `action: deploy`. Test in dev first (`eval` runs only there).

Prod runs on the Free plan, which can't bill. It ends about 2027-06-25; AWS then closes the account unless it is
upgraded. Set the $20 project spend limit on the day of any upgrade. The agent also stops answering 90 days after its
last prod deploy, so redeploy at least once a quarter.
