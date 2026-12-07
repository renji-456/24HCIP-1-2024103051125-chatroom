"""配置与连接工厂：集中读 .env，创建 Redis / MySQL 连接。"""
import os
from dotenv import load_dotenv
import redis
import pymysql

load_dotenv()

# ---- Redis key 统一前缀与命名（登记在 docs/data_arch.md）----
PREFIX = "chat:"
K_NICKS = PREFIX + "nicks"          # Set  昵称原子占位，可重建
K_HOT = PREFIX + "hot"              # List 最近 200 条热消息，可重建
K_ONLINE = PREFIX + "online"        # Set  在线成员，易失
K_ACTIVE = PREFIX + "active"        # Hash 昵称->最近活跃时间，易失
K_PENDING = PREFIX + "pending"      # List 归档队列（待写 MySQL）

def k_token(token):                  # String 会话令牌，带 EX
    return PREFIX + "token:" + token

def k_spam(nick, content_hash):      # String 刷屏标记，EX 120
    return PREFIX + "spam:" + nick + ":" + content_hash

# ---- 常量 ----
HOT_MAX = 200            # 热窗口上限
SESSION_TTL = 1800       # 会话 30 分钟 = 1800 秒
SPAM_TTL = 120           # 刷屏窗口 120 秒
ONLINE_TIMEOUT = 600     # 在线超时 10 分钟 = 600 秒
PAGE_SIZE = 20           # 历史分页每页 20 条


def get_redis():
    """新建 Redis 客户端。用连接池由 redis-py 内部管理。"""
    return redis.Redis(
        host=os.getenv("REDIS_HOST", "127.0.0.1"),
        port=int(os.getenv("REDIS_PORT", "6379")),
        db=int(os.getenv("REDIS_DB", "0")),
        decode_responses=True,
    )


def get_mysql():
    """新建 MySQL 连接。调用方负责 close()。"""
    return pymysql.connect(
        host=os.getenv("MYSQL_HOST", "127.0.0.1"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        user=os.getenv("MYSQL_USER", "root"),
        password=os.getenv("MYSQL_PASSWORD", ""),
        database=os.getenv("MYSQL_DB", "chatroom"),
        charset="utf8mb4",
        autocommit=True,
        cursorclass=pymysql.cursors.DictCursor,
    )
