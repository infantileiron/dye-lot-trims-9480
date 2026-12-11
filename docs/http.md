# HTTP 字段

启动前设置 CATALOG_VIEWER_TOKEN、CATALOG_EDITOR_TOKEN 和 CATALOG_PUBLISHER_TOKEN，三个值须各不相同且至少 24 字符。
通过 Authorization: Bearer … 传递凭据。服务监听回环地址时，可直接从同机调用。各角色可用 CATALOG_<ROLE>_ACTOR 绑定稳定业务账号。

| 方法 | 路径 | 输入或作用 |
|---|---|---|
| GET | /healthz | 运行时版本、SQLite 日志模式和当前发布 |
| GET | /v1/profile | 项目场景、查询样例和操作名称 |
| POST | /v1/search | query 对象和可选 observe 布尔值，记录曝光后返回 impression_id |
| POST | /v1/feedback | impression_id、item_id、event |
| GET | /v1/deltas | after、ceiling、limit，游标页只含变更元数据 |
| GET | /v1/releases | 版本、策略摘要和草稿状态 |
| POST | /v1/preview | revision、可选 examples 数组，按衣签归并送验单 |
| POST | /v1/ingest | 一个或多个具备 id 和单调 sequence 的 events |
| POST | /v1/stage | policy 对象 |
| POST | /v1/publish | revision、expected_generation、可选校验字段 |
| POST | /v1/rollback | expected_generation、target_generation |
| POST | /v1/operate | command、payload、expected_generation |
| GET | /v1/audit | after |
| GET | /v1/measurements | generation |

变更请求需指定 Idempotency-Key。同账号使用相同键重放内容会读回原结果。换内容须换键。
输入错误、未授权、版本冲突分别返回 400、401/403、409。错误响应带 error 和 message。

## 放行预演

`examples` 是送验单（submission sheet）数组，每张单描述一件样衣的一次试配。一经登记的
样衣由衣签号标识：衣签号就是料单上的品名，交接时重复扫描同一衣签不会新增实物数。不同
衣签即使同色同款也各算一件。放行预演报告 `total`（实物件数）与 `matched`（通过件数）。

单张送验单支持以下形状，其中 `tag` 为衣签号、`expected` 为首选卷号：

- `[query, expected]`：两元组写法，兼容原有样例；
- `[query, expected, tag]` 或 `[query, expected, tag, source]`：追加衣签号、签样处；
- `{"tag": …, "query": …, "expected": …}`：对象写法；
- `{"tag": …, "query": …, "signoffs": {source: expected, …}}`：一件样衣携带多张有效
  签样单，每个签样处各签一卷；
- `"signoffs"` 也可写成 `[[expected, source], …]` 或 `[{"expected": …, "source": …}, …]`。

同一衣签的多张签样单属于同一件实物。预演逐处核对，任一签样处的签样卷是首选卷即算
通过，并在该件结果里给出采纳的签样处（`source`/`signoff`，同时列在 `signoffs` 中），
该件仍只计一件。多张单都不匹配时该件不通过，取首张作为 `actual`。如需按某处的裁定放行，
在该件上加 `"adopted": source`；采纳处仍须自身匹配，且只影响结果里报告的签样处，不改变
件数。发布回执在附带 examples 时会给出 `total`、`matched` 及每件的 `tag`/`source`，
审计事件同样保留该明细。`signoffs` 不是新的发布版本，也不改变卷的可用量：发布仍是原有
显式动作，柜台凭当时获准的 `generation` 查询。
