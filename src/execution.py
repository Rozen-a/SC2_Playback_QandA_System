"""
管理一次同步图请求的调用次数、共享重试额度与整轮截止时间。

负责步骤前后检查、剩余时间分配、查询失败分类和结果快照。
不能强制中断同步查询或取消服务端已开始的生成。
"""

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
import math
from time import monotonic

from src.model.model_client import ModelClientError
from src.tools import ReplayQueryError


@dataclass
class ModelCallBudget:
    """
    保存单次请求的可变额度，路由、参数修复和回答共享同一实例。
    由 scoped_graph 每轮新建，不作为跨轮会话状态保存。

    Args:
        limit (int): 本次请求允许的调用次数，范围为 1 至 6。
        used (int): 已发起的调用次数，正常从零开始。
        stop_reason (str | None): 尝试超额调用时的错误编号，其他错误由图状态保存。
        timeout_seconds (float): 整轮时间预算，默认 60 秒，必须是有限正数。

    Attributes:
        started (float): 进入图时的单调时钟读数，不受系统日期调整影响。
        stop_stage (str | None): 首次发现整轮到期的节点或阶段。
        retry_events (list[dict]): 内部维护的共享重试分配记录，最多一条。
            每条含 stage、code、message，不作为构造参数传入。
    """

    limit: int = 6
    used: int = 0
    stop_reason: str | None = None
    timeout_seconds: float = 60.0
    started: float = field(default_factory=lambda: monotonic(), init=False)
    stop_stage: str | None = field(default=None, init=False)
    # 每个请求各有一份列表；不能把可变列表作为所有实例共用的默认值。
    retry_events: list[dict] = field(default_factory=list, init=False) # 记录谁用掉了重试机会：列表为空表示还没分配；有一项就表示唯一一次机会已经用掉。

    def remaining(self, stage: str) -> float:
        """
        计算整轮剩余时间，到期时记录停止原因并抛出异常。

        Args:
            stage (str): 当前阶段，用于定位截止时间在哪一步被发现。

        Returns:
            float: 剩余秒数，严格大于零。

        Raises:
            ModelClientError: 到期时错误编号为 request_deadline。
        """
        remaining = self.timeout_seconds - (monotonic() - self.started)
        if remaining <= 0:
            self.stop_reason = "request_deadline"
            self.stop_stage = stage
            raise ModelClientError("request_deadline", "本轮请求已超过总时间预算，停止后续执行。")
        return remaining

    def call(self, client: Callable, prompt: str) -> dict:
        """
        先检查额度并计数，再执行模型客户端。

        Args:
            client (Callable): 实际模型客户端，不应在内部自动重试。
            prompt (str): 将发送给模型的提示。

        Returns:
            dict: 客户端返回的原始结果。

        Raises:
            ModelClientError: 额度耗尽时抛出，客户端不会被调用；
                客户端自身抛出的错误也原样向上传递。

        调用开始前即增加 used。第六次允许执行，只有再申请调用时才超限；
        失败不退还次数，也不会在此函数内部自动重试。
        """
        # 到期时不再发起调用，也不增加调用次数。
        self.remaining(_current_stage.get())
        if self.used >= self.limit:
            self.stop_reason = "model_call_limit"
            raise ModelClientError(self.stop_reason, "本次请求的模型调用次数已达上限。")
        # 请求已经发起即占用额度，连接失败或响应校验失败也不退回次数。
        self.used += 1
        return client(prompt)

    def snapshot(self) -> dict:
        """
        导出可写入 JSON 的独立计数快照。

        Returns:
            dict: 含 model_call_limit、model_calls_used、stop_reason、
                retry_limit、retries_used、retry_events 和 time_budget。
                时间记录包括预算秒数、已耗秒数、剩余秒数与停止阶段。重试次数按已分配
                的事件数计算；复制事件字典，避免后续记录改动旧快照。
        """
        elapsed = max(0.0, monotonic() - self.started)
        return {"model_call_limit": self.limit, "model_calls_used": self.used,
                "stop_reason": self.stop_reason, "retry_limit": 1,
                "retries_used": len(self.retry_events),
                "retry_events": [dict(event) for event in self.retry_events],
                "time_budget": {"timeout_seconds": self.timeout_seconds,
                                "elapsed_seconds": round(elapsed, 6),
                                "remaining_seconds": round(max(0.0, self.timeout_seconds - elapsed), 6),
                                "stop_stage": self.stop_stage}}


