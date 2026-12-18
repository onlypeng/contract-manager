<script setup>
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, session } from "../api";
import { tagGroupOptions, pruneTagsForGroup } from "../tagOptions";
import { isNonNegativeAmount, firstFieldError } from "../validators";

const props = defineProps({
  renew: { type: Boolean, default: false },
});
const router = useRouter();
const route = useRoute();
const formRef = ref();
const saving = ref(false);
const loading = ref(false);
const renewFromId = computed(() => (props.renew && route.params.id ? Number(route.params.id) : null));

const meta = computed(() => session.meta || {});
const types = computed(() => (meta.value.dicts?.contract_type || []).filter((t) => t.is_active !== false));
const currencies = computed(() => meta.value.dicts?.currency || []);
const pricingTypes = computed(() =>
  (meta.value.dicts?.pricing_type || []).filter((p) => p.is_active !== false)
);
const tagOptions = computed(() => meta.value.tags || []);
const attachmentRules = computed(() => ({
  extensions: ["pdf", "jpg", "jpeg", "png"],
  max_count: 20,
  max_size_mb: 20,
  accept: ".pdf,.jpg,.jpeg,.png",
  ...(meta.value.attachment_rules || {}),
}));
const attachmentExtText = computed(() =>
  (attachmentRules.value.extensions || []).map((ext) => ext.toUpperCase()).join(" / ")
);
const sealedRules = computed(() => ({
  extensions: ["pdf", "jpg", "jpeg", "png"],
  accept: ".pdf,.jpg,.jpeg,.png",
  ...(meta.value.sealed_scan_rules || {}),
}));
const sealedExtText = computed(() =>
  (sealedRules.value.extensions || []).map((ext) => ext.toUpperCase()).join(" / ")
);
// Tags follow the selected contract group; ungrouped tags remain universal.
const tagGroups = computed(() => tagGroupOptions(tagOptions.value, form.group_name));
const groups = computed(() => (meta.value.groups || []).filter((g) => g.is_active));
const counterparties = computed(() => meta.value.counterparties || []);
const departments = computed(() => meta.value.departments || []);

const form = reactive({
  title: "",
  contract_type: "",
  counterparty: "",
  amount: "",
  pricing_type: "fixed_total",
  unit_price: "",
  price_unit: "",
  currency: "CNY",
  start_date: "",
  signed_date: "",
  end_date: "",
  department: session.user?.department || "",
  group_name: "",
  signer: "",
  remark: "",
  tags: [],
});

watch(() => form.group_name, (next) => {
  form.tags = pruneTagsForGroup(form.tags, tagOptions.value, next);
});

