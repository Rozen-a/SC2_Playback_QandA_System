# T08 状态图

T08-01 的混合图保留原接口；提供 router 参数时启用 T08-02 的三路线图。路由和查询参数由原始模型输出，程序检查后执行。

```mermaid
flowchart LR
    START --> parameters
    parameters --> query
    query --> retrieval
    retrieval --> assembly
    assembly --> answer
    answer --> finish
    parameters -->|缺条件或错误| finish
    query -->|错误| finish
    retrieval -->|错误| finish
    assembly -->|错误| finish
    finish --> END
```

| 节点 | 读取与写入 |
| --- | --- |
| parameters | 读取 question，写回放、时刻或序号和统计指标 |
| query | 使用取参结果，写实际 game_loop、tool_calls、tool_result |
| retrieval | 读取指标名，写 retrieval_query、notes |
| assembly | 合并问题与两类证据，写 evidence、answer_prompt |
| answer | 使用提示和预算，写模型响应、状态或错误 |
| finish | 记录已执行节点，对缺条件返回 clarify 和 message |

前五个节点使用 T06 的共享 Runnable。调用入口为 `invoke_session(graph, store, session_id, question)`，从 T07 读取会话编号和历史。

## 三类路线

| route | 实际路径 |
| --- | --- |
| numeric | route → query → assembly → answer → finish |
| explanation | route → retrieval → assembly → answer → finish |
| mixed | route → query → retrieval → assembly → answer → finish |

路由 JSON 包含 route、replay_id、sample_ordinal、game_loop、metric。程序检查结构、类型和允许值，并核对用户明确给出的回放与时刻。解释题无需回放，数字题缺条件时返回 clarify，非法路由返回 error。当前问题支持单一指标。待补问题恢复已接入；每轮模型调用额度见下文，参数修复与工具重试已共享一次额度，整轮截止时间控制已接入，边界见下文。

`src/routing.py` 复用真实查询函数、T04 数值提示、T05 说明提示和 T06 混合组装。分别注入 router 和 generate，后续替换回答模型时保持 router 指向原始模型。混合题使用两类来源校验，其他路线保留原文供人工核对。
## 补充条件与取消

`invoke_session` 在返回 clarify 时保存当前问题到会话的 pending_question，本轮结束于 END。下轮将补充内容与原问题合并，从 route 重新进入新图状态，重新查询证据。回放或时刻冲突时返回澄清，保留待处理问题。输入「取消」「取消旧问题」「取消当前问题」会清空待处理问题，无需调用模型。新会话和换局时的待处理问题为空。运行记录包含有效问题、用户原始输入、会话前后状态。


## 单次图请求的模型调用额度

`build_graph` 返回带请求额度管理的同步 Runnable 入口。每次 `invoke` 创建独立额度，默认最多 6 次，路由和回答客户端共用；固定混合路径只统计回答。可用 `max_model_calls` 设置 1 至 6 的较小上限，便于验证停止行为。这里的调用额度与 `budget` 的提示长度预算分别处理。

发送模型请求前先扣除一次额度，已发起但失败的请求也占用次数。额度耗尽后不调用客户端，返回 `model_call_limit` 错误，保留已完成步骤和证据。`execution` 保存 `model_call_limit`、`model_calls_used` 和 `stop_reason`；正常结束时停止原因为空；到期时为 `request_deadline`，其他错误仍保存在 `error` 中。达到上限本身不算错误，只有尝试继续调用时才停止。

补条件后重新执行图属于新一轮请求，重新计数；同一图和会话不会累计旧轮调用。取消或补充条件冲突在会话入口直接返回，未执行图、未调用模型，因此不附加图额度记录。模型 HTTP 客户端没有内部自动重试；参数修复通过受计数客户端执行，并使用下文的共享重试额度。整轮截止时间已接入，但不能中断已经发送的请求。


## 参数修复与工具共享重试

每轮的 `execution.retry_limit` 固定为 1。`claim_retry` 为路由参数修复和暂时性查询失败提供同一份额度，`retries_used` 记录已分配次数，`retry_events` 记录申请阶段与触发错误。分配后不返还，即使额外模型请求被六次上限拦截，也不会再次分配额度。额度不足时保留实际错误，不用笼统的重试耗尽提示覆盖原因。

路由输出的 JSON 或参数校验失败时，追加原始输出和校验反馈，再请求原始路由模型修复一次。`route_attempts` 保存每次实际提示、响应或错误。合法缺条件直接澄清，不调用模型猜测条件；HTTP 连接、超时、身份及模型调用额度错误不通过参数修复重试。

工具只对 `TimeoutError`、`ConnectionError`、`BlockingIOError`、`InterruptedError` 和一般 `OSError` 申请重试，仍执行原回放和原时刻的只读查询。未知回放、缺文件、不可查时刻和数据冲突直接停止，可选时刻仍保留。`query_attempts` 保存各次查询的错误和成功时返回的工具记录；不额外记录失败的查询函数在抛异常前尚未返回的内部结果。

T08 直接复用单次查询函数，不进入 T04 的 `request_tool` 修复循环；T04 独立入口保留原行为。固定混合图也接入同一工具重试额度。参数修复占用一次额外模型调用，纯工具重试不增加模型计数。回答生成失败不自动重试。新一轮图请求重新获得一次重试额度。


## 整轮截止时间

每次图执行由 `scoped_graph` 创建独立预算，默认 60 秒，使用 `monotonic` 计时。`deadline_node` 包装所有业务节点，在执行前后检查到期；finish 仅整理结束记录。`ModelCallBudget.call` 在增加次数和进入客户端前再次检查，`claim_retry` 在分配重试前检查，查询的每次尝试前也检查。到期时不再发起后续操作，返回 `request_deadline`。

节点执行后才发现到期时，`deadline_node` 将错误状态合并到已返回的证据，并更新该步骤记录；不会丢弃已取得的路由响应、工具结果、说明片段或最终响应。超时回答不作为会话历史中的成功答案，终端优先展示错误。

整轮预算通过 `build_graph(..., request_timeout_seconds=60)` 设置，要求为有限正数。CLI 从 `configs/execution.json` 读取，`--timeout-seconds` 可覆盖本次运行的值。模型请求通过 `request_timeout` 获得单次等待与本轮剩余时间的较小值。`execution.time_budget` 记录总预算、已耗时间、非负剩余时间和发现超时的阶段；该阶段不等于底层操作实际被强制中断的位置。

计时从进入图开始，不含检索器、分词器的启动加载或结果落盘。同步操作须等到返回才能做执行后检查，requests 的连接及读取超时也不构成严格墙钟上限；因此不能保证程序总在配置秒数内返回，也不能取消服务端生成。时间已耗尽时不自动重试，下一轮重新计时。


## 阶段验收入口

`tests/verify_graph_acceptance.py` 执行当前回归测试，并核对固定的 8 份已保存真实运行。检查三类路径、当前导出统计及引用、跨轮补条件与取消、模型标识、调用计数和剩余等待。测试失败、跳过、核心测试模块缺失或真实记录异常均使整体失败。

验收脚本不进入模型服务，输出 `results/T08/acceptance_<UTC时间>.json`。报告区分 `automated_tests` 和 `saved_real_records`，保存输入哈希及 `scope` 限定；旧真实日志不代表当前代码重新执行过推理，真实超时停止不在这些正常完成记录的证明范围内。