# 客户端闭包不持有跨轮计数器，而是从当前执行上下文读取本轮对象。
# LangChain 的同步 Runnable 调用会传播该上下文，因此不同节点共享同一额度。
_current_budget: ContextVar[ModelCallBudget] = ContextVar("model_call_budget")
_current_stage: ContextVar[str] = ContextVar("execution_stage", default="model")


def check_deadline(stage: str) -> None:
    """
    在当前图请求中检查截止时间，图外调用不设置额外限制。

    Args:
        stage (str): 当前节点或重试阶段名称。

    Raises:
        ModelClientError: 当前请求已到期。
    """
    budget = _current_budget.get(None)
    if budget is not None:
        budget.remaining(stage)


def request_timeout(configured_seconds: float) -> float:
    """
    将单次 HTTP 等待设置限制在当前整轮剩余时间内。

    Args:
        configured_seconds (float): 已配置的单次连接和读取等待秒数。

    Returns:
        float: 单次等待设置与剩余时间的较小值；图外沿用原设置。

    Raises:
        ModelClientError: 本轮已到期，不应继续发送 HTTP 请求。

    requests 的连接和读取超时不能构成严格的墙钟总上限；请求返回后
    仍由节点检查实际截止时间，也不会取消服务端已有的 GPU 任务。
    """
    budget = _current_budget.get(None)
    return configured_seconds if budget is None else min(
        configured_seconds, budget.remaining(_current_stage.get()))


def deadline_node(name: str, operation: Callable) -> Callable:
    """
    为业务节点添加执行前后时间检查，超时后保留该节点已返回的数据。

    Args:
        name (str): 节点名称，作为超时停止阶段记录。
        operation (Callable): 单次节点函数，接收状态并返回结果字典。

    Returns:
        Callable: 到期时返回结构化错误、阻止后续业务步骤的节点函数。
    """
    def run(state: dict) -> dict:
        """
        执行节点并将截止时间错误合并到现有结果和步骤记录中。

        Args:
            state (dict): 节点执行前的图状态。

        Returns:
            dict: 正常节点结果，或保留已有证据的 request_deadline 错误状态。
        """
        token = _current_stage.set(name)
        fields = {}
        try:
            check_deadline(name)
            fields = operation(state)
            check_deadline(name)
            return fields
        except ModelClientError as error:
            if error.kind != "request_deadline":
                raise
            details = {"stage": name, "code": error.kind, "message": str(error)}
            result = {**state, **fields, "status": "error", "error": details}
            steps = list(result.get("steps", []))
            output = {"status": "error", "error": details}
            # 执行后超时保留原节点输出；执行前超时也补一条未继续执行的记录。
            if steps and steps[-1]["name"] == name:
                steps[-1] = {**steps[-1], "output": {**steps[-1]["output"], **output}}
            else:
                steps.append({"name": name, "input": {k: v for k, v in state.items() if k != "steps"},
                              "output": output})
            return {**result, "steps": steps}
        finally:
            _current_stage.reset(token)

    return run


def claim_retry(stage: str, error: dict) -> bool:
    """
    为参数修复或工具重试申请本轮唯一的共享额度。

    Args:
        stage (str): 申请阶段，route 表示参数修复，query 表示工具重试。
        error (dict): 必须包含 code 和 message，描述触发重试的原始错误。

    Returns:
        bool: 获得额度时为真，无请求上下文、已到期或额度已用完时为假。

    本函数先检查剩余时间，再分配额度，不执行重试；申请方先判断错误是否可重试。
    分配会追加 retry_events，即使后续被模型调用上限拦截也不返还。
    """
    budget = _current_budget.get(None)
    if budget is None or budget.retry_events:
        return False
    try:
        budget.remaining(stage)
    except ModelClientError:
        # 外层节点随后返回总超时错误；此处不分配重试，不掩盖已有尝试记录。
        return False
    # 只有准备执行额外尝试时才占用，不因重试成功或失败而返还。
    budget.retry_events.append({"stage": stage, "code": error["code"],
                                "message": error["message"]})
    return True


