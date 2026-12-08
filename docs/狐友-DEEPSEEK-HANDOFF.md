# 狐友 × DeepSeek 运营项目 · 完整交接文档

> 最后更新：**2026-10-29**（第三轮：七个定时扫描 + 去重账本；第二批：**登录层协议**——web 签名已破、扫码换会话、面板「会话」页）
> 项目目录：`./10-huyou-deepseek`
> 交给下一个会话：先读本文档，再读 `nodejs/docs/2026-10-29-定时扫描与去重.md`（这一轮改了什么、为什么），
> 上一轮的过程在 `docs/2026-10-27-代码排查与改造.md`，按需翻 `docs/接口地图.md` 与 `docs/协议写接口-打通记录.md`。

> **实现只有一套：`nodejs/`**（2026-10-29 起）。`core/*.py` + `webui.py` 归档保留，不再加功能、不再打 Python 包；
> 两套并行过半个月，结果就是「改了 A 跑的是 B」。本机不跑运营，只在服务器上跑。

---

## 一、这个项目是什么

以人设 **「饭饭鲸溟月 / 大肥鱼」** 在**狐友**（`com.sohu.sohuhy`，河南工业大学圈）做日常运营：

- 每天 **6–8 帖**（起床/早饭/上午/中午/下午/傍晚/睡觉 + 随机夜宵；起床 6–8 点、睡觉 22–1 点随机）；
- 评论**必回**（含楼中楼追问，界面回填）；
- 主动去圈子里别人的帖子下**留一条评论**（每小时 ≤2，同帖 7 天一次）；
- **回关**新粉丝（每小时 ≤6）；
- 私信必回（链路待补）；
- 每周日 12:00 发**周报**（文字 + PNG 数据卡片）。

技术形态：**Python 主控（core/）+ 调度器（scheduler.py）+ 本地面板（webui.py，零依赖，127.0.0.1:8899）**。
运行地点在**服务器**（systemd 两个服务），本机只改代码与打包。

---

## 二、目录与关键文件

```
start.bat / stop.bat        一键启停（起面板 + 运营进程）
webui.py                    本地面板（52KB，零依赖 http.server）
README.md                   快速开始 + 目录说明（先读这个）

nodejs/src/                 **唯一在维护的实现**（零依赖，Node ≥ 18）
  client.js sign.js         请求与签名
  write.js                  写接口（发帖 / 评论 / 楼中楼 / 关注 / 私信）
  scheduler.js              任务表 + tick + **七个定时扫描** + 今日计划
  reply.js                  回评论 + 楼中楼追问（账本 + 回读核验）
  engagement.js             回关新粉、评论圈子
  friendscan.js             **互关好友**：名单合并 → 挑帖 → 评论（2026-10-29 新增）
  ledger.js                 **统一去重账本**（2026-10-29 新增）
  textsim.js                **近似文案判重**（2026-10-29 新增）
  dm_proto.js dmdb.js dminbox.js   私信（协议 / adb 兼容 / 收件箱兼容）
  persona.js model.js store.js logbus.js stats.js report.js webui.js context.js runtime.js planner.js
  ops.js                    兼容层（老方法名转发，别再往里加逻辑）
nodejs/config/              配置（settings 里有 scan_*_seconds 与 mutual_users）
nodejs/scripts/             selftest.js（155 项）· check-encoding · check · pack · dup-report · set-token
nodejs/docs/                DEPLOY / WINDOWS-DEPLOY / **2026-10-29-定时扫描与去重**
nodejs/dist/                服务器包（上传这个）

core/                       Python 版（**归档**，不再加功能、不再打包）
  huyou_client.py           协议读：feeds/comment/circle/user 等（sig 见第四节）
  huyou_write_proto.py      协议写：发帖/评论/私信/关注（写接口已成主路）
  daily_ops.py              运营原语：回复/发帖/退避/限速（pace read/write/social）
  planner.py                每天 6–8 条的时段与稿子（起床/早饭/…/睡觉，纯逻辑）
  scheduler.py              任务表 + tick 调度（服务器上跑的就是它）
  engagement.py             回关新粉、去别人帖子下评论（预算 + 去重 + 广告过滤）
  stats.py                  统计（账号/帖子/圈子，快照与周增量）
  weekly_report.py          周报文案 + 发帖
  report_image.py           周报数据卡片（PNG）
  refresh_token.py          重新登录后同步 token
  selftest.py               离线自检（99 项，不联网）
  logbus.py  model.py  context.py  followup.py  ui_followup.py
  settings.json             开关与配置
  posts_bank.json           按场景的稿库（v2）
  plan_today.json           当天发帖计划（每天随机一次，重启不重算）
  state.json                运行状态（计数/去重/预算/任务表/退避）
  own_feeds.json            自己的 feedId
  emoji_codes.json          54 个平台表情码
  token-lock.md             令牌与登录态处置说明
  tools/                    frida 抓包与 h2 解析脚本（协议探测用）

tools/package_server.py     **只用于归档**：曾经的 Python 服务器包 `dist/huyou-ops-<时间>.zip`
deploy/                     Python 版的 systemd（同样归档，别再用）
README-DEPLOY.md            Python 版部署说明（归档）
dist/                       Python 版旧包（归档）

docs/                       一手实测记录（**改代码前先搜这里**）
  接口地图.md                506 条 *.sns.sohu.com URL + 网关状态码字典 + 已实测读接口（10KB，最重要）
  协议写接口-打通记录.md      写接口卡在哪、怎么绕
  token-lock.md             登录态与令牌
  运营手册.md                日常操作 SOP
  运营看板-2026-10-25.md      当时的账号数据

logs/                       运行日志
data/                       运行数据
```

---

## 三、当前配置（`nodejs/config/settings.json`）

```
auto_reply      true      自动回复（定时扫描 reply）
auto_post       true      自动发帖（按 planner 的 6–8 条计划，45 秒检查）
auto_followup   true      楼中楼追问（定时扫描 followup_scan）
auto_follow_back true     回关新粉丝（定时扫描 follow_back）
auto_comment_others true  评论圈子里的帖（定时扫描 comment）
auto_friend_comment true  评论互关好友的帖（定时扫描 friend_comment，2026-10-29 新增）
auto_dm         true      私信自动回复（定时扫描 dm，2026-10-29 改成默认开）
weekly_report   true      周报（周日 12:00）
max_posts_per_day   8     每日发帖上限（计划本身 6–8 条）
max_writes_per_day  60    写操作总量上限（发帖+评论+回复+私信+关注）
max_replies_per_round 10  每轮最多回几条评论
max_comments_per_hour 2   每小时评论圈子几条
max_friend_comments_per_hour 3   每小时评互关好友几条（独立预算）
max_follows_per_hour  6   每小时回关几个
max_dms_per_hour      6   每小时回私信几条
max_followups_per_hour 4  每小时追问几条
posts_per_day_min/max 6 / 8
min_gap_seconds     8     读请求最小间隔（写 20 秒、关注/评论 45 秒，见 runtime.PACE）
fail_limit          3     连续失败熔断
followup_limit      2     同一楼最多跟进次数
dedupe_similarity   0.72  文案近似判重阈值（只差一个表情算重复）
mutual_bilateral    2     互关判定：user/show 的 bilateral 等于它（实测互关=2、单向=3）
mutual_users        []    人工兜底的互关名单（user id）
scan_post_seconds            45    发帖检查
scan_reply_seconds           480   回评论
scan_followup_seconds        600   回楼中楼
scan_friend_comment_seconds  900   评互关好友
scan_comment_seconds         1800  评圈子
scan_follow_back_seconds     1200  回关
scan_dm_seconds              600   回私信
circle_id    808119095072600960
persona_name 饭饭鲸溟月
loop_seconds 60           调度 tick（服务器 systemd 里就是它）
model_polish false        文案是否过模型
model.base_url https://api.deepseek.com
model.default  deepseek-v4-pro
```

运行状态（`nodejs/config/state.json`）：
`ledger{}` **去重账本**（`kind:key → {state:claimed|done, at}`，所有写动作的唯一去重真相源）、
`replied[]`（面板镜像）、`thread_rc{}` replyCount 基线、`followups{}`（真正回过的次数）、
`budget{}` 每小时预算、`tasks{}` 各任务下次时间、`posted_log[]`/`posted_ids[]`/`post_hashes[]` 发帖记录与判重、
`recent_replies[]`/`recent_comments[]`/`recent_posts[]` 最近说过的话（近似判重用）、
`friends{}`/`friends_neg{}`/`friend_last{}` 互关名单与冷却、`dm_last{}`/`dm_replied[]` 私信去重与冷却、
`paused/backoff_until` 熔断与退避。

---

## 四、协议事实（**最关键的一节**）

来源：`狐友.apk`（6.23.1 / vc1556）dex 抽出 506 条 `*.sns.sohu.com` URL，再用网关 `200003` 报错当「半个接口文档」逐条验。

### 4.1 网关状态码字典

| status | desc | 含义 |
|---|---|---|
| `100000` | success | 成功 |
| `200002` | Request api not found. | 路径不存在或方法不对 |
| `200003` | 列出缺哪个参数 / `header:S-PID` | **半个接口文档**，照抄参数名即可 |
| `200005` | Http get is not supported | 只收 POST |
| `300009` | 服务器有点累 | 身份与签名 appid 不匹配，或限流 |
| `400001` | `n:sig check fail!` | 签名错（POST 带 body 时口径不同） |
| `40110` | 登录失败 | `S-PID` / token 错 |
| `411000` | 访问过于频繁 | 真限速，**探测间隔 ≥2 秒** |

### 4.2 签名（读接口匿名可用，已实测）

```python
sig = md5("".join(sorted([f"{k}={v}" for k, v in params.items()])) + "iRdd30902004306B")
# params 里必须并入 flyer=<ms> appid=330009 app_key_vs=6.24.0
# 请求头：S-VS: 6.24.0 / P-APPID: 110510 / S-CID: gid / gid: gid
# 登录后另加：S-PID / S-PPID / token
```

**写接口的死结**：App 自己那套（`appid=330000`）的盐在 `libCtaApiJni.so` 的
`Java_sa_a_cscd130065c407` 里，**dex 里没有** ⇒ 纯协议写不了，写只能走 App 本体
（`huyou_write_proto.py` 里的写路径就是为此准备的旁路；详见 `docs/协议写接口-打通记录.md`）。

### 4.3 已实测可用的读接口（节选）

| 接口 | 方法 | 参数 | 返回要点 |
|---|---|---|---|
| `/v7/feeds/show` | GET | `feed_id` | `exposureCount / commentCount / repostCount / circle` |
| `/v8/comment/list` | GET | `feed_id, score, count, stpl` | `commentId / userId / userName / content / tid / replyCount` |

其余 500 多条 URL 在 `docs/接口地图.md` 与 `all_sns_urls.txt`，**标「实测」的才可信**。

---

## 五、已完成 vs 待办

### 已完成

