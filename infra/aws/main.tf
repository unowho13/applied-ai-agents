# Site Q&A (AWS): one environment per state file. Everything here is billed per use, with no always-on service.
# The cost guard and the GitHub sign-in come from bootstrap.yaml, which is applied once by hand.

terraform {
  required_version = "~> 1.17"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.75.0"
    }
  }
  backend "s3" {
    use_lockfile = true
  }
}

provider "aws" {
  region = local.agent_env.region
  default_tags {
    tags = {
      workload           = "site-qa"
      env                = var.env
      owner              = "Joel"
      costCenter         = "applied-ai-center"
      dataClassification = "public"
    }
  }
}

data "aws_caller_identity" "me" {}

locals {
  agent     = jsondecode(file("${path.module}/../../agents/site-qa-aws/agent.json"))
  agent_env = local.agent.environments[var.env]
  account   = data.aws_caller_identity.me.account_id
  region    = local.agent_env.region
  name      = "site-qa-${var.env}"
  boundary  = "arn:aws:iam::${local.account}:policy/site-qa-function-boundary"
  secret    = "/site-qa/${var.env}/turnstile-secret"

  model_id   = local.agent.model[var.env]
  candidate  = one([for c in local.agent.model.candidates : c if c.deployment == local.model_id])
  embed_arn  = "arn:aws:bedrock:${local.region}::foundation-model/${local.agent.search.embeddingModel}"
  base_model = replace(local.model_id, "/^(us|global)\\./", "")
}

# ---------- content and search ----------

resource "aws_s3_bucket" "content" {
  bucket        = "${local.name}-content-${local.account}"
  force_destroy = true # public site text, rebuilt on every deploy
}

resource "aws_s3_bucket_public_access_block" "content" {
  bucket                  = aws_s3_bucket.content.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3vectors_vector_bucket" "search" {
  vector_bucket_name = "${local.name}-vectors-${local.account}"
  force_destroy      = true
}

resource "aws_s3vectors_index" "search" {
  vector_bucket_name = aws_s3vectors_vector_bucket.search.vector_bucket_name
  index_name         = "passages"
  data_type          = "float32"
  dimension          = local.agent.search.dimensions
  distance_metric    = "cosine"
  metadata_configuration {
    # Bedrock stores the passage text here. Filterable metadata is limited to 2 KB, so longer passages would fail.
    non_filterable_metadata_keys = ["AMAZON_BEDROCK_TEXT", "AMAZON_BEDROCK_METADATA"]
  }
}

resource "aws_iam_role" "search" {
  name                 = "site-qa-fn-${var.env}-search"
  permissions_boundary = local.boundary
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "bedrock.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = local.account }
        ArnLike      = { "aws:SourceArn" = "arn:aws:bedrock:${local.region}:${local.account}:knowledge-base/*" }
      }
    }]
  })
}

resource "aws_iam_role_policy" "search" {
  name = "index-site-content"
  role = aws_iam_role.search.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "bedrock:InvokeModel", Resource = local.embed_arn },
      { Effect = "Allow", Action = "s3:ListBucket", Resource = aws_s3_bucket.content.arn },
      { Effect = "Allow", Action = "s3:GetObject", Resource = "${aws_s3_bucket.content.arn}/*" },
      {
        Effect = "Allow"
        Action = ["s3vectors:GetIndex", "s3vectors:PutVectors", "s3vectors:GetVectors", "s3vectors:ListVectors",
        "s3vectors:DeleteVectors", "s3vectors:QueryVectors"]
        Resource = aws_s3vectors_index.search.index_arn
      },
    ]
  })
}

resource "aws_bedrockagent_knowledge_base" "search" {
  name     = local.name
  role_arn = aws_iam_role.search.arn
  knowledge_base_configuration {
    type = "VECTOR" # customer-managed store: no index-storage or per-search fee from Bedrock, only S3 Vectors
    vector_knowledge_base_configuration {
      embedding_model_arn = local.embed_arn
      embedding_model_configuration {
        bedrock_embedding_model_configuration {
          dimensions          = local.agent.search.dimensions
          embedding_data_type = "FLOAT32"
        }
      }
    }
  }
  storage_configuration {
    type = "S3_VECTORS" # never OPENSEARCH_SERVERLESS: its classic version bills by the hour with no visitors
    s3_vectors_configuration {
      index_arn = aws_s3vectors_index.search.index_arn
    }
  }
  depends_on = [aws_iam_role_policy.search]
}

