# -*- coding: utf-8 -*-
"""空地一体实验六模块评分规则

规则来自《空地一体实验_六模块评分表_v2.xlsx》：
- 误差类指标：err = |Pred - GT|；err <= 满分阈值 记 100 分，err >= 零分阈值 记 0 分，中间线性折算
- 覆盖 / 检测类指标：直接使用 F1 值乘 100
- 人工评分类指标：直接使用 0~100 的评分
- 模块得分 = Σ(指标权重 × 指标得分) / Σ指标权重
- 总评 = Σ(模块权重 × 模块得分) / Σ模块权重，六个模块权重均为 1
- 等级：>=90 优秀，80~89 良好，70~79 中等，60~69 及格，<60 不及格
"""

# (模块, 实验名称, 指标, 类型, 权重, 满分阈值, 零分阈值)
INDICATORS = [
    ("M1", "数字孪生与地图重建", "路网中心线 F1", "覆盖", 0.45, None, None),
    ("M1", "数字孪生与地图重建", "出生点可用率", "误差", 0.2, 0.02, 0.4),
    ("M1", "数字孪生与地图重建", "地图尺度相对误差", "误差", 0.15, 0.01, 0.1),
    ("M1", "数字孪生与地图重建", "场景加载成功率", "误差", 0.2, 0.0, 0.5),
    ("M2", "感知—决策—控制", "目标检测 F1", "检测", 0.4, None, None),
    ("M2", "感知—决策—控制", "轨迹跟踪 RMSE(m)", "误差", 0.3, 0.05, 0.5),
    ("M2", "感知—决策—控制", "控制链路时延(ms)", "误差", 0.3, 5, 100),
    ("M3", "无人机与低空资产", "航点跟踪 RMSE(m)", "误差", 0.4, 0.5, 5),
    ("M3", "无人机与低空资产", "起降位置误差(m)", "误差", 0.3, 0.2, 2),
    ("M3", "无人机与低空资产", "三维重建完整度", "误差", 0.3, 0.05, 0.5),
    ("M4", "空地协同", "时间戳同步误差(ms)", "误差", 0.4, 10, 200),
    ("M4", "空地协同", "坐标对齐误差(m)", "误差", 0.3, 0.05, 1),
    ("M4", "空地协同", "跟车成功率", "误差", 0.3, 0.02, 0.4),
    ("M5", "交通场景与多载具", "排队长度 MAE(辆)", "误差", 0.3, 1, 10),
    ("M5", "交通场景与多载具", "车均延误 MAE(s)", "误差", 0.3, 2, 30),
    ("M5", "交通场景与多载具", "饱和度 MAE", "误差", 0.2, 0.02, 0.3),
    ("M5", "交通场景与多载具", "通行量相对误差", "误差", 0.2, 0.05, 0.5),
    ("M6", "协作与 AI 辅助开发", "任务完成度", "人工评分", 0.4, None, None),
    ("M6", "协作与 AI 辅助开发", "文档完整度", "人工评分", 0.3, None, None),
    ("M6", "协作与 AI 辅助开发", "代码质量", "人工评分", 0.3, None, None),
]

MODULES = ["M1", "M2", "M3", "M4", "M5", "M6"]


def error_score(err, full, zero):
    """误差类指标折算：满分阈值内 100 分，零分阈值外 0 分，中间线性"""
    if err <= full:
        return 100.0
    if err >= zero:
        return 0.0
    return (zero - err) / (zero - full) * 100.0


def indicator_score(kind, full, zero, value):
    """value 可以是 {"gt":..,"pred":..}、{"err":..}、{"score":..} 或数字"""
    if kind in ("覆盖", "检测"):
        f1 = value.get("score") if isinstance(value, dict) else value
        return max(0.0, min(100.0, float(f1) * 100.0))
    if kind == "人工评分":
        score = value.get("score") if isinstance(value, dict) else value
        return max(0.0, min(100.0, float(score)))
    if isinstance(value, dict):
        if "err" in value:
            err = abs(float(value["err"]))
        else:
            err = abs(float(value.get("pred", 0)) - float(value.get("gt", 0)))
    else:
        err = abs(float(value))
    return error_score(err, full, zero)


def grade(score):
    if score >= 90:
        return "优秀"
    if score >= 80:
        return "良好"
    if score >= 70:
        return "中等"
    if score >= 60:
        return "及格"
    return "不及格"


def score_experiment(values):
    """values: {指标名称: 值}，返回模块得分、指标得分与总评"""
    details = {}
    for module, name, indicator, kind, weight, full, zero in INDICATORS:
        if indicator not in values:
            raise ValueError("缺少指标：%s" % indicator)
        details[indicator] = {
            "module": module,
            "module_name": name,
            "kind": kind,
            "weight": weight,
            "score": round(indicator_score(kind, full, zero, values[indicator]), 2),
        }

    modules = {}
    for module in MODULES:
        items = [d for d in details.values() if d["module"] == module]
        total_weight = sum(d["weight"] for d in items)
        score = sum(d["weight"] * d["score"] for d in items) / total_weight
        modules[module] = {
            "name": items[0]["module_name"],
            "score": round(score, 2),
            "grade": grade(score),
        }

    total = sum(m["score"] for m in modules.values()) / len(modules)
    return {
        "modules": modules,
        "indicators": details,
        "total": round(total, 2),
        "grade": grade(total),
    }