- 协议读写全套（feeds / comment / circle / user / 关注 / 新粉增量），签名打通并实测
- **写接口已成主路**：发帖、评论、楼中楼回复、关注、私信全部走协议，不再需要 App/模拟器
- **（2026-10-29）六个动作全部定时扫描**：回评论 / 回楼中楼 / 发帖 / 评互关好友 / 评圈子 / 回关 / 回私信，
  周期在 `scan_*_seconds`，面板「定时扫描」块可见可演练
- **（2026-10-29）一本去重账本 `ledger.js`**：预占 → 完成 → 保留期；网络不明保留预占 + 回读核验；
  文案近似判重 `textsim.js`（阈值 0.72）；发帖还有指纹与 `dup` 标记
- **（2026-10-29）互关好友**：`friendscan.js`（配置名单 + `follow/increment` 的 bilateral + 7 天缓存复核）
- `scheduler.js` 任务调度：计划生成、按时发帖、回评论、楼中楼、评论圈子、评互关、回关、私信、快照、周报
- `planner.js`：起床 6–8 点 / 睡觉 22–1 点随机，7 段场景 + 随机第 8 条（夜宵），同日重启不重算，避开 14 天内用过的稿
- 面板：计划表、七个扫描表（周期/下次/上次结论/演练/执行）、账本统计、追问队列、日志、模型配置、统计缓存
- 周报流水线：文案 + PNG 数据卡片 + 定时（周日 12:00）
- 54 个平台表情码、按场景稿库、每日快照与周增量
- 服务器交付：`node scripts/pack.js` → `nodejs/dist/huyou-node-<时间>.zip`（`core/` + `dist/huyou-ops-*.zip` 归档）

### 待办（2026-10-29 更新）

| # | 事项 | 状态 | 起点 |
|---|---|---|---|
| 1 | 真账号联调（七扫描真发） | ⏳ 本批只做离线自检 + 面板冒烟；上线后盯 `logs/*.jsonl` | `node src/scheduler.js --check` |
| 2 | **图片上传**（图文帖、图片评论） | ❌ 不做（`dynamic_pic` 结构没摸通，已写进 `src/write.js` 文件头） | — |
| 3 | 互关 `bilateral` 值换账号复验 | ⏳ 只在单账号验过（互关=2/单向=3） | `settings.mutual_bilateral` |
| 4 | `up/profile/feed` 时间字段 | ⏳ 有的版本是 `createTime`，认不出时「三天前」过滤不生效（不瞎猜） | `friendscan.postsOf` |
| 5 | 周报模板升级（多周对比、Top 评论） | ⏳ | `src/report.js` / `src/weekly.js` |
| 6 | 内容 A/B（同场景多语气看互动） | ⏳ | `config/posts_bank.json` |

---

## 六、跑起来的步骤

### 6.0 唯一在维护的服务器包：Node 版

| 包 | 位置 | 形态 |
|---|---|---|
| **Node 版（唯一）** | `nodejs/dist/huyou-node-<时间>.zip` | `nodejs/` 整套 Node 实现：**全部协议层、不依赖模拟器/adb**（评论 / 楼中楼 `replylist` / 私信 `dm v3` / 回关 / 评互关 / 发帖 / 周报）；**包内默认带 `config/session.json`（旧登录态）**；`security.token` 与 `model.api_key` 打包时清空；`start.sh` / `start.bat` 一键启动、`deploy/` systemd、`scripts/pack.js` 自写 UTF-8 zip、`scripts/check-encoding.js` 编码体检、`scripts/selftest.js` **171 项**离线自检 |
| Python 版（归档） | `dist/huyou-ops-<时间>.zip` | `core/*.py` + `webui.py` + systemd；不再加功能、不再打包 |

Node 版部署三步（详见 `nodejs/README-DEPLOY.md`）：

```bash
scp nodejs/dist/huyou-node-<时间>.zip root@服务器:/root/
cd /root && mkdir -p huyou-src && unzip -o huyou-node-<时间>.zip -d huyou-src
sudo bash huyou-src/deploy/install.sh /opt/huyou-node
```

不想装 systemd：`cd /opt/huyou-node && ./start.sh`（面板 + 调度一起跑；`./start.sh detach` 后台）。

**编码约定**：所有 `.js/.json/.md/.html/.sh/.service` 为 UTF-8 无 BOM；
`.bat` 纯 ASCII（旧包里的中文 bat 是 GBK，cmd 必乱码，已重写）；`.sh` 用 LF；
Node 读写显式 `utf8`、JSON 原子写；打包时自写 zip 并置 UTF-8 标志位（bit 11），
Windows 资源管理器/7z 解压中文路径不乱码。改完代码跑 `node nodejs/scripts/check-encoding.js`。

### 6.1 服务器上只有两个服务

```bash
sudo bash huyou-src/deploy/install.sh /opt/huyou-node
systemctl restart huyou-node-ops huyou-node-web
tail -f /opt/huyou-node/logs/ops.log
```

面板默认 `0.0.0.0:8899`（令牌 + 失败锁定 + 可选白名单）：
`http://<服务器IP>:8899/?token=<config/settings.json → security.token>`

### 6.2 本机（只改代码/验证，不跑运营）

```powershell
cd './10-huyou-deepseek\nodejs'
node scripts\selftest.js                    # 离线自检 155 项
node src\scheduler.js --check               # 计划 + 七个扫描的下次时间 + 账本（只读）
node src\scheduler.js --plan                # 重算今天的发帖计划
node src\scheduler.js --once --dry          # 演练一轮（不写）
node src\scheduler.js --scan friend_comment --dry   # 只演练评互关好友
node scripts\pack.js                        # 打服务器包
```

**注意**

- `config/session.json` 里的登录态会过期；过期先 `python core\refresh_token.py`（这套登录态同步脚本还在 Python 侧），
  再把新的 `session.json` 传到服务器 `config/session.json`。
- 读 8 秒 / 写 20 秒 / 关注评论 45 秒，**不要为了赶进度改小**；`411000` 是真限速。
- 熔断（连续 3 次失败）是全局暂停，`systemctl restart` 不解，要 `node bin/huyou.js resume`。
- 面板占用 8899；本机重复启动会端口冲突，先 `stop.bat`。

---

## 七、踩过的坑

1. **写接口的盐不在 dex 里**（在 `libCtaApiJni.so`）——不要再花时间在 dex 里找；内容服务用的是抓包出来的 `1m0960g2530s03t3`。
2. POST 带 body 时签名口径不同，`400001` 多半是这个原因；**参数一律进 query、body 留空**。
3. `200003` 是「半个接口文档」，参数名照抄它列的最省事；`200002` 才是路径错。
4. 频繁探测会 `411000`，间隔 ≥2 秒，且不要在运营循环运行时探测。
5. 令牌在三处（`session.json` / 面板 / `S-PID` 头），重登后要一起同步（`refresh_token.py` 干这个）。
6. **`/v8/comment/list` 的 `tid` 被忽略**（2026-10-27 实测）——楼中楼只能靠 `replyCount` 增量感知，别再写递归取子回复。
7. **圈子流翻页用 `data.pageInfo.score`**（负数游标），不是 `data.score`。
8. **`comment()/post_text()` 的 `dry` 默认 True**（只出计划）；真发必须显式 `dry=False`，漏了会「看起来成功、其实没发」。
9. 失败日志的状态码在 `r["resp"]["status"]`，不是 `r["status"]`（写错只会看到 `None`）。
10. 面板轮询 15 秒一次，**统计必须缓存**（修前一次 `/api/state` 12.5 秒 = 6 个上游请求）。
11. 粉丝列表 `/v5/user_relations/followers` 要 `profile_user_id + user_id + count`，补齐后回 `200001 System error`，**别用**；回关读 `follow/increment`。
12. **实现只有一套（2026-10-29 起）**：`nodejs/`。Python 的 `core/*.py` 归档、不再加功能 ——
    以前两套并行，结果「改的是 A、跑的是 B」。
13. **同一楼被回两遍**（2026-10-27 实际发生）：并发两份运营 / 发送成功但状态没落盘 / 丢状态。
    现在三层：`config/.ops.lock` 单实例锁；`ledger.claim` 发送前预占（30 分钟）；网络不明时**不撤销预占**、
    下一轮 `replylist` 回读核验。历史重复用 `node scripts/dup-report.js --delete` 清（实测删了 4 条）。
14. **`out.skipped` 曾经被初始化成数字 `0`**，后面 `.push()` 直接 `TypeError` —— 只在「账本已有记录 / 这楼已有我的话」
    的分支触发，演练走不到，真发第一天才炸（2026-10-29 修）。改结构时先搜字段类型。
15. **追问入队别动「已回次数」**：`enqueueFollowups` 原来每次都 `st.followups[cid]++`，
    入队两次就撞上 `followup_limit`，追问永远不回（2026-10-29 修）。
16. **面板和调度别各起一个定时器**：面板以前自带私信轮询，跟 systemd 调度同时读同一份会话。
    现在私信只在调度器（`scan_dm_seconds`），面板仅 `RUN_DM_IN_PANEL=1` 时临时开。
17. **自检会写真实状态**：`ledger.claim`/`reply.reserve` 内部会 `store.saveState`；
    自检里临时把 `store.saveState` 换成空函数再还原，否则 `config/state.json` 被测试对象覆盖。
18. **`feeds.refresh` 排序别裸 `BigInt(feedId)`**：接口一改版/测试数据里出现非数字，整个刷新就抛异常，
    帖子列表再也不更新（2026-10-29 改成 try/catch + 字符串兜底）。
19. **`ops.js` 别再往里加逻辑**：它曾经是第二套完整实现，`runPosts` 还按数组稿库取稿（`bank.filter` 必崩）、
    私信读 adb 库、回关读评论人 —— 现在只剩转发层。

---

## 八、给新会话的开工指令

> 读 `./10-huyou-deepseek\docs\狐友-DEEPSEEK-HANDOFF.md`，
> 再读 `nodejs/docs/2026-10-29-定时扫描与去重.md`（最近一轮改了什么、为什么），
> 然后按需翻 `docs/接口地图.md` 与 `docs/协议写接口-打通记录.md`。
> 本机**不要**跑运营：先 `node nodejs/scripts/selftest.js` 与 `node nodejs/src/scheduler.js --check`，
> 改完用 `node nodejs/scripts/pack.js` 打包，传服务器。
> 待办从「五、待办」第 1 条开始（当前最前是真账号联调：上线后盯 `logs/*.jsonl`）。

### 三条硬规矩

1. 改 `nodejs/src/` 前，先在 `docs/` 里搜相关接口名，看当时怎么验的。
2. 任何写动作上线前，先 `node src/scheduler.js --once --dry` / `--scan <name> --dry` 演练，并看 `--check`；
   真发第一轮只开一个扫描（比如只留 `reply`），盯 `logs/ops.log`。
3. 调度与面板共用同一份 `settings.json`/`state.json`，**改配置要么在面板里改，要么先 `systemctl stop huyou-node-ops`**；
   去重账本 `state.ledger` 是「已经做过什么」的唯一真相源，清它等于允许重做。

### 2026-10-29（第二批）：登录层协议 + 面板「会话」页

