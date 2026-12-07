"""服务层：实时状态走 Redis，持久事实走 MySQL。
视图层（app.py）只调用本模块的函数，不直接碰任何存储客户端。
"""
import json
import time
import uuid
import hashlib
import threading
import config as C


# ---------- 实时服务层（Redis，不落库）----------

def try_occupy_nickname(r, nickname):
    """昵称原子占位：SADD 单条命令完成判断+写入。返回 True 表示抢占成功。"""
    return r.sadd(C.K_NICKS, nickname) == 1


def issue_token(r, nickname):
    """签发会话令牌，带 30 分钟过期。Cookie 只存这个 token。"""
    token = uuid.uuid4().hex
    r.set(C.k_token(token), nickname, ex=C.SESSION_TTL)
    return token


def resolve_token(r, token):
    """校验令牌，返回昵称；无效或过期返回 None。"""
    return r.get(C.k_token(token)) if token else None


def refresh_token(r, token):
    """有操作时滑动续期，实现'30 分钟无操作需重新登录'。"""
    if token:
        r.expire(C.k_token(token), C.SESSION_TTL)


def revoke_token(r, token):
    if token:
        r.delete(C.k_token(token))


def check_spam(r, nickname, content):
    """刷屏判定：SET NX EX 单条命令完成判定+占位。
    返回 (是否被拒, 剩余秒数)。命中即拒绝，并给出剩余秒数。
    """
    h = hashlib.md5(content.encode("utf-8")).hexdigest()[:16]
    key = C.k_spam(nickname, h)
    ok = r.set(key, "1", nx=True, ex=C.SPAM_TTL)
    if ok:
        return False, 0
    ttl = r.ttl(key)
    return True, max(ttl, 0)


def push_hot_message(r, msg):
    """写入热窗口并控长到 200 条，同时放入归档队列。
    msg 是 dict：{idempotent_key, nickname, content, sent_at}
    """
    body = json.dumps(msg, ensure_ascii=False)
    pipe = r.pipeline()
    pipe.lpush(C.K_HOT, body)         # 最新在左
    pipe.ltrim(C.K_HOT, 0, C.HOT_MAX - 1)
    pipe.rpush(C.K_PENDING, body)     # 待归档，先进先出
    pipe.execute()


def read_hot_messages(r, n=20):
    """读最近 n 条热消息（最新在前），返回 dict 列表。"""
    items = r.lrange(C.K_HOT, 0, n - 1)
    return [json.loads(x) for x in items]


def mark_active(r, nickname):
    r.hset(C.K_ACTIVE, nickname, int(time.time()))
    r.sadd(C.K_ONLINE, nickname)


def list_online(r):
    return sorted(r.smembers(C.K_ONLINE))


def mark_offline(r, nickname):
    r.srem(C.K_ONLINE, nickname)
    r.hdel(C.K_ACTIVE, nickname)


def sweep_offline(r):
    """定时清理：超过 10 分钟无活动的视为离线。返回被清理的昵称列表。"""
    now = int(time.time())
    removed = []
    for nick, last in r.hgetall(C.K_ACTIVE).items():
        if now - int(last) > C.ONLINE_TIMEOUT:
            r.srem(C.K_ONLINE, nick)
            r.hdel(C.K_ACTIVE, nick)
            removed.append(nick)
    return removed


# ---------- 持久服务层（MySQL，落库）----------

def insert_account(mysql, nickname, ip):
    """账号落库 + 登录审计。昵称唯一约束是最终裁决。

    用 ON DUPLICATE KEY UPDATE 保证幂等：Redis 被清空后重启时，昵称占位
    集合为空但 MySQL 仍有历史账号，重新登录应视为成功而不是抛 500。
    并发唯一性仍由 Redis 的原子 SADD 保证（只有一个线程能占到位）。
    """
    with mysql.cursor() as cur:
        cur.execute(
            "INSERT INTO account(nickname, last_login) VALUES(%s, NOW()) "
            "ON DUPLICATE KEY UPDATE last_login=NOW()",
            (nickname,),
        )
        cur.execute(
            "INSERT INTO audit_log(nickname, action, ip) VALUES(%s, 'login', %s)",
            (nickname, ip),
        )


def insert_logout_audit(mysql, nickname, ip):
    with mysql.cursor() as cur:
        cur.execute(
            "INSERT INTO audit_log(nickname, action, ip) VALUES(%s, 'logout', %s)",
            (nickname, ip),
        )


def archive_one(mysql, msg):
    """归档单条消息到 MySQL。幂等键唯一索引保证重复归档被丢弃。
    返回 1=新写入，0=重复被忽略。
    """
    with mysql.cursor() as cur:
        return cur.execute(
            "INSERT IGNORE INTO message(idempotent_key, nickname, content, sent_at) "
            "VALUES(%s, %s, %s, %s)",
            (msg["idempotent_key"], msg["nickname"], msg["content"], msg["sent_at"]),
        )


def read_history(mysql, before_id, n=C.PAGE_SIZE):
    """历史分页：按主键游标向前翻，每页 n 条，按时间倒序。
    before_id=0 表示第一页。
    """
    with mysql.cursor() as cur:
        if before_id:
            cur.execute(
                "SELECT id, nickname, content, sent_at FROM message "
                "WHERE id < %s ORDER BY id DESC LIMIT %s",
                (before_id, n),
            )
        else:
            cur.execute(
                "SELECT id, nickname, content, sent_at FROM message "
                "ORDER BY id DESC LIMIT %s",
                (n,),
            )
        return cur.fetchall()


def count_messages(mysql):
    with mysql.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS c FROM message")
        return cur.fetchone()["c"]


# ---------- 归档机制（后台线程）----------

class Archiver:
    """写后异步落库：把 chat:pending 里的消息批量写入 MySQL。
    归档成功才从队列移除；失败留在队列等待重试。
    """

    def __init__(self, r, mysql_factory, interval=1.0):
        self.r = r
        self.mysql_factory = mysql_factory
        self.interval = interval
        self._stop = threading.Event()

    def _drain_once(self):
        # 一次最多取 100 条，避免长时间占用连接
        items = self.r.lrange(C.K_PENDING, 0, 99)
        if not items:
            return 0
        mysql = self.mysql_factory()
        done = 0
        try:
            for raw in items:
                msg = json.loads(raw)
                archive_one(mysql, msg)
                self.r.lrem(C.K_PENDING, 1, raw)   # 幂等写入后移除
                done += 1
        finally:
            mysql.close()
        return done

    def run(self):
        while not self._stop.is_set():
            try:
                self._drain_once()
            except Exception as e:
                print("[archiver] error:", e)
            self._stop.wait(self.interval)

    def start(self):
        t = threading.Thread(target=self.run, daemon=True, name="archiver")
        t.start()
        return t

    def stop(self):
        self._stop.set()
