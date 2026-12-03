"""
为一次图请求统一统计模型调用，并在调用额度耗尽时阻止发送请求。
"""

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass

from src.model.model_client import ModelClientError


@dataclass
class ModelCallBudget:
    """
    保存单次请求的调用额度，路由和回答共享同一实例。

    Args:
        limit (int): 本次请求允许的调用次数，范围为 1 至 6。
        used (int): 已发起的调用次数，正常从零开始。
        stop_reason (str | None): 因额度耗尽而停止时的错误编号。
    """

    limit: int = 6
    used: int = 0
    stop_reason: str | None = None

    def call(self, client: Callable, prompt: str) -> dict:
        """
        先检查额度并计数，再执行模型客户端。

        Args:
            client (Callable): 实际模型客户端，不应在内部自动重试。
            prompt (str): 将发送给模型的提示。

        Returns:
            dict: 客户端返回的原始结果。

        Raises:
            ModelClientError: 额度耗尽时抛出，客户端不会被调用。
        """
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
            dict: 调用上限、已用次数及额度停止原因。
        """
        return {"model_call_limit": self.limit, "model_calls_used": self.used,
                "stop_reason": self.stop_reason}


# 每次 invoke 有独立上下文，避免图复用或不同会话之间累加调用次数。
_current_budget: ContextVar[ModelCallBudget] = ContextVar("model_call_budget")


def counted_client(client: Callable) -> Callable:
    """
    包装模型客户端，使其使用当前请求的共享额度。

    Args:
        client (Callable): 路由或回答使用的实际客户端。

    Returns:
        Callable: 提示输入与响应格式不变的计数客户端。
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


def scoped_graph(graph, limit: int):
    """
    为图的每次同步 invoke 创建额度，并将最终计数附在返回状态中。

    Args:
        graph (CompiledStateGraph): 已注入计数客户端的图。
        limit (int): 模型调用上限，必须是 1 至 6 的整数。

    Returns:
        RunnableLambda: 可复用的同步图入口，每次调用独立计数。

    Raises:
        ValueError: 上限不是整数或超出允许范围。
    """
    from langchain_core.runnables import RunnableLambda

    if type(limit) is not int or not 1 <= limit <= 6:
        raise ValueError("模型调用上限必须是 1 至 6 的整数。")

    def invoke(state: dict, config) -> dict:
        """
        执行一轮图并在退出时恢复上下文，避免额度泄漏至下一轮。

        Args:
            state (dict): 本轮图输入。
            config (RunnableConfig): LangChain 传入的执行配置。

        Returns:
            dict: 图结果及 execution 计数记录。
        """
        budget = ModelCallBudget(limit=limit)
        token = _current_budget.set(budget)
        try:
            result = graph.invoke(state, config=config)
            return {**result, "execution": budget.snapshot()}
        finally:
            _current_budget.reset(token)

    return RunnableLambda(invoke)
