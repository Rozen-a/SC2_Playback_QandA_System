"""
汇总 T08 自动测试与已保存的真实联调记录，生成可追溯的阶段验收 JSON。

不调用模型服务、不重建索引、不修改历史记录。真实日志验证既有联调证据，
当前自动测试验证现有代码；超时、额度耗尽和重试故障不冒充真实模型场景。
支持从仓库根目录以模块运行，也支持在 IDE 中直接运行本文件。
"""

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
# IDE 直接运行时默认只加入 tests 路径，需显式定位项目以导入 src。
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.chain import check_answer_sources
from src.tools import get_stats


# 固定使用已有复核通过的记录，不扫描目录自动选取最有利的一次运行。
RECORDS = {
    "numeric": "graph_20261125T190705563816Z.json",
    "explanation": "graph_20261125T190720926169Z.json",
    "mixed": "graph_20261125T190744507862Z.json",
    "resume_replay": "graph_20261126T092342662653Z.json",
    "resume_time": "graph_20261126T091345983069Z.json",
    "cancel": "graph_20261126T091429980635Z.json",
    "default_deadline": "graph_20261206T170246214601Z.json",
    "short_deadline": "graph_20261206T170305784974Z.json",
}
PATHS = {
    "numeric": ["route", "query", "assembly", "answer", "finish"],
    "explanation": ["route", "retrieval", "assembly", "answer", "finish"],
    "mixed": ["route", "query", "retrieval", "assembly", "answer", "finish"],
}
REQUIRED_MODULES = ("test_graph", "test_graph_sessions", "test_execution",
                    "test_graph_retries", "test_deadline")


