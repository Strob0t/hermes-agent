# FORK_FEATURES

Base: v0.23.6. Head: set by the integration task. Fork commits (no merges): 186.
Config keys are from hermes_cli/config_defaults.py on origin/main (section.key).
A commit can be in more than 1 feature when it changes shared tests.
decision "fork (no upstream equivalent known)" means: no upstream check was done in this draft.

## Rules

- Overlap: the upstream diff between the merge base and the release changes or adds a file that a fork feature added (`A` path), or a release note of a new release contains a keyword of a fork feature (case-insensitive, whole words).
- Resolution: if upstream gives the same function, keep the upstream implementation and keep only a small fork addition for what upstream does not do; remove the fork code and adapt its tests. Else keep the fork implementation. Write the decision into the `decision:` line of the feature.
- Only `A` paths and keywords count. Shared files (`M`) are covered by the merge itself and by the tests.
- Workflow files: a merge keeps the upstream version of `.github/workflows/*` except `upstream-rebase-check.yml`, which stays the fork version (decision for #5). Upstream workflows stay disabled in the repo settings.
- Each feature has at least 1 test through the public entry point (tool registry, gateway turn, RPC method, CLI command). This test does not import the feature module directly and does not replace the tested hand-over with a mock.
- Each sync report records delta and modifying delta (`git diff --shortstat <upstream tag> <head>` and the same with `--diff-filter=CDMR`).

## CaMeL guard
- purpose: Opt-in trust boundary that marks untrusted tool output and monitors or blocks actions derived from it.
- commits: 5b30cb5bc7
- files: A agent/camel_guard.py; M agent/tool_executor.py; M agent/turn_context.py; M agent/context_compressor.py; M agent/tool_dispatch_helpers.py; M acp_adapter/tools.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md
- tests: local-tests/test_camel_guard.py
- config: security.camel_guard.enabled, security.camel_guard.mode
- keywords: camel, prompt injection, trust boundary, untrusted, tool output
- decision: fork (no upstream equivalent known; merge v1.0.8: the mark is set in `_tool_result_row`, so a guardrail rebuild of a held row keeps it)

## BM25 skill retrieval
- purpose: Opt-in per-turn BM25 search over skills that adds a hint with the top matching skills.
- commits: a6eaf983db
- files: A agent/skill_retrieval.py; M agent/agent_init.py; M agent/turn_context.py; A agent/turn_context_hints.py; M gateway/run.py; M tools/skill_manager_tool.py; M hermes_cli/config_defaults.py; M apps/desktop/src/app/settings/config-settings.test.tsx; M apps/desktop/src/app/settings/config-subpages.ts; M apps/desktop/src/app/settings/constants.ts
- tests: local-tests/test_skill_retrieval_bm25.py
- config: skills.retrieval.enabled, skills.retrieval.top_k
- keywords: bm25, skill retrieval, skill search, relevant skills, skill hint
- decision: fork (no upstream equivalent known; merge v1.0.8: upstream removed BM25 from `tools/tool_search_catalog.py`, so the scorer and the tokenizer are now in `agent/skill_retrieval.py`)

## Session summary tool
- purpose: Opt-in tool that gives a running summary of the current session.
- commits: 860ea93940
- files: A tools/session_summary_tool.py; M toolsets.py
- tests: local-tests/test_session_summary_tool.py
- config: none in config_defaults.py (toolset "session_summary" in toolsets.py, not in default toolset)
- keywords: session summary, summary tool, recap, session_summary
- decision: fork (merge v0.23.6: upstream moved toolsets.py to tools/toolsets.py and left a shim; the fork session_summary toolset was re-applied in tools/toolsets.py)

## Execution receipts
- purpose: Opt-in per-turn receipt that records which tools ran and their result.
- commits: 7fccbfccbd
- files: A agent/execution_receipt.py; M agent/conversation_loop.py; M gateway/status.py; M hermes_cli/middleware.py; M hermes_cli/oneshot.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md
- tests: local-tests/test_execution_receipts.py
- config: agent.execution_receipts.enabled, agent.oneshot_mcp_wait_seconds
- keywords: execution receipt, receipts, tool audit, turn receipt, oneshot
- decision: fork (no upstream equivalent known)

## False-stop detection
- purpose: Opt-in check after a tool round that detects a reply that stops the turn too early.
- commits: 4dc81c2235
- files: A agent/false_stop.py; M agent/turn_final_response.py; M agent/turn_tool_round.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md
- tests: local-tests/test_false_stop_detection.py
- config: agent.false_stop_detection
- keywords: false stop, premature stop, early stop, continuation, stop detection
- decision: fork (no upstream equivalent known)

## Post-tool placeholder nudge
- purpose: Opt-in nudge when the model gives only a placeholder reply after tool calls.
- commits: f8ada698a7
- files: M agent/turn_context.py; M agent/turn_final_response.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md
- tests: local-tests/test_post_tool_placeholder_nudge.py
- config: agent.post_tool_placeholder_nudge
- keywords: placeholder, nudge, empty reply, after tools, continuation
- decision: fork (no upstream equivalent known)

## Repetition guard: runaway newline-free loop
- purpose: Fix of the repetition guard so it also stops a newline-free repeated loop after distinct lines.
- commits: c22e9a3112
- files: M agent/repetition_guard.py
- tests: local-tests/test_runaway_newline_free_loop.py
- config: none
- keywords: repetition guard, runaway, loop, newline, degenerate output
- decision: fork (merge v0.23.6: keyword match only, upstream changed no fork-added file and has no equivalent function; fork implementation kept)

## Memory provider init failure handling
- purpose: A memory provider that fails to initialize is deactivated instead of breaking the agent.
- commits: 21e2037144
- files: M agent/memory_manager.py
- tests: local-tests/test_memory_provider_init_failure.py
- config: none
- keywords: memory provider, initialize, init failure, deactivate, memory
- decision: fork (merge v0.23.6: keyword match only, upstream changed no fork-added file and has no equivalent function; fork implementation kept; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## MCP result redaction
- purpose: Opt-in secret redaction of MCP tool, resource and prompt results.
- commits: 7d7efc9379
- files: M tools/mcp_tool_handlers.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md
- tests: local-tests/test_mcp_result_redaction.py
- config: security.redact_mcp_results
- keywords: mcp, redaction, secrets, redact, tool result
- decision: fork (merge v0.23.6: upstream moved tools/mcp_tool_*.py to tools/mcp/*; fork code followed the rename, conflicts in tools/mcp/handlers.py resolved to upstream plus the fork addition; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## MCP progress timeout
- purpose: MCP tool timeout is extended on progress notifications, with a hard cap of 4x.
- commits: 767018cf1d b8e124ece1 ab7ee9ceb9 88a01f20a6 dab219b4d8 ded11a1c3f 01b7ac9fb9
- files: M tools/mcp_tool_common.py; M tools/mcp_tool_handlers.py; M tools/mcp_tool_loop.py; M tests/tools/test_mcp_structured_content.py; M tests/tools/test_mcp_tool.py; M tests/tools/test_mcp_tool_costs.py; M tests/hermes_cli/test_mcp_security.py; M tests/tools/test_mcp_lazy_start.py; M tests/tools/test_mcp_resource_content.py; M tests/tools/test_mcp_trust_gate_rediscovery.py; M tests/tools/test_mcp_trust_gating.py; M tests/tools/test_mcp_trust_missing_record.py; M tests/tools/test_mcp_image_content.py; M tests/tools/test_mcp_initial_connect_shutdown.py
- tests: local-tests/test_mcp_progress_timeout.py
- config: none
- keywords: mcp, progress, timeout, notifications, deadline
- decision: fork (merge v0.23.6: upstream moved tools/mcp_tool_*.py to tools/mcp/*; the progress deadline and absolute cap are passed through the new upstream _run_admitted in tools/mcp/handlers.py; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## MCP refresh coalesce
- purpose: Coalesce MCP tools/list_changed refreshes and cool down after a failed refresh.
- commits: 4f53d18e5a 3b5efd993d
- files: M tools/mcp_tool.py; M tools/mcp_tool_health.py
- tests: local-tests/test_mcp_refresh_coalesce.py
- config: none
- keywords: mcp, list_changed, refresh, coalesce, cooldown
- decision: fork (no upstream equivalent; merge v1.0.3: the fork refresh constants and the upstream ping fallback helper in tools/mcp/connection.py are both kept)

## MCP outputSchema lenient
- purpose: Serve the content when an MCP structured result does not match its outputSchema.
- commits: 44dbd85ee7
- files: A local-tests/test_mcp_outputschema_lenient.py
- tests: local-tests/test_mcp_outputschema_lenient.py
- config: none
- keywords: mcp, outputschema, structured content, schema validation, structured result
- decision: upstream (merge v1.1.2: upstream `tools/mcp/structured_output.py` `install_lenient_output_validation`, called in `MCPServerTask._serve_session`, does the same; the dead fork module `tools/mcp_tool_structured_output.py` is removed; the fork test now tests the upstream module)

## MCP listing guard
- purpose: Drop a single invalid MCP tool instead of parking the full server.
- commits: b33aba973f
- files: A tools/mcp_listing_guard.py; M tools/mcp_tool.py; M tools/mcp_tool_transport.py; M tests/tools/test_mcp_streamable_http_arity.py
- tests: local-tests/test_mcp_listing_guard.py
- config: none
- keywords: mcp, invalid tool, tools/list, skip tool, server parked
- decision: fork (no upstream equivalent known; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## api-server image vision routing
- purpose: Opt-in routing of inline images on the api-server through the auxiliary vision model.
- commits: 731b25d7a2
- files: M gateway/platforms/api_server.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/features/api-server.md
- tests: local-tests/test_api_server_vision_routing.py
- config: gateway.api_server.image_vision_routing
- keywords: api server, image, vision, auxiliary, inline image
- decision: retired (owner decision 2026-12-28): removed in the merge of v1.1.2; the option gateway.api_server.image_vision_routing was off in all instances

## api-server data-URL image persist
- purpose: Opt-in persist of inbound data-URL images on the api-server to files.
- commits: 1fa592c675
- files: M gateway/platforms/api_server.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/features/api-server.md
- tests: local-tests/test_api_server_persist_data_url.py
- config: gateway.api_server.persist_data_url_images
- keywords: api server, data url, image, persist, base64
- decision: retired (owner decision 2026-12-28): removed in the merge of v1.1.2; the option gateway.api_server.persist_data_url_images was off in all instances

## api-server toolset narrowing
- purpose: Per-request toolsets on the api-server can only narrow the toolsets, never widen them.
- commits: efd521bcf7
- files: M gateway/platforms/api_server.py; M gateway/platforms/api_server_runs.py
- tests: local-tests/test_api_toolset_narrowing.py
- config: none
- keywords: api server, toolsets, per-request, narrow, privilege
- decision: fork (no upstream equivalent known)

## api-server SSE disconnect stop
- purpose: Stop the authority turn when the SSE client disconnects.
- commits: d244f878ac
- files: M gateway/platforms/api_server_authority_runs.py; M gateway/platforms/api_server_openai_routes.py
- tests: local-tests/test_api_sse_disconnect.py
- config: none
- keywords: sse, disconnect, client, cancel, streaming
- decision: upstream + fork addition (merge v1.0.3: upstream #145750 gives the same function with `stop_on_cancel` in run_api_turn; the fork admission future, `api_admission_future` and `abandon_authority_agent_task` are removed; the fork keeps only the stop for a disconnect while the SSE response is prepared, and local-tests/test_api_sse_disconnect.py is adapted to `stop_on_cancel`)

## Config write lock
- purpose: Cross-process lock for config YAML read-modify-write.
- commits: 659b4cfab8 9a85ae9d6f f74559c775 ded11a1c3f
- files: M hermes_cli/config_backend.py; M hermes_cli/model_switch.py; M utils/files.py
- tests: local-tests/test_config_write_lock.py
- config: none
- keywords: config, lock, concurrent write, yaml, race
- decision: upstream + fork addition (merge v1.0.8: the lock is the upstream `config_backend.path_write_lock`; the fork part is the lock around `persist_model_selection` and direct `write_path` calls)

## Client-side RPM/TPM throttle
- purpose: Opt-in client-side throttle by requests and input tokens per minute.
- commits: 498ac8782f
- files: A agent/rate_limit_throttle.py; A hermes_cli/rate_limits.py; M agent/chat_completion_helpers.py; M agent/turn_api_call.py; M agent/turn_usage.py; M hermes_cli/cli_status_bar_mixin.py; M hermes_cli/config_providers.py; M website/docs/user-guide/configuration.md
- tests: local-tests/test_rate_limit_throttle.py
- config: none in config_defaults.py (provider keys requests_per_minute, input_tokens_per_minute in hermes_cli/config_providers.py)
- keywords: rate limit, rpm, tpm, throttle, tokens per minute
- decision: fork (no upstream equivalent known)

## Retry and rate-limit backoff config
- purpose: Configurable base and max delays for retry and rate-limit backoff.
- commits: 74e59072cf
- files: M agent/agent_init.py; M agent/turn_empty_response.py; M agent/turn_recovery.py; M agent/turn_response_check.py; M trajectory_compressor.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md
- tests: local-tests/test_retry_backoff_config.py
- config: agent.retry_base_delay, agent.retry_max_delay, agent.rate_limit_retry_base_delay, agent.rate_limit_retry_max_delay
- keywords: retry, backoff, delay, rate limit, configurable
- decision: fork (merge v0.23.5: upstream has no equivalent function; fork implementation kept, auto-merged)

## Rate-limit tail wait
- purpose: Opt-in single wait for a short rate-limit cooldown instead of a failure.
- commits: acc780ad95
- files: M agent/conversation_loop.py; M agent/turn_iteration_prep.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md
- tests: local-tests/test_rate_limit_tail_wait.py
- config: agent.rate_limit_tail_wait_seconds
- keywords: rate limit, cooldown, wait, retry-after, 429
- decision: fork (no upstream equivalent known; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Kanban parent result gate
- purpose: Gate a child kanban task on an exact parent result.
- commits: 10029a8733
- files: M hermes_cli/kanban.py; M hermes_cli/kanban_db.py; M hermes_cli/kanban_db_connect.py; M hermes_cli/kanban_db_graph.py; M hermes_cli/kanban_parser.py; M tools/kanban_tools.py; M tools/kanban_tools_schemas.py
- tests: local-tests/test_kanban_parent_result_gate.py
- config: none
- keywords: kanban, parent, child task, dependency, gate
- decision: fork (no upstream equivalent known)

## Cron delivery failure reason
- purpose: Persist the delivery-failure reason per cron execution.
- commits: 3e31db4030
- files: M cron/executions.py; M cron/scheduler.py; M cron/scheduler_bookkeeping.py; M hermes_cli/cron.py; M tests/cron/test_run_one_job.py; M tests/cron/test_script_claim_heartbeat.py
- tests: local-tests/test_cron_delivery_error.py
- config: none
- keywords: cron, delivery, failure reason, execution, error
- decision: fork (merge v0.23.6: keyword match only, upstream changed no fork-added file and has no equivalent function; fork implementation kept; cron/scheduler.py conflict resolved to the upstream imports plus the fork AgentReportedFailure and the upstream refused_turn_error check; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Cron bound skill index
- purpose: Scope the skill index of a cron job to the skills the job loads.
- commits: d1d0f73992
- files: M agent/agent_init.py; M agent/agent_init_params.py; M agent/prompt_builder.py; M agent/system_prompt.py; M cron/scheduler.py; M cron/scheduler_prompt.py; M run_agent.py
- tests: local-tests/test_cron_bound_skill_index.py
- config: none
- keywords: cron, skill index, skills, system prompt, scope
- decision: fork (merge v0.23.6: keyword match only, upstream changed no fork-added file and has no equivalent function; fork implementation kept)

## Cron dispatch claim release
- purpose: Release the cron fire claim when claim_dispatch rejects.
- commits: 73be7fbef9
- files: M cron/jobs.py; M cron/scheduler.py
- tests: local-tests/test_cron_dispatch_claim_release.py
- config: none
- keywords: cron, claim, dispatch, release, stuck job
- decision: fork (merge v0.23.6: keyword match only, upstream changed no fork-added file and has no equivalent function; fork implementation kept; cron/scheduler.py conflict kept release_fire_claim next to the upstream job_args import; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Cron edit keeps origin delivery
- purpose: A cron edit keeps the job's own origin delivery target.
- commits: 2cfad32a09
- files: M tools/cronjob_tools.py
- tests: local-tests/test_cron_edit_keeps_origin.py
- config: none
- keywords: cron, edit, origin, delivery, target
- decision: fork (merge v0.23.6: keyword match only, upstream changed no fork-added file and has no equivalent function; fork implementation kept)

## Tool SystemExit containment
- purpose: A SystemExit raised in a tool becomes a tool error, not a Hermes exit.
- commits: b5c95bf6be
- files: M agent/memory_manager.py; M agent/tool_executor.py; M tools/registry.py
- tests: local-tests/test_tool_systemexit.py
- config: none
- keywords: systemexit, tool error, exit, crash, exception
- decision: fork (no upstream equivalent known)

## Repeated tool result guard
- purpose: Tool-loop guardrail that stops repeated identical tool results across different arguments, with metrics.
- commits: 9f3af91633 756d206dbd
- files: M agent/tool_guardrails.py; M cli-config.yaml.example; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md; M hermes_cli/observability/shared_metrics_harness.py; A local-tests/test_guard_metric_repeated_result.py; M local-tests/test_api_toolset_narrowing.py; M local-tests/test_busy_queue_user_priority.py; M local-tests/test_compaction_complete_coverage.py; M local-tests/test_compression_memory_evidence.py; M local-tests/test_cron_dispatch_claim_release.py; M local-tests/test_cron_edit_keeps_origin.py; M local-tests/test_gateway_loop_health.py; M local-tests/test_mcp_outputschema_lenient.py; M local-tests/test_steer_marker_tool_results.py
- tests: local-tests/test_repeated_result_guard.py; local-tests/test_guard_metric_repeated_result.py
- config: tool_loop_guardrails.warn_after.repeated_result, tool_loop_guardrails.hard_stop_after.repeated_result, tool_loop_guardrails.repeated_result_min_chars, tool_loop_guardrails.repeated_result_exempt_command_patterns
- keywords: guardrails, repeated result, tool loop, identical, loop detection
- decision: fork (merge v0.23.6: upstream added a successful-replay streak and the steer action to agent/tool_guardrails.py; both kept next to the fork repeated-result guard, append_toolguard_guidance uses the upstream append_tool_result_note)

## Malformed tool arguments streak bound
- purpose: Bound the retry loop for non-object tool arguments.
- commits: 292efc61e4
- files: M agent/error_surface.py; M agent/turn_context.py; M agent/turn_failure_copy.py; M agent/turn_tool_validation.py
- tests: local-tests/test_malformed_tool_args_streak.py
- config: none
- keywords: tool arguments, malformed, invalid json, retry loop, validation
- decision: fork (no upstream equivalent known)

## Rejected tool calls marked not run
- purpose: Mark rejected or never-run tool calls as not run, with a JSON rejection result.
- rule: a cancelled, timed-out or lost call is summarized as "not run" only when its result proves it never started (`NOT_STARTED_RESULT_RE`); else as "effect unknown; check before repeating". A call deferred for a /steer is "not run"; a call blocked before its start is "FAILED", never done. "was skipped" is "not run" except with the reason "User interrupt" or no known reason.
- commits: a22315f128 dd2c01ce34 c725e166b0
- files: A agent/tool_rejection.py; M agent/context_compressor.py; M agent/conversation_loop.py; M agent/replay_cleanup.py; M agent/tool_executor.py; M tools/approval_floors.py; M tools/terminal_tool.py; M tests/agent/test_deferred_tool_bare_name.py; M tests/gateway/test_restart_resume_pending.py
- tests: local-tests/test_rejected_tool_calls.py; tests/agent/test_deferred_tool_bare_name.py; tests/gateway/test_restart_resume_pending.py
- config: none
- keywords: rejected tool call, not run, approval, denied, unroutable
- decision: fork (merge v0.23.6: upstream adds a session-withheld name check and a Did-you-mean hint to the unknown tool message; both kept, every shape still returns the fork rejected_result with status rejected)

## Truncated reasoning not promoted
- purpose: Truncated reasoning is not promoted to or delivered as the final answer.
- commits: d55c37bdcf 04121380a7
- files: M agent/reasoning_promotion.py; M agent/turn_final_response.py
- tests: local-tests/test_truncated_reasoning_promotion.py; local-tests/test_truncated_reasoning_final_response.py
- config: none
- keywords: reasoning, truncated, final answer, promotion, finish_text_response
- decision: upstream implementation plus small fork addition (merge v0.23.6: upstream now has _promoted_reasoning_answer in agent/turn_final_response.py; kept it, removed promoted_final_text from agent/reasoning_promotion.py and added only the truncation gate should_promote_reasoning_to_final to the upstream function)

## Lossless JSON tool result compaction
- purpose: Lossless whitespace compaction of valid JSON tool results before they enter the context.
- commits: f7e33834f9 79f54e9018
- files: A hermes_cli/config_defaults_tool_output.py; A tools/tool_result_compaction.py; M agent/tool_executor.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md
- tests: local-tests/test_tool_result_json_compaction.py
- config: tool_output.json_compaction.mode, tool_output.json_compaction.min_chars, tool_output.json_compaction.min_savings_ratio, tool_output.json_compaction.exclude_tools (defined in hermes_cli/config_defaults_tool_output.py)
- keywords: json, compaction, whitespace, tool output, tokens
- decision: fork (no upstream equivalent known; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Control-frame relabel in tool results
- purpose: Relabel control-frame openers (steer markers) in every tool result.
- commits: 9dbf71fab3
- files: M agent/tool_dispatch_helpers.py
- tests: local-tests/test_steer_marker_tool_results.py
- config: none
- keywords: steer, control frame, marker, injection, tool result
- decision: fork (no upstream equivalent known)

## Compression memory evidence
- purpose: Keep injected memory evidence in the compression summary. Live-voice notes are not evidence.
- commits: 18c66efbcd
- files: A agent/context_compressor_evidence.py; M agent/context_compressor.py
- tests: local-tests/test_compression_memory_evidence.py
- config: none
- keywords: compression, memory, evidence, summary, context
- decision: fork (merge v0.23.6: keyword match only, upstream changed no fork-added file and has no equivalent function; fork implementation kept; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Compression multi-pass summary
- purpose: Summarize long input in passes without an omitted middle.
- commits: 2cc8e1aeea
- files: M agent/context_compressor.py; M tests/agent/test_context_compressor.py; M tests/agent/test_lean_single_aux_call.py
- tests: local-tests/test_compaction_complete_coverage.py
- config: none
- keywords: compression, summary, passes, omitted middle, long context
- decision: fork (merge v0.23.6: keyword match only, upstream changed no fork-added file and has no equivalent function; fork implementation kept; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Gateway hygiene no-op cooldown
- purpose: Cooldown after a hygiene compression that changes nothing.
- commits: 819930f30e
- files: M gateway/run.py; M gateway/run_turn_hygiene.py
- tests: local-tests/test_hygiene_noop_cooldown.py
- config: none
- keywords: gateway, hygiene, compression, cooldown, no-op
- decision: fork (merge v0.23.6: keyword match only, upstream changed no fork-added file and has no equivalent function; fork implementation kept; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Gateway busy queue user priority
- purpose: Queue user input ahead of internal events in the gateway.
- commits: ef0db27325
- files: M gateway/run_busy.py
- tests: local-tests/test_busy_queue_user_priority.py
- config: none
- keywords: gateway, queue, busy, user input, priority
- decision: fork (merge v0.23.6: keyword match only, upstream changed no fork-added file and has no equivalent function; fork implementation kept; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Gateway event-loop health metrics
- purpose: Export event-loop probe health metrics from the gateway.
- commits: 28f1553417
- files: A gateway/loop_health.py; M agent/monitoring/gateway_health.py; M agent/monitoring/gateway_health_export.py; M gateway/shutdown_watchdog.py
- tests: local-tests/test_gateway_loop_health.py
- config: none
- keywords: gateway, event loop, health, metrics, probe
- decision: fork (merge v0.23.6: keyword match only, upstream changed no fork-added file and has no equivalent function; fork implementation kept; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Redact linear-time credential passes
- purpose: Possessive gutter and indent runs keep the credential-store redaction passes linear.
- commits: d7196293a6
- files: M agent/redact.py; M agent/redact_credential_stores.py
- tests: tests/agent/test_redact_linear_lines.py
- config: none
- keywords: redact, regex, backtracking, performance, credentials
- decision: fork (merge v0.23.5: upstream did not change agent/redact*.py in this window, no equivalent function; fork implementation kept, auto-merged)

## Max-iterations summary through middleware
- purpose: Run the max-iterations summary request through the llm_request middleware.
- commits: 92885ca7e1
- files: M agent/chat_completion_helpers.py
- tests: tests/agent/test_iteration_summary_request_middleware.py
- config: none
- keywords: max iterations, summary, middleware, llm_request, hooks
- decision: fork (no upstream equivalent known; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Turn anchor persistence
- purpose: Keep the turn anchor off pre_stop nudges and /steer rows when the session is persisted.
- commits: d5ceed4862 d89cdb6bbc
- files: A tests/agent/test_stale_reanchor_override_row.py; M agent/session_persistence.py; M agent/turn_context.py; A agent/turn_context_hints.py; M agent/turn_context_compaction.py; M agent/turn_iteration_prep.py
- tests: tests/agent/test_stale_reanchor_override_row.py
- config: none
- keywords: anchor, persist, steer, pre_stop, reanchor
- decision: fork (no upstream equivalent known)

## Goal-loop patch: aux accounting base_url
- purpose: Send base_url=None to the usage cost estimate of auxiliary calls (offline pricing).
- commits: 6866b7a79b 2f6dd4aec8 03c9ceabd7 5f3b210819 d89cdb6bbc
- files: A image-patches/patch_aux_accounting.py; A image-patches/test_aux_accounting.py; A local-tests/test_aux_accounting.py; M agent/aux_accounting.py; M tests/agent/test_aux_accounting_pricing.py; M tests/hermes_cli/test_model_probe_credentials.py
- tests: local-tests/test_aux_accounting.py; image-patches/test_aux_accounting.py
- config: none
- keywords: auxiliary, cost estimate, pricing, base_url, usage
- decision: fork (merge v0.23.6: keyword match only, upstream changed no fork-added file and has no equivalent function; fork implementation kept)

## Goal-loop patch: /v1/runs tool duration
- purpose: Carry tool.completed duration on /v1/runs SSE events.
- commits: 9b0442f7f5 2f6dd4aec8
- files: A image-patches/test_runs_duration.py; A local-tests/test_runs_duration.py; M gateway/platforms/api_server_runs.py
- tests: local-tests/test_runs_duration.py; image-patches/test_runs_duration.py
- config: none
- keywords: runs, sse, duration, tool.completed, api server
- decision: fork patch (no upstream equivalent known; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Goal-loop patch: /v1/runs multimodal input
- purpose: Accept a multimodal user message on /v1/runs.
- commits: 9f7cb4fdab 2f6dd4aec8 d89cdb6bbc e98097b725
- files: A image-patches/patch_runs_multimodal.py; A image-patches/test_runs_multimodal.py; A local-tests/test_runs_multimodal.py; M gateway/platforms/api_server_runs.py
- tests: local-tests/test_runs_multimodal.py; image-patches/test_runs_multimodal.py
- config: none
- keywords: runs, multimodal, image, user message, api server
- decision: fork patch (no upstream equivalent known; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Goal-loop patch: compression task replay anchor
- purpose: Keep the in-flight task replay anchor through compression.
- commits: dff8f09a3d 2f6dd4aec8
- files: A image-patches/patch_compression_anchor.py; A image-patches/test_compression_anchor.py; A local-tests/test_compression_anchor.py; M agent/context_compressor.py; M gateway/response_filters.py; M gateway/session_ingress.py
- tests: local-tests/test_compression_anchor.py; image-patches/test_compression_anchor.py
- config: none
- keywords: compression, anchor, replay, in-flight task, context
- decision: fork patch (no upstream equivalent known)

## Goal-loop patch: pre_stop continuation gate
- purpose: Generic pre_stop hook gate that can continue a turn, with the counter reset at each turn start.
- commits: 7be0a33c34 9a5ee51935 2f6dd4aec8
- files: A image-patches/patch_stop_hook.py; A image-patches/test_stop_hook.py; A local-tests/test_stop_hook.py; M agent/turn_stop_gates.py; M agent/verify_hooks.py; M hermes_cli/plugins.py; M agent/turn_context.py
- tests: local-tests/test_stop_hook.py; image-patches/test_stop_hook.py
- config: none
- keywords: pre_stop, stop hook, continuation, plugin hook, gate
- decision: fork patch (no upstream equivalent known)

## Goal-loop patch: conversation_id for hooks and wake gate
- purpose: Hand the compression-stable conversation_id to pre_stop, transform and pre_llm_call hooks, and drop the api_inbound tag on wake self-posts.
- commits: 2abc9c3aaa 5999e6f019 99cd6cd420 2f6dd4aec8 d89cdb6bbc
- files: A image-patches/patch_conversation_id.py; A image-patches/test_conversation_id.py; A local-tests/test_conversation_id.py; A local-tests/test_wake_gate.py; M agent/turn_finalizer.py; M agent/turn_stop_gates.py; M hermes_cli/plugins.py; M agent/turn_context.py; M gateway/platforms/api_server.py; M gateway/platforms/api_server_openai_routes.py; M gateway/platforms/api_server_runs.py; M gateway/session_api_turn.py; M gateway/session_ingress.py; M gateway/wake.py
- tests: local-tests/test_conversation_id.py; local-tests/test_wake_gate.py; image-patches/test_conversation_id.py
- config: none
- keywords: conversation_id, hooks, pre_llm_call, wake, api_inbound
- decision: fork patch (no upstream equivalent known)

## Goal-loop patch: context-window trigger curve
- purpose: Compression trigger curve and served-model context window in source, raised above the upstream 75 % small-window floor.
- commits: 45942580ea 66b18fd001 f3e7a9b619 e967d32b14 d89cdb6bbc
- files: A local-tests/test_context_window.py; M agent/served_model.py; M agent/turn_context_compaction.py; M gateway/run_turn_hygiene.py; M agent/context_compressor.py; M tests/agent/test_bedrock_context_cache.py; M tests/agent/test_compression_feasibility.py; M tests/agent/test_compression_small_ctx_threshold_floor.py; M tests/agent/test_model_metadata.py; M tests/agent/test_per_model_compression_threshold.py; M tests/agent/test_per_model_threshold_init_ordering.py; M tests/agent/test_turn_context_overflow_warning.py; M tests/tui_gateway/test_compression_config_hot_reload.py
- tests: local-tests/test_context_window.py
- config: none added (unknown which upstream compression.* keys the curve reads)
- keywords: context window, compression threshold, trigger, small window, served model
- decision: fork patch (no upstream equivalent known)

## CI workflow upstream-rebase-check
- purpose: Workflow that test-merges a new upstream release into a copy of main, runs local-tests and flags or closes conflict issues.
- commits: 7e4f267ee0 028ab17273 ee51f69c52 7a7a07022d 96abbbd72a 3950d87381 a88f9f003d aabb860391 2efc60effa 613ce9c83d
- files: A .github/workflows/upstream-rebase-check.yml
- tests: none
- config: none
- keywords: ci, upstream, rebase, merge check, workflow
- decision: fork (no upstream equivalent; merge v1.0.3: workflow rule kept the fork version, other workflows equal to upstream)

## Known upstream test failures
Tests that fail the same way on the pure upstream release. They do not make a sync run red.

### tests/hermes_cli/test_profiles_run_elsewhere.py::test_a_marker_for_a_link_is_seen_when_the_folders_time_does_not_move
- release: v0.23.5 (upstream commit a428f5344f77)
- line: tests/hermes_cli/test_profiles_run_elsewhere.py:681
- cause: the test compares the `st_size` of a directory before and after a file is added and expects equality. This holds only on ext4/xfs; on btrfs, overlayfs and tmpfs the directory size changes (`At index 1 diff: 38 != 16`). The production code (`_marker_stamp`) is correct.
- proof on pure v0.23.5: 1 failed in 2.75s
- proof on fork main 28c15f86c51f: 1 failed in 3.20s
- decision: known upstream bug, no fork change to the test (owner decision 19A, 2026-11-30). Remove this entry when upstream fixes the test.

## Unassigned commits
- cd3df90b40 merge: resolution of upstream v0.23.3 (from 353ac10202) (M session_rules/turns.py; single-parent commit)
- 9d3392798c test(multiplex): mark test_completion_preflight_runs_in_target_profile_scope xfail, upstream issue 131279
- 63c43c585f build(dev): add agent-client-protocol 0.9.0 to the dev group, the acp_adapter tests import acp

## Goal judge response window
- purpose: Opt-in cut marker of the fork in the window of the worker's last message for the goal judge. Since v1.0.8 upstream keeps the head and the tail too; only the cut marker differs.
- commits: 48b83a2b1d
- files: A local-tests/test_goal_judge_window.py; M hermes_cli/config_defaults.py; M hermes_cli/goals.py
- tests: local-tests/test_goal_judge_window.py
- config: goals.judge.response_window
- keywords: goal judge, response window, head tail, truncation, snippet
- decision: fork (before v1.0.8 upstream /goal had no equivalent; since v1.0.8 it has the same head+tail window, only the cut marker differs; see /opt/data notes RESEARCH.md)
- decision (First Mate, 2026-12-23, sync v1.0.8; not confirmed by the owner, who can change it): `response_window: head` keeps the upstream behaviour (first 2000 + last 2000 chars); `head_tail` differs only in the cut marker.

## Goal judge feedback relay
- purpose: Opt-in relay of the judge's last continue reason into the next continuation prompt, capped at 2000 characters.
- commits: a40934ce6a
- files: A local-tests/test_goal_feedback.py; M hermes_cli/config_defaults.py; M hermes_cli/goals.py
- tests: local-tests/test_goal_feedback.py
- config: goals.relay_judge_feedback
- keywords: goal judge, continue reason, feedback relay, continuation prompt, opt-in
- decision: fork (merge v0.23.6: keyword match only, upstream changed no fork-added file and has no equivalent function; fork implementation kept)

## Goal verifier judge
- purpose: Opt-in verifier judge that checks the goal in a fresh-context child with read-only tools, enforced at dispatch, and falls back to the llm judge when it cannot run. A runtime that runs its own tools (`codex_app_server`, ACP, external process) cannot enforce the whitelist, so `launch` refuses a read-only child there. The terminal guard permits only the commands and options in the tables of `hermes_cli/readonly_command.py`. A text guard cannot see an alias, a shell function or a different `PATH`, a program that a config file starts (git, sqlite, ripgrep), or a side effect of a read; only a sandbox is full protection.
- commits: f9d4156c9a c311f9e128 6c39a99790 d1b313ab83 eba12a0fd14
- files: A hermes_cli/goal_verifier.py; A hermes_cli/readonly_command.py; A local-tests/test_goal_verifier.py; A local-tests/test_goal_verifier_parent.py; A local-tests/test_goal_verifier_readonly.py; A local-tests/test_design_d4_terminal_guard.py; A local-tests/test_goal_verifier_agent_provider.py; M agent/subagent_lifecycle.py; M agent/subagents/child_run.py; M tools/context.py; M gateway/platforms/api_server.py; M gateway/run_goals.py; M gateway/session_api_turn.py; M hermes_cli/cli_loops_mixin.py; M hermes_cli/config_defaults.py; M hermes_cli/goals.py; M hermes_cli/plugins.py; M tui_gateway/prompt_turn.py
- tests: local-tests/test_goal_verifier.py local-tests/test_goal_verifier_parent.py local-tests/test_goal_verifier_readonly.py local-tests/test_design_d4_terminal_guard.py local-tests/test_goal_verifier_agent_provider.py
- config: goals.judge.mode
- keywords: goal verifier, fresh context, read-only tools, subagent, judge mode
- decision: fork (upstream /goal has no equivalent; see /opt/data notes RESEARCH.md; merge v1.0.8: the tool whitelist is thread-local, so `await_child` in `agent/subagents/child_run.py` sets it, with the terminal guard, in the thread that runs the child and clears it after the child)

## Goal judge error pause
- purpose: Opt-in pause of the goal after a configurable number of judge failures in a row, instead of looping on fail-open.
- commits: cbb54081df
- files: A local-tests/test_goal_judge_error.py; M hermes_cli/config_defaults.py; M hermes_cli/goals.py
- tests: local-tests/test_goal_judge_error.py
- config: goals.judge.on_error goals.judge.max_errors
- keywords: goal judge, judge failure, pause, error counter, fail open
- decision: fork (upstream /goal has no equivalent; see /opt/data notes RESEARCH.md)

## Goal loop: several goals per session
- purpose: Opt-in support for several goals in one session, each with its own check, managed with item commands.
- commits: 1866e04fd0 dbd97ad6f7 47fa780c1e6 2d7edf7d472
- files: M hermes_cli/config_defaults.py; M hermes_cli/goal_command.py; M hermes_cli/goals.py; M hermes_cli/goals/progress.py; M hermes_cli/gateway_automation.py; A local-tests/test_goal_multi.py; A local-tests/test_goal_multi_gateway_cli.py; A local-tests/test_goal_done_sticky.py
- tests: local-tests/test_goal_multi.py local-tests/test_goal_multi_gateway_cli.py local-tests/test_goal_done_sticky.py
- config: goals.multi
- keywords: goal loop, several goals, goal item, item check, multi goal, goal items
- decision: fork (upstream /goal has no equivalent; see /opt/data notes RESEARCH.md)
- switch: goals.multi (default false). Commands: /goal item add <id> <text> -- check: <check>, /goal item rm <id>, /goal items

## Goal loop: done goals stay done
- purpose: With goals.multi true, a judge-confirmed item stays done on resume and when a new session goal is set.
- commits: dbd97ad6f7
- files: M hermes_cli/goal_command.py; M hermes_cli/goals.py; A local-tests/test_goal_done_sticky.py
- tests: local-tests/test_goal_done_sticky.py
- config: goals.multi
- keywords: goal loop, done goal, sticky, resume, judge confirmed, reopen
- decision: fork (upstream /goal has no equivalent; merge v1.0.3: upstream package hermes_cli/goals/ kept, fork code kept in manager.py next to the upstream needs_user / blocker re-check code; the judge prompts stay in hermes_cli/goal_prompts.py with the upstream needs_user text ported there)
- switch: only with goals.multi: true. Resume and a new session goal never reopen a judge-confirmed item. Adding a done id again is refused.

## Goal verifier: fail-closed
- purpose: Opt-in fail-closed verifier, so an unavailable verifier never gives a done verdict.
- commits: f8747a97b5
- files: M hermes_cli/config_defaults.py; M hermes_cli/goal_verifier.py; M hermes_cli/goals.py; A local-tests/test_goal_verifier_failclosed.py
- tests: local-tests/test_goal_verifier_failclosed.py
- config: goals.judge.verifier_fallback goals.judge.mode goals.judge.on_error goals.judge.max_errors
- keywords: goal verifier, fail closed, verifier fallback, llm fallback, verdict continue, judge error
- decision: fork (upstream /goal has no equivalent; see /opt/data notes RESEARCH.md)
- switch: goals.judge.verifier_fallback (default llm, option none). With none and goals.judge.mode: verifier, an unavailable verifier makes no llm judge call and gives verdict continue, never done. It counts for goals.judge.on_error and max_errors.
- gateway platform turns: the turn releases its running-agent slot before the post-turn goal hook runs, so a registry lookup finds no agent. The turn now fills a ref that the caller hands to the hook as turn_agent (gateway/run_inbound.py, gateway/run_goals.py). Webhook, telegram and all other push platforms give the verifier its parent agent. The registry lookup stays as fallback.
- gateway platform tests: local-tests/test_goal_verifier_parent_gateway.py

## Goal loop: no lost goal items
- purpose: `/goal start` resumes the goal instead of replacing it, and every write of the goal (item edit, /goal command, first goal_set, CLI verdict, compression) keeps what another writer stored meanwhile.
- commits: this commit
- files: M hermes_cli/goal_command.py; M hermes_cli/goal_items.py; M hermes_cli/goals/manager.py; M hermes_cli/cli_loops_mixin.py; M hermes_cli/goal_restart.py; M tools/goal_tools.py; M tui_gateway/prompt_turn.py; M persistence/housekeeping/state_meta.py; M persistence/sqlite/_holder.py; M persistence/sqlite/housekeeping/state_meta.py; A local-tests/test_goal_item_loss.py; A local-tests/test_goal_control_loss.py
- tests: local-tests/test_goal_item_loss.py local-tests/test_goal_control_loss.py
- config: none
- keywords: goal items lost, goal start, two writers, lost update, compare and set
- decision: fork (upstream PR 149859, open, guards the upstream goal controls the same way; when it lands, examine `on_stored_goal`, `_replace_goal` and `evaluate_held_turn` again)
- switch: none. `/goal start [N]` acts like `/goal resume [N]`; `/goal start <text>` and `/goal -- start` still set a new goal. `/goal clear` clears an item added at the same moment too; it stays in the cleared row and `/goal resume` brings it back.

## Goal loop: model tools
- purpose: Opt-in model tools for the goal loop, so the model can set, read, update, claim, ask the owner about, and block goal items while the other open items keep going.
- commits: c7266f1f66 d50df575e4 10c836029d f2b427d5c9 65715913b1
- files: M hermes_cli/config_defaults.py; A hermes_cli/goal_claim.py; M hermes_cli/goals.py; M hermes_cli/tools_config.py; A local-tests/test_goal_claim_tool.py; A local-tests/test_goal_decision_block_tools.py; A local-tests/test_goal_tools.py; A local-tests/test_goal_tools_every_platform.py; A tools/goal_tools.py; M toolsets.py
- tests: local-tests/test_goal_tools.py local-tests/test_goal_claim_tool.py local-tests/test_goal_decision_block_tools.py local-tests/test_goal_tools_every_platform.py
- config: goals.agent_tools goals.multi
- keywords: goal tools, toolset goals, goal_set, goal_status, goal_progress, goal_claim, goal_decision, goal_block, platform toolsets, every platform
- decision: fork (merge v1.0.3: upstream gives no goal tools; the fork names that tools/goal_tools.py imports are re-exported from hermes_cli/goals/__init__.py; `dont_ask_user_input` and goal items also map the new upstream needs_user verdict like blocked)
- switch: goals.agent_tools (default false, needs goals.multi: true). It turns on the toolset goals with goal_set, goal_status, goal_progress, goal_claim, goal_decision and goal_block. A blocked or owner item gets no judge call; the other open items get a continuation.
- switch: goals.agent_tools also adds the toolset goals to the resolved toolsets of EVERY platform. The toolset is in no platform default, so before this the key alone gave the model nothing: the user also had to add goals to platform_toolsets.<platform> by hand, and each goal loop ran with a model that could not touch its own items. The fold-in is in the 1 place every caller resolves its toolsets through, tools_config._get_platform_tools, so all 4 goal loop callers get it: the CLI and the webapp (platform key cli), the gateway (the chat platform) and the API server (api_server). It is the opt-in path only. The key false or absent changes nothing, an explicitly saved empty platform_toolsets list still means no toolset, and agent.disabled_toolsets still overrides it. The key is read with the same truthiness as goals.agent_tools_enabled, so the 2 reads cannot disagree.

## Goal loop: go gate
- purpose: Opt-in go gate for the goal loop, so a new goal waits for an owner message with the word "go", and each other owner message pauses the loop until the next go.
- commits: 85892f94c1 67bbb50bfe
- files: M gateway/run_goals.py; M gateway/run_inbound.py; M hermes_cli/cli_loops_mixin.py; M hermes_cli/cli_tui_runtime_mixin.py; M hermes_cli/config_defaults.py; M hermes_cli/goal_command.py; M hermes_cli/goals.py; A local-tests/test_goal_owner_gate.py; A local-tests/test_goal_owner_gate_wiring.py; M tools/goal_tools.py; M tui_gateway/methods_prompt.py; M tui_gateway/prompt_turn.py
- tests: local-tests/test_goal_owner_gate.py local-tests/test_goal_owner_gate_wiring.py
- config: goals.owner_gate
- keywords: go gate, owner gate, owner message, goal approval, pause on owner message, awaiting go
- decision: fork (upstream /goal has no equivalent; see /opt/data notes RESEARCH.md)
- switch: goals.owner_gate (default false). On, GoalManager.set parks the new goal with status paused and awaiting_go, so /goal and goal_set start no turn and ask the owner for a go. GoalManager.on_owner_message runs before the turn at all 3 entry points: the CLI (cli_tui_runtime_mixin), the webapp (methods_prompt prompt.submit) and the gateway (run_inbound). A go as a whole word activates the goal and keeps the turn budget; each other owner message pauses it with the reason "owner message". A goal continuation prompt is this fork's own voice and never counts as an owner message. In the gateway, on_owner_message runs only in the claimed slot, before the turn. A message that the lobby check, the drain check or a session limit (of this gateway or of all processes) refuses does not reach it, so it changes no goal and creates no session. An owner message that gets a slot of its own reaches it 1 time, also if an orphan of the queue runs as that turn and the message comes back later; then only owner text that was merged into it meanwhile counts. A message that a running turn takes over (steered or redirected into it, or run by that turn from its queue) gets no slot of its own and does not reach it. A message that arrives while the goal judge of the previous turn runs waits for the judge, then pauses the goal, and the continuation that the judge queued starts no goal turn. evaluate_after_turn gives the verdict owner_gate and spends no turn while the gate holds. A new goal item re-arms the gate, because the changed list needs its own go; /goal resume releases it.

## Goal loop: limits
- purpose: Opt-in limits beside the turn budget, so the goal loop pauses when its continuations make no tool call or when the judge keeps naming the same obstacle.
- commits: f99f91d881
- files: M gateway/run_goals.py; M hermes_cli/cli_loops_mixin.py; M hermes_cli/config_defaults.py; M hermes_cli/goals.py; A local-tests/test_goal_limits.py; A local-tests/test_goal_limits_wiring.py; M tui_gateway/prompt_turn.py
- tests: local-tests/test_goal_limits.py local-tests/test_goal_limits_wiring.py
- config: goals.limits.idle_pause_after goals.limits.stall_pause_after
- keywords: goal limits, idle loop, no tool call, stalled judge, same reason, loop pause, idle_turns, similar_rejects
- decision: fork (upstream /goal has no equivalent; see /opt/data notes RESEARCH.md)
- switch: goals.limits.idle_pause_after and goals.limits.stall_pause_after (both default 0 = off). The counters idle_turns, similar_rejects and last_reject move on each continuation either way; only the pause is opt-in. idle_pause_after counts goal turns in a row that made no tool call; one tool call resets it. The count comes from the turn's own run_conversation result, scoped to this turn by current_turn_user_idx, and all 3 entry points pass it: the CLI (cli_loops_mixin), the webapp (prompt_turn) and the gateway (run_goals, through the post-turn hook). An unknown count is never counted as idle, so no caller can pause a goal by accident. stall_pause_after counts how often the judge gave the same continue reason in a row; a reword counts as the same obstacle at 0.8 word overlap, a different reason starts over. Both are checked only where a continuation would be issued, so a done or blocked verdict still settles the goal. goals.multi uses the item reason for the same 2 limits. /goal resume clears all 3 counters, so it overrides the pause with the budget intact.

## Goal loop: restart resume
- purpose: Opt-in resume of a goal turn that a restart cut off, with exactly 1 continuation after the next start, for the API server too, and with a limit against a restart loop.
- commits: 353db91281
- files: M gateway/run_goals.py; M gateway/run_inbound.py; M gateway/run_startup.py; M hermes_cli/cli_tui_runtime_mixin.py; M hermes_cli/config_defaults.py; A hermes_cli/goal_restart.py; M local-tests/test_goal_owner_gate_wiring.py; A local-tests/test_goal_restart.py; M tui_gateway/prompt_turn.py
- tests: local-tests/test_goal_restart.py
- config: goals.resume_on_start goals.max_restart_resumes
- keywords: restart resume, interrupted goal turn, running marker, resume on start, state_meta marker, boot id, restart limit, api server resume
- decision: fork (upstream resumes a restart-interrupted session only for push platforms and only from GatewayRunner._running_agents, so an API-server run and a local turn are never replayed; see /opt/data notes RESEARCH.md)
- switch: goals.resume_on_start (default false) and goals.max_restart_resumes (default 3). On, a starting goal turn writes a marker goal:running:<session_id> into state_meta, but only with an active goal, and removes it in a finally when the turn ends; so only a process that died mid-turn leaves one. All 3 entry points mark their turns: the CLI (cli_tui_runtime_mixin), the webapp (prompt_turn) and the gateway (run_inbound). The marker carries the session, the platform, the process boot_id, the start time and the resume count. At each gateway start run_startup calls GatewayGoalsMixin._resume_interrupted_goals after _schedule_resume_pending_sessions, so a session the existing resume_pending path owns is skipped instead of getting a second turn. Each marker of another boot whose goal is still active is claimed with 1 atomic state_meta write that rebinds it to this boot with the raised count, so a second scan queues nothing, and then gets exactly 1 continuation: through the adapter FIFO for a push platform, through the local admission for a local route and inline through the adapter for api_server, whose adapter cannot push. At goals.max_restart_resumes the goal is paused with the reason "restart limit" instead, so a turn that keeps killing the process cannot restart-loop. A continuation that nothing can carry drops its claim, so no later start retries it.


## Goal loop: webhook continuation
- purpose: A goal that continues after a webhook turn runs its continuation as the next turn of the same webhook session, and the answer goes to the same route target.
- commits: a3d6bae89b
- files: M gateway/platforms/webhook.py; M gateway/run_goals.py; A local-tests/test_goal_webhook_continuation.py
- tests: local-tests/test_goal_webhook_continuation.py
- config: none
- keywords: webhook goal, goal continuation, webhook_complete, admit_route_wake, route toolsets, fail-closed verifier
- decision: fork (upstream queues the continuation in the adapter FIFO, which a webhook route never reads)
- switch: none. A webhook source admits the continuation with admit_route_wake, as LOCAL does. The webhook finalizer waits for the pending admissions of the session, then ends it with webhook_complete. With no active goal nothing is admitted. The fail-closed verifier reads files: give the route toolsets with file or terminal (the verifier uses the intersection with the parent toolsets); without one of them the goal never reaches done.

## Goal verifier: read toolsets
- purpose: Opt-in read toolsets for the verifier child, so webhook goals (toolset hermes-webhook, no file, no terminal) get verified without a route toolsets grant.
- commits: 62d4f98358
- files: M agent/subagent_lifecycle.py; M hermes_cli/config_defaults.py; M hermes_cli/goal_verifier.py; M hermes_cli/plugins.py; M tools/delegate_tool_toolsets.py; A local-tests/test_goal_verifier_toolsets.py
- tests: local-tests/test_goal_verifier_toolsets.py
- config: goals.judge.mode goals.judge.verifier_fallback
- keywords: goal verifier, verifier toolsets, read toolsets, webhook goal, read-only terminal, command guard
- decision: retired by K3/K4 (7ccad9ace2): the verifier stays inside the parent toolsets; config key goals.judge.verifier_toolsets has no effect
- switch: none. The verifier uses the intersection with the parent toolsets: file and terminal only when the judged turn has them. The child stays read-only: the read-only tool whitelist applies, and the central dangerous-command detector (detect_dangerous_command) guards its terminal.

## Goal loop: park on a background process
- purpose: Opt-in park of a goal with several items on a background process of the session, in place of a continuation turn.
- commits: f448d02bb0e baf16d061e1
- files: M hermes_cli/config_defaults.py; A hermes_cli/goal_items.py; M hermes_cli/goals/manager.py; M hermes_cli/cli_loops_mixin.py; M gateway/run_goals.py; M gateway/session_viewer_automation.py; M tui_gateway/prompt_turn.py; M website/docs/user-guide/features/goals.md; A local-tests/test_goal_park_on_background.py
- tests: local-tests/test_goal_park_on_background.py
- config: goals.park_on_background
- keywords: park on background, background process, goal wait, parked goal
- decision: fork (no upstream equivalent known; merge v1.0.8: the classic CLI on a gateway gets the park through `gateway/session_viewer_automation.py`)

## Goal loop: hooks after the delivery
- purpose: The answer of a turn is delivered before the post-turn hooks (goal judge or verifier) run. The hooks run inline, as in upstream, without a delivery signal of the adapter and for a session without a stored goal or loop (nothing can delay its answer, and the late path kept the drain busy after the settlement). If the store gives no proof of that, they run after the delivery.
- commits: 7301ffa4be2 44b134e4326 1fe701973cd
- files: A gateway/run_post_turn.py; M gateway/run_goals.py; M gateway/run_inbound.py; A local-tests/test_goal_verify_after_send.py; A local-tests/test_goal_verify_after_send_local.py
- tests: local-tests/test_goal_verify_after_send.py local-tests/test_goal_verify_after_send_local.py
- config: none
- keywords: post-turn hooks, post delivery, verifier delay, answer before verdict, goal judge
- decision: fork (no upstream equivalent known)

## Kanban stop guard: only successful terminal calls
- purpose: The kanban stop guard counts only terminal calls that succeeded, so a failed command does not end the worker early.
- finding: 2e65b9701f49
- commits: 2a75a48625
- files: M agent/kanban_stop.py
- tests: local-tests/test_kanban_stop_failed_terminal.py
- config: none
- keywords: kanban stop guard, terminal, failed command, worker stop
- decision: fork (port of fork-mining finding 2e65b9701f49, round 2; no upstream equivalent known)

## Merge guard for compressed-summary rows
- purpose: Two adjacent user rows are never merged when one is a _compressed_summary row, so the summary stays a separate row.
- finding: 13e67eb236fe
- finding: efff2fc6c8bd
- commits: 563c4f9848; this commit ("fork: never merge LCM summary rows, add branch tests (finding efff2fc6c8bd)")
- files: M agent/agent_runtime_helpers.py; M session_rules/turns.py
- tests: local-tests/test_merge_guard_compressed_summary.py
- config: none
- keywords: compressed summary, merge, user rows, compression
- decision: fork (port of fork-mining finding 13e67eb236fe, round 2; no upstream equivalent known; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Stream-unsupported word match
- purpose: The provider error 'stream not supported' is matched as whole words before the non-stream fallback, so other errors do not trigger it.
- finding: 361330d67462
- commits: e8a21de5ed
- files: M agent/anthropic_adapter.py; M agent/chat_completion_helpers.py
- tests: local-tests/test_stream_unsupported_word_match.py
- config: none
- keywords: stream not supported, fallback, provider error, word match
- decision: fork (port of fork-mining finding 361330d67462, round 2; no upstream equivalent known)

## Cron agent-reported timeout re-run
- purpose: A cron run whose agent reports a timeout uses the unreachable re-run path instead of a final failure.
- finding: 9b3bb1bb815b
- commits: a55edaedfc
- files: M cron/scheduler.py; M cron/unreachable_retry.py
- tests: local-tests/test_cron_agent_reported_timeout.py
- config: none
- keywords: cron, timeout, unreachable, re-run, retry
- decision: fork (port of fork-mining finding 9b3bb1bb815b, round 2; no upstream equivalent known; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Native-vision claim persistence
- purpose: The native-vision claim text of vision_analyze stays in the persisted session, so a resumed session keeps it.
- finding: 86820b8eacde
- commits: b18a281334
- files: M tools/vision_tools.py
- tests: local-tests/test_native_vision_claim_persistence.py
- config: none
- keywords: vision, native vision, session persistence, vision_analyze
- decision: fork (port of fork-mining finding 86820b8eacde, round 2; no upstream equivalent known)

## Steer defers unstarted tool calls
- purpose: Opt-in: on /steer, tool calls of the current batch that did not start yet are deferred instead of executed.
- finding: 85c6be58bf73
- commits: 987449ad65
- files: M agent/agent_init.py; M agent/tool_executor.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md
- tests: local-tests/test_steer_defers_tools.py
- config: agent.steer_defers_pending_tools
- keywords: steer, defer, pending tool calls, interrupt
- decision: fork (port of fork-mining finding 85c6be58bf73, round 2; no upstream equivalent known; merge v1.0.8: the concurrent defer is `_ConcurrentBatch._defer_for_steer`, a blocked slot that the upstream landing writes)

## Verification gate for no-tool answers
- purpose: Opt-in: a final answer that claims work without any tool call in the turn gets one verification nudge.
- finding: 5b113ca777a4
- commits: db7e5583f8
- files: M agent/agent_init.py; M agent/turn_context.py; M agent/turn_final_response.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md
- tests: local-tests/test_verification_gate.py
- config: agent.verification_gate
- keywords: verification gate, no-tool answer, claim, nudge
- decision: fork (port of fork-mining finding 5b113ca777a4, round 2; no upstream equivalent known)

## DSML tool-call markup scrubber
- purpose: Text-encoded DSML tool-call markup is removed from streamed and final text.
- finding: ea23b2254319
- commits: 97cdd8ded8
- files: M agent/agent_init.py; M agent/stream_delivery.py; A agent/tool_call_scrubber.py; M agent/turn_context.py; M gateway/run.py; M gateway/stream_consumer.py; M gateway/stream_consumer_think.py
- tests: local-tests/test_tool_call_scrubber.py
- config: none
- keywords: dsml, tool-call markup, scrub, stream
- decision: fork (port of fork-mining finding ea23b2254319, round 2; no upstream equivalent known)

## Kanban shared write lock
- purpose: Opt-in: board writes take a file lock that the dispatcher shares, so concurrent writers do not collide.
- finding: cc498384c6bd
- commits: e8c4670269
- files: M hermes_cli/config_defaults.py; M hermes_cli/kanban_db_connect.py; M website/docs/user-guide/features/kanban.md
- tests: local-tests/test_kanban_shared_write_lock.py
- config: kanban.shared_write_lock
- keywords: kanban, write lock, dispatcher, concurrency
- decision: fork (port of fork-mining finding cc498384c6bd, round 2; no upstream equivalent known)

## Kanban attachment integrity and attach_file tool
- purpose: Kanban attachments store a sha256 and are checked on read; opt-in kanban_attach_file tool and path heuristic.
- finding: 5e64810f44a7
- commits: 7ae428a9c4
- files: M hermes_cli/config_defaults.py; M hermes_cli/kanban_db.py; M hermes_cli/kanban_db_connect.py; M plugins/kanban/dashboard/plugin_api.py; M tools/kanban_tools.py; M tools/kanban_tools_schemas.py; M website/docs/user-guide/features/kanban.md
- tests: local-tests/test_kanban_attach_integrity.py
- config: kanban.attach_file_tool, kanban.attach_path_heuristic
- keywords: kanban, attachment, sha256, integrity, attach_file
- decision: fork (port of fork-mining finding 5e64810f44a7, round 2; no upstream equivalent known)

## Slim kanban_show payload
- purpose: Opt-in: kanban_show returns a slim payload without repeated body and event data.
- finding: 2ee50741fb55
- commits: 81bd60c758
- files: M agent/agent_init.py; M agent/prompt_builder.py; M agent/system_prompt.py; M hermes_cli/config_defaults.py; M tools/kanban_tools.py; M tools/kanban_tools_schemas.py; M website/docs/user-guide/features/kanban.md
- tests: local-tests/test_kanban_show_slim.py
- config: kanban.slim_show
- keywords: kanban_show, slim, payload, tokens
- decision: fork (port of fork-mining finding 2ee50741fb55, round 2; no upstream equivalent known; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Concise-output guidance and inference timer
- purpose: Opt-in system-prompt guidance for concise output, and an opt-in inference timer in the CLI status bar.
- finding: 0273e533566e
- commits: 6f83aeaadc
- files: M agent/agent_init.py; M agent/prompt_builder.py; M agent/system_prompt.py; M hermes_cli/cli_chat_turn_mixin.py; M hermes_cli/cli_init_mixin.py; M hermes_cli/cli_status_bar_mixin.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md
- tests: local-tests/test_concise_output_guidance.py
- config: agent.concise_output_guidance, display.inference_timer
- keywords: concise output, prompt guidance, inference timer, status bar
- decision: fork (port of fork-mining finding 0273e533566e, round 2; no upstream equivalent known)

## Compaction at turn end
- purpose: Opt-in: context compaction runs at the end of a turn instead of in the middle of the next one.
- finding: b64d33113e77
- commits: bf8d0b2042
- files: M agent/agent_init.py; M agent/conversation_compression.py; M agent/turn_context_compaction.py; M agent/turn_finalizer.py; M gateway/run.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md
- tests: local-tests/test_turn_end_compaction.py
- config: compression.turn_end
- keywords: compaction, compression, turn end, context
- decision: fork (port of fork-mining finding b64d33113e77, round 2; no upstream equivalent known; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## API-server data-URL export in streams
- purpose: Opt-in: the API server streams generated data-URL exports to the client; goal flags for no-ask runs.
- finding: 1c607768b245
- commits: f696b4ce9a
- files: M gateway/platforms/api_server.py; M gateway/platforms/api_server_openai_routes.py; M hermes_cli/config_defaults.py; M hermes_cli/goals.py; M website/docs/user-guide/features/api-server.md
- tests: local-tests/test_api_server_stream_data_url.py
- config: gateway.api_server.stream_data_url_exports
- keywords: api server, data url, stream, export, no-ask
- decision: fork (port of fork-mining finding 1c607768b245, round 2; no upstream equivalent known)

## API-server per-IP rate limit and /v2 aliases
- purpose: Opt-in per-IP request rate limit and /v2 route aliases for the API server, plus an OpenAPI generator and a small client.
- finding: 317da66d5885
- commits: a600717fdf
- files: M gateway/platforms/api_server.py; M hermes_cli/config_defaults.py; A scripts/gen_openapi.py; A scripts/hermes_client.py; M website/docs/user-guide/features/api-server.md
- tests: local-tests/test_api_server_rate_limit.py
- config: gateway.api_server.rate_limit_per_minute, gateway.api_server.v2_aliases
- keywords: api server, rate limit, per ip, v2, openapi
- decision: fork (port of fork-mining finding 317da66d5885, round 2; no upstream equivalent known)

## TUI gateway peer-gone disconnect
- purpose: A websocket client that leaves during an RPC is handled as a disconnect, not as an error.
- finding: 18418fad64c6
- commits: bf89350e88
- files: M tui_gateway/ws.py
- tests: local-tests/test_ws_peer_gone.py
- config: none
- keywords: tui gateway, websocket, disconnect, peer gone, rpc
- decision: fork (port of fork-mining finding 18418fad64c6, round 2; no upstream equivalent known; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Chain-of-Note hint and relevant-turns session search
- purpose: Opt-in Chain-of-Note hint for memory context and an opt-in relevant-turns read mode for session_search.
- finding: 07e8dfe527ed
- commits: 01552d091b
- files: M agent/memory_context.py; M hermes_cli/config_defaults.py; M tools/session_search_tool.py; M website/docs/user-guide/features/memory.md
- tests: local-tests/test_chain_of_note_and_turn_search.py
- config: memory.chain_of_note_hint, memory.session_search_relevant_turns
- keywords: chain of note, memory, session_search, relevant turns
- decision: fork (port of fork-mining finding 07e8dfe527ed, round 2; no upstream equivalent known; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Widget intent limit
- purpose: Configurable prompt length cap for a desktop widget intent (hermes.send()); over-length intents are rejected, never truncated.
- commits: this commit ("fork: make widget intent limit configurable (display.widget_intent_max_chars, default 4000)")
- files: A apps/desktop/src/store/widget-intent.ts; M apps/desktop/src/app/session/hooks/use-hermes-config.ts; M apps/desktop/src/components/assistant-ui/inline-preview-directive.tsx; M apps/desktop/src/components/assistant-ui/inline-preview-directive.test.ts; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md; A local-tests/test_widget_intent_max_chars.py
- tests: local-tests/test_widget_intent_max_chars.py
- config: display.widget_intent_max_chars
- keywords: widget intent, hermes.send, inline preview, too_long, intent limit
- decision: fork (no upstream equivalent known)

## Goal loop: structured subgoals
- purpose: `GoalState.subgoals` is a `list[Subgoal]` (`hermes_cli/goal_subgoals.py`), not the upstream `list[str]`. One list has the plain extra criteria and the goal items with a check. A test that compares subgoals with texts reads `s.text`.
- commits: a1f8acdd51
- files: A hermes_cli/goal_subgoals.py; A local-tests/test_goal_subgoals.py; M hermes_cli/goals/manager.py; M tools/goal_tools.py; M tui_gateway/methods_session_control.py; M tests/hermes_cli/test_slash_folds.py
- tests: local-tests/test_goal_subgoals.py; tests/hermes_cli/test_slash_folds.py
- config: none
- keywords: subgoal, subgoals, goal items, GoalState
- decision: fork (merge v1.0.8: upstream keeps `list[str]`; the 2 comparisons in tests/hermes_cli/test_slash_folds.py read the text of each subgoal)

## Goal loop config keys
Every key is opt-in; with all defaults the loop behaves like `main`.

| Key | Default | Allowed values | Effect |
|---|---|---|---|
| `goals.max_turns` | `250` | integer > 0 | Continuation turns before the goal auto-pauses (`/goal resume` continues). |
| `goals.judge.response_window` | `head` | `head`, `head_tail` | Part of the last reply the judge sees. Both values keep the first 2000 + last 2000 chars since v1.0.8 (upstream); only the cut marker differs. |
| `goals.judge.mode` | `llm` | `llm`, `verifier` | `llm` rates the last reply; `verifier` runs a fresh child with read-only tools that re-runs the goal check. |
| `goals.judge.verifier_fallback` | `llm` | `llm`, `none` | When the verifier cannot run: ask the llm judge, or fail closed (verdict `continue`, never `done`). |
| `goals.judge.verifier_subgoals` | `false` | `true`, `false` | With `judge.mode: verifier`: give the `/subgoal` criteria to the verifier child as extra completion criteria. Off = only the llm judge sees them. |
| `goals.judge.on_error` | `continue` | `continue`, `pause` | On judge failures keep looping, or pause after `max_errors` failures in a row. |
| `goals.judge.max_errors` | `3` | integer > 0 | Judge failures in a row before `on_error: pause` pauses the goal. |
| `goals.relay_judge_feedback` | `false` | `true`, `false` | Add the judge's last continue reason (max 2000 chars) to the continuation prompt. |
| `goals.multi` | `false` | `true`, `false` | Several goal items per session (`/goal item add`); done when no item is open. |
| `goals.agent_tools` | `false` | `true`, `false` | Model tools of toolset `goals` on every platform; needs `goals.multi: true`. |
| `goals.owner_gate` | `false` | `true`, `false` | A new goal waits for an owner "go"; each other owner message pauses the loop. |
| `goals.limits.idle_pause_after` | `0` | integer >= 0, `0` = off | Pause after N continuations in a row with no tool call. |
| `goals.limits.stall_pause_after` | `0` | integer >= 0, `0` = off | Pause after the judge gave the same continue reason N times in a row. |
| `goals.resume_on_start` | `false` | `true`, `false` | A goal turn that a restart cut off gets exactly 1 continuation after the next gateway start. |
| `goals.max_restart_resumes` | `3` | integer > 0 | Restart resumes of one goal before it is paused instead (read only with `resume_on_start: true`). |
| `goals.requeue_during_compress` | `false` | `true`, `false` | A goal continuation that meets a manual `/compress` on the TUI path is queued and runs when the compress ends. Off = it is dropped. |
| `goals.park_on_background` | `false` | `true`, `false` | With `goals.multi`: a continue verdict while the session owns a running background process parks the goal on that process (verdict `wait`). Off = the loop continues. |


## Local probe: read timeout ends the fingerprint waterfall
- purpose: With the opt-in key, a read timeout in detect_local_server_type ends the probe waterfall, so a server that accepts but does not answer costs one probe per TTL.
- finding: 4afb56571f81
- commits: this commit ("fork: read timeout ends local server fingerprint waterfall (finding 4afb56571f81)")
- files: M agent/model_metadata.py; M agent/model_metadata_http.py; M hermes_cli/config_defaults.py
- tests: local-tests/test_local_probe_read_timeout.py
- config: agent.local_probe_stop_on_read_timeout
- keywords: detect_local_server_type, read timeout, fingerprint, probe waterfall
- decision: fork (port of fork-mining finding 4afb56571f81; behind an opt-in key, default off)

## Compression: defer when the middle cannot cover the deficit
- purpose: With the opt-in key, compress() returns the transcript unchanged and makes no summary call when the compressible middle, at half reclaim, cannot cover the tokens over the threshold.
- finding: 67358932c1b4
- commits: this commit ("fork: defer compression when the middle cannot cover the deficit (finding 67358932c1b4)")
- files: M agent/context_compressor.py; M agent/context_compressor_prellm.py; M hermes_cli/config_defaults.py
- tests: local-tests/test_compression_defer_small_middle.py
- config: compression.defer_when_middle_too_small
- keywords: compression, defer, expected savings, middle window, summary call
- decision: fork (port of fork-mining finding 67358932c1b4; behind an opt-in key, default off; lives in PreLlmSkipMixin next to _feasibility_skip)


## Merged user turns keep the api_content sidecar
- purpose: When adjacent plain-text user turns are merged (sequence repair, micro compaction), the merged row rebuilds its api_content sidecar from each row's wire text, so injected context is still replayed.
- finding: d22996c61afa
- commits: this commit ("fork: keep api_content when user turns are merged (finding d22996c61afa)")
- files: M session_rules/turns.py; M agent/micro_compaction.py
- tests: local-tests/test_merged_user_api_content.py
- keywords: api_content, sidecar, merge, user turns, replay
- decision: fork (port of fork-mining finding d22996c61afa; bug fix, no config key; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Context-fill warning before auto-compression
- purpose: With the opt-in key, 1 warn status per compression cycle when the prompt tokens reach the warning threshold of the context window; a compaction re-arms it. No message enters the history.
- finding: 1782f79fc848
- commits: this commit ("fork: context-fill warning before auto-compression (finding 1782f79fc848)")
- files: M agent/turn_context.py; A agent/turn_context_hints.py; M agent/agent_init.py; M run_agent.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md; M local-tests/fork_surface.json
- tests: local-tests/test_context_fill_warning.py
- config: compression.warning_enabled, compression.warning_threshold, compression.warning_message
- keywords: context fill, warning, compression threshold, status
- decision: fork (port of fork-mining finding 1782f79fc848; behind an opt-in key, default off; emitted through _emit_warning; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## /usage line with the served model and its window
- purpose: /usage shows 1 line with the model that served the session (routing-proxy header) and the context window. No line without a served model. The fork re-budgets the window in agent/served_model.py; agent/adaptive_context.py is not ported.
- finding: f56cd9023313
- commits: this commit ("fork: /usage line with served model and window (finding f56cd9023313)")
- files: M agent/served_model.py; M gateway/slash_commands_status.py; M locales/*.yaml
- tests: local-tests/test_usage_served_model_line.py
- keywords: usage, served model, context window, routing proxy
- decision: fork (reduced port of fork-mining finding f56cd9023313; display only, no behaviour change, no config key; en and de text, other locales carry the English text because the placeholder parity test needs the key)

## Strip chat-template special tokens from untrusted text
- purpose: With the opt-in key, chat-template special tokens (`<|im_start|>`, `[INST]`, `<<SYS>>`, reserved tokens, nested forms) in user and tool text are replaced by `[REMOVED_SPECIAL_TOKEN]` in the request copy. The stored history is not changed.
- finding: 21ce6bbb0eb4
- commits: this commit ("fork: strip chat-template special tokens from untrusted text (finding 21ce6bbb0eb4)")
- files: M agent/message_sanitization.py; M agent/turn_request_assembly.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md; M local-tests/fork_surface.json
- tests: local-tests/test_special_token_sanitization.py
- config: security.sanitize_special_tokens
- keywords: special tokens, chat template, role spoofing, sanitize
- decision: fork (reduced port of fork-mining finding 21ce6bbb0eb4; behind an opt-in key, default off; applied on the wire copy only, so history bytes stay stable)

## Recover tool calls that a model emits as text
- purpose: With the opt-in key, a chat-completions reply with no native tool calls but with `<tool_call>{"name","arguments"}</tool_call>` text runs those calls, when every name is a loaded tool. Parsing reuses `extract_tool_calls_from_text` of the ACP bridge. Call ids are a hash of the call text, so the history is stable. The bridge is imported only when a reply has a tool_call tag.
- finding: 6b44f1a5996a
- commits: this commit ("fork: recover tool calls that a model emits as text (finding 6b44f1a5996a)")
- files: A agent/text_tool_calls.py; M agent/turn_response_check.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md; M local-tests/fork_surface.json
- tests: local-tests/test_recover_text_tool_calls.py
- config: agent.recover_text_tool_calls
- keywords: text tool call, tool_call tag, recover, native tool calls
- decision: fork (reduced port of fork-mining finding 6b44f1a5996a; behind an opt-in key, default off; the bare-JSON variants and the tool_choice change of the source are not ported)

## Structured cooldown classification and Kanban exit metadata
- purpose: A 429 with the code `model_cooldown`, `credential_quota` or `rate_limit_error` is classified before provider hooks, with the cooldown scope and the reset window (`reset_seconds`, `reset_at`). A failed turn result carries `cooldown_kind` and `reset_after`. The one-shot exit trailer of a Kanban worker carries both; the dispatcher parks the run (`cooldown_parked`, no failure count) until `reset_after`. Fallback routing of the source (`agent/turn_recovery.py`) is not ported: it is a large change and inert while `fallback_providers` is empty.
- finding: 8b9192bf7f70
- commits: this commit ("fork: structured cooldown classification and kanban exit metadata (finding 8b9192bf7f70)")
- files: M agent/error_classifier.py; M agent/turn_recovery.py; M hermes_cli/cli_single_query.py; M hermes_cli/quiet_single_query.py; M hermes_cli/kanban_db_dispatch.py; M hermes_cli/kanban_db_respawn_guard.py; M hermes_cli/kanban_db.py; M hermes_cli/kanban_ops.py; A agent/error_classifier_byte_size.py; A hermes_cli/kanban_db_dispatch_result.py
- tests: local-tests/test_cooldown_classification.py
- keywords: cooldown, model_cooldown, credential_quota, kanban, exit trailer, reset_after
- decision: fork (reduced port of fork-mining finding 8b9192bf7f70; no config key: only failed rate-limit turns and Kanban exit metadata change; the byte-size helpers of error_classifier.py and DispatchResult moved into new sibling modules to stay under the line caps)

## Thinking-loop nudge
- purpose: With the opt-in key, a reply with no tool call whose reasoning repeats itself (near-duplicate paragraphs, a recurring starter such as "but wait", or 3 overlapping reasoning-only replies) stays as an interim row and 1 nudge row asks the model to change its approach. At most 2 nudges per turn. Reduced port: the progressive summarization of the source (`context_compressor.py`, `conversation_compression.py`) is not ported. The source never called its helper (import bug); here it is called from `finish_text_response` in `agent/turn_final_response.py` (the finish step that `agent/conversation_loop.py` runs), next to the false-stop nudge.
- finding: 8be10f2a5cc3
- commits: this commit ("fork: thinking-loop nudge (finding 8be10f2a5cc3)")
- files: A agent/thinking_loop.py; M agent/turn_final_response.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/configuration.md; M local-tests/fork_surface.json
- tests: local-tests/test_thinking_loop_nudge.py
- config: agent.thinking_loop_nudge
- keywords: thinking loop, repetitive reasoning, nudge, anti-looping
- decision: fork (reduced port of fork-mining finding 8be10f2a5cc3; behind an opt-in key, default off)

## Cron retention sweep guard
- purpose: A non-finite or huge `cron.completed_retention_days` (for example `.nan`, `.inf`, `1e300`) no longer raises in the completed one-shot sweep. The sweep logs a warning, keeps the records, and `get_due_jobs` still dispatches due jobs.
- finding: a99c762112d8
- commits: this commit ("fork: guard the cron retention sweep against invalid cutoff values (finding a99c762112d8)")
- files: M cron/jobs.py
- tests: local-tests/test_cron_retention_invalid_cutoff.py
- keywords: cron, retention, completed_retention_days, cutoff, OverflowError
- decision: fork (bug fix of fork-mining finding a99c762112d8; no config key)

## Cron auto-pause on failure streak
- purpose: With the opt-in key, a recurring job is paused (enabled false, state paused, next_run_at cleared, `paused_reason` set) when its existing `failure_streak` reaches the threshold, and the failure notice says the job is now paused. `resume_job` resets the streak. Reduced port: the new outcome status values and the separate counter of the source are not ported; the upstream `failure_streak` is used.
- finding: 8feef2394084
- commits: this commit ("fork: auto-pause a recurring cron job on a failure streak (finding 8feef2394084)")
- files: M cron/jobs.py; M cron/scheduler.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/features/cron.md; M local-tests/fork_surface.json
- tests: local-tests/test_cron_failure_pause.py
- config: cron.failure_pause_threshold
- keywords: cron, circuit breaker, failure_streak, auto-pause
- decision: fork (reduced port of fork-mining finding 8feef2394084; behind an opt-in key, default off)

## Cron pause after delivery
- purpose: The job field `pause_after_delivery` (default false; cronjob tool argument and `hermes cron create|edit --pause-after-delivery`, `--keep-running-after-delivery`) pauses a recurring job in the same fenced write as the run result, after its first successful, non-silent, non-local delivery. The delivery footer tells the reader that the watcher pauses. The field is per job, so there is no config key.
- finding: 7170338d8bab
- commits: this commit ("fork: pause a cron job after its first delivery (finding 7170338d8bab)")
- files: A cron/delivery_footer.py; M cron/jobs.py; M cron/scheduler_bookkeeping.py; M cron/scheduler_delivery.py; M tools/cronjob_tools.py; M hermes_cli/cron.py; M hermes_cli/subcommands/cron.py; M website/docs/user-guide/features/cron.md
- tests: local-tests/test_cron_pause_after_delivery.py
- keywords: cron, watcher, pause_after_delivery, pause after alert
- decision: fork (port of fork-mining finding 7170338d8bab onto the current scheduler seams: pause is decided in finish_completed_run and applied by mark_job_run; per-job field, default off; the cronjob tool schema is not in the prompt-surface snapshot, which the render left unchanged)

## Cron event log and stale one-shot alert
- purpose: With the opt-in key, each scheduler tick appends `tick_start` and `tick_end` (jobs run, duration) as JSON lines to `logs/cron-events.jsonl` (one rotation to `.jsonl.1` at 10 MB), and a one-shot that missed its grace window without catch-up gets one logged `stale_oneshot_detected` event and one alert per process lifetime. Reduced port: the source's `_jobs_write_lock` and `gc_completed_jobs` are not ported; per-job events and delivery events are not logged.
- finding: d5a1e804db05
- commits: this commit ("fork: cron event log and stale one-shot alert (finding d5a1e804db05)")
- files: A cron/event_log.py; M cron/scheduler_tick.py; M hermes_cli/config_defaults.py; M website/docs/user-guide/features/cron.md; M local-tests/fork_surface.json
- tests: local-tests/test_cron_event_log.py
- config: cron.event_log
- keywords: cron, event log, jsonl, stale one-shot, observability
- decision: fork (reduced port of fork-mining finding d5a1e804db05; behind an opt-in key, default off)

## Cron script occurrence environment
- purpose: A cron script (a `no_agent` script, a pre-run script) gets `HERMES_CRON_JOB_ID` and `HERMES_CRON_OCCURRENCE_AT` in its environment. The occurrence is the `next_run_at` the job was dispatched with (the tick advances the stored value before the run). Unlike the source, the pre-run script of an agent job gets them too, and the monitor script of `cron/monitor.py` does not.
- finding: 61eaa4173270
- commits: this commit ("fork: expose job id and occurrence time to cron scripts (finding 61eaa4173270)")
- files: M cron/scheduler_script.py; M website/docs/user-guide/features/cron.md
- tests: local-tests/test_cron_occurrence_env.py
- keywords: cron, script, environment, HERMES_CRON_JOB_ID, HERMES_CRON_OCCURRENCE_AT, idempotency
- decision: fork (port of fork-mining finding 61eaa4173270; no config key: it only adds two variables to the script environment; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Kanban complete is idempotent for a finished task
- purpose: `kanban_complete` returns success (`already_complete: true`, no summary needed) when the task is already done or archived and the calling worker's run (`HERMES_KANBAN_RUN_ID`) is the latest run of the card. The early-out runs after `_worker_guard`. A stale run still gets the normal error. Reduced port: the source probed any caller; this one answers only the owning run.
- finding: d3046885b07a
- commits: this commit ("fork: kanban_complete is idempotent for a finished task (finding d3046885b07a)")
- files: M tools/kanban_tools.py; A local-tests/test_kanban_complete_idempotent.py
- tests: local-tests/test_kanban_complete_idempotent.py
- keywords: kanban, kanban_complete, idempotent, zombie worker
- decision: fork (port of fork-mining finding d3046885b07a; no config key: it only turns a repeated error into a success for the owning run)

## Kanban worker killed by SIGTERM or SIGINT is not a crash
- purpose: A worker that the dispatcher reaps as killed by SIGTERM or SIGINT (a unit restart, a deploy, Ctrl-C) is classified `interrupted`. Its task goes back to its source phase with run outcome and event `interrupted`, and `consecutive_failures` is not raised, so one restart window cannot trip the breaker. `DispatchResult.interrupted` and the `kanban_ops` dispatch payload list these tasks. Other signals (SIGKILL from the OOM killer, SIGSEGV) stay crashes. Reduced port: the `hermes kanban dispatch` CLI text is not changed.
- finding: 535c7edcc886
- commits: this commit ("fork: kanban worker killed by SIGTERM or SIGINT is not a crash (finding 535c7edcc886)")
- files: M hermes_cli/kanban_db_dispatch.py; M hermes_cli/kanban_db_dispatch_result.py; M hermes_cli/kanban_db.py; M hermes_cli/kanban_ops.py; A local-tests/test_kanban_interrupted_worker.py
- tests: local-tests/test_kanban_interrupted_worker.py
- keywords: kanban, dispatcher, SIGTERM, SIGINT, restart, interrupted, circuit breaker
- decision: fork (reduced port of fork-mining finding 535c7edcc886; no config key: a signal kill by SIGTERM/SIGINT is a restart, never a task failure; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Kanban managed worker adaptive hello deadline
- purpose: The owner waits for a managed worker's hello for `max(60 s, 2 x slowest of the last 8 successful handshakes of this authority)`, capped at 600 s, instead of a fixed `HELLO_SECONDS = 60`. A busy host that boots a worker in 90 s no longer has it declared wedged. With no observation the wait is the old 60 s. Reduced port: the source's infrastructure booking of a hello timeout, `kanban_owner_recovery` changes, and the `pm/worker.py` quiet exit are not ported; `_DeadWorker` stays in `kanban_db_dispatch.py`.
- finding: 2856660725b6
- commits: this commit ("fork: adaptive managed worker hello deadline (finding 2856660725b6)")
- files: M gateway/session_managed_worker.py; A local-tests/test_kanban_hello_deadline.py
- tests: local-tests/test_kanban_hello_deadline.py
- keywords: kanban, managed worker, hello, handshake, deadline
- decision: fork (reduced port of fork-mining finding 2856660725b6; no config key: the floor equals the old fixed value, and only a slower observed handshake extends the wait)

## Kanban per-run worker token
- purpose: With the opt-in key, each claim issues a secret per-run token. The board keeps only its SHA-256 in `task_runs.worker_token_hash` (new column; old boards get it by migration). The dispatcher passes the token to the worker as `HERMES_KANBAN_WORKER_TOKEN` (also stripped from daemon env). Every kanban worker tool call (`_worker_guard`) then checks the token against the run in `HERMES_KANBAN_RUN_ID`, and a missing or wrong token is refused. A run claimed with the key off has no hash and is unchecked. Reduced port: the `hermes kanban` CLI transitions, `authorize_worker_transition` and the manual-claim marker are not ported.
- finding: 7e7d73349597
- commits: this commit ("fork: kanban per-run worker token for transitions (finding 7e7d73349597)")
- files: M hermes_cli/kanban_db.py; M hermes_cli/kanban_db_connect.py; M hermes_cli/kanban_db_dispatch.py; M hermes_cli/gateway_runtime_start.py; M hermes_cli/config_defaults.py; M tools/kanban_tools.py; M local-tests/fork_surface.json; A local-tests/test_kanban_worker_token.py
- tests: local-tests/test_kanban_worker_token.py
- config: kanban.worker_token
- keywords: kanban, worker token, run ownership, task_runs, HERMES_KANBAN_WORKER_TOKEN
- decision: fork (reduced port of fork-mining finding 7e7d73349597; behind an opt-in key, default off)

## MCP strict base64 decode
- purpose: MCP image and audio payloads are decoded with `validate=True`, so malformed base64 is dropped and never cached as MEDIA. ASCII whitespace that line-folds a payload (space, tab, CR, LF, VT, FF) is removed first, so folded payloads keep their bytes.
- finding: 515cfe8c7e97
- commits: this commit ("fork: strict MCP base64 decode, keep folded payloads (finding 515cfe8c7e97)")
- files: M tools/mcp/schema.py; A local-tests/test_mcp_base64_strict_decode.py
- tests: local-tests/test_mcp_base64_strict_decode.py
- keywords: mcp, base64, image, audio, media cache
- decision: fork (port of fork-mining finding 515cfe8c7e97; no config key: only data that was not valid base64 is now refused; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## MCP interrupt drains the cancelled call
- purpose: When the user interrupts a running MCP call, `_run_on_mcp_loop` cancels the call and waits up to 5 s for the cancelled coroutine to finish its cleanup before it raises `InterruptedError`. A side-effecting request no longer keeps using the shared session while the next turn starts. After 5 s it logs a warning and raises anyway.
- finding: 5b463ffa9fdc
- commits: this commit ("fork: drain a cancelled MCP call before reporting the interrupt (finding 5b463ffa9fdc)")
- files: M tools/mcp/runtime.py; A local-tests/test_mcp_interrupt_drain.py
- tests: local-tests/test_mcp_interrupt_drain.py
- keywords: mcp, interrupt, cancel, run_on_mcp_loop, session
- decision: fork (port of fork-mining finding 5b463ffa9fdc; no config key: the wait is bounded at 5 s and only runs after an interrupt; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## MCP stdio child ownership by launch nonce
- purpose: Each stdio MCP launch puts a random nonce in the child env (`_STDIO_SPAWN_ID` = `HERMES_MCP_SPAWN_ID`, `tools/mcp/runtime.py`). `_stdio_spawn_pids` (called in `tools/mcp/connection.py`) adopts a new child PID only if its env holds this nonce, so a concurrent cron, terminal or other MCP child is never owned (and never killed at teardown). If `psutil` is missing or the child env cannot be read, the child is not owned (fails closed).
- finding: 13a2ee740bf0
- commits: this commit ("fork: per-launch nonce proves MCP stdio child ownership (finding 13a2ee740bf0)")
- files: M tools/mcp/runtime.py; M tools/mcp/connection.py; A local-tests/test_mcp_stdio_child_ownership.py
- tests: local-tests/test_mcp_stdio_child_ownership.py
- keywords: mcp, stdio, child pid, nonce, spawn id, psutil
- decision: upstream (merge v1.1.2: upstream 68739659a14 "claim only tagged stdio children" gives the same function with `_STDIO_SPAWN_ID` and `_stdio_spawn_pids` in `tools/mcp/runtime.py` and `tools/mcp/connection.py`; the fork `_filter_mcp_children` is gone; the fork test local-tests/test_mcp_stdio_child_ownership.py now tests the upstream code)

## Skill index text sanitizing
- purpose: `_label_visible_entries` cleans each skill name, description and category before it enters the `<available_skills>` block. It removes `<` and `>`, folds invisible characters and each character that ends a line (all that `str.splitlines` splits at) to spaces, keeps tabs and no-break spaces in descriptions as word spacing (names and categories fold all whitespace to 1 space), drops text that matches a context injection pattern, and clips to `skills.index_desc_limit` (`SKILL_PROMPT_DESC_LIMIT` by default) for descriptions and 80 characters for names. A skill text can no longer close the block or add instructions.
- finding: 07b398e07ac3
- commits: this commit ("fork: sanitize skill index names and descriptions (finding 07b398e07ac3)")
- files: M agent/prompt_builder.py; A local-tests/test_skill_index_sanitize.py
- tests: local-tests/test_skill_index_sanitize.py
- keywords: skills, index, prompt, sanitize, injection, available_skills
- decision: fork (port of fork-mining finding 07b398e07ac3; no config key: only unsafe text is changed)

## Stopped background job notice survives close and restart
- purpose: When a session-level close (`agent._close_reason`, set by `_teardown_session`) kills a `notify_on_complete` job, the completion notice is kept and says the job was STOPPED before it finished. A durable receipt keeps the notice across a backend restart: when the session notification poller starts, `replay_stopped_notices` queues each Hermes-stopped job whose notice is not yet in the transcript (read through the persistence reader). A promised job whose PID died while Hermes was down gets a `lost` receipt at checkpoint recovery. A delegated child's close still consumes the notice.
- finding: 671d9122cd41
- commits: this commit ("fork: keep and replay the notice of a job killed on agent close (finding 671d9122cd41)")
- files: M agent/client_lifecycle.py; M agent/completion_notices/rendering.py; M terminal_backends/process_registry_checkpoint.py; M terminal_backends/process_registry_results.py; A terminal_backends/process_registry_stopped.py; M tui_gateway/session_lifecycle.py; M tui_gateway/session_notifications.py; A local-tests/test_stopped_notice_replay.py
- tests: local-tests/test_stopped_notice_replay.py
- keywords: background process, notify_on_complete, agent close, restart, receipt, replay, stopped
- decision: fork (port of fork-mining finding 671d9122cd41, core only; no config key: only jobs Hermes itself stopped are reported, and the notice was lost before; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Secure input broker (local terminal, backend only)
- purpose: With `security.secure_input.enabled` the tool `request_secure_input` (toolset `secure_input`) asks the user for a secret through the existing server request `secret` (metadata `mode: session_ref`). The value goes only to an in-memory broker (`agent/secure_input_broker.py`); the model gets an opaque `secret_ref`. The terminal tool takes `stdin_secret_ref` and `env_secret_refs` (foreground, local backend only): the value is piped to stdin or set in that command's child env, and its name stays out of the shell snapshot. A ref is single use, bound to the session that asked, and ends with its TTL (default 600 s, max 3600 s); all refs of a call are checked before any is spent, and after approval and workdir checks. The exact value is redacted from model-facing text until the TTL ends (`agent.redact`). Reserved env names (`PATH`, `LD_*`, `HERMES_*`, ...) are refused. No desktop or TUI client change.
- finding: e4ec511633c4
- commits: this commit ("fork: secure input broker for the local terminal (finding e4ec511633c4)")
- files: A agent/secure_input_broker.py; A tools/secure_input_tool.py; A tools/terminal_secure_input.py; M agent/redact.py; M hermes_cli/config_defaults.py; M terminal_backends/environment.py; M terminal_backends/local.py; M tools/registry.py; M tools/terminal_tool.py; M tools/toolsets.py; M tui_gateway/agent_callbacks.py; M local-tests/fork_surface.json; A local-tests/test_secure_input_broker.py
- tests: local-tests/test_secure_input_broker.py
- keywords: secure input, secret, secret_ref, terminal, stdin, env, redaction, broker
- decision: fork (reduced port of fork-mining finding e4ec511633c4: backend only, local backend only; key `security.secure_input.enabled`, default off: with it off there is no tool, no schema field and no prompt text)

## Blank redaction flag keeps redaction on
- purpose: `agent.redact.redaction_flag_enabled` reads `HERMES_REDACT_SECRETS`. An unset or blank value (a bare `HERMES_REDACT_SECRETS=` line in a `.env` or compose file) keeps redaction on. Only an explicit non-truthy value turns it off. The import snapshot, the routed-profile policy, and the gateway and TUI startup status lines use the same rule.
- finding: bd9cd5882864
- commits: this commit ("fork: blank HERMES_REDACT_SECRETS keeps redaction on (finding bd9cd5882864)")
- files: M agent/redact.py; A agent/redact_flag.py; M gateway/run_startup.py; A gateway/run_startup_state.py; M hermes_cli/cli_tui_runtime_mixin.py; A local-tests/test_redact_blank_env.py
- tests: local-tests/test_redact_blank_env.py
- keywords: redact, HERMES_REDACT_SECRETS, blank, env, secure default
- decision: fork (port of fork-mining finding bd9cd5882864; no config key: it only closes a gap in the secure default)

## Drain marker honored at gateway startup
- purpose: `GatewayRunner._start_impl` reads the external drain marker before it marks the runner running. If the marker is already there, the runner enters the external drain at once. Startup restore then runs with new turns gated, and the first published runtime state is `draining`, not a serving state. Before, only the later drain watcher saw the marker.
- finding: 5f37a6147f1b
- commits: this commit ("fork: honor a drain marker present at gateway startup (finding 5f37a6147f1b)")
- files: M gateway/run_startup.py; A gateway/run_startup_state.py; A local-tests/test_startup_drain_marker.py
- tests: local-tests/test_startup_drain_marker.py
- keywords: gateway, drain, marker, startup, restore, draining
- decision: fork (port of fork-mining finding 5f37a6147f1b; no config key: a drain marker is an explicit operator request; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Settlement recovery retries storage reads
- purpose: After a failed settlement write, `settle_and_deliver` re-reads the admission row and its stored result. A transient storage error (`sqlite3.Error`, `OSError`, or a store failure) on those reads is now retried through `read_with_retry`, off the event loop. The loop stops after 30 tries or when the authority is stopping, and then raises as before. The committed reply is delivered and not lost.
- finding: 1282cca4ed93
- commits: this commit ("fork: retry storage reads in settlement recovery (finding 1282cca4ed93)")
- files: M gateway/session_settlement_recovery.py; A local-tests/test_settlement_recovery_read_retry.py
- tests: local-tests/test_settlement_recovery_read_retry.py
- keywords: settlement, recovery, read, retry, OperationalError, admission, reply
- decision: fork (port of fork-mining finding 1282cca4ed93; no config key: it only retries a read that failed before)

## TUI Stop retires the rows of discarded queued prompts
- purpose: `_interrupt_session_turn` (TUI Stop and the WS orphan reaper) collects the queued prompt envelopes it discards. After the interrupt and the approval deny, and outside `history_lock`, `_retire_discarded_queued_rows` deactivates the accept-time DB row of each envelope. It follows a compaction clone like the drain does. Before, the rows stayed active, and each in-place compaction cloned them after the newest turn, so a cancelled prompt reached the model.
- finding: 7e531e482230
- commits: this commit ("fork: TUI Stop retires the rows of discarded queued prompts (finding 7e531e482230)")
- files: M tui_gateway/session_lifecycle.py; M tui_gateway/session_auto_continue.py; A local-tests/test_stop_retires_queued_rows.py
- tests: local-tests/test_stop_retires_queued_rows.py
- keywords: tui, stop, interrupt, queued prompt, row, deactivate, compaction
- decision: fork (port of fork-mining finding 7e531e482230; no config key: a discarded prompt must not stay active; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## TUI model switch persists without a live agent
- purpose: A composer pick (`model --provider X`) skips the agent pre-build, so the durable commit was skipped. `_apply_model_switch` now calls `_commit_agentless_switch` when there is no agent. It writes the route into the session row through `_persist_agentless_session_route` (top level and `gateway_runtime`, no api key) and appends the model switch marker row. `--once`, an internal adopt (`pin_session_override=False`), and a draft without a session key persist nothing.
- finding: 61c893a1c02d
- commits: this commit ("fork: TUI persists a model switch when no live agent exists (finding 61c893a1c02d)")
- files: M tui_gateway/model_switch.py; M tui_gateway/agent_factory.py; A local-tests/test_agentless_model_switch_persist.py
- tests: local-tests/test_agentless_model_switch_persist.py
- keywords: tui, model switch, composer, provider, agentless, resume, marker
- decision: fork (port of fork-mining finding 61c893a1c02d; no config key: an explicit user pick must survive resume; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Durable /goal task snapshot and gateway stall check
- purpose: Each goal save also writes a small durable snapshot (`goal-task:<session>` in state_meta: objective, status, last verified progress time, last reason), through `hermes_cli.goals.update_goal_task_snapshot`. It survives a restart. With `gateway.goal_stall_timeout_minutes` above 0, the gateway continuation hook checks the snapshot before it judges a turn. If the goal had no verified progress for that many minutes, the hook pauses the goal, marks the snapshot `stalled`, and sends one notice. With the default 0 the check does nothing.
- finding: b6180d386f4b
- commits: this commit ("fork: durable goal task snapshot and gateway stall check (finding b6180d386f4b)")
- files: M hermes_cli/goals.py; M gateway/run_goals.py; M hermes_cli/config_defaults.py; M local-tests/fork_surface.json; A local-tests/test_goal_task_snapshot_stall.py
- tests: local-tests/test_goal_task_snapshot_stall.py
- keywords: goal, snapshot, stall, gateway, state_meta, timeout
- decision: fork (reduced port of fork-mining finding b6180d386f4b: snapshot and stall check only; key `gateway.goal_stall_timeout_minutes`; merge v1.0.3: upstream moved hermes_cli/goals.py to the hermes_cli/goals/ package and added needs_user blocker re-checks, which is a different function; fork code kept in hermes_cli/goals/manager.py, both config keys kept, the fork names are re-exported from hermes_cli/goals/__init__.py)

## Memory governance hooks and the memory-audit plugin
- purpose: Three hooks on the built-in memory tool: `transform_memory_context` (only while the session snapshot is built, so the prompt cache stays valid), `pre_memory_write` (may allow, block, skip or transform a write), and `post_memory_write` (observer, after the durable write). Once a governor is registered, abstention or a failing callback fails closed. With no governor registered, a write is unchanged. The bundled plugin `plugins/memory-audit/` is disabled by default. It registers only `post_memory_write` and appends one JSON line per write (action, target, sha256 of the content, timestamp, never the content) to `$HERMES_HOME/logs/memory-audit.jsonl`. It never blocks a write.
- finding: 7973f0c629bb
- commits: this commit ("fork: memory governance hooks and memory-audit plugin (finding 7973f0c629bb)")
- files: A tools/memory_governance.py; M tools/memory_tool.py; M tools/memory_tool_store.py; M hermes_cli/plugins.py; M hermes_cli/plugins_dispatch.py; A plugins/memory-audit/__init__.py; A plugins/memory-audit/plugin.yaml; A local-tests/test_memory_governance_hooks.py
- tests: local-tests/test_memory_governance_hooks.py
- keywords: memory, governance, hook, pre_memory_write, post_memory_write, transform_memory_context, audit, plugin
- decision: fork (port of fork-mining finding 7973f0c629bb; no config key: the plugin is opt-in through `plugins.enabled`; hooks `transform_memory_context`, `pre_memory_write`, `post_memory_write`; plugin `memory-audit` is in fork_surface.json; the surface file has no hook list; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Tiered hot/warm/cold memory index
- purpose: With `memory.tiered.enabled` (default false), `tools/memory_index.py` keeps a SQLite index of the MEMORY.md and USER.md entries with a tier per entry (hot, warm, cold). `MemoryStore.load_from_disk` orders the frozen session snapshot hot, then warm, then cold. It does this only at session start, so the prompt cache stays valid. Sensitive entries are never indexed. `hermes memory index|rebuild|dream [--apply]` shows the status, syncs the index, and proposes or stores tiers by entry age. The memory files are never rewritten. With the key off, no index file exists and the snapshot is the same as before.
- finding: d3214073705c
- commits: this commit ("fork: tiered hot/warm/cold memory index (finding d3214073705c)")
- files: A tools/memory_index.py; M tools/memory_tool_store.py; M hermes_cli/config_defaults.py; M hermes_cli/memory_setup.py; M hermes_cli/subcommands/memory.py; M hermes_cli/console_engine.py; M website/docs/user-guide/features/memory.md; M local-tests/fork_surface.json; A local-tests/test_memory_tiered_index.py
- tests: local-tests/test_memory_tiered_index.py
- config: memory.tiered.enabled
- keywords: memory, tiered, hot, warm, cold, sqlite, index, snapshot, dream
- decision: fork (reduced port of fork-mining finding d3214073705c: tier index and CLI only, no vector search, cross-profile access or RFC doc; key `memory.tiered.enabled`, default off; CLI `hermes memory index|rebuild|dream` has no list in fork_surface.json; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## MCP per-generation RPC admission and suspect recycle
- purpose: A reconnect, shutdown, recycle or dropped transport closes RPC admission (`_admission_open`) before the retiring session is unpublished, also with 0 active calls. An RPC that arrives in that window is refused with a retryable error and is not sent. `_track_inflight_rpc` binds each RPC to the session generation it was admitted to: if the generation moved on, a late cancel becomes the retryable teardown error and a payload the SDK returned after it suppressed the cancel is discarded. A tool call that times out marks the connection suspect (`mark_suspect`); the next call recycles the transport once (`ensure_healthy`) and waits up to 5 s for the new session. `_discover_tools` bounds the `tools/list` drain with the `mcp.tool_call` timeout so a hung drain cannot hold the RPC lock for good.
- finding: d2f7c23afbc0
- commits: this commit ("fork: MCP per-generation RPC admission and suspect recycle (finding d2f7c23afbc0)")
- files: M tools/mcp/connection.py; M tools/mcp/handlers.py; A local-tests/test_mcp_generation_fencing.py
- tests: local-tests/test_mcp_generation_fencing.py
- keywords: mcp, generation, admission, fencing, in-flight rpc, suspect, ensure_healthy, reconnect
- decision: fork (port of fork-mining finding d2f7c23afbc0; merge v1.0.3: upstream added SEP-2322 input-required rounds in tools/mcp/handlers.py and a ping fallback check in connection.py, different functions; both sides kept)

## Configurable desktop transcript timestamp format
- purpose: `display.desktop_timestamp_format` sets the format of the desktop transcript timeline stamps. The default `""` keeps the locale clock with milliseconds. Else the value is a strftime pattern in local time (`formatStrftime` in `apps/desktop/src/lib/strftime.ts`: `%Y %y %m %d %e %H %I %M %S %p %L %f %z %:z %Z %a %A %b %B %j %s %F %T %R %%`; an unknown token stays text) or a case-insensitive preset: `iso`/`iso8601`, `iso-ms`, `iso-utc`, `rfc3339`, `time`, `time-ms`. Examples: `"%H:%M:%S"`, `"%F %T.%L %:z"`, `"iso-utc"`. The hover title is not changed. Display-only, so the prompt cache stays valid.
- commits: this commit ("desktop: configurable transcript timestamp format")
- files: A apps/desktop/src/lib/strftime.ts; A apps/desktop/src/lib/strftime.test.ts; A apps/desktop/src/store/timestamp-format.ts; M apps/desktop/src/components/assistant-ui/thread/timestamp.ts; M apps/desktop/src/components/assistant-ui/thread/timestamp.test.ts; M apps/desktop/src/app/session/hooks/use-hermes-config.ts; M hermes_cli/config_defaults.py; M local-tests/fork_surface.json
- tests: apps/desktop/src/lib/strftime.test.ts apps/desktop/src/components/assistant-ui/thread/timestamp.test.ts
- config: display.desktop_timestamp_format
- keywords: desktop, timestamp, strftime, transcript, timeline, format
- decision: fork (no upstream equivalent known; key `display.desktop_timestamp_format`, default "" = unchanged output; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Desktop tool call rows without timestamps
- purpose: `display.desktop_tool_timestamps` controls the start/end stamps on desktop tool call rows. The default `true` keeps the upstream output. `false` (also `"false"` or `0`) hides the stamps on tool rows only (`ToolTimelineTimestamp` in `apps/desktop/src/components/assistant-ui/thread/timeline-timestamp.tsx`, used in `tool/fallback.tsx` and the tool parts of `thread/message-parts.tsx`); message stamps stay. `display.timestamps` still gates all stamps. Display-only, so the prompt cache stays valid.
- commits: this commit ("fork(desktop): display.desktop_tool_timestamps hides tool row stamps")
- files: A apps/desktop/src/store/tool-timestamps.ts; A apps/desktop/src/components/assistant-ui/thread/tool-timeline-timestamp.test.tsx; M apps/desktop/src/components/assistant-ui/thread/timeline-timestamp.tsx; M apps/desktop/src/components/assistant-ui/thread/message-parts.tsx; M apps/desktop/src/components/assistant-ui/tool/fallback.tsx; M apps/desktop/src/app/session/hooks/use-hermes-config.ts; M hermes_cli/config_defaults.py; M local-tests/fork_surface.json; M FORK_FEATURES.md
- tests: apps/desktop/src/components/assistant-ui/thread/tool-timeline-timestamp.test.tsx
- config: display.desktop_tool_timestamps
- keywords: desktop, timestamp, tool call, tool row, transcript, timeline
- decision: fork (owner request 2026-12-12; no upstream equivalent known; key `display.desktop_tool_timestamps`, default true = unchanged output; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Desktop interim text rows and thinking without timestamps
- purpose: `display.desktop_interim_timestamps` controls the stamps on desktop interim text rows (`TimelineMarkdownText`) and on the thinking disclosure (`ThinkingDisclosure`) in `apps/desktop/src/components/assistant-ui/thread/message-parts.tsx`. The default `true` keeps the upstream output. `false` (also `"false"` or `0`) hides the stamps there only (`InterimTimelineTimestamp` in `thread/timeline-timestamp.tsx`); each assistant message keeps its "start -> end" stamp, because `MessageTimelineTimestamp` then does not suppress itself for a 1-part message. `display.timestamps` still gates all stamps. Display-only, so the prompt cache stays valid.
- commits: this commit ("fork(desktop): display.desktop_interim_timestamps hides interim and thinking stamps")
- files: A apps/desktop/src/store/interim-timestamps.ts; A apps/desktop/src/components/assistant-ui/thread/interim-timeline-timestamp.test.tsx; M apps/desktop/src/components/assistant-ui/thread/timeline-timestamp.tsx; M apps/desktop/src/components/assistant-ui/thread/message-parts.tsx; M apps/desktop/src/app/session/hooks/use-hermes-config.ts; M hermes_cli/config_defaults.py; M local-tests/fork_surface.json; M FORK_FEATURES.md
- tests: apps/desktop/src/components/assistant-ui/thread/interim-timeline-timestamp.test.tsx
- config: display.desktop_interim_timestamps
- keywords: desktop, timestamp, interim, thinking, reasoning, transcript, timeline
- decision: fork (owner choice 2026-12-14; no upstream equivalent known; key `display.desktop_interim_timestamps`, default true = unchanged output)

## Desktop plugin routes wait for the first plugin scan
- purpose: Until the first disk plugin scan ends (`$diskPluginsScanPending`), `routeSessionId` does not read an unknown one-segment path (for example `/first-mate`) as a session, so the desktop starts no session load and sends no `GET /api/sessions/<path>`. A known session stays routable. When the scan ends, a contributed route shows the plugin page (`appViewForPath` = `extension`); any other path keeps the old session behavior. The chat view and the wiring read the route through `useRoutedSessionId` (`apps/desktop/src/app/use-routed-session-id.ts`) and re-render when the scan ends; the cold-start restore waits for every pending route that reads as chat. The atom is in the leaf module `contrib/disk-plugins-scan.ts` (re-exported by `runtime-loader`) to keep `routes.ts` free of an import cycle.
- commits: this commit ("fork(desktop): plugin routes wait for the plugin scan (D2)")
- files: A apps/desktop/src/contrib/disk-plugins-scan.ts; A apps/desktop/src/app/use-routed-session-id.ts; M apps/desktop/src/contrib/runtime-loader.ts; M apps/desktop/src/app/routes.ts; M apps/desktop/src/app/routes.test.ts; M apps/desktop/src/app/chat/index.tsx; M apps/desktop/src/app/contrib/wiring.tsx; M apps/desktop/src/app/contrib/hooks/use-desktop-integrations.ts; M FORK_FEATURES.md
- tests: apps/desktop/src/app/routes.test.ts
- keywords: desktop, plugin route, routeSessionId, disk plugin scan, first-mate, session 404
- decision: fork (owner decision D2 = A, 2026-12-11; no fixed list of plugin names; merge v1.0.3: upstream moved the cold-start restore from use-desktop-integrations.ts to use-remembered-navigation.ts and has no equivalent wait, so the one fork line (wait for every pending route that reads as chat) moved into use-remembered-navigation.ts)

## Desktop plugin decisions follow the person
- purpose: The plugin on/off decisions (`hermes.desktop.pluginDecisions.v2`, `apps/desktop/src/contrib/plugins-store.ts`) are in `SHARED_KEYS` of `apps/desktop/src/lib/ui-preferences/keys.ts`, so they go to the shared preference store of the machine (in plan M-A each person has an own Hermes instance, thus the store of the person) and not only to the browser `localStorage`. Plugin preview-script grants and embed permissions stay local to the browser.
- commits: this commit ("fork(desktop): plugin decisions follow the person (F1)")
- files: M apps/desktop/src/lib/ui-preferences/keys.ts; M apps/desktop/src/lib/ui-preferences/sync.test.ts; M FORK_FEATURES.md
- tests: apps/desktop/src/lib/ui-preferences/sync.test.ts
- keywords: desktop, plugin decisions, shared preferences, SHARED_KEYS, ui-preferences
- decision: fork (owner decision F1 = A, 2026-12-11; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Desktop external runs in the Subagents frame
- purpose: The plugin SDK host object (`apps/desktop/src/sdk/index.ts`, code in `sdk/subagents.ts`) has `host.subagents.upsertExternal(storedSessionId, payload)` and `host.subagents.removeExternal(storedSessionId, id)`. They map the stored session id to the runtime id of each open tile and call `upsertSubagent` (or remove the entry) in `$subagentsBySession`, so a plugin can show an external run in the Subagents frame above the composer. `payload`: `id` (prefix `ext:` is added when missing), `goal`, `status` (`running`, `completed`, `failed`), `startedAt`, `updatedAt`, optional `summary` and `model`. A stored session with no open tile is a no-op. The handling of the normal `subagent.*` events is not changed. The functions are recorded in `local-tests/fork_surface.json` key `desktop_sdk_host` (not read by `scripts/fork_surface.py --compare`).
- commits: this commit ("fork(desktop): external runs in the subagents frame (1b.4)")
- files: M apps/desktop/src/sdk/index.ts; A apps/desktop/src/sdk/subagents.ts; A apps/desktop/src/sdk/subagents-external.test.ts; M local-tests/fork_surface.json; M FORK_FEATURES.md
- tests: apps/desktop/src/sdk/subagents-external.test.ts
- keywords: desktop, plugin sdk, subagents, external run, upsertExternal, removeExternal, crew
- decision: fork (plan 1b.4; the Crew plugin uses it in a later job; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Desktop kept chat routes follow late plugin routes
- purpose: `KeptChatRoutes` (`apps/desktop/src/app/contrib/route-cover.tsx`) subscribes to the `routes` area with `useContributions(ROUTES_AREA)` and gives that snapshot to `appViewForPath(pathname, routeContributions)`. Before, it did not subscribe: on a reload of a plugin page path (for example `/#/first-mate`) the path read as `chat` until the disk plugin scan registered the route, and no re-render came after the registration, so the page layer never mounted. `appViewForPath` and `isContributedPath` (`apps/desktop/src/app/routes.ts`) take an optional route snapshot; without it they read the registry as before.
- commits: this commit ("fork(desktop): kept chat routes follow late plugin routes (g5)")
- files: M apps/desktop/src/app/contrib/route-cover.tsx; M apps/desktop/src/app/contrib/route-cover.test.tsx; M apps/desktop/src/app/routes.ts; M FORK_FEATURES.md
- tests: apps/desktop/src/app/contrib/route-cover.test.tsx
- keywords: desktop, plugin route, KeptChatRoutes, appViewForPath, late registration, first-mate, reload
- decision: fork (fix of the live fault F1 of g5, job 20261212-001248-g5-fix2; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Desktop upsertExternal reports delivered tiles
- purpose: `host.subagents.upsertExternal(storedSessionId, payload)` (`apps/desktop/src/sdk/subagents.ts`) returns the count of open tiles of that stored session that got the run. 0 means that no tile was open and nothing was shown, so a plugin (the Crew plugin) must keep the run and send it again on a later poll instead of marking it as sent. The behavior of the call does not change; only the return value is new. The SDK name list in `local-tests/fork_surface.json` does not change.
- main thread: the main chat thread is not a tile, so the call also delivers to `$activeSessionId` when `$selectedStoredSessionId` is that stored session; a runtime id is counted once (fix F2b of g5, job 20261212-024724-g5-fix3, commit "fork(desktop): upsertExternal also reaches the main chat thread (g5)").
- commits: this commit ("fork(desktop): upsertExternal reports delivered tiles (g5)")
- files: M apps/desktop/src/sdk/subagents.ts; M apps/desktop/src/sdk/subagents-external.test.ts; M FORK_FEATURES.md
- tests: apps/desktop/src/sdk/subagents-external.test.ts
- keywords: desktop, plugin sdk, subagents, external run, upsertExternal, delivered, crew
- decision: fork (fix of the live fault F2 of g5, job 20261212-001248-g5-fix2; the Crew plugin must use the return value; merge v1.0.3: keyword match only, upstream changed no fork-added file and has no equivalent function; fork kept)

## Auxiliary main-model alias
- purpose: `model.aux_aliases` (mapping `{<main model name>: <wire model alias>}`, missing = `{}`) maps a virtual main model (for example the Bifrost router name `auto`) to a wire model alias. When `agent/auxiliary_client.py` takes the MAIN model (the runtime model or `_read_main_model`) as the model of an auxiliary request, `_aux_alias_for_main_model` puts the mapped value in its place. Exact, case-sensitive match after `strip()`; an entry whose value is not a non-empty string is ignored; a table that is not a mapping counts as `{}`; the helper never raises. Provider, base_url, api_key and api_mode do not change. An explicit `model` argument and `auxiliary.<task>.model` are not aliased. Each applied alias logs `Auxiliary main-model alias: <from> -> <to>` at INFO. Sites: `_main_route_target` (before the fast-model step), `_read_main_model_for_aux`, the custom-endpoint branch, the named custom-provider branch, the external-process branch, the vision auto-route, the last-resort main-model fallback `_try_main_agent_model_fallback` (7 sites). Example: `aux_aliases: {auto: tier-medium, auto-frei: frei}`.
- finding: none
- commits: this commit ("fork: model.aux_aliases maps a virtual main model to a wire alias for auxiliary calls")
- files: M agent/auxiliary_client.py; A local-tests/test_aux_main_model_alias.py; M FORK_FEATURES.md
- tests: local-tests/test_aux_main_model_alias.py
- keywords: auxiliary, aux_aliases, main model, alias, virtual model, bifrost, side question, compression
- decision: fork (no DEFAULT_CONFIG entry: `model` defaults to a string there, so the key is read from config.yaml only); no config_keys entry in local-tests/fork_surface.json: DEFAULT_CONFIG["model"] is a string, so fork_surface.py cannot list model.aux_aliases; the helper treats a missing key as {}


## Desktop goal list marks waiting goals
- purpose: in the desktop goal list (`GoalCriteriaGroups` in `apps/desktop/src/app/chat/composer/status-stack/session-control-goal-groups.tsx`), a criterion with status `waiting` gets the Codicon `watch` (muted, 0.7rem, `aria-hidden`) in place of the pending glyph, and a label after its text (`statusStack.control.criteriaWaiting`: en `waiting`, de `wartet`, other locales the en value; `data-slot="goal-waiting"`). It stays in group "Offen"/"Open"; `open` rows, the group order and the group counts do not change. Display-only.
- commits: this commit ("fork(desktop): goal list marks waiting goals (g40-A)")
- files: M apps/desktop/src/app/chat/composer/status-stack/session-control-goal-groups.tsx; M apps/desktop/src/app/chat/composer/status-stack/session-control-goal-groups.test.tsx; M apps/desktop/src/i18n/types.ts; M apps/desktop/src/i18n/en.ts; M apps/desktop/src/i18n/de.ts; M apps/desktop/src/i18n/ar_chat.ts; M apps/desktop/src/i18n/es.ts; M apps/desktop/src/i18n/fr.ts; M apps/desktop/src/i18n/ja.ts; M apps/desktop/src/i18n/ru.ts; M apps/desktop/src/i18n/zh.ts; M apps/desktop/src/i18n/zh-hant_chat.ts; M FORK_FEATURES.md
- tests: apps/desktop/src/app/chat/composer/status-stack/session-control-goal-groups.test.tsx
- keywords: desktop, goal, goal list, criteria, subgoal, waiting, wartet, watch, status stack
- decision: fork (owner E10 = A, job 20261220-153839-g40-wait-it107)


## Plugin settings form reads nested dotted values
- purpose: `plugin_settings_fields()` in `hermes_cli/plugins_settings/fields.py` reads the current value of a dotted schema key (for example `retry.policy`) through `_nested_plugin_value` with the segments of `_plugin_relative_segments`, as `ctx.get_config` and the save path do. Before, it read the whole dotted key from the flat `settings` mapping, so the form showed the default after a save. A stored `None` or `""` stays; a missing or flat dotted key gives the default. Carry of upstream PR #129864 (issue #129861).
- commits: this commit ("fork(plugins): settings form reads nested dotted values (upstream #129864)")
- files: M hermes_cli/plugins_settings/fields.py; M tests/tui_gateway/test_plugins_manage_settings.py; A local-tests/test_plugin_settings_nested.py; M FORK_FEATURES.md
- tests: tests/tui_gateway/test_plugins_manage_settings.py; local-tests/test_plugin_settings_nested.py
- keywords: plugin, plugins.manage, settings, settings form, config_schema, dotted key, nested, retry.policy, get_config
- decision: fork, carry until upstream #129864 merges (owner A 2026-12-21)


## Desktop hides chat bar during initial plugin scan
- purpose: Until the first disk plugin scan ends (`$diskPluginsScanPending`), the primary chat view does not know if an unknown one-segment route (for example `/first-mate`) is a plugin page or a session. While `isRoutePendingPluginScan` (`apps/desktop/src/app/routes.ts`) is true, the view hides the chat bar and the new-chat intro and shows the session loader. The state ends when the scan ends, when a plugin registers the route, or when the session list has the id. `useRoutePendingPluginScan` subscribes to these three sources. A tile is not affected. `routeSessionId` uses the same function, and its result does not change.
- commits: this commit ("fork(desktop): hold chat bar during pending plugin scan")
- files: M apps/desktop/src/app/routes.ts; M apps/desktop/src/app/routes.test.ts; M apps/desktop/src/app/use-routed-session-id.ts; M apps/desktop/src/app/use-routed-session-id.test.tsx; M apps/desktop/src/app/chat/chat-surface-state.ts; M apps/desktop/src/app/chat/chat-surface-state.test.tsx; M apps/desktop/src/app/chat/index.tsx; M FORK_FEATURES.md
- tests: apps/desktop/src/app/routes.test.ts; apps/desktop/src/app/use-routed-session-id.test.tsx; apps/desktop/src/app/chat/chat-surface-state.test.tsx
- keywords: desktop, plugin route, chat bar, composer, session loader, disk plugin scan, isRoutePendingPluginScan, first-mate
- decision: fork (owner A 2026-12-22)

## Clarify skip sends an explicit cancel marker
- purpose: A clarify batch that the gateway sent again to a viewer (replay) ends only on answers or on `{"cancelled": true}`. An empty or error frame leaves it open for the next viewer (`resolve` in `gateway/session_server_requests.py`). Thus a skip in the desktop app (`skipClarify`) and in the TUI must send `{ cancelled: true }`, not `{}`.
- commits: 84c3af366d2
- files: A local-tests/test_clarify_cancel_guard.py; M gateway/session_server_requests.py; M apps/desktop/src/store/clarify.ts; M apps/desktop/src/store/clarify.test.ts; M ui-tui/src/app/useMainApp.ts; M apps/desktop/src/app/chat/composer/hooks/use-composer-submit.test.tsx; M apps/desktop/src/components/assistant-ui/clarify/clarify-tool.test.tsx
- tests: local-tests/test_clarify_cancel_guard.py; apps/desktop/src/app/chat/composer/hooks/use-composer-submit.test.tsx; apps/desktop/src/components/assistant-ui/clarify/clarify-tool.test.tsx
- keywords: clarify, skip, cancelled, replay, server request
- decision: fork (merge v1.0.8: the 2 desktop tests of upstream expect `{ cancelled: true }` in place of `{}`)

## Clarify question parked when no viewer can answer
- purpose: A clarify question of a producer turn that no viewer can answer is parked in the `parked_clarify` table of `state.db`, not declined. The tool answers `parked` at once and the turn continues. The next viewer gets the question again on `session.resume` (`rehydrate_parked`), and the answer or the skip starts a `clarify-answer` turn in the same session, 1 time for each request id. An open row expires after `agent.clarify_park_ttl` seconds.
- commits: ccc072bb26b, e5ce3dc75ce, cb65027269e
- files: M apps/shared/src/gateway-contract.generated.ts; M apps/shared/src/gateway-contract.openrpc.json; M gateway/run_turn_runner.py; M gateway/session_authority.py; A gateway/session_clarify_park.py; M gateway/session_controls.py; M gateway/session_local.py; M gateway/session_server_requests.py; M hermes_cli/config_defaults.py; A local-tests/test_clarify_park.py; A persistence/conversation/parked_clarify.py; M persistence/core/backend.py; M persistence/sqlite/_backend.py; M persistence/sqlite/_schema_ddl.py; A persistence/sqlite/conversation/parked_clarify.py; A tests/contracts/_reference/conversation/parked_clarify.py; M tools/clarify_tool.py; M tui_gateway/contracts/server_requests.py; M tests/gateway/test_session_resume_compression_tip.py
- tests: local-tests/test_clarify_park.py; tests/gateway/test_session_resume_compression_tip.py
- config: agent.clarify_park_ttl
- keywords: clarify, park, parked, parked_clarify, rehydrate, producer turn, open_requests
- decision: fork (no upstream equivalent known; merge v1.0.8: the fake storage of the upstream test `test_session_resume_compression_tip.py` has the `parked_clarify` repository, because each resume reads it)
