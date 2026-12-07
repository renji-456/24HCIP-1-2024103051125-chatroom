"""项目一：用 Redis 开发一个聊天室网站
视图层只做渲染、Cookie 读写、表单校验提示，不直接连接 Redis/MySQL。
所有读写经由 services 服务层。
"""
import os
from datetime import datetime
from flask import Flask, render_template, request, jsonify, redirect, make_response
import config as C
import services as S

app = Flask(__name__)
# config.py 导入时已 load_dotenv()；不再保留硬编码默认值，避免误用开发密钥
app.secret_key = os.getenv("SECRET_KEY", "")
if not app.secret_key:
    raise RuntimeError("请复制 .env.example 为 .env，并设置 SECRET_KEY")

r = C.get_redis()          # Redis 客户端（实时服务用）
archiver = S.Archiver(r, C.get_mysql)
archiver.start()           # 启动写后异步归档线程

# 定时清理离线用户的后台线程
import threading

def _sweep_loop():
    while True:
        try:
            S.sweep_offline(r)
        except Exception as e:
            print("[sweep] error:", e)
        threading.Event().wait(10)

threading.Thread(target=_sweep_loop, daemon=True, name="sweeper").start()


def _ip():
    return request.remote_addr or ""


def _mysql_ping():
    """探测 MySQL 是否可用，异常时返回 False。"""
    try:
        conn = C.get_mysql()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        finally:
            conn.close()
        return True
    except Exception:
        return False


def _current_nick():
    """从 Cookie 取令牌，经服务层解析出昵称。"""
    return S.resolve_token(r, request.cookies.get("token"))


@app.route("/")
def index():
    if _current_nick():
        return redirect("/room")
    return redirect("/login")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return render_template("login.html")

    nickname = (request.form.get("nickname") or "").strip()
    if not (1 <= len(nickname) <= 32):
        return jsonify({"success": False, "message": "昵称需 1 至 32 位字符"})

    # 原子占位：并发下同一昵称只有 1 个能成功
    if not S.try_occupy_nickname(r, nickname):
        return jsonify({"success": False, "message": "昵称已被占用"})

    # 持久层落库 + 审计（唯一约束兜底）；MySQL 不可用时降级放行
    try:
        mysql = C.get_mysql()
        try:
            S.insert_account(mysql, nickname, _ip())
        finally:
            mysql.close()
    except Exception as e:
        print("[degrade] 登录落库失败，降级放行:", e)

    token = S.issue_token(r, nickname)
    S.mark_active(r, nickname)

    resp = make_response(jsonify({"success": True, "redirect": "/room"}))
    resp.set_cookie("token", token, max_age=C.SESSION_TTL)
    return resp


@app.route("/logout")
def logout():
    nick = _current_nick()
    token = request.cookies.get("token")
    if nick:
        S.mark_offline(r, nick)
        try:
            mysql = C.get_mysql()
            try:
                S.insert_logout_audit(mysql, nick, _ip())
            finally:
                mysql.close()
        except Exception as e:
            print("[degrade] 退出审计失败，降级放行:", e)
    S.revoke_token(r, token)
    resp = make_response(redirect("/login"))
    resp.delete_cookie("token")
    return resp


@app.route("/room")
def room():
    nick = _current_nick()
    if not nick:
        return redirect("/login")
    S.refresh_token(r, request.cookies.get("token"))
    S.mark_active(r, nick)
    return render_template("room.html", nickname=nick)


@app.route("/api/messages", methods=["GET", "POST"])
def api_messages():
    nick = _current_nick()
    if not nick:
        return jsonify({"success": False, "message": "未登录"}), 401

    if request.method == "GET":
        return jsonify({
            "success": True,
            "messages": S.read_hot_messages(r, 20),
            "online_users": S.list_online(r),
            "mysql_ok": _mysql_ping(),
        })

    # POST：发送消息
    content = (request.get_json(silent=True) or {}).get("message", "").strip()
    if not content or len(content) > 500:
        return jsonify({"success": False, "message": "消息长度需在 1 至 500 字之间"})

    rejected, remain = S.check_spam(r, nick, content)
    if rejected:
        return jsonify({"success": False, "message": f"{remain} 秒内不能发送重复内容", "remain": remain})

    msg = {
        "idempotent_key": os.urandom(16).hex(),
        "nickname": nick,
        "content": content,
        "sent_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f"),
        "time": datetime.now().strftime("%H:%M:%S"),
    }
    S.push_hot_message(r, msg)
    S.mark_active(r, nick)
    S.refresh_token(r, request.cookies.get("token"))
    return jsonify({"success": True})


@app.route("/api/check_nickname", methods=["POST"])
def api_check_nickname():
    nickname = (request.get_json(silent=True) or {}).get("nickname", "").strip()
    if not (1 <= len(nickname) <= 32):
        return jsonify({"available": False, "message": "昵称需 1 至 32 位字符"})
    # 只查占位集合，不改变状态；真正占位在 login 时完成
    import config as C2
    taken = r.sismember(C2.K_NICKS, nickname)
    return jsonify({"available": not taken, "message": "昵称已被占用" if taken else ""})


@app.route("/api/keep_alive", methods=["POST"])
def api_keep_alive():
    nick = _current_nick()
    if not nick:
        return jsonify({"success": False}), 401
    S.mark_active(r, nick)
    S.refresh_token(r, request.cookies.get("token"))
    return jsonify({"success": True})


@app.route("/api/history")
def api_history():
    """历史分页：走 MySQL，不查缓存。"""
    nick = _current_nick()
    if not nick:
        return jsonify({"success": False}), 401
    try:
        before = int(request.args.get("before", 0))
    except ValueError:
        before = 0
    rows = []
    try:
        mysql = C.get_mysql()
        try:
            rows = S.read_history(mysql, before, C.PAGE_SIZE)
        finally:
            mysql.close()
    except Exception as e:
        print("[degrade] 历史查询失败:", e)
        return jsonify({
            "success": True,
            "degraded": True,
            "messages": [],
            "has_more": False,
            "message": "MySQL 暂时不可用，历史消息稍后再试；实时聊天仍可正常使用。",
        })
    items = [{
        "nickname": row["nickname"],
        "content": row["content"],
        "time": row["sent_at"].strftime("%H:%M:%S"),
        "id": row["id"],
    } for row in rows]
    return jsonify({"success": True, "degraded": False, "messages": items, "has_more": len(items) == C.PAGE_SIZE})


if __name__ == "__main__":
    try:
        r.ping()
        print("Redis 连接成功")
    except Exception as e:
        print("警告：无法连接 Redis：", e)
    app.run(debug=True, port=5000)
