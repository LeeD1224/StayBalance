# 酒店维度建议与三方接口契约

酒店字段后续补充。本文定义**规范数据模板、维度优先级、归一化与缺失处理**；供应商 JSON 只作数据内容参考，字段名和层级由本模板决定，不直接进入核心。第 5 节为既有导入契约，不在本次更新范围。

## 1. 规范数据模板

### 1.1 实体

| 实体 | 字段 | 说明 |
|---|---|---|
| `Hotel` | `hotel_id` / `destination_id` / `name` / `star` / `stars_type` / `rating` / `review_count` / `brand` / `wifi_free` / `wifi_paid` / `is_genius` / `is_work_friendly` / `location` | 酒店级；`star` 只接受官方星级，`stars_type` 标记 `official/estimated/unknown`；布尔字段缺失为 `unknown`，不推断 |
| `RoomType` | `room_type_id` / `hotel_id` / `room_type` / `size` / `max_occupancy` / `bed_options` / `facilities` | 房型静态目录；不生成 `block` / `rate_plan` |
| `RoomRate` | `rate_id` / `hotel_id` / `room_type_id` / `amount` / `currency` / `tax_basis` / `occupancy` / `rate_plan` / `refundable` / `breakfast` / `valid_from` / `valid_to` / `source` / `observed_at` / `taxes?` / `fees?` / `meal_prices?` | `rooms[].rate` 映射到此；`amount` 是生成价格三属性的必要条件；`taxes` / `fees` / `meal_prices` 只有 rate 显式提供时才作为可选 rate 级元数据 |
| `DerivedHotelPrice` | `hotel_id` / `price_min` / `price_med` / `price_max` / `price_tax_basis` / `currency` / `occupancy` / `computed_at` | 由 `RoomRate` 聚合；`price_med` 用于目的地价格分位，`price_min/max` 只作价格带/过滤，不单独进 WTP |

### 1.2 模板约束

- 模板字段是核心契约，不按当前 JSON 的 `rooms[]`、`facility_details.*` 等层级建模；适配器负责把供应商字段映射为上述实体。
- `rooms[].rate` 是本期 rate 数据源；`rooms[].price` 仅在 `RoomRate.amount` 缺失时作兼容兜底，不能与 rate 双计。
- `rooms[].rate` 若只有 `rate_plan` 而没有 `amount`，不能生成价格三属性；不得从 `price_category`、`meal_prices` 或历史预订反推。
- `availability` / `block` / `inventory` 本期不接入；`RoomRate` 只表达 rate 本身，不代表可售库存。
- 独立 `taxes` / `fees` / `meal_prices` 字段本期不接入；若 `RoomRate` 内显式携带，才映射为 rate 级元数据，`meal_prices=null` 不等于“不含早”。

## 2. 维度定义与优先级

优先级定义：P0 进入价格/排序的硬条件；P1 首批接入；P2 条件接入或仅存储；P3 本期丢弃。影响强度与置信度沿用“对排序/过滤/价格判断的预期影响、字段明确性与覆盖率”口径。`unknown` 不等于 `false`，也不用于硬过滤。

