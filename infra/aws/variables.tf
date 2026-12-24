variable "env" {
  type = string
  validation {
    condition     = contains(["dev", "prod"], var.env)
    error_message = "env must be dev or prod."
  }
}

variable "last_checkin" {
  type        = string
  description = "Date of this deploy (YYYY-MM-DD). The agent stops answering 90 days after the last one."
}

variable "max_requests_per_minute" {
  type        = number
  default     = 300
  description = "Above this the endpoint is switched off. Real traffic is a few a minute."
}
