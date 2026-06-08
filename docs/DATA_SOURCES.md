# Seerfar 数据源字典与审计

> 截至 **2026-06-08** · 基于真实 CSV（`data/date_now/`）+ 导入器（`backend/services/seerfar_importer.py`）逐项核对。
> 目的：讲清 6 张 Seerfar 报表**真实是什么粒度、哪些被消化、解析对不对、有哪些认知坑**。

> 资产边界：本文描述的数据文件多为运行时/生成/导出资产，不等同于干净 Git checkout 中一定存在。`selection_data.js`、`categoryTree.txt`、`data/mapping/*` 等资产在 Docker/CI/生产环境中需要明确生成、提交、挂载或下载策略。偏好模型/OPE 不能替代数据采集；没有 `decision_event` 和真实反馈时只能报告未就绪。

## 一句话结论

> Seerfar 导出 **6 张报表**，系统实际只消化 **3.5 张**（类目 / 商品 / 市场，外加标签混入关键词表）；**品牌、店铺两张从未被导入**。已接报表的数值解析（百分比 / 金额 / 单位）**是对的**，但有 3 处语义认知坑。

---

## 二、6 张报表的真实命运

| Seerfar 报表 | 文件名关键词 | 真实粒度 | CSV 行数 | 列数 | 入库表 | 状态 |
|---|---|---|---|---|---|---|
| 类目 CategoryReport | `categoryreport` | **L3 类目** | ~4003 | 22 | `category_daily` | ✅ 导入 |
| 商品 Product | `product` | **SKU（单品）** | ~6005 | 32 | `seller_top100_daily` | ✅ 导入 |
| 市场 Market | `market` | 类目级**搜索词** | ~6000 | 21 | `category_keyword_daily` | ✅ 导入 |
| 标签 Hashtag | `hashtag` | 类目级**标签词** | ~5992 | 15 | `category_keyword_daily` | ⚠️ 混入关键词表 |
| 品牌 Brand | — | 品牌 | 2000 | 18 | — | ❌ **未导入** |
| 店铺 Shop | — | 店铺 | 2000 | 18 | — | ❌ **未导入** |

依据：`detect_type()` 只认 `categoryreport/product/market/hashtag`，无 brand/shop 分支 → 返回 `None` → 跳过。

> ⚠️ **命名坑**：`seller_top100_daily` 名字像"店铺榜"，实际装的是**商品 SKU 榜**（有 `sku`/`title`/`detail_url`/单品销量），且每行带 `category_id`——它是连接"类目分析"与"真实单品"的桥。

---

## 三、数据粒度层次（`category_id` 是脊柱）

```
类目 L3  (category_daily)                ← 选赛道：盘子多大/增长/竞争/退货
  │ category_id（几乎每张表都有的连接键）
  ├──< 真实爆品 SKU (seller_top100_daily)   ← 选具体品 + 看竞品（自带真实销量验证）
  │       │ sku
  │       └──< SKU 关键词 (sku_keyword_daily, 空)  ← 等 API/报表灌入
  └──< 类目热搜词 (category_keyword_daily)  ← 喂 listing（L3 级，偏稀疏 ~2 词/类目）

横切维度（未导入）：品牌 Brand / 店铺 Shop / 标签 Hashtag
```

连接键：类目↔SKU 靠 `category_id`；SKU↔SKU关键词靠 `sku`。

---

## 四、✅ 已验证正确的解析

| 项 | 行为 | 结论 |
|---|---|---|
| 百分比 | `"40%" → 0.40`、`"17.4%" → 0.174`（`parse_percent` 除 100） | ✅ 与阈值（如 return_rate 0.35）可正确比较 |
| 金额 | `"9325592471₽" → 9325592471.0`（剥 ₽/¥/逗号） | ✅ |
| 重量/体积 | `"332 g"→332`、`"1.5 kg"→1500`、`"1.5 L"→1.5`、`"500 ml"→0.5` | ✅ |
| 报表映射 | 类目/商品/市场各进对表 | ✅ |
| 类目层级 | `category_daily` 全部是 L3 | ✅ |

---

## 五、⚠️ 认知坑 / 风险（已知，待修）

1. **`*_daily` 表名 vs 实为「30 天聚合值」**
   每行是近 30 天滚动窗口的累计值（销售额上亿、销量数十万），**不是单日**。表名 `category_daily` / 字段 `snapshot_date` 有误导。
   现状：评分用相对排名，未踩雷；但任何"当日销量 × 30"式计算都会错 30 倍。→ 建议在表注释标明"30 天窗口"。