// ---- Renewal helpers (reuse the original term when renewing) ---------------
function parseIso(value) {
  if (!value) return null;
  const d = new Date(`${value}T00:00:00`);
  return Number.isNaN(d.getTime()) ? null : d;
}
function fmtIso(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
async function loadRenewalSource() {
  loading.value = true;
  try {
    const response = await api.get(`/contracts/${renewFromId.value}`);
    const data = response.data;
    const source = data.contract;
    const end = parseIso(source.end_date);
    const newStart = end ? fmtIso(new Date(end.getTime() + 86400000)) : "";
    const start = parseIso(source.start_date);
    const span = start && end ? Math.round((end - start) / 86400000) : -1;
    const nextStart = parseIso(newStart);
    const newEnd = nextStart && span >= 0
      ? fmtIso(new Date(nextStart.getTime() + span * 86400000))
      : "";
    Object.assign(form, {
      title: `${source.title}（续签）`,
      contract_type: source.contract_type,
      counterparty: source.counterparty,
      amount: source.amount ?? "",
      pricing_type: source.pricing_type || "fixed_total",
      unit_price: source.unit_price ?? "",
      price_unit: source.price_unit || "",
      currency: source.currency || "CNY",
      start_date: newStart,
      signed_date: fmtIso(new Date()),
      end_date: newEnd,
      department: source.department || "",
      group_name: source.group_name || "",
      signer: source.signer || "",
      remark: source.remark || "",
      tags: [...(data.tags || data.waste_types || [])],
    });
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}
onMounted(() => {
  form.pricing_type = pricingTypes.value.find((p) => p.is_default)?.value || "fixed_total";
  if (props.renew && renewFromId.value) loadRenewalSource();
});

const scanFiles = ref([]);
const attachmentFiles = ref([]);

const rules = {
  title: [{ required: true, message: "请填写合同标题", trigger: "blur" }],
  contract_type: [{ required: true, message: "请选择合同类型", trigger: "change" }],
  counterparty: [{ required: true, message: "请填写相对方", trigger: "blur" }],
  signed_date: [{ required: true, message: "请选择签订日期", trigger: "change" }],
  end_date: [{ required: true, message: "请选择到期日期", trigger: "change" }],
};

function onScanChange(_file, fileList) {
  scanFiles.value = fileList.map((item) => item.raw).filter(Boolean);
}

function onScanRemove(_file, fileList) {
  scanFiles.value = fileList.map((item) => item.raw).filter(Boolean);
}

function onScanExceed() {
  ElMessage.warning("扫描件最多上传 9 个文件，请合并或分批上传。");
}

function onAttachmentChange(_file, fileList) {
  attachmentFiles.value = (fileList || []).map((item) => item.raw).filter(Boolean);
}

function onAttachmentExceed() {
  ElMessage.warning(`其他附件最多上传 ${attachmentRules.value.max_count} 个文件，请分批上传（可在数据字典调整上限）。`);
}

async function submit() {
  const fieldError = firstFieldError(form, {
    title: "合同标题", counterparty: "相对方", signer: "签署人", remark: "备注",
  });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (!formRef.value) return;
  if (!isNonNegativeAmount(form.amount)) {
    ElMessage.warning("金额必须是数字（最多两位小数），且不能为负数。");
    return;
  }
  if (!isNonNegativeAmount(form.unit_price)) {
    ElMessage.warning("单价必须是数字（最多两位小数），且不能为负数。");
    return;
  }
  if (form.pricing_type === "unit_price" && !(Number(form.unit_price) > 0)) {
    ElMessage.warning("按单价计费时，单价必须大于 0。");
    return;
  }
  try {
    await formRef.value.validate();
  } catch (error) {
    return;
  }
  if (!scanFiles.value.length) {
    ElMessage.error("请上传已签署的合同扫描件或照片（双方签字盖章）。");
    return;
  }
  saving.value = true;
  try {
    const payload = new FormData();
    Object.entries(form).forEach(([key, value]) => {
      if (Array.isArray(value)) {
        value.forEach((item) => payload.append(key, item));
      } else if (value !== "" && value !== null) {
        payload.append(key, value);
      }
    });
    scanFiles.value.forEach((file) => payload.append("sealed_scan", file));
    attachmentFiles.value.forEach((file) => payload.append("attachment", file));
    if (renewFromId.value) payload.append("renewed_from_id", renewFromId.value);
    const response = await api.upload("/contracts/signed", payload);
    const warnings = response.data.warnings || [];
    ElMessage.success(response.message || "已签订合同已录入。");
    warnings.forEach((item) => ElMessage.warning(item));
    router.replace(`/contracts/${response.data.id}`);
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <div>
    <div class="inline-note">功能区别说明 <HintTip content="与「外部合同登记」的区别：外部登记用于对方先盖章、需我方内部审批后才生效的合同；本功能用于双方均已签署完成、仅需补录归档管理的合同。" /></div>

    <el-form ref="formRef" :model="form" :rules="rules" label-position="top">
      <div class="panel mb">
        <div class="panel-head">
          <span class="panel-title"><el-icon><Document /></el-icon>01 · 基本信息</span>
        </div>
        <div class="panel-body">
          <el-row :gutter="16">
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="合同标题" prop="title">
                <el-input v-model="form.title" placeholder="例如：2026 年度技术服务合同" />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="合同类型" prop="contract_type">
                <el-select v-model="form.contract_type" filterable placeholder="请选择" style="width: 100%">
                  <el-option v-for="t in types" :key="t.value" :label="t.label" :value="t.value" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="相对方" prop="counterparty">
                <el-select
                  v-model="form.counterparty"
                  filterable
                  allow-create
                  clearable
                  default-first-option
                  placeholder="选择或输入相对方"
                  style="width: 100%"
                >
                  <el-option v-for="cp in counterparties" :key="cp.id" :label="cp.name" :value="cp.name" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="暂定金额">
                <el-input v-model="form.amount" placeholder="0.00">
                  <template #prefix>¥</template>
                </el-input>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="币种">
                <el-select v-model="form.currency" style="width: 100%">
                  <el-option v-for="c in currencies" :key="c.value" :label="c.label" :value="c.value" />
                </el-select>
              </el-form-item>
            </el-col>
          </el-row>
          <el-row :gutter="16">
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="计价方式">
                <el-select v-model="form.pricing_type" placeholder="请选择" style="width: 100%">
                  <el-option
                    v-for="p in pricingTypes"
                    :key="p.value"
                    :label="p.label"
                    :value="p.value"
                  />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item :label="form.pricing_type === 'unit_price' ? '单价（必填）' : '单价'">
                <el-input v-model="form.unit_price" placeholder="0.00">
                  <template #prefix>¥</template>
                </el-input>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="计价单位">
                <el-input v-model="form.price_unit" placeholder="如：吨 / 立方米" maxlength="20" />
              </el-form-item>
            </el-col>
          </el-row>
        </div>
      </div>

      <div class="panel mb">
        <div class="panel-head">
          <span class="panel-title"><el-icon><Calendar /></el-icon>02 · 签署日期与归类</span>
        </div>
        <div class="panel-body">
          <el-row :gutter="16">
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="签订日期" prop="signed_date">
                <el-date-picker
                  v-model="form.signed_date"
                  type="date"
                  value-format="YYYY-MM-DD"
                  placeholder="选择日期"
                  style="width: 100%"
                />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="开始日期">
                <el-date-picker
                  v-model="form.start_date"
                  type="date"
                  value-format="YYYY-MM-DD"
                  placeholder="选填"
                  style="width: 100%"
                />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="到期日期" prop="end_date">
                <el-date-picker
                  v-model="form.end_date"
                  type="date"
                  value-format="YYYY-MM-DD"
                  placeholder="选择日期"
                  style="width: 100%"
                />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="所属部门">
                <el-select v-model="form.department" filterable allow-create clearable placeholder="选择或输入部门" style="width: 100%">
                  <el-option v-for="d in departments" :key="d.id" :label="d.label" :value="d.name" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="分组">
                <el-select v-model="form.group_name" clearable placeholder="不分组" style="width: 100%">
                  <el-option v-for="g in groups" :key="g.id" :label="g.name" :value="g.name" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="8">
              <el-form-item label="签署人">
                <el-input v-model="form.signer" :placeholder="session.user?.display_name || '默认当前用户'" />
              </el-form-item>
            </el-col>
            <el-col :span="24">
              <el-form-item>
                <template #label>
                  合同标签
                  <HintTip content="给合同打标签（可多选），选择分组后只显示该分组的标签（未分组标签仍可选）；标签在「分组与标签 → 标签管理」中维护。" />
                </template>
                <el-select
                  v-model="form.tags"
                  multiple
                  collapse-tags
                  collapse-tags-tooltip
                  clearable
                  placeholder="可多选，请先到「标签管理」创建标签"
                  style="width: 100%"
                >
                  <el-option-group
                    v-for="grp in tagGroups"
                    :key="grp.name || '__none__'"
                    :label="grp.name || '未分组'"
                  >
                    <el-option
                      v-for="w in grp.tags"
                      :key="w.value"
                      :label="w.label"
                      :value="w.value"
                      :disabled="w.is_active === false"
                    />
                  </el-option-group>
                </el-select>
              </el-form-item>
              <el-form-item label="备注">
                <el-input v-model="form.remark" placeholder="可选，例如：纸质原件存档位置、补充说明" />
              </el-form-item>
            </el-col>
          </el-row>
        </div>
      </div>

      <div class="panel mb">
        <div class="panel-head">
          <span class="panel-title"><el-icon><Paperclip /></el-icon>03 · 已签署合同扫描件</span>
        </div>
        <div class="panel-body">
          <el-row :gutter="16">
            <el-col :xs="24" :md="14">
              <el-form-item label="已签署合同扫描件 / 照片（必填，可多页）">
                <el-upload
                  :auto-upload="false"
                  multiple
                  :limit="9"
                  :accept="sealedRules.accept"
                  :on-change="onScanChange"
                  :on-remove="onScanRemove"
                  :on-exceed="onScanExceed"
                >
                  <el-button><el-icon><Upload /></el-icon>选择扫描件或照片</el-button>
                  <template #tip>
                    <div class="tool-hint">
                      支持 {{ sealedExtText }}，可一次选择多张（最多 9 个）；第 1 个为主合同，其余按顺序记为「第 N 页」。格式可在数据字典「合同文件上传类型」调整。
                    </div>
                  </template>
                </el-upload>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="10">
              <el-form-item label="其他附件">
                <el-upload
                  :auto-upload="false"
                  multiple
                  :limit="attachmentRules.max_count"
                  :accept="attachmentRules.accept"
                  :on-change="onAttachmentChange"
                  :on-remove="onAttachmentChange"
                  :on-exceed="onAttachmentExceed"
                >
                  <el-button><el-icon><FolderOpened /></el-icon>选择附件</el-button>
                  <template #tip>
                    <div class="tool-hint">支持 {{ attachmentExtText }}；单文件 ≤ {{ attachmentRules.max_size_mb }}MB，最多 {{ attachmentRules.max_count }} 个；每个附件独立保存。</div>
                  </template>
                </el-upload>
              </el-form-item>
            </el-col>
          </el-row>
        </div>
      </div>

      <div class="form-actions">
        <el-button type="primary" :loading="saving" @click="submit">
          <el-icon><Check /></el-icon>保存并查看
        </el-button>
        <el-button @click="router.back()">取消</el-button>
      </div>
    </el-form>
  </div>
</template>

<style scoped>
.mb { margin-bottom: 14px; }
.form-actions { display: flex; gap: 10px; padding: 4px 0 24px; }
</style>
