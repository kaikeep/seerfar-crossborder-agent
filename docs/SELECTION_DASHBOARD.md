# 选品漏斗看板（selection_dashboard）

> 单文件离线看板，把 Seerfar 6 张表（类目 / 关键词 / 标签 / 商品 / 品牌 / 店铺）按"漏斗顺序"组织在一起，给运营每天上班用的入口。
> 2026-06-08 复核：`selection_data.js` 是生成产物且当前被 gitignore；本机双击可用，Docker/CI/Web 镜像必须先运行生成器、提交产物、挂载产物，或改成运行时下载。这个看板是规则数据入口，不依赖 LLM；它的职责是把候选送进后端工作流。

---

## 1. 用途

不接入 SQLite、不依赖 backend、不需要起服务器。运营只需要：

1. 每天导出 6 张 Seerfar CSV 放到 `data/date_now/`
2. 跑一次 `python build_selection_data.py`
3. 双击 `selection_dashboard.html`

> 看板是只读的，不替代 backend 工作流的"找货源 / 算利润 / 写 listing / 发布预览"链路——它只负责把数据组织成"今天先看哪些 SKU"。

---

## 2. 文件清单

| 路径 | 作用 |
|------|------|
| `selection_dashboard.html` | 单文件看板（HTML + CSS + JS） |
| `build_selection_data.py` | 数据生成器（CSV → 评分 → JS） |
| `selection_data.js` | 由生成器写出，`window.SEERFAR_DATA = {...}`；当前是生成资产，不应假设干净仓库自带 |
| `data/date_now/Seerfar-*.csv` | 数据源，6 个文件 |

---

## 3. 6 张 CSV 的对应关系

生成器靠**文件名前缀**匹配，与日期后缀无关：

| Source key | 文件前缀 | 行数级别 | 用途 |
|------------|---------|---------|------|
| `category` | `Seerfar-CategoryReport*.csv` | 200 / 2000 | 类目机会评分 |
| `market`   | `Seerfar-Market*.csv`         | 200 / 2000 | 验证需求（搜索热度） |
| `hashtag`  | `Seerfar-Hashtag*.csv`        | 200 / 2000 | 标签 / 场景 / 人群词 |
| `product`  | `Seerfar-Product*.csv`        | 200 / 2000 | 候选 SKU 评分 |
| `brand`    | `Seerfar-BrandReport*.csv`    | 200 / 2000 | 排除品牌垄断 |
| `shop`     | `Seerfar-ShopReport*.csv`     | 200 / 2000 | 排除店铺锁死类目 |

文件名带有日期戳。生成器逻辑：
- `--date 20260526` 锁定某一天
- 不带参数 → 取每个 source 最新的（按文件名排序）

---

## 4. 评分模型

落在 `build_selection_data.py` 的 `score_category` / `score_product`。

### 4.1 类目机会分（满分 100）

| 维度 | 权重 | 计算 |
|------|-----|------|
| 需求 | 30 | `log10(销售额) / 9 * 30` → 销售额越高分越高，对数压缩避免极值碾压 |
| 增长 | 25 | `(销售额增长率 + 销量增长率) / 2 / 50 * 25` → 平均 50% 增长打满 |
| 竞争 | 20 | 品牌数 ≥ 20 满分；竞品 > 5000 扣 |
| 利润/物流 | 15 | 均价 800-5000 ₽ 加分 + 平均重量 ≤ 1000 g + 体积 ≤ 5 L |
| 风险 | 10 | 退货率 > 25% 扣分；转化集中度 > 60% 扣分 |

### 4.2 商品机会分（满分 100）

| 维度 | 权重 |
|------|-----|
| 销量 | 20（`log10(销量) / 4 * 20`） |
| 增长 | 20 |
| 利润 | 15（毛利率 ≥ 35% 满分） |
| 竞争 | 20（评论 30-1500 最佳） |
| 转化 | 15（加购率 + 转化率） |
| 物流风险 | 10（退货率 / 重量 / 体积） |

