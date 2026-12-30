# Resumable Batch/Flex coordination (private source-text work)
 
**Staged implementation: not a deployed worker or live trigger.** Never execute production calls until the same authorized project/credential, current billing and rate receipts, immutable EN QA allowlist, exact request payloads, and prior provider intents/results are reconciled.
 
- One designated Colab coordinator. Async Batch and synchronous Flex operate on disjoint groups. A persisted INTENT reserves cost before any request. A lost response stays HOLD; never replay unknown or terminal operations. Poll the exact existing Batch handle only. No automatic Standard fallback, alternate keys, extra budget, or two writable runtimes.
- Persist scheduler.json, AON_STATUS_PRIVATE.csv and AON_HEARTBEAT_PRIVATE.json from FileStore in the authorized private Drive checkpoint. Use a new versioned plan folder. Keep raw provider responses, usage, exact Independent QA receipts, and output assembly backups private. The prior queue and ledger are not overwritten.
- Existing Flex adapter is only a bridge. Implement and independently validate exact real Batch submit/poll/result adapters against the official API before dispatch. A synthetic passing test is not evidence that the paid provider is connected.
- Apps Script AON_Watchdog.gs installs one 15-minute trigger only after the owner confirms the exact script/folder/plan/permissions. It inspects hashes, creates an idempotent private wake marker on stale/incoherent/HOLD state, and never dispatches or restarts a cold consumer Colab runtime. An active worker advances automatically via run_active; a stopped runtime requires an authorized supported restart. Do not keep Colab alive by unsupported mechanisms.
- Trello status adapter needs a verified private AON board, exact list/card IDs matching the same immutable plan, and authorized existing secret getter. It updates only card list membership after verified durable checkpoint. Provider output is QA Pending, not Done. Independent exact receipt is required for Done; public/audio acceptance is separate. Board is a view, not the queue authority.
- Gemini Scheduled Tasks may monitor read-only at a supported cadence, not move Trello cards or restart Colab. Do not promise a 15-minute Gemini schedule.
 
## Offline tests
```sh
python test_aon_scheduler_safe.py
python test_aon_trello_checkpoint.py
cat AON_Watchdog.gs test_AON_Watchdog.js | node
```
 
11 coordinator scenarios, 6 Trello status cases, 7 watchdog decisions and 4 mocked watchdog entry calls pass. A separate local FileStore restart smoke test verified persisted INTENT before request, no duplicate synthetic submit, and exact heartbeat/CSV hashes. No paid API, real Trello write or Apps Script trigger installation is implied.
