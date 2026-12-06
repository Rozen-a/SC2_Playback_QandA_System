"""
构建 T08 状态图入口，并管理会话中的补条件、恢复与取消。

复用 T06 节点，支持固定混合路径与三类路由；为同步图调用接入每轮
模型调用上限、共享重试和截止时间，会话状态仍由 SessionStore 保存。
"""

from collections.abc import Callable

from src.chain import build_components, session_chain_input
from src.context import SessionStore
from src.execution import counted_client, scoped_graph, query_with_retry, deadline_node
from dataclasses import asdict
from src.replay.tool_qa import read_explicit_target


def build_graph(search: Callable, generate: Callable, *, budget=None, router=None, max_model_calls=6,
                request_timeout_seconds=60.0):
    """
    构建固定混合或三路线图，并为每轮执行封装独立的调用及重试额度。

    Args:
        search (Callable): 真实或模拟的检索函数。
        generate (Callable): 真实或模拟的生成函数。
        budget (tuple | None): 分词计数函数、上下文上限和输出预留。
            这是输入长度预算，与模型调用次数及共享重试额度分别处理。
        router (Callable | None): 原始模型的路线客户端，提供时启用三路线。
        max_model_calls (int): 每轮模型调用上限，允许 1 至 6，路由与回答共用。
        request_timeout_seconds (float): 整轮时间预算，默认 60 秒，必须为有限正数。

    Returns:
        RunnableLambda: 接收字典状态的同步图入口，返回图结果及 execution
            调用和重试记录。每次 invoke 都重新分配额度。

    Raises:
        ValueError: max_model_calls 不是 1 至 6 的整数，或总时间预算无效。
    """
    # 显式提供路由模型时启用 T08-02；未提供时保持 T08-01 的固定混合路径。
    if router is not None:
        from src.routing import build_routed_graph
        # 包装两个客户端，但只在最外层建立一次请求上下文，使其共享同一份额度。
        graph = build_routed_graph(search, counted_client(generate), counted_client(router), budget=budget)
        return scoped_graph(graph, max_model_calls, request_timeout_seconds)
    from langgraph.graph import END, START, StateGraph

    components = build_components(search, counted_client(generate), budget=budget)
    # 固定路径也复用共享查询额度；原 Runnable 仍负责步骤记录，不进入 T04 内层循环。
    from langchain_core.runnables import RunnableLambda
    # 先保存原 Runnable；闭包始终调用它，避免包装后递归调用自身。
    query = components["query"]
    components["query"] = RunnableLambda(lambda state: query_with_retry(state, query.invoke))
    graph = StateGraph(dict)
    for name, node in components.items():
        graph.add_node(name, deadline_node(name, node.invoke))

    def next_node(state: dict) -> str:
        """
        根据执行结果选择结束或继续。

        Args:
            state (dict): 上一个 Runnable 输出的完整状态。

        Returns:
            str: 条件边的分支标识。
        """
        return "stop" if "error" in state else "continue"

    def finish(state: dict) -> dict:
        """
        将缺条件错误整理为澄清提示，记录终止状态。
        澄清提示：信息还不够明确，程序先请用户补充，而不是猜一个条件继续查询。

        Args:
            state (dict): 最后执行步骤返回的状态。

        Returns:
            dict: 包含图节点轨迹及终止结果的状态。
        """
        result = dict(state)
        if state.get("error", {}).get("code") == "invalid_target":
            result.update(status="clarify", message=state["error"]["message"])
        result["graph_nodes"] = [step["name"] for step in state.get("steps", [])] + ["finish"]
        return result

    graph.add_node("finish", finish)
    graph.add_edge(START, "parameters")
    names = list(components)
    # zip(names, names[1:]) 将相邻节点配成对：`parameters → query`、`query → retrieval`，依次到 assembly → answer
    # 每对之间都加一条条件边：
    # - 返回 "continue"：进入下一业务节点。
    # - 返回 "stop"：直接去 finish，后续业务节点不执行。
    for current, following in zip(names, names[1:]):
        graph.add_conditional_edges(current, next_node, {"stop": "finish", "continue": following})
    graph.add_edge("answer", "finish")
    graph.add_edge("finish", END)
    return scoped_graph(graph.compile(), max_model_calls, request_timeout_seconds)


