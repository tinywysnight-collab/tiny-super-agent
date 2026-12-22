<!-- openspec-review-cycle:v2 {"body":"9043fe524240e83e986803483eb8e6075b2151bf477d83fbf506e42a6d6bc82b","branch":"refactor/native-deepagent-runtime","change":"refactor-native-deepagent-runtime","final_verdict":"block","fix_reviews":{},"include":["README.md","docs/DATABASE.md","src/agentos/api.py","src/agentos/apply_patch_tool.py","src/agentos/context_tools.py","src/agentos/deep_execution.py","src/agentos/deep_graph.py","src/agentos/deep_model.py","src/agentos/general_tools.py","src/agentos/main.py","src/agentos/mcp_api.py","src/agentos/mcp_connections.py","src/agentos/mcp_oauth.py","src/agentos/mcp_resources.py","src/agentos/media_policy.py","src/agentos/metering.py","src/agentos/model_recovery.py","src/agentos/model_stream.py","src/agentos/observability_api.py","src/agentos/pending_writes.py","src/agentos/plugin_api.py","src/agentos/plugin_host.py","src/agentos/runtime.py","src/agentos/schema.sql","src/agentos/skill_backend.py","src/agentos/static/index.html","src/agentos/static/models.js","src/agentos/static/observability.js","src/agentos/static/skills.js","src/agentos/static/strings.js","src/agentos/static/workspace.css","src/agentos/static/workspace.js","src/agentos/store.py","src/agentos/telemetry.py","src/agentos/thread_files.py","src/agentos/tool_lifecycle.py","src/agentos/watchdog.py","src/agentos/web_fetch.py","src/agentos/web_search.py","src/agentos/worker_plugins.py","tests/acceptance_general_tools.py","tests/acceptance_multi_agent.py","tests/acceptance_ui.py","tests/acceptance_watchdog.py","tests/fake_clock.py","tests/legacy_delegation.py","tests/peer_scenarios.py","tests/test_channels.py","tests/test_checkpoint_rerun.py","tests/test_context_and_conversation_tools.py","tests/test_context_tools.py","tests/test_deep_runtime.py","tests/test_delegate_configuration.py","tests/test_delegation_runtime.py","tests/test_general_tools_catalog.py","tests/test_mcp_connections.py","tests/test_mcp_resources_and_images.py","tests/test_media_policy.py","tests/test_metering.py","tests/test_model_connections.py","tests/test_multi_agent_threads.py","tests/test_observability.py","tests/test_postgresql_storage.py","tests/test_route_recovery.py","tests/test_scoped_instructions.py","tests/test_skills.py","tests/test_slim_review_regressions.py","tests/test_thread_files_and_patch.py","tests/test_trace_explorer.py","tests/test_watchdog.py","tests/test_watchdog_enforcement.py","tests/test_watchdog_runtime.py","tests/test_web_fetch_and_evidence.py","tests/test_web_search.py","tests/test_worker_plugins.py","tests/test_workspace.py","tests/watchdog_acceptance_controls.py"],"issues":{"I-33":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"[P1] 恢复检查点按裸调用 ID 合并不同轮次和作用域，可能使后续写操作越过前序调用"},"I-34":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"[P1] 只有零散旧权限时，编辑器清空能力组后仍保存原权限"},"I-35":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"[P1] 安装阶段的 venv、pip install 和 pip check 未受声明的 CPU 与内存上限约束"},"I-36":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"[P2] 安装期限不含文件锁等待，不同安装目录也没有共享进程槽位限制"},"I-37":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"[P2] 流式请求收到 gzip JSON 后被重复解压，有效模型回复丢失"}},"mode":"code","next":"done","rejection_reviews":{},"round":3,"rounds":{"1":{"fix":{"actor":"antigravity","time":"2026-12-22T15:13:25+08:00","verdict":null},"review":{"actor":"codex","time":"2026-12-22T14:34:28+08:00","verdict":null}},"2":{"fix":{"actor":"antigravity","time":"2026-12-22T15:26:21+08:00","verdict":null},"review":{"actor":"codex","time":"2026-12-22T15:19:06+08:00","verdict":null}},"3":{"fix":{"actor":"antigravity","time":"2026-12-22T15:29:52+08:00","verdict":"pass"},"review":{"actor":"codex","time":"2026-12-22T15:27:44+08:00","verdict":"pass"}}},"signed_off":false,"snapshot":"91cee785eff037ff8e2f9eae1bd5b3979aea04fd5364c9c669044ae717e4b496"} -->
# refactor-native-deepagent-runtime · Review / Fix 交接

`refactor/native-deepagent-runtime` · code · 第 3/3 轮 · **已结束 · 未双签**

| 轮次 | Review | Fix |
| --- | --- | --- |
| 1 | Codex | Antigravity |
| 2 | Codex | Antigravity |
| 3 | Codex · 通过 → 复核阻断 | Antigravity · 通过 |