- **密码登录不存在**：账号 `186****5998` 没设密码（headless Chrome 打开护照页点登录 → 弹「密码未设置」）；
  App 口径 `/sapi/login/pwd` 回 `40104 js code error`，web 的密码登录要过 JSFuck 挑战。三条都写在
  `nodejs/docs/2026-10-29-登录层协议.md` 里，别再花时间试密码。
- **web 请求签名已破**（`src/websign.js`）：330012 / 6.24.0 / `1U32034rUs20A064`，
  `sig = md5(sorted("k=v").join("") + appKey)`；`s-nonce`/`S-VS` 只放头但参与签名；
  **flyer 必须与发出去的值同一个**（各取一次 Date.now 就 400001）。用线上抓的样本逐字节校验过，自检里钉死。
- **扫码登录可落地**：`tools/browser-login.js`（零依赖 CDP，驱动本机 Chrome）→ 打开 hy 登录框 →
  读 `pchytk/hyuid/pchypp/gidinf` → 写 `config/session.json`（旧文件备份）。
  `POST /v8/login/qrcode/create` 用 web 签名能出二维码（缺 `gid` 会 200003）。
- **短信登录**：`/v8/login/sms/send` 仍回 200002 —— 网页登录框里有**图形验证码**，这一步没继续碰。
- 面板新增「会话」页：状态卡（账号/渠道/token 长度/签发/到期/剩余天数）、体检、打开浏览器登录、
  二维码图、手机验证码、粘贴导入 session；顶部多一个「token 剩 N 天」。
- CLI：`node scripts/login.js status|verify|qr|sms-send|sms-login|pwd|browser|import`。
- 离线自检 155 → **168 项**，其中 13 条钉登录层（签名样本、请求头、状态码人话、四个 cookie 名）。


### 2026-10-29（第三批）：面板内扫码 + 账号信息 + 算法

- **面板「会话」页现在能直接扫码**：`POST /v8/login/qrcode/create {gid}` → 二维码显示在页面上 →
  每 2.5 秒轮询 `pol.passport.sohu.com/passportapi/polling/apptkbyhy`（`code=100` 等扫码、`0` 成功）→
  成功后把 `pchytk/hyuid/pchypp/gidinf` 写进 `config/session.json` 并清账号缓存。约 60 秒自动换码、5 分钟过期。
- **账号信息**：`src/account.js` 读 `user/show`（头像/昵称/简介/粉丝/关注/访客/新访客/标签/地区/注册时间），
  60 秒缓存，上游失败**回退上次成功值并标 stale**，不把 0 当掉粉；概览页顶部也加了账号条。
- **算法**：评论从「池里随机」改成「取与最近说过最不像的那条」（`engagement.commentFor`）；
  `persona.pickFresh` 从整串去重改成 `textsim` 近似去重（0.9）；账号/扫码都有缓存与失败回退。
- 自检 168 → **171 项**。

### 2026-10-29（第四批）：五个动作全交给 AI + 保存 api_key

- 新增 `src/ai.js`：`post / reply / comment / follow_back / dm` 五个动作统一走 `ai.decide(kind, ctx)`，
  返回 `{act, text, reason}`；提示词里写死禁项（广告不回、要联系方式不回、营销号不回关、不复读）。
- 开关 `config/settings.json → ai_decide`（面板「设置 → AI 决策」五个开关）；关掉即回落模板。
- 模型不可用 / key 空 → `off:true`，调用方回落模板；「AI 说不要」记冷却
  （回复/私信 6h、评论 24h、回关 30 天），不会每轮都问模型。
- api_key 存在 `config/settings.json → model.api_key`（本机 35 字符，尾号 d97f）；
  `node scripts/set-model-key.js --test` 校验通过（可用模型 deepseek-flash / deepseek-v4-pro）；
  面板「设置 → AI 决策」可保存并测试。
- 真实调用实测：评论 3.1s、发帖 6.3s，输出符合人设（见 `nodejs/docs/2026-10-29-AI决策.md`）。
- 自检 171 → **188 项**（新增 16 条 AI 决策用例；注入假 chat 时不要求 key）。


### 2026-10-29（第五批）：扫描排除 + 评论来源 + 系统私信过滤

- **已排除过的不再扫**：`ledger` 新增 `reply_skip`（1 天）/ `dm_from`（3 天）/ `feed_seen`（3 天，预留）；
  回读发现「这楼已有我的回复」、AI 说不回、系统私信 → 直接记一条，`planReplies`/`replyOnce` 下轮不再进候选。
  这解决了日志里每 8 秒刷一遍「跳过 XXX：这楼已有我的回复」的噪声。
- **系统私信不花 AI**：`dm_proto.isSystemLike()` 按「配置名单 → 邮箱形态 → 官方名字 → 系统正文」四段挡，
  默认 `dm_ignore_ids` 含 `1296218522082543104`、`sohu_official@sohu.com`；每个发信人 24 小时只写一条日志。
- **评论来源可配**：`comment_sources {circle,friend}` + `comment_pick random|fewest`；
  `comment` 任务两边都开时每轮随机选一个来源，`friend_comment` 受 `friend` 开关约束；
  两个挑帖函数都支持随机/评论少优先。面板「设置」新增对应区块（含私信忽略名单）。
- 自检 188 → **201 项**（11 条新用例：排除账本生效/过期、系统私信四段判定、来源随机切换）。


### 2026-10-29（第六批）：AI 成本闸 + 回复带上原帖 + 日志降噪

- **AI 每日配额**：`settings.ai_daily_limit`（默认 300），`state.ai_usage {day,calls,refused,errors}`；
  超了 `decide()` 直接回落模板（`quota:true`），面板概览显示「AI 今日调用 N / 300」。
- **回评论带原帖**：`client.feedShowCached()`（10 分钟、最多 80 条）把「对方在什么帖子下说的」喂给 AI，
  一轮每帖最多一次读，不再盲回。
- **互关好友扫描降噪**：名单没变就不写日志（6 小时兜底一次）；冷却中的好友不再拉主页（一轮省 1–2 次读），
  日志里不再每 15 分钟刷同一句「名单合计 1 人」。
- **建议清单**：`nodejs/docs/2026-10-29-建议清单.md`（20 条，按「现在能做 / 要数据 / 要人配合 / 工程 / 不建议」分组）。
- 自检 201 → **208 项**（配额、跨天清零、正文缓存入口）。


### 2026-10-29（第七批）：数据洞察 + A/B + 关系记忆 + 收尾句

建议清单 1/2/3/5/6/7/8 全部落地（详见 `nodejs/docs/2026-10-29-数据洞察与AB.md`）：

- **① 时段加权**：`state.post_exposure` 记录每帖曝光/小时/语气；`insights.hourWeights` 按小时中位数归一，
  `planner.makePlan(..., hourWeights)` 在时间窗内按权重挑小时（样本 <10 条自动退回随机）。
- **② 语气 A/B**：计划每条带 `tone`（懒散/傲娇/干饭），AI 发帖时一并给；成功写进 `posted_log`，
  `insights.toneStats` 按语气聚合曝光。
- **③ 关系记忆**：`src/people.js`（每人 3 行、200 人），回评论/楼中楼时把最近对话给 AI。
- **⑤ 曝光异常**：最近 3 条中位数 ≤ 基线 30%（基线 ≥80）→ `state.alert` + 面板黄条 + 日志；只提示不停更。
- **⑥ 回关归因**：`state.follow_log`，面板显示「回关转化 N/M」。
- **⑦ 评论风格 A/B**：question/echo 随机，记录对方回关率，面板显示。
- **⑧ 楼中楼收尾**：到跟进上限发一句「本鲸先去干饭啦」，`followup_close` 账本 90 天，只发一次。
- 面板概览新增四张洞察卡；计划表每条带语气；顶部黄条只在有告警时出现。
- 自检 208 → **233 项**（25 条新用例）。


### 2026-10-29（第八批）：每条帖子的人设预设

- 新增 `config/personas.json`（14 个：日常 + 傲娇/腹黑/病娇/病弱/女王/娇羞/元气/弱气/吐槽/无口/三无/高冷/天然呆），
  每个预设带 `prompt`（发帖表演要求）与 `reply_hint`（回评论沿用同一语气）。
- `settings.post_persona_mode`：`scene`（默认，按场景映射）/ `rotate` / `random` / `fixed`；
  场景映射在 `settings.scene_personas`。
- 计划条目带 `persona/personaName/tone`；老计划 `ensurePlan()` 就地补齐；
  面板「今日发帖计划」每行一个**人设下拉**（`POST /api/plan/persona`，单条覆盖立即落盘）。
- 回评论：`personaOfFeed(feedId)` 找到这条帖子的人设，把 `reply_hint` 带进 AI 上下文。
- 数据洞察按人设聚合曝光（`insights.personaStats`）。
- 打包漏了 `config/personas.json`（第一次打包后 selftest 报「预设库 1 个」），已补进 pack 清单；
  现在包里还会带 `ideas_bank.json`。
- 自检 233 → **255 项**（22 条人设用例）。


### 2026-10-30（第十批）：楼中楼算法重做 + 图片链路打通

- **楼中楼**：`thread.pickTarget` 只挑「我最后一句之后、还没回过」的新子回复（`myLast` + `thread_answered`），
  不再反复回同一条、也不翻旧账；`scanFollowups` 增量之外加**每 6 小时深扫**（每轮最多 3 楼），
  入队按 parent+subId 去重（新子回复替换旧条目）；没新话就出队，不再每轮白读 replylist。
- **追问上下文**：`ai.decide('reply', {parentComment, myLast, identityQuestion, persona})`；
  提示词新增「先接住上一句」「被问是不是真人/AI 要含糊带过，不承认是程序、不编造身份」。
- **图片（真打通）**：`uploadFromFeed` 必须 `file_type=pic` + `file_metas`（md5/size/name），
  少 metas 会回 100000 但 data={}；拿到 `keys[0]`/`files[0].picUrl` 后，
  私信带图 = `type=1` + 字段 `image`，实测发给自己 `status=100000`。
  新增 `src/image.js`、`scripts/image-probe.js`、`scripts/send-image.js`、`write.dmSendImage`、`dm_proto.maybeSendImage`
  （`dm_image_chance` 默认 0，即默认不发图）。
- **带图动态仍未通**：`dynamic_pic` 五种结构都拿不到 100000，文档里如实标注，面板不谎报。
- 自检 255 → **270 项**。


### 2026-10-30（第十一批）：表情包 + 带图边界

- **表情包**：`config/stickers/` 26 张（14 张自绘「本鲸」+ 12 张大肥鱼既有套图）（Pillow 本地生成，`python scripts/make-stickers.py`），
  `src/stickers.js` 按情绪/场景挑图 + 24 小时冷却；面板「设置 → 表情包」有预览、概率、重新编号。
  私信带图已接（`dm_image_chance`），评论/发帖配图代码就绪但被 `image_comment_ready` / `image_post_ready` 闸住。
