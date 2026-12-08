# 狐友账号 token 锁定说明（2026-10-25）

> 目的：不再抓登录协议、不再依赖模拟器，把这一个账号的会话凭据固定下来，后续所有协议调用都用它。

## 一、锁定的内容

| 项 | 值 |
|---|---|
| 昵称 | 饭饭鲸溟月 |
| userId | 1489887875880401664 |
| passportId | 2114039819972816896（`…@sohu.com`） |
| gid | x011050210101d57625e15c500003ef88f60e7f33334 |
| token | JWT（`eyJleHAiOjE4MDA2OTgwNzEwNDgs…`），全文见 `session.json` |
| token 内 `tk` | QsJucQ8ktsaYHeABg9Y1f2okJE8jGjVo |
| **签发** | 2026-10-25 17:54:31 |
| **到期** | **2027-01-23 17:54:31**（约 90 天） |
| SHA-256 | `ae72fb0d35ace5174a5d0cdbf934044f…`（前 32 位，全文见 lock 文件） |

落盘位置：

- `_work\huyou_live\session.json` —— 运行时读取（`huyou_client.load_session()`）
- `_work\huyou_live\session.lock.json` —— 锁定快照：账号、token、有效期、签名参数、来源、锁定时间

> ⚠️ `session.lock.json` 是**真实凭据**，不要放进交付 zip、不要提交到任何仓库。

## 二、锁定后已验证可用的能力

| 能力 | 接口 | 实测 |
| --- | --- | --- |
| 我的资料 | `/330000/v8/userapi/user/show` | `100000` |
| 帖子详情 | `/v7/feeds/show` | `100000` |
| 圈子最新流 | `/v8/circle/feed/list`（`list_type=2`） | `100000` |
| 评论列表 | `/v8/comment/list` | `100000` |
| 资料扩展字段 | `/330000/v7/userapi/ex/show` | `100000` |

调用姿势（必须同时具备三件）：

```
头：S-VS=6.23.1  P-APPID=110510  S-CID=<gid>  gid=<gid>
    S-PID=<userId>  S-PPID=<passportId>  token=<JWT>
签名：salt=1m0960g2530s03t3，签名串 = 排序后 "k=v" 直接拼接，
      且必须并入 S-PID / S-PPID / S-CID
```

## 三、仍然不通的部分（已确认，不再尝试）

| 项 | 结果 |
| --- | --- |
| 发帖 `/v7/feeds/text` | 签名过 → 缺 `user_id` → 补上后 `40110 登录失败` |
| 评论 `/v8/comment/text` | 同上，`40110` |
| 关注 `/v6/user_relations/create` | 同上，`40110` |

原因：这些接口的 `token` 参数要的是**内容服务（cs-ol）自签的会话**，passport JWT 不在其信任范围内。
抓包求证又被「App 不走 Java 网络栈 + 不走系统代理」挡住（详见前几轮记录），已按你的要求停止。

## 四、到期与失效处理

- 到期日 2027-01-23；到期后任何一个读接口会返回 `320001 当前登录状态已失效`。
- 处理方式（二选一）：
  1. 手机 App 重新登录一次 → 从 `/data/data/com.sohu.sohuhy/files/mmkv/startUpSP` 取新 JWT → 覆盖 `session.json` 的 `token`；
  2. 重新走协议登录（需要 `js code`，目前未破）。

## 五、环境现状

- 模拟器已停机（`is_android_started: false`），需要发帖时再拉起；
- frida-server 已停、系统 CA 覆盖随重启失效、`http_proxy` 已清空——环境不再有抓包痕迹；
- 本机保留的脚本：`huyou_client.py`（读）、`huyou_write.py`（写，待 token）、`reply_queue.py`（待回复队列）、`login_api.py`（护照登录，发码受限）、`make_stickers.py` + `stickers_collected/`（283 张表情包）。
