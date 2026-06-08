# Ozon 上架规范

> 版本：2026-06-08
> 定位：定义从 READY_FOR_REVIEW 到 Ozon real PUBLISHED 的发布前准备、预览、人工确认、提交、轮询和失败恢复流程。  
> 核心原则：真实上架不可逆，必须 prepare -> preview -> confirm -> publish。

> 2026-06-08 工程复核：Ozon mock/real 接入层、发布任务表、类目属性规格、内容评分反馈补属性环均已存在；真实稳定发布仍卡在卖家凭证、类目/属性必填项、图片公网托管、合同币种/库存/仓库校验。图片托管代码使用 `IMAGE_HOST_*` 与 `boto3`，当前部署环境变量仍有 `S3_*` 口径，且 API requirements 未列 `boto3`；上线前必须统一。

---

## 1. 为什么上架必须单独规范

Listing 生成成功，不代表可以上架。

2026-06-08 当前口径：

- `category_attr_spec.py` 负责读取目标类目的真实属性表，并对必填字典属性做保守自动补齐。
- `ozon_score_booster.py` 负责发布后读取内容评分，按 Ozon 提示补属性并重提。
- 这些能力是发布质量辅助，不等于绕过人工确认；真实发布仍必须走 prepare -> preview -> confirm -> publish。

一个候选可能已经有：

```text
俄语标题
卖点
描述
关键词
图片 brief
价格建议
```

但 Ozon real publish 还需要：

```text
description_category_id
type_id
必填属性
字典属性合法值
真实公网图片 URL
合同币种价格
重量
尺寸
VAT
库存/仓库
品牌合规
类目合规
```

所以 `READY_FOR_REVIEW` 只代表内容可审核，不代表可以发布。

推荐新增状态：

```text
READY_FOR_REVIEW
PUBLISH_PREPARING
PUBLISH_READY
PUBLISHING
PUBLISHED
PUBLISH_FAILED
```

---

## 2. 上架总流程

```mermaid
flowchart TD
    A["READY_FOR_REVIEW"] --> B["publish-prepare"]
    B --> C["拉 Ozon 类目/属性"]
    C --> D["映射属性/价格/图片"]
    D --> E["publish-preview"]
    E --> F{"ready?"}
    F -- 否 --> G["人工补缺项"]
    G --> B
    F -- 是 --> H["人工确认"]
    H --> I["publish-confirm"]
    I --> J["提交 Ozon"]
    J --> K["轮询状态"]
    K --> L{"结果"}
    L -- 成功 --> M["PUBLISHED"]
    L -- 失败 --> N["PUBLISH_FAILED"]
```

---

## 3. 三步发布模型

## 3.1 prepare

目标：把业务资料转换成 Ozon 可接受的上架参数。

输入：

```json
{
  "candidate_id": "cand_x",
  "description_category_id": 17028646,
  "type_id": 91810,
  "target_margin": 0.3,
  "brand": "Нет бренда",
  "attr_values": {}
}
```

处理：

- 读取候选 listing。
- 读取供应商采购价和重量。
- 读取/计算价格。
- 拉 Ozon 属性表。
- 映射必填属性和可选属性。
- 检查图片。
- 生成 overrides。
- 调用 preview。

输出：

```json
{
  "ok": true,
  "ready": false,
  "overrides": {},
  "attributes_missing": [],
  "preview": {}
}
```

## 3.2 preview

目标：只构造 Ozon item，不提交。

必须返回：

```json
{
  "ok": true,
  "mode": "real",
  "ready": false,
  "missing": [],
  "summary": {
    "offer_id": "cand_x",
    "name": "...",
    "price": "129",
    "currency": "CNY",
    "images": 5,
    "attributes": 12,
    "description_category_id": 17028646,
    "type_id": 91810
  },
  "item": {}
}
```

## 3.3 confirm/publish

目标：真实提交。

必须满足：

```text
preview.ready == true
user_confirmed == true
mode == real 时权限 publish:ozon
payload 与 preview 一致或有明确 diff
```