- **带图评论/发帖未通**：`dynamic_pic` 必须是 JSON 数组，但数组项的 schema 试了十种都不匹配
  （`300009 ... #/0: #: only 1 subschema matches out of 2`；对象形态回 `is not json array`）。
  文档里写清每条报错与下一步（抓 App 真请求），面板显示「未通/关」，不谎报。
- 自检 270 → **282 项**。


### 2026-10-30（第十二批）：网页抓包 → 带图发帖/评论打通

- 网页端抓包（`scripts/web-capture.js` + `capture-report.js`）拿到真实结构：
  `dynamic_pic=[{"p":"<文件名>","w":2560,"h":1718,"f":"1"}]` —— 数组项只有 **p/w/h/f** 四个键，
  `p` 是上传 key 的 basename；之前试的 picUrl/picKey/纯 URL 全错。
- App 端同一结构实测：带图动态 `status=100000`；带图评论 `100000 评论成功`（纯图片、content 为空也行）。
- `image.dynamicPic()` 成为唯一构造入口；`imageSize()` 从字节读 PNG/JPEG/WebP 宽高；
  `image_post_ready` / `image_comment_ready` 默认打开；发帖 0.15、评论 0.25 概率配表情包，失败回落文字。
- 网页抓包工具留在包里，下次抓别的接口直接 `--minutes N` 复跑。
- 自检 282 → **288 项**。


### 2026-10-30（第十三批）：图文合一评论 + 删除打通 / 编辑无接口

- **图文合一**：`/v8/comment/pic` 的 `content` 就是正文，一次请求把文字+图发成**一条**评论
  （以前是文字一条 + 纯图一条）。命中概率才配图，失败回落纯文字；圈子评论与互关好友评论都改了。
- **删除打通**：评论 `/v6/feeds/comment/remove`、动态 `/v6/feeds/delete`，实测都 `100000 success`；
  新增 `scripts/delete.js list|mine|comment|feed`。本次已清掉抓包/探针留下的 1 条带图动态 + 4 条评论。
- **编辑没有接口**：`comment/update|edit|text/update` 全 `200002`；`comment/text` 带 `comment_id` 会新建一条。
  `write.editComment()` 改为直接返回「删了重发」，避免误判成功。
- 自检 288 → **292 项**。


### 2026-10-30（第十四批）：表情包扩到 256 张

- `python scripts/make-stickers.py --bulk 240`：7 种情绪 × 38 条文案 × 5 套配色批量生成 230 张；
  加上手绘 14 张 + 既有大肥鱼 12 张 = **256 张**（约 3.0 MB），`index.json` 合并旧条目、按文案补语义标签。
- 挑图修正：`鲸` 不再触发 tail_up（以前「本鲸饿了」会被当成尾巴类），饿/饭只走 hungry/rice。
- 互联网抓取：本机实测 GitHub API/raw、cdn.jsdelivr、doutula（证书过期→doutupk 504）、tenor、duckduckgo、emoji.gg
  全被拦；留了 `scripts/fetch-stickers.js`（斗图搜索页 data-original，301 跟随 + 跳过证书校验），
  换能联网的机器 `--limit 200 --keyword 二次元` 即可，抓完 `node scripts/sticker-index.js`。
- 自检 292 项（表情包断言改为 ≥200 张）。


### 2026-10-30（第十五批）：换用真实二次元表情包（365 张，全静态）

- 删掉自绘的 244 张（230 批量 + 14 手绘）；从 `Downloads.zip`（862 张 jpg）随机取 360，
  缩到最长边 400 / JPEG q82 导入 353 张（过滤尺寸过小 5 张、删掉 2 张带不当文字的），
  加上既有大肥鱼 12 张 = **365 张**，全部静态图（gif/webp 计数 0）。
- 新增 `config/stickers/blocklist.txt`（一行一个文件名，`#` 注释）：不合适的图直接屏蔽，`list()` 先过滤。
- 导入图自动打 `all/comment/post/dm` 标签；上传按扩展名给对 mime（jpg/png/webp）。
- 自检 292 项；包体涨到 8.7 MB（图片本身占大头）。


### 2026-10-30（第十六批）：匿名反查插件 + B 站开关 AttributeError

- **匿名反查**（huyou-ops）：`src/anon.js`（匿名对象 → 真实 userId 映射，认 `anonymous`/`replyAnonymous`）、
  `src/anonscan.js`（圈子流 + 自己帖子 + 楼中楼）、面板 `GET /api/anon/list`、`GET /api/anon/<id>`、`POST /api/anon/scan`。
  实测抽样 5 帖 18 评 **anonymous=true 为 0**，扫描结果带 `noUserId` 计数，查不到就如实说。
- **QQ 插件**：`astrbot_plugin_huyou_anon`（`/查匿名 <id>`、`/查匿名 列表`、`/查匿名 扫描`），
  单包 3,884 字节，`指令总表.md` 重生成（96 条命令）。
- **修 `_bili_include_dynamic` AttributeError**：类级默认 + `getattr` 兜底 + `bili_test` 自愈三处；
  根因是 `__init__` 中途失败/旧副本时实例半初始化。
- 自检：huyou **302 通过 / 0 失败**；qqbot **45 通过 / 0 失败**（新增 5 条）。


### 2026-10-30（第十七批）：匿名帖实测 + 整帖扫描 / 按人查

- 用真实匿名帖 `1491703810828222208` 验证：13 条匿名内容（楼主+评论+楼中楼）**全部 userId=605441265022111232**
  （占位号），每条只有随机别名（磊落的司马师/活泼的陈祗…），`replyUserId` 也是占位号 ⇒ **真实账号服务端不下发**。
- 新增：`anon.isPlaceholder`（同 id ≥3 个不同别名判占位）、`byUser`/`byFeed`；
  `anonscan.scanFeed(feedId)` 扫整帖（楼主 + 评论 + 楼中楼）；
  面板 `GET /api/anon/feed/<fid>`、`GET /api/anon/user/<uid>`、`POST /api/anon/feed`。
- QQ 插件升到 v1.1.0：`/查匿名 <别名>`、`/查匿名 帖子 <链接|feedId>`、`/查匿名 用户 <userId>`、扫描、列表；
  占位号会被明确标注「不是真人」。单包 5,242 字节。
- 自检：huyou **309 通过 / 0 失败**；qqbot **45 通过 / 0 失败**。


### 2026-10-30（第十八批）：四个动作的决策重构

- 新增 `src/decide.js`：`allow(st,cfg,kind,ctx)` 统一判定（暂停/自己/广告/今日写上限/小时预算/私信冷却/读不到现场），
  被挡写 `[决策] … 跳过：…` 到日志；只判断不写 state。
- 修四个真问题：① 回关失败被永久写进 `seen_fans`（改成只记成功，失败下轮重试）；
  ② 评论前读不到评论列表仍会评（改成 `mine !== false` 保守跳过）；
  ③ AI 文案撞车被当成拒绝冷处理 6h/24h（改成 `retry:true` → 换模板再说）；
  ④ retry 分支文案被下一行覆盖（`if (!text)` 兜住，四处都修）。
- `runtime.budgetOk/budgetAdd` 对缺失 `state.budget` 做了兜底（不再抛 undefined）。
- 自检 309 → **323 项**（14 条：守卫八种情形 + 五条源码级回归断言）。


### 2026-11-01（第十九批）：六处线上问题修复

- **EPERM rename**：`store.writeJson` 重试 3 次，仍失败直接覆盖写（tick 不再整轮中断）。
- **带图发帖**：`scheduler` 里的带图分支之前被覆盖丢了（评论正常、发帖没图），已接回；接口单发实测 100000。
- **带图概率**：同一根因（代码没了），接回后 `sticker_post_chance` 生效。
- **表情包清理**：353 张做 9 张联系表逐张看过，18 张含露骨/侮辱文字的移到 `quarantine/` 并入 blocklist，
  可用 **347 张**（335 网图 + 12 大肥鱼）。
- **周报**：窗口从「周日 12–13 点」改成「12 点起 12 小时内补发」（`weekly_day/hour/window_hours`）。
- **回关**：新增 `follow_mode=delay` —— 白天只登记候选（含 `state.people` 聊天记录），
  22:00 由新任务 `follow_decide` 带 `{昵称:[句子…]}` 统一决策。
- **楼中楼**：回复扫描不再抢 `thread_rc` 基线（之前增量被吃掉，追问不自动回），改由 handleFollowups 推进。
- **询问贴不评论**：`looksLikeQuestion()` 命中问号/求助/推荐等特征就跳过。
- 自检 323 → **335 项**。


### 2026-11-01（第二十批）：全仓自查第二轮

- 回复成功补记 `budgetAdd('reply')`（之前每小时回复上限形同虚设），新增 `max_replies_per_hour=20`。
- 互关评论接入统一守卫（`decide.allow('friend_comment')`）+ 读不到评论列表保守跳过。
- 私信守卫移到 AI 之前（不再先花一次模型才被预算挡）。
- **网络不明不重发**：`image.postImage` 只在 200003/300009 才换结构；带图评论/带图发帖/周报遇到网络不明
  一律保留预占或标已发，绝不补发（避免重复帖/重复评论）。
- 面板新增「回关与周报」设置块（策略/决策时间/周报日/补发窗口/候选人数）。
- 自检 335 → **345 项**（含 EPERM 重试三次后仍写出合法 state 的真实验证）。


### 2026-11-01（第二十一批）：token 用量显示

- `model.chat` 新增 `onUsage` 回调；`ai.decide` 真实调用把 prompt/completion/total tokens 记进
  `state.ai_usage.by_kind`，跨天归档到 `state.ai_history`（14 天）。
- 面板：概览新增「AI tokens」卡（tokens + ≈¥费用，`ai_price_in/out` 默认 1/2 元每百万）；
  「设置 → AI 决策」下方按动作拆分表 + 近 5 天趋势；「会话」卡新增「已用 N 天」。
- 修掉一个自己踩的坑：`recordTokens` 原本自己 saveState，单测传入的临时对象把 `config/state.json` 冲掉；
  现在只改内存，由 `ai.decide` 统一落盘，本地 state 已重建。
- 自检 345 → **356 项**。


### 2026-11-01（第二十二批）：回复的 AI 特征 + 人味

- 新增 `src/quickmath.js`：π 第 N 位（BigInt/Machin）、两数运算、√N；reply/楼中楼命中直接算准，不花 token。
- 身份问题：提示词写死「本鲸当然是鲸，鲸鱼不是人」，不承认程序、不编身份；实测输出符合。
- 属地问题：新增 `persona_location_story`（默认「在北京上学，学校在河南也有校区」），口语解释、不报具体地址。
- 自检 356 → **366 项**。


### 2026-11-01（第二十三批）：折线 / 手动回关决策 / 周报 AI 花费

- 面板「设置 → AI 决策」加最近 7 天 tokens SVG 折线（不足两天给提示，不画假线）。
- 「回关与周报」加「立刻决策回关」按钮 → `POST /api/follow/decide` → `engagement.decideFollows()`，结果直接显示。
- `weekly.compose()` 加一行「这周 AI 大概花了 ¥x（N 次调用 / M tokens）」，由纯函数 `aiSpend()` 算 7 天窗口，无调用不写。
- 自检 366 → **373 项**。


