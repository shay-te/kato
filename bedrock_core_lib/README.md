# Amazon Bedrock backend

Pass a model ID or inference profile ID that supports Converse and client-side
tools to the provider client or session manager.

Set `AWS_REGION` (or `AWS_REGION_NAME`) and configure the AWS SDK credential
chain, such as with `AWS_PROFILE`, an IAM role, or `AWS_BEARER_TOKEN_BEDROCK`.
The identity needs `bedrock:InvokeModel` for that model. The transport makes
[Converse API calls](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html)
to Bedrock Runtime.

The backend uses the shared agent provider, per-turn chat manager, and event
format. It can list directories and read or write text files in the assigned
workspace. Auto and Edit automatically offer the same workspace file tools.
Shell commands, Docker mode, and permission bypass are unavailable.
Its transcripts are stored under `~/.bedrock-agent/sessions` by default. Set
`BEDROCK_SESSIONS_ROOT` to change the location.

Large files are read in pages. The model can replace one exact match without
rewriting the full file. When the context fills, the worker keeps the latest
request and recent tool results in a shorter Converse request. The full local
transcript stays available.

A turn that reaches its default 60 model rounds saves its progress. Send
“continue” in the same chat to resume from that checkpoint.