---

## 4. API 设计

推荐新增：

```text
POST /api/candidates/{candidate_id}/publish-prepare
POST /api/candidates/{candidate_id}/publish-preview
POST /api/candidates/{candidate_id}/publish-confirm
GET  /api/candidates/{candidate_id}/publish-status
GET  /api/candidates/{candidate_id}/publish-tasks
```

### 4.1 publish-prepare

请求：

```json
{
  "description_category_id": 17028646,
  "type_id": 91810,
  "price_cny": 129,
  "target_margin": 0.3,
  "brand": "Нет бренда",
  "attr_values": {
    "颜色": "Черный",
    "Размер": "M"
  }
}
```

### 4.2 publish-preview

请求：

```json
{
  "overrides": {
    "description_category_id": 17028646,
    "type_id": 91810,
    "images": ["https://..."],
    "price": 129,
    "currency_code": "CNY",
    "attributes": []
  }
}
```

### 4.3 publish-confirm

请求：

```json
{
  "overrides": {},
  "confirm": true,
  "confirm_text": "I understand this will submit to real Ozon"
}
```

---

## 5. Ozon item 字段

### 5.1 基础字段

| 字段 | 来源 | 必填 |
|---|---|---|
| offer_id | candidate_id 或人工指定 | 是 |
| name | listing.title_ru | 是 |
| price | pricing/override | 是 |
| currency_code | env/override | 是 |
| description_category_id | prepare/override | real 必填 |
| type_id | prepare/override | real 必填 |
| images | hosted image URLs | real 必填 |
| primary_image | images[0] | 建议 |
| attributes | Ozon 属性 | 多数类目必填 |
| weight | extra/supplier/override | 跨境建议必填 |
| dimensions | override | 很多类目建议 |
| vat | env/override | 账号相关 |

### 5.2 价格字段

必须区分：

```text
price_rub = 卢布价格
price = 合同币种价格
currency_code = 账户合同货币
```

如果 Ozon 账户合同币种是 CNY，不能把 1290 RUB 直接当成 1290 CNY。

推荐：

```text
跨境中国账户：price + currency_code=CNY
俄区卢布账户：price_rub 或 price + currency_code=RUB
```

### 5.3 价格计算

推荐逻辑：

```text
采购价 CNY
+ 国内物流
+ 跨境物流
+ 平台佣金
+ 退货风险
+ 目标利润
= 合同币种售价
```

价格应由确定性函数计算，LLM 只解释。

---

## 6. 类目与属性

### 6.1 类目发现

流程：

```text
关键词 -> Ozon category tree -> 候选 description_category_id/type_id
```

类目选择不能完全自动。

推荐：

```text
系统推荐 Top 5
人工选择 1 个
保存选择历史
```

### 6.2 必填属性

必须调用 Ozon API 拉：

```text
/v1/description-category/attribute
/v1/description-category/attribute/values
```

属性分类：

```text
必填字典属性
必填自由文本属性
可选字典属性
可选自由文本属性
```

### 6.3 字典属性

字典属性不能乱填文本。

必须：

- 查合法值。
- 匹配 dictionary_value_id。
- 匹配不到就标记 missing/bad_value。

### 6.4 属性来源

| 属性 | 可能来源 |
|---|---|
| 品牌 | 默认无品牌/人工 |
| 颜色 | OpenClaw/人工 |
| 材质 | listing/OpenClaw |
| 性别 | listing/人工 |
| 尺寸 | OpenClaw/人工 |
| 商品名称 | listing.title_ru |
| 描述 | listing.description_ru |

---

## 7. 图片规范

### 7.1 图片来源

优先级：

```text
人工上传/确认图片
OpenClaw rehost 图片
ListingAgent 生成并托管图片
1688 原图直链
```

### 7.2 real publish 图片要求

必须：

- 公网可访问。
- Ozon 可抓取。
- 非 mock URL。
- 最少 1 张。

建议：