2. **`category_id` 靠中文名精确匹配反查——脆弱**（✅ 已体检 2026-06-03：虚惊）
   `parse_cn_name(类目列)` → `category_tree WHERE cn_title=?` 精确匹配；匹配不上则 `category_id=NULL` 仍插入。
   **体检结果**：`category_daily`/`seller_top100_daily`/`category_keyword_daily` 三表 `category_id` NULL 率 **均 0%**，脊柱健康，此风险目前**未发生**。机制仍脆弱 → 换新数据/新类目时建议复检这一条查询。

3. **Hashtag 污染关键词表**（✅ 已修 2026-06-03）
   标签词 `#подарок` 与真实搜索词 `футболка женская` 混在同一张 `category_keyword_daily`。**实测 15.7%(409/2609) 为 `#` 开头。**
   **修法**：读取端(listing_agent / keyword_suggestion / category_strategy / 关键词 API 端点)的查询统一加 `AND keyword NOT LIKE '#%'` 滤掉标签。无需改表/重导。测试 `test_keyword_hashtag_filter.py`。
   未做：表里仍混存(没删),只是"真实搜索词"读取时排除；若将来要正式用标签,再考虑加 `keyword_type` 列。

4. **增长率离群值未处理**
   商品报表存在 `销售额增长率 46774%`（新品低基数）→ 解析为 467.74。若线性用于评分，单个新品会霸榜。→ 建议截断/分位归一。

5. **行数并非统一 2000**
   实际：类目 4003 / 市场 6000 / 商品 6005 / 标签 5992 / 品牌 2000 / 店铺 2000。可能含双平台或多日。且 **CSV 行数 > 入库行数**（如 Product 6005 → `seller_top100_daily` 2200），差异源于平台过滤/去重——**待核实**，建议确认没误删。

---

## 六、两条选品路径（数据规划要点）

| 路径 | 数据源 | 现状 |
|---|---|---|
| 自上而下：选好类目 → 1688 找货做新品 | `category_daily` 评分 | ✅ ProductSelectionAgent 在用 |
| 自下而上：看真实爆品 SKU → 反向找同款/改良 | `seller_top100_daily`（2200 真实爆品） | ❌ **已导入但未做成选品入口** |

> 不是"类目还是 SKU"二选一：**类目数据选赛道，SKU 榜选具体品**，靠 `category_id` 串联。当前缺的是把闲置的爆品榜接成第二条选品入口。

---

## 七、待办优先级

| 优先 | 动作 | 价值 |
|---|---|---|
| ✅ 已做 | ~~体检 `category_id` NULL 率~~ → 实测 0%，脊柱健康（虚惊） | 脊柱健康度，断了上层全废 |
| ✅ 已做 | ~~Hashtag 从关键词表拆出~~ → 读取端 `keyword NOT LIKE '#%'` 过滤（实测污染 15.7%） | 直接提升 listing 关键词质量 |
| 🟡 P1 | 接入 Brand / Shop 报表 | 已在导出却白白浪费；品牌集中度/店铺竞争是真信号 |
| 🟡 P1 | `*_daily` 表名/字段注释标明"30 天窗口" | 拆雷，防误用 |
| 🟡 P1 | 把 `seller_top100_daily` 接成第二条选品入口 | 用上 2200 个市场已验证爆品 |
| 🟢 P2 | 增长率截断/分位归一 | 防离群值霸榜 |

---

## 八、数据通道分工（curl 管广度 / API 管深度）

项目有**两套 Seerfar 数据通道**，本质不同，必须分工，否则烧穿付费额度：

| 通道 | 地址 | 成本 | 取数方式 | 依赖 |
|---|---|---|---|---|
| **curl/CSV 导出** | `biz.seerfar.com/.../export?format=csv`（见 `backend/data/seerfar_config/*.curl.txt`） | **免费** | 一次拉**全市场 top 2000-6000 行**批量快照 | Playwright 登录态（cookie 会过期、易被限） |
| **Open API** | `api.seerfar.cn/open-api/*` | **付费**（按调用烧额度，耗尽 `code 8000`） | 按 SKU/类目/关键词**精准单点**查询 | 稳定 API Key（无需登录，见 `services/seerfar_client.py`） |

### 核心原则

> **广度扫描走 curl（免费批量），深度精准走 API（付费按需）。绝不用付费 API 复刻全市场扫描。**
>
> 账：CSV 一次免费给 2000 行；同样 2000 行用 API ≈ 20 页 × 烧额度 × 每天 × 双平台 → 几百额度/天，撑不住。付费额度只留给 CSV 做不到的事。

### 决策矩阵（逐数据类型）

