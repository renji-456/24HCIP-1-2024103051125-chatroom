# 数据架构说明（项目一：Redis 聊天室）

## 架构类型
分层单体 + 旁路缓存（Cache-Aside）+ 热冷分层存储（Hot-Cold Tiering）。
- Redis = 实时状态层（内存级，可重建的加速层）
- MySQL = 持久事实层（磁盘级，不可替代）

## 一、分层与职责

| 层 | 职责 | 禁止事项 |
|---|---|---|
| 视图层（app.py 的路由） | 渲染、Cookie 读写、表单校验 | 不直接连接 Redis/MySQL |
| 实时服务层（services 前半） | 昵称占位、令牌、热窗口、刷屏、在线、心跳 | 不落库、不做历史分页 |
| 持久服务层（services 后半） | 账号落库、消息归档、审计、历史分页 | 不参与毫秒级限流 |
| 归档机制（Archiver 线程） | 把 pending 队列批量幂等写入 MySQL | 不改热窗口内容 |

## 二、六条数据流向

1. **登录**：SADD 昵称原子占位 → MySQL 写账号+审计 → 签发带 EX 的令牌 → Cookie 存 token。
2. **发送消息**：SET NX EX 刷屏判定 → LPUSH 热窗口 + LTRIM 控 200 + 放入归档队列 → 立即返回成功。
3. **读热消息**：LRANGE chat:hot 0 19 取最近 20 条，无需回源。
4. **读历史消息**：走 MySQL，按主键游标 `WHERE id < ?` 分页，不查缓存。
5. **在线与登出**：mark_active 写在线集合与活跃时间；登出清理令牌/在线/活跃，写登出审计；sweep 线程清理 10 分钟无活动者。
6. **故障分支**：停 MySQL → 发送仍可进 Redis，页面提示降级；清空 Redis → 跑 rebuild_redis.py 重建昵称集合与最近 200 条，对账差异为 0。

## 三、MySQL 表（三张）

| 表 | 关键字段 | 约束 |
|---|---|---|
| account | 昵称、创建时间、最近登录、状态 | 昵称唯一 |
| message | 幂等键、昵称、内容、发送时间 | 幂等键唯一、时间索引、昵称+序号复合索引 |
| audit_log | 昵称、动作、IP、时间 | 昵称+时间复合索引 |

## 四、Redis key（六类 + 归档队列）

| key | 类型 | 用途 | 过期 | 可重建 |
|---|---|---|---|---|
| chat:nicks | Set | 昵称原子占位 | 不过期 | 能，从 account |
| chat:token:{token} | String | 登录态 | 1800s | 不能，需重登 |
| chat:hot | List | 最近 200 条 | LTRIM 控长 | 能，从 message |
| chat:online | Set | 在线成员 | 定时清理 | 不能 |
| chat:active | Hash | 昵称→活跃时间 | 定时清理 | 不能 |
| chat:spam:{nick}:{hash} | String | 重复内容判定 | 120s | 不需要 |
| chat:pending | List | 归档队列 | 消费后移除 | 能，从 message 重建 |

## 五、一致性与恢复

| 场景 | 处理 | 验收判据 |
|---|---|---|
| Redis 被清空 | rebuild_redis.py 重建 nicks + hot 200 条 | 对账差异为 0 |
| 归档中断 | pending 队列留存，Archiver 重启后继续消费 | 总条数与发送数一致 |
| MySQL 不可用 | 发送仍进 Redis，页面降级提示 | 现场演示降级提示 |
| 发送后进程被杀 | 报告说明丢失窗口（pending 未归档的部分） | 报告给出丢失条数与时间窗 |

## 六、为什么不能只用 Redis
1. **唯一性约束**：Set 占位是内存态，Redis 重启即失效；昵称最终唯一性由 MySQL 唯一索引裁决。
2. **历史翻查**：内存只能留最近 200 条，更早消息必须落盘才能翻查。
3. **内存成本**：消息无限增长会撑爆内存，热冷分层把冷数据放到 MySQL 控制内存成本。

## 七、完整数据流架构图（Mermaid）

依据当前 app.py / services.py / config.py 实际代码绘制。实线为请求与数据写入链路，虚线为恢复/重建链路。

