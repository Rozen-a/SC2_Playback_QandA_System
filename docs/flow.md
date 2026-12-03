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

路由 JSON 包含 route、replay_id、sample_ordinal、game_loop、metric。程序检查结构、类型和允许值，并核对用户明确给出的回放与时刻。解释题无需回放，数字题缺条件时返回 clarify，非法路由返回 error。当前问题支持单一指标。待补问题恢复已接入；每轮模型调用额度见下文，共享重试与总超时控制尚待实现。

`src/routing.py` 复用真实查询函数、T04 数值提示、T05 说明提示和 T06 混合组装。分别注入 router 和 generate，后续替换回答模型时保持 router 指向原始模型。混合题使用两类来源校验，其他路线保留原文供人工核对。
## 补充条件与取消

`invoke_session` 在返回 clarify 时保存当前问题到会话的 pending_question，本轮结束于 END。下轮将补充内容与原问题合并，从 route 重新进入新图状态，重新查询证据。回放或时刻冲突时返回澄清，保留待处理问题。输入「取消」「取消旧问题」「取消当前问题」会清空待处理问题，无需调用模型。新会话和换局时的待处理问题为空。运行记录包含有效问题、用户原始输入、会话前后状态。


## 单次图请求的模型调用额度

`build_graph` 返回带请求额度管理的同步 Runnable 入口。每次 `invoke` 创建独立额度，默认最多 6 次，路由和回答客户端共用；固定混合路径只统计回答。可用 `max_model_calls` 设置 1 至 6 的较小上限，便于验证停止行为。这里的调用额度与 `budget` 的提示长度预算分别处理。

发送模型请求前先扣除一次额度，已发起但失败的请求也占用次数。额度耗尽后不调用客户端，返回 `model_call_limit` 错误，保留已完成步骤和证据。`execution` 保存 `model_call_limit`、`model_calls_used` 和 `stop_reason`；正常结束或其他错误时，额度停止原因为空，其他错误原因仍保存在 `error` 中。达到上限本身不算错误，只有尝试继续调用时才停止。

补条件后重新执行图属于新一轮请求，重新计数；同一图和会话不会累计旧轮调用。取消或补充条件冲突在会话入口直接返回，未执行图、未调用模型，因此不附加图额度记录。当前客户端没有内部自动重试；后续新增参数修复必须继续使用受计数客户端，并接入共享重试额度。此步尚未实现总截止时间，也不能中断已经发送的请求。
