# Freshworks AI Sales Agent

Multi-tenant AI sales outreach agent built with FastAPI and PostgreSQL (`workspace_id` isolated across tables).

- **AI Model:** `gemini-3.5-flash-lite`
- **Database:** PostgreSQL (`workspaces`, `users`, `directives`, `companies`, `leads`, `email_messages`, `ai_usage_logs`)

## Tables & Columns (`workspace_id` scoped)
- **`workspaces`**: `id`, `name`, `sending_domain`, `spf_status`, `dkim_status`, `dmarc_status`, `auto_send_min_score`
- **`users`**: `id`, `workspace_id`, `email`, `role`, `password_hash`
- **`directives`**: `id`, `workspace_id`, `user_id`, `scope`, `kind`, `content`, `status`, `clash_reason`
- **`companies`**: `id`, `workspace_id`, `name`, `website`, `city`, `category`, `has_online_booking`, `contact_email`, `attributes_json`
- **`leads`**: `id`, `workspace_id`, `company_id`, `contact_email`, `email_status`, `fit_score`, `fit_reasons`, `summary_3lines`, `status`
- **`email_messages`**: `id`, `workspace_id`, `lead_id`, `direction`, `stage`, `subject`, `body`, `fact_sources_json`, `reply_label`, `approved`, `sent_at`, `dedupe_key`
- **`ai_usage_logs`**: `id`, `workspace_id`, `lead_id`, `model_name`, `input_tokens`, `output_tokens`, `estimated_cost_usd`, `created_at`
