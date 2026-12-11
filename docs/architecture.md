# 架构

## 一句话

一个只监听 `127.0.0.1` 的本地服务，把 17Lands 的模拟轮抽状态机包起来，
用本地 SQLite 和磁盘卡图供给界面；界面是无构建的原生 HTML/CSS/JS。

## 为什么是这个形状

**为什么后端是 Python。** 这个工具需要的三件事——HTTP 会话、SQLite、批量下载图片——标准库加一个
`requests` 就够。更重要的是取数、解析、入库这三段逻辑可以写成普通函数，命令行工具和本地服务复用同一份
（`tools/import_set.py` 与界面里的「导入系列」走的是同一条路径）。

**为什么界面没有构建步骤。** 三个文件直接跑，改完刷新就生效。这类工具的生命周期里，
「调整一个动画时长」的频率远高于「引入一个组件库」，构建链只会增加摩擦。

**为什么用 `msedge --app=` 开窗而不是 Electron。** 它打开的是无地址栏的独立窗口，
启动一秒内，体积为零。等交互定型之后要打包成 exe 也不影响业务代码——`launcher.py` 就是为此准备的。

**为什么数据目录跟着 exe 走。** 打包成单文件后，程序运行时会被解压到临时目录；
如果把 `data/` 放在那里，每次启动都像新装的一样。`app/config.py` 里的 `_root()` 判断了
`sys.frozen`，冻结后一律用 exe 所在目录。

## 数据流

```
点击一张牌
   │
   ├─ 界面先动：牌飞进牌池、其余牌退场、按「上一包张数 - 1」摆出等量卡背
   │
   └─ 同时 POST /api/draft/pick  ──►  app/server.py
                                        │  app/l17.py: POST /data/site_draft_make_pick
                                        │  返回 {available: [卡牌id…], pack_number, pick_number}
                                        ▼
                                     把 id 数组翻译成界面卡片（app/server.py: pack_from_ids）
                                        │  ├─ 卡面信息：本局建局时缓存的 site_draft_card_info
                                        │  ├─ 中文名/费用/颜色/规则：SQLite cards 表（按 UUID 或牌名匹配）
                                        │  └─ 评分：SQLite ratings 表（按英文牌名匹配）
                                        ▼
                                     返回给界面 → 卡背逐张翻面
```

卡图从不经过接口：界面拿到的是 `/img/<系列>/<uuid>.webp`，由本地服务直接从磁盘返回。

## 模块

| 文件 | 职责 | 不该做的事 |
|---|---|---|
| `app/l17.py` | 17Lands 登录、四个牌局端点、评级接口 | 不碰界面、不碰数据库 |
| `app/sbwsz.py` | 大学院废墟（MTGCH）卡库：系列列表、卡表、字段归一化 | 不下载图片、不写库 |
| `app/store.py` | SQLite 读写：系列、卡牌、评级、对局 | 不含业务判断 |
| `app/images.py` | 卡图批量下载：增量、并发、重试、校验文件头 | 不决定下载哪些牌 |
| `app/config.py` | 账号（DPAPI 加密）、设置、路径 | 不发请求 |
| `app/server.py` | 路由、卡表/评级缓存、卡面翻译、本局状态 | 不直接拼 17Lands 的 URL |
| `app/static/` | 界面 | 不直接访问 17Lands（都走本地接口） |

本局状态放内存（单用户单进程），历史摘要落库。牌局本身不存本地——17Lands 服务器就是存档，
所以「继续未完成的局」换电脑也能用。

## 数据库

```sql
sets(code, name, set_type, released_at, card_count, imported_at)
cards(uuid PK, set_code, collector, name_en, name_zh, type_zh, oracle_zh, flavor_zh,
      mana_cost, cmc, colors, rarity, layout, is_double_faced, image_path, back_image_path, art_crop)
ratings(set_code, format, name, name_zh, color, rarity,
        ever_drawn_win_rate, opening_hand_win_rate, drawn_win_rate, drawn_improvement_win_rate,
        avg_seen, avg_pick, pick_count, seen_count, game_count, play_rate, fetched_at,
        PRIMARY KEY(set_code, format, name))
drafts(id PK, set_code, format, started_at, finished_at, picks_json, pool_json, note)
```

`ratings` 用英文牌名做主键的一部分，因为 17Lands 的评级接口只给名字和图片地址；
UUID 从图片地址里解析出来，用于和卡表对齐（名字对不上时兜底）。

## 几个取舍

**卡面翻译在服务端做，不在客户端。** 界面只收到「已经是中文的卡片对象」，
包括本地图片路径、中文名、评分。这样界面不需要知道 UUID、不需要查库、不需要处理降级逻辑。

**每抓整包重绘，但只在必要时。** 新包和旧包是完全不同的牌，所以必须重绘；
但重绘会重建 `<img>`，所以先摆卡背、拿到数据再翻面，避免「白框闪一下」。

**动画参数集中在 CSS 和 `pickAt` 里。** 时长、错开间隔、拖拽阈值都是常数，方便按手感调整。

## 打包

```powershell
python -m PyInstaller --noconfirm --clean --onefile --windowed --name 本地轮抓 `
  --add-data "app/static;app/static" launcher.py
python tools/make_portable.py     # 组装便携包（含卡表与卡图，不含账号配置）
```

`make_portable.py` 用 SQLite 的 backup API 复制数据库，避免 WAL 未落盘导致副本不一致；
账号配置 `data/config.local.json` 永远不进包。
