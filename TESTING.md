# Seerfar 跨境电商运营 Agent 系统 — 完整测试文档

> 截至 **2026-06-08** · 单元测试 **<!--stat:tests-->616<!--/stat--> 个 / <!--stat:test_files-->55<!--/stat--> 文件，约 30-40s 全过**、集成测试清单、回归测试用例库、性能基准、故障排查。
>
> ⚠️ 解释器：本项目跑在 conda env `pycharm_project`，**不是系统 `py`（那是空的 3.14）**。
> 跑测试用：`C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe -m pytest backend\tests -q --tb=short`
> 下文示例里的 `py -3` 为历史写法，按上面的解释器替换。
> 2026-06-08 复核：沙箱内 pytest 可能因为 Windows 临时目录权限报 `PermissionError`；在本机正常权限下全量测试通过。当前 conda 环境未安装 `ruff`，要复刻 CI lint 需先安装 `backend/requirements-dev.in`。
>
> 📌 §3「单元测试详细清单」是**最初 5 个文件（89 个）的明细快照**，未随新增测试逐条更新。
> 当前 <!--stat:test_files-->55<!--/stat--> 个测试文件见 §1.2，明细以代码为准。6-01/6-02 之后新增了端点 smoke、Ozon/OpenClaw、图片/视频、同步文档统计等覆盖；逐项清单以 `backend/tests/` 为准。

---

## 目录

