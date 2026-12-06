"""
验证参数修复和工具查询共享一次重试额度，且不绕过模型调用上限。

模型响应与故障由 Mock、patch 控制；正常结果读取回放 A 的真实导出数据。
测试不启动模型服务，也不评价真实模型回答质量。
"""

import json
from unittest import TestCase
from unittest.mock import Mock, patch

from src.chain import query_stats
from src.graph import build_graph
from src.tools import ReplayQueryError


class GraphRetryTests(TestCase):
    """
    检查重试归属、调用计数、失败留痕及不可恢复错误的停止边界。
    """

    def setUp(self):
        """
        为每项测试重建独立的路由、回答与查询数据，避免调用记录跨测试累积。

        self.valid 与 self.invalid 作为合法和非法模型响应；self.result
        通过真实 query_stats 取得，后续故障测试只替换查询的失败过程。
        """
        self.question = "回放 A 的第二个采样点，当前矿量是多少？"
        self.target = {"route": "numeric", "replay_id": "A", "sample_ordinal": 2,
                       "game_loop": None, "metric": "minerals_current"}
        self.valid = {"response": {"answer": json.dumps(self.target)}}
        self.invalid = {"response": {"answer": "不是 JSON"}}
        # 分开模拟路由与回答，核对修复使用路由模型而非回答模型。
        self.router = Mock(return_value=self.valid)
        self.generate = Mock(return_value={"response": {"answer": "答案：35、40。"}})
        self.search = Mock()
        self.result = query_stats(self.target)

    def test_parameter_repair_succeeds_and_counts_model_call(self):
        """
        一次修复后正常回答，保留错误和修复提示，模型共调用三次。
        """
        # 按调用顺序返回响应，稳定复现首次错误、修复成功的过程。
        self.router.side_effect = [self.invalid, self.valid]
        result = build_graph(self.search, self.generate, router=self.router).invoke({"question": self.question})
        self.assertEqual(result["status"], "ok")
        # 三次分别为首次路由、参数修复、最终回答，工具查询不计入。
        self.assertEqual(result["execution"]["model_calls_used"], 3)
        self.assertEqual(result["execution"]["retries_used"], 1)
        self.assertEqual(result["execution"]["retry_events"][0]["stage"], "route")
        self.assertEqual(len(result["route_attempts"]), 2)
        self.assertEqual(result["route_attempts"][0]["error"]["code"], "invalid_route")
        self.assertIn("校验错误：", self.router.call_args.args[0])
        self.assertEqual(result["tool_result"]["game_loop"], 160)

    def test_invalid_repair_stops_after_two_route_calls(self):
        """
        首次和修复均非法时停止，不出现第三次修复或回答。
        """
        # 持续返回非法文本，确认程序不会无限请求直到碰巧成功。
        self.router.return_value = self.invalid
        result = build_graph(self.search, self.generate, router=self.router).invoke({"question": self.question})
        self.assertEqual(result["error"]["code"], "invalid_route")
        self.assertEqual(self.router.call_count, 2)
        self.assertEqual(result["execution"]["retries_used"], 1)
        self.generate.assert_not_called()

    def test_missing_condition_does_not_use_retry(self):
        """
        合法缺回放直接澄清，不消耗重试或生成猜测参数。
        """
        self.router.return_value = {"response": {"answer": json.dumps({**self.target, "replay_id": None})}}
        result = build_graph(self.search, self.generate, router=self.router).invoke({
            "question": "第二个采样点，当前矿量是多少？"})
        self.assertEqual(result["status"], "clarify")
        self.assertEqual(result["execution"]["retries_used"], 0)
        self.router.assert_called_once()
        self.generate.assert_not_called()

    def test_parameter_repair_leaves_no_retry_for_query(self):
        """
        参数修复已用一次后，查询超时立即停止，不再独立重试工具。
        """
        self.router.side_effect = [self.invalid, self.valid]
        # 替换查询实际使用的模块名称，注入故障不会改写原始回放。
        with patch("src.routing.query_stats", side_effect=TimeoutError("模拟查询超时。")) as query:
            result = build_graph(self.search, self.generate, router=self.router).invoke({"question": self.question})
        query.assert_called_once()
        self.assertEqual(result["error"]["code"], "TimeoutError")
        self.assertEqual(result["execution"]["retries_used"], 1)
        self.assertEqual(len(result["query_attempts"]), 1)
        self.generate.assert_not_called()

    def test_query_retry_succeeds_with_same_target(self):
        """
        暂时性查询失败后重试同一参数，工具重试本身不增加模型计数。
        """
        with patch("src.routing.query_stats", side_effect=[TimeoutError("模拟超时。"), self.result]) as query:
            result = build_graph(self.search, self.generate, router=self.router).invoke({"question": self.question})
        self.assertEqual(result["status"], "ok")
        self.assertEqual(query.call_count, 2)
        # 比较实际参数，确认重试没有切换回放或改查其他时刻。
        self.assertEqual(query.call_args_list[0], query.call_args_list[1])
        self.assertEqual(result["execution"]["model_calls_used"], 2)
        self.assertEqual(result["execution"]["retry_events"][0]["stage"], "query")
        self.assertEqual(len(result["query_attempts"]), 2)
        self.assertEqual(result["query_attempts"][0]["error"]["code"], "TimeoutError")
        self.assertIsNone(result["query_attempts"][1]["error"])

    def test_second_query_failure_stops_without_answer(self):
        """
        查询连续失败只执行两次，保留两次错误且不调用回答模型。
        """
        with patch("src.routing.query_stats", side_effect=TimeoutError("模拟超时。")) as query:
            result = build_graph(self.search, self.generate, router=self.router).invoke({"question": self.question})
        self.assertEqual(query.call_count, 2)
        self.assertEqual(len(result["query_attempts"]), 2)
        self.assertEqual(result["execution"]["retries_used"], 1)
        self.generate.assert_not_called()

    def test_unavailable_time_and_invalid_data_are_not_retried(self):
        """
        不可查时刻、数据冲突和缺文件不重试，并保留可选时刻。
        """
        # 这些错误重复执行也无法解决，应保留原原因而不占用重试。
        for error in (ReplayQueryError("unavailable_frame", "时刻不可查。", available_game_loops=[160]),
                      ReplayQueryError("invalid_data", "数据冲突。"), FileNotFoundError("缺文件。")):
            with self.subTest(error=type(error).__name__), patch("src.routing.query_stats", side_effect=error) as query:
                result = build_graph(self.search, self.generate, router=self.router).invoke({"question": self.question})
                query.assert_called_once()
                self.assertEqual(result["execution"]["retries_used"], 0)
                if isinstance(error, ReplayQueryError):
                    self.assertEqual(result["error"]["available_game_loops"], error.available_game_loops)
        self.generate.assert_not_called()

    def test_repair_cannot_bypass_model_call_limit(self):
        """
        模型额度仅一次时，参数修复在发送前被调用上限拦截。
        """
        self.router.return_value = self.invalid
        result = build_graph(self.search, self.generate, router=self.router, max_model_calls=1).invoke({
            "question": self.question})
        self.assertEqual(result["error"]["code"], "model_call_limit")
        self.assertEqual(result["execution"]["model_calls_used"], 1)
        self.router.assert_called_once()
        self.generate.assert_not_called()

    def test_each_turn_has_a_new_retry_allowance(self):
        """
        同一图两轮分别修复一次，重试额度不会跨轮继承。
        """
        # 同一图执行两轮，各轮分别获得一次修复机会。
        self.router.side_effect = [self.invalid, self.valid, self.invalid, self.valid]
        graph = build_graph(self.search, self.generate, router=self.router)
        for _ in range(2):
            result = graph.invoke({"question": self.question})
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["execution"]["retries_used"], 1)
            self.assertEqual(result["execution"]["model_calls_used"], 3)

    def test_fixed_graph_also_uses_shared_query_retry(self):
        """
        固定混合路径重试暂时性查询错误后继续，避免只有三路线接入限制。
        """
        # 只替换元数据读取，第二次提供可查点列表；get_stats 仍读真实统计。
        # 本例仅断言查询恢复和重试计数，模拟回答未保证通过混合题来源校验，
        # 因此不要求整轮状态为 ok。
        with patch("src.chain.get_replay_info", side_effect=[TimeoutError("模拟超时。"),
                                                           {"available_game_loops": [0, 160]}]):
            result = build_graph(Mock(return_value=[]), self.generate).invoke({"question": self.question})
        self.assertEqual(result["execution"]["retries_used"], 1)
        self.assertEqual(len(result["query_attempts"]), 2)
        self.assertEqual(result["tool_result"]["game_loop"], 160)
