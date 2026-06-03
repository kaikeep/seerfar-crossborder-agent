# -*- coding: utf-8 -*-
"""
类目评分规则层（阶段二 .5）

定位：纯规则计算，无 LLM。每天导入 category_daily 后跑一次。
作用：把 22 个原始字段聚合成 0-100 的"机会分"和"风险分"，
     写入 analysis_category_score 表，供：
       - ProductSelectionAgent 优先看高分类目
       - /api/analysis/opportunity-ranking 真实数据
       - dashboard 的"今日机会榜"
       - 前端类目树着色

5 个子分数（每个 0-100）：
  - growth_score        增长动力（销售额/销量增长率）
  - competition_score   竞争空间（竞对数、品牌数、CR 集中度）
  - profit_score        利润潜力（均价 + 类目佣金估算）
  - logistics_score     物流友好（重量、体积，越轻小越好）
  - risk_score          风险扣分（退货率、季节性）

opportunity_score = (
    growth      * 0.30
  + competition * 0.25
  + profit      * 0.20
  + logistics   * 0.15
  - risk        * 0.10
)
clamp 到 0-100。

opportunity_level 阈值：
  ≥ 80  A+
  ≥ 65  A
  ≥ 50  B
  ≥ 35  C
  其他  D
"""
import json
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple


# ────────────────────────────────────────
# 子分数计算函数
# ────────────────────────────────────────
def _clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, v))


def calc_growth_score(revenue_growth_rate: Optional[float],
                      sales_growth_rate: Optional[float]) -> float:
    """增长分：把增长率（小数）映射到 0-100。
    -50% → 0 分
      0% → 30 分
     50% → 80 分
    100%+ → 100 分
    用销售额增长为主，销量增长为辅"""
    rg = revenue_growth_rate if revenue_growth_rate is not None else 0
    sg = sales_growth_rate if sales_growth_rate is not None else rg

    # 主分（销售额增长）
    if rg >= 1.0:
        rev_score = 100
    elif rg >= 0.5:
        rev_score = 80 + (rg - 0.5) * 40
    elif rg >= 0:
        rev_score = 30 + rg * 100
    elif rg >= -0.5:
        rev_score = 30 + rg * 60   # -0.5 → 0
    else:
        rev_score = 0

    # 销量分调整：销量比销售额涨更快 → 加分；反之略减
    sales_bonus = 0
    if sg > rg + 0.1:
        sales_bonus = 5
    elif sg < rg - 0.2:
        sales_bonus = -5

    return _clamp(rev_score + sales_bonus)


def calc_competition_score(rival_count: Optional[int],
                            brand_count: Optional[int],
                            conversion_concentration: Optional[float]) -> float:
    """竞争空间分：竞对/品牌越多 → 越红海 → 低分；越少 → 蓝海 → 高分。
    rival_count 500 → 50 分，2000 → 25 分，>5000 → 10 分
    转化集中度越高（少数赢家通吃） → 低分；越分散 → 高分"""
    rc = rival_count or 0
    bc = brand_count or 0
    cc = conversion_concentration or 0

    # 竞对数（主）
    if rc <= 100:
        rc_score = 90
    elif rc <= 500:
        rc_score = 90 - (rc - 100) / 400 * 30   # 90 → 60
    elif rc <= 2000:
        rc_score = 60 - (rc - 500) / 1500 * 30  # 60 → 30
    elif rc <= 5000:
        rc_score = 30 - (rc - 2000) / 3000 * 20 # 30 → 10
    else:
        rc_score = max(5, 10 - (rc - 5000) / 5000 * 5)

    # 集中度（高 = 头部垄断，难突围；低 = 长尾分散，有机会）
    cc_penalty = 0
    if cc >= 0.6:
        cc_penalty = -20
    elif cc >= 0.4:
        cc_penalty = -10
    elif cc <= 0.15:
        cc_penalty = +10

    return _clamp(rc_score + cc_penalty)


def calc_profit_score(avg_price_rub: Optional[float],
                       gross_margin_hint: float = 0.30) -> float:
    """利润潜力分：基于均价的简化估算。
    俄罗斯客单价：
      < 300₽  → 低（成本占比高）
      300-1500₽ → 黄金区间（高分）
      1500-5000₽ → 中
      > 5000₽ → 高决策成本，转化差
    """
    p = avg_price_rub or 0
    if p < 100:
        return 20
    elif p < 300:
        return 40 + (p - 100) / 200 * 30   # 40→70
    elif p < 1500:
        return 70 + (p - 300) / 1200 * 25  # 70→95
    elif p < 3000:
        return 95 - (p - 1500) / 1500 * 15 # 95→80
    elif p < 5000:
        return 80 - (p - 3000) / 2000 * 30 # 80→50
    else:
        return max(20, 50 - (p - 5000) / 5000 * 15)


