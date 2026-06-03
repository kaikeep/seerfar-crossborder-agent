# -*- coding: utf-8 -*-
"""FastAPI 路由分域包。

main.py 通过 app.include_router() 挂载。每个模块定义自己的 APIRouter，
共享基建（DB_PATH/get_db/ok/fail）从 core 导入，避免端点全堆在 main.py。

已抽出：
  - fulfillment : 履约层（订单/物流/库存）+ 补货决策（Step 9 / 11）
  - memory      : Agent 长期记忆 + 决策捕获/偏好 + Planner（记忆决策层）
其余域暂留 main.py，后续可同样模式增量抽出。
"""