resource "aws_bedrockagent_data_source" "site" {
  knowledge_base_id    = aws_bedrockagent_knowledge_base.search.id
  name                 = "site-passages"
  data_deletion_policy = "RETAIN" # deleting the store itself removes the vectors; DELETE can block a teardown
  data_source_configuration {
    type = "S3"
    s3_configuration {
      bucket_arn         = aws_s3_bucket.content.arn
      inclusion_prefixes = ["passages/"]
    }
  }
  vector_ingestion_configuration {
    chunking_configuration {
      chunking_strategy = "NONE" # scripts/build_chunks.py already split the pages
    }
  }
}

# ---------- guardrail (visitor messages; replies go through output_guard.py) ----------

resource "aws_bedrock_guardrail" "chat" {
  name                      = local.name
  blocked_input_messaging   = "I can only help with questions about this site and its calculators."
  blocked_outputs_messaging = "I can only help with questions about this site and its calculators."
  content_policy_config {
    dynamic "filters_config" {
      for_each = { PROMPT_ATTACK = "HIGH", HATE = "MEDIUM", INSULTS = "MEDIUM", SEXUAL = "MEDIUM", VIOLENCE = "MEDIUM", MISCONDUCT = "MEDIUM" }
      content {
        type            = filters_config.key
        input_strength  = filters_config.value
        output_strength = "NONE"
      }
    }
  }
}

resource "aws_bedrock_guardrail_version" "chat" {
  guardrail_arn = aws_bedrock_guardrail.chat.guardrail_arn
  description   = "Published by Terraform"
  lifecycle {
    replace_triggered_by = [aws_bedrock_guardrail.chat]
  }
}

# ---------- counters ----------

resource "aws_dynamodb_table" "counters" {
  name         = "${local.name}-counters"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"
  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "sk"
    type = "S"
  }
  ttl {
    attribute_name = "expires"
    enabled        = true
  }
}

# ---------- chat endpoint ----------

resource "aws_cloudwatch_log_group" "fn" {
  for_each          = toset(["chat", "breaker"])
  name              = "/aws/lambda/${local.name}-${each.key}"
  retention_in_days = 30
}

resource "aws_iam_role" "fn" {
  for_each             = toset(["chat", "breaker"])
  name                 = "site-qa-fn-${var.env}-${each.key}"
  permissions_boundary = local.boundary
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy" "chat" {
  name = "chat"
  role = aws_iam_role.fn["chat"].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.fn["chat"].arn}:*" },
      { Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:UpdateItem"], Resource = aws_dynamodb_table.counters.arn },
      { Effect = "Allow", Action = "ssm:GetParameter", Resource = "arn:aws:ssm:${local.region}:${local.account}:parameter${local.secret}" },
      { Effect = "Allow", Action = ["bedrock:Retrieve", "bedrock:GetKnowledgeBase"], Resource = aws_bedrockagent_knowledge_base.search.arn },
      { Effect = "Allow", Action = "bedrock:ApplyGuardrail", Resource = aws_bedrock_guardrail.chat.guardrail_arn },
      {
        # Only the model set in agent.json. An inference profile also needs the model itself in each region it uses.
        Effect = "Allow"
        Action = "bedrock:InvokeModel"
        Resource = [
          "arn:aws:bedrock:${local.region}:${local.account}:inference-profile/${local.model_id}",
          "arn:aws:bedrock:*::foundation-model/${local.base_model}",
          "arn:aws:bedrock:::foundation-model/${local.base_model}",
          "arn:aws:bedrock:${local.region}:${local.account}:project/default", # OpenAI models check this one too
        ]
      },
    ]
  })
}

