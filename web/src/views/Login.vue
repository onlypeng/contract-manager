<script setup>
import { onMounted, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { login } from "../api";

const router = useRouter();
const route = useRoute();
const formRef = ref();
const loading = ref(false);

const form = reactive({ username: "", password: "" });
const version = ref("");

onMounted(async () => {
  try {
    const response = await fetch("/api/meta/version");
    if (response.ok) {
      const payload = await response.json();
      version.value = payload?.data?.version || "";
    }
  } catch (error) {
    // Version is informational only.
  }
});

const rules = {
  username: [{ required: true, message: "请输入用户名", trigger: "blur" }],
  password: [{ required: true, message: "请输入密码", trigger: "blur" }],
};

async function submit() {
  if (!formRef.value) return;
  try {
    await formRef.value.validate();
  } catch (error) {
    return;
  }
  loading.value = true;
  try {
    const user = await login(form.username.trim(), form.password);
    ElMessage.success(`欢迎回来，${user.display_name}`);
    const next = route.query.next;
    router.replace(typeof next === "string" && next.startsWith("/") ? next : "/");
  } catch (error) {
    ElMessage.error(error.message || "登录失败");
  } finally {
    loading.value = false;
  }
}
</script>

<template>
  <div class="login-page">
    <div class="login-shell">
      <aside class="login-hero">
        <div>
          <div class="hero-mark"><el-icon><DocumentChecked /></el-icon></div>
          <h1>让每一份合同<br />都有迹可循</h1>
          <p>从起草、审批、签署到归档，全流程留痕；<br />到期提醒、盖章件版本、权限分级一处管好。</p>
          <ul class="hero-list">
            <li><el-icon><CircleCheck /></el-icon>审批流程可视化配置，按角色或部门负责人自动指派</li>
            <li><el-icon><CircleCheck /></el-icon>文件版本与 SHA-256 校验，盖章件一键设为当前</li>
            <li><el-icon><CircleCheck /></el-icon>数据权限细分到部门、发起人与授权管理人</li>
          </ul>
        </div>
        <div class="hero-foot">CONTRACT HUB · 轻量合同管理系统<span v-if="version"> v{{ version }}</span></div>
      </aside>

      <section class="login-panel">
        <h2>登录</h2>
        <p class="panel-sub">使用系统分配的账号进入工作台</p>

        <el-form ref="formRef" :model="form" :rules="rules" label-position="top" @submit.prevent="submit">
          <el-form-item label="用户名" prop="username">
            <el-input v-model="form.username" size="large" placeholder="请输入用户名" autocomplete="username">
              <template #prefix><el-icon><User /></el-icon></template>
            </el-input>
          </el-form-item>
          <el-form-item label="密码" prop="password">
            <el-input
              v-model="form.password"
              type="password"
              size="large"
              show-password
              placeholder="请输入密码"
              autocomplete="current-password"
              @keyup.enter="submit"
            >
              <template #prefix><el-icon><Lock /></el-icon></template>
            </el-input>
          </el-form-item>
          <el-button type="primary" size="large" class="submit" :loading="loading" @click="submit">
            登录
          </el-button>
        </el-form>

        <div class="panel-foot">忘记密码请联系系统管理员重置<span v-if="version"> · v{{ version }}</span></div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.login-page {
  min-height: 100vh;
  display: grid;
  place-items: center;
  padding: 24px 16px;
}
.login-shell {
  width: 100%;
  max-width: 960px;
  display: grid;
  grid-template-columns: 1.05fr 1fr;
  background: #fff;
  border-radius: 24px;
  overflow: hidden;
  box-shadow: 0 28px 70px rgba(30, 41, 59, 0.13);
}
.login-hero {
  position: relative;
  overflow: hidden;
  padding: 46px 42px;
  color: #fff;
  background: linear-gradient(150deg, #4338ca 0%, #5b54e8 48%, #7c83f5 100%);
  display: flex;
  flex-direction: column;
  justify-content: space-between;
}
.login-hero::before,
.login-hero::after {
  content: "";
  position: absolute;
  border-radius: 50%;
  border: 1px solid rgba(255, 255, 255, 0.16);
}
.login-hero::before { width: 360px; height: 360px; right: -150px; top: -140px; background: rgba(255, 255, 255, 0.05); }
.login-hero::after { width: 240px; height: 240px; left: -120px; bottom: -120px; background: rgba(255, 255, 255, 0.05); }
.login-hero > * { position: relative; z-index: 1; }
.hero-mark {
  width: 44px;
  height: 44px;
  border-radius: 13px;
  background: rgba(255, 255, 255, 0.18);
  border: 1px solid rgba(255, 255, 255, 0.28);
  display: grid;
  place-items: center;
  font-size: 21px;
  margin-bottom: 22px;
}
.login-hero h1 { font-size: 28px; font-weight: 750; letter-spacing: -0.025em; line-height: 1.35; margin: 0 0 12px; }
.login-hero p { font-size: 13.5px; color: rgba(255, 255, 255, 0.78); line-height: 1.85; margin: 0 0 26px; }
.hero-list { list-style: none; padding: 0; margin: 0; display: grid; gap: 12px; }
.hero-list li { display: flex; align-items: flex-start; gap: 9px; font-size: 12.8px; color: rgba(255, 255, 255, 0.9); line-height: 1.6; }
.hero-list .el-icon { margin-top: 3px; font-size: 14px; flex: none; }
.hero-foot { margin-top: 30px; font-size: 11.5px; color: rgba(255, 255, 255, 0.6); letter-spacing: 0.06em; }

.login-panel { padding: 46px 44px; display: flex; flex-direction: column; justify-content: center; }
.login-panel h2 { font-size: 23px; font-weight: 750; letter-spacing: -0.02em; margin: 0 0 6px; }
.panel-sub { font-size: 13px; color: var(--app-muted); margin: 0 0 26px; }
.submit { width: 100%; height: 44px; margin-top: 6px; box-shadow: 0 8px 20px rgba(79, 70, 229, 0.25); }
.panel-foot { text-align: center; font-size: 11.5px; color: var(--app-muted); margin-top: 20px; }

@media (max-width: 860px) {
  .login-shell { max-width: 420px; grid-template-columns: 1fr; }
  .login-hero { display: none; }
  .login-panel { padding: 34px 26px; }
}
</style>