| 优先级 | 维度/字段 | 层级 | 定义与归一化 | 缺失处理 | 影响/置信度 | 结论 |
|---|---|---|---|---|---|---|
| P0 | `hotel_id` / `destination_id` / `name` | hotel | id 原样；name 仅展示 | 缺失 id 拒绝入库 | H/H | 接入：主键 |
| P0 | `rooms[].rate` → `price_min` / `price_med` / `price_max` | hotel / room | 每个房型取有效 rate 最低价作代表，再对房型代表价取 min/median/max；统一为每晚、同币种、同税费口径、同 occupancy | 无 rate 时用 `rooms[].price` 兜底；仍缺失则三属性 unknown | H/M（最终接口为准） | 接入：价格三属性 |
| P0 | `is_genius` | hotel / rate | bool/None；只表示折扣资格，不反推金额；有 `discount_pct` 或折后价时才修正有效价格 | 缺失 unknown；不修正价格 | H/H–M | 接入：折扣资格/价格修正 |
| P0 | `wifi_free` | hotel | 三态；free=1，paid/unknown=0；只有覆盖率达标且 free/paid 两类都存在才启用 | 缺失 unknown；不硬过滤 | H/H | 接入：必须特征 |
| P0 | `star` / `stars_type` | hotel | 官方星级 1–5，四舍五入后分档；estimated/unknown 不作为 official 特征 | 缺失 unknown；该维降权/过滤 | H/H | 接入：特征 |
| P0 | `rating.review_score` | hotel | 校验 0–10 量纲；目的地内 P75/P25 分位 | 缺失 unknown；该维不激活 | H/H | 接入：特征 |
| P0 | `brands[]` / `brand` | hotel | 取首个非空品牌归一化为 `chain_brand`；空数组=unknown | 缺失 unknown；不写成空串 | M/M | 接入：`chain_brand` |
| P1 | `is_work_friendly` | hotel | bool/None；true=1，false/unknown=0；先验证覆盖率与一致性 | 缺失 unknown；不硬过滤 | M/L–M | 接入：特征（覆盖率门控） |
| P1 | `genius_discount_pct` / `discounted_price` | rate | 仅接口明确返回时接入；有效价 = `price_med × (1 - discount)` | 缺失不修正，不推导 | H/M | 接入：有则价格修正 |
| P1 | `number_of_reviews` | hotel | 评论数只做评分门控/权重，不单独进 WTP | 缺失 unknown；不门控 | M/H | 接入：门控 |
| P1 | `free_cancellation` / `breakfast` | rate | 三态；仅 rate 显式提供时接入；true=1，false/unknown=0 | 缺失 unknown；不从 `meal_prices`/价格推断 | H/M | 接入（条件） |
| P1 | `location`：lat/lon/address/districts/regions | hotel | 存坐标/地址；district/region 为 opaque ID；距离需先定义 anchor | 缺失 unknown；暂不进特征 | H（潜在）/L–M | 接入：存储 |
| P1 | `rooms[]` 静态字段：`room_type`/`size`/`max_occupancy`/`bed_options`/`number_of_rooms`/房内设施 | room_type | 房型目录；面积分档；入住人数过滤；床型/房内设施经目录 | 缺失 unknown；不生成 rate/block | M/M | 接入：目录/过滤 |
| P1 | `wifi_paid` | hotel | bool；仅用于覆盖统计，不与 `wifi_free` 重复做 WTP | 缺失 unknown | M/M | 接入：存储/统计 |
| P1 | `rooms[].price` | hotel / room | 仅在 `RoomRate.amount` 缺失时作兼容兜底；同价格三属性校验 | 缺失 unknown；不与 rate 双计 | H/M | 接入：兼容兜底 |
| P2 | `facilities[]` / `attributes`（含 `non_smoking`） | hotel | raw ID/key 保留；版本化目录 + 白名单后再映射 | 缺失 unknown；原始 ID 不进特征 | M/L | 接入：raw 保留；过滤待映射 |
| P2 | `parking_facilities` | hotel | onsite/offsite × free/paid；先做可用过滤 | 缺失 unknown；不硬过滤 | M/M | 接入：过滤 |
| P2 | `distance` / anchor / `distance_km` | derived | 请求时定义 anchor；haversine 距离；目的地内 P33/P67 | 无 anchor 或缺失 unknown；暂不进特征 | H（业务）/L | 存储；暂不进特征 |
| P2 | `accommodation_type` / hotel `number_of_rooms` | hotel | 枚举过滤；房量分档仅分组 | 缺失 unknown；不排序 | L/M | 接入：过滤/分组 |
| P2 | `payment.methods` / `payment.timings` / `policies` | hotel / rate | 企业卡/虚拟卡过滤；押金/年龄/宠物仅展示；timings 不落酒店特征 | 缺失 unknown | M/L | 接入：过滤/展示 |
| P3 | `checkin_checkout_times` | hotel | 解析 HH:MM；`00:00` 视为 unknown/24h，不推断 late check-in | 丢弃 | L/L | 丢弃 |
| P3 | `taxes` / `fees` / `meal_prices`（独立字段） | quote | 当前文档未提供；`meal_prices=null` 不是“不含早”；税费需报价/其他接口 | 丢弃 | H（价格可比性）/H（缺失） | 丢弃（本期） |
| P3 | `rooms[].rate` 以外的 rate plan / availability / block / inventory | quote | 必须报价/库存接口；本期只接 rate 本身 | 丢弃 | H/H | 本期不接入 |
| P3 | `price_category` / `currency` | hotel / quote | `$`/`$$` 只做同市场过滤；currency 只做归一化元数据 | 缺失 unknown；不映射为价格 | L/H（不是价格） | 丢弃为价格特征；currency 保留 |
| P3 | `is_preferred` | hotel | bool；商业偏置，不等于质量/折扣权益 | 丢弃 | L/H（商业偏差） | 丢弃 |
| P3 | `work_friendly_home` | hotel | supplier bool；与 `is_work_friendly` 不是同一信号 | 丢弃/不并入 | L/L | 丢弃 |
| P3 | `restaurant_facilities` / `swimming_pool_facilities` | hotel | bool；餐厅存在≠含早 | 丢弃/展示 | L/H（弱） | 丢弃（首版） |
| P3 | `description` / `themes` / `spoken_languages` / `programmes` / `photos` / `url` | hotel | text/media；首版无稳定特征 | 丢弃 | L/H（无稳定信号） | 丢弃（首版） |