1. [测试体系总览](#1-测试体系总览)
2. [运行指南](#2-运行指南)
3. [单元测试详细清单（89 个）](#3-单元测试详细清单89-个)
4. [测试设计原则](#4-测试设计原则)
5. [覆盖率矩阵](#5-覆盖率矩阵)
6. [集成测试清单（手工）](#6-集成测试清单手工)
7. [端到端 happy path 测试](#7-端到端-happy-path-测试)
8. [回归测试用例库](#8-回归测试用例库)
9. [性能基准](#9-性能基准)
10. [前端测试](#10-前端测试)
11. [故障排查 FAQ](#11-故障排查-faq)
12. [未来测试规划](#12-未来测试规划)

---

## 1. 测试体系总览

### 1.1 数字一览

| 维度 | 数值 |
|------|------|
| 单元测试文件 | <!--stat:test_files-->55<!--/stat--> 个 |
| 单元测试用例 | **<!--stat:tests-->616<!--/stat--> 个** |
| 全部跑完耗时 | **~12s** |
| 通过率 | **100%** |
| 外部依赖 | 0（LLM 全 mock，无网络） |
| 测试代码总行数 | ~5,800 行 |

### 1.2 测试文件结构

```
backend/tests/   （<!--stat:test_files-->55<!--/stat--> 文件 / <!--stat:tests-->616<!--/stat--> pytest item）
├── conftest.py                    pytest 配置：把 backend/ 加入 sys.path
│  ── 下列为代表性文件；完整列表以 `backend/tests/` 和 `pytest --collect-only` 为准 ──
├── test_profit_calculator.py      利润计算确定性逻辑
├── test_json_repair.py            LLM 输出 JSON 修复器
├── test_similarity.py             商品相似度（LLM + n-gram）
├── test_category_scorer.py        类目机会分规则层
├── test_platform_config.py        OZON/WB 多平台费率
│  ── 后续新增 ──
├── test_selection_scoring.py      build_selection_data 评分/解析
├── test_mode_advisor.py           跨境/本土模式建议（Step 6）
├── test_dual_rate_profit.py       双费率利润（跨境/本土）
├── test_feedback_service.py       运营反馈对账闭环
├── test_scorer_calibrator.py      评分权重校准提案
├── test_db_schema.py              SQLAlchemy metadata ↔ init_schema.sql 对齐
├── test_cors_config.py            CORS 白名单 env 解析
├── test_rate_limiter.py           LLM token bucket 限流
├── test_llm_provider.py           LLM provider 工厂（Ollama/vLLM）
├── test_auth_rbac.py              RBAC 鉴权 + 权限 + 审计
├── test_celery_tasks.py           Celery 任务层（broker 判定/路由）
├── test_exchange_rate.py          汇率服务 5 级兜底链（mock，不打网络）
├── test_image_gen.py              生图接口：mock 默认 + OpenAI 可选 + 失败回退
├── test_llm_model_resolution.py   get_client 模型解析：切 DeepSeek 纯 env
├── test_image_host.py             图片公网托管：S3 兼容上传 + 透传 + 失败回退
├── test_video_gen.py              图片→轮播视频：ffmpeg 命令构建 + 失败回退（mock）
│  ── 下半场 + 记忆决策（5-30 新增）──
├── test_fulfillment.py            履约：订单/物流/库存 + 状态联动 + 扣库存
├── test_memory.py                 长期记忆：recall/dedup/反馈反思
├── test_planner.py                PlannerAgent：工具层 + ReAct 闭环（脚本化 client）
├── test_restock_advisor.py        补货/淘汰决策：RESTOCK/HOLD/DISCONTINUE
├── test_decision_service.py       决策捕获 + 偏好：否决/采纳 + 选品 Agent recall
│  ── 选品学习闭环（6-01/6-02 新增）──
├── test_exploration.py            ε-greedy slate + propensity（OPE 地基）
├── test_reflection.py             反思引擎：强化/推翻/剪枝
├── test_selection_memory_scope.py 选品多 scope recall（global + category）
├── test_daily_pipeline_reflect.py 流水线反思 stage（反馈→记忆 + 决策→经验）
├── test_daily_pipeline_explore.py 流水线探索 stage + propensity 端到端
├── test_selection_coverage.py     幸存者偏差体检 + ML 就绪度门闸
└── test_selection_pool.py         未入选观测池 + 探索 overlap
```

> 注：明细以 `backend/tests/` 实际为准。

### 1.3 测试分层

```
┌──────────────────────────────────────────────────────┐
│  L1 单元测试（自动化，每次提交跑）                      │  ← 本文档主体
│  ✅ <!--stat:tests-->616<!--/stat--> 个，100% 通过，约 30-40s             │
├──────────────────────────────────────────────────────┤
│  L2 集成测试（半自动，需后端起服务 + DB）              │  ← §6
│  📋 14 个手工清单，约 20 分钟跑完                       │
├──────────────────────────────────────────────────────┤
│  L3 端到端 happy path（人工 / 定时调度）               │  ← §7
│  📋 完整候选生命周期，约 10-15 分钟                     │
├──────────────────────────────────────────────────────┤
│  L4 回归测试（针对历史 bug 的固化测试）                │  ← §8
│  ✅ 已固化 7 个真实 bug 作为永久回归用例                │
└──────────────────────────────────────────────────────┘
```

---

## 2. 运行指南

### 2.1 基础环境

```powershell
# 依赖（一次性；推荐在 pycharm_project conda 环境内安装）
C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe -m pip install -r backend\requirements.txt
C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe -m pip install -r backend\requirements-dev.in

# 在项目根目录运行
cd C:\Users\yunchen12\Desktop\project2
```

### 2.2 常用命令

| 命令 | 用途 |
|------|------|
| `C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe -m pytest backend\tests -q --tb=short` | **跑全部测试**（当前已验证） |
| `C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe -m pytest backend\tests -v` | 详细输出 |
| `C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe -m pytest backend\tests\test_profit_calculator.py -v` | 单文件 |
| `C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe -m pytest backend\tests -k "platform"` | 按关键字过滤 |
| `C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe -m pytest backend\tests -k "test_wb_profit_rate_lower"` | 单个测试 |
| `C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe -m pytest backend\tests -x` | 第一个失败即停 |
| `C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe -m pytest backend\tests --cov=backend\services --cov=backend\agents` | 覆盖率报告 |
| `C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe -m pytest backend\tests --cov --cov-report=html` | HTML 报告 → `htmlcov/index.html` |

### 2.3 期望输出

```
============================= test session starts =============================
collected 616 items

backend/tests/test_category_scorer.py::TestClamp::test_within_range PASSED       [  1%]
tests/test_category_scorer.py::TestClamp::test_below_zero PASSED         [  2%]
...
backend/tests/test_sync_doc_stats.py::test_markers_are_synced PASSED [100%]

============================= 616 passed in ~36s ==============================
```

### 2.4 CI 集成（可选）

GitHub Actions 示例（暂未启用）：

```yaml
# .github/workflows/test.yml
name: tests
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: '3.11' }
      - run: pip install -r backend/requirements.txt pytest pytest-cov
      - run: cd backend && pytest tests/ -v --cov
```

---

## 3. 单元测试详细清单（89 个）

### 3.1 `test_profit_calculator.py` — 19 个测试

确定性服务，不走 LLM，每次结果完全可复现。

#### 共享 fixture

```python
@pytest.fixture
def calc():
    """固定汇率 0.078 的计算器，避免网络调用。"""
    cfg = ProfitConfig(rub_to_cny=0.078)
    return ProfitCalculator(config=cfg, use_live_fx=False)
```

#### TestBasicCalculation（4 个）

| 测试 | 验证 |
|------|------|
| `test_known_case` | 已验证的婴幼儿短裤案例（¥8.5 / ₽1290 / 300g），verdict 在三档之一 |
| `test_sell_price_cny_conversion` | 售价 RUB → CNY 换算公式正确 |
| `test_profit_rate_formula` | `profit_rate == profit / sell_price_cny` |
| `test_total_cost_breakdown_sums` | `cost_breakdown` 各项之和 == `total_cost_cny` |

#### TestVerdicts（3 个）

| 测试 | 输入 | 期望 |
|------|------|------|
| `test_verdict_pass` | 高汇率 + 高售价 + 轻 | profit_rate ≥ 30% → "通过" |
| `test_verdict_fail` | 高采购 + 低售价 + 重 | profit_rate < 15% → "不通过" |
| `test_verdict_marginal` | 中等参数 | 15-30% 区间 → "勉强" |

#### TestWeightEffect（2 个）

| 测试 | 验证 |
|------|------|
| `test_heavier_item_lower_profit` | 同价下 weight 2000g 利润率 < 100g |
| `test_first_mile_formula` | `first_mile == weight_kg * 35 CNY/kg` |

#### TestPriceTiers（5 个）

| 测试 | 验证 |
|------|------|
| `test_four_tiers_by_default` | 默认 4 档售价（×0.8/×1.0/×1.2/×1.5） |
| `test_higher_tier_higher_profit` | 高档售价利润率更高（边际成本固定） |
| `test_custom_tiers` | 支持自定义 ratios |
| `test_to_dict_serializable` | `to_dict()` 输出可 JSON 序列化 |
| `test_zero_sell_price_does_not_crash` | 售价 0 不抛除零异常 |

---

### 3.2 `test_json_repair.py` — 14 个测试

OllamaClient 的 4 级 JSON 修复器（覆盖 8 种 LLM 输出错误）。

#### TestParseJsonRobust（10 个）

| 测试 | 输入示例 | 验证 |
|------|---------|------|
| `test_valid_json` | `{"key": "value"}` | 直接 parse |
| `test_json_in_markdown` | ` ```json\n{...}\n``` ` | 剥离 markdown |
| `test_json_with_trailing_text` | `Here: {...} done.` | 提取大括号块 |
| `test_missing_comma_between_keys` | `{"a": 1 "b": 2}` | 修补缺失逗号 |
| `test_trailing_comma_in_object` | `{"a": 1,}` | 删尾随逗号 |
| `test_trailing_comma_in_array` | `{"items": [1,2,]}` | 删数组尾逗号 |
| `test_single_quote_keys` | `{'score': 95}` | 转双引号 |
| `test_nested_object` | `{"outer": {"inner": 42}}` | 嵌套结构 |
| `test_empty_string_returns_none` | `""` | 不崩溃 |
| `test_no_json_block_returns_none` | `"no json here"` | 返回 None |
| `test_unicode_content` | `{"title": "婴幼儿短裤"}` | 中文/俄语字符 |

#### TestRepairJson（4 个直接测试修复函数）

| 测试 | 修复前 | 修复后可被 json.loads |
|------|--------|---------------------|
| `test_trailing_comma_removed` | `{"a": 1,}` | ✅ |
| `test_trailing_comma_in_array_removed` | `{"arr": [1, 2,]}` | ✅ |
| `test_missing_comma_added` | `{"a": 1 "b": 2}` | ✅ |
| `test_single_quote_alphanumeric_key_fixed` | `{'score': 95}` | ✅（数字值） |
| `test_single_quote_key_only_regex` | `{'myKey': 42}` | `"myKey"` 出现 |

---

### 3.3 `test_similarity.py` — 16 个测试

商品相似度工具（LLM 主路径 + n-gram fallback）。

#### TestNgramSimilarity（7 个，无外部依赖）

| 测试 | 验证 |
|------|------|
| `test_identical_strings` | 同字串 → 1.0 |
| `test_completely_different` | 跨类 → < 0.15 |
| `test_partial_overlap` | 部分重叠 → 0.1-0.8 |
| `test_empty_string` | 一边空 → 0.0 |
| `test_both_empty` | 两边空 → 0.0 |
| `test_trigram_mode` | n=3 参数生效，结果在 [0,1] |
| `test_symmetry` | `sim(a,b) == sim(b,a)` |

#### TestCompareProductSimilarity（9 个，**mock LLM**）

```python
def setup_method(self):
    _sim_cache.clear()   # 每次测试前清缓存防串扰

with patch("tools.sourcing_tools._llm_similarity", return_value=0.92):
    r = compare_product_similarity("A", "B")
```

| 测试 | mock 返回 | 期望 |
|------|----------|------|
| `test_llm_high_similarity` | 0.92 | score=0.92, level="high", method 含 "llm_semantic" |
| `test_llm_low_similarity` | 0.05 | score=0.05, level="low" |
| `test_llm_medium_similarity` | 0.55 | level="medium" |
| `test_fallback_to_ngram_when_llm_fails` | None | method 含 "ngram_text" |
| `test_result_schema` | 0.7 | 含 `similarity_score / match_level / method / note` |
| `test_score_clamped_to_0_1` | **1.5** | 输出 ≤ 1.0（防 LLM 出格） |
| `test_score_clamped_negative` | **-0.3** | 输出 ≥ 0.0 |
| `test_empty_titles_do_not_crash` | None | 空标题返回 0.0 |
| `test_match_level_boundaries` | 0.7/0.69/0.4/0.39 | high/medium/medium/low |

**关键设计**：所有 LLM 调用 mock，0 网络，0.05s 跑完 16 个测试。

---

### 3.4 `test_category_scorer.py` — 16 个测试

CategoryScorer 规则层评分（5 个子分中重点覆盖 3 个）。

#### TestClamp（4 个）

| 测试 | 输入 | 输出 |
|------|------|------|
| `test_within_range` | 50 | 50.0 |
| `test_below_zero` | -10 | 0.0 |
| `test_above_100` | 120 | 100.0 |
| `test_boundary_values` | 0 / 100 | 0.0 / 100.0 |

#### TestGrowthScore（7 个）

| 测试 | 输入 | 期望分 |
|------|------|--------|
| `test_high_growth_max` | rate=100% | ≥ 95 |
| `test_zero_growth_baseline` | rate=0 | 25-40 |
| `test_negative_growth_low` | rate=-50% | ≤ 5 |
| `test_moderate_growth` | rate=50% | 70-95 |
| `test_sales_bonus_when_sales_faster` | sales 增长 > revenue | 加分 |
| `test_none_inputs_default_to_zero` | None | 25-40（按 0 处理） |
| `test_score_always_in_range` | -200% / 500% | 永远 [0,100] |

#### TestCompetitionScore（5 个）

| 测试 | 输入 | 期望分 |
|------|------|--------|
| `test_low_rival_count_high_score` | rival<100 | ≥ 70（蓝海） |
| `test_very_high_rival_low_score` | rival>10000 | ≤ 20（红海） |
| `test_high_concentration_penalty` | concentration 0.7 vs 0.1 | 0.7 分数更低 |
| `test_none_inputs_handled` | 全 None | [0, 100] |
| `test_score_always_in_range` | 各种 rival_count | [0,100] |

#### TestProfitScore（3 个，**修过 bug**）

| 测试 | 验证 |
|------|------|
| `test_sweet_spot_price_high_score` | 1000₽ > 50₽ 且 > 15000₽（黄金区间 300-1500） |
| `test_none_price_low_score` | None 不崩溃 |
| `test_score_always_in_range` | 各种价格永远 [0,100] |

**📌 历史 bug 记录**：原 `test_high_price_high_score` 假设售价高分数越高，发现 5000₽ 反而低于 200₽（设计如此：黄金区间在 300-1500）。已修改测试为 `test_sweet_spot_price_high_score`。

---

### 3.5 `test_platform_config.py` — 24 个测试（5-27 新增）

OZON / Wildberries 多平台支持的核心验证。

#### TestPlatformConfig（13 个）

| 测试 | 验证 |
|------|------|
| `test_supported_platforms` | OZON / WB 都在列表 |
| `test_get_profile_ozon` | OZON profile 字段正确 |
| `test_get_profile_wb` | WB profile 字段正确 |
| `test_wb_commission_higher_than_ozon` | **WB 佣金 > OZON 佣金**（19% > 15%） |
| `test_wb_return_rate_higher_than_ozon` | **WB 退货率 > OZON**（12% > 5%） |
| `test_wb_title_chars_stricter` | WB 标题上限 60 < OZON 200 |
| `test_unknown_platform_fallback` | `get_profile("AMAZON")` → OZON |
| `test_empty_platform_fallback` | None / "" → OZON |
| `test_case_insensitive` | "ozon" / "Ozon" / "OZON" 同结果 |
| `test_is_supported` | 大小写无关 + 拒绝未注册平台 |
| `test_all_profiles` | 至少 2 个，含 OZON+WB |
| `test_display_helper` | OZON → "Ozon", WB → "Wildberries" |
| `test_listing_rules_present` | 每平台 ≥ 3 条 listing 规则 |
| `test_prompt_traits_present` | prompt_traits 字符串 ≥ 50 字 |

#### TestProfitConfigForPlatform（4 个）

| 测试 | 验证 |
|------|------|
| `test_for_platform_ozon` | `ProfitConfig.for_platform("OZON")` 字段对得上 |
| `test_for_platform_wb` | WB 同上 |
| `test_for_platform_custom_fx` | 可覆盖汇率参数 |
| `test_default_config_is_ozon` | `ProfitConfig()` 默认 OZON（向后兼容） |

#### TestProfitCalculatorPlatform（7 个，**核心业务验证**）

| 测试 | 验证 |
|------|------|
| `test_wb_profit_rate_lower_than_ozon` | **同商品 WB 利润率 < OZON 利润率** |
| `test_result_carries_platform` | `to_dict()["platform"] == "WB"` |
| `test_platform_param_in_init` | `Calculator(platform="WB")` 生效 |
| `test_backward_compat_no_platform` | 不传 platform 默认 OZON |
| `test_module_level_calculate_profit_with_platform` | 模块级函数也支持 platform |
| `test_unknown_platform_falls_back_to_ozon` | 未知平台不报错 |

**实测数据**（在测试中验证）：

| 平台 | 同输入 (¥25/₽1290/300g) | 利润 | 利润率 |
|------|------------------------|------|--------|
| OZON | ✅ | 49.33 元 | 40.2% |
| WB | ✅ | 34.28 元 | 27.9% |
| 差异 | — | **15.05 元 ↓30%** | — |

---

## 4. 测试设计原则

### 4.1 隔离原则

| 原则 | 实现 |
|------|------|
| **不依赖 Ollama** | `unittest.mock.patch("tools.sourcing_tools._llm_similarity")` |
| **不依赖网络** | ProfitCalculator 测试用 `use_live_fx=False` 跳过汇率 API |
| **历史快照不依赖数据库** | §3 的最初 89 个测试明细里 0 个写 DB；当前完整测试集已有 DB/API/迁移相关覆盖 |
| **不依赖文件系统** | 不读 CSV / 不读 backup |

### 4.2 确定性原则

```python
# ✅ 好：固定汇率
@pytest.fixture
def calc():
    return ProfitCalculator(config=ProfitConfig(rub_to_cny=0.078), use_live_fx=False)

# ❌ 坏：用实时汇率
def calc():
    return ProfitCalculator()  # 不同时刻汇率不同，测试不可复现
```

### 4.3 边界值原则

每个数值参数至少测：**极小 / 零 / 边界 / 极大 / 越界**：

```python
def test_score_always_in_range(self):
    for rate in [-2.0, -0.5, 0, 0.1, 0.5, 1.0, 5.0]:  # 覆盖负数/零/正常/极大
        s = calc_growth_score(rate, None)
        assert 0 <= s <= 100
```

### 4.4 mock 卫生

```python
def setup_method(self):
    _sim_cache.clear()    # 每测试前清缓存，防串扰

# patch 用 with 块，作用域明确
with patch("tools.sourcing_tools._llm_similarity", return_value=0.92):
    r = compare_product_similarity("A", "B")
```

### 4.5 命名规范

- `test_<行为>_<期望>` — `test_wb_commission_higher_than_ozon`
- 用类分组：`TestVerdicts` / `TestWeightEffect`
- 中文 docstring 描述业务含义

---

## 5. 覆盖率矩阵

### 5.1 已覆盖（单测）

| 模块 | 测试文件 | 覆盖度 |
|------|---------|--------|
| `services/profit_calculator.py` | test_profit_calculator + test_platform_config | ★★★★★ 95%+ |
| `services/platform_config.py` | test_platform_config | ★★★★★ 100% |
| `services/category_scorer.py` | test_category_scorer | ★★★★ 70%（3/5 子分） |
| `tools/sourcing_tools.py` (相似度) | test_similarity | ★★★★ 80% |
| `agents/ollama_client.py` (JSON 修复) | test_json_repair | ★★★★ 80% |

### 5.2 未覆盖（计划中）

| 模块 | 优先级 | 测试难点 |
|------|--------|---------|
| `services/exchange_rate.py` | 中 | 需 mock requests |
| `services/notifier.py` | 中 | 需 mock smtplib + requests |
| `services/daily_pipeline.py` | 高 | 需准备测试 DB fixture |
| `services/seerfar_importer.py` | 高 | 需准备测试 CSV |
| `tools/sourcing_tools.py` (其余 7 工具) | 中 | 部分依赖文件系统 |
| `agents/*` (LLM 部分) | 低 | LLM 输出非确定性，已 mock |
| `agents/orchestrator.py` (状态机) | **高** | 需 DB fixture + mock 子 agent |
| `agents/listing_agent.py` (两阶段) | 中 | 需 mock OllamaClient |
| `main.py` (API 端点) | **高** | 需 FastAPI TestClient |

### 5.3 当前估算

```
backend/services/    ~75% 行覆盖率
backend/tools/       ~50% 行覆盖率
backend/agents/      ~20% 行覆盖率（基础设施 + JSON 修复已测）
backend/main.py      ~0%（无 API 集成测试）

整体估算: ~35% 行覆盖率（业务核心 70%+）
```

---

## 6. 集成测试清单（手工）

> 起 backend 后跑下面 14 项，约 20 分钟。每项写明输入 / 期望 / 验证点。

### 6.1 环境准备

```powershell
# Terminal 1：起 Ollama（需先 ollama serve）
ollama list   # 确认 qwen3.5:latest 存在

# Terminal 2：起后端
cd C:\Users\yunchen12\Desktop\project2\backend
py -3 -m uvicorn main:app --reload --port 8000

# Terminal 3：跑测试
```

### 6.2 健康检查类（3 项）

#### IT-01 `/health`
```powershell
curl http://localhost:8000/health
# 期望: {"status": "ok"}
```

#### IT-02 Ollama 健康
```powershell
curl http://localhost:8000/api/agents/health
# 期望: 200 + {"ollama_ok": true, "models": [...]}
```

#### IT-03 平台配置
```powershell
curl http://localhost:8000/api/platforms
# 期望: 包含 OZON + WB 两个 profile，含费率、listing 规则、类目数
# 验证: WB.fees.commission_rate > OZON.fees.commission_rate
# 验证: WB.category_count.total ≈ 7257
```

### 6.3 数据层类（3 项）

#### IT-04 类目树
```powershell
curl "http://localhost:8000/api/categories/tree-root?platform=OZON" | head
curl "http://localhost:8000/api/categories/tree-root?platform=WB" | head
# 期望: 两个平台都有 L1 根类目返回
```

#### IT-05 Dashboard overview
```powershell
curl "http://localhost:8000/api/dashboard/overview?platform=OZON"
# 期望: 含 boards (opportunity/risk/change/cross_border) + kpis + market_status
```

#### IT-06 评分重算
```powershell
curl -X POST "http://localhost:8000/api/analysis/recalculate?platform=OZON"
# 期望: status=success, scored_count > 0, level_distribution 含 A+/A/B/C/D
```

### 6.4 服务类（2 项）

#### IT-07 利润计算（OZON vs WB 对比）
```powershell
# OZON
curl -X POST http://localhost:8000/api/services/profit `
  -H "Content-Type: application/json" `
  -d '{"purchase_price_cny":25,"sell_price_rub":1290,"weight_g":300}'

# WB（通过 candidate.platform 间接验证）
```
- 期望 OZON: profit_rate ≈ 0.40, verdict="通过"

#### IT-08 实时汇率
```powershell
curl "http://localhost:8000/api/services/exchange-rate"
# 期望: rub_to_cny 在 0.08-0.12 之间（2026 年正常区间）
```

### 6.5 Agent 类（4 项）

#### IT-09 选品决策（需有 category_daily 数据）
```powershell
curl -X POST http://localhost:8000/api/agents/product-selection `
  -H "Content-Type: application/json" `
  -d '{"platform":"OZON","level":3,"limit_pick":3}'
# 期望: status=success, data.picks 含 3 个候选, 写入 product_candidate 表
```

#### IT-10 市场简报
```powershell
curl -X POST http://localhost:8000/api/agents/market-brief `
  -H "Content-Type: application/json" `
  -d '{"platform":"OZON"}'
# 期望: data 含 title / hot_categories / risk_categories / actions
# 验证 prompt 含 "Ozon" 平台特性描述
```

#### IT-11 类目诊断
```powershell
curl -X POST http://localhost:8000/api/agents/category-diagnosis `
  -H "Content-Type: application/json" `
  -d '{"category_id":"15621031_200000933_115949936","platform":"OZON"}'
# 期望: opportunity_level + 优势/劣势/建议三段
```

#### IT-12 WB 平台 prompt 验证
```powershell
# 触发任意 Agent 时改 platform=WB，看 system_prompt 是否含 "Wildberries"
# 通过 agent_report 表查最新一条
sqlite3 data/seerfar.db "SELECT json_extract(output_json, '$.title') FROM agent_report WHERE platform='WB' ORDER BY id DESC LIMIT 1;"
```

### 6.6 编排器类（2 项）

#### IT-13 异步任务启动
```powershell
curl -X POST http://localhost:8000/api/orchestrator/jobs/start `
  -H "Content-Type: application/json" `
  -d '{"candidate_id":"<某个 SELECTED 候选>","target_price_rub":1290}'
# 期望: 返回 job_id

# 然后轮询状态
curl http://localhost:8000/api/orchestrator/jobs/<job_id>
# 期望: progress 字段递增；最终 state=READY_FOR_REVIEW
```

#### IT-14 每日流水线
```powershell
curl -X POST http://localhost:8000/api/ops/run-daily-pipeline `
  -H "Content-Type: application/json" `
  -d '{"do_orchestrate":false,"selection_opts":{"limit_pick":2}}'
# 期望: status=success, stages 含 import/score/selection
# 然后查历史
curl http://localhost:8000/api/ops/pipeline-runs | head
```

---

## 7. 端到端 happy path 测试

### E2E-1 完整候选生命周期

**预期总时长**：5-10 分钟（取决于 LLM 速度）

```
[Step 1] 准备测试候选
  ↓
  py reset_candidate.py single cand_test_001   (或新建)

[Step 2] 跑全流程
  ↓
  curl -X POST http://localhost:8000/api/orchestrator/run-full \
    -d '{"candidate_id":"cand_test_001","target_price_rub":1290}'

[Step 3] 验证状态机推进
  ↓
  sqlite3 data/seerfar.db "
    SELECT candidate_id, status, current_stage FROM product_candidate
    WHERE candidate_id='cand_test_001'
  "
  期望: status=READY_FOR_REVIEW, current_stage=listing

[Step 4] 验证副产物
  ↓
  py view_candidate.py cand_test_001
  期望输出含:
    - sourcing_task 1 个 (17+ 步)
    - supplier_candidate 3+ 个
    - extra_json.profit_result.verdict="通过"
    - extra_json.listing.title_ru (俄语标题)
    - extra_json.listing.image_brief 5 张

[Step 5] 验证通知
  ↓
  （如配了钉钉/邮件）
  期望: 收到 "[Seerfar] 候选就绪" 消息
```

### E2E-2 跨平台编排（WB 候选）

```
插入 WB 候选:
  INSERT INTO product_candidate
    (candidate_id, platform, name_cn, ..., status)
  VALUES
    ('cand_wb_001', 'WB', '婴幼儿短裤', ..., 'SELECTED')

跑全流程:
  POST /api/orchestrator/run-full {"candidate_id":"cand_wb_001"}

验证:
  - extra_json.profit_result.platform == "WB"
  - extra_json.profit_result.profit_rate 比同 OZON 低 ~10%
  - extra_json.listing.title_ru 长度 ≤ 60（WB 硬限制）
  - extra_json.listing.image_brief 数量 = 8（WB 默认）
```

### E2E-3 备份恢复

```powershell
# 备份
py backup_db.py backup
# 期望: 输出 backup 文件路径，大小 ~10MB

# 验证
py backup_db.py verify data/backups/<file.db>
# 期望: 显示 27 张表 + 各表行数

# 故意删一条记录
sqlite3 data/seerfar.db "DELETE FROM category_pool WHERE id=1"

# 恢复
py backup_db.py restore data/backups/<file.db>
# 期望: 自动先备份当前库 + 恢复成功 + 验证 27 张表存在
```

---

## 8. 回归测试用例库

> 每个真实历史 bug 都固化为永久回归测试，避免再次复现。

| # | Bug 描述 | 固化测试 | 位置 |
|---|---------|---------|------|
| **R-1** | LLM 返回 1.5 / -0.3 等出格 similarity 分数被直接传出 | `test_score_clamped_to_0_1` + `test_score_clamped_negative` | test_similarity.py |
| **R-2** | 宽袜圈 40g 被按 300g 默认算头程，PROFIT_FAIL 误判 | `test_first_mile_formula` + Orchestrator `_lookup_weight_g` 三级回退 | test_profit_calculator.py |
| **R-3** | qwen3.5 + format=json 返回空 content | OllamaClient `thinking=False` + `_parse_json_robust` 8 模式 | test_json_repair.py |
| **R-4** | LLM 输出漏逗号 `{"a":1 "b":2}` 解析失败 | `test_missing_comma_between_keys` | test_json_repair.py |
| **R-5** | LLM 输出尾随逗号 | `test_trailing_comma_in_object/array` | test_json_repair.py |
| **R-6** | Profit Score 黄金区间 300-1500₽ 设计被误测 | `test_sweet_spot_price_high_score` | test_category_scorer.py |
| **R-7** | WB 平台被当 OZON 算费率（佣金低估 4 个点） | `test_wb_profit_rate_lower_than_ozon` + Orchestrator 按 `cand.platform` 选 calculator | test_platform_config.py |

---

## 9. 性能基准

### 9.1 单元测试本身

```
89 passed in 0.46s
平均每测试: 5.2 ms
```

### 9.2 服务层调用基准

| 操作 | 耗时 | 说明 |
|------|------|------|
| ProfitCalculator.calculate() | < 1ms | 纯数学 |
| ngram_similarity (两个 20 字串) | < 1ms | 纯 Python |
| LLM similarity (qwen3.5) | 1.5-3s | Ollama 推理 |
| LLM similarity (缓存命中) | < 0.1ms | dict 查找 |
| CategoryScorer.recalculate (200 条) | ~0.5s | 数据库批量 |
| SeerfarImporter (200 行 CSV) | ~1s | 含解析 |

### 9.3 Agent 调用基准（qwen3.5 + RTX 4090）

| Agent | 耗时 | LLM 调用数 |
|-------|------|-----------|
| MarketBriefAgent | 8-15s | 1 |
| CategoryDiagnosisAgent | 5-10s | 1 |
| ProductSelectionAgent | 15-25s | 1 |
| ListingAgent (两阶段) | 30-60s | 2 |
| SourcingReActAgent (完整 17 步) | 2-4 min | 17+ |
| Orchestrator run_full (单候选) | 5-8 min | ~25 |

### 9.4 流水线基准

| 阶段 | 耗时（5 候选） |
|------|--------------|
| Import (700 行 5 CSV) | 5s |
| Score (200 类目) | 0.5s |
| Selection (LLM) | 20s |
| Orchestrate (5 候选并行) | 7-12 min |
| **总计** | ~10-15 min |

### 9.5 数据库基准

| 操作 | 耗时 |
|------|------|
| `category_tree` 全量查询 (17073 行) | ~50ms |
| `product_candidate` 详情 + JOIN 3 表 | ~10ms |
| WAL 模式下并发写 | 无 503 |
| 10MB DB 全量备份 | < 1s |

---

## 10. 前端测试

### 10.1 当前状态

> 暂无自动化前端测试，纯靠手工浏览器验证。

### 10.2 手工测试清单（dashboard.html）

| 测试 | 验证点 |
|------|--------|
| FE-01 启动 | 类目树加载，KPI 显示 |
| FE-02 平台切换 OZON ↔ WB | 数据/类目树刷新，无残留 |
| FE-03 类目搜索 | 中俄文模糊匹配 |
| FE-04 4 个 chip 筛选 | 高机会/高增长/高跨境/高风险 切换有效果 |
| FE-05 类目点击 → 市场分析 Tab | 4 张图表渲染 |
| FE-06 L3 类目 → 竞品 Tab | Top 50 列表 + 品牌图（真实数据） |
| FE-07 L3 类目 → 关键词 Tab | 热搜词表（真实数据） |
| FE-08 AI 诊断按钮 | 弹窗 + qwen3 输出 |
| FE-09 加入测品池 | localStorage + API 双写 |

### 10.3 手工测试清单（react_replay.html）

| 测试 | 验证点 |
|------|--------|
| FE-10 🏠 市场总览 | 4 张榜单可视化 |
| FE-11 点榜单某行 → AI 诊断弹窗 | 调 CategoryDiagnosis |
| FE-12 📰 今日市场简报 | 调 MarketBriefAgent |
| FE-13 📅 今日运营 | 5s 自动刷新进度条 |
| FE-14 📈 多日趋势 | 7/14/30/90 切换 + 状态机图 + LLM 用量 |
| FE-15 ⚙️ 任务监控 | 5s 自动刷新 + 取消任务 |
| FE-16 候选详情完整回放 | 决策回放 grid + ReAct 17 步 + listing 6 个复制按钮 |
| FE-17 6 个复制按钮 | 标题/关键词/卖点/详情/全俄文/Markdown 全部可复制 |

---

## 11. 故障排查 FAQ

### Q1 `ModuleNotFoundError: No module named 'services'`
```
原因: 没在 backend/ 目录下跑测试
解法: cd backend && py -3 -m pytest tests/
     或确保 conftest.py 把 backend/ 加入 sys.path
```

### Q2 `ImportError: cannot import name '_llm_similarity'`
```
原因: tools/sourcing_tools.py 改名/删除了函数
解法: 测试 mock 路径要跟函数实际位置一致
      patch("tools.sourcing_tools._llm_similarity", ...)
```

### Q3 测试偶尔失败（test_*_marginal）
```
原因: ProfitCalculator 用了真实汇率（use_live_fx=True）
解法: fixture 显式 use_live_fx=False + 固定 rub_to_cny
```

### Q4 `_sim_cache` 串扰导致测试失败
```
原因: 第 1 个测试结果被缓存，第 2 个测试 patch 不生效
解法: 每个测试 setup_method 显式 _sim_cache.clear()
      或在 patch 时用不同的输入字符串
```

### Q5 测试很慢（> 5s）
```
原因: 测试里真的调了 LLM 或网络
解法: grep "OllamaClient\|requests.get\|urlopen" tests/
      所有外部依赖必须 mock
```

### Q6 `UnicodeEncodeError: 'gbk' codec can't encode '₽'`
```
原因: Windows 终端默认 GBK 编码，遇到 ₽ 符号崩
解法: 代码 OK，仅是 print 输出问题
     PowerShell: chcp 65001
     或测试断言不用 print 直接 assert
```

### Q7 平台测试 `test_wb_profit_rate_lower_than_ozon` 失败
```
原因: ProfitConfig 默认参数被改了
解法: 检查 WB.commission_rate 是否仍 > OZON.commission_rate
     在 platform_config.py 调整即可
```

---

## 12. 未来测试规划

### 12.1 短期（1 周）

| 任务 | 收益 | 工作量 |
|------|------|--------|
| `test_exchange_rate.py` | 防 API 失效崩溃 | 2h |
| `test_notifier.py` | mock smtplib/钉钉 | 2h |
| `test_seerfar_importer.py` | 12 种解析器边界 | 3h |
| API 集成测试 (FastAPI TestClient) | 防 API contract 破坏 | 4h |

### 12.2 中期（1 月）

| 任务 | 收益 | 工作量 |
|------|------|--------|
| Orchestrator 状态机端到端（mock LLM） | 防业务流回归 | 1 day |
| Listing two-stage 测试（mock OllamaClient） | 防 stage1→stage2 衔接出问题 | 1 day |
| CI/CD 集成 GitHub Actions | 每 PR 自动跑测试 | 半天 |
| 性能回归测试（benchmark） | 防优化退化 | 半天 |

### 12.3 长期（3 月+）

| 任务 | 收益 |
|------|------|
| 前端 Playwright/Cypress 测试 | 自动化 FE-01 ~ FE-17 |
| 端到端契约测试（OZON 真实 API） | 检测平台 API 变更 |
| 负载测试（k6/locust） | 并发安全 + DB 锁验证 |
| Chaos 测试（Ollama 中断 / 网络抖动） | 真实容错验证 |

---

## 测试统计速查

```
单元测试:           <!--stat:tests-->616<!--/stat--> 个 / <!--stat:test_files-->55<!--/stat--> 文件
全部通过耗时:        ~12 秒
通过率:              100%
外部依赖:            0（全 mock）

回归 bug 固化:       7 个真实历史 bug
集成测试清单:        14 项手工
端到端 happy path:   3 个完整流程
前端手工测试:        17 项

覆盖率（估算）:
  services/         ~75%
  tools/            ~50%
  agents/           ~20%
  main.py            ~0%
  整体              ~35%（核心业务 70%+）

性能基准:
  纯函数            < 1ms
  LLM (qwen3.5)     2-3s/次
  完整流水线        10-15 min
```

---

> 文档最初生成于 **2026-05-27**，当前统计已在 **2026-06-08** 同步。
> 跑测试：`C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe -m pytest backend\tests -q --tb=short`
