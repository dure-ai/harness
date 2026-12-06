# Copy to env.sh (ignored by git), fill in, and `. ./env.sh` before run.sh. Keys never go in the repo.
# One OpenAI-compatible provider serves every model role here: the tools' own LLM and embedder
# (read by the harness adapters and the containers) and the reader (read by extbench).
export UPSTAGE_API_KEY=
export OPENAI_API_KEY=$UPSTAGE_API_KEY OPENAI_BASE_URL=https://api.upstage.ai/v1
export HARNESS_LLM_MODEL=solar-pro4 HARNESS_EMBEDDING_MODEL=solar-embedding-2-passage HARNESS_EMBEDDING_DIMS=1024
export EXTBENCH_BASE_URL=$OPENAI_BASE_URL EXTBENCH_API_KEY=$UPSTAGE_API_KEY
# Optional: a local embedding server for the engine arms' index (see README, Arms). Loopback only,
# unless EXTBENCH_EMBED_ALLOW_REMOTE=1 allows another host (the conversation text goes there).
# export EXTBENCH_EMBED_URL=http://127.0.0.1:18081/v1 EXTBENCH_EMBED_MODEL=Qwen3-Embedding-4B-Q4_K_M.gguf
# export EXTBENCH_EMBED_ALLOW_REMOTE=1
# Optional: extra request keys for the reader and judge, e.g. to turn off thinking on Ollama.
# export EXTBENCH_EXTRA_BODY='{"reasoning_effort": "none"}'
# The Ledger engine's LLM judge (CORTEX_LEDGER_JUDGE_*) goes in the run config's engine `env`, so
# only that entry has it; exported here it would reach every Ledger. Its key, if the server needs
# one, is the one variable to export: CORTEX_LEDGER_JUDGE_API_KEY.
# Optional: a judge on another OpenAI-compatible server than the reader (falls back to EXTBENCH_*).
# export EXTBENCH_JUDGE_BASE_URL=http://127.0.0.1:8081/v1 EXTBENCH_JUDGE_API_KEY=local
# The tools record which provider their LLM is; set it when the containers run a local model.
# export HARNESS_LLM_PROVIDER=llama.cpp
