"""恢复脚本：模拟 Redis 被清空后，从 MySQL 重建可重建的两类数据。
重建对象：
  1) 昵称占用集合 chat:nicks  <- account 表全量昵称
  2) 热消息窗口 chat:hot      <- message 表最近 200 条
输出与 MySQL 的对账差异，必须为 0。

运行：python scripts/rebuild_redis.py
"""
import json
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config as C


def main():
    r = C.get_redis()

    print("=== 模拟 Redis 被清空（仅删除可重建的两类 key）===")
    r.delete(C.K_NICKS, C.K_HOT)
    print("清空后 nicks 长度:", r.scard(C.K_NICKS), " hot 长度:", r.llen(C.K_HOT))

    mysql = C.get_mysql()
    try:
        # 1) 重建昵称集合
        with mysql.cursor() as cur:
            cur.execute("SELECT nickname FROM account")
            nicks = [row["nickname"] for row in cur.fetchall()]
        if nicks:
            r.sadd(C.K_NICKS, *nicks)

        # 2) 重建热消息窗口（最近 200 条，注意顺序：LPUSH 需反序写入）
        with mysql.cursor() as cur:
            cur.execute(
                "SELECT idempotent_key, nickname, content, sent_at FROM message "
                "ORDER BY id DESC LIMIT %s", (C.HOT_MAX,)
            )
            rows = cur.fetchall()
        # rows 是最新在前；LPUSH 每次放左边，必须倒序写入才能让最终列表最新在左
        for row in reversed(rows):
            body = json.dumps({
                "idempotent_key": row["idempotent_key"],
                "nickname": row["nickname"],
                "content": row["content"],
                "sent_at": row["sent_at"].strftime("%Y-%m-%d %H:%M:%S.%f"),
            }, ensure_ascii=False)
            r.lpush(C.K_HOT, body)
        r.ltrim(C.K_HOT, 0, C.HOT_MAX - 1)

        db_nick_count = len(nicks)
        db_msg_count = len(rows)
    finally:
        mysql.close()

    # ---- 对账 ----
    redis_nick_count = r.scard(C.K_NICKS)
    redis_hot_count = r.llen(C.K_HOT)
    print("\n=== 对账结果 ===")
    print(f"昵称集合：MySQL {db_nick_count} / Redis {redis_nick_count} / 差异 {db_nick_count - redis_nick_count}")
    print(f"热消息  ：MySQL {min(db_msg_count, C.HOT_MAX)} / Redis {redis_hot_count} / 差异 {min(db_msg_count, C.HOT_MAX) - redis_hot_count}")

    diff = abs(db_nick_count - redis_nick_count) + abs(min(db_msg_count, C.HOT_MAX) - redis_hot_count)
    if diff == 0:
        print("\n[OK] 对账差异为 0，恢复成功。")
    else:
        print(f"\n[FAIL] 对账差异为 {diff}，请检查。")
        sys.exit(1)


if __name__ == "__main__":
    main()
