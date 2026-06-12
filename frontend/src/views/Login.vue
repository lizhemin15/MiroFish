<template>
  <div class="login-container">
    <!-- 背景装饰 -->
    <div class="bg-decoration">
      <div class="bg-circle bg-circle-1"></div>
      <div class="bg-circle bg-circle-2"></div>
      <div class="bg-grid"></div>
    </div>

    <!-- 登录卡片 -->
    <div class="login-card">
      <!-- Logo 区域 -->
      <div class="logo-section">
        <div class="logo-text">MIROFISH</div>
        <div class="logo-subtitle">群体智能预测引擎</div>
      </div>

      <!-- 错误信息 -->
      <div v-if="errorMsg" class="error-msg">
        <span class="error-icon">⚠</span>
        {{ errorMsg }}
      </div>

      <!-- 表单 -->
      <form class="login-form" @submit.prevent="handleLogin">
        <div class="form-group">
          <label class="form-label">用户名</label>
          <input
            v-model="username"
            type="text"
            class="form-input"
            placeholder="请输入用户名"
            autocomplete="username"
            :disabled="loading"
          />
        </div>

        <div class="form-group">
          <label class="form-label">密码</label>
          <input
            v-model="password"
            type="password"
            class="form-input"
            placeholder="请输入密码"
            autocomplete="current-password"
            :disabled="loading"
            @keydown.enter="handleLogin"
          />
        </div>

        <button
          type="submit"
          class="login-btn"
          :disabled="loading || !canSubmit"
        >
          <span v-if="!loading">登 录</span>
          <span v-else class="loading-text">
            <span class="spinner"></span>
            验证中...
          </span>
        </button>
      </form>

      <div class="footer-text">
        MiroFish {{ version }}
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import axios from 'axios'

const router = useRouter()

const username = ref('')
const password = ref('')
const loading = ref(false)
const errorMsg = ref('')
const version = ref('0.1.0')

const canSubmit = computed(() => {
  return username.value.trim() !== '' && password.value.trim() !== ''
})

// 检查是否已登录
onMounted(async () => {
  const token = localStorage.getItem('mirofish_token')
  if (token) {
    try {
      const res = await axios.post('/api/auth/verify', { token })
      if (res.data?.data?.valid) {
        router.replace('/')
        return
      }
    } catch (e) {
      // token 无效，清除
    }
    localStorage.removeItem('mirofish_token')
  }
})

const handleLogin = async () => {
  if (!canSubmit.value || loading.value) return

  errorMsg.value = ''
  loading.value = true

  try {
    const res = await axios.post('/api/auth/login', {
      username: username.value.trim(),
      password: password.value
    })

    if (res.data?.success && res.data?.data?.token) {
      localStorage.setItem('mirofish_token', res.data.data.token)
      localStorage.setItem('mirofish_username', username.value.trim())
      router.replace('/')
    } else {
      errorMsg.value = res.data?.error || '登录失败，请重试'
    }
  } catch (e) {
    if (e.response?.status === 401) {
      errorMsg.value = '用户名或密码错误'
    } else if (e.response?.data?.error) {
      errorMsg.value = e.response.data.error
    } else {
      errorMsg.value = '网络错误，请检查后端服务是否启动'
    }
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
/* ========== 全局变量（与 Home.vue 保持一致） ========== */
:root {
  --black: #000000;
  --white: #FFFFFF;
  --orange: #FF4500;
  --gray-light: #F5F5F5;
  --gray-text: #666666;
  --border: #E5E5E5;
  --font-mono: 'JetBrains Mono', monospace;
  --font-sans: 'Space Grotesk', 'Noto Sans SC', system-ui, sans-serif;
}

/* ========== 容器 ========== */
.login-container {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--white);
  font-family: var(--font-sans);
  position: relative;
  overflow: hidden;
}

/* ========== 背景装饰 ========== */
.bg-decoration {
  position: absolute;
  inset: 0;
  pointer-events: none;
  overflow: hidden;
}

.bg-circle {
  position: absolute;
  border-radius: 50%;
  opacity: 0.04;
}

.bg-circle-1 {
  width: 600px;
  height: 600px;
  background: var(--black);
  top: -200px;
  right: -150px;
}

.bg-circle-2 {
  width: 400px;
  height: 400px;
  background: var(--orange);
  bottom: -100px;
  left: -100px;
}

.bg-grid {
  position: absolute;
  inset: 0;
  background-image:
    linear-gradient(rgba(0, 0, 0, 0.03) 1px, transparent 1px),
    linear-gradient(90deg, rgba(0, 0, 0, 0.03) 1px, transparent 1px);
  background-size: 60px 60px;
}

/* ========== 登录卡片 ========== */
.login-card {
  position: relative;
  z-index: 1;
  width: 400px;
  max-width: 90vw;
  padding: 48px 40px;
  background: var(--white);
  border: 1px solid var(--border);
  border-radius: 2px;
}

/* ========== Logo ========== */
.logo-section {
  text-align: center;
  margin-bottom: 40px;
}

.logo-text {
  font-family: var(--font-mono);
  font-size: 2rem;
  font-weight: 800;
  letter-spacing: 2px;
  color: var(--black);
}

.logo-subtitle {
  font-family: var(--font-mono);
  font-size: 0.75rem;
  color: var(--gray-text);
  margin-top: 8px;
  letter-spacing: 1px;
}

/* ========== 错误信息 ========== */
.error-msg {
  background: rgba(255, 69, 0, 0.06);
  border: 1px solid rgba(255, 69, 0, 0.2);
  color: var(--orange);
  padding: 12px 16px;
  margin-bottom: 24px;
  font-family: var(--font-mono);
  font-size: 0.8rem;
  display: flex;
  align-items: center;
  gap: 8px;
}

.error-icon {
  font-size: 1rem;
  flex-shrink: 0;
}

/* ========== 表单 ========== */
.login-form {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.form-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.form-label {
  font-family: var(--font-mono);
  font-size: 0.7rem;
  font-weight: 600;
  color: var(--black);
  text-transform: uppercase;
  letter-spacing: 1px;
}

.form-input {
  font-family: var(--font-mono);
  font-size: 0.9rem;
  padding: 12px 16px;
  border: 1px solid var(--border);
  background: var(--white);
  color: var(--black);
  outline: none;
  transition: border-color 0.2s;
}

.form-input:focus {
  border-color: var(--black);
}

.form-input::placeholder {
  color: #ccc;
}

.form-input:disabled {
  background: var(--gray-light);
  color: #999;
}

/* ========== 按钮 ========== */
.login-btn {
  margin-top: 8px;
  width: 100%;
  padding: 14px;
  background: var(--black);
  color: var(--white);
  border: none;
  font-family: var(--font-mono);
  font-size: 0.9rem;
  font-weight: 700;
  letter-spacing: 4px;
  cursor: pointer;
  transition: background 0.2s, opacity 0.2s;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
}

.login-btn:hover:not(:disabled) {
  background: var(--orange);
}

.login-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.loading-text {
  display: flex;
  align-items: center;
  gap: 8px;
}

.spinner {
  width: 14px;
  height: 14px;
  border: 2px solid rgba(255, 255, 255, 0.3);
  border-top-color: var(--white);
  border-radius: 50%;
  animation: spin 0.6s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

/* ========== 底部 ========== */
.footer-text {
  text-align: center;
  margin-top: 32px;
  font-family: var(--font-mono);
  font-size: 0.7rem;
  color: #ccc;
  letter-spacing: 1px;
}
</style>