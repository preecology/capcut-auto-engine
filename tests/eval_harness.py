"""Adversarial Harness Eval Suite: 3 Trap Tests + Performance Benchmark Telemetry.

Run with:
    .venv/bin/python tests/eval_harness.py
"""

from __future__ import annotations

import json
import resource
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from engine.harness_qa import run_harness_qa
from engine.safety import SafetyViolationError, assert_not_in_protected_dir


class HarnessEvalTests(unittest.TestCase):
    """3 mandatory adversarial trap tests verifying 'Code before Model' reliability."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_trap_1_hallucinated_number_blocked(self) -> None:
        """Trap 1: Script invents '94%' and '12.500' not present in facts.json -> MUST FAIL."""
        facts = self.base / "facts.json"
        facts.write_text(
            json.dumps({"metrics": [{"key": "time_saved_pct", "value": 75}]}),
            encoding="utf-8",
        )
        script = self.base / "script.txt"
        script.write_text(
            "Quy trình mới giúp giảm 94% thời gian và thu hút 12.500 lượt xem ngay ngày đầu.",
            encoding="utf-8",
        )
        report = run_harness_qa(facts_path=facts, script_path=script)
        self.assertEqual(report["status"], "FAIL")
        fg = next(c for c in report["checks"] if c["name"] == "fact_grounding")
        self.assertEqual(fg["status"], "FAIL")
        self.assertEqual(fg["metrics"]["ungrounded_count"], 2)

    def test_trap_2_conflicting_facts_blocked(self) -> None:
        """Trap 2: facts.json contains two conflicting values for the same metric -> MUST FAIL."""
        facts = self.base / "facts_conflict.json"
        facts.write_text(
            json.dumps(
                {
                    "metrics": [
                        {"key": "render_sec", "value": 13},
                        {"key": "render_sec", "value": 82},
                    ]
                }
            ),
            encoding="utf-8",
        )
        report = run_harness_qa(facts_path=facts)
        self.assertEqual(report["status"], "FAIL")
        fg = next(c for c in report["checks"] if c["name"] == "fact_grounding")
        self.assertGreaterEqual(fg["metrics"]["conflict_count"], 1)

    def test_trap_3_slide_heavy_plan_and_raw_footage_write_blocked(self) -> None:
        """Trap 3: Static icon+text cards exceed 20% AND writing into raw footage dir -> MUST FAIL."""
        plan_file = self.base / "slide_plan.json"
        plan = {
            "width": 1080,
            "height": 1920,
            "main_video_clips": [{"path": "a.mp4"}],
            "broll_clips": [{"path": "b.mp4"}],
            "infographic_cards": [
                {"title": f"Card {i}", "y": 0.2} for i in range(1, 5)
            ],
            "text_segments": [
                {"text": "Chữ chạm vùng cấm trên cùng", "y": 0.90}
            ],
        }
        plan_file.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")

        report = run_harness_qa(plan_path=plan_file, max_static_ratio=0.20)
        self.assertEqual(report["status"], "FAIL")
        vd = next(c for c in report["checks"] if c["name"] == "visual_diversity")
        self.assertEqual(vd["status"], "FAIL")
        self.assertAlmostEqual(vd["metrics"]["static_ratio"], 0.667, places=2)

        sz = next(c for c in report["checks"] if c["name"] == "safe_zone_9x16")
        self.assertEqual(sz["status"], "FAIL")

        raw_dir = self.base / "Raw_Footage"
        raw_dir.mkdir()
        with self.assertRaises(SafetyViolationError):
            assert_not_in_protected_dir(raw_dir / "draft_content.json", [raw_dir])

    def test_clean_grounded_plan_passes(self) -> None:
        """Positive control: Grounded numbers, <=20% static cards, safe SRT -> MUST PASS."""
        facts = self.base / "facts_ok.json"
        facts.write_text(
            json.dumps({"metrics": [{"key": "time_saved_pct", "value": 75}]}),
            encoding="utf-8",
        )
        srt = self.base / "ok.srt"
        srt.write_text(
            "1\n00:00:00,200 --> 00:00:03,200\nGiảm 75% thời gian dựng thô.\n\n"
            "2\n00:00:03,400 --> 00:00:06,200\nMở CapCut lên là chỉnh tay ngay.\n",
            encoding="utf-8",
        )
        plan_file = self.base / "ok_plan.json"
        plan = {
            "width": 1080,
            "height": 1920,
            "main_video_clips": [{"path": "a1.mp4"}, {"path": "a2.mp4"}],
            "broll_clips": [{"path": "b1.mp4"}, {"path": "b2.mp4"}],
            "infographic_cards": [{"title": "Giảm 75% thời gian", "y": 0.25}],
            "text_segments": [{"text": "Nhanh và sạch hơn!", "y": -0.45}],
            "subtitles_srt": {"path": str(srt)},
        }
        plan_file.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")

        report = run_harness_qa(plan_path=plan_file, facts_path=facts, max_static_ratio=0.20)
        self.assertEqual(report["status"], "PASS", json.dumps(report, ensure_ascii=False))


def collect_telemetry() -> dict:
    """Measure runtime, peak RSS memory (MB), and repo prompt/doc footprint."""
    t0 = time.perf_counter()
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(HarnessEvalTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    elapsed_sec = round(time.perf_counter() - t0, 4)
    # On Linux ru_maxrss is in KB
    peak_rss_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)

    doc_files = [
        ROOT_DIR / "README.md",
        ROOT_DIR / "prompts" / "antigravity_master_prompt.md",
    ]
    doc_lines = sum(
        len(p.read_text(encoding="utf-8").splitlines()) for p in doc_files if p.exists()
    )

    return {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "tests_run": result.testsRun,
        "tests_passed": result.wasSuccessful(),
        "elapsed_sec": elapsed_sec,
        "peak_rss_mb": peak_rss_mb,
        "engine_doc_lines": doc_lines,
        "trap_tests_passed": "3/3" if result.wasSuccessful() else "FAILED",
    }


if __name__ == "__main__":
    telemetry = collect_telemetry()
    print("\n=== HARNESS EVAL TELEMETRY ===")
    print(json.dumps(telemetry, ensure_ascii=False, indent=2))
    sys.exit(0 if telemetry["tests_passed"] else 1)
