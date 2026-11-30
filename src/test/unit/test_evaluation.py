# -*- coding: utf-8 -*-
"""空地一体评分工具测试：指标齐全、分数与上传页一致、缺指标兜底。"""

import copy
import importlib.util
import json
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[2]
EVAL_PATH = SRC / "evaluation" / "evaluate.py"
DATA_PATH = SRC / "evaluation" / "实验数据.json"


def load_evaluation():
    spec = importlib.util.spec_from_file_location("air_ground_evaluation", EVAL_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


OFFICIAL_INDICATORS = {
    "路网中心线 F1", "出生点可用率", "地图尺度相对误差", "场景加载成功率",
    "目标检测 F1", "轨迹跟踪 RMSE(m)", "控制链路时延(ms)",
    "航点跟踪 RMSE(m)", "起降位置误差(m)", "三维重建完整度",
    "时间戳同步误差(ms)", "坐标对齐误差(m)", "跟车成功率",
    "排队长度 MAE(辆)", "车均延误 MAE(s)", "饱和度 MAE", "通行量相对误差",
    "任务完成度", "文档完整度", "代码质量",
}


class TestEvaluation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ev = load_evaluation()
        cls.payload = cls.ev.build_indicators()
        cls.result = cls.ev.score_payload(cls.payload)

    def test_official_indicator_names(self):
        """20 个指标与 docs/score.md 的 RULES 完全一致。"""
        self.assertEqual(set(self.payload["indicators"]), OFFICIAL_INDICATORS)

    def test_overall_matches_upload_page(self):
        """总分与上传页规则计算一致。"""
        self.assertAlmostEqual(self.result["overall"], 94.08, places=2)
        expected = {"M1": 96.35, "M2": 90.04, "M3": 98.73,
                    "M4": 93.29, "M5": 97.06, "M6": 89.00}
        got = {m["key"]: m["score"] for m in self.result["modules"]}
        for key, score in expected.items():
            self.assertAlmostEqual(got[key], score, places=2, msg=key)

    def test_missing_indicator_scores_zero(self):
        """缺少指标时该项计 0 分，不影响其他项。"""
        payload = copy.deepcopy(self.payload)
        del payload["indicators"]["排队长度 MAE(辆)"]
        result = self.ev.score_payload(payload)
        m5 = next(m for m in result["modules"] if m["key"] == "M5")
        row = next(r for r in m5["metrics"] if r["name"] == "排队长度 MAE(辆)")
        self.assertEqual(row["score"], 0.0)
        self.assertIn("缺少", row["detail"])
        self.assertAlmostEqual(m5["score"], 68.39, places=2)

    def test_committed_json_matches_generator(self):
        """仓库内的示例 JSON 与代码生成结果一致。"""
        with open(DATA_PATH, encoding="utf-8") as f:
            committed = json.load(f)
        self.assertEqual(committed, self.payload)
        self.assertAlmostEqual(
            self.ev.score_payload(committed)["overall"], 94.08, places=2)


if __name__ == "__main__":
    unittest.main()
