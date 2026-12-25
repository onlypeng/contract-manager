<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, loadBootstrap, previewUrl } from "../api";
import { usePermissions } from "../permissions";
import { firstFieldError } from "../validators";

const loading = ref(false);
const saving = ref(false);
const fields = ref([]);
const form = reactive({});
const { can } = usePermissions();
const canManage = computed(() => can("company:manage"));
const hasSeal = ref(false);
const sealUploading = ref(false);
const sealUrl = ref("");
const sealUploadPercent = ref(0);
// Literal braces must not be written inside an interpolation.
const companyVarExample = "{{本公司名称}}";

async function loadSealPreview() {
  sealUrl.value = "";
  if (!hasSeal.value || !canManage.value) return;
  try {
    // 票据化真实 URL，直接作为 img src，不再使用 blob:。
    sealUrl.value = await previewUrl("/settings/company/seal", "s:seal");
  } catch (error) {
    // Preview is best-effort; the form still works without it.
  }
}

const hints = {
  company_name: "会填入模板的「本公司名称」变量",
  company_credit_code: "填入「本公司统一社会信用代码」",
  company_address: "填入「本公司地址」",
  company_legal_person: "填入「本公司法定代表人」",
  company_phone: "填入「本公司电话」",
  company_email: "填入「本公司邮箱」",
  company_bank_name: "填入「本公司开户行」；也是默认收款行",
  company_bank_account: "填入「本公司银行账号」",
};

async function load() {
  loading.value = true;
  try {
    const response = await api.get("/settings/company");
    fields.value = response.data.fields || [];
    hasSeal.value = Boolean(response.data.has_seal);
    Object.entries(response.data.company || {}).forEach(([key, value]) => {
      form[key] = value || "";
    });
    await loadSealPreview();
  } catch (error) {
    ElMessage.error(error.message || "读取公司信息失败。");
  } finally {
    loading.value = false;
  }
}

async function save() {
  if (!form.company_name?.trim()) {
    ElMessage.warning("请先填写公司名称。");
    return;
  }
  const fieldError = firstFieldError(form);
  if (fieldError) {
    ElMessage.warning(fieldError);
    return;
  }
  saving.value = true;
  try {
    const response = await api.put("/settings/company", { ...form });
    Object.assign(form, response.data.company || {});
    ElMessage.success(response.message || "已保存。");
    await loadBootstrap(true);
  } catch (error) {
    ElMessage.error(error.message || "保存失败。");
  } finally {
    saving.value = false;
  }
}

async function onSealChange(uploadFile) {
  const raw = uploadFile?.raw;
  if (!raw) return;
  const okType =
    ["image/png", "image/jpeg"].includes(raw.type) ||
    /\.(png|jpe?g)$/i.test(raw.name || "");
  if (!okType) {
    ElMessage.warning("电子印章仅支持 PNG / JPG 图片。");
    return;
  }
  if (raw.size > 2 * 1024 * 1024) {
    ElMessage.warning("印章图片不能超过 2MB。");
    return;
  }
  sealUploading.value = true;
  sealUploadPercent.value = 0;
  try {
    const formData = new FormData();
    formData.append("file", raw);
    const response = await api.uploadWithProgress(
      "/settings/company/seal", formData, (p) => { sealUploadPercent.value = p; }
    );
    hasSeal.value = true;
    await loadSealPreview();
    ElMessage.success(response.message || "电子印章已保存。");
    await loadBootstrap(true);
  } catch (error) {
    ElMessage.error(error.message || "上传电子印章失败。");
  } finally {
    sealUploading.value = false;
    sealUploadPercent.value = 0;
  }
}

async function removeSeal() {
  try {
    await ElMessageBox.confirm(
      "确定移除本公司电子印章吗？移除后合同 PDF 将不再自动盖章。",
      "移除电子印章",
      { type: "warning", confirmButtonText: "移除", cancelButtonText: "取消" }
    );
  } catch (error) {
    return;
  }
  try {
    await api.del("/settings/company/seal");
    hasSeal.value = false;
    sealUrl.value = "";
    ElMessage.success("电子印章已移除。");
    await loadBootstrap(true);
  } catch (error) {
    ElMessage.error(error.message || "移除失败。");
  }
}

onMounted(load);
</script>

