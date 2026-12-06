"""
使用模拟模型验证调用上限、失败计数和逐轮额度隔离。

无需启动模型服务或写入结果文件；计数快照同时核对未触发重试时的默认字段。
"""

import json
from importlib.util import find_spec
from unittest import TestCase, main, skipUnless
from unittest.mock import Mock

from src.execution import ModelCallBudget
from src.graph import build_graph
from src.model.model_client import ModelClientError


class ModelCallBudgetTests(TestCase):
    """
    检查第七次调用被拦截，以及已发起的失败请求仍占用额度。
    """

    def test_seventh_call_is_blocked(self):
        """
        六次调用成功后，第七次被拒且未进入客户端。
        """
        budget = ModelCallBudget()
        client = Mock(return_value={"response": {"answer": "模拟回答"}})
        # 直接验证计数器边界，无需让实际业务流程产生七次调用。
        for _ in range(6):
            budget.call(client, "提示")
        with self.assertRaises(ModelClientError) as caught:
            budget.call(client, "不应发送的提示")
        self.assertEqual(caught.exception.kind, "model_call_limit")
        self.assertEqual(client.call_count, 6)
        self.assertEqual({k: v for k, v in budget.snapshot().items() if k != "time_budget"}, {
            "model_call_limit": 6, "model_calls_used": 6, "stop_reason": "model_call_limit", "retry_limit": 1,
            "retries_used": 0, "retry_events": []})

    def test_failed_request_still_uses_one_call(self):
        """
        客户端超时不返还额度，计数快照也不随下一次调用改变。
        """
        budget = ModelCallBudget()
        client = Mock(side_effect=ModelClientError("timeout", "模拟超时。"))
        # 先取快照再触发失败，验证旧记录不会跟随可变计数对象改变。
        before = budget.snapshot()
        with self.assertRaises(ModelClientError):
            budget.call(client, "提示")
        self.assertEqual(budget.used, 1)
        self.assertEqual(before["model_calls_used"], 0)


@skipUnless(find_spec("langgraph"), "请先安装 langgraph")
class GraphExecutionTests(TestCase):
    """
    验证路由和回答共享额度，图在失败后仍可供下一轮重新执行。
    """

    def setUp(self):
        """
        准备纯解释路线的合法模型响应，避免真实模型与回放依赖。
        """
        self.router = Mock(return_value={"response": {"answer": json.dumps({
            "route": "explanation", "replay_id": None, "sample_ordinal": None,
            "game_loop": None, "metric": "minerals_current"})}})
        self.generate = Mock(return_value={"response": {"answer": "模拟解释"}})
        self.search = Mock(return_value=[])

    def test_default_budget_counts_route_and_answer(self):
        """
        默认上限六次，普通解释问题共用两次且正常完成。
        """
        graph = build_graph(self.search, self.generate, router=self.router)
        result = graph.invoke({"question": "当前矿量是什么意思？"})
        self.assertEqual(result["status"], "ok")
        self.assertEqual({k: v for k, v in result["execution"].items() if k != "time_budget"}, {
            "model_call_limit": 6, "model_calls_used": 2, "stop_reason": None, "retry_limit": 1, "retries_used": 0, "retry_events": []})
        self.router.assert_called_once()
        self.generate.assert_called_once()

    def test_one_call_budget_blocks_answer(self):
        """
        缩小到一次额度，路由用完后回答被拦截，并保留检索及提示。
        """
        # 缩小额度，使普通两次模型调用的路线能够稳定触发超限。
        graph = build_graph(self.search, self.generate, router=self.router, max_model_calls=1)
        result = graph.invoke({"question": "当前矿量是什么意思？"})
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["error"]["code"], "model_call_limit")
        self.assertEqual(result["execution"]["model_calls_used"], 1)
        self.assertEqual(result["execution"]["stop_reason"], "model_call_limit")
        self.assertIn("answer_prompt", result)
        self.assertIn("notes", result)
        self.assertEqual(result["graph_nodes"][-1], "finish")
        self.router.assert_called_once()
        self.generate.assert_not_called()

    def test_reused_graph_has_fresh_budget_each_turn(self):
        """
        同一图连续四轮分别计数为两次，不累计成八次后超限。
        """
        graph = build_graph(self.search, self.generate, router=self.router)
        for _ in range(4):
            result = graph.invoke({"question": "当前矿量是什么意思？"})
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["execution"]["model_calls_used"], 2)
        self.assertEqual(self.router.call_count + self.generate.call_count, 8)

    def test_route_failure_is_counted_and_next_turn_can_run(self):
        """
        首轮连接失败记一次，下一轮使用新额度完成两次调用。
        """
        graph = build_graph(self.search, self.generate, router=self.router)
        response = self.router.return_value
        # 服务超时不属于参数校验错误，不自动修复；第二个响应留给下一轮。
        self.router.side_effect = [ModelClientError("timeout", "模拟超时。"), response]
        first = graph.invoke({"question": "当前矿量是什么意思？"})
        self.assertEqual(first["error"]["code"], "timeout")
        self.assertEqual(first["execution"]["model_calls_used"], 1)
        second = graph.invoke({"question": "当前矿量是什么意思？"})
        self.assertEqual(second["status"], "ok")
        self.assertEqual(second["execution"]["model_calls_used"], 2)

    def test_invalid_limits_are_rejected(self):
        """
        拒绝零、负数、超过六次、布尔值及小数，防止绕过全局上限。
        """
        for limit in (0, -1, 7, True, 1.5):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                build_graph(self.search, self.generate, router=self.router, max_model_calls=limit)


if __name__ == "__main__":
    main(verbosity=2)