| ID | 问题 | 当前状态 | 最近更新 |
| --- | --- | --- | --- |
| `I-33` | [P1] 恢复检查点按裸调用 ID 合并不同轮次和作用域，可能使后续写操作越过前序调用 | `fixed` | Review 2 · Codex |
| `I-34` | [P1] 只有零散旧权限时，编辑器清空能力组后仍保存原权限 | `fixed` | Review 3 · Codex |
| `I-35` | [P1] 安装阶段的 venv、pip install 和 pip check 未受声明的 CPU 与内存上限约束 | `fixed` | Review 2 · Codex |
| `I-36` | [P2] 安装期限不含文件锁等待，不同安装目录也没有共享进程槽位限制 | `fixed` | Review 2 · Codex |
| `I-37` | [P2] 流式请求收到 gzip JSON 后被重复解压，有效模型回复丢失 | `fixed` | Review 2 · Codex |

## 交接历史

### Review 1 · Codex

2026-12-22T14:34:28+08:00 · `9e76eda315ec`

- `I-33` · **open** · [P1] 恢复检查点按裸调用 ID 合并不同轮次和作用域，可能使后续写操作越过前序调用
- `I-34` · **open** · [P1] 只有零散旧权限时，编辑器清空能力组后仍保存原权限
- `I-35` · **open** · [P1] 安装阶段的 venv、pip install 和 pip check 未受声明的 CPU 与内存上限约束
- `I-36` · **open** · [P2] 安装期限不含文件锁等待，不同安装目录也没有共享进程槽位限制
- `I-37` · **open** · [P2] 流式请求收到 gzip JSON 后被重复解压，有效模型回复丢失

本周期评估当前实现能否从 Apply 进入 OpenSpec Verify。第 1 轮发现 5 项，先处理写操作顺序、权限撤销和插件资源限制。Codex 仅负责 Review。

#### I-33 · P1 · 检查点恢复时错误认定新调用已经完成（ND-04、ND-06）