def invoke_session(graph, store: SessionStore, session_id: str, question: str) -> dict:
    """
    在同一会话内保存缺条件问题，合并补充后重新进入图。

    Args:
        graph (Runnable): 已编译并封装请求调用额度的同步图入口。
        store (SessionStore): 会话存储。
        session_id (str): 已存在的会话编号。
        question (str): 本轮新问题、对待处理问题的补充，或明确的取消指令。

    Returns:
        dict: 本轮状态、执行轨迹、原始回答或澄清结果，以及会话前后快照。
            实际进入图时附带 execution；取消和条件冲突在入口直接返回，
            没有模型调用，也不产生图的额度记录。

    Raises:
        ValueError: 去除首尾空白后问题为空。
        KeyError: session_id 对应的会话不存在。

    成功后更新已确认的查询条件；澄清时保存待处理问题，供下轮补充。
    """
    question = question.strip()
    if not question:
        raise ValueError("问题不能为空。")
    # 不可变快照既用于读取上一轮条件，也用于记录本轮执行前的会话状态。
    before = store.get(session_id)
    # 取消是明确的会话操作，无需调用模型。只清理待处理问题。
    if question in {"取消", "取消旧问题", "取消当前问题"}:
        after = store.set_pending(session_id, None)
        return {"status": "cancelled", "message": "已取消待处理问题。", "question": question,
                "session_id": session_id, "graph_nodes": [], "session_before": asdict(before),
                "session_after": asdict(after)}
    effective = question
    if before.pending_question is not None:
        # 两次解析均返回 (回放编号, 采样序号, game_loop)，未明确项为 None。
        previous = read_explicit_target(before.pending_question)
        supplement = read_explicit_target(question)
        # 已有回放或时刻与补充冲突时先澄清，避免解析器只选到文本中第一项。
        # 切片只比较两种时间表示；补充未提时间不会触发冲突。
        # 序号与帧号即使可能指向同一时刻，也不会在此猜测其等价关系。
        old_time, new_time = previous[1:], supplement[1:]
        replay_conflict = previous[0] and supplement[0] and previous[0] != supplement[0]
        time_conflict = any(v is not None for v in old_time) and any(v is not None for v in new_time) and old_time != new_time
        if replay_conflict or time_conflict:
            return {"status": "clarify", "message": "补充条件与待处理问题冲突，请取消旧问题后重新提问。",
                    "question": question, "session_id": session_id, "graph_nodes": [],
                    "session_before": asdict(before), "session_after": asdict(before)}
        # 合并文字后重新选路、解析与校验，而非直接信任用户补充并改工具参数。
        # 多次澄清时 effective 会继续保存此前已收到的补充。
        effective = before.pending_question + "\n用户补充：" + question
    state = session_chain_input(effective, before)
    result = graph.invoke(state)
    # 路由输出首次及一次修复仍无效时保留用户原文，供下一轮重新解析。
    # 只将协议校验错误转为澄清，连接失败和服务异常仍按错误返回。
    if result.get("error", {}).get("code") == "invalid_route":
        result = {**result, "status": "clarify",
                  "message": "模型未能生成有效查询参数，已保留原问题。请补充缺少的条件或重新表述；也可取消旧问题。"}
    # 每次图调用从全新单轮状态开始，旧工具结果与错误不会跨轮继承。
    # 只有澄清状态保留待处理意图；ok 和 error 都会清空，并非所有失败都可续接。
    if result.get("status") == "clarify":
        store.set_pending(session_id, effective)
    else:
        store.set_pending(session_id, None)
    # 只在整轮成功且含统计结果时确认目标；纯解释题不覆盖已有数值查询条件。
    if result.get("status") == "ok" and result.get("tool_result"):
        target = result["tool_result"]
        if store.get(session_id).replay_id not in (None, target["replay_id"]):
            store.switch_replay(session_id, target["replay_id"])
        # 图查询双方统计，没有确认单一焦点玩家，故 player_name 明确置空。
        store.update_target(session_id, replay_id=target["replay_id"], player_name=None,
                            game_loop=target["game_loop"], metric=result.get("metric"))
    # 历史保存用户本轮原始输入，合并后的问题保留在图状态中，避免冒充原话。
    # 取消和冲突分支在此前已返回，不会追加这两条历史消息。
    store.append_message(session_id, "user", question)
    answer = result.get("response", {}).get("response", {}).get("answer")
    # 超时前返回的响应只供排查，历史中应保存失败原因而非伪装成成功回答。
    if result.get("error", {}).get("code") == "request_deadline":
        answer = None
    store.append_message(session_id, "assistant", answer or result.get("message") or
                         result.get("error", {}).get("message", "本轮结束。"))
    return {**result, "user_input": question, "session_before": asdict(before),
            "session_after": asdict(store.get(session_id))}