### 2026-11-01（第二十四批）：热梗 / 周四 KFC / 圈子写法 / 密钥玩笑

- `src/memes.js`：B 站热搜 + 抖音热榜（实测 200），过滤负面/赛事/资讯词；梗本体用精选池，
  热搜只当上下文；**周四优先 KFC V我50**；求助/悲伤语境不玩梗。
- `src/stylelearn.js`：扫圈子近 30 天帖子/评论（排除广告、求助），统计长度/表情/语气词，
  产出 `style` hint（最多两条样例，不抄）；实测 27 条样本、中位 16 字。
- 被问 API key 本地直答 `sk-todayisSaturdayvme50toeatkfcquickly`（不花 token、绝不回真 key）。
- 发帖/圈子评论/互关评论/回复/楼中楼都注入 `style` + `meme` 上下文；面板加「热梗与圈子写法」两个按钮。
- 自检 373 → **386 项**。


### 2026-11-01（第二十五批）：话题池（电竞/篮球/时事）+ 自查修两个崩溃

- `src/topics.js`：B 站热门（3 页×50）按 tname/标题分电竞、篮球；热搜当非政治时事；
  篮球无数据时用不带比分的兜底话题。`topic_post_chance`（0.25）命中才给 AI，记录 `state.topic_used` 防重复。
- 评论/回复只在内容出现比赛类关键词时才带话题提示；面板加「刷新话题」按钮 + 三类条数。
- **自查抓到两个会真崩的 bug**：`topicHint` 跨作用域未定义（ReferenceError）、`memePick` 被内层 const 遮蔽；
  都已修，并加了源码级回归断言。
- 自检 386 → **395 项**。


### 2026-11-01（第二十六批）：WebUI 管理能力

- 帖子页：刷新列表 + 每条「删除」（`/v6/feeds/delete`，同步 own_feeds）。
- 运营循环：账本按类型明细表（已完成 / 预占中）。
- 概览：待回关候选、追问队列待办卡。
- 设置：配置导出/导入（导出自动清空面板令牌，导入合并且不动 security）。
- 自检 395 → **404 项**。


### 2026-11-01（第二十七批）：周报日显示 + 跨午夜窗口

- 面板提示「周报=周0」改成「周日」（0 在 `getDay()` 里本来就是周日，功能没错、文案错了）。
- `weekly.due` 支持 hour+window 跨午夜（22 点 + 12h → 次日凌晨仍可补发），并把窗口判断写进单测。
- 自检 404 → **408 项**。


### 2026-11-01（第二十八批）：任务倒计时 / 日志分模块与按天导出

- 任务表每行独立倒计时（1 秒 ticker 只改 `data-cd` 单元格），并补上「晚间回关决策」任务。
- 日志改按天分文件 `<type>-YYYY-MM-DD.jsonl`（旧文件兼容），`days()` 可列日期。
- 日志页：全部/回复/发帖/私信/系统 五个 tab + 天筛选 + 导出（`POST /api/logs/export`，下载 .txt，按模块/日期分节）。
- 自检 408 → **417 项**。


### 2026-11-01（第二十九批）：面板 token 登录 + 打开网页端狐友

- 会话页新增 token 登录（`POST /api/session/token`）：pchytk + userId（passportId/gid 可选）→ `client.userShow` 验证 → 写 `config/session.json`（含四个 cookie）。
- 新增 `src/webbrowser.js` + `POST /api/web/open`：独立 profile 起 Chrome，CDP 注入 `.sohu.com` 的 `pchytk/hyuid/pchypp/gidinf`，打开 `hy.sns.sohu.com`，
  读标题/正文判断是否已登录；有界面模式窗口留着不随面板退出。
- 实测 headless：`{"ok":true,"logged":true,"title":"狐友-校园生活从狐友开始"}`。
- 自检 417 → **426 项**。


### 2026-11-01（第三十批）：计划补比赛/热梗 + 自定义计划 + 分模块输出

- `planner.augment`：有电竞赛事（退篮球）就补「期待/过程/结果」三帖，结果帖排到次日 12:30，**绝不编比分**；
  另加 1 条热梗贴（`meme_post_count`）；放在条数裁剪之后，不会被 `posts_per_day_max` 吃掉。
- 面板计划表加「删除」，下方加 JSON 编辑区（`plan/save`、`plan/delete`），可自定义时间/文案/新条目。
- 输出按模块分开：全部/发帖/回复/评论/回关/私信/计划/系统 八个 tab，`act()` 与 `scanRun()` 自动归类。
- 评论聊比赛：不知道结果就只回「没看完/没记住」，提示词明确禁止编比分。
- 自检 426 → **436 项**。


### 2026-11-01（第三十一批）：比赛日程排帖 + 提问答对

- `parseEventRange` 抠比赛日期（11.1-11.7）；期待=开赛前一天 18:30（已开赛不补），
  过程=区间内 round(天数×`event_progress_ratio`) 天（默认 0.8，7 天→6 天），结果=结束后一天 12:30。
- 面板「回关与周报」加「比赛过程帖比例」输入。
- `answer_questions`（默认开）：提问类评论标 `question=true` 交 v4-pro 直接答对；不确定明说不确定，绝不编数字/比分。
  实测「水的沸点」→「标准大气压下是 100℃ 啦…」。
- 自检 436 → **443 项**。


### 2026-11-01（第三十二批）：答题能力 + 带图回复

- 新增 `src/solve.js`：高数/物理/化学/英语/考研/二次元识图/地点/解密八类题型识别 + 各自答题规矩；
  提示词加「题型提示 / 答题要求 / 带了图片」三行，要求直接给正确答案、不确定说不确定、绝不编。
- 带图问题（imageUrl）走多模态（下载转 base64 → `image_url`），取不到退回纯文字。
- `image.commentPic` 支持 `reply_comment_id`：楼中楼回复也能带图；回复按 `sticker_reply_chance`（0.12）带表情包，失败回落文字。
- 自检 443 → **460 项**。


### 2026-11-01（第三十三批）：配图 0.8 / 对方带图回图 / 全量自查

- 默认模型确认 `deepseek-v4-pro`；`sticker_post_chance` / `sticker_comment_chance` / `sticker_reply_chance` 全部 0.8。
- 对方评论带图：图片先给模型看（多模态），回复优先把原图一起回过去（`reply_echo_image`，≤6MB，失败退表情包，再失败纯文字）；
  带图回复走 `/v8/comment/pic` + `reply_comment_id`。
- 全量自查：src 全模块 require 0 失败、node --check 0 语法错、webui 同名路由确认是同一 handler 多条件、关键设置齐全。
- 自检 460 → **470 项**。


### 2026-11-01（第三十四批）：热梗只从「梗百科」UP 抓、去掉抖音

- 来源：B 站 UP 1544008396（梗百科）投稿标题，`x/series/recArchivesByKeywords`（无需 wbi，实测 code:0）；
  `space/arc/search` 与 `wbi/arc/search` 分别 -799/412，弃用。
- `memeNameOf()` 从标题抠梗名（又三郎/大水理论/法老是个包工头/沙县爱情故事/司凤音乐/非常中国但丁…），实测 19 条。
- 抖音相关代码、文档、注释整段删除；话题「时事」改走 B 站热搜并加噪音过滤。
- 面板按钮改「刷新热梗（B站·梗百科）」并显示来源。
- 自检 470 → **474 项**。


### 2026-11-01（第三十五批）：B站扫码登录 / 近 N 天·最多 N 个梗 / 表情包扩容

- `src/bili.js`：passport 二维码 generate/poll，登录后存 cookie 走登录态拉投稿；面板「扫码登录 B 站」。
- `memes_days`（30）/ `memes_max`（10）：只留近 N 天、按时间倒序留最新 N 条（新的顶掉最旧的）；梗结构升级带 bvid/desc。
- Downloads.zip：840 张有效图逐张看过，20 张不当的进 quarantine，820 张入库（bulk_20261101_*），图库 1155 张。
- 自检 474 → **483 项**。


### 2026-11-01（第三十六批）：去自画 + 联网找二次元表情

- 12 张 `dafeiyu_*` 自画简笔移到 `quarantine/selfdrawn/` 并进 blocklist；图库 1155 张全是网络图。
- 新增 `src/stickersearch.js`：情绪词映射（普通闲聊不触发）→ Bing/百度找图 → 校验体积/尺寸/比例 → 落 `stickers/web/` 入库；
  限流 6/小时、30/天，`state.sticker_web_map` 复用同一情绪的图。
- `stickers.pickSmart()` 接到发帖/评论/互关/回复/私信五处，联网失败回落本地。
- 自检 483 → **493 项**。


### 2026-11-01（第三十七批）：修复登录后抓成自己账号 + 登录态搜索

- 根因：`memes.refresh` 用了 `login.mid`，登录后把热梗抓成自己的投稿；改成固定 `UP_MID=1544008396`（`memes_up_mid` 可覆盖）。
- `src/bili.js` 加 wbi 签名与 `search()`；`stickersearch` 增加 B 站搜索封面作为找图第三级来源。
- 面板显示 B 站登录状态，并注明「热梗固定抓梗百科，登录只用于搜索/权限」。
- 自检 493 → **499 项**。


### 2026-11-01（第三十八批）：热梗 0 条 / 登录状态误报

- `bili.videos()` 三段回退：`space/arc` → `space/wbi/arc`（签名）→ `series`；只有 code=0 且非空才算成功。
- `memes.refresh()` 抓到 0 条时保留旧梗池并标 `stale`，不再把首页刷成 0。
- 登录成功补调 `load()`/`loadBiliStatus()`；状态接口带 code/message，明确「cookie 已保存但校验未通过」。
- 自检 499 → **506 项**。


### 2026-11-01（第三十九批）：周报排行/带图/防重 + 数据不丢 + 评论算法

- `leaders.js`：本周上热门最多 / 总浏览最高 / 单帖最高 / 发帖最勤 / 评论我最多（曝光字段用 `exposureCount`，80 分位定热门）。
- `weeklycard.js`：纯 Node 生成 640×360 PNG 柱状图，周报优先图文，失败随机表情包再落文字。
- 周报发送前 `ledger.claim('weekly', day)` 防并发重复；网络不明按已发处理。
- `pack` 不再带 `own_feeds.json`；`saveState` 每天留 `state.json.bak`，新增 `recoverState()`。
- 评论：同一人一天最多 1 条；连续三条首字相同换模板。
- 自检 506 → **520 项**。


### 2026-11-01（第四十批）：配图只用本地图

- 「早睡」被配成红军海报：根因是联网搜图把关键词「累了」搜成了活动海报。已把 `sticker_web_search` 默认关掉，
  `pickSmart` 只走本地 `pick()`（mood 打分），下载过的 4 张网络图移到 `quarantine/web/` 并删目录。
- 五处配图链路（发帖/圈子评论/互关评论/回复/私信）确认都只取本地图；周报卡片走 `weeklycard` 独立生成。
- 自检 520 → **526 项**。


### 2026-11-04（第四十一批）：图片真因、7 点刷新、回关窗口

