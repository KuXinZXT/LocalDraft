# 接口备忘

实测于 2026-12。所有端点都收在 `app/l17.py`（17Lands）与 `app/sbwsz.py`（卡库），
站点改了只改这两个文件。

## 17Lands

### 鉴权

```http
POST https://www.17lands.com/login
Content-Type: application/json

{"email": "...", "password": "...", "remember_me": true}
```

成功返回 200 并下发会话 Cookie（`session` / `remember_token` / `logged_in=true`）。
失败返回 `400 {"error": "Invalid login"}`。

> 必须是 JSON。表单编码会被拒：`415 Did not attempt to load JSON data`。
> 谷歌账号注册的账号没有独立密码，密码登录会一直返回 Invalid login，需要用浏览器 Cookie。

客户端把整条 Cookie 头直接带上即可；判断登录态的方式是请求 `/data/site_draft_history`，
能拿到 JSON 数组就算有效。

### 模拟轮抽状态机

| 动作 | 请求 | 返回 |
|---|---|---|
| 开一局 | `GET /data/site_draft_next/<系列代码>`，如 `TRK` | 302 到 `/data/site_draft_next/<32位id>`，body 见下 |
| 取当前包 | `GET /data/site_draft_next/<draft_id>` | 同上（用于恢复对局） |
| 选牌 | `POST /data/site_draft_make_pick` `{"draft_id": "...", "card_id": 33902}` | `{pack_number, pick_number, available}` |
| 本局牌面 | `GET /data/site_draft_card_info/<draft_id>` | `{"<卡牌id>": {name, cmc, image_url, url_back, types, layout}}` |
| 整局回放 | `GET /data/site_draft_replay?draft_id=<id>` | `{expansion, num_seats, picks[42], card_performance_data}` |
| 可选系列 | `GET /data/site_draft_expansions` | `{"TRK": {expansion, label}, ...}`（免登录） |
| 历史 | `GET /data/site_draft_history` | `[{link_uuid, expansion, created_at, completed_at}]` |

开局的返回体：

```json
{
  "pack_number": 0,
  "pick_number": 0,
  "picks": [],
  "next_pack": [33902, 33752, 33761, "..."]
}
```

**`next_pack` 是卡牌 id 的数组，不是对象。** 牌面（名字、费用、图片）要另调 `site_draft_card_info`，
一局只需一次，客户端应缓存。注意它**不含稀有度**，稀有度要从本地卡表补。

### 一局长什么样

- 一包 **14 张**（10 普通 + 3 非普通 + 1 稀有/秘稀）。
- 一局 **42 抓**（3 包 × 14），包内 14 → 13 → … → 1。
- **每抓收到的是另一包**：8 个座位各自拆包、拿一张、往左传。实测相邻两包按卡牌 id 比对重合 **0 张**。
  这也解释了为什么张数逐抓递减——你拿到的那包已经被前面的人拿过了。

### 坑

1. **JSON 被标成 `text/html`。** 不能只看 `Content-Type` 判断是不是 JSON，要看响应体是不是以 `[` 或 `{` 开头。
2. **未登录会回落成前端页面骨架**（200 + HTML），不会返回 401。所以「不是 JSON」= 登录态没了。
3. **`draft_id` 是 32 位十六进制**，不是 UUID 带横线。开局靠 302 的 `Location` 里取。
4. **选牌传整数 `card_id`**，传对象会被拒。
5. **别用错误密码反复试。** 连续失败会触发 CloudFront 的 WAF，之后整个站点对本机返回
   `403 Request blocked`，持续几十分钟。

## 大学院废墟（MTGCH）

中文卡表与卡图来源，基址 `https://sbwsz.com/api/v1`。

| 用途 | 请求 |
|---|---|
| 系列列表 | `GET /sets/` |
| 系列信息 | `GET /set/TRK/` |
| 系列卡表 | `GET /set/TRK/cards/?page=1&page_size=9999` |
| 单卡（按 UUID） | `GET /card/<uuid>/` |

卡表每条记录的关键字段：

```
id                      Scryfall UUID，同时也是卡图文件名
display_name            英文名
display_name_zh        中文名
display_type_line      中文类型行
oracle_text_html       中文规则（<p> 分段，每段基本对应一条异能）
flavor_text_html       中文风味
mana_cost_html         费用（{2}{W} 形式，用于算 CMC 与颜色）
rarity                 稀有度
image_url              中文卡图 https://images.mtgch.com/zhs/normal/front/<a>/<b>/<uuid>.webp
```

卡图尺寸：把路径里的 `/normal/` 换成 `/large/` 或 `/small/`。
实测一张 normal 约 37 KB；TRK 全系列 587 张合计 25 MB，6 并发下载 5.3 秒。

注意：整系列列表里包含展示版/异画等不进补充包的印刷，数量会比可轮抽的牌多（TRK 587 vs 336）。
判断「这局会出现哪些牌」要以 17Lands 返回的牌包为准，不能用本地卡表反推。

少数特殊嘉宾卡没有中文印刷（`zhs_name` 为空），这类牌界面会降级用 17Lands 的英文图。