- 至少 3 张。
- 主图清晰。
- 不带中文促销文字。
- 不带 1688 水印。
- 不带侵权品牌。
- 尺寸满足平台要求。

### 7.3 图片状态

UI 应展示：

```text
hosted
raw_url
failed_to_host
mock
unreachable
needs_review
```

---

## 8. 视频规范

视频是加分项，不应阻塞上架。

如果有：

- video_url。
- complex_attributes。

必须确认：

- 属性 ID 与类目匹配。
- URL 公网可访问。

如果不确定：

```text
不要提交视频属性
```

---

## 9. Preview ready 规则

real 模式 ready 条件：

```text
price exists
currency_code valid
description_category_id exists
type_id exists
images >= 1
required attributes missing == []
dictionary bad_value == []
human review pending == false
```

mock 模式：

```text
允许缺字段
但必须提示 warning
```

---

## 10. 人工确认规则

真实发布前必须确认：

- 类目正确。
- 价格正确。
- 图片正确。
- 品牌不侵权。
- 属性合法。
- 货源可采购。
- 商品不明显违规。

确认动作写入 decision_event：

```json
{
  "action": "confirm_publish",
  "reason_raw": "类目、图片、价格已确认，可以发布",
  "features_json": {}
}
```

---

## 11. 发布提交

提交后：

```text
写 ozon_publish_task
status = IMPORTING
candidate.status = PUBLISHING
保存 payload_json
```

不要提交后只返回 task_id 而不保存 payload。

---

## 12. 状态轮询

轮询逻辑：

```text
GET import/info
if imported -> PUBLISHED
if failed -> PUBLISH_FAILED
else -> IMPORTING
```

发布成功：

```text
保存 ozon_product_id
candidate.status = PUBLISHED
```

发布失败：

```text
保存 error/result_json
candidate.status = PUBLISH_FAILED
```

---

## 13. 失败恢复

| 失败 | 处理 |
|---|---|
| 缺类目 | 重新 discover |
| 缺 type | 人工选择 |
| 缺图片 | 重新托管/上传 |
| 字典值错误 | 重新查合法值 |
| 价格错误 | 重新计算 |
| Ozon API 401 | 检查凭证 |
| Ozon API 400 | 查看 payload/result |
| 审核失败 | 记录原因，修复后重提 |

---

## 14. 安全与权限

real publish 必须：

```text
AUTH_ENABLED=true
publish:ozon 权限
confirm=true
preview.ready=true
```

建议：

- 发布按钮二次确认。
- 显示 real 模式红色警告。
- 显示即将提交的 offer_id。
- 显示价格和货币。

---

## 15. Mock 与 Real 的边界

Mock 用于：

- 开发联调。
- UI 测试。
- 状态流测试。

Real 用于：

- 真实提交。
- 类目属性发现。
- 发布结果轮询。

不要用 mock 成功证明 real 一定能成功。

Mock 只能证明：

```text
系统流程通
```

Real 才能证明：

```text
平台接受
```

---

## 16. UI 展示要求

上架准备页必须展示：

```text
mode: mock/real
reachable
candidate_id
offer_id
price
currency
images count
category/type
attributes count
missing
payload preview
last publish task
```

---

## 17. 开发优先级

### P0

- 暴露 preview API。
- 暴露 prepare API。
- publish 强制 preview ready。
- 支持 currency_code/price/vat/dimensions overrides。

### P1

- UI 发布准备页。
- Ozon 类目搜索。
- 属性合法值选择。
- 图片托管状态检查。

### P2

- 发布失败修复建议。
- payload diff。
- 批量发布准备。

---

## 18. 最终判断标准

一个候选是否可以真实上架，必须回答：

```text
类目/type 是否明确？
必填属性是否完整？
字典属性是否合法？
图片是否真实可访问？
价格和货币是否正确？
重量尺寸是否合理？
是否已人工确认？
payload 是否保存？
失败后能否重试？
```

只有全部清楚，才应该进入 real publish。
