"""
通过可控单调时钟验证整轮超时，无需睡眠、模型服务或实际 HTTP 请求。

检查超时后的停止阶段、证据保留、重试与模型计数，以及下一轮重新计时。
"""

import json
from unittest import TestCase
from unittest.mock import Mock, patch

from src.context import SessionStore
from src.execution import ModelCallBudget, request_timeout
from src.graph import build_graph, invoke_session
from src.model.model_client import ModelClientError


class DeadlineTests(TestCase):
    """
    模拟时间推进，稳定复现各阶段到期，避免依赖电脑速度或随机等待。
    """

    def setUp(self):
        """
        初始化虚拟时间、解释路线及模型响应；每项测试使用独立时钟。
        """
        self.now = 0.0
        clock = patch("src.execution.monotonic", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.route = {"route": "explanation", "replay_id": None,
                      "sample_ordinal": None, "game_loop": None, "metric": "minerals_current"}
        self.response = {"response": {"answer": json.dumps(self.route)}}
        self.router = Mock(return_value=self.response)
        self.generate = Mock(return_value={"response": {"answer": "当前可用矿量。"}})
        self.search = Mock(return_value=[])
        self.question = "当前矿量是什么意思？"

    def test_normal_execution_records_time_budget(self):
        """
        正常完成时记录总预算、已耗时间和剩余时间，不误标为超时。
        """
        result = build_graph(self.search, self.generate, router=self.router).invoke({"question": self.question})
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["execution"]["time_budget"], {
            "timeout_seconds": 60.0, "elapsed_seconds": 0.0,
            "remaining_seconds": 60.0, "stop_stage": None})

    def test_route_expiry_stops_retrieval_and_answer(self):
        """
        路由返回后发现到期，保留响应并阻止检索及回答。
        """
        def route(prompt):
            """
            模拟路由耗时两秒后返回合法响应。

            Args:
                prompt (str): 路由提示，本测试不修改其内容。

            Returns:
                dict: 合法的解释路线响应。
            """
            self.now = 2.0
            return self.response

        self.router.side_effect = route
        result = build_graph(self.search, self.generate, router=self.router,
                             request_timeout_seconds=1).invoke({"question": self.question})
        self.assertEqual(result["error"]["code"], "request_deadline")
        self.assertEqual(result["execution"]["time_budget"]["stop_stage"], "route")
        self.assertEqual(result["execution"]["time_budget"]["remaining_seconds"], 0)
        self.assertIn("route_response", result)
        self.search.assert_not_called()
        self.generate.assert_not_called()

    def test_query_expiry_keeps_returned_evidence(self):
        """
        查询返回后到期时保留已取得的工具证据，不进入回答。
        """
        self.router.return_value = {"response": {"answer": json.dumps({
            **self.route, "route": "numeric", "replay_id": "A", "sample_ordinal": 2})}}

        def query(state):
            """
            模拟一次只读查询耗时并返回可识别的证据。

            Args:
                state (dict): 已校验的数值查询参数。

            Returns:
                dict: 用于确认超时后仍保留数据的工具结果。
            """
            self.now = 2.0
            return {"tool_result": {"game_loop": 160, "players": []}, "game_loop": 160}

        with patch("src.routing.query_stats", side_effect=query):
            result = build_graph(self.search, self.generate, router=self.router,
                                 request_timeout_seconds=1).invoke({
                                     "question": "回放 A 的第二个采样点，当前矿量是多少？"})
        self.assertEqual(result["error"]["code"], "request_deadline")
        self.assertEqual(result["tool_result"]["game_loop"], 160)
        self.assertEqual(result["execution"]["time_budget"]["stop_stage"], "query")
        self.generate.assert_not_called()

    def test_retrieval_expiry_keeps_notes_without_generation(self):
        """
        检索结束后到期，保留返回片段但不调用回答模型。
        """
        def search(question):
            """
            模拟耗时检索返回一个可识别片段。

            Args:
                question (str): 检索问题。

            Returns:
                list[dict]: 只用于验证保留行为的片段列表。
            """
            self.now = 2.0
            return [{"id": "K01"}]

        self.search.side_effect = search
        result = build_graph(self.search, self.generate, router=self.router,
                             request_timeout_seconds=1).invoke({"question": self.question})
        self.assertEqual(result["error"]["code"], "request_deadline")
        self.assertEqual(result["notes"], [{"id": "K01"}])
        self.assertEqual(result["execution"]["time_budget"]["stop_stage"], "retrieval")
        self.generate.assert_not_called()

    def test_expiry_prevents_parameter_repair(self):
        """
        非法路由返回时已到期，不再申请重试或发送修复请求。
        """
        def invalid_route(prompt):
            """
            推进时间后返回非法模型输出。

            Args:
                prompt (str): 原路由提示。

            Returns:
                dict: 无法解析为 JSON 的模型输出。
            """
            self.now = 2.0
            return {"response": {"answer": "不是 JSON"}}

        self.router.side_effect = invalid_route
        result = build_graph(self.search, self.generate, router=self.router,
                             request_timeout_seconds=1).invoke({"question": self.question})
        self.assertEqual(result["error"]["code"], "request_deadline")
        self.assertEqual(result["execution"]["retries_used"], 0)
        self.assertEqual(len(result["route_attempts"]), 1)
        self.router.assert_called_once()

    def test_expiry_prevents_query_retry(self):
        """
        暂时性查询错误发生时已经到期，不再执行第二次查询。
        """
        self.router.return_value = {"response": {"answer": json.dumps({
            **self.route, "route": "numeric", "replay_id": "A", "sample_ordinal": 2})}}

        def query(state):
            """
            时间到期后抛出可重试的工具错误。

            Args:
                state (dict): 查询参数，本测试保持不变。

            Raises:
                TimeoutError: 模拟底层查询超时。
            """
            self.now = 2.0
            raise TimeoutError("模拟查询超时。")

        with patch("src.routing.query_stats", side_effect=query) as client:
            result = build_graph(self.search, self.generate, router=self.router,
                                 request_timeout_seconds=1).invoke({
                                     "question": "回放 A 的第二个采样点，当前矿量是多少？"})
        self.assertEqual(result["error"]["code"], "request_deadline")
        self.assertEqual(result["execution"]["retries_used"], 0)
        self.assertEqual(len(result["query_attempts"]), 1)
        client.assert_called_once()
        self.generate.assert_not_called()

    def test_expired_budget_never_enters_model_client(self):
        """
        发送前已到期时，调用次数保持零且客户端不执行。
        """
        budget = ModelCallBudget(timeout_seconds=1)
        self.now = 1.0
        client = Mock()
        with self.assertRaises(ModelClientError) as error:
            budget.call(client, "提示")
        self.assertEqual(error.exception.kind, "request_deadline")
        self.assertEqual(budget.used, 0)
        client.assert_not_called()

    def test_http_wait_uses_remaining_time(self):
        """
        模拟客户端读取等待设置，确认第二次请求只获得剩余秒数。
        """
        waits = []

        def route(prompt):
            """
            记录首次 HTTP 等待上限并模拟路由耗时。

            Args:
                prompt (str): 路由提示。

            Returns:
                dict: 合法路由响应。
            """
            waits.append(request_timeout(30))
            self.now = 0.4
            return self.response

        def answer(prompt):
            """
            记录回答阶段所能使用的等待时间。

            Args:
                prompt (str): 回答提示。

            Returns:
                dict: 模拟最终回答。
            """
            waits.append(request_timeout(30))
            return {"response": {"answer": "模拟回答"}}

        result = build_graph(self.search, answer, router=route,
                             request_timeout_seconds=1).invoke({"question": self.question})
        self.assertEqual(result["status"], "ok")
        self.assertEqual(waits[0], 1)
        self.assertAlmostEqual(waits[1], 0.6)
        self.assertEqual(request_timeout(30), 30)  # 退出图后不向其他调用泄漏限制。

    def test_answer_expiry_is_not_saved_as_successful_history(self):
        """
        已返回但超过期限的回答保留为证据，会话历史记录超时原因。
        """
        def answer(prompt):
            """
            在期限后返回回答，以验证客户端无法撤回已完成生成。

            Args:
                prompt (str): 回答提示。

            Returns:
                dict: 超过期限才返回的模拟回答。
            """
            self.now = 2.0
            return {"response": {"answer": "不应作为成功结果的回答"}}

        store = SessionStore()
        sid = store.create().session_id
        result = invoke_session(build_graph(self.search, answer, router=self.router,
                                            request_timeout_seconds=1), store, sid, self.question)
        self.assertEqual(result["error"]["code"], "request_deadline")
        self.assertIn("response", result)
        self.assertEqual(result["execution"]["time_budget"]["stop_stage"], "answer")
        self.assertNotIn("不应作为成功", str(result["session_after"]["messages"]))

    def test_next_turn_has_fresh_deadline(self):
        """
        首轮到期后，同一图下一轮重新计算开始时间并正常执行。
        """
        def route(prompt):
            """
            只让第一次路由消耗两秒，后续路由不推进虚拟时间。

            Args:
                prompt (str): 路由提示。

            Returns:
                dict: 合法的路由响应。
            """
            if self.router.call_count == 1:
                self.now = 2.0
            return self.response

        self.router.side_effect = route
        graph = build_graph(self.search, self.generate, router=self.router, request_timeout_seconds=1)
        first = graph.invoke({"question": self.question})
        second = graph.invoke({"question": self.question})
        self.assertEqual(first["error"]["code"], "request_deadline")
        self.assertEqual(second["status"], "ok")
        self.assertEqual(second["execution"]["time_budget"]["remaining_seconds"], 1)

    def test_invalid_total_time_is_rejected(self):
        """
        拒绝零、负数、无穷、非数值、布尔值及 NaN 的整轮预算。
        """
        for timeout in (0, -1, float("inf"), float("nan"), True, "60"):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                build_graph(self.search, self.generate, router=self.router, request_timeout_seconds=timeout)
