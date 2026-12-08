# 狐友运营包 · 服务器部署说明（README-DEPLOY）

> 这个 zip 只做一件事：在**服务器**上无人值守地跑运营 —— 按计划发帖、回评论、回关新粉、
> 去别人的帖子底下评论。**本机不再跑调度**，面板只用来远程看和手动补一刀。

## 一、包里有什么

```
core/                 运营全部 Python 模块（huyou_client / daily_ops / scheduler / planner /
                      engagement / stats / followup / weekly_report / report_image …）
core/settings.json    节奏与开关（发帖 6–8 条/天、每小时评论 2 条、每小时关注 6 次）
core/posts_bank.json  按场景的稿库（起床/早饭/上午/中午/下午/傍晚/睡觉 + 夜宵）
core/user_seed.json   空状态模板（首次部署时 copy 成 state.json）
core/session.example.json  登录态模板（真 token 默认不在包里）
webui.py              本地面板（只监听 127.0.0.1:8899）
deploy/               systemd 两个服务 + install.sh
docs/                 接口地图、写接口打通记录、运营手册、交接文档
requirements.txt      只有 Pillow（周报卡片用；不装也能跑运营）
```

## 二、三步上线

```bash
# 1) 传包（在你自己电脑上执行）
scp dist/huyou-ops-<时间>.zip root@你的服务器:/root/

# 2) 解压 + 安装（服务器上）
cd /root && mkdir -p huyou-src && unzip -o huyou-ops-<时间>.zip -d huyou-src
sudo bash huyou-src/deploy/install.sh /opt/huyou

# 3) 传登录态（**必须有**，否则写接口 40110）
#    在本机执行（token 会过期，过期就用 core/refresh_token.py 重新同步）
scp core/session.json root@你的服务器:/opt/huyou/core/session.json
ssh root@你的服务器 'cd /opt/huyou && .venv/bin/python core/scheduler.py --check'
```

`install.sh` 会建 venv、装 Pillow、把两个 systemd 服务装好并**启动面板**；
`session.json` 到位后才启动运营服务（`huyou-ops`）。

## 三、日常操作

```bash
systemctl status huyou-ops --no-pager      # 调度在不在跑
systemctl restart huyou-ops                # 改完配置重载
tail -f /opt/huyou/logs/ops.log            # 每 tick 一行 JSON（哪个任务跑了、结果）
cd /opt/huyou && .venv/bin/python core/scheduler.py --check    # 今天的计划 + 各任务下次时间
cd /opt/huyou && .venv/bin/python core/scheduler.py --plan     # 重算今天的发帖计划
cd /opt/huyou && .venv/bin/python core/scheduler.py --once --dry   # 演练一轮（不发）
cd /opt/huyou && .venv/bin/python core/selftest.py             # 离线自检（99 项）
```

面板只在服务器本机监听，用 SSH 隧道看：

```bash
ssh -L 8899:127.0.0.1:8899 root@你的服务器
# 浏览器打开 http://127.0.0.1:8899
```

## 四、它会自己做什么（节奏）

| 任务 | 周期 | 说明 |
|---|---|---|
| 生成计划 | 30 分钟 | 每天 0 点后生成当天 6–8 条的**具体时刻**；同日重启不重算 |
| 按时发帖 | 45 秒检查 | 时间窗到了就发；宽限 35 分钟，错过不补发一串 |
| 回复评论 | 8 分钟 | 只回自己帖子下的顶层评论，每条最多回一次；楼中楼追问入队 |
| 去别人帖下评论 | 15 分钟 | 圈子最新流里挑真帖（跳过广告/匿名/自己的），每小时最多 2 条，同帖 7 天一次 |
| 回关新粉 | 20 分钟 | 读 `/v6/user_relations/follow/increment`，已互关/关注过的跳过，每小时最多 6 次 |
| 追问入队 | 25 分钟 | `replyCount` 增量 → `followup_queue.json`（协议读不到楼中楼，界面回填） |
| 刷新我的帖子 | 2 小时 | 从圈子流按 userId 认回自己的 feedId |
| 记快照 | 60 分钟 | 每天一次，给周报与折线图做增量 |

发帖时刻（每天重新随机，写死在 `core/plan_today.json`）：

- 起床 **6:00–8:00**：6 点档文案说「起太早了」，7:50 以后说「睡过头了」；
- 早饭 = 起床后 40–70 分钟；上午 09:30–11:00；中午 11:40–12:40；下午 14:30–16:00；傍晚 17:30–19:00；
- 睡觉 **22:00–次日 01:00**：22 点档说「早睡」，0 点以后说「熬夜了」；
- 6 条 = 随机省掉「下午/傍晚」之一；8 条 = 多一条夜宵/摸鱼。

限速与熔断：读 8 秒、写 20 秒、关注/评论 45 秒；连续 3 次失败自动暂停 + 指数退避
（16 → 32 → 60 … 上限 30 分钟），成功一次自愈。暂停后 `systemctl restart` 不会解，
要手动：`.venv/bin/python core/daily_ops.py --resume`。

## 五、常见错误对照

| 现象 | 原因 | 处理 |
|---|---|---|
| `40110 登录失败` | `session.json` 缺 / 过期 | 本机跑 `core/refresh_token.py`，重传 session.json |
| `400001 sig check fail` | 参数没并进签名集合 | 别手改 `huyou_client.sign_params`，用现成封装 |
| `300009 / 411000 / 200001` | 限流（按 IP+设备） | 别调小 `min_gap_seconds`；等一小时 |
| `200003 desc:"某字段"` | 缺参数 | 那个字段名就是答案，照抄补上 |
| 面板打不开 | 只监听 127.0.0.1 | 用 SSH 隧道；不要把 8899 暴露公网 |
| 帖子没发 | 计划时间过了 35 分钟 | 属于「错过不补」；`--plan` 重算或面板「跑一轮」 |

## 六、更新

```bash
scp dist/huyou-ops-<新时间>.zip root@服务器:/root/
cd /root && unzip -o huyou-ops-<新时间>.zip -d huyou-new
# 只覆盖代码，保留运行数据与登录态
rsync -a --exclude 'state.json' --exclude 'session.json' --exclude 'snapshots.json' \
      --exclude 'own_feeds.json' --exclude 'plan_today.json' --exclude 'followup_queue.json' \
      huyou-new/ /opt/huyou/
systemctl restart huyou-ops huyou-webui
```