### 4.3 分级阈值

| 级 | 阈值 | 建议动作 |
|----|------|---------|
| A | ≥ 80 | 立即找 1688 / 工厂打样 |
| B | ≥ 65 | 加入观察池，跟踪 7-14 天 |
| C | ≥ 50 | 只做记录，不优先 |
| D | < 50 | 淘汰 |

### 4.4 改阈值的位置

`build_selection_data.py`：
- `score_category()` 函数体（约 230-280 行）
- `score_product()` 函数体（约 285-325 行）
- `grade_of()` 改边界

改完直接重跑 `python build_selection_data.py`，刷新浏览器即可。

---

## 5. 看板交互

### 5.1 左侧 6 步漏斗
点哪个进哪层。每步显示"x 条"。

### 5.2 顶部 KPI
- A 级类目数 / A 级商品数 / B 级商品数
- 候选关键词数 / 头部品牌数

### 5.3 工具栏
- **搜索框**：中俄文都行（关键词列是俄文原词）
- **A/B/C/D chip**：只有评分层（类目、商品）显示
- **排序下拉 + 列头点击**：所有数值列可排序

### 5.4 表格行为
- A 级行有绿色渐变背景
- 商品图缩略图、标题点击直链 Ozon 详情页
- 默认仅渲染前 500 行（防卡顿），超过提示收窄筛选

---

## 6. 数据归一化

CSV 里的字段是字符串，`build_selection_data.py` 用三个 helper 统一处理：

| 函数 | 输入示例 | 输出 |
|------|---------|------|
| `parse_number` | `"484846500₽"`, `"4.87E8"`, `"177 g"`, `"1.2 kg"`, `"1 L"` | `float`（克 / 升单位统一） |
| `parse_pct` | `"84%"`, `"-12%"` | `84.0`, `-12.0`（直接是百分点数） |
| `parse_years` | `"3 年"`, `"6 个月"` | `3.0`, `0.5` |

空字符串、`"-"`, `"—"`, `"/"`, `"N/A"`, `"null"` → `None`。

---

## 7. 增加新的数据层

比如有了"日趋势"数据想加第 7 层：

1. 在 `build_selection_data.py` 加 `norm_trend()` 函数和 `SOURCES["trend"] = "TrendReport"`
2. 在 `selection_dashboard.html` 的 `LAYERS` 数组加一项：
   ```js
   {
     id: 'trend', name: '7 · 日趋势', dataKey: 'trend',
     desc: '...',
     cols: [...]
   }
   ```
3. 重跑生成器、刷新浏览器

不需要改 HTML 主体逻辑。

---

## 8. 与 backend 的边界

**目前看板不调任何 backend API**。这是有意为之：
- 看板的失败不会影响后端 Agent
- 后端的失败不会影响运营开看板
- 数据冷启动门槛低（只要有 CSV 就能看）

**预留的对接点**：每个 product 行有 `sku`，将来如果想"点 A 级商品 → 发起 Sourcing 流程"，可以在前端加按钮 POST 到 `/api/sourcing/start`，把 SKU 列表交给已有的 Sourcing Agent。

---

## 9. 故障排查

| 现象 | 原因 | 处理 |
|------|------|------|
| 看板提示"未找到 selection_data.js" | 没跑生成器 | `python build_selection_data.py` |
| KPI 全是 0 | CSV 在错的目录 | 检查 `data/date_now/Seerfar-*.csv` |
| 数字显示"—" | 那个字段在 CSV 里是空 | 看 `build_selection_data.py` 的 `parse_*` 是否解析失败 |
| 浏览器加载慢 | .js 6+ MB（2000 行 × 6 表） | 生成器加 `--rows 500` 截断（待实现） |
| 默认排序不是销售额 | 评分层默认按 score | 单击列头切换；不喜欢可改 `LAYERS[i].defaultSort` |

---

## 10. 相关进度日志

- [2026-05-28](../progress/2026-05-28.md) — 首次实现：登录闭环 + 看板 + 评分模型
