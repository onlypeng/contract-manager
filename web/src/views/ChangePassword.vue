<script setup>
import { firstFieldError } from "../validators";
import { reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, logout } from "../api";

const router = useRouter();
const formRef = ref();
const saving = ref(false);
const form = reactive({ old_password: "", new_password: "", confirm_password: "" });

const rules = {
  old_password: [{ required: true, message: "请输入原密码", trigger: "blur" }],
  new_password: [
    { required: true, message: "请输入新密码", trigger: "blur" },
    { min: 6, message: "新密码至少 6 位", trigger: "blur" },
  ],
  confirm_password: [
    { required: true, message: "请再次输入新密码", trigger: "blur" },
    {
      validator: (rule, value, callback) => {
        if (value !== form.new_password) callback(new Error("两次输入的新密码不一致"));
        else callback();
      },
      trigger: "blur",
    },
  ],
};

async function submit() {
  const fieldError = firstFieldError(form);
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (!formRef.value) return;
  try {
    await formRef.value.validate();
  } catch (error) {
    return;
  }
  saving.value = true;
  try {
    const response = await api.post("/auth/change-password", { ...form });
    ElMessage.success(response.data?.message || "密码已修改，请重新登录。");
    setTimeout(() => logout(), 800);
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <div>
    <div class="page-heading">
      <div class="page-heading-main">
        <div class="page-heading-title">修改密码</div>
        <div class="page-heading-sub">定期更新登录密码以保障账号安全</div>
      </div>
      <div class="page-actions">
        <el-button @click="router.back()"><el-icon><Back /></el-icon>返回</el-button>
      </div>
    </div>

    <div class="panel" style="max-width: 520px">
      <div class="panel-body">
        <el-form ref="formRef" :model="form" :rules="rules" label-position="top" @submit.prevent="submit">
          <el-form-item label="原密码" prop="old_password">
            <el-input v-model="form.old_password" type="password" show-password autocomplete="current-password" />
          </el-form-item>
          <el-form-item label="新密码" prop="new_password">
            <el-input v-model="form.new_password" type="password" show-password autocomplete="new-password" />
          </el-form-item>
          <el-form-item label="确认新密码" prop="confirm_password">
            <el-input v-model="form.confirm_password" type="password" show-password autocomplete="new-password" @keyup.enter="submit" />
          </el-form-item>
          <el-button type="primary" :loading="saving" @click="submit">
            <el-icon><Check /></el-icon>确认修改
          </el-button>
        </el-form>
      </div>
    </div>
  </div>
</template>