| 数据 | 入库表 | 来源 | 理由 |
|---|---|---|---|
| 类目榜（全市场 top） | `category_daily` | 🟢 **curl** | 全市场扫描，批量免费 |
| 热销榜单 / SKU 榜（全市场 top） | `seller_top100_daily` | 🟢 **curl 为主** | 批量免费；要精准筛选（轻小件+高毛利）时 API `productReport` 按需补 |
| 市场热词（全市场 top） | `category_keyword_daily` | 🟢 **curl** | 全市场关键词扫描 |
| 标签 Hashtag / 品牌 / 店铺榜 | （混入 / 未导入） | 🟢 **curl** | 批量扫描免费 |
| **SKU 级真实关键词** | `sku_keyword_daily` | 🔴 **必须 API** | `keyword/backSearch`，CSV 无此能力，唯一来源；修 listing 准确性 |
| **竞品每日销量趋势** | `competitor_sales_trend`（待建） | 🔴 **必须 API** | `product/detail` 的 `salesTrend`，CSV 只有 30 天聚合 |
| 单类目 / 单店铺实时下钻 | 按需 | 🟡 **API 按需** | `category/detail`、`shop/detail` 补 CSV 快照空窗 |
| 关键词扩词 | listing 用 | 🟡 **API 按需** | `keyword/mining` 带搜索量背书 |
| 额度监控 | — | 🟡 **API** | `quota` |

### 只有 API 能做的 3 件事（额度花这）

1. **`keyword/backSearch`**（SKU → 真实带量搜索词 + 曝光/转化贡献度 + 排名）——CSV 的关键词报表是类目级，给不了 SKU 级。
2. **`product/detail`**（SKU → 每日销量趋势）——真实市场销量信号，CSV 只有单行聚合。
3. **按需实时单点**（单类目/竞品/店铺最新数据）——CSV 是 T+1 全量快照。

### 成本红线（绝不做）

- ❌ 用 API 拉全市场榜单/热词（curl 免费搞定，API 烧穿额度）
- ❌ 循环里批量反查 SKU 且不缓存（已用 7 天缓存 + 额度守卫兜住）

### 混合架构

```
定期（免费批量）curl → category_daily / seller_top100_daily / category_keyword_daily (+brand/shop)
                       ← 全市场广度扫描，建"赛道地图"
按需（付费精准，仅对已锁定的少数目标）
   ├─ keyword/backSearch  类目 top 竞品 SKU → sku_keyword_daily → 喂 listing
   ├─ product/detail      候选对标竞品 SKU → 每日销量趋势 → 验证/归因
   └─ category/detail     需要时补查最新单类目
```
**心法**：curl 当"免费全市场雷达"圈出少数目标，API 当"付费精确制导"只对目标开火。

### 规划：竞品每日销量趋势（`product/detail` → 新表）

把 `product/detail` 的 `salesTrendVOList` 落一张新表，给候选验证 / 学习闭环喂真实销量信号（不依赖 Ozon 卖家凭证）：

```
competitor_sales_trend
  platform, sku, date, sales, revenue, price, review_count, review_rating, stock,
  fetched_at
  UNIQUE(platform, sku, date)
```
- 入口：`product/detail/search/{ozon|wb}`，按需对"候选对标的竞品 SKU"拉取，缓存优先。
- 用途：候选 SKU 的真实日销曲线 → ML 偏好/销量归因的 L2 信号；与 `decision_event.outcome_json` 衔接。
- 状态：⚪ 规划中（客户端骨架已支持扩展，待加 `product_detail()` 方法 + 该表 + 富集服务）。

---

## 附：字段速查（已接的 3 张表关键列）

- **category_daily**（类目）：`category_id` `category_name` `revenue` `revenue_growth_rate` `cross_border_share` `sales` `sales_growth_rate` `avg_price` `rival_count` `product_count` `brand_count` `return_rate` `seasonality` `weight` `volume`
- **seller_top100_daily**（SKU 榜）：`sku` `title` `detail_url` `category_id` `brand` `price` `sales` `revenue` `gross_margin` `add_to_cart_rate` `order_conversion_rate` `return_rate` `weight` `volume` `shop` `seller_type` `shipping` `review_count` `rating` `listed_at`
- **category_keyword_daily**（市场热词 + 标签混入）：`category_id` `keyword` `monthly_search_heat` `monthly_search_growth` `avg_price` `sales` `revenue` `rival_count` `product_count` `review_count` `return_rate`
- **sku_keyword_daily**（空，SKU 级，待灌）：`sku` `category_id` `keyword` `exposure_share` `conversion_share` `cart_count` `position_rank` `title_density` `keyword_type` `return_rate`