def file_hash(path: Path) -> str:
    """
    计算输入文件的 SHA-256，关联本次验收实际读取的内容。

    Args:
        path (Path): 已存在的代码、配置或运行记录文件。

    Returns:
        str: 小写十六进制校验值。
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_ids(suite: unittest.TestSuite) -> list[str]:
    """
    在执行前展开测试编号，避免 TestSuite 执行后清理影响取证。

    Args:
        suite (unittest.TestSuite): unittest 发现的测试集合。

    Returns:
        list[str]: 模块、类及方法构成的完整测试编号。
    """
    ids = []
    for item in suite:
        ids.extend(test_ids(item) if isinstance(item, unittest.TestSuite) else [item.id()])
    return ids


def verify_tests() -> dict:
    """
    执行当前全部回归测试，核对 T08 核心测试模块确实被发现且无跳过。

    Returns:
        dict: 成功状态、发现及执行数量、测试编号、失败、错误和跳过详情。
    """
    loader = unittest.TestLoader()
    # 与常规 discover -s tests 一致，不要求 tests 必须带有 __init__.py。
    suite = loader.discover(str(ROOT / "tests"))
    ids = test_ids(suite)
    # 不硬编码总数为 72，后续新增测试仍可验收；核心模块缺失不能当作通过。
    modules = {name: sum(name in identifier.split(".") for identifier in ids)
               for name in REQUIRED_MODULES}
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return {
        "passed": result.wasSuccessful() and not result.skipped
                  and result.testsRun == len(ids) and all(modules.values()) and not loader.errors,
        "discovered": len(ids), "tests_run": result.testsRun,
        "required_modules": modules, "test_ids": ids,
        "failures": [{"test": str(test), "traceback": trace} for test, trace in result.failures],
        "errors": [{"test": str(test), "traceback": trace} for test, trace in result.errors],
        "skipped": [{"test": str(test), "reason": reason} for test, reason in result.skipped],
        "loader_errors": loader.errors,
    }


def verify_turn(turn: dict, notes: dict, model: dict) -> dict:
    """
    核对单轮真实日志的路径、原始模型身份及统计和资料证据。

    Args:
        turn (dict): 一轮已保存的真实运行状态。
        notes (dict): 按资料编号索引的当前说明正文。
        model (dict): 当前固定原始模型的配置。

    Returns:
        dict: 逐项布尔检查结果；非成功轮不要求存在最终回答。

    只验证日志可客观核对的事实，不能代替全部回答质量人工评审，
    模型身份字段也不能证明权重文件未被改写。
    """
    status = turn["status"]
    calls = turn["model_calls"]
    checks = {"original_model": all(
        call["result"]["response"].get(key) == model[key]
        for call in calls for key in ("model_id", "revision", "enable_thinking", "max_new_tokens"))}
    if status == "cancelled":
        checks["cancel_no_model"] = not calls and turn["graph_nodes"] == []
        return checks
    checks["model_call_count"] = len(calls) == (2 if status == "ok" else 1)
    if status == "clarify":
        checks["clarify_ends"] = turn["graph_nodes"] == ["route", "finish"]
        return checks
    checks["success"] = status == "ok" and not turn.get("error")
    checks["route_path"] = turn["graph_nodes"] == PATHS[turn["route"]]
    answer = turn["response"]["response"]["answer"]
    evidence = turn["evidence"]
    if turn["route"] in ("numeric", "mixed"):
        # 重新读取当前真实导出数据，不把日志中的答案自身当作标准答案。
        expected = get_stats(turn["replay_id"], turn["game_loop"])
        checks["tool_matches_current_export"] = turn["tool_result"] == expected
        values = [row["stats"][turn["metric"]] for row in expected["players"]]
        indices = [row["source"]["tracker_index"] for row in expected["players"]]
        checks["answer_values_and_tracker"] = all(
            re.search(r"(?<!\d)" + str(value) + r"(?!\d)", answer) is not None
            for value in [*values, *indices])
        if turn["route"] == "mixed":
            records = [{"game_loop": expected["game_loop"], "player_name": row["player_name"],
                        turn["metric"]: row["stats"][turn["metric"]],
                        "tracker_index": row["source"]["tracker_index"]} for row in expected["players"]]
            checks["mixed_records"] = evidence["records"] == records
            checks["mixed_source_format"] = check_answer_sources(answer, evidence) is None
    if turn["route"] in ("explanation", "mixed"):
        retrieved = evidence["notes"]
        checks["notes_match_current_source"] = bool(retrieved) and all(
            note["id"] in notes and all(note[key] == notes[note["id"]][key]
                                        for key in ("text", "source")) for note in retrieved)
        citations = set(re.findall(r"\bK\d+\b", answer))
        expected_note = {"minerals_current": "K01", "vespene_current": "K02"}[turn["metric"]]
        checks["note_citations"] = expected_note in citations and citations <= {n["id"] for n in retrieved}
    return checks


def verify_record(label: str, filename: str, notes: dict, model: dict) -> dict:
    """
    读取一个固定真实记录，核对单题、跨轮恢复、取消或时间预算场景。

    Args:
        label (str): RECORDS 中定义的验收场景编号。
        filename (str): results/T08 下的真实 JSON 文件名。
        notes (dict): 当前说明资料索引。
        model (dict): 当前原始模型配置。

    Returns:
        dict: 证据路径和哈希、各轮摘要、逐项检查及场景通过状态。
            文件缺失或内容异常时保存错误，不跳过该场景。
    """
    path = ROOT / "results/T08" / filename
    report = {"path": path.relative_to(ROOT).as_posix(), "kind": "saved_real_run"}
    try:
        report["sha256"] = file_hash(path)
        run = json.loads(path.read_text(encoding="utf-8"))
        turns = run.get("turns", [run])
        checks = {}
        summaries = []
        for index, turn in enumerate(turns):
            checks.update({f"turn_{index + 1}.{name}": value
                           for name, value in verify_turn(turn, notes, model).items()})
            summaries.append({"status": turn["status"], "route": turn.get("route"),
                              "graph_nodes": turn["graph_nodes"], "execution": turn.get("execution"),
                              "model_calls": len(turn["model_calls"]),
                              "answer": turn.get("response", {}).get("response", {}).get("answer")})
        if label in PATHS:
            checks["requested_route"] = len(turns) == 1 and turns[0]["route"] == label
        elif label.startswith("resume_"):
            first, last = turns
            checks["restored_question"] = (first["status"], last["status"]) == ("clarify", "ok")
            checks["pending_saved_then_cleared"] = (
                first["session_after"]["pending_question"] == first["question"]
                and last["session_after"]["pending_question"] is None)
            checks["same_session"] = first["session_after"]["session_id"] == last["session_before"]["session_id"]
            checks["restored_target"] = last["replay_id"] == "A" and last["game_loop"] == 160
            expected_missing = "回放编号" if label == "resume_replay" else "采样点序号或 game_loop"
            checks["correct_missing_condition"] = first["missing_fields"] == [expected_missing]
        elif label == "cancel":
            first, cancelled, last = turns
            checks["cancel_sequence"] = [t["status"] for t in turns] == ["clarify", "cancelled", "ok"]
            checks["cancel_clears_pending"] = (bool(first["session_after"]["pending_question"])
                                              and cancelled["session_after"]["pending_question"] is None
                                              and last["session_before"]["pending_question"] is None)
            checks["new_question_explanation"] = last["route"] == "explanation" and "query" not in last["graph_nodes"]
        else:
            turn = turns[0]
            audit = turn["execution"]
            timing = audit["time_budget"]
            limit = 60 if label == "default_deadline" else 10
            waits = [call["timeout_seconds"] for call in turn["model_calls"]]
            checks["time_budget"] = (timing["timeout_seconds"] == limit
                                      and 0 <= timing["elapsed_seconds"] < limit
                                      and math.isclose(timing["elapsed_seconds"] + timing["remaining_seconds"],
                                                       limit, abs_tol=0.01))
            checks["normal_execution_limits"] = (audit["model_call_limit"] == 6
                and audit["model_calls_used"] == len(waits) == 2 and audit["retry_limit"] == 1
                and audit["retries_used"] == 0 and not audit["retry_events"]
                and audit["stop_reason"] is None and timing["stop_stage"] is None)
            checks["http_wait_bound"] = all(0 < wait <= min(limit, model["service"]["timeout_seconds"])
                                            for wait in waits)
            if label == "short_deadline":
                checks["answer_wait_shrinks"] = waits[1] < waits[0]
        report.update(checks=checks, turns=summaries, passed=bool(checks) and all(checks.values()))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
        report.update(passed=False, error={"type": type(error).__name__, "message": str(error)})
    return report


def build_report() -> dict:
    """
    汇总当前代码的自动测试、固定历史记录及输入文件校验值。

    Returns:
        dict: T08 阶段验收报告，含状态、证据分类、检查结果和验证边界。

    本函数不写文件，可用于检查脚本；真实模型记录仅证明所保存的那次运行，
    不证明当前代码已重新完成全部真实模型联调。
    """
    model = json.loads((ROOT / "configs/model.json").read_text(encoding="utf-8"))
    notes = {note["id"]: note for note in (
        json.loads(line) for line in (ROOT / "knowledge/notes.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip())}
    tests = verify_tests()
    records = {label: verify_record(label, filename, notes, model) for label, filename in RECORDS.items()}
    sources = ["src/graph.py", "src/routing.py", "src/execution.py", "src/graph_cli.py",
               "src/chain.py", "src/context.py", "src/tools.py", "prompts/route_request.txt",
               "configs/model.json", "configs/execution.json", "knowledge/notes.jsonl",
               "docs/fields.md", "data/processed/A_info.json", "data/processed/A_stats_sample.csv"]
    # 保存当前实现与测试源码的哈希，不把旧运行记录标成当前源码的新一次推理。
    sources += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "tests").glob("test*.py"))]
    sources.append("tests/verify_graph_acceptance.py")
    return {
        "stage": "T08", "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "ok" if tests["passed"] and all(record["passed"] for record in records.values()) else "failed",
        "automated_tests": tests, "saved_real_records": records,
        "input_sha256": {name: file_hash(ROOT / name) for name in sources},
        "scope": {"fresh_model_requests": 0, "current_code": "自动测试执行当前实现，模型及故障使用模拟响应。",
                  "historical_runs": "按固定路径核对已有真实日志，不重新执行历史模型请求。",
                  "deadline": "真实日志验证正常完成及剩余等待；超时停止由模拟时钟测试验证。",
                  "quality": "检查路径、数值、来源和已定义断言，不代表所有问题均能回答正确。"},
    }


def main() -> int:
    """
    执行汇总验收并独占创建结果文件，失败时返回非零退出码。

    Returns:
        int: 全部检查通过为 0，检查失败或必要输入无法读取为 1。
    """
    try:
        report = build_report()
    except (OSError, ValueError, KeyError, TypeError, ImportError) as error:
        report = {"stage": "T08", "status": "failed",
                  "error": {"type": type(error).__name__, "message": str(error)}}
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = ROOT / "results/T08" / f"acceptance_{run_id}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(f"T08 {report['status']}，运行记录：{output}")
    return 0 if report["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