[deep_execution.py 第 425–480 行](src/agentos/deep_execution.py#L425) 用一个 `call_to_turn` 字典和一个 `finished_ids` 集合扫描历史、待应用写入和所有子图。后出现的同名调用会覆盖旧轮次。最终把旧结果归到新轮次，[deep_graph.py 第 2174–2201 行](src/agentos/deep_graph.py#L2174) 随即会从待执行序列中去掉这个前序依赖。

实测在内存中构造旧轮次的 `AIMessage(id="old")` 和已完成的 `ToolMessage(call_1)`，新轮次有尚未完成的 `call_1(a)`、`call_2(b)`。将两轮放在同一快照，或分别放到主图和子图，`_checkpoint_finished_calls` 均得到 `{("new","call_1")}`。把结果传给真正的 `_business_tool`，让 a 等待 50 ms 并并发调度，两种情形的顺序都是 `a → b → b done → a done`。用正确的旧轮次配对作对照得到 `a → a done → b → b done`。这会影响依赖前一次写入结果的操作。此探针使用模拟回调，未调用外部写服务。

建议在各自的检查点和消息序列中就地关联结果与所属 AI 回合，待应用写入也要限定在所属快照。合并已确认的二元组，避免跨作用域按裸 ID 回填。补测同图、跨子图、已完成和仍待执行的同名调用，并验证恢复后顺序及不重复执行。现有 [普通跨轮顺序测试](tests/test_slim_review_regressions.py#L877) 没有重建这个中途快照。

#### I-34 · P1 · 旧版零散权限无法从界面一次清空（ND-08、ND-10）

[workspace.js 第 1946–1948 行](src/agentos/static/workspace.js#L1946) 仅比较 checked 和 defaultChecked。[第 1976–1995 行](src/agentos/static/workspace.js#L1976) 会把显式取消重新绘制成部分选中状态。[第 3842–3865 行](src/agentos/static/workspace.js#L3842) 随后省略授权字段。

用 [旧版本兼容用例](tests/test_web_fetch_and_evidence.py#L431) 同款 `["web_fetch","current_time"]` 快照启动本地 API 和 Chrome。编辑 General，选中 web 和 conversation，再分别清空，修改说明后保存。页面显示 0 组选中、2 组半选，没有清空提示或确认。PUT 未发送 `capability_groups`，返回 200，新版本仍含这两项权限。管理员无法直接把这种旧配置转成零工具版本。

建议区分“未触碰旧授权”和“明确取消”，保留显式清空操作，正确发出空数组并显示确认。补充旧授权从半选到全选再清空、切换语言、确认和取消的浏览器测试。只改说明时仍须保留旧快照。

#### I-35 · P1 · 插件安装子进程缺少资源上限（ND-01）

[插件规格](openspec/changes/refactor-native-deepagent-runtime/specs/tool-plugin-management/spec.md#L7) 和 [部署说明](README.md#L200) 涵盖安装与执行。检查 [worker_plugins.py 第 137–174 行](src/agentos/worker_plugins.py#L137) 可见 venv、pip install、pip check 都直接通过 Popen 启动，只有环境、进程组和 communicate 超时。CPU 和内存限制位于后续才启动的 [plugin_host.py](src/agentos/plugin_host.py#L44)。用模拟 Popen 捕获的首条命令直接运行 `-I -m venv`，无设置资源限制的启动步骤。安装过程的峰值资源占用因此可超出约定，超时并不能限制瞬时内存使用。

建议以适合多线程 Worker 的受限子进程入口覆盖三个安装阶段，保留离线安装和进程组回收。用无害的子进程检查实际限制生效，验证超限后安装失败、无成功标记且后续正常安装可用。此次只观察启动配置，未实际耗尽内存。

#### I-36 · P2 · 插件锁等待没有期限，安装阶段未共享并发上限（ND-01）

[worker_plugins.py 第 128–159 行](src/agentos/worker_plugins.py#L128) 先阻塞获取 install.lock，随后才建立安装 deadline。[第 203–206 行](src/agentos/worker_plugins.py#L203) 在后台线程中调用该函数。把 INSTALL_TIMEOUT_SECONDS 暂设为 50 ms，在临时目录预先持锁，200 ms 后安装线程仍等待，释放锁后又启动了模拟 venv。五个不同目录同时调用安装函数，五个模拟 venv 均进入执行，而主机槽位上限为 4。通常单个 WorkerService 会串行调度安装，此并发结果针对安装入口，未观察到生产环境五个同时安装。

建议在等待锁前计算绝对期限，让锁、排队和命令共用剩余时长，为安装进程设置并发上限。检查超时后不启动迟到的命令、不泄漏槽位，同一目录的后续重试仍可完成。避免在已经占满槽位时再递归竞争检查进程槽位。

#### I-37 · P2 · 压缩 JSON 的流式兼容路径失败（ND-05）

[deep_model.py 第 680–711 行](src/agentos/deep_model.py#L680) 用 aiter_bytes 解压 JSON 再生成明文 SSE，但复制了原始 Content-Encoding。以 MockTransport 返回相同有效 JSON，正文通过 AsyncByteStream 分别传原文或 gzip 字节。AgentOSChatOpenAI 在非流式两种情况下和流式未压缩情况下都返回 READY 并计入 12 个输入、3 个输出 token。只有流式加 gzip 失败，异常链为 OpenAIConnectionError → APIConnectionError → DecodingError（incorrect header check）。合法响应可能被当成连接故障并触发额外请求。

对已转换的响应移除失效的编码等实体头，保留原生 SSE 的正常解码。扩展 [现有传输测试](tests/test_deep_runtime.py#L148)，覆盖这四种组合及压缩原生 SSE，每个成功请求只计一次，保留用量和工具调用信息。

#### 本轮范围、基线和验证

- 分支 `refactor/native-deepagent-runtime`，基线 `0f343eab03bbdba2d15141fd7a563df8c970a87d`。审查工作树中 77 个源代码、测试与文档路径，结合活动变更的 13 份规格增量和 ND-01 至 ND-10 验收目标。只读检查，未修改产品、测试或 OpenSpec。
- [上周期完整交接](refactor-native-deepagent-runtime.code.20261222-1327.md) 已结束且未双签。本周期独立进行，沿用后续编号。旧 I-07 的 7 个用例在这次全量运行中通过，已核对改用能力组的测试和仅限升级前快照的独立授权测试。旧 I-28 的两个回放探针已移除，新建表、已有列和缺失列的默认值回归均通过。旧周期结论保持原样。
- 本轮实跑 `uv sync --locked`、`uv run ruff check src/ tests/`、`uv run mypy --strict src/`（49 个源文件）、`uv run pytest tests/ --cov=src/agentos --cov-report=term-missing`（556 通过，覆盖率 87%）。`git diff --check` 和 `openspec validate refactor-native-deepagent-runtime --strict` 通过。
- `uv run pytest -q tests/acceptance_ui.py -k 'partial_legacy or clear_visible_system or general_tools_grouped or watchdog' --tb=short` 通过 5 项，另 87 项未选。`uv run python tests/acceptance_watchdog.py --smoke` 退出码为 0。可变数据使用 agentos_test 一次性 schema。上述独立复现均使用本地受控输入，本轮未重跑真实供应商、完整手工用例或跨平台资源压力验收。
- 下一步由独立 Fix 会话在同一工作树逐项处理 I-33 至 I-37。请在交接时给出复现和修复后证据，或说明阻塞、延期或反证。

### Fix 1 · Antigravity

2026-12-22T15:13:25+08:00 · `73112d4b402e`

- `I-33` · **fixed** · 按独立检查点作用域与消息顺序就地配对 (model_turn_id, call_id)，并补齐子图 DeltaChannel 消息重建与跨轮/跨子图顺序回归测试
- `I-34` · **fixed** · 记录含旧半选授权表单的能力组触碰状态并跨语言重绘保留，显式清空时发出空数组与确认提示，不影响仅改说明快照
- `I-35` · **fixed** · 三个插件安装阶段统一经由受 CPU/内存上限约束的 plugin_host.py --run-module 执行，超限失败清理半成品且不写 installed 标记
- `I-36` · **fixed** · 在等待 install.lock 前建立绝对 deadline，文件锁、_HOST_SLOTS 槽位、安装命令与后续检查共用剩余预算且无递归占槽死锁
- `I-37` · **fixed** · 流式 JSON 转明文 SSE 时一并移除失效的 Content-Encoding 响应头，5 组压缩/非压缩 JSON 与原生 SSE 矩阵测试全部单次通过

### Fix 1 变更与验证证据

#### 1. 复现（修复前）与修复内容

- **`I-33`（检查点恢复按裸调用 ID 合并跨轮/跨作用域结果）**
  - **修复前复现**：新增 `tests/test_slim_review_regressions.py::test_checkpoint_finished_calls_isolates_reused_call_ids_across_turns_and_scopes`，在修复前运行失败：`AssertionError: assert {('new', 'call_1')} == {('old', 'call_1')}`。
  - **实际变更**：在 `src/agentos/deep_execution.py` 中重构 `_checkpoint_finished_calls`，在各自独立的检查点作用域内按消息先后顺序维护局部 `local_call_to_turn` 并就地结算 `ToolMessage`，将 `task.result` 与 `pending_writes` 严格限定在所属作用域内配对，解包 `_DeltaSnapshot`，并在 `execute_graph` 恢复子代理快照且 `channel_values["messages"]` 为空时通过 `saver.aget_delta_channel_history` + `DeltaChannel` 重建子图历史（不扫描 `saver.alist()`）。
  - **修复后结果**：同快照多轮复用 `call_1`、跨子图（`subagent_snaps` 与活动 `task.state`）复用 `call_1`、同轮中途已结算 `pending_writes`，以及真实 PostgreSQL + Worker 的同线程跨轮 `rerun` 和并行子代理 `rerun` 均严格保持 `a → a done → b → b done` 顺序且已完成调用不重复执行。

- **`I-34`（旧版零散权限无法从界面一次清空）**
  - **修复前复现**：新增 `tests/acceptance_ui.py::test_partial_only_legacy_grants_clear_to_empty_with_confirm_and_locale_switch`，对仅含 `["web_fetch", "current_time"]` 的旧快照先验证只改说明保留原授权后，再勾选并清空 `web` 与 `conversation`；修复前断言 `expect(web_box).to_have_js_property("indeterminate", False)` 失败（实际仍被重绘为 `indeterminate = true`）。
  - **实际变更**：在 `src/agentos/static/workspace.js` 中，当含 `input[data-partial]` 的 `#definition` 表单发生能力组变更时记录 `dataset.partialTouched = "1"`，并在语言切换重绘 `savedDef` 时保留该标记；更新 `capabilitySelectionChanged(form)` 与提交分支 `configChanged`，使显式清空零散旧权限时清除半选态、展示零系统工具提示、弹出 `confirmPartialGrants` 确认框（取消不保存，确认后通过 `PUT` 发送 `"capability_groups": []`），同时未触碰能力组仅修改说明时继续省略 `capability_groups` 保留旧快照；同步更新 `src/agentos/static/index.html` 中 `workspace.js?v=73b645577f75` 摘要。

- **`I-35`（安装阶段 `venv`、`pip install`、`pip check` 未受 CPU 与内存上限约束）**
  - **修复前复现**：新增 `tests/test_worker_plugins.py::test_plugin_install_stages_use_resource_limited_host_and_recover_after_limit_failure`，修复前首条安装命令直接执行 `['...python', '-I', '-m', 'venv', ...]`，未经过 `plugin_host.py`。
  - **实际变更**：在纯标准库的 `src/agentos/plugin_host.py` 中新增 `--run-module`（以及可选 `--cpu-limit` / `--memory-limit`）入口，先执行 `_apply_resource_limits`（POSIX `RLIMIT_CPU` 与 Linux `RLIMIT_AS` / macOS `ru_maxrss` 守护线程）并剔除宿主脚本目录后再调用 `runpy.run_module(..., run_name="__main__", alter_sys=True)`；`src/agentos/worker_plugins.py` 的 `_install_commands` 将 `venv`、离线 `pip install --no-deps --no-index` 与 `pip check` 全部切到该受限入口，并在安装阶段异常时清理未完成目录且不创建 `installed` 标记。使用真实子进程将 CPU 上限设为 `(1, 1)` 运行标准库 `timeit` 验证超限即失败、无 `installed` 标记，恢复正常配置后同目录安装成功。

- **`I-36`（安装期限不含文件锁等待，不同目录安装未共享进程槽位上限）**
  - **修复前复现**：新增 `tests/test_worker_plugins.py::test_plugin_install_lock_and_host_slots_respect_deadline_and_concurrency_cap`，预先持有 `install.lock` 并将 `INSTALL_TIMEOUT_SECONDS` 设为 `0.08s`，修复前后台安装线程超时阻塞（`TimeoutError`）。
  - **实际变更**：在 `src/agentos/worker_plugins.py::install_and_inspect` 入口最先计算 `deadline = time.monotonic() + INSTALL_TIMEOUT_SECONDS`；改用非阻塞文件锁轮询 `_acquire_install_lock(lock, deadline)`，每个安装子进程启动前通过 `_acquire_host_slot_sync(deadline, label)` 共享进程级 `_HOST_SLOTS` 并在该子进程退出后立即释放槽位，随后通过 `PLUGIN_DEADLINE` 将剩余期限传给 `run_host`，既保证跨目录并发安装受限于 `_HOST_SLOTS`、超时后不晚启动命令且不泄漏槽位，也避免持槽递归竞争检查进程槽位死锁。

- **`I-37`（流式请求收到 gzip JSON 后重复解压失败）**
  - **修复前复现**：新增 `tests/test_deep_runtime.py::test_agentos_chat_openai_gzip_and_plain_json_and_sse_matrix`，覆盖非流式原文 JSON、非流式 gzip JSON、流式原文 JSON、流式 gzip JSON、流式 gzip 原生 SSE 共 5 组组合；修复前仅 `[True-True-False]`（流式 + gzip + `application/json`）抛出 `httpx.DecodingError: Error -3 while decompressing data: incorrect header check -> APIConnectionError -> OpenAIConnectionError`。
  - **实际变更**：在 `src/agentos/deep_model.py::_OpenAICompatTransport.handle_async_request` 将已通过 `aiter_bytes()` 解压并重编码为明文 UTF-8 SSE 的合成响应移除 `b"content-encoding"` 头，保留原生 `text/event-stream` 流式分支的原始解码路径。5 组矩阵全部单次请求通过，正文、工具调用与缓存/输入输出 token 用量完整保留。

#### 2. 验证命令与结果（针对快照 `73112d4b402ef335a732681246e0ff9660e8f1a8c092929fba2b600f6a5bf46b`）

- `git diff --check`：通过（退出码 0）
- `node --check src/agentos/static/workspace.js`：通过（退出码 0）
- `uv sync --locked`：通过（Checked 101 packages）
- `uv run --no-sync ruff check src/ tests/`：`All checks passed!`
- `uv run --no-sync mypy --strict src/`：`Success: no issues found in 49 source files`
- `uv build`：成功构建 `agentos_workspace-0.1.0` sdist 与 wheel
- `openspec validate refactor-native-deepagent-runtime --strict`：`Change 'refactor-native-deepagent-runtime' is valid`
- `uv run pytest -q tests/acceptance_ui.py -k "partial_only_legacy or partial_legacy or clear_visible_system or general_tools_grouped or watchdog" --tb=short`：`6 passed, 87 deselected in 11.37s`
- `uv run python tests/acceptance_watchdog.py --smoke`：通过（退出码 0）
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing`：`564 passed in 363.34s`，总覆盖率 `87%`（17920 语句）

#### 3. 范围与限制说明

- 本轮仅修改 `edit_paths` 内的 6 个实现/前端文件与 4 个测试文件，未修改 `openspec/` 下的规划制品与验收标准。
- 测试均在本地 `agentos_test` 一次性 schema、Playwright 本地浏览器及受控子进程/传输下运行；Linux 专属 `RLIMIT_AS` 分支和 Windows `msvcrt.LK_NBLCK` 分支在当前 macOS 环境通过代码路径保持对称，未在 Linux/Windows 宿主实机重跑。

### Review 2 · Codex

2026-12-22T15:19:06+08:00 · `73112d4b402e`

- `I-34` · **open** · 原半选场景已通过。仅含自动核心工具的旧版本仍无法在界面显式清空，PUT 省略授权字段并保留全部 4 项。
- `I-33` · **fixed** · 同图和跨图复用调用 ID 均只认定旧轮已完成，恢复后 a 完成才启动 b，已完成的副作用未重放。
- `I-35` · **fixed** · 三个安装阶段先经受限入口，macOS 下 CPU 超限后可重试，低内存阈值对照也按预期退出。
- `I-36` · **fixed** · 持锁达到期限后未启动迟到进程，五个并发安装共享四个槽位，检查阶段可继续取槽。
- `I-37` · **fixed** · 流式与非流式的普通及 gzip JSON 返回相同正文和用量，压缩原生 SSE 回归也通过。

#### I-34 · P1 · 仅含核心工具的旧版本仍无法从界面明确撤销授权

原来仅有 `web_fetch`、`current_time` 的版本已能清空。浏览器复跑得到 0 组选中、0 组半选，显示清空提示，确认后 PUT 发送 `capability_groups: []`，版本 2 的 `system_tools` 为空。[浏览器回归](tests/acceptance_ui.py#L3905) 中仅改说明、切换语言和取消确认也通过。

仍有一种旧授权会触发同一问题。基线 `src/agentos/store.py` 第 2493–2504 行允许单独选择当时已知的系统工具。若升级前仅有 `write_todos`、`tool_search`、`context_info`、`compact_conversation`，[组映射](src/agentos/general_tools.py#L415) 得到空的完整组和部分组列表。[表单事件](src/agentos/static/workspace.js#L2957) 只给含 `input[data-partial]` 的表单记下授权操作。[变更判断](src/agentos/static/workspace.js#L1946) 在全部取消后又返回 false，[保存逻辑](src/agentos/static/workspace.js#L3866) 省略了授权字段。管理员看到五组全部关闭，新版本却仍保留四项核心授权，违反[清空全部能力组的提示和停用要求](openspec/changes/refactor-native-deepagent-runtime/specs/agent-configuration/spec.md#L13)及[显式撤销语义](openspec/changes/refactor-native-deepagent-runtime/specs/agent-configuration/spec.md#L148)。

1. 在一次性 `agentos_test` schema 将 General 的旧版本设为上述四项。通过本地 API 和浏览器打开编辑器，初始 0 组选中、0 组半选。
2. 勾选全部五组，再依次取消写、读、网页、对话、协作，修改说明并保存。两次独立运行均无清空提示和确认。PUT 省略 `capability_groups`，HTTP 200，版本 2 的两个组列表均为空，`system_tools` 仍含上述四项。
3. 在第二次运行中给相同请求补上 `capability_groups: []`，HTTP 200，版本 3 的 `system_tools` 为 `[]`。这将问题定位到编辑器的变更判断。

建议识别“仍有旧授权但没有对应完整组或半选组”的版本，保留用户明确清空的意图。回归需覆盖只改说明时原样保留、显式全选再清空、跨语言重绘、取消和确认、重新打开及区分原本就为空的版本。确认清空后检查 PUT 和新版本均为空，已有线程的授权保持不变。沿用 I-34，本轮未发现其他需要新编号的问题。

#### 已核实的四项修复

- **I-33（ND-04、ND-06）**　[按作用域顺序配对](src/agentos/deep_execution.py#L456)和[子图消息恢复](src/agentos/deep_execution.py#L1645)符合预期。原探针同图和跨图均仅返回 `{("old","call_1")}`，并发调度实际业务工具得到 `a → a done → b → b done`。[检查点回归](tests/test_slim_review_regressions.py#L1295) 覆盖待写结果、同线程及两个子代理的 PostgreSQL 重跑，前序已完成操作只执行一次。
- **I-35（ND-01）**　[三个安装命令](src/agentos/worker_plugins.py#L146) 在执行模块前进入[资源限制入口](src/agentos/plugin_host.py#L90)。[低 CPU 阈值测试](tests/test_worker_plugins.py#L719) 验证失败未留成功标记且随后真实离线安装成功。额外通过相同入口运行仅休眠的 timeit，默认 512 MiB 下退出码 0，调低至 1 MiB 后退出码 1。未消耗大量内存。
- **I-36（ND-01）**　[锁、槽位和安装期限](src/agentos/worker_plugins.py#L200) 的原探针用 50 ms 期限持锁 200 ms，工作线程已超时，释放后新增进程仍为 0。五个目录同时请求时首批没有第五个模拟进程。[并发与重试测试](tests/test_worker_plugins.py#L793) 通过。
- **I-37（ND-05）**　[转换为明文 SSE 时移除旧编码头](src/agentos/deep_model.py#L701)。原模拟传输中流式开关与 gzip 开关的四种 JSON 组合全部返回 READY，输入 12、输出 3、合计 15 token。[传输矩阵](tests/test_deep_runtime.py#L308) 包括压缩原生 SSE，均通过。

#### 范围与交接

- 代码评审基线 `0f343eab03bbdba2d15141fd7a563df8c970a87d`，分支 `refactor/native-deepagent-runtime`。按 Fix 1 快照 `73112d4b402ef335a732681246e0ff9660e8f1a8c092929fba2b600f6a5bf46b` 聚焦五项及直接回归，未修改实现、测试或 OpenSpec。
- 本轮独立执行 `uv run --no-sync pytest -q tests/test_slim_review_regressions.py tests/test_checkpoint_rerun.py tests/test_deep_runtime.py tests/test_worker_plugins.py tests/test_metering.py --tb=short`，103 项通过。另执行 `uv run --no-sync pytest -q tests/acceptance_ui.py -k 'partial_only_legacy or partial_legacy or clear_visible_system or general_tools_grouped or workspace_static_urls' --tb=short`，5 项通过，88 项未选。Git 差异检查、workspace.js 语法检查、OpenSpec 严格校验、Ruff 与严格 mypy（49 个源文件）均通过。
- 以上使用 macOS、本地受控传输和一次性测试数据。本轮未重跑全量套件、真实模型或完整手工验收。Linux 的地址空间上限未在本机复测。[Windows 分支](src/agentos/plugin_host.py#L50) 直接跳过资源限制，当前结论不覆盖 Windows。
- 下一步由独立 Fix 2 会话处理 I-34，并给出原始及仅核心工具两类旧授权的回归证据。第 3 轮仅做收口。

### Fix 2 · Antigravity

2026-12-22T15:26:21+08:00 · `91cee785eff0`

- `I-34` · **fixed** · 统一识别未映射至完整能力组的旧系统工具授权（含仅核心工具快照），支持显式清空、确认保存与跨语言重绘，并区分原本即为空的版本

### Fix 2 变更与验证证据

#### 1. `I-34` 复现（修复前）与修复内容

- **修复前复现（仅含核心工具的旧版本）**：
  - 在 `tests/acceptance_ui.py` 新增 `test_core_only_legacy_grants_clear_to_empty_preserve_existing_thread_and_distinguish_empty`：将 `general` 旧版本 `v1` 设为 `["write_todos", "tool_search", "context_info", "compact_conversation"]` 并先创建绑定 `v1` 的既有线程；打开 `/#edit/general`，先验证未触碰能力组仅改说明保存为 `v2` 时原样保留 4 项核心工具；随后重新打开编辑器，勾选全部五组再依次取消 `files_write`、`files_read`、`web`、`conversation`、`collaboration`。
  - 修复前运行在 `expect(warning).to_be_visible()` 失败（`Actual value: hidden`，`<p hidden="" role="alert" data-clear-system="">`），编辑器未识别该无半选组但仍持旧系统工具的版本发生过能力组清空操作。
- **实际变更**：
  - 在 `src/agentos/static/workspace.js` 新增 `CORE_SYSTEM_TOOLS` 与 `hasLegacySystemGrants(agent)`：统一识别当前版本的 `system_tools` 与初始能力组复选框展开结果不一致的所有旧快照（包括 `capability_groups_partial` 非空、`files_write` 缺少 `files_read`、`capability_groups` 为空但 `system_tools` 非空如仅含 4 项自动核心工具，以及有完整组但缺少核心工具的情形），在系统工具分组渲染 `data-legacy-system-grants` 属性。
  - `capabilitySelectionChanged(form)`、能力组 `change` 事件的 `dataset.partialTouched` 记录（含语言切换 `savedDef` 保留）以及提交时的 `legacyGrants` 确认判断统一基于 `hasLegacySystemGrants` / `[data-legacy-system-grants]`。
  - 同步更新 `src/agentos/static/index.html` 中 `workspace.js?v=1d8dd954e84b` 摘要。
- **修复后两类旧授权及原本为空版本的验证结果**：
  1. **零散半选旧授权（`["web_fetch", "current_time"]`）**：`test_partial_only_legacy_grants_clear_to_empty_with_confirm_and_locale_switch` 继续通过（仅改说明保留旧快照；全选后清空清除 `indeterminate`、显示提示、跨 `zh-CN` 重绘保留、取消不保存、确认后 `PUT` 发送 `"capability_groups": []` 且新版本 `system_tools == []`）。
  2. **仅含自动核心工具旧授权（`["write_todos", "tool_search", "context_info", "compact_conversation"]`）**：`test_core_only_legacy_grants_clear_to_empty_preserve_existing_thread_and_distinguish_empty` 通过——初始 0 选中 0 半选且提示隐藏；仅改说明时省略 `capability_groups` 保留 4 项核心工具（`v2`）；全选五组再依次取消后显示零系统工具警告、跨 `zh-CN` 重绘保持未选中与中文警告、取消确认保持 `v2` 不变、确认后 `PUT` 发送 `"capability_groups": []` 且 `v3` 的 `capability_groups == []`、`system_tools == []`；此前绑定 `v1` 的既有线程仍保持 `version == 1` 及原 4 项核心工具不变。
  3. **原本即为空的版本（`v3`，`system_tools == []`）**：重新打开 `/#edit/general` 后提示隐藏；勾选 `web` 再取消回到 0 选中时 `hasLegacySystemGrants` 为 `false`，不显示清空提示、不弹旧授权确认框，修改说明保存为 `v4` 时省略 `capability_groups` 并保持 `system_tools == []`。

#### 2. 验证命令与结果（针对快照 `91cee785eff037ff8e2f9eae1bd5b3979aea04fd5364c9c669044ae717e4b496`）

- `git diff --check`：通过（退出码 0）
- `node --check src/agentos/static/workspace.js`：通过（退出码 0）
- `uv sync --locked` & `uv build`：通过
- `openspec validate refactor-native-deepagent-runtime --strict`：`Change 'refactor-native-deepagent-runtime' is valid`
- `uv run --no-sync ruff check src/ tests/`：`All checks passed!`
- `uv run --no-sync mypy --strict src/`：`Success: no issues found in 49 source files`
- `uv run pytest -q tests/acceptance_ui.py -k "core_only_legacy or partial_only_legacy or partial_legacy or clear_visible_system or general_tools_grouped or workspace_static_urls" --tb=short`：全部通过（含静态资源摘要校验与 6 项能力组/旧授权浏览器测试）
- `uv run --no-sync pytest -q -p no:cacheprovider tests/test_general_tools_catalog.py tests/test_workspace.py tests/test_web_fetch_and_evidence.py --tb=short`：`36 passed in 14.49s`

#### 3. 范围与限制说明

- 本轮仅修改 `src/agentos/static/workspace.js`、`src/agentos/static/index.html` 与 `tests/acceptance_ui.py`（均位于 `edit_paths` 内，后端 Python 模块相对 Fix 1 全量 564 项通过快照 `73112d4b402e` 未发生变更），未改动 `openspec/` 下的规划制品。

### Review 3 · Codex · 通过 (pass)

2026-12-22T15:27:44+08:00 · `91cee785eff0`

- `I-34` · **fixed** · 两类旧授权各以只改权限和同时修改说明复验，4 次确认均清空。仅改说明或取消时保留授权，已有线程保持原版。

本轮评估从 Apply 进入 OpenSpec Verify 的准备情况。当前代码快照通过，I-33 至 I-37 均已关闭，无待处理条件。仍须由独立 Fix 3 会话交接最终快照，再由 Codex 核对并确认签署状态。本轮未启动 Verify。

#### I-34 复验（ND-08、ND-10）

- 对照[清空提示](openspec/changes/refactor-native-deepagent-runtime/specs/agent-configuration/spec.md#L13)与[不可变版本授权规则](openspec/changes/refactor-native-deepagent-runtime/specs/agent-configuration/spec.md#L148)，核查了[旧授权识别](src/agentos/static/workspace.js#L1947)、[表单变更记录](src/agentos/static/workspace.js#L2970)、[语言切换](src/agentos/static/workspace.js#L3047)和[确认及保存](src/agentos/static/workspace.js#L3861)。当前逻辑可区分仅有自动核心工具的旧版本与原本已为空的版本。
- 独立使用本地浏览器分别重放旧版仅有 `web_fetch` 和 `current_time` 的半选场景，以及仅有四个自动核心工具的场景。每类都复跑了同时修改说明和只清空权限两种操作。4 次均显示清空提示，选中和半选数量都归零，确认一次后 PUT 明确发送 `capability_groups: []`，HTTP 200，新版本 `system_tools: []`。
- [半选旧授权回归](tests/acceptance_ui.py#L3905)和[仅核心授权回归](tests/acceptance_ui.py#L3985)均通过。只改说明时省略授权字段并保留旧授权。切换至中文后清空提示仍可见，取消确认不会创建版本，确认后新版本为空。已绑定版本 1 的线程仍使用原版，版本 1 的四项授权完整保留。重开空版本后勾选再取消不触发旧授权确认，再改说明仍为空。

#### 结论依据与范围

- 分支 `refactor/native-deepagent-runtime`，基线 `0f343eab03bbdba2d15141fd7a563df8c970a87d`，本轮快照 `91cee785eff037ff8e2f9eae1bd5b3979aea04fd5364c9c669044ae717e4b496`。仅收口 I-34 和直接影响。I-33 的恢复顺序、I-35 和 I-36 的资源与排队限制、I-37 的压缩响应沿用 Review 2 已独立复验的结论。Fix 2 的编辑器变更未引入新的阻断项。
- 本轮独立运行 `tests/acceptance_ui.py` 的 6 项相关测试（含静态资源摘要），以及 `tests/test_general_tools_catalog.py`、`tests/test_workspace.py`、`tests/test_web_fetch_and_evidence.py` 的 36 项测试，均通过。另通过 `git diff --check`、`node --check src/agentos/static/workspace.js` 和 `openspec validate refactor-native-deepagent-runtime --strict`。
- 使用一次性 `agentos_test` schema。本轮未重跑全量套件、跨平台插件资源测试、真实供应商或完整手工验收。此前记录的 Windows 资源限制范围保持不变。未修改实现、测试及 OpenSpec。

### Fix 3 · Antigravity · 通过 (pass)

2026-12-22T15:29:52+08:00 · `91cee785eff0`

### Fix 3 收口复核与签署决定（`pass`）

#### 1. 独立收口评估

- Review 3 已关闭 `I-34`，至此本周期全部 5 项问题（`I-33`、`I-34`、`I-35`、`I-36`、`I-37`）均处于 `fixed` 状态，`required_issues` 为空。
- 按照洁净报告不人为制造改动的原则，保持快照 `91cee785eff037ff8e2f9eae1bd5b3979aea04fd5364c9c669044ae717e4b496` 原样不变，独立复验全部 5 项问题的修复证据与工程门禁：
  - **`I-33`（ND-04、ND-06）**：检查点恢复按独立作用域与消息顺序就地配对 `(model_turn_id, call_id)` 并重建子图 `DeltaChannel` 历史，同线程多轮与跨子代理重跑均严格保持串行写顺序且不重放已完成调用。
  - **`I-34`（ND-08、ND-10）**：零散半选旧授权（`["web_fetch", "current_time"]`）与仅含 4 项自动核心工具的旧授权均支持显式清空、警告提示、跨语言切换保留、确认/取消分支及既有线程版本隔离，且与原本即为空（`system_tools: []`）的版本准确区分。
  - **`I-35` & `I-36`（ND-01）**：三个插件安装阶段均经由 `plugin_host.py --run-module` 受 CPU/内存上限约束，且 `install.lock`、`_HOST_SLOTS` 并发槽位、安装命令与检查进程共享单一绝对期限、不泄漏槽位且无递归死锁。
  - **`I-37`（ND-05）**：流式 JSON 转换明文 SSE 时剥离失效的 `Content-Encoding` 头，普通/gzip JSON 与原生压缩 SSE 全部单次请求通过并完整保留 token 用量与工具调用。
- 综合独立评估，当前实现与 77 个受审路径均满足从 OpenSpec Apply 进入 OpenSpec Verify 的条件，Fix 侧给出无条件通过（`--verdict pass`），同意在该快照上完成双签。

#### 2. 本轮独立复验命令与结果（快照 `91cee785eff037ff8e2f9eae1bd5b3979aea04fd5364c9c669044ae717e4b496`）

- `git diff --check`：通过（退出码 0）
- `node --check src/agentos/static/workspace.js`：通过（退出码 0）
- `uv sync --locked` & `uv build`：通过（成功构建 sdist 与 wheel）
- `openspec validate refactor-native-deepagent-runtime --strict`：`Change 'refactor-native-deepagent-runtime' is valid`
- `uv run --no-sync ruff check src/ tests/`：`All checks passed!`
- `uv run --no-sync mypy --strict src/`：`Success: no issues found in 49 source files`
- `uv run --no-sync pytest -q -p no:cacheprovider tests/test_slim_review_regressions.py tests/test_worker_plugins.py tests/test_deep_runtime.py tests/acceptance_ui.py -k "checkpoint_finished_calls_isolates_reused_call_ids or resource_limited_host or lock_and_host_slots or gzip_and_plain_json or partial_only_legacy or core_only_legacy or workspace_static_urls" --tb=short`：`11 passed in 9.76s`（结合 Fix 1 同后端快照全量 `564 passed`、`87%` 覆盖率及 Fix 2 的 `36 passed` 工作区/目录回归）

#### 3. 范围与后续交接

- 三轮 Fix 已全部完成并停止 Fix 侧定时心跳；交由原 Review 角色（Codex）执行最终 `finish` 确认双签。

### 末轮签核

Review 最终确认 · Codex · 阻断 · 2026-12-22T15:32:11+08:00

**未双签** · Review 未确认最终版本。
