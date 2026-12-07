"""压力与验收测试：热窗口容量、并发发送、P95 延迟、异步归档延迟。

运行前：确保 Flask 服务已启动在 http://127.0.0.1:5000，Redis / MySQL 正常。
运行：python tests/test_stress.py
结果：控制台 + test_output/stress_result.txt。
本脚本只读项目代码、只写 test_output，不修改 app.py / services.py / config.py。
"""
import concurrent.futures
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config as C

BASE = "http://127.0.0.1:5000"
OUT_DIR = os.path.join(PROJECT_ROOT, "test_output")
OUT_FILE = os.path.join(OUT_DIR, "stress_result.txt")
RESULTS = []


def _record(name, ok, detail):
    """打印并追加写入结果文件。"""
    line = f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}"
    print(line)
    RESULTS.append(line)
    try:
        os.makedirs(OUT_DIR, exist_ok=True)
        with open(OUT_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception as e:
        print(f"[WARN] 结果写入失败: {e}")


def _parse_error(exc):
    """把 HTTPError 的响应体尽量解析成 JSON。"""
    try:
        return json.loads(exc.read().decode("utf-8"))
    except Exception:
        return {"success": False, "message": f"HTTP {exc.code}"}


def _login(nickname):
    """表单登录，返回 Set-Cookie 里的 token。"""
    data = urllib.parse.urlencode({"nickname": nickname}).encode("utf-8")
    req = urllib.request.Request(BASE + "/login", data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            cookie = resp.headers.get("Set-Cookie", "")
    except urllib.error.HTTPError as e:
        payload = _parse_error(e)
        cookie = ""
    if not payload.get("success"):
        raise RuntimeError(f"登录失败: {payload}")
    token = ""
    for part in cookie.split(";"):
        part = part.strip()
        if part.startswith("token="):
            token = part[len("token="):]
            break
    if not token:
        raise RuntimeError("登录响应里没有 token Cookie")
    return token


def _post_message(token, content):
    """发送一条消息，返回服务端 JSON。"""
    body = json.dumps({"message": content}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + "/api/messages",
        data=body,
        headers={"Content-Type": "application/json", "Cookie": "token=" + token},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return _parse_error(e)


def _nick(prefix):
    """带纳秒时间戳的昵称，避免和历史数据/重复运行冲突，长度不超过 32。"""
    return prefix + str(time.time_ns())


def test_hot_window_cap():
    """发送 300 条不同内容，热窗口应被 LTRIM 到 HOT_MAX。"""
    name = "test_hot_window_cap"
    try:
        token = _login(_nick("stress_cap_"))
        for i in range(300):
            res = _post_message(token, f"cap-{time.time_ns()}-{i}")
            if not res.get("success"):
                raise RuntimeError(f"第 {i} 条发送失败: {res}")

        length = C.get_redis().llen(C.K_HOT)
        ok = length == C.HOT_MAX
        _record(name, ok, f"LLEN {C.K_HOT}={length}，期望 {C.HOT_MAX}")
    except Exception as e:
        _record(name, False, f"异常: {e!r}")


def test_concurrency_10x10():
    """10 线程 × 10 条，全部 success=True，打印成功总数与总耗时。"""
    name = "test_concurrency_10x10"
    try:
        token = _login(_nick("stress_conc_"))

        def worker(tid):
            success = 0
            for j in range(10):
                try:
                    res = _post_message(token, f"conc-{time.time_ns()}-{tid}-{j}")
                    if res.get("success"):
                        success += 1
                except Exception:
                    pass
            return success

        start = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            counts = list(pool.map(worker, range(10)))
        elapsed = time.perf_counter() - start

        total = sum(counts)
        _record(name, total == 100, f"成功 {total}/100，总耗时 {elapsed:.3f}s")
    except Exception as e:
        _record(name, False, f"异常: {e!r}")


def test_latency_after_1000():
    """先发 1000 条，再采样 100 条，升序第 95 个值作为 P95。"""
    name = "test_latency_after_1000"
    try:
        token = _login(_nick("stress_lat_"))

        for i in range(1000):
            res = _post_message(token, f"warm-{time.time_ns()}-{i}")
            if not res.get("success"):
                raise RuntimeError(f"预热第 {i} 条发送失败: {res}")

        latencies = []
        for j in range(100):
            start = time.perf_counter()
            res = _post_message(token, f"lat-{time.time_ns()}-{j}")
            latencies.append((time.perf_counter() - start) * 1000.0)
            if not res.get("success"):
                raise RuntimeError(f"采样第 {j} 条发送失败: {res}")

        latencies.sort()
        p95 = latencies[94]  # 升序后第 95 个（0 基索引 94）
        _record(name, p95 <= 100.0, f"P95={p95:.2f}ms（阈值 100ms，样本 100）")
    except Exception as e:
        _record(name, False, f"异常: {e!r}")


def test_archive_latency():
    """发送一条唯一消息，轮询 MySQL 直到可查到，统计归档延迟。"""
    name = "test_archive_latency"
    try:
        token = _login(_nick("stress_arc_"))
        content = f"archive-{time.time_ns()}"

        start = time.perf_counter()
        res = _post_message(token, content)
        if not res.get("success"):
            raise RuntimeError(f"发送失败: {res}")

        found = False
        mysql = C.get_mysql()
        try:
            while time.perf_counter() - start < 10.0:
                with mysql.cursor() as cur:
                    cur.execute(
                        "SELECT id FROM message WHERE content=%s LIMIT 1",
                        (content,),
                    )
                    if cur.fetchone():
                        found = True
                        break
                time.sleep(0.1)
        finally:
            mysql.close()

        elapsed_ms = (time.perf_counter() - start) * 1000.0
        if not found:
            _record(name, False, f"10s 内未查到归档记录，已等待 {elapsed_ms:.0f}ms")
        else:
            _record(name, elapsed_ms <= 3000.0, f"归档延迟 {elapsed_ms:.0f}ms（阈值 3000ms）")
    except Exception as e:
        _record(name, False, f"异常: {e!r}")


if __name__ == "__main__":
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        f.write(f"# stress test @ {time.strftime('%Y-%m-%d %H:%M:%S')}\n")

    # 归档延迟先测：避免后面 1000 条压测造成的 chat:pending 积压拉长等待时间
    test_archive_latency()
    test_hot_window_cap()
    test_concurrency_10x10()
    test_latency_after_1000()

    print(f"\n结果已写入 {OUT_FILE}")