def query_with_retry(state: dict, operation: Callable) -> dict:
    """
    执行只读查询，仅对暂时性系统错误申请一次共享重试。

    Args:
        state (dict): 已校验的回放与时刻参数。各次尝试传入同一状态，
            operation 不应改写其中的查询条件。
        operation (Callable): 接收 state 并返回字典的单次只读查询函数，
            支持直接抛出异常或在返回字典中用 error 表示失败。

    Returns:
        dict: 保留最后一次查询结果或 error，追加 query_attempts 列表。
            列表每项含 error 和 tool_calls，成功时 error 为 None，最多两项。
            查询函数抛异常前尚未返回的内部结果无法在此恢复。

    处理 OSError、ValueError、KeyError 和 RuntimeError；只有白名单中的
    暂时性系统错误可申请重试，其余直接返回。未列出的异常继续向上传递。
    """
    attempts = []
    # 此层是 T08 唯一的查询重试所有者，不调用 T04 的 request_tool 循环。
    # 两次是首次尝试加一次重试；是否允许第二次仍由共享额度决定。
    for _ in range(2):
        try:
            # 首次及重试前分别检查，避免额度已分配但随后到期仍执行查询。
            check_deadline("query")
            fields = operation(state)
        except (OSError, ValueError, KeyError, RuntimeError) as error:
            details = {"stage": "query", "code": getattr(error, "code", getattr(error, "kind", type(error).__name__)),
                       "message": str(error)}
            if isinstance(error, ReplayQueryError):
                details["available_game_loops"] = error.available_game_loops
            fields = {"status": "error", "error": details}
        # 兼容固定图 Runnable 已转换的错误，以及此处捕获异常生成的错误。
        issue = fields.get("error")
        attempts.append({"error": issue, "tool_calls": fields.get("tool_calls", [])})
        # 缺文件、数据冲突、未知回放和不可查时刻均不可通过重试解决。
        # 不重新生成工具参数，也不把用户指定时刻替换成其他采样点。
        transient = issue and issue["code"] in {
            "TimeoutError", "ConnectionError", "BlockingIOError", "InterruptedError", "OSError"}
        # 短路顺序很重要：成功、不可恢复错误或已执行第二次时，都不申请额度。
        # 不能先申请再判断，否则正常查询也会消耗本轮唯一的重试机会。
        if not transient or len(attempts) == 2 or not claim_retry("query", issue):
            return {**fields, "query_attempts": attempts}


def counted_client(client: Callable) -> Callable:
    """
    包装模型客户端，使其使用当前请求的共享额度。

    Args:
        client (Callable): 路由或回答使用的实际客户端。

    Returns:
        Callable: 提示输入与响应格式不变的计数客户端。

    必须在 scoped_graph 建立的请求上下文内调用；离开该上下文单独使用
    会抛出 LookupError，避免遗漏额度管理时静默执行模型请求。
    """
    def invoke(prompt: str) -> dict:
        """
        从当前请求上下文取得额度后调用模型。

        Args:
            prompt (str): 实际模型提示。

        Returns:
            dict: 原始客户端结果。
        """
        return _current_budget.get().call(client, prompt)

    return invoke


def scoped_graph(graph, limit: int, timeout_seconds: float = 60.0):
    """
    为每次同步 invoke 创建独立调用、重试和时间额度，并附加执行快照。

    Args:
        graph (CompiledStateGraph): 已注入计数客户端的图。
        limit (int): 模型调用上限，必须是 1 至 6 的整数。
        timeout_seconds (float): 每轮从进入图到结束的时间预算，必须为有限正数。

    Returns:
        RunnableLambda: 接收状态字典的同步图入口。每次 invoke 独立创建
            调用及重试额度，图正常返回后附加 execution 快照。

    Raises:
        ValueError: 调用上限无效，或整轮时间预算不是有限正数。
    """
    from langchain_core.runnables import RunnableLambda

    if type(limit) is not int or not 1 <= limit <= 6:
        raise ValueError("模型调用上限必须是 1 至 6 的整数。")
    if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds) or timeout_seconds <= 0):
        raise ValueError("整轮时间预算必须是大于 0 的有限秒数。")

    def invoke(state: dict, config) -> dict:
        """
        执行一轮图并在退出时恢复上下文，避免额度泄漏至下一轮。

        Args:
            state (dict): 本轮图输入。
            config (RunnableConfig): LangChain 传入的执行配置。

        Returns:
            dict: 图结果及 execution 计数记录。
        """
        budget = ModelCallBudget(limit=limit, timeout_seconds=timeout_seconds)
        # token 保存进入前的上下文，用于退出后恢复；不把旧轮对象留给下一轮。
        token = _current_budget.set(budget)
        try:
            result = graph.invoke(state, config=config)
            return {**result, "execution": budget.snapshot()}
        finally:
            # 即使出现图未捕获的异常也恢复上下文；该异常仍向上传递。
            _current_budget.reset(token)

    return RunnableLambda(invoke)
