# Vera bot
**Approach:** code picks one verifiable signal per trigger; templates write it; an optional LLM (temperature 0) rewords it and is rejected if numbers change or a taboo word appears. Replies are rule-based (auto-reply, intent, opt-out, off-topic).
**Tradeoffs:** reliability and grounding over fluency. State is in memory, so run one worker and do not restart during a test.
Customer outreach requires an explicit matching consent scope and reminder opt-in; customer opt-outs suppress later messages. The bot drafts copy but does not book appointments or publish campaigns.
**Would help:** real trigger payloads (many generated ones are placeholders), and real slot availability.

Run: `pip install -r requirements.txt && uvicorn bot:app --host 0.0.0.0 --port $PORT`
Optional env: `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` (any OpenAI-compatible API).
