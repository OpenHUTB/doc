# -*- coding: utf-8 -*-
"""空地一体实验 · 指标数据合成与评分（官方口径）

指标名称、权重、满分/零分阈值与 docs/score.md 完全一致，
生成的 JSON 可直接上传文档站的「空地一体实验数据上传」页面。

功能：
1) 生成 JSON：所有指标放在 indicators 下；
   误差类指标写成 {"gt": 基准值, "pred": 实测值}，
   其中本来就是误差量的指标（RMSE、MAE、时延、同步误差等）取 gt=0；
   覆盖/检测类指标直接写 F1；
   人工评分项直接写 0~100 的分数。
2) 读取该 JSON，按模块和权重计算六个实验分与总评。

用法：
    python evaluate.py                         # 生成 实验数据.json，并评分
    python evaluate.py --emit-json 数据.json   # 只生成 JSON
    python evaluate.py --score 数据.json       # 只评分
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass, field

import numpy as np

EPS = 1e-9


# ============================== 一、分数折算 ==============================
def clamp01(x: float) -> float:
    return max(0.0, min(1.0, float(x)))


def piecewise(value: float, full: float, zero: float) -> float:
    """偏差 <= full 得满分，>= zero 得 0 分，中间线性。"""
    value = float(value)
    if abs(full - zero) < EPS:
        return 1.0 if value <= full else 0.0
    if value <= full:
        return 1.0
    if value >= zero:
        return 0.0
    return (zero - value) / (zero - full)


def grade(score: float) -> str:
    if score >= 90:
        return "优秀"
    if score >= 80:
        return "良好"
    if score >= 70:
        return "中等"
    if score >= 60:
        return "及格"
    return "不及格"


# ============================== 二、指标与模块 ==============================
@dataclass
class Metric:
    name: str
    kind: str            # error / detection / coverage / rubric
    weight: float
    full: float = 0.0    # 允许偏差 <= full 得满分
    zero: float = 1.0    # 允许偏差 >= zero 得零分
    iou_thr: float = 0.5
    tol: float = 1.0
    note: str = ""


@dataclass
class Module:
    key: str
    name: str
    weight: float
    metrics: list[Metric] = field(default_factory=list)


MODULES = [
    Module("M1", "数字孪生与地图重建", 1.0, [
        Metric("路网中心线 F1", "coverage", 0.45, tol=2.0,
               note="GT 为参考中心线，Pred 为生成中心线，容差 2 m"),
        Metric("出生点可用率", "error", 0.20, full=0.02, zero=0.40,
               note="GT=1.0（全部可用），Pred 为实测可用率"),
        Metric("地图尺度相对误差", "error", 0.15, full=0.01, zero=0.10,
               note="GT=1.0（真实尺度），Pred 为生成尺度"),
        Metric("场景加载成功率", "error", 0.20, full=0.0, zero=0.50,
               note="GT=1.0，Pred 为实测加载成功率"),
    ]),
    Module("M2", "感知—决策—控制", 1.0, [
        Metric("目标检测 F1", "detection", 0.40, iou_thr=0.5,
               note="GT 为标注框，Pred 为检测框，IoU≥0.5"),
        Metric("轨迹跟踪 RMSE(m)", "error", 0.30, full=0.05, zero=0.50,
               note="GT=0，Pred 为跟踪 RMSE"),
        Metric("控制链路时延(ms)", "error", 0.30, full=5.0, zero=100.0,
               note="GT 为基准时延，Pred 为实测时延"),
    ]),
    Module("M3", "无人机与低空资产", 1.0, [
        Metric("航点跟踪 RMSE(m)", "error", 0.40, full=0.5, zero=5.0,
               note="GT=0，Pred 为航点跟踪 RMSE"),
        Metric("起降位置误差(m)", "error", 0.30, full=0.2, zero=2.0,
               note="GT=0，Pred 为起降位置误差"),
        Metric("三维重建完整度", "error", 0.30, full=0.05, zero=0.5,
               note="GT=1.0，Pred 为重建完整度"),
    ]),
    Module("M4", "空地协同", 1.0, [
        Metric("时间戳同步误差(ms)", "error", 0.40, full=10.0, zero=200.0,
               note="GT=0，Pred 为时间戳同步误差"),
        Metric("坐标对齐误差(m)", "error", 0.30, full=0.05, zero=1.0,
               note="GT=0，Pred 为坐标对齐误差"),
        Metric("跟车成功率", "error", 0.30, full=0.02, zero=0.4,
               note="GT=1.0，Pred 为实测跟车成功率"),
    ]),
    Module("M5", "交通场景与多载具", 1.0, [
        Metric("排队长度 MAE(辆)", "error", 0.30, full=1.0, zero=10.0,
               note="GT=0，Pred 为排队长度 MAE"),
        Metric("车均延误 MAE(s)", "error", 0.30, full=2.0, zero=30.0,
               note="GT=0，Pred 为车均延误 MAE"),
        Metric("饱和度 MAE", "error", 0.20, full=0.02, zero=0.3,
               note="GT=0，Pred 为饱和度 MAE"),
        Metric("通行量相对误差", "error", 0.20, full=0.05, zero=0.5,
               note="GT=0，Pred 为通行量相对误差"),
    ]),
    Module("M6", "协作与 AI 辅助开发", 1.0, [
        Metric("任务完成度", "rubric", 0.40, note="人工评分 0~100"),
        Metric("文档完整度", "rubric", 0.30, note="人工评分 0~100"),
        Metric("代码质量", "rubric", 0.30, note="人工评分 0~100"),
    ]),
]


# ============================== 三、原始数据 ==============================
def make_road(rng: np.random.Generator):
    """400 m x 300 m 网格路网：GT 为参考中心线，Pred 有缺失、偏移和少量误检。"""
    pts = []
    for y in (0, 100, 200, 300):
        xs = np.arange(0, 400.1, 1.0)
        pts.append(np.c_[xs, np.full_like(xs, float(y))])
    for x in (0, 100, 200, 300, 400):
        ys = np.arange(0, 300.1, 1.0)
        pts.append(np.c_[np.full_like(ys, float(x)), ys])
    gt = np.vstack(pts)
    keep = rng.random(len(gt)) > 0.06
    pred = gt[keep] + rng.normal(0, 0.8, (int(keep.sum()), 2))
    spur = np.c_[rng.uniform(0, 400, 250), rng.uniform(0, 300, 250)]
    return gt, np.vstack([pred, spur])


def make_detection(rng: np.random.Generator, n_gt=120, n_tp=104, n_fp=14):
    """1280x720 画面：120 个标注框，命中 104 个，误检 14 个。"""
    xs = rng.uniform(40, 1120, n_gt)
    ys = rng.uniform(40, 540, n_gt)
    ws = rng.uniform(45, 110, n_gt)
    hs = rng.uniform(45, 120, n_gt)
    cls = rng.integers(0, 3, n_gt)
    gt = [[float(x), float(y), float(x + w), float(y + h), int(c)]
          for x, y, w, h, c in zip(xs, ys, ws, hs, cls)]

    order = rng.permutation(n_gt)
    pred = []
    for i in order[:n_tp]:
        b = gt[i]
        dx, dy = rng.normal(0, 2.0), rng.normal(0, 2.0)
        pred.append([b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy,
                     b[4], float(rng.uniform(0.62, 0.98))])
    for _ in range(n_fp):
        x, y = rng.uniform(20, 1140), rng.uniform(20, 560)
        pred.append([x, y, x + 70, y + 90, int(rng.integers(0, 3)),
                     float(rng.uniform(0.30, 0.55))])
    return gt, pred


def build_source():
    """官方口径：误差量指标的 gt 为基准（多为 0 或 1），pred 为实测值。"""
    rng = np.random.default_rng(20261130)
    gt_road, pred_road = make_road(rng)
    gt_det, pred_det = make_detection(rng)
    return {
        "arrays": {
            "路网中心线 F1": (gt_road, pred_road),
            "目标检测 F1": (gt_det, pred_det),
        },
        "scalars": {
            "出生点可用率": (1.0, 0.957),
            "地图尺度相对误差": (1.0, 1.012),
            "场景加载成功率": (1.0, 1.0),
            "轨迹跟踪 RMSE(m)": (0.0, 0.11),
            "控制链路时延(ms)": (16.7, 24.6),
            "航点跟踪 RMSE(m)": (0.0, 0.10),
            "起降位置误差(m)": (0.0, 0.10),
            "三维重建完整度": (1.0, 0.931),
            "时间戳同步误差(ms)": (0.0, 25.0),
            "坐标对齐误差(m)": (0.0, 0.048),
            "跟车成功率": (1.0, 0.935),
            "排队长度 MAE(辆)": (0.0, 1.4),
            "车均延误 MAE(s)": (0.0, 3.1),
            "饱和度 MAE": (0.0, 0.026),
            "通行量相对误差": (0.0, 0.048),
            "任务完成度": 92,
            "文档完整度": 86,
            "代码质量": 88,
        },
    }


# ============================== 四、F1 计算 ==============================
def _iou(a, b) -> float:
    ax1, ay1, ax2, ay2 = (float(v) for v in a[:4])
    bx1, by1, bx2, by2 = (float(v) for v in b[:4])
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    union = (max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
             + max(0.0, bx2 - bx1) * max(0.0, by2 - by1) - inter)
    return inter / union if union > EPS else 0.0


def detection_f1(gt_boxes, pred_boxes, iou_thr=0.5) -> float:
    gt_boxes, pred_boxes = list(gt_boxes), list(pred_boxes)
    if not gt_boxes and not pred_boxes:
        return 1.0
    if not gt_boxes or not pred_boxes:
        return 0.0
    preds = sorted(pred_boxes, key=lambda b: -float(b[5]) if len(b) > 5 else -1.0)
    matched = [False] * len(gt_boxes)
    tp = 0
    for p in preds:
        best_i, best_iou = -1, 0.0
        for i, g in enumerate(gt_boxes):
            if matched[i] or int(g[4]) != int(p[4]):
                continue
            v = _iou(g, p)
            if v > best_iou:
                best_iou, best_i = v, i
        if best_i >= 0 and best_iou >= iou_thr:
            matched[best_i] = True
            tp += 1
    precision = tp / len(preds)
    recall = tp / len(gt_boxes)
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


def _nearest_dist(a, b, chunk=1024) -> np.ndarray:
    a = np.asarray(a, dtype=float).reshape(-1, 2)
    b = np.asarray(b, dtype=float).reshape(-1, 2)
    if len(a) == 0:
        return np.zeros(0)
    if len(b) == 0:
        return np.full(len(a), np.inf)
    try:
        from scipy.spatial import cKDTree
        return cKDTree(b).query(a, k=1)[0]
    except Exception:
        out = np.empty(len(a))
        for i in range(0, len(a), chunk):
            blk = a[i:i + chunk]
            d = np.linalg.norm(blk[:, None, :] - b[None, :, :], axis=2)
            out[i:i + chunk] = d.min(axis=1)
        return out


def coverage_f1(gt_pts, pred_pts, tol) -> float:
    gt = np.asarray(gt_pts, dtype=float).reshape(-1, 2)
    pred = np.asarray(pred_pts, dtype=float).reshape(-1, 2)
    if len(gt) == 0 and len(pred) == 0:
        return 1.0
    if len(gt) == 0 or len(pred) == 0:
        return 0.0
    recall = float(np.mean(_nearest_dist(gt, pred) <= tol))
    precision = float(np.mean(_nearest_dist(pred, gt) <= tol))
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


# ============================== 五、生成 JSON ==============================
def build_indicators(source=None) -> dict:
    src = source if source is not None else build_source()
    indicators = {}
    for module in MODULES:
        for m in module.metrics:
            if m.name in src["arrays"]:
                gt, pred = src["arrays"][m.name]
                f1 = detection_f1(gt, pred, m.iou_thr) if m.kind == "detection" \
                    else coverage_f1(gt, pred, m.tol)
                indicators[m.name] = round(f1, 4)
            elif m.kind == "rubric":
                indicators[m.name] = int(src["scalars"][m.name])
            else:
                gt, pred = src["scalars"][m.name]
                indicators[m.name] = {"gt": gt, "pred": pred}
    return {"indicators": indicators}


def emit_json(path: str) -> dict:
    payload = build_indicators()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=4)
    return payload


# ============================== 六、评分 ==============================
def score_payload(payload: dict) -> dict:
    indicators = payload.get("indicators", {})
    modules = []
    for module in MODULES:
        rows, acc, wsum = [], 0.0, 0.0
        for m in module.metrics:
            value = indicators.get(m.name)
            if value is None:
                s, detail = 0.0, "缺少该指标"
            elif m.kind == "rubric":
                s = clamp01(float(value) / 100.0)
                detail = f"评分 {value}/100"
            elif m.kind in ("detection", "coverage"):
                s = clamp01(float(value))
                detail = f"F1={float(value):.3f}"
            else:
                g, p = float(value["gt"]), float(value["pred"])
                err = abs(p - g)
                s = piecewise(err, m.full, m.zero)
                detail = f"GT={g:g} Pred={p:g} 偏差={err:.4g}"
            w = float(m.weight)
            rows.append({"name": m.name, "weight": w, "score": s * 100, "detail": detail})
            acc += w * s
            wsum += w
        total = 100.0 * acc / wsum if wsum else 0.0
        modules.append({
            "key": module.key, "name": module.name, "weight": module.weight,
            "score": round(total, 2), "grade": grade(total), "metrics": rows,
        })

    tw = sum(module.weight for module in MODULES)
    overall = sum(module.weight * result["score"] for module, result in zip(MODULES, modules)) / tw
    return {"overall": round(overall, 2), "grade": grade(overall), "modules": modules}


def print_result(result: dict) -> None:
    for mod in result["modules"]:
        print(f"\n[{mod['key']}] {mod['name']}：{mod['score']:.2f} / 100（{mod['grade']}）")
        for row in mod["metrics"]:
            print(f"   - {row['name']}  权重 {row['weight']:.2f}  "
                  f"得分 {row['score']:.1f}  {row['detail']}")
    print(f"\n===== 总评：{result['overall']:.2f} / 100（{result['grade']}）=====")


# ============================== 七、入口 ==============================
def main():
    parser = argparse.ArgumentParser(description="空地一体实验：指标 JSON 生成与评分")
    parser.add_argument("--emit-json", metavar="PATH", help="只生成指标 JSON")
    parser.add_argument("--score", metavar="PATH", help="读取指标 JSON 并评分")
    args = parser.parse_args()

    base = os.path.dirname(os.path.abspath(__file__))
    data_path = os.path.join(base, "实验数据.json")
    result_path = os.path.join(base, "评分结果.json")

    if args.emit_json:
        payload = emit_json(args.emit_json)
        print(f"已生成：{args.emit_json}（{len(payload['indicators'])} 个指标）")
        return

    if args.score:
        with open(args.score, "r", encoding="utf-8") as f:
            payload = json.load(f)
        result = score_payload(payload)
        print_result(result)
        return

    payload = emit_json(data_path)
    result = score_payload(payload)
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=4)
    print(f"已生成：{data_path}（{len(payload['indicators'])} 个指标）")
    print(f"已生成：{result_path}")
    print_result(result)


if __name__ == "__main__":
    main()