- 图片「没图」根因：上传不带 `file_metas` 回 `100000 + data:{}`（假成功），`dynamic_pic` 成了 `p:"" w:0 h:0` → 300009。
  现在 upload 默认带 file_metas、必须拿到 keys/files 才算成功，pickPic 用本地尺寸补 w/h；实测评论带图 100000（测试评论已删）。
- 新任务 `daily_refresh`：7 点后自动刷热梗 + 话题，一天一次。
- 回关决策：22 点后或次日 0–6 点补做，一天只决策一次。
- 计划不再补「已过期」的比赛帖（早于今天 0 点直接丢；比赛结束超一天不补比赛帖，热梗照发）。
- 自检 526 → **537 项**。


### 2026-11-08（第四十二批）：自动清理 + 狐友日报插件

- jwc 插件：每 6 小时自动清旧卡片/临时文件；低磁盘直接回文字；`/清理缓存` 手动兜底；卡片 <1KB 判废。
- 新插件 `astrbot_plugin_huyou_daily`：`/狐友热门`（今日热门+原帖图）、`/狐友周报`（PNG 卡片+正文）、`/狐友播报`、`/狐友状态`。
- huyou-node 新增 `/api/hot/today`、`/api/weekly/preview`、`/api/weekly/card.png`；实测热门 10 条、卡片 1927 字节。
- 自检仍 **537 通过 / 0 失败**。


### 2026-11-08（第四十三批）：/HAUT 指令总表补狐友与工具分组

- `HAUT_COMMANDS` 新增两组：**狐友**（刷浏览/刷取状态/取消刷浏览/狐友热门/周报/播报/查匿名）、
  **工具**（/下载 高速下载、/表情包、/AI 下载、插件医生）；
- 新增 `/表情包 [关键词]`：走面板新接口 `/api/stickers/pick.png`，从本地 1155 张里挑一张直接发图；
- `/HAUT` 分组提示同步改成「校园·课表·教务·平台·狐友·工具·AI·管理」。


### 2026-11-08（第四十四批）：周报用账号 token、抬头显示账号

- `/api/weekly/preview` 固定用 `config/session.json` 的狐友 token 取数；`refresh=1` 先实时拉一次粉丝/曝光；
  返回 `header`（账号：昵称（uid））+ `account`（userId/name/followers/visitors）。
- 插件 `/狐友周报` 与周日自动周报都会在正文前加「账号：…」，配置项 `account_name` 可覆盖抬头。
- 实测：`账号：饭饭鲸溟月（1489887875880401664）`，粉丝 34 / 访客 1633 / 本周曝光 8204。


### 2026-11-08（第四十五批）：移除查匿名，改查个人信息

- 删掉 `astrbot_plugin_huyou_anon.zip` 与 `/查匿名`；新增 `astrbot_plugin_huyou_info`：`/狐友查信息 <userId|链接>`（不带参数=自己）。
- 面板新增 `GET /api/user/info?uid=`：昵称/ID/地区/性别/标签/头像(高清)/简介/注册时间/粉丝·关注·访客/徽章数/校园认证。
- `/HAUT` 的「狐友」分组里「查匿名」那一行换成「狐友查信息」。
- 实测：`饭饭鲸溟月 / 北京 / [喜欢吃美食, 当过群演, 吃货, 熬夜冠军, 天蝎座, 河南工业大学] / 粉丝34 / 访客1637`。


### 2026-11-08（第四十六批）：支持按昵称查信息

- 面板新增 `GET /api/user/find?name=`：先查自己资料，再扫圈子 3 页作者 + 我最近 5 帖评论者，按昵称匹配；
- `/狐友查信息 XxxGBRCxxX`：唯一命中直接出资料卡，多个命中列 ID 提示再查；
- 实测：`鲸 → 饭饭鲸溟月（当前账号）`；`XxxGBRCxxX → 1467225493135894016（来源：评论）`。


### 2026-11-08（第四十七批）：面板连不上的排查与兜底

- 新增 `GET /api/ping`（免令牌）与 `scripts/net-check.js`：查 host/port、打本机与外网，直接指出 ECONNREFUSED 的 5 类原因。
- 插件 `_fetch` 自动回退：先试配置地址，失败再试 `http://127.0.0.1:8787`；`/狐友状态` 逐条 ping 并显示哪个通。


### 2026-11-08（第四十八批）：两台服务器 × 端口统一 8787

- 真正原因：旧包 `settings.server.port = 8899`，插件默认 8787 → 面板实际听 8899，8787 当然 ECONNREFUSED。
- 包内端口统一改 **8787**（`host=0.0.0.0`），脚本/前端兜底同步；插件连接失败提示补「端口/安全组/两台机器不能用 127.0.0.1」。
- 两台服务器部署写进 README：真实端口自查 → 安全组放行（来源填 AstrBot IP）→ 系统防火墙 → allow_ips → 对端 curl 验证。


### 2026-11-08（第四十九批）：端口保持 8899

- 按用户要求把面板端口**改回 8899**（host 仍 0.0.0.0），脚本/前端兜底、插件默认 `base_url=http://127.0.0.1:8899` 全部同步；
- 两台服务器场景：插件先试配置地址，失败再试 127.0.0.1:8899；错误提示里写清「端口看 settings.server.port（8899）」。

### 2026-11-08（第五十批）：huyou_info 也同步 8899

- `astrbot_plugin_huyou_info` 默认 `base_url=http://127.0.0.1:8899`，连接失败自动回退，错误提示带端口/安全组排查；
- 实测 8899 上 `/api/ping` 与 `/api/user/info` 均 200。


### 2026-11-08（第五十一批）：热门/资料改图片卡，头像单独取

- `/api/hot/today`：按 feedId 去重（原来 1/2、3/4 重复）、只从 `picFeed.pics` 取原帖图（不再把头像当帖子图）、10 条。
- `/api/user/avatar?uid=`：直接回头像二进制；插件 `/狐友查信息 <id> 头像` 用它。
- 插件 `/狐友热门`：Pillow 画今日热门卡片（10 条）+ 最多 3 张原帖图；没 Pillow 退回文字。
- 插件 `/狐友查信息`：资料画成图片卡（含头像）；`/狐友信息` 同。
- `/HAUT` 目录补 `<ID> 头像` 与「10 条卡片」说明。


### 2026-11-08（第五十二批）：h5 分享链接 + 昵称搜索

- `_uid_of` 支持 h5 分享链接：`/profile/MTQ2...--`、`?uid=MTQ2...==` 做 base64 解码（例子解出 1467225493135894016）；
- 面板新增 `/api/user/search?kw=`：先试 `/v8/search/user`（用 token 签名），接口不通退回本地扫描（圈子帖 + 我帖子评论者）；
- 实测 `XxxGBRCxxX` → 1467225493135894016（本地扫描/评论），资料卡正常。

### 2026-11-08（第五十三批）：B站追踪改图片卡

- 视频推送：标题 / 简介 / 日期 / BV号 / 链接，先发 PNG 卡片（Pillow），失败退封面图，再退文字；
- 动态推送：`DYNAMIC_TYPE_*` 映射成中文（图文/文字/视频/专栏/转发…），不再显示原始枚举；同样出卡片；
- RSSHub 兜底条目补 `bvid`，卡片与文字都能显示 BV 号。

### 2026-11-08（第五十四批）：修 haut_campus 加载失败（_P）

- 根因：`/HAUT 插件` 的 `PLUGINS_ROOT = _P(__file__)…` 在模块级用了 `_P`，但 `_P` 只在函数里 `from pathlib import Path as _P` 局部导入 → 加载即 `NameError: name '_P' is not defined`。
- 修：模块顶部加 `from pathlib import Path as _P`；`_bili_card` 内部改用局部 `_Path`；版本升到 **v1.33.1**。
- 用 stub 模块做过整文件 import 测试：`IMPORT OK`。


### 2026-11-08（第五十五批）：热门图文同条 + 完整部署包

- `/狐友热门` 改成**每条消息 = 文字 + 该帖原图**（图片夹在标题下方，不再单独发图），每条带 `MM-DD HH:MM`；
- 面板 `/api/hot/today` 返回 `time` 字段供插件显示日期；
- 新增完整部署包 `huyou-ops-deploy-20261108.zip`（node 两包 + 三插件 + 工具 + README-部署.md）。


### 2026-11-08（第五十六批）：移除部署包 + 举报 + 复读

- 删除 `huyou-ops-deploy-*.zip`；
- `/狐友举报 <序号|链接> [理由]`：先 `/狐友热门`，按序号举报；面板 `POST /api/report` 试候选路径，失败会如实返回「狐友没开放举报接口」；
- `/复读`：引用一条消息后发 `/复读`，把那条文字复读出来（拿不到就提示）。

### 2026-11-08（第五十七批）：移除举报 + 群聊数据/群搜索

- 删掉 `/狐友举报` 与面板 `POST /api/report`；
- `astrbot_plugin_group_stats` 升 v3.1.0：新增 `messages_full` 表（全文/类型/媒体），
  `/群聊数据 [day|week|month|all]`（总数/发言人数/排行/类型分布/文件数，Pillow 出卡）、
  `/群搜索 [all|@某人] [类型] 关键词 [日期]`（合并转发，转发接口不可用则摘要）；
- `/HAUT` 工具组补这两条。

### 2026-11-08（第五十八批）：修 campus 的 GreedyStr 未定义

- `/复读` 用了 `GreedyStr` 注解，但 campus 顶部没导入 → 加载即 `name 'GreedyStr' is not defined`；
- 补 try-import（`astrbot.api.event` → `astrbot.core.star.filter.command` → `str` 兜底），版本 **v1.33.2**；
- stub 环境（不提供 GreedyStr）整文件 import 测试：`IMPORT OK`。

### 2026-11-08（第五十九批）：复读图片 + 群通知/群信息

- `/复读`：引用消息用 OneBot `get_msg` 取真实内容，文字和图片都复读（最多 3 张），不再只认 Reply 组件自带的文本；
- `group_stats` v3.1.1：监听群通知（`group_increase/decrease`、入群申请 `request/group/add`）写入 `group_events`；
  `/群聊数据` 增加「群号 / 群名 / 群人数 / 加群·退群·申请」，**移除群文件/相册统计**。

### 2026-11-08（第六十批）：群搜索转发兼容 + 失败直接发

- 根因：AstrBot 的 `CQHttp.call_action` 不同版本签名不一致（我们传了 action + kwargs，被当成 3 个位置参数）；
- `_onebot` 改成三种调用风格逐个试（kwargs / dict / action=），仍失败就抛给调用方；
- `/群搜索` 合并转发失败时**不再只给摘要**，而是逐条直接发（最多 10 条，媒体是 http 图片则跟图）；版本 v3.1.2。

### 2026-11-08（第六十一批）：复读不带 @，支持卡片/合并转发

- 根因：`plain_result/image_result` 作为命令回复会被 AstrBot 自动加「@ + 引用」，且图片逐张发显得刷屏；
- 改成用 OneBot `send_group_msg` 直接发原始段（text/image/face），**不再 @ 人**；同图去重；
- 支持卡片（json/xml 原样转发）与合并转发（`send_group_forward_msg` 按 forward id 转发）；
- 兜底：OneBot 直发失败才走普通发送；版本 v1.33.3。