### 2.1 价格三属性

```text
room_type_rep = min(valid RoomRate.amount for room_type)
price_min = min(room_type_rep)
price_med = median(room_type_rep)
price_max = max(room_type_rep)
```

- 有效 rate：`amount > 0`、每晚、同一币种、同一 `tax_basis`、同一 `occupancy`；不同口径不混算。
- `price_med` 用于目的地内价格分位；`price_min/max` 只作价格带、展示或过滤，不单独进线性 WTP，避免与 `price_med` 共线。
- `price_tax_basis` 取 `gross/net/unknown`；无法统一税费口径时标记 unknown，不与其他酒店直接比较。
- 多币种目的地按 `currency` 分组计算；没有汇率适配器时不做跨币种分位。
- `is_genius` 不改变 `price_med`，只在有明确折扣比例/折后价时计算有效价；没有金额证据不重复折价。
- 价格缺失时 `price_percentile = 0.5`；不得用 `price_category`、`meal_prices` 或历史预订补价格。

### 2.2 缺失与覆盖率

- 设施、时间、停车、商旅友好等维度保留 `true/false/unknown`；`unknown` 不得用于硬过滤，也不得在文档中写成“否”。
- 二值特征写 0 只表示“未激活”，不等于“否”；是否启用该维度由覆盖率门控决定。覆盖率未达标的维度只存 raw，不进入特征向量。
- 目标特征向量最多为 14 个二值维度：现有 11 维 + `wifi_free` + `wifi_paid` + `is_work_friendly`；按覆盖率启用，实际维度以配置为准。
- 新增维度进入特征向量前仍必须给出：离散化规则、缺失处理、目的地内归一化、验证集增益。

## 3. 特征向量与归一化

### 3.1 当前实现（11 维）

> 当前代码仍是 11 维，不是第 2 节的全部目标维度。新增维度未进入 `FEATURE_NAMES` / `build_features` / SQLite 前，不得写成已实现。

| 特征 | 规则 | 归一化范围 |
|---|---|---|
| `star_1_2`, `star_3`, `star_4`, `star_5` | 星级四舍五入（.5 向上）后 one-hot | 目的地无关 |
| `rating_top_quartile` | `rating ≥ P75`（目的地内） | 目的地内 |
| `rating_bottom_quartile` | `rating ≤ P25`（目的地内） | 目的地内 |
| `chain_brand` | `brand` 非空 | 目的地无关 |
| `free_cancellation` | 布尔真 | 目的地无关 |
| `breakfast_included` | 布尔真 | 目的地无关 |
| `distance_near` | `distance ≤ P33`（目的地内） | 目的地内 |
| `distance_far` | `distance ≥ P67`（目的地内） | 目的地内 |

### 3.2 目标维度与归一化

