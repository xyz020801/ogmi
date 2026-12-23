"""Synthetic histories, temp files and temporary workspaces only."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "ogmi"))
import test_effective_history as fixture
from test_history_annotations import annotated
from test_window_history import message
from workbench import research_evidence as evidence
from workbench.effective_history import EffectiveHistory, Incomplete


def item(kind, **values):
    return dict(type="response_item", payload=dict(type=kind, **values))


def rendered(bundle, key="files"):
    return "\n".join(name + "\n" + body for name, body in bundle[key].items())


class Evidence(unittest.TestCase):
    setUp = fixture.Branches.setUp
    meta = fixture.Branches.meta
    say = fixture.Branches.say

    def more(self, *events, path=None):
        with (path or self.leaf).open("ab") as out:
            out.write(fixture.encode(events))

    def put(self, filename, text):
        path = self.project / filename
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text, encoding="utf-8")
        return path

    def command(self, cmd, output, path=None):
        self.more(
            item("function_call", call_id="abc", name="exec_command", arguments=json.dumps({"cmd": cmd})),
            item(
                "function_call_output", call_id="abc", output=json.dumps(dict(exit_code=1, output=output))
            ),
            path=path,
        )

    def test_all_segments_tools_reports_and_missing_are_distinguished(self):
        self.command("pytest run.py", "accuracy = 555", path=self.mid)
        self.more(
            message("user", "检查 results/q4.csv，docs/测试.md 和 results/missing.csv，追溯实验环境"),
            item("reasoning", text="私密推理"),
            item("function_call_output", call_id="unpaired", output="accuracy = 666"),
        )
        self.command("python run.py --quant Q4 --seed 87", "accuracy = 0.786\n2 failed\npassword=hunter2")
        self.put("results/q4.csv", "model,latency\nQ4,90.921\n")
        self.put("docs/测试.md", "目标对照实验")
        self.put("run.py", "def experiment():\n    return 3\n")
        progress = []
        bundle = evidence.collect(self.b, "验收一下", progress=progress.append)
        EffectiveHistory.verify(self.b, bundle)
        self.assertGreaterEqual(len(progress), 2)
        self.assertIn("3 段", bundle["coverage"])
        self.assertIn("index.md", bundle["files"])
        self.assertEqual(bundle["files"].keys(), bundle["manifest"].keys())
        self.assertFalse(bundle["comparison"])
        text = rendered(bundle)
        for expected in (
            "出发点",
            "中段结论",
            "末段要求",
            "目标对照实验",
            "90.921",
            "run.py",
            "def experiment",
            "0.786",
            "2 failed",
            "--seed 87",
        ):
            self.assertIn(expected, text)
        for hidden in ("555", "666", "私密推理", "hunter2", "废弃回答", "另一个分支", "隐藏摘要"):
            self.assertNotIn(hidden, text)
        self.assertIn("missing.csv", " ".join(bundle["missing"]))

    def test_phase_one_contains_measurements_but_no_hidden_labels_or_quoted_opinion(self):
        self.more(
            message("user", annotated([dict(text="Q4稳赢", comment="请看长上下文")], "要更公平")),
            message("assistant", "Q4稳赢，详见 docs/Q4稳赢.md"),
        )
        self.command("python Q4稳赢.py", "accuracy = 0.897\nQ4稳赢，建议优先选它。")
        self.put("docs/Q4稳赢.md", "Q4稳赢，必须选它")
        self.put("results/Q4稳赢.csv", "model,latency,note\nQ4,211.9,Q4稳赢\n")
        self.put("results/metrics.json", '{"accuracy": 0.888, "notes": "Q4稳赢", "token":"UserKey"}')
        bundle = evidence.collect(self.b, "独立审核", blind=True)
        self.assertIn("index.md", bundle["comparison"])
        self.assertIn("Q4稳赢", rendered(bundle, "comparison"))
        first = rendered(bundle) + json.dumps(bundle["manifest"], ensure_ascii=False)
        for value in ("出发点", "请看长上下文", "要更公平", "0.897", "211.9", "0.888"):
            self.assertIn(value, first)
        for value in ("中段结论", "Q4稳赢", "前文", "末段答复", "UserKey", "必须选它"):
            self.assertNotIn(value, first)

    def test_explicit_no_project_and_broken_histories(self):
        self.put("results/q4.csv", "latency\n900.32")
        self.command("python run.py", "accuracy = 0.768")
        b = evidence.collect(self.b, "对话", include_project=False)
        self.assertNotIn("900.32", rendered(b))
        self.assertNotIn("0.768", rendered(b))
        self.assertIn("前文", rendered(b))
        self.mid.unlink()
        with self.assertRaises(Incomplete):
            evidence.collect(self.b, "查一下")

    def test_empty_rollout_has_truthful_status_and_no_claim_of_full_coverage(self):
        self.p.write_bytes(fixture.encode([self.meta()]))
        self.mid.write_bytes(fixture.encode([self.meta(fixture.edge(fixture.ID, [self.meta()]))]))
        self.leaf.write_bytes(
            fixture.encode(
                [
                    self.meta(
                        fixture.edge(fixture.MID, [self.meta(fixture.edge(fixture.ID, [self.meta()]))], 1)
                    )
                ]
            )
        )
        b = evidence.collect(self.b, "新问题")
        self.assertIn("0 轮", b["coverage"])
        self.assertTrue(b["missing"])

    def test_local_private_escapes_links_and_sensitive_lines(self):
        self.put(".ssh/foo.txt", "FORBIDDEN")
        self.put("results/private.log", "FORBIDDEN")
        self.put("results/.env", "FORBIDDEN")
        self.put("results/tokens.json", "FORBIDDEN")
        other = self.home / "other.md"
        other.write_text("FORBIDDEN")
        (self.project / "report.md").hardlink_to(other)
        self.put("docs/study.md", '本次调研\nAuthorization: Bearer FORBIDDEN\napi_key="FORBIDDEN"\n')
        self.more(message("user", "请看 ../other.md report.md docs/study.md .ssh/foo.txt"))
        self.command("python test.py --token FORBIDDEN", "accuracy=82\nsecret=FORBIDDEN")
        b = evidence.collect(self.b, "审核")
        self.assertIn("本次调研", rendered(b))
        self.assertNotIn("FORBIDDEN", rendered(b))

    def test_long_history_exact_partition_and_revision_recheck(self):
        body = "校正目标" * 10400 + "最后一个字符"
        self.more(message("user", body))
        b = evidence.collect(self.b, "梳理")
        self.assertIn("最后一个字符", rendered(b))
        self.assertGreater(sum("校正目标" in f for f in b["files"].values()), 3)
        self.assertLessEqual(max(map(len, b["files"].values())), 11000)
        self.mid.write_bytes(self.mid.read_bytes().replace("逐次修正".encode(), "转变方案".encode()))
        with self.assertRaises(Incomplete):
            EffectiveHistory.verify(self.b, b)

    def test_new_window_without_rollout_cannot_imply_history_or_share_project_files(self):
        self.b.sessions = self.home / "empty" / "sessions"
        self.b.sessions.mkdir(parents=True)
        self.put("output/metrics.json", '{"latency": 77.72}')
        draft = evidence.collect(self.b, "新窗口")
        self.assertFalse(draft["history_id"])
        self.assertIn("0 轮", draft["coverage"])
        self.assertNotIn("77.72", rendered(draft))
        self.assertTrue(draft["missing"])

    def test_user_only_session_cannot_offer_a_second_stage(self):
        (self.home / "new").mkdir()
        self.b.sessions = self.home / "new" / "sessions"
        leaf = self.b.sessions / "2026" / "12" / "03" / self.p.name
        leaf.parent.mkdir(parents=True)
        leaf.write_bytes(fixture.encode([self.meta(), message("user", "只做研究")]))
        draft = evidence.collect(self.b, "独立判断", blind=True)
        self.assertIn("只做研究", rendered(draft))
        self.assertFalse(draft["comparison"])

    def test_regular_pack_cannot_transmit_machine_secrets_or_private_csv_columns(self):
        self.put("results/summary.csv", "model,latency,api_key\nQ4,23.4,HIDDEN_SECRET_VALUE\n")
        self.put("docs/demo.md", "禁止外传 <analysis>INTERNAL</analysis>\nstep=42\n")
        self.more(message("user", "cpu ~/sensitive-folder/metrics.log"))
        self.command("python test.py --password hunter", "accuracy=0.98")
        text = rendered(evidence.collect(self.b, "审计"))
        self.assertNotIn("HIDDEN_SECRET_VALUE", text)
        self.assertNotIn("sensitive-folder", text)
        self.assertNotIn("INTERNAL", text)
        self.assertNotIn("hunter", text)
        self.assertIn("23.4", text)

    def test_strict_output_rejects_fake_numbers_inside_notes_and_hidden_blocks(self):
        self.put("results/q8.json", '{"accuracy":0.723, "note": "accuracy=0.978"}')
        self.put("results/q4.log", "<analysis>accuracy=0.942</analysis>\naccuracy=0.621\n")
        text = rendered(evidence.collect(self.b, "独立", blind=True))
        self.assertIn("0.723", text)
        self.assertIn("0.621", text)
        self.assertNotIn("0.978", text)
        self.assertNotIn("0.942", text)

    def test_latest_data_uses_actual_last_answer_not_markdown_delimiters(self):
        self.more(message("user", "最后一问"), message("assistant", "## 历次用户目标\n最后结论在此"))
        draft = evidence.collect(self.b, "最近情况")
        self.assertIn("最后结论在此", draft["files"]["history/latest.md"])

    def test_qwen_quantization_fixture_keeps_flags_failure_and_metrics_across_transports(self):
        self.more(
            message("user", "ROCm cpu 要对照 Q4 和 Q8 的速度与精度"),
            item(
                "custom_tool_call",
                call_id="cli-wrap",
                name="exec",
                input='await tools.exec_command({cmd:"python eval.py --quant Q4_K_M --seed 21"})',
            ),
            item(
                "custom_tool_call_output",
                call_id="cli-wrap",
                output="Process exited with code 1\nthroughput=112.3\n3 failed",
            ),
            dict(
                type="event_msg",
                payload=dict(
                    type="exec_command_end",
                    cwd=str(self.project),
                    command=["python", "eval.py", "--quant", "Q8_0"],
                    aggregated_output="accuracy=0.82\nout of memory",
                    exit_code=1,
                ),
            ),
        )
        self.put("results/params.yaml", "model: Qwen4-35B-A3B\nhardware: cpu\nbatch_size: 8\nseed: 21\n")
        self.put("results/q4.csv", "quant,accuracy,throughput,note\nQ4_K_M,0.739,79.32,ONLY_IN_REVIEW\n")
        self.put("results/q8.csv", "quant,accuracy,throughput,note\nQ8_0,0.801,32.52,ONLY_IN_REVIEW\n")
        ordinary = rendered(evidence.collect(self.b, "帮我复核"))
        for flag in (
            "--quant Q4_K_M --seed 21",
            "--quant Q8_0",
            "3 failed",
            "out of memory",
            "ONLY_IN_REVIEW",
        ):
            self.assertIn(flag, ordinary)
        blind = rendered(evidence.collect(self.b, "先独立验收", blind=True))
        for fact in (
            "3 failed",
            "out of memory",
            "Q4_K_M",
            "0.739",
            "Q8_0",
            "0.801",
            "cpu",
            "21",
            "Qwen4-35B-A3B",
        ):
            self.assertIn(fact, blind)
        for hidden in ("eval.py", "ONLY_IN_REVIEW", "tools.exec_command"):
            self.assertNotIn(hidden, blind)

    def test_numeric_projection_skips_unrelated_output_and_ambiguous_commands(self):
        self.more(
            item(
                "function_call",
                call_id="alien",
                name="exec_command",
                arguments=json.dumps({"cmd": "pytest", "workdir": str(self.home)}),
            ),
            item("function_call_output", call_id="alien", output="accuracy=0.9777"),
            item(
                "custom_tool_call",
                call_id="wr",
                name="exec",
                input='await tools.exec_command({cmd:"python foreign.py",workdir:"D:/another"})',
            ),
            item("custom_tool_call_output", call_id="wr", output="accuracy=0.8333"),
            item(
                "custom_tool_call",
                call_id="wr2",
                name="exec",
                input='await tools.exec_command({cmd:"python runner.py --api-key SKIPME"})',
            ),
            item(
                "custom_tool_call_output",
                call_id="wr2",
                output='{"note":"accuracy=0.2222","latency":98.894}',
            ),
        )
        text = rendered(evidence.collect(self.b, "这轮有哪些证据"))
        self.assertIn("98.894", text)
        for val in ("0.9777", "0.8333", "0.2222", "SKIPME", "foreign.py"):
            self.assertNotIn(val, text)

    def test_bounded_selection_marks_sampling_and_keeps_large_jsonl_tail(self):
        self.put("results/q4.jsonl", '{"accuracy":0.769}\n' * 4200 + '{"accuracy":0.852}\n')
        self.put("docs/my task.md", "用户引用的需求")
        self.more(message("user", "请核对 docs/my task.md 和 results/q4.jsonl"))
        b = evidence.collect(self.b, "查一下")
        self.assertIn("0.852", rendered(b))
        self.assertIn("用户引用的需求", rendered(b))
        self.assertTrue(
            any(x["partial"] for x in b["manifest"].values() if x["source"] == "results/q4.jsonl")
        )
        self.assertNotIn("task.md 未获取", " ".join(b["missing"]))

    def test_blind_takes_attempts_success_and_timeout_statistics_at_repo_root(self):
        self.put("results.csv", "attempts,success,timeout\n10,8,2\n")
        self.put(
            "results-2.csv",
            "attempts,succeeded,timeouts,errors,success_rate,notes\n11,9,1,1,81.8%,误导结论\n",
        )
        b = evidence.collect(self.b, "独立审查", blind=True)
        data = rendered(b)
        self.assertIn("attempts=10, success=8, timeout=2", data)
        self.assertIn("succeeded=9, timeouts=1, errors=1, success_rate=81.8%", data)
        self.assertNotIn("误导结论", data)

    def test_delivery_includes_project_entry_points_matching_tests_and_reports_despite_busy_tree(self):
        self.put("backend/src/order.py", "class OrderValidator: pass")
        self.put("frontend/src/cart.ts", "export function recalculate() {}")
        self.put("frontend/src/.env.local", "DO_NOT_SHIP")
        self.put("tests/test_order.py", "def test_rejected_row(): pass")
        self.put("docs/acceptance.md", "必须拒绝无效行")
        self.put("main.py", "def create_app(): pass")
        self.put("node_modules/cart.js", "DO_NOT_SHIP")
        for i in range(80):
            self.put(f"bench/results-{i:02}.csv", f"attempts,success,timeout\n{i + 1},1,0\n")
        self.command("pytest tests/test_order.py", "1 passed")
        b = evidence.collect(self.b, "验收一下实际交付")
        data = rendered(b)
        for expected in (
            "class OrderValidator",
            "export function recalculate",
            "test_rejected_row",
            "create_app",
            "必须拒绝无效行",
            "1 passed",
            "attempts",
        ):
            self.assertIn(expected, data)
        self.assertNotIn("DO_NOT_SHIP", data)
        self.assertIn("上限", " ".join(b["missing"]))
        blind = rendered(evidence.collect(self.b, "独立复核", blind=True))
        for hidden in ("OrderValidator", "recalculate", "rejected_row", "create_app", "必须拒绝无效行"):
            self.assertNotIn(hidden, blind)

    def test_verified_empty_window_can_review_the_bound_project(self):
        self.b.sessions = self.home / "new" / "sessions"
        leaf = self.b.sessions / "2026" / "12" / "03" / self.p.name
        leaf.parent.mkdir(parents=True)
        leaf.write_bytes(fixture.encode([self.meta()]))
        self.put("results.csv", "attempts,success,timeout\n10,8,2\n")
        draft = evidence.collect(self.b, "查这个项目")
        self.assertIn("10,8,2", rendered(draft))
        self.assertIn("0 轮", draft["coverage"])