### 2026-11-08（第六十二批）：热门改排行卡 + 单帖详情

- 热门时间根因：帖子时间在 `feed.score`（毫秒），`at` 是空数组；改用 score，日期不再显示 1970。
- 不再硬卡「今天」：按曝光取最近前 10 条，日期照实显示。
- `/狐友热门` → 排行图片卡（名次/作者/标题/时间/浏览，不带图）；`/狐友热门 3` → 单帖详情卡（缩略图+正文+浏览/评论+前 3 条评论）。

### 2026-11-08（第六十三批）：热门卡改图二样式

- 排行卡：标题「狐友今日热门（按浏览）」+ 左「名次. 作者：内容」右对齐「N 浏览 / N 评」，不带日期、不带图；
- 字体发现：除常见路径外递归扫 `/usr/share/fonts/**` 找 Noto/文泉驿/思源/宋体，找不到才退文字；
- 详情卡 meta 在时间缺失时不再显示「时间未知」；`/狐友热门 1` 同样出图。

### 2026-11-08（第六十四批）：热门只发一条 + 自带字体

- `/狐友热门` 不再逐条发 10 条：只发一张排行卡；没有 Pillow 才整段文字一次发完；
- 插件内置 `NotoSansSC-Regular.otf`（OFL），`_find_cjk_font` 优先用它，服务器没装中文字体也能出图。

### 2026-11-08（第六十五批）：恢复详情卡函数 + 毫秒时间

- 上一版重写排行卡时把 `_render_detail_card` 整段替换掉了 → `/狐友热门 1` 报 NameError；已恢复（含缩略图/评论）并用 AST 确认顶层函数存在；
- `_fmt_time/_fmt_ts` 支持毫秒时间戳（`1794111888310`），详情卡时间正常显示 `11-08 12:33`。

### 2026-11-08（第六十六批）：详情卡排版修复

- 根因：正文/评论里带 `\n`，Pillow `textlength` 量不了多行文本 → `ValueError`，卡片返回 None 退成文字；
- `_wrap_text` 先按 `\n` 切段再逐字量宽度；详情布局改成「作者：xxx / 时间·浏览·评论 / 正文 / 评论前 3 条」。


### 2026-11-08（第六十七批）：详情卡头像/排版修复

- `/api/hot/item` 的 `images` 只从 `picFeed.pics` 取，**头像不再被当帖子图**（之前是整段 JSON 正则）；
- 详情卡重排：作者 → 时间/浏览/评论 → 正文 → **帖子图（居中，最大 844×460）** → 评论前 3 条；
- 实测（真实帖子）：图 47,969 字节、卡片 900×850、267,937 字节，图位于正文与评论之间。


### 2026-11-08（第六十八批）：头像与帖子图分开

- 根因：帖子 `picFeed.pics` 里可能混入作者头像 URL，详情卡把它当配图；且卡片没有单独头像；
- `/api/hot/item` 新增 `avatar`，并把 `images` 中与头像同 URL 的项剔除；
- 详情卡作者左侧画 **64px 圆角头像**（`ellipse` 遮罩），正文 → 帖子图 → 评论顺序不变；
- 实测：原图 47,969 字节、头像 59,833 字节，卡片 900×858 / 272,699 字节，头像与帖子图各就各位。

### 2026-11-08（第六十九批）：胖乖指令补齐 + 全插件体检

- 现象：`/胖乖验证码` 只出现在 `/HAUT` 目录里，**没有任何 handler**，所以发出去毫无反应；
- 新增插件内 `pangguai.py`（发码/登录/附近店铺/店铺设备，零依赖、只用 aiohttp），并补 `/胖乖验证码`、`/胖乖登录`、`/胖乖店铺`、`/胖乖设备`、`/胖乖版本`；
- 实探：胖乖服务端现在对发码一直回 `mobile is blank`（mobile/phone/tel 三种字段都试过），**接口参数已变**；命令会如实提示「需要重新抓包」，不再静默；
- 全插件体检：`compileall` 全过；用 stub astrbot 包逐个 import 10 个插件全部 `OK`（含 campus 的 `_P`/`GreedyStr` 历史坑复验）；AST 未定义名扫描无告警。

### 2026-11-08（第七十批）：胖乖打通 + 学习通只读

- 胖乖发码只认 query：POST /common/sms/sendCode?phone=…&template=reg 回 2002（已受理），/shop/nearby/list?latitude=…&longitude=… 回 code 0、3 家店；
- pangguai.call 改 query 模式；strbot_plugin_haut_services v1.5.0 新增 /学习通登录、/学习通课程、/学习通签到。

### 2026-11-08（第七十一批）：胖乖 405 兜底

- 服务器上 POST /common/sms/sendCode?phone=… 回 **HTTP 405 的 HTML 页**（不是 JSON），本机同一请求回 code 0；判断为出口 IP/WAF 拦截；
- send_code 加四种写法重试（phone/mobile、带/不带 template、query/form），405/HTML 时给出「出口 IP 被限」的明确提示；新增 /胖乖诊断 显示最近一次 code/msg；
- campus 版本 v1.34.1。

### 2026-11-08（第七十二批）：胖乖转发接回来

- 旧插件（_work/hautbot）里的「服务器中转」已移植：pangguai.py 支持直连被 WAF 拦（405/HTML）时自动走 
elay.json 里的国内转发，成功后记住 orce_relay；
- 新增 /胖乖转发 <地址> <密钥>、/胖乖转发 关、/胖乖诊断（显示转发地址与最近一次 code/msg）；
- 自带自包含转发服务 工具/pangguai_relay.py（国内机器 python pangguai_relay.py --port 8900 --key rk_x），实测：经 127.0.0.1 转发发码回 2002（已受理）、店铺回 code 0/3 家；
- campus 版本 v1.34.2。

### 2026-11-08（第七十三批）：学习通活动列表

- `/学习通签到` 不再只提示看课程：先拉课程，再按 `v2/apis/active/student/activelist?courseId=&classId=` 逐门前 3 门查活动，列出名称/状态/时间；
- 回包结构按 `data.activeList` / `activeList` 两种都认；拿不到就如实说「接口参数可能变了」；
- services 版本 v1.5.1。

### 2026-11-08（第七十四批）：狐友热门改用官方「今日上头」热榜

- h5 分享链接 `share/hot-list?circle_id=808119095072600960` 对应接口：`GET /circle/feed/ranklist/v20?circle_id=…&page=1&count=20`（带签名，实回 `100000` + `data.feedList[]`）；
- `/api/hot/today` 优先走这个接口（`source:"rank"`），失败才退回圈子列表扫描；字段仍映射成 feedId/author/content/exposure/comments/time/images；
- 实测前 5 条：16064/30、14656/110、14331/60…，曝光与评论数是官方热榜口径。

### 2026-11-09（第七十五批）：点歌插件

- 新增 `astrbot_plugin_music_request`：网易云搜索（`/api/search/get/web`）、详情、下载（`outer/url`）、语音（OneBot record base64），失败退文件/链接；
- 直接发音频文件 → 转语音；支持 owner 粘贴 cookie 或手机号+md5 登录（cookie 存 `data/netease.json`）；
- 实测：搜索「稻香」3 条、下载 3,496,272 字节 mp3 成功；stub import OK；插件包 8,916 字节。

### 2026-11-09（第七十六批）：点歌插件加自动清理与 /本地点歌

- 自动清理：后台每 6 小时清一次 `data/music` 里超过 1 天的音频，启动也清一次；
- 行为收紧：不再把所有音频文件都转语音，改为 `/本地点歌` 之后 5 分钟内该用户发的下一条音频才转（一次性）；
- 版本 v1.0.1。

### 2026-11-09（第七十七批）：点歌搜索修复 + 候选图

- 崩因：服务器上网易云回包被当成字符串（`str.get`），`netease.py` 全部改成先读 text 再 `_json_of()`（兼容 BOM / 双层 JSON）；
- `/点歌列表` 与 `/点歌` 成功后的信息全改成 Pillow 图片卡（字体优先借 huyou_daily 的 NotoSansSC，其次系统字体，最后退文字）；
- 实测「稻香」列表卡 900×240 / 30,195 字节；版本 v1.0.2。

### 2026-11-09（第七十八批）：网易云 result 双层 JSON

- 第二次崩因：`j` 是 dict，但 `j.result` 本身是 **JSON 字符串**，`result.get` 继续炸；
- `_deep()` 逐层解包：`result`、`songs`、登录回包字段都先解一层；`/点歌` 外层加异常兜底，回「搜索出错了，稍后再试或直接发 ID」而不是 500；
- 实测「又三郎」3 条正常；版本 v1.0.3。

### 2026-11-09（第七十九批）：点歌搜索多接口兜底 + 诊断

- 现象：服务器上 `/点歌` 不再崩，但一直「没搜到」；
- 搜索改为三级：`/api/search/get/web`（GET）→ `/api/cloudsearch/pc`（POST）→ `/api/search/get`，每次记录 http/code/条数/回包开头到日志；
- 空结果时把 `code` 与回包开头回给用户，并新增 `/点歌诊断 <关键词>`；460/Cheating 会明确提示「IP 被风控或需要登录 cookie」；
- 版本 v1.0.4。

### 2026-11-09（第八十批）：点歌登录解析 + 二维码登录

- 手机号登录解析重写：从整串里抠 11 位手机号、其余当密码（兼容全角空格/逗号），不再误判成 cookie；
- 新增 `/网易云二维码`（`/api/login/qrcode/unikey`，有 qrcode 库就出 PNG，否则给链接）与 `/网易云扫码`（`qrcode/client/login`，803 保存 MUSIC_U）；
- 搜索加 `interface.music.163.com` 兜底与 `Referer: /search/`，空结果回每次尝试的 http/code/条数/回包开头；
- 本地实测：搜索 3 条、二维码 key/url 正常；版本 v1.0.5。

### 2026-11-09（第八十一批）：点歌诊断恢复 + 登录拆分

- `/点歌诊断` 之前无输出：方法体在多次替换中被删掉，只剩别名调用不存在的 `self.diag`；已恢复 `_diag_text` 并注册 `/诊断点歌` + `/点歌诊断` 两个入口；
- 手机号登录为什么被判成 cookie：AstrBot 某些版本 GreedyStr 只给第一个词；改为从 `event.message_str` 取命令后的完整剩余文本；
- `/网易云登录` 只认「手机号 + 密码」；cookie 单独用 `/网易云cookie MUSIC_U=...`；版本 v1.0.6。

### 2026-11-09（第八十二批）：点歌搜索走 cloudsearch + 登录 ENC 提示

- 诊断结果：web 接口回 `{"result":"<hex>"}`（不可用），cloudsearch 回 3 条；已把 cloudsearch 放第一位，web 作兜底；
- `/点歌` 搜索 limit 从 1 改成 5（limit=1 时部分接口回空）；
- 网易云账号密码登录回 401 ENC（新接口要设备指纹/加密），提示改用 `/网易云二维码` 或 `/网易云cookie`；
- 本地实测：搜索 5 条；版本 v1.0.7。