def calc_logistics_score(avg_weight_g: Optional[float],
                          avg_volume_l: Optional[float]) -> float:
    """物流友好分：跨境头程按 kg 计费，重量/体积越小越好。
      < 200g  → 95 分
      200-500g → 85
      500-1000g → 70
      1-2kg → 50
      2-5kg → 30
      > 5kg → 10
    体积超 5L 也扣分（占舱位）"""
    w = avg_weight_g or 500
    v = avg_volume_l or 1.0

    if w < 200:
        w_score = 95
    elif w < 500:
        w_score = 85
    elif w < 1000:
        w_score = 70
    elif w < 2000:
        w_score = 50
    elif w < 5000:
        w_score = 30
    else:
        w_score = 10

    # 体积罚分
    v_penalty = 0
    if v > 10:
        v_penalty = -30
    elif v > 5:
        v_penalty = -15
    elif v > 2:
        v_penalty = -5

    return _clamp(w_score + v_penalty)


def calc_risk_score(return_rate: Optional[float],
                     seasonality_coefficient: Optional[str]) -> float:
    """风险分：越高越危险（最终从机会分里减）。
      退货 < 10%  → 10 分
      退货 10-20% → 30 分
      退货 20-35% → 60 分
      退货 ≥ 35%  → 90 分
    强季节性 +10 分（淡季会亏）"""
    rr = return_rate or 0
    if rr < 0.10:
        score = 10
    elif rr < 0.20:
        score = 30 + (rr - 0.10) * 100  # 30→40
    elif rr < 0.35:
        score = 40 + (rr - 0.20) * 133  # 40→60
    else:
        score = 60 + min((rr - 0.35) * 100, 30)  # 60→90

    # 季节性
    sc = (seasonality_coefficient or "").strip()
    if "强" in sc or "旺季" in sc or "淡季" in sc:
        score += 10

    return _clamp(score)


# ────────────────────────────────────────
# 综合评分
# ────────────────────────────────────────
LEVEL_THRESHOLDS = [
    (80, "A+"),
    (65, "A"),
    (50, "B"),
    (35, "C"),
    (0,  "D"),
]


def score_level(opportunity_score: float) -> str:
    for thr, label in LEVEL_THRESHOLDS:
        if opportunity_score >= thr:
            return label
    return "D"


def compute_tags(row: Dict[str, Any],
                 growth: float, competition: float, profit: float,
                 logistics: float, risk: float) -> List[str]:
    """根据字段值生成标签（前端可作筛选）。"""
    tags = []
    if (row.get("revenue_growth_rate") or 0) >= 0.50:
        tags.append("高增长")
    if (row.get("revenue_growth_rate") or 0) <= -0.20:
        tags.append("负增长")
    if (row.get("cross_border_share") or 0) >= 0.30:
        tags.append("跨境友好")
    if (row.get("return_rate") or 0) <= 0.10:
        tags.append("低退货")
    if (row.get("return_rate") or 0) >= 0.35:
        tags.append("高退货")
    if logistics >= 80:
        tags.append("轻小件")
    if competition >= 70:
        tags.append("蓝海")
    if competition <= 30:
        tags.append("红海")
    if profit >= 80:
        tags.append("黄金价位")
    if "强" in (row.get("seasonality_coefficient") or ""):
        tags.append("强季节性")
    return tags


