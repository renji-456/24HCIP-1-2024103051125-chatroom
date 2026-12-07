# 聊天室网站（项目一：Redis + MySQL）

50 人以内的内部聊天室：昵称登录、实时消息、在线用户、刷屏限流、历史翻页。
实时状态放在 Redis，持久事实放在 MySQL，Redis 数据可从 MySQL 重建。

## 架构类型
分层单体 + 旁路缓存（Cache-Aside）+ 热冷分层存储（Hot-Cold Tiering）。
详见 [docs/data_arch.md](docs/data_arch.md)。

## 数据架构
- **MySQL（冷区/持久层）**：account 账号表、message 消息表、audit_log 审计表。
- **Redis（热区/实时层）**：昵称占位、会话令牌、最近 200 条热消息、在线集合、活跃时间、刷屏标记、归档队列。
- 两库用昵称逻辑关联，无外键、无跨库 JOIN；消息表冗余存昵称。

## 运行步骤

1. 安装依赖（Windows / CMD）：
   ```bat
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```
2. 配置 `.env`：复制 `.env.example` 为 `.env`，填入 MySQL 密码和 SECRET_KEY。
3. 初始化数据库：`mysql -u root -p < sql/init.sql`
4. 启动 Redis（本机 6379 端口）。
5. 启动服务：`python app.py`，浏览器访问 `http://127.0.0.1:5000`。

## Trae 使用说明
- 全程在 Trae 内置终端执行建环境、装依赖、启动服务、运行测试脚本。
- 用源代码管理面板完成暂存、提交、推送；提交信息带 feat/fix/docs/refactor 前缀。
- 调试报错交给 AI 分析的过程需截图留痕，存到 screenshots/ 并写进报告。

## 验收对照表

| 编号 | 需求 | 实现位置 |
|---|---|---|
| F1 | 昵称登录，1-32 位，重复拒绝 | services.try_occupy_nickname + MySQL 唯一约束 |
| F2 | 30 分钟无操作需重登 | SET token EX 1800 + 滑动续期 |
| F3 | 首屏显示最近 20 条 | services.read_hot_messages |
| F4 | 500 字上限 + 120 秒重复内容拒绝 | services.check_spam（SET NX EX） |
| F5 | 在线人数 + 10 分钟超时 | K_ONLINE + K_ACTIVE + sweep 线程 |
| F6 | 历史每页 20 条向前翻 | api_history（MySQL 游标分页） |
| F7 | 热窗口 ≤200，更早走 MySQL | LTRIM + MySQL 分页 |
| N1 | 并发昵称唯一、限流准确 | tests/test_concurrency.py |
| N2 | 发送 P95 ≤100ms | 只写 Redis，毫秒级 |
| N3 | 落地时延 ≤3s | Archiver 每秒批量归档 |
| N4 | 清空 Redis 可重建 | scripts/rebuild_redis.py |
| D1 | GitHub 仓库 + 6 次提交 | 本仓库 |
| D2 | 建库脚本 | sql/init.sql |
| D3 | 架构说明 | docs/data_arch.md |
| D4 | Trae 过程证据截图 | 单独整理，见报告 |

## 目录结构
```
chatroom/
├── README.md
├── app.py            视图层：Flask 路由
├── config.py         配置与连接工厂、key 命名
├── services.py       服务层：实时(Redis) + 持久(MySQL) + 归档
├── requirements.txt
├── .env.example
├── .gitignore
├── sql/init.sql
├── docs/data_arch.md
├── scripts/rebuild_redis.py
├── tests/test_concurrency.py
├── templates/        登录页、聊天室页
└── static/           CSS、JS
```