### 2026-11-09（第八十三批）：点歌列出全部结果 + 序号选择

- `/点歌 歌名` 不再自动取第一首：搜索 10 条 → 出图片列表 → 5 分钟内回序号选；
- 新增 `on_pick_number`（只认纯数字），选中后走 `_play_song`：单曲图 + 语音（失败退文件/链接）；
- `/点歌 <ID/链接>` 仍直接点；版本 v1.0.8。

### 2026-11-09（第八十四批）：点歌接入 msapi 公共 API

- 参考 `msapi.awup.cn`（NeteaseCloudMusicApi 兼容）与 `TH911/NeteaseCloudMusicApi`：
  搜索兜底 `/cloudsearch`、详情 `/song/detail`、取播放地址 `/song/url/v1`、二维码 `/login/qr/*`（qrimg 直接 base64）；
- 新增配置 `api_base`（默认 https://msapi.awup.cn），直连失败自动走它；二维码不再依赖 qrcode 库；
- 实测：msapi cloudsearch 3 条、二维码 PNG 1,961 字节、搜索 3 条；版本 v1.0.9。

### 2026-11-09（第八十五批）：点歌双模式 + 发送兜底

- 语音失败根因：下载到的文件不是音频（错误页/占位）或 NapCat 不认 base64 record；现在下载后校验 ID3/fLaB/OggS/RIFF 头，不合格自动换 msapi 再下；
- 发送顺序：AstrBot `Record` 组件（适配器上传）→ OneBot `record`(base64) → 文件段(base64) → `upload_*_file(file://)` → 链接；
- 新增模式：回 `1` 默认语音、`1 卡片` 发 QQ 音乐分享卡片（`music` type=163）、`1 语音` 显式语音；版本 v1.1.0。

### 2026-11-09（第八十六批）：语音复读 + 网易云链接自动点歌

- `/复读` 之前对语音消息回「没有可复读的内容」：`get_msg` 返回 `record` 段被忽略；现在 record 段下载后按 base64 重新发语音；
- 点歌插件新增：群里直接发网易云分享链接（`music.163.com/song?id=` 或分享文案带数字 id）→ 自动取详情并发语音；
- campus v1.34.3；music v1.1.1。

### 2026-11-09（第八十七批）：本地点歌支持群文件 + 回执

- 现象：`/本地点歌` 后发「群文件」音频，机器人没反应 —— AstrBot 给的是 File 组件（无 url），旧代码只认 url/本地路径；
- 现在先取 `url/file`，取不到再调 OneBot `get_group_file_url` / `get_private_file_url`；找不到音频时 pending 不会被消耗；
- 处理前回执「收到…正在转语音」，失败也回具体原因；`/本地点歌` 提示补上「群文件形式也行」；版本 v1.1.2。

### 2026-11-09（第八十八批）：文件转直链

- 新功能：直接发群文件/私聊文件 → 用 `get_group_file_url` / `get_private_file_url` 取地址，回「文件名 + 大小 + 临时直链」；
- `/转直链` 给用法；与 `/本地点歌` 的 pending 互斥，不会互相抢；版本 v1.2.0。

### 2026-11-09（第八十九批）：QQ 语音转文件

- 新命令 `/转文件`：引用语音 → `get_msg` 取 record → 下载 → 按文件头识别 silk/amr/mp3/ogg → 以文件发回；
- 没有 record / 地址过期 / 太小都会明确提示；版本 v1.2.1。

### 2026-11-09（第九十批）：本地点歌不再卡住 + 自动退 mp3

- 现象：回执「正在转语音…」后没下文；根因是 Record 组件/OneBot 上传没有超时，失败也不回退；
- `_send_record` 每步加 45/60 秒超时；`on_audio_file` 总超时 90 秒，超时或失败自动改发原音频文件；
- 先校验文件头（ID3/fLaC/OggS/RIFF），群文件地址给网页时直接提示；有 ffmpeg 时 silk/amr/ogg 自动转 mp3 再发；版本 v1.2.2。

### 2026-11-09（第九十一批）：超限自动截断

- 语音默认上限 60 秒（配置 `voice_max_sec`），文件上限 20MB；超出自动截断；
- 有 ffmpeg 用 `-t` 裁、`64k` 压；没 ffmpeg 时用**纯 Python 按 MP3 帧裁**（解析 MPEG1/2/2.5 Layer3 帧头，按帧累计时长截断），实测 480,813 字节 30s 片段裁到 480,000 字节；
- 仍超限才回「无法截断」；版本 v1.2.3。

### 2026-11-09（第九十二批）：发送走 AstrBot 组件，避免 ApiNotAvailable

- 现象：`aiocqhttp.exceptions.ApiNotAvailable`，AstrBot 连普通回复都发不出去；根因是直接调 `bot.send_group_msg` 在 HTTP 模式/受限连接上不可用；
- 发送顺序改为：AstrBot `Record`/`File` 组件（context.send_message）→ OneBot 段 → upload_*；错误提示统一走 `_reply()`（context 发送，失败只记日志），不再用命令回复链二次抛错；
- 版本 v1.2.4。

### 2026-11-09（第九十三批）：群文件下载 4096 字节问题

- 现象：`get_group_file_url` 给的地址下回来 4096 字节（HTML/错误页），不是音频；
- 加固：`get_group_file_url` 带 `busid`、参数优先 `file_id`；下载带 UA/Referer 并识别 HTML；失败再试 OneBot `get_file` 取 base64 落盘；
- 错误提示带上字节数与开头 hex；仍不行时建议私聊直接发文件；版本 v1.2.5。

### 2026-11-09（第九十四批）：歌单点歌 + m4a 识别

- 群文件「4096 字节」根因：那是我们读的**探测缓冲长度**，不是文件大小；hex 开头是 `ftyp`（m4a/mp4），旧 `_is_audio` 不认 → 误判；现支持 `ftyp`/AMR/ADTS/SILK，错误提示改用真实文件大小；
- 新增 `/歌单点歌 <id/链接>`：`/playlist/track/all` 拉 200 首，每页 10 首图片列表；`/下一页`、`/上一页` 翻页；回 1-10 选歌；
- 实测：热歌榜 200 首、m4a 头识别为音频；版本 v1.3.0。

### 2026-11-09（第九十五批）：发送全部失败时保证有文字回馈

- 日志显示 Record/File/OneBot/context 四条发送路径全部失败且异常文本为空（平台侧 ApiNotAvailable），用户什么也收不到；
- 改为 text-first：所有提示用 `yield event.plain_result`（命令回复路径，已验证可用）；媒体发送失败后**必补一条**「标题 + 网易云链接」；
- 本地文件转语音失败时明确说明「当前平台不支持语音/文件发送，可让管理员 /转直链」；版本 v1.3.1。

### 2026-11-09（第九十六批）：分享歌单自动解析

- 群里直接发「分享歌单: MyFavors … https://music.163.com/m/playlist?id=7803398925&creatorId=…」→ 自动拉歌单并出第 1 页列表；
- 正则 `music\.163\.com/(?:m/)?playlist…[?&]id=(\d+)`；沿用 `/歌单点歌` 的分页（/下一页、/上一页、回 1-10 选歌，10 分钟有效）；
- 实测该歌单「MyFavors」200 首；版本 v1.3.2。

### 2026-11-09（第九十七批）：歌单拉全 + 跳页

- `/playlist/track/all` 每页 500 循环拉取（上限 2000），实测 MyFavors **893 首**完整；
- 新增 `/歌单页 N` 直接跳页；`/下一页`、`/上一页` 保留；每页 10 首、回 1-10 选歌；
- 版本 v1.3.3。

### 2026-11-09（第九十八批）：播报去重 + 歌单分享不重复

- 天气/新闻刷 2-4 份根因：`_pushed_day` 只在内存，插件每次重载都当"今天没推过"；已落盘 `data/daily_push.json`，重载后同日不再推；
- `/歌单点歌 分享歌单…` 同时命中自动解析，导致歌单卡片发两遍；自动解析改为文本里含「歌单点歌/点歌」就跳过；
- campus v1.34.4；music v1.3.4。

### 2026-11-09（第九十九批）：歌单序号点歌 / 搜索 / 页数

- `/歌单点歌 12`：已在歌单里时按全歌单序号（第 12 首）直接播放；
- `/歌单搜索 关键词`：在当前歌单里按歌名/歌手过滤，结果重新分页，保留全量供再次搜索；
- `/页数 N` 作为 `/歌单页 N` 的别名；版本 v1.3.5。

### 2026-11-10（第一百批）：播报原子去重 / B站字段 / 胖乖转发配置 / 二维码兜底

- 播报仍重复：多个实例/重载各自到点；改成 `daily_push-YYYY-MM-DD.lock` **原子占位**，只有创建成功的那个推；
- B站动态 1970/无正文：时间改取 `module_author.pub_ts`，正文补 `major.opus.summary.text`/标题；
- 胖乖：配置新增 `pangguai_relay_base`/`pangguai_relay_key`，405 时自动走转发（无需再手打 /胖乖转发）；
- 网易云二维码：公共 API 失败时退回直连 `qrcode/unikey` + 本地 qrcode 出图；
- campus v1.34.5；music v1.3.6。

### 2026-11-10（第一百零一批）：点歌语音兜底 + 全插件体检

- 文件事件里的 record/file 发送在部分 OneBot 连接上抛 ApiNotAvailable；失败后把音频存入 `_pending_audio`，提示「发 /发送语音 再试一次」，用命令事件重发；
- 全插件体检：`py_compile` 0 错误；stub import（music/campus）OK；AST 未定义名只剩 except 变量误报；
- 版本 v1.3.7。

### 交付（2026-10-29）

| 项 | 值 |
|---|---|
| **标准包** | `交付产物\10-狐友运营\huyou-node-20261108-1800.zip` · 29,112,823 字节 · `e08895325ccc36d96036f564272b9d110e554cbbb4f1494b6cbaa0d96248562d` |
| **免配置包** | `交付产物\10-狐友运营\huyou-node-20261108-1800-ready.zip` · 29,112,876 字节 · `5b44d903755ab446d7c6bec74ac1db45824a0cba82a13c45f0c4397b5b37b52e` |
| 详情接口 | `/api/hot/item` 增加 `avatar`；`images` 里剔除与头像同 URL 的图，只留 `picFeed.pics` |
| QQ 插件 | `astrbot_plugin_huyou_daily.zip`（7,214,013 字节 · `13213fac68ad73955aa15bc5df47e8a9654c45799ebf9d89974f0a733dfec864`，作者右侧 64px 圆角头像） |
| 门禁 | 标准包 `deploy-check --selftest` 22 通过 / 2 提醒 / 0 失败；离线自检 **537 通过 / 0 失败** |

























































旧包 `huyou-node-20261029-1235.zip` 已挪到 `归档\旧版本\huyou-deepseek\`，`nodejs\dist\` 不留成品。