| 特征 | 定义 | 归一化/缺失处理 | 状态 |
|---|---|---|---|
| `star_1_2` / `star_3` / `star_4` / `star_5` | 官方星级四舍五入后 one-hot | 目的地无关；`estimated/unknown` 不激活；缺失 unknown | 已实现，补 `stars_type` 门控 |
| `rating_top_quartile` / `rating_bottom_quartile` | `rating ≥ P75` / `≤ P25` | 目的地内；缺失 unknown；量表先校验 0–10 或 0–5 | 已实现，补量纲校验 |
| `chain_brand` | 首个非空品牌 | 目的地无关；`[]`/缺失 unknown，不写成 `"[]"` | 已实现，补空数组处理 |
| `free_cancellation` | rate 的免费取消 | 目的地无关；true=1，false/unknown=0；仅 rate 显式提供 | 已实现三态，条件接入 |
| `breakfast_included` | rate 的含早 | 目的地无关；true=1，false/unknown=0；不从 `meal_prices` 推断 | 已实现三态，条件接入 |
| `wifi_free` | 客房内免费网络 | 目的地无关；free=1；覆盖率达标才启用 | 目标 P0 |
| `wifi_paid` | 客房内收费网络 | 目的地无关；paid=1；与 `wifi_free` 互斥统计 | 目标 P1 |
| `is_work_friendly` | 商旅友好标记 | 目的地无关；true=1，false/unknown=0；覆盖率门控，不硬过滤 | 目标 P1 |
| `distance_near` / `distance_far` | 到 anchor 的距离 P33/P67 | 目的地内；anchor 未定义或缺失 unknown；用户 anchor 在排序时计算 | 已实现结构，待 anchor |
| `price_percentile` | `−α · price_percentile`，不是 `x` 特征 | 目的地内 mid-rank ECDF，输入 `price_med`；缺失返回 0.5；税费/币种/occupancy 不可比时排除 | 已实现 |
| `is_genius` | 折扣资格，不作为质量特征 | 有明确 `discount_pct`/折后价时修正有效价；否则只存标记 | 目标 P0 |
| `price_min` / `price_max` | 价格带边界 | 只作展示/过滤或 band 特征；不单独进线性 WTP | 已实现字段 |

价格分位不放进 `x`，而是作为独立项 `−α · price_percentile`：

```text
price_percentile(j | d) = mid-rank ECDF(目的地 d 的已入库酒店 price_med, price_med_j)
```

使用目的地内分位的原因：跨城市绝对价格不可比；供应商 rate 的币种、税费和 occupancy 口径也可能不同。有效 rate 必须统一到“同币种、同税费口径、同 occupancy、每晚”后再计算；无法统一的 rate 不进入该目的地的价格分位，`price_med` 缺失时该项返回 0.5。

## 4. 属性簇

当前实现：把激活特征名排序拼接作为簇签名，例如 `star_4|chain_brand|free_cancellation`。阈值与口径：

- 优点：确定、可复现、无训练、冷启动可用。
- 风险：组合数可能超过 5–10 个目标簇，长尾簇供给不足。
- 签名版本：新增 `wifi_free` / `wifi_paid` / `is_work_friendly` 或调整激活规则时，簇签名必须带 `schema_version`，并重算/回填；不能静默复用旧签名。
- 价格不参与簇签名：`price_min` / `price_med` / `price_max` 只用于价格分位、价格带和过滤，避免价格波动导致簇频繁漂移。
- 覆盖率门控：未达覆盖率的维度不进入签名；`unknown` 不当作激活属性。
- 升级触发：单目的地簇数 > 20 或前 5 簇覆盖候选 < 60% 时，改为目的地内 k-means/k-medoids（k=5–10），仍输出稳定签名。
- 召回保底：高频簇按用户簇频次优先，低频/未覆盖簇在候选上限内补齐；无历史时使用群体簇权重。

## 5. 三方接口契约（Provider 端口）

### 5.1 查询参数

| 语义 | 默认参数名 | 必填 | 说明 |
|---|---|---|---|
| 目的地 | 由适配器静态参数/路径决定 | 是 | 一次只拉一个目的地或子区域 |
| 分页大小 | `page_size` | 是 | 建议 50–200，受供应商上限约束 |
| 游标 | `cursor` | 否 | 首页不传；供应商可用页码编码 |
| 最低价 | `min_price` | 否 | 减少无效数据量 |
| 最高价 | `max_price` | 否 | 同上 |
| 星级 | `stars` | 否 | 逗号分隔 |
| 更新时间 | `updated_since` | 否 | 增量同步 |

参数名通过 `HttpProviderConfig.param_names` 覆盖；静态筛选（市场、语言、币种、渠道）通过 `STAYBALANCE_PROVIDER_STATIC_PARAMS` 传入。

### 5.2 响应映射

通过 `config/field_map.example.json` 指定 JSONPath（点号分隔）：

- `items`：酒店数组所在路径，必需。
- `next_cursor`：下一页游标，为空表示结束。
- `total`：可选，仅用于观测。
- 其余字段：单店对象内的相对路径。