<template>
  <div v-loading="loading">
    <div class="page-heading">
      <div class="page-heading-main">
        <div class="page-heading-title">公司信息</div>
        <div class="page-heading-sub">维护公司主体信息、电子签章与开票资料</div>
      </div>
      <div class="page-actions">
        <el-button v-if="canManage" type="primary" :loading="saving" @click="save">
          保存
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="!canManage"
      type="info"
      :closable="false"
      show-icon
      title="只有管理员可以修改公司信息，其他角色可查看当前配置"
      style="margin-bottom: 14px"
    />

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><OfficeBuilding /></el-icon>主体资料</span>
        <span class="tool-hint">填写后自动用于 {{ companyVarExample }} 等固定变量</span>
      </div>
      <div class="panel-body">
        <el-form label-position="top" :disabled="!canManage">
          <el-row :gutter="16">
            <el-col v-for="field in fields" :key="field.key" :xs="24" :md="12">
              <el-form-item :label="field.label" :required="field.key === 'company_name'">
                <el-input v-model="form[field.key]" :placeholder="`请输入${field.label}`" clearable />
                <div v-if="hints[field.key]" class="tool-hint">{{ hints[field.key] }}</div>
              </el-form-item>
            </el-col>
          </el-row>
        </el-form>
        <div class="note-box">
          固定变量说明 <HintTip content="公司信息作为固定变量参与模板填充；相对方信息（名称、地址、开户行等）在「相对方管理」维护，选择相对方后自动带入。" />
        </div>
      </div>
    </div>

    <div class="panel" style="margin-top: 14px">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Stamp /></el-icon>电子印章</span>
        <span class="tool-hint">盖章件自动加盖 <HintTip content="上传后，合同 PDF 预览、打印、下载和归档正文可在落款「甲方（盖章）」处自动加盖。" /></span>
      </div>
      <div class="panel-body">
        <div class="seal-row">
          <div class="seal-preview">
            <img v-if="hasSeal && canManage && sealUrl" :src="sealUrl" alt="本公司电子印章" />
            <div v-else class="seal-empty">{{ hasSeal ? "已上传（仅管理员可查看）" : "尚未上传" }}</div>
          </div>
          <div class="seal-main">
            <div v-if="canManage" class="seal-actions">
              <el-upload
                :auto-upload="false"
                :show-file-list="false"
                accept="image/png,image/jpeg"
                :disabled="sealUploading"
                :on-change="onSealChange"
              >
                <el-button type="primary" :loading="sealUploading">
                  <el-icon><Upload /></el-icon>{{ hasSeal ? "更换印章" : "上传印章" }}
                </el-button>
              </el-upload>
              <el-button v-if="hasSeal" type="danger" plain @click="removeSeal">移除</el-button>
            </div>
            <div v-if="sealUploading && sealUploadPercent > 0" class="seal-progress">
              <div class="tool-hint">印章上传中 {{ sealUploadPercent }}%</div>
              <el-progress :percentage="sealUploadPercent" :stroke-width="14" :text-inside="true" />
            </div>
            <div class="seal-tips">
              <div>· 建议使用透明背景 PNG 红章，尺寸约 400×400px，不超过 2MB。</div>
              <div>· JPG / 白底图片会自动去除白色背景并裁掉空白边距。</div>
              <div>· 盖章位置自动匹配正文落款的「甲方（盖章）」；若未识别则盖在末页左下角。</div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.seal-progress { margin: 8px 0; }
.note-box {
  margin-top: 4px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #fff8ec;
  border: 1px solid #ffe4b8;
  color: #92610a;
  font-size: 12.5px;
  line-height: 1.7;
}
.seal-row { display: flex; align-items: flex-start; gap: 18px; flex-wrap: wrap; }
.seal-preview {
  width: 150px;
  height: 150px;
  border: 1px dashed #cbd5e1;
  border-radius: 10px;
  background: #f8fafc;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  flex: 0 0 auto;
}
.seal-preview img { max-width: 100%; max-height: 100%; object-fit: contain; }
.seal-empty { color: #94a3b8; font-size: 12.5px; }
.seal-main { min-width: 0; flex: 1 1 260px; }
.seal-actions { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.seal-tips { font-size: 12px; color: #64748b; line-height: 1.8; }
</style>
