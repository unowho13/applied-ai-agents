output "chat_url" { value = aws_lambda_function_url.chat.function_url }
output "content_bucket" { value = aws_s3_bucket.content.bucket }
output "knowledge_base_id" { value = aws_bedrockagent_knowledge_base.search.id }
output "data_source_id" { value = aws_bedrockagent_data_source.site.data_source_id }
output "guardrail" { value = "${aws_bedrock_guardrail.chat.guardrail_id}:${aws_bedrock_guardrail_version.chat.version}" }
output "chat_function" { value = aws_lambda_function.chat.function_name }
