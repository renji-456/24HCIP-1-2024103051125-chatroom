document.addEventListener('DOMContentLoaded', function() {
    const form = document.getElementById('loginForm');
    const nicknameInput = document.getElementById('nickname');
    const nicknameStatus = document.getElementById('nicknameStatus');
    
    // 实时检查昵称是否可用
    nicknameInput.addEventListener('input', function() {
        const nickname = this.value.trim();
        if (nickname.length > 0) {
            checkNicknameAvailability(nickname);
        } else {
            nicknameStatus.innerHTML = '';
        }
    });
    
    // 表单提交处理
    form.addEventListener('submit', function(e) {
        e.preventDefault();
        
        const nickname = nicknameInput.value.trim();
        
        if (!nickname) {
            showMessage('昵称不能为空', 'error');
            return;
        }
        
        // 再次检查昵称可用性
        checkNicknameAvailability(nickname, function(isAvailable) {
            if (!isAvailable) {
                return;
            }
            
            // 提交登录表单
            const formData = new FormData();
            formData.append('nickname', nickname);
            
            fetch('/login', {
                method: 'POST',
                body: formData
            })
            .then(response => response.json())
            .then(data => {
                if (data.success) {
                    // 登录成功，跳转到聊天室
                    window.location.href = data.redirect;
                } else {
                    // 登录失败，显示错误信息
                    showMessage(data.message, 'error');
                }
            })
            .catch(error => {
                console.error('登录错误:', error);
                showMessage('登录失败，请重试', 'error');
            });
        });
    });
    
    // 检查昵称是否可用的函数
    function checkNicknameAvailability(nickname, callback) {
        fetch('/api/check_nickname', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({ nickname: nickname })
        })
        .then(response => response.json())
        .then(data => {
            if (data.available) {
                nicknameStatus.innerHTML = '<span style="color: #28a745;">✓ 昵称可用</span>';
                if (callback) callback(true);
            } else {
                nicknameStatus.innerHTML = `<span style="color: #dc3545;">✗ ${data.message}</span>`;
                if (callback) callback(false);
            }
        })
        .catch(error => {
            console.error('检查昵称错误:', error);
            nicknameStatus.innerHTML = '<span style="color: #dc3545;">✗ 检查失败，请重试</span>';
            if (callback) callback(false);
        });
    }
    
    // 显示消息的函数
    function showMessage(message, type) {
        const color = type === 'error' ? '#dc3545' : '#28a745';
        alert(message); // 使用简单的alert，可以替换为更美观的弹窗
    }
    
    // 自动聚焦到昵称输入框
    nicknameInput.focus();
});