class CategoryScorer:
    """对 category_daily 做规则评分，结果写 analysis_category_score。"""

    # 子分数权重
    W_GROWTH = 0.30
    W_COMPETITION = 0.25
    W_PROFIT = 0.20
    W_LOGISTICS = 0.15
    W_RISK = 0.10

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._load_active_weights()

    def _load_active_weights(self) -> None:
        """从 data/scorer_weights.json 读校准后的生效权重，覆盖类默认值。
        文件不存在/出错 → 保持类默认 → 评分行为与校准前完全一致。
        """
        try:
            from services.scorer_calibrator import load_active_weights
            w = load_active_weights()
            self.W_GROWTH = w.get("growth", self.W_GROWTH)
            self.W_COMPETITION = w.get("competition", self.W_COMPETITION)
            self.W_PROFIT = w.get("profit", self.W_PROFIT)
            self.W_LOGISTICS = w.get("logistics", self.W_LOGISTICS)
            self.W_RISK = w.get("risk", self.W_RISK)
        except Exception:
            pass  # 任何异常都回退类默认，绝不影响评分主流程

    # ──────────────────────────────────────────────
    # 算单行
    # ──────────────────────────────────────────────
    def score_row(self, row: Dict[str, Any]) -> Dict[str, Any]:
        g  = calc_growth_score(row.get("revenue_growth_rate"), row.get("sales_growth_rate"))
        c  = calc_competition_score(row.get("rival_count"), row.get("brand_count"),
                                     row.get("conversion_concentration"))
        p  = calc_profit_score(row.get("avg_price"))
        l_ = calc_logistics_score(row.get("avg_weight"), row.get("avg_volume"))
        r  = calc_risk_score(row.get("return_rate"), row.get("seasonality_coefficient"))

        opp = _clamp(g * self.W_GROWTH + c * self.W_COMPETITION
                      + p * self.W_PROFIT + l_ * self.W_LOGISTICS
                      - r * self.W_RISK)

        level = score_level(opp)
        tags = compute_tags(row, g, c, p, l_, r)

        return {
            "growth_score": round(g, 1),
            "competition_score": round(c, 1),
            "profit_score": round(p, 1),
            "logistics_score": round(l_, 1),
            "risk_score": round(r, 1),
            "opportunity_score": round(opp, 1),
            "opportunity_level": level,
            "tags": tags,
            "reason": {
                "growth": f"增长 {(row.get('revenue_growth_rate') or 0)*100:.0f}%",
                "competition": f"竞对 {row.get('rival_count') or 0} 个, 品牌 {row.get('brand_count') or 0}",
                "profit": f"均价 {row.get('avg_price') or 0:.0f}₽",
                "logistics": f"重 {row.get('avg_weight') or 0:.0f}g",
                "risk": f"退货 {(row.get('return_rate') or 0)*100:.0f}%",
            },
        }

    # ──────────────────────────────────────────────
    # 批量重算（单平台 + 单日期）
    # ──────────────────────────────────────────────
    def recalculate(
        self,
        platform: str = "OZON",
        snapshot_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """批量算所有类目的评分，写 analysis_category_score。
        snapshot_date 不传则用最新日期。
        """
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            # 确定 snapshot_date
            if not snapshot_date:
                latest = conn.execute(
                    "SELECT MAX(snapshot_date) FROM category_daily WHERE platform=?",
                    (platform,),
                ).fetchone()[0]
                if not latest:
                    return {"status": "failed",
                            "error": f"无 {platform} category_daily 数据，先导入 CSV"}
                snapshot_date = latest

            rows = conn.execute(
                "SELECT * FROM category_daily WHERE platform=? AND snapshot_date=?",
                (platform, snapshot_date),
            ).fetchall()

            if not rows:
                return {"status": "failed",
                        "error": f"{platform} / {snapshot_date} 无数据"}

            # 先清掉同 platform+snapshot_date 的旧评分
            conn.execute(
                "DELETE FROM analysis_category_score WHERE platform=? AND snapshot_date=?",
                (platform, snapshot_date),
            )

            saved = 0
            level_dist: Dict[str, int] = {}
            tag_dist: Dict[str, int] = {}
            top_opp: List[Tuple[str, str, float]] = []   # (category_id, name, score)

            for row in rows:
                row_dict = dict(row)
                scored = self.score_row(row_dict)

                conn.execute(
                    """
                    INSERT INTO analysis_category_score
                      (platform, snapshot_date, category_id,
                       growth_score, competition_score, profit_score,
                       logistics_score, risk_score, opportunity_score,
                       opportunity_level, tags, reason_json)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        platform, snapshot_date, row_dict.get("category_id"),
                        scored["growth_score"], scored["competition_score"],
                        scored["profit_score"], scored["logistics_score"],
                        scored["risk_score"], scored["opportunity_score"],
                        scored["opportunity_level"],
                        json.dumps(scored["tags"], ensure_ascii=False),
                        json.dumps(scored["reason"], ensure_ascii=False),
                    ),
                )
                saved += 1

                level_dist[scored["opportunity_level"]] = \
                    level_dist.get(scored["opportunity_level"], 0) + 1
                for t in scored["tags"]:
                    tag_dist[t] = tag_dist.get(t, 0) + 1

                top_opp.append((row_dict.get("category_id"),
                                row_dict.get("category_name"),
                                scored["opportunity_score"]))

            conn.commit()

            # Top 10 机会
            top_opp.sort(key=lambda x: x[2], reverse=True)
            top10 = [{"category_id": cid, "category_name": name, "score": score}
                     for cid, name, score in top_opp[:10]]

            return {
                "status": "success",
                "platform": platform,
                "snapshot_date": snapshot_date,
                "scored_count": saved,
                "level_distribution": level_dist,
                "tag_distribution": dict(sorted(tag_dist.items(),
                                                 key=lambda x: -x[1])),
                "top10_opportunity": top10,
                "computed_at": datetime.now().isoformat(timespec="seconds"),
            }
        finally:
            conn.close()
