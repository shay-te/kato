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
Changing the model keeps the conversation in its original workspace. The new
model receives the conversation and tool results without the old model's signed reasoning.

Large files are read in pages. The model can replace one exact match without
rewriting the full file. When the context fills, the worker summarizes older
messages and keeps recent conversation and tool exchanges intact. The full
local transcript stays available.

Coding turns enable [automatic prompt caching](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html)
for supported Claude model IDs. Turn usage includes reported cache reads
and writes. Model-access checks use a single tool-free request.

A turn pauses after 60 model rounds by default or after three consecutive
rounds repeat previous tool calls and results. Completed tool exchanges are
also saved when an AWS SDK error interrupts a turn. Send “continue” in the
same chat to pick up from the saved transcript.
