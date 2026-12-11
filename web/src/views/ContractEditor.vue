<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, session } from "../api";

const props = defineProps({
  external: { type: Boolean, default: false },
});

const route = useRoute();
const router = useRouter();
const formRef = ref();
const loading = ref(false);
const saving = ref(false);

const meta = computed(() => session.meta || {});
const types = computed(() => meta.value.dicts?.contract_type || []);
const currencies = computed(() => meta.value.dicts?.currency || []);
const groups = computed(() => (meta.value.groups || []).filter((g) => g.is_active));
const departments = computed(() => meta.value.departments || []);
const templates = computed(() => meta.value.templates || []);

const contractId = computed(() => (route.params.id ? Number(route.params.id) : null));
const isEdit = computed(() => Boolean(contractId.value));
const isExternal = computed(() => props.external && !isEdit.value);
const title = computed(() =>
  isEdit.value ? "编辑合同" : isExternal.value ? "外部合同登记" : "新建合同"
);

const form = reactive({
  title: "",
  contract_type: "",
  counterparty: "",
  amount: "",
  currency: "CNY",
  start_date: "",
  signed_date: "",
  end_date: "",
  department: "",
  group_name: "",
  template_id: "",
  remark: "",
  signer: "",
});

const files = reactive({ sealed_scan: null, attachment: null });
const originalLocation = ref("");

const rules = computed(() => ({
  title: [{ required: true, message: "请输入合同标题", trigger: "blur" }],
  contract_type: [{ required: true, message: "请选择合同类型", trigger: "change" }],
  counterparty: [{ required: true, message: "请输入相对方", trigger: "blur" }],
  ...(isExternal.value
    ? {
        signed_date: [{ required: true, message: "请选择签订日期", trigger: "change" }],
        end_date: [{ required: true, message: "请选择到期日期", trigger: "change" }],
      }
    : {}),
}));

