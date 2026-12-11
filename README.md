# 本地轮抓 · LocalDraft

给中文玩家一个顺手的 17Lands 轮抓练习界面。

牌局走 17Lands 的 Mock Draft，卡面和卡表用本地缓存——没有网页加载，没有浏览器插件，卡图从磁盘出，
选牌到开包有完整的传包动画。

![抓牌界面](docs/screenshots/draft.webp)

## 用了谁的东西

| 来源 | 用途 |
|---|---|
| [17Lands](https://www.17lands.com) | 模拟轮抽牌局、单卡胜率与抓位数据 |
| [大学院废墟 MTGCH](https://sbwsz.com) | 中文卡名、中文规则文本、中文卡图 |
| 本地 SQLite | 卡表、评级、对局摘要 |

除此之外没有第三方服务：不调模型、不上传数据、卡图下载一次后完全离线。

## 它解决什么

网页版的模拟轮抓有两个摩擦点：每次选牌都要等页面渲染，卡面靠浏览器插件在远端换图。
这个工具把这两件事都搬到本地——牌局还是 17Lands 的牌局，界面和卡面是自己的。

- 卡图从磁盘读，开局即加载整包
- 每张牌悬停出大图和八项数据，不用翻页
- 键盘 `1`–`9`/`0`/`-`/`=` 选牌，也可以把牌拖进牌池
- 接口回包约 1 秒，这段时间新包以卡背形式摆好，数据到了再翻面
- 抓完自动进构筑，按 GIHWR 分位和曲线目标排 23 咒语 + 17 地

## 跑起来

需要 Windows + Python 3.11 以上。

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe run.py
```

会起一个只监听 `127.0.0.1` 的服务，并打开一个无地址栏的应用窗口。
调试用 `python run.py --browser`，只起服务用 `python run.py --no-open`。

### 第一次用

1. 登录：填 17Lands 邮箱密码，或用浏览器 Cookie（谷歌账号注册的没有独立密码，用后者）。
   密码用 Windows DPAPI 加密存本机。
2. 开一局页点「导入这个系列」：拉中文卡表、评级、卡图。TRK 实测 587 张 / 25 MB / 5.3 秒。
3. 选系列，开始。

进度存在 17Lands 服务器上，首页「继续未完成的局」可以直接接上没打完的对局。

## 操作

| 操作 | 效果 |
|---|---|
| `1`–`9`、`0` | 选第 1–10 张 |
| `-`、`=` | 选第 11、12 张 |
| 方向键 / `Enter` | 移动高亮 / 选中 |
| 按住拖到右侧牌池 | 拖动选牌，拖到别处松手弹回 |
| 悬停 | 大卡面 + 八项评分 |
| 顶栏 − / + 或 Ctrl+滚轮 | 卡面大小（七档，会记住） |

## 结构

```
app/
  config.py     账号与设置（DPAPI 加密）
  l17.py        17Lands 客户端：登录 + 模拟轮抽状态机 + 评级
  sbwsz.py      中文卡库适配
  store.py      SQLite 存储
  images.py     卡图批量下载
  server.py     本地 HTTP 服务
  static/       界面（原生 HTML/CSS/JS，无构建）
run.py          启动器
tools/          导入系列、开局探针、便携包组装
docs/           架构说明、接口备忘
```

细节见 [架构说明](docs/architecture.md) 和 [17Lands 接口备忘](docs/17lands-api.md)。

## 已知限制

- 只支持 Windows（DPAPI 加密和 `msedge --app` 开窗都是 Windows 特有）。
- 断网时不能开局或继续对局，但已导入的卡面可以离线浏览。
- 卡背是程序生成的六种皮肤，不是官方套牌套。
- 少数特殊嘉宾卡没有中文版，会降级用 17Lands 的英文图。

## 说明

非官方工具，与 Wizards of the Coast、17Lands、大学院废墟均无隶属关系。
牌局数据来自 17Lands 公开接口，仅供个人练习；请勿批量建局或对外分发数据。
卡牌名称与卡面版权归 Wizards of the Coast 所有。登录凭据只存本机，不上传任何服务器。

[MIT](LICENSE)