```mermaid
flowchart LR
    subgraph CLIENT["浏览器（static/js/chat.js）"]
        direction TB
        B1["登录页<br/>POST /login（表单 nickname）"]
        B2["发送消息<br/>POST /api/messages（JSON + Cookie token）"]
        B3["轮询热消息，每 3 秒<br/>GET /api/messages"]
        B4["向前翻历史页<br/>GET /api/history?before=游标id"]
        B5["心跳 30 秒 / 登出<br/>POST /api/keep_alive · GET /logout"]
    end

    subgraph FLASK["Flask 进程：app.py 视图层 + services 服务层"]
        direction TB
        F1["/login 登录<br/>占位 → 落库 → 签发 token"]
        F2["/api/messages POST 发送<br/>刷屏判定 → 写热窗口 → 入归档队列"]
        F3["/api/messages GET 轮询<br/>读热消息 + 在线名单"]
        F4["/api/history 历史分页<br/>只查 MySQL，不查缓存"]
        F5["/room · keep_alive · logout<br/>活跃心跳 · token 续期 · 下线"]
        FA["Archiver 归档线程，每 1 秒<br/>批量幂等落库，成功才移除"]
        FS["Sweeper 清理线程，每 10 秒<br/>10 分钟无活动判离线"]
    end

    subgraph REDIS["Redis 实时状态层（可重建加速层）"]
        direction TB
        R1["chat:nicks · Set<br/>昵称原子占位 SADD"]
        R2["chat:token:* · String，EX 1800<br/>登录态 · 滑动续期 GET/EXPIRE"]
        R3["chat:spam:昵称:内容哈希 · String，EX 120<br/>刷屏判定 SET NX EX"]
        R4["chat:hot · List，上限 200<br/>热窗口 LPUSH+LTRIM / LRANGE"]
        R5["chat:pending · List<br/>归档队列 RPUSH / LRANGE / LREM"]
        R6["chat:online · Set + chat:active · Hash<br/>在线名单与活跃时间"]
    end

    subgraph MYSQL["MySQL 持久事实层（不可替代）"]
        direction TB
        M1[("account<br/>昵称唯一，ON DUPLICATE KEY UPDATE 幂等")]
        M2[("message<br/>幂等键唯一，历史消息")]
        M3[("audit_log<br/>login / logout 审计")]
    end

    %% 请求进入
    B1 --> F1
    B2 --> F2
    B3 --> F3
    B4 --> F4
    B5 --> F5

    %% 登录链路
    F1 -->|"SADD 原子占位，并发仅 1 个成功"| R1
    F1 -->|"账号落库 + 登录审计"| M1
    F1 -->|"SET token EX 1800，写回 Cookie"| R2

    %% 发送链路：同步阶段只写 Redis
    F2 -->|"先 GET token 校验登录"| R2
    F2 -->|"SET NX EX 120，判定并占位"| R3
    F2 -->|"pipeline：LPUSH + LTRIM 控 200 条"| R4
    F2 -->|"pipeline：RPUSH 待归档"| R5
    F2 -->|"HSET 活跃 + EXPIRE 续期"| R6

    %% 读链路
    F3 -->|"LRANGE 0..19 最近 20 条"| R4
    F3 -->|"SMEMBERS 在线名单"| R6
    F4 -->|"WHERE id 小于 before，游标分页"| M2

    %% 心跳与登出
    F5 -->|"校验 / 续期 token"| R2
    F5 -->|"mark_active 上线 / mark_offline 下线"| R6
    F5 -->|"登出写审计"| M3

    %% 归档线程（异步写后落库）
    FA -->|"LRANGE pending 0..99 取批"| R5
    FA -->|"INSERT IGNORE 幂等键去重"| M2
    FA -->|"归档成功后 LREM 移除"| R5

    %% 清理线程
    FS -->|"HGETALL 活跃表，超 600 秒清理"| R6

    %% 恢复链路（虚线）
    M2 -.->|"scripts/rebuild_redis.py 重建 nicks 与热 200 条"| R1
    M2 -.->|"rebuild 回放最近 200 条"| R4
```