async function load() {
  if (!contractId.value) {
    form.currency = meta.value.dicts?.currency?.find((c) => c.is_default)?.value || "CNY";
    form.department = session.user?.department || "";
    originalLocation.value = session.user?.original_location || "按账号默认位置自动指定";
    return;
  }
  loading.value = true;
  try {
    const response = await api.get(`/contracts/${contractId.value}`);
    const data = response.data;
    const contract = data.contract;
    Object.assign(form, {
      title: contract.title,
      contract_type: contract.contract_type,
      counterparty: contract.counterparty,
      amount: contract.amount ?? "",
      currency: contract.currency || "CNY",
      start_date: contract.start_date || "",
      signed_date: contract.signed_date || "",
      end_date: contract.end_date || "",
      department: contract.department || "",
      group_name: contract.group_name || "",
      template_id: contract.template_id ? String(contract.template_id) : "",
      remark: contract.remark || "",
      signer: contract.signer || "",
    });
    originalLocation.value = contract.original_location || "按账号默认位置自动指定";
    if (!data.permissions.can_edit) {
      ElMessage.warning("当前状态不可编辑，已切换为只读。");
    }
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

function onFile(kind, file) {
  files[kind] = file.raw || null;
  return false;
}

async function submit() {
  if (!formRef.value) return;
  try {
    await formRef.value.validate();
  } catch (error) {
    return;
  }
  saving.value = true;
  try {
    if (isExternal.value) {
      const payload = new FormData();
      Object.entries(form).forEach(([key, value]) => {
        if (value !== "" && value !== null) payload.append(key, value);
      });
      if (files.sealed_scan) payload.append("sealed_scan", files.sealed_scan);
      if (files.attachment) payload.append("attachment", files.attachment);
      const response = await api.upload("/contracts/external", payload);
      const warnings = response.data.warnings || [];
      ElMessage.success(response.message || "外部合同已登记。");
      warnings.forEach((item) => ElMessage.warning(item));
      router.replace(`/contracts/${response.data.id}`);
      return;
    }

    const payload = { ...form, template_id: form.template_id || null };
    if (isEdit.value) {
      const response = await api.put(`/contracts/${contractId.value}`, payload);
      ElMessage.success(response.message || "合同已更新。");
      router.replace(`/contracts/${contractId.value}`);
    } else {
      const response = await api.post("/contracts", payload);
      ElMessage.success(response.message || "合同已创建。");
      router.replace(`/contracts/${response.data.id}`);
    }
  } catch (error) {
    const detail = error.errors?.length ? error.errors.join("；") : error.message;
    ElMessage.error(detail);
  } finally {
    saving.value = false;
  }
}

onMounted(load);
</script>

<template>
  <div v-loading="loading">
    <div class="page-heading">
      <div>
        <h1 class="page-title">{{ title }}</h1>
        <div class="page-subtitle">
          <template v-if="isExternal">登记已在系统外签署完成的合同，上传盖章件后直接进入「已签署」</template>
          <template v-else-if="isEdit">修改合同基本信息，归档信息由账号自动指定</template>
          <template v-else>创建后进入草稿，可上传文件并提交审批</template>
        </div>
      </div>
      <div class="page-actions">
        <el-button @click="router.back()"><el-icon><Back /></el-icon>返回</el-button>
      </div>
    </div>

    <el-form ref="formRef" :model="form" :rules="rules" label-position="top">
      <div class="panel mb">
        <div class="panel-head"><span class="panel-title"><el-icon><Document /></el-icon>01 · 合同主体</span></div>
        <div class="panel-body">
          <el-row :gutter="16">
            <el-col :xs="24" :md="16">
              <el-form-item label="合同标题" prop="title">
                <el-input v-model="form.title" placeholder="例如：2026 年度云服务采购合同" />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="8">
              <el-form-item label="合同类型" prop="contract_type">
                <el-select v-model="form.contract_type" placeholder="请选择">
                  <el-option v-for="t in types" :key="t.value" :label="t.label" :value="t.value" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="12">
              <el-form-item label="相对方" prop="counterparty">
                <el-input v-model="form.counterparty" placeholder="对方公司或个人名称" />
              </el-form-item>
            </el-col>
            <el-col :xs="12" :md="6">
              <el-form-item label="金额">
                <el-input v-model="form.amount" placeholder="0.00">
                  <template #prefix>¥</template>
                </el-input>
              </el-form-item>
            </el-col>
            <el-col :xs="12" :md="6">
              <el-form-item label="币种">
                <el-select v-model="form.currency">
                  <el-option v-for="c in currencies" :key="c.value" :label="c.label" :value="c.value" />
                </el-select>
              </el-form-item>
            </el-col>
          </el-row>
        </div>
      </div>

      <div class="panel mb">
        <div class="panel-head"><span class="panel-title"><el-icon><Calendar /></el-icon>02 · 日期与归类</span></div>
        <div class="panel-body">
          <el-row :gutter="16">
            <el-col :xs="12" :md="6">
              <el-form-item label="开始日期">
                <el-date-picker v-model="form.start_date" type="date" value-format="YYYY-MM-DD" placeholder="选择日期" style="width: 100%" />
              </el-form-item>
            </el-col>
            <el-col :xs="12" :md="6">
              <el-form-item label="签订日期" :prop="isExternal ? 'signed_date' : undefined">
                <el-date-picker v-model="form.signed_date" type="date" value-format="YYYY-MM-DD" placeholder="选择日期" style="width: 100%" />
              </el-form-item>
            </el-col>
            <el-col :xs="12" :md="6">
              <el-form-item label="结束日期" :prop="isExternal ? 'end_date' : undefined">
                <el-date-picker v-model="form.end_date" type="date" value-format="YYYY-MM-DD" placeholder="选择日期" style="width: 100%" />
              </el-form-item>
            </el-col>
            <el-col :xs="12" :md="6">
              <el-form-item label="所属部门">
                <el-select v-model="form.department" filterable allow-create clearable placeholder="选择或输入部门">
                  <el-option v-for="d in departments" :key="d.id" :label="d.label" :value="d.name" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="12" :md="6">
              <el-form-item label="分组">
                <el-select v-model="form.group_name" clearable placeholder="不分组">
                  <el-option v-for="g in groups" :key="g.id" :label="g.name" :value="g.name" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col v-if="!isExternal" :xs="12" :md="6">
              <el-form-item label="合同模板">
                <el-select v-model="form.template_id" clearable placeholder="不使用模板">
                  <el-option v-for="t in templates" :key="t.id" :label="`${t.name}（${t.contract_type}）`" :value="String(t.id)" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col v-if="isExternal" :xs="12" :md="6">
              <el-form-item label="签署人">
                <el-input v-model="form.signer" :placeholder="session.user?.display_name" />
              </el-form-item>
            </el-col>
          </el-row>
        </div>
      </div>

      <div class="panel mb">
        <div class="panel-head"><span class="panel-title"><el-icon><Box /></el-icon>03 · 归档信息</span></div>
        <div class="panel-body">
          <el-row :gutter="16">
            <el-col :xs="24" :md="12">
              <el-form-item label="纸质原件存放位置">
                <div class="auto-location">
                  <el-icon><Files /></el-icon>
                  <div>
                    <div class="auto-location-value">{{ originalLocation }}</div>
                    <div class="tool-hint">由账号默认位置自动指定，不可手动修改；需要调整请联系管理员。</div>
                  </div>
                </div>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="12">
              <el-form-item label="备注">
                <el-input v-model="form.remark" placeholder="可选" />
              </el-form-item>
            </el-col>
          </el-row>

          <el-row v-if="isExternal" :gutter="16">
            <el-col :xs="24" :md="12">
              <el-form-item label="已盖章扫描件（PDF / JPG / PNG）">
                <el-upload :auto-upload="false" :limit="1" accept=".pdf,.jpg,.jpeg,.png" :on-change="(f) => onFile('sealed_scan', f)">
                  <el-button><el-icon><Upload /></el-icon>选择盖章件</el-button>
                  <template #tip>
                    <div class="tool-hint">上传后合同直接登记为「已签署」；未上传则进入「已通过（待上传盖章件）」。</div>
                  </template>
                </el-upload>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="12">
              <el-form-item label="其他附件">
                <el-upload :auto-upload="false" :limit="1" accept=".pdf,.jpg,.jpeg,.png" :on-change="(f) => onFile('attachment', f)">
                  <el-button><el-icon><Paperclip /></el-icon>选择附件</el-button>
                </el-upload>
              </el-form-item>
            </el-col>
          </el-row>
        </div>
      </div>

      <div class="form-actions">
        <el-button type="primary" :loading="saving" @click="submit">
          <el-icon><Check /></el-icon>{{ isEdit ? "保存修改" : isExternal ? "登记合同" : "创建合同" }}
        </el-button>
        <el-button @click="router.back()">取消</el-button>
      </div>
    </el-form>
  </div>
</template>

<style scoped>
.mb { margin-bottom: 14px; }
.form-actions { display: flex; gap: 10px; padding: 4px 0 20px; }
.auto-location {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  width: 100%;
  padding: 10px 12px;
  border: 1px dashed #c7d2fe;
  border-radius: 10px;
  background: #f8f9ff;
}
.auto-location .el-icon { color: var(--app-primary); font-size: 17px; margin-top: 2px; }
.auto-location-value { font-weight: 650; word-break: break-all; }
</style>
