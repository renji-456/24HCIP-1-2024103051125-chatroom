"""并发验证脚本：10 线程 × 10 轮，验证昵称唯一与限流准确。
运行结果写入 test_output/concurrent_result.txt（已 gitignore，报告里手动贴结果）。

运行前：确保 Flask 服务已启动在 localhost:5000，MySQL/Redis 正常。
运行：python tests/test_concurrency.py
"""
import concurrent.futures
import urllib.request
import urllib.parse
import json
import os
import time

BASE = "http://127.0.0.1:5000"
OUT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test_output")
os.makedirs(OUT_DIR, exist_ok=True)
LINES = []


def log(msg):
    print(msg)
    LINES.append(msg)


def post_json(path, data):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def test_nickname_uniqueness():
    """10 线程同时登录同一昵称，应只有 1 个成功。"""
    log("=== 测试 1：并发登录同一昵称（10 线程）===")
    nick = "并发测试用户A" + str(int(time.time()))

    def one(i):
        data = urllib.parse.urlencode({"nickname": nick}).encode("utf-8")
        req = urllib.request.Request(BASE + "/login", data=data, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return json.loads(resp.read().decode("utf-8")).get("success", False)
        except Exception:
            return False

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        results = list(ex.map(one, range(10)))
    success = sum(1 for x in results if x)
    log(f"成功次数: {success} / 10（期望 1）")
    log("[PASS]" if success == 1 else "[FAIL]")

    # 核对数据库账号表该昵称只有 1 行
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import config as C
    mysql = C.get_mysql()
    try:
        with mysql.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM account WHERE nickname=%s", (nick,))
            cnt = cur.fetchone()["c"]
        log(f"账号表该昵称行数: {cnt}（期望 1）")
        log("[PASS]" if cnt == 1 else "[FAIL]")
    finally:
        mysql.close()


def test_spam_limit():
    """同一用户连续发相同内容，第二次应被拒。"""
    log("\n=== 测试 2：刷屏限流（同一昵称相同内容）===")
    # 先登录拿 token
    nick = "限流测试用户B" + str(int(time.time()))
    data = urllib.parse.urlencode({"nickname": nick}).encode("utf-8")
    req = urllib.request.Request(BASE + "/login", data=data, method="POST")
    with urllib.request.urlopen(req, timeout=5) as resp:
        token = resp.headers.get("Set-Cookie", "").split("token=")[-1].split(";")[0]

    req = urllib.request.Request(
        BASE + "/api/messages",
        data=json.dumps({"message": "这是一条限流测试消息"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Cookie": "token=" + token},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        first = json.loads(resp.read().decode("utf-8"))
    with urllib.request.urlopen(req, timeout=5) as resp:
        second = json.loads(resp.read().decode("utf-8"))
    log(f"第一次: {first}")
    log(f"第二次: {second}（应被拒，带 remain 秒数）")
    log("[PASS]" if first.get("success") and not second.get("success") else "[FAIL]")


if __name__ == "__main__":
    test_nickname_uniqueness()
    test_spam_limit()
    with open(os.path.join(OUT_DIR, "concurrent_result.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(LINES))
    print("\n结果已写入 test_output/concurrent_result.txt")