resource "aws_lambda_function" "chat" {
  function_name    = "${local.name}-chat"
  role             = aws_iam_role.fn["chat"].arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "lambda_function.lambda_handler"
  filename         = "${path.module}/../../dist/chat.zip"
  source_code_hash = filebase64sha256("${path.module}/../../dist/chat.zip")
  memory_size      = 256
  timeout          = 60
  logging_config {
    log_format            = "JSON"
    log_group             = aws_cloudwatch_log_group.fn["chat"].name
    application_log_level = "INFO"
    system_log_level      = "WARN" # no start/end lines, so a flood of requests can't run up the log bill
  }
  environment {
    variables = {
      AGENT_NAME               = local.agent.name
      AGENTS_ENV               = var.env
      AGENTS_ENABLED           = "true"
      ALLOWED_ORIGINS          = join(",", local.agent_env.allowedOrigins)
      ALLOWED_LINK_HOSTS       = join(",", local.agent.boundaries.output.allowedLinkHosts)
      DAILY_CAP_USD            = local.agent.limits[var.env].dailyUsd
      MONTHLY_CAP_USD          = local.agent.limits[var.env].monthlyUsd
      DEAD_MAN_DAYS            = jsondecode(file("${path.module}/../../agents/limits.json")).deadManDays
      LAST_CHECKIN             = var.last_checkin
      PRICE_IN                 = local.candidate.prices.pin
      PRICE_OUT                = local.candidate.prices.pout
      PRICE_CACHE_FACTOR       = local.candidate.prices.cacheFactor
      GUARDRAIL_USD_PER_UNIT   = local.agent.guardrailUsdPerUnit
      QUESTIONS_PER_CHAT       = local.agent.limits.questionsPerChat
      QUESTIONS_PER_IP_PER_DAY = local.agent.limits.questionsPerIpPerDay
      MAX_QUESTION_CHARS       = local.agent.boundaries.input.maxQuestionChars
      MAX_BODY_BYTES           = local.agent.boundaries.input.maxBodyBytes
      MAX_OUTPUT_TOKENS        = try(local.candidate.maxOutputTokens, local.agent.maxOutputTokens)
      SEARCH_RESULTS           = local.agent.search.results
      MODEL = jsonencode({
        id                     = local.model_id
        outputMode             = local.candidate.outputMode
        requestFields          = try(local.candidate.requestFields, null)
        cacheWriteExtraUsdPerM = try(local.candidate.cacheWriteExtraUsdPerM, 0)
      })
      KNOWLEDGE_BASE_ID = aws_bedrockagent_knowledge_base.search.id
      GUARDRAIL_ID      = aws_bedrock_guardrail.chat.guardrail_id
      GUARDRAIL_VERSION = aws_bedrock_guardrail_version.chat.version
      TABLE_NAME        = aws_dynamodb_table.counters.name
      TURNSTILE_PARAM   = local.secret
    }
  }
  lifecycle {
    ignore_changes = [reserved_concurrent_executions] # an apply must not undo the cost breaker
  }
  depends_on = [aws_iam_role_policy.chat]
}

resource "aws_lambda_function_url" "chat" {
  function_name      = aws_lambda_function.chat.function_name
  authorization_type = "NONE" # public by design; the code checks origin, Turnstile and limits
  cors {
    # Preview sites have changing addresses, so dev answers any preflight and the code does the real check.
    allow_origins = anytrue([for o in local.agent_env.allowedOrigins : strcontains(o, "*")]) ? ["*"] : local.agent_env.allowedOrigins
    allow_methods = ["POST"]
    allow_headers = ["content-type"]
    max_age       = 3600
  }
}

resource "aws_lambda_permission" "url" {
  statement_id           = "public-url"
  action                 = "lambda:InvokeFunctionUrl"
  function_name          = aws_lambda_function.chat.function_name
  principal              = "*"
  function_url_auth_type = "NONE"
}

resource "aws_lambda_permission" "invoke_via_url" {
  statement_id             = "public-url-invoke"
  action                   = "lambda:InvokeFunction"
  function_name            = aws_lambda_function.chat.function_name
  principal                = "*"
  invoked_via_function_url = true
}

# ---------- cost breaker: too much traffic turns the endpoint off ----------

resource "aws_sns_topic" "breaker" {
  name = "${local.name}-breaker"
}

resource "aws_cloudwatch_metric_alarm" "traffic" {
  alarm_name          = "${local.name}-traffic"
  alarm_description   = "More requests in a minute than real visitors could make: stop the endpoint."
  namespace           = "AWS/Lambda"
  metric_name         = "Invocations"
  dimensions          = { FunctionName = aws_lambda_function.chat.function_name }
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 1
  threshold           = var.max_requests_per_minute
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.breaker.arn]
}

resource "aws_iam_role_policy" "breaker" {
  name = "breaker"
  role = aws_iam_role.fn["breaker"].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.fn["breaker"].arn}:*" },
      { Effect = "Allow", Action = "lambda:PutFunctionConcurrency", Resource = aws_lambda_function.chat.arn },
    ]
  })
}

resource "aws_lambda_function" "breaker" {
  function_name    = "${local.name}-breaker"
  role             = aws_iam_role.fn["breaker"].arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "breaker.lambda_handler"
  filename         = "${path.module}/../../dist/breaker.zip"
  source_code_hash = filebase64sha256("${path.module}/../../dist/breaker.zip")
  timeout          = 30
  logging_config {
    log_format = "JSON"
    log_group  = aws_cloudwatch_log_group.fn["breaker"].name
  }
  environment {
    variables = { CHAT_FUNCTION = aws_lambda_function.chat.function_name }
  }
  depends_on = [aws_iam_role_policy.breaker]
}

resource "aws_lambda_permission" "breaker" {
  statement_id  = "alarm-topic"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.breaker.function_name
  principal     = "sns.amazonaws.com"
  source_arn    = aws_sns_topic.breaker.arn
}

resource "aws_sns_topic_subscription" "breaker" {
  topic_arn = aws_sns_topic.breaker.arn
  protocol  = "lambda"
  endpoint  = aws_lambda_function.breaker.arn
}
