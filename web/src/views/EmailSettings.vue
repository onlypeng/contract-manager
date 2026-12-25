<script setup>
import { firstFieldError } from "../validators";
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { api } from "../api";
import { usePermissions } from "../permissions";

const loading = ref(false);
const { can } = usePermissions();
const canManage = computed(() => can("email:manage"));
const saving = ref(false);
const testing = ref(false);
const testRecipient = ref("");
const hasPassword = ref(false);

const form = reactive({
  smtp_enabled: false,
  smtp_host: "",
  smtp_port: 25,
  smtp_user: "",
  smtp_password: "",
  smtp_from: "",
  reminder_recipients: "",
  use_tls: false,
});

async function load() {
  loading.value = true;
  try {
    const response = await api.get("/admin/email-settings");
    const settings = response.data.settings;
    Object.assign(form, {
      smtp_enabled: Boolean(settings.smtp_enabled),
      smtp_host: settings.smtp_host || "",
      smtp_port: settings.smtp_port || 25,
      smtp_user: settings.smtp_user || "",
      smtp_password: "",
      smtp_from: settings.smtp_from || "",
      reminder_recipients: settings.reminder_recipients || "",
      use_tls: Boolean(settings.use_tls),
    });
    hasPassword.value = Boolean(settings.has_password);
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

async function save() {
  const fieldError = firstFieldError(form);
  if (fieldError) { ElMessage.warning(fieldError); return; }
  saving.value = true;
  try {
    const response = await api.put("/admin/email-settings", { ...form });
    ElMessage.success(response.message);
    await load();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    saving.value = false;
  }
}

async function sendTest() {
  const fieldError = firstFieldError({ ...form, test_recipient: testRecipient.value });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  testing.value = true;
  try {
    const response = await api.post("/admin/email-settings/test", {
      ...form,
      test_recipient: testRecipient.value,
    });
    ElMessage.success(response.message);
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    testing.value = false;
  }
}

onMounted(load);
</script>

<template>
  <div v-loading="loading">
    <div class="page-heading">
      <div class="page-heading-main">
        <div class="page-heading-title">邮件设置</div>
        <div class="page-heading-sub">配置审批通知与到期提醒的邮件发送参数</div>
      </div>
      <div class="page-actions">
        <el-button v-if="canManage" :loading="testing" @click="sendTest"><el-icon><Promotion /></el-icon>发送测试邮件</el-button>
        <el-button v-if="canManage" type="primary" :loading="saving" @click="save"><el-icon><Check /></el-icon>保存</el-button>
      </div>
    </div>

    <el-row :gutter="14">
      <el-col :xs="24" :lg="15">
        <div class="panel">
          <div class="panel-head"><span class="panel-title"><el-icon><Message /></el-icon>SMTP 配置</span></div>
          <div class="panel-body">
            <el-form label-position="top">
              <el-form-item label="启用邮件提醒">
                <el-switch v-model="form.smtp_enabled" active-text="启用" inactive-text="停用" />
              </el-form-item>
              <el-row :gutter="14">
                <el-col :xs="24" :md="14">
                  <el-form-item label="SMTP 服务器">
                    <el-input v-model="form.smtp_host" placeholder="smtp.example.com" />
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="10">
                  <el-form-item label="端口">
                    <el-input-number v-model="form.smtp_port" :min="1" :max="65535" style="width: 100%" />
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="12">
                  <el-form-item label="账号">
                    <el-input v-model="form.smtp_user" placeholder="登录账号" />
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="12">
                  <el-form-item label="密码">
                    <el-input
                      v-model="form.smtp_password"
                      type="password"
                      show-password
                      :placeholder="hasPassword ? '已保存，留空表示不修改' : '登录密码或授权码'"
                    />
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="12">
                  <el-form-item label="发件人地址">
                    <el-input v-model="form.smtp_from" placeholder="contracts@example.com" />
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="12">
                  <el-form-item label="加密方式">
                    <el-switch v-model="form.use_tls" active-text="STARTTLS" inactive-text="明文" />
                  </el-form-item>
                </el-col>
                <el-col :span="24">
                  <el-form-item label="提醒收件人">
                    <el-input v-model="form.reminder_recipients" placeholder="多个地址用逗号分隔" />
                  </el-form-item>
                </el-col>
              </el-row>
            </el-form>
          </div>
        </div>
      </el-col>

      <el-col :xs="24" :lg="9">
        <div class="panel" style="margin-bottom: 14px">
          <div class="panel-head"><span class="panel-title"><el-icon><Promotion /></el-icon>测试发送</span></div>
          <div class="panel-body">
            <el-form label-position="top">
              <el-form-item label="测试收件人（留空则发送给提醒收件人）">
                <el-input v-model="testRecipient" placeholder="you@example.com" />
              </el-form-item>
            </el-form>
            <div class="tool-hint">测试会先保存当前表单内容，再使用该配置发送一封测试邮件。</div>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head"><span class="panel-title"><el-icon><InfoFilled /></el-icon>说明</span></div>
          <div class="panel-body tool-hint" style="line-height: 1.9">
            密码字段为只写：页面不会回显已保存的密码，留空即保持原值。<br />
            每日 09:00 会扫描 30 / 7 / 1 天内到期的合同，以及已通过但缺少盖章件的合同，并汇总发送提醒。
          </div>
        </div>
      </el-col>
    </el-row>
  </div>
</template>
