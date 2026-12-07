document.addEventListener('DOMContentLoaded', function() {
    const messageForm = document.getElementById('messageForm');
    const messageInput = document.getElementById('messageInput');
    const messagesContainer = document.getElementById('messagesContainer');
    const messagesDiv = document.getElementById('messages');
    const userList = document.getElementById('userList');
    const onlineCount = document.getElementById('onlineCount');
    const lastMessageTime = document.getElementById('lastMessageTime');
    const historyBtn = document.getElementById('historyBtn');
    const historyStatus = document.getElementById('historyStatus');
    const degradeBanner = document.getElementById('degradeBanner');

    const SPAM_WINDOW = 120; // 秒，与服务端 config.SPAM_TTL 保持一致

    // hotMessages：Redis 最近 20 条（新在前）
    // historyItems：MySQL 历史页（旧在前），两者按内容去重后拼接显示
    let hotMessages = [];
    let historyItems = [];
    let historyBefore = 0;
    let hasMoreHistory = true;
    let viewingHistory = false;
    let lastMessage = '';
    let lastMessageTimestamp = 0;
    let refreshInterval;
    let keepAliveInterval;

    // 初始化
    function init() {
        loadMessages(true);
        startAutoRefresh();
        startKeepAlive();
        messageInput.focus();

        historyBtn.addEventListener('click', loadHistory);

        window.addEventListener('beforeunload', function() {
            clearInterval(keepAliveInterval);
        });
    }

    // 加载最近消息（热窗口）
    function loadMessages(scrollBottom) {
        fetch('/api/messages')
            .then(response => {
                if (response.status === 401) {
                    window.location.href = '/login';
                    return null;
                }
                return response.json();
            })
            .then(data => {
                if (!data) return;
                if (degradeBanner) {
                    degradeBanner.style.display = data.mysql_ok === false ? 'block' : 'none';
                }
                hotMessages = data.messages || [];
                render();
                updateOnlineUsers(data.online_users || []);
                if (!viewingHistory || scrollBottom) scrollToBottom();
            })
            .catch(error => {
                console.error('加载消息错误:', error);
            });
    }

    // 加载上一页历史（MySQL 游标分页）
    function loadHistory() {
        if (!hasMoreHistory) return;
        historyBtn.disabled = true;
        historyStatus.textContent = '加载中…';

        fetch('/api/history?before=' + encodeURIComponent(historyBefore))
            .then(response => {
                if (response.status === 401) {
                    window.location.href = '/login';
                    return null;
                }
                return response.json();
            })
            .then(data => {
                if (!data) return;
                if (data.degraded) {
                    historyStatus.textContent = data.message || '历史消息暂不可用';
                    return;
                }
                const items = data.messages || [];
                const prevHeight = messagesContainer.scrollHeight;
                const prevTop = messagesContainer.scrollTop;

                if (items.length) {
                    // 接口按 id 倒序返回，翻转为旧在前再前置到已有历史
                    historyItems = items.slice().reverse().concat(historyItems);
                    historyBefore = items[items.length - 1].id;
                    viewingHistory = true;
                }
                hasMoreHistory = !!data.has_more;
                render();

                // 保持用户当前阅读位置
                messagesContainer.scrollTop = prevTop + (messagesContainer.scrollHeight - prevHeight);
                historyStatus.textContent = hasMoreHistory ? '已加载更早消息' : '已到最早消息';
                historyBtn.textContent = hasMoreHistory ? '查看历史' : '没有更多历史';
                if (!hasMoreHistory) historyBtn.disabled = true;
            })
            .catch(error => {
                console.error('加载历史错误:', error);
                historyStatus.textContent = '加载失败，请重试';
            })
            .finally(() => {
                if (hasMoreHistory) historyBtn.disabled = false;
            });
    }

    // 渲染：历史（旧→新）在前，热消息（旧→新）在后
    function render() {
        const hotKeys = new Set(hotMessages.map(msgKey));
        const older = historyItems.filter(msg => !hotKeys.has(msgKey(msg)));
        const all = older.concat(hotMessages.slice().reverse());

        messagesDiv.innerHTML = '';
        all.forEach(msg => messagesDiv.appendChild(createMessageElement(msg)));
    }

    // 去重用的复合键：昵称 + 内容 + 时分秒
    function msgKey(msg) {
        return [msg.nickname || '', msg.content || '', msg.time || ''].join('|');
    }

    // 创建消息元素
    function createMessageElement(msg) {
        const div = document.createElement('div');
        div.className = 'message';

        const currentUser = document.getElementById('currentUser').textContent;
        div.classList.add(msg.nickname === currentUser ? 'own' : 'other');

        const content = msg.content !== undefined ? msg.content : (msg.message || '');
        const time = msg.time || String(msg.sent_at || '').slice(11, 19);

        div.innerHTML = `
            <div class="message-header">
                <span class="message-sender">${escapeHtml(msg.nickname || '')}</span>
                <span class="message-time">${escapeHtml(time)}</span>
            </div>
            <div class="message-content">${escapeHtml(content)}</div>
        `;
        return div;
    }

    // 更新在线用户列表
    function updateOnlineUsers(users) {
        userList.innerHTML = '';
        onlineCount.textContent = users.length;

        users.forEach(user => {
            const li = document.createElement('li');
            li.textContent = escapeHtml(user);

            const currentUser = document.getElementById('currentUser').textContent;
            if (user === currentUser) {
                li.style.borderLeftColor = '#ff4757';
                li.style.fontWeight = 'bold';
            }
            userList.appendChild(li);
        });
    }

    // 发送消息：以服务端判定为准，本地提示仅供参考
    messageForm.addEventListener('submit', function(e) {
        e.preventDefault();
        const message = messageInput.value.trim();
        if (!message) {
            alert('消息不能为空');
            return;
        }

        const now = Date.now() / 1000;
        if (message === lastMessage && (now - lastMessageTimestamp) < SPAM_WINDOW) {
            // 只提示，不拦截：服务端 SET NX EX 120 才是最终裁决
            lastMessageTime.textContent = '注意：服务端可能判定为 120 秒内重复内容';
            lastMessageTime.style.color = '#ff4757';
        }

        fetch('/api/messages', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ message: message })
        })
        .then(response => response.json())
        .then(data => {
            if (data.success) {
                messageInput.value = '';
                lastMessage = message;
                lastMessageTimestamp = Date.now() / 1000;
                viewingHistory = false;
                updateLastMessageTime();
                loadMessages(true);
            } else {
                // 服务端拒绝：按服务端的 remain 显示剩余秒数
                if (data.remain !== undefined) {
                    lastMessage = message;
                    lastMessageTimestamp = Date.now() / 1000 - (SPAM_WINDOW - data.remain);
                    updateLastMessageTime();
                }
                alert(data.message);
            }
        })
        .catch(error => {
            console.error('发送消息错误:', error);
            alert('发送失败，请重试');
        });
    });

    // 更新本地倒计时提示（非判定依据）
    function updateLastMessageTime() {
        if (lastMessageTimestamp <= 0) return;
        const now = Date.now() / 1000;
        const remaining = Math.max(0, SPAM_WINDOW - (now - lastMessageTimestamp));

        if (remaining > 0) {
            lastMessageTime.textContent =
                `最近发送: "${lastMessage}" - 约 ${Math.ceil(remaining)} 秒内避免发送重复内容`;
            lastMessageTime.style.color = '#ff4757';
        } else {
            lastMessageTime.textContent = '可以发送新消息';
            lastMessageTime.style.color = '#28a745';
        }
    }

    function startAutoRefresh() {
        refreshInterval = setInterval(() => {
            loadMessages(!viewingHistory);
            if (lastMessageTimestamp > 0) updateLastMessageTime();
        }, 3000);
    }

    function startKeepAlive() {
        keepAliveInterval = setInterval(() => {
            fetch('/api/keep_alive', { method: 'POST' })
                .catch(error => console.error('保持活跃错误:', error));
        }, 30000);
    }

    function scrollToBottom() {
        messagesContainer.scrollTop = messagesContainer.scrollHeight;
    }

    function escapeHtml(text) {
        const div = document.createElement('div');
        div.textContent = text;
        return div.innerHTML;
    }

    messageInput.addEventListener('keydown', function(e) {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            messageForm.dispatchEvent(new Event('submit'));
        }
    });

    init();
});
