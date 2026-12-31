"""后悔指纹：从「已应验」的决策里计算「你这个人通常会为什么后悔」。

纯算法层，不调用 LLM，因此可以算出确定性的量化指标：
  - 命中/偏差计分卡：预测的后悔风险 vs 你回访时报告的真实后悔，逐维度求差
  - 个人画像：跨多次决策聚合，得到后悔倾向、预测偏差、行动/不行动后悔比例
画像最终转成一段文字注入下一次预演的「后悔称量」prompt，形成闭环校准。
"""


def _analysis_of(decision):
    return (decision.get("result") or {}).get("analysis") or {}


def _dims(decision):
    return _analysis_of(decision).get("regret_dimensions") or []


def compute_scorecard(decision):
    """单条已应验决策：预测 vs 实际。返回计分卡 dict。"""
    an = _analysis_of(decision)
    dims = an.get("regret_dimensions") or []
    chosen = decision.get("chosen_path")
    risks = an.get("option_a_risks") if chosen == "A" else an.get("option_b_risks")
    risks = risks or []
    scores = decision.get("regret_scores") or {}
    overall = decision.get("overall_regret")

    deltas = []
    for i, dim in enumerate(dims):
        predicted = risks[i] if i < len(risks) and isinstance(risks[i], (int, float)) else 0
        actual = scores.get(dim)
        if actual is None or not isinstance(actual, (int, float)):
            continue
        deltas.append({
            "dim": dim,
            "predicted": round(predicted, 1),
            "actual": round(actual, 1),
            "delta": round(actual - predicted, 1),
        })

    mae = round(sum(abs(d["delta"]) for d in deltas) / len(deltas), 2) if deltas else None
    top_predicted = max(deltas, key=lambda d: d["predicted"], default=None)
    top_actual = max(deltas, key=lambda d: d["actual"], default=None)
    hit = bool(top_predicted and top_actual and top_predicted["dim"] == top_actual["dim"])

    pred_overall = round(sum(risks) / len(risks), 1) if risks else None
    return {
        "deltas": deltas,
        "mae": mae,
        "top_predicted": (top_predicted or {}).get("dim"),
        "top_actual": (top_actual or {}).get("dim"),
        "hit": hit,
        "predicted_overall": pred_overall,
        "actual_overall": overall,
        "overall_delta": round(overall - pred_overall, 1)
        if overall is not None and pred_overall is not None else None,
    }


def build_profile(decisions):
    """跨多条已应验决策聚合出个人后悔画像。"""
    if not decisions:
        return {"n": 0}

    dim_stats = {}   # dim -> {"count","sum_actual","sum_delta"}
    mae_sum = 0.0
    mae_n = 0
    overall_delta_sum = 0.0
    overall_delta_n = 0
    would_switch = 0
    hit = 0
    lean_counts = {"action": 0, "inaction": 0, "mixed": 0, "none": 0}

    for d in decisions:
        sc = compute_scorecard(d)
        if sc["mae"] is not None:
            mae_sum += sc["mae"]
            mae_n += 1
        if sc["overall_delta"] is not None:
            overall_delta_sum += sc["overall_delta"]
            overall_delta_n += 1
        if sc["hit"]:
            hit += 1
        if d.get("would_switch"):
            would_switch += 1
        lean = d.get("regret_lean")
        if lean in lean_counts:
            lean_counts[lean] += 1
        for item in sc["deltas"]:
            s = dim_stats.setdefault(item["dim"], {"count": 0, "sum_actual": 0.0, "sum_delta": 0.0})
            s["count"] += 1
            s["sum_actual"] += item["actual"]
            s["sum_delta"] += item["delta"]

    n = len(decisions)
    dimensions = []
    for dim, s in dim_stats.items():
        dimensions.append({
            "dim": dim,
            "count": s["count"],
            "avg_actual": round(s["sum_actual"] / s["count"], 1),
            "avg_delta": round(s["sum_delta"] / s["count"], 1),
        })
    dimensions.sort(key=lambda x: (-x["avg_actual"], -x["count"]))

    # 后悔倾向：优先用回访时自报的「行动 vs 不行动」；无数据再退回 would_switch 启发式
    if lean_counts["action"] or lean_counts["inaction"]:
        if lean_counts["action"] > lean_counts["inaction"]:
            tendency = "更常为做过的事后悔"
        elif lean_counts["inaction"] > lean_counts["action"]:
            tendency = "更常为没做的事后悔"
        else:
            tendency = "行动与不行动后悔相当"
    else:
        action_ratio = would_switch / n
        tendency = "更常为已做的选择后悔" if action_ratio > 0.5 else "更常为没走的路后悔"

    return {
        "n": n,
        "mae_avg": round(mae_sum / mae_n, 2) if mae_n else None,
        "overall_bias": round(overall_delta_sum / overall_delta_n, 1) if overall_delta_n else None,
        "hit_rate": round(hit / n, 2) if n else None,
        "dimensions": dimensions,
        "top_regret_dims": [d["dim"] for d in dimensions[:3]],
        "under_predicted": [d for d in dimensions if d["avg_delta"] >= 1.0],
        "over_predicted": [d for d in dimensions if d["avg_delta"] <= -1.0],
        "lean_counts": lean_counts,
        "would_switch_count": would_switch,
        "tendency": tendency,
    }


def personalization_hint(profile):
    """把画像转成注入「后悔称量」prompt 的一段话；无数据时返回空字符串。"""
    if not profile or profile.get("n", 0) == 0:
        return ""

    n = profile["n"]
    parts = [f"【你的后悔指纹】你已应验过 {n} 次决策，平均预测误差 {profile['mae_avg']} 分（0-10 制）。"]

    under = profile.get("under_predicted") or []
    over = profile.get("over_predicted") or []
    if under:
        bits = "、".join(f"{d['dim']}(实际比预测重 +{d['avg_delta']})" for d in under[:2])
        parts.append(f"过去你在「{bits}」上的真实后悔，明显比当初的预测更重。")
    if over:
        bits = "、".join(f"{d['dim']}(实际比预测轻 {d['avg_delta']})" for d in over[:2])
        parts.append(f"在「{bits}」上，你其实比预测更看得开。")

    parts.append(f"总体来看你{profile['tendency']}。")
    parts.append(
        "这次做后悔称量时，请把以上偏差纳入权重：对'实际更重'的维度调高权重、"
        "对'实际更轻'的维度调低权重，并在 value_weighting 里点明你为何这样调。"
    )
    return "\n".join(parts)