字段值容错：`price_min` / `price_med` / `price_max` 显式齐全且满足 `0 < min ≤ med ≤ max` 时优先；否则回退单 `price`，仍缺失则三属性整体 unknown。布尔支持 `true/false/1/0/yes/no/free/included/paid` 等明确值；无法识别一律为 unknown，不当作 false。数值字符串会转换；缺失 id 直接报错。供应商特有枚举（如取消政策代码）建议在适配器内先映射为标准布尔/分档，再交给核心。

详情载荷不能直接走当前 `FieldMap`：它只支持标量点路径，`rooms[]`、`facilities[]`、`facility_details.*`、`brands[]` 需要独立 DTO 或适配器提取逻辑。详情入库必须用 `COALESCE` / 字段级 partial update，避免详情缺少 `price`、`free_cancellation`、`breakfast`、`distance_km` 时覆盖列表/报价源已有值；`brands=[]` 必须映射为 unknown，不能经 `_to_str` 变成 `"[]"`（真值）。

### 5.3 数据量与成本控制

1. **分窗拉取**：按城市/行政区/商圈逐窗入库，禁止请求全区全量。
2. **单次预算**：`max_pages`、`max_hotels` 控制单次成本；`max_pages` 为硬上限，`max_hotels` 按整页计数，最后一页可能超出至多 `page_size-1` 条。超限返回 `exhausted=false` 与游标，避免截断分页导致漏数据。
3. **断点续传**：checkpoint 以 `hotels:<destination_id>` 为基线键，带筛选条件时追加 `min/max/stars/since` 指纹；不同筛选任务不会错误复用彼此的游标。任务中断后从游标继续。
4. **增量优先**：日常同步传 `updated_since`；全量重建仅在维度变更时执行。
5. **幂等**：`hotel_id` 为主键，重复拉取只更新不新增。
6. **限流与重试**：适配器对 5xx/429 指数退避重试；4xx 直接失败，避免无效重试放大成本。
7. **可观测**：记录每次入库的页数、拉取数、写入数、是否耗尽、下一游标；异常率与空页率应告警。

### 5.4 数据质量检查（入库前或离线任务）

- `hotel_id` 唯一且稳定；目的地缺失率。
- 价格缺失率、非正价格、极端分位（> P99.9）比例。
- 星级越界（不在 1–5）、评分口径（0–5 还是 0–10）。
- 距离单位（米/公里）与坐标系。
- 取消政策/早餐字段的枚举覆盖率。
- 详情字段覆盖率：`internet_facility`、`parking_facilities`、`checkin_checkout_times`；房型 join 覆盖率。
- 报价/rate plan 缺失率；`price_category` 不得用于价格兜底。
- 同一酒店跨供应商去重策略（当前按 `hotel_id`；多源时增加 `source` 与映射表）。

## 6. 与目的地类型的关系

类型由目的地内各酒店 `price_med` 的中位数与固定切点决定：

```text
median_price = median(目的地内有效酒店的 price_med)
median_price < C1            → tier_low
C1 ≤ median_price < C2       → tier_mid
median_price ≥ C2            → tier_high
无有效 price_med             → tier_unknown
```

- `price_med` 来自 `RoomRate` 聚合：每个房型取有效 rate 最低价作代表，再对房型代表价取中位数；不是单条报价，也不是 `price_min` / `price_max`。
- 只有同币种、同税费口径、同 occupancy、每晚的有效 `price_med` 才进入目的地中位数；无法统一口径的酒店不参与，避免污染类型切点。
- `price_min` / `price_max` 不用于目的地类型，避免极值酒店或房型结构差异拉偏类型。
- 当前代码使用 `Hotel.price_min` / `price_med` / `price_max`；目的地分位与类型只用 `price_med`。

切点通过 `STAYBALANCE_TYPE_PRICE_CUTOFFS` 配置，标签通过 `STAYBALANCE_TYPE_LABELS` 配置，数量必须满足 `len(labels) = len(cutoffs) + 1`。切点应按市场与币种校准；这是当前已知的人工维护成本，也是避免增量入库导致参数键漂移的代价。

若后续能获得稳定、完整的城市清单，可改为持久化分位注册表：首次为城市分配类型后固定，新增城市只追加，不重排历史。
