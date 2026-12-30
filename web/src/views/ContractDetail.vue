<script setup>
import { firstFieldError } from "../validators";
import { computed, onMounted, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  api, downloadProtected, openPreview, previewUrl, session,
} from "../api";
import { useViewport } from "../viewport";
import { isUnitOnlyMode, pricingDirection } from "../pricing";
import { useRowBusy, useDataRefresh } from "../asyncTable";
import DataTable from "../components/DataTable.vue";
import ContractOwnership from "../components/ContractOwnership.vue";
import FileNameEdit from "../components/FileNameEdit.vue";

const route = useRoute();
const router = useRouter();
const { isMobile } = useViewport();
const loading = ref(false);
const detail = ref(null);
const activeTab = ref("overview");
const subFileTab = ref("files");
const subPaymentTab = ref("payments");
const subApprovalTab = ref("approval");

const uploadOpen = ref(false);
const managerOpen = ref(false);
const scopeEditOpen = ref(false);
const scopeSaving = ref(false);
const scopeManagers = ref([]);
const signOpen = ref(false);
const terminateOpen = ref(false);
const deleteOpen = ref(false);
const busy = ref(false);
const { isBusy, run: runRow } = useRowBusy();

const uploadForm = reactive({ file_category: "attachment", file_type: "main", remark: "" });
const uploadFiles = ref([]);
const uploadRef = ref(null);
const uploadPercent = ref(0);          // 附件上传进度 0..100
const supplementUploadPercent = ref(0); // 补充协议附件上传进度 0..100

// 图片预览弹窗（图片用弹窗，PDF/Office 用新标签页）
const imagePreview = reactive({ open: false, url: "", title: "", loading: false });
const DEFAULT_ATTACHMENT_RULES = {
  extensions: ["pdf", "jpg", "jpeg", "png"],
  max_count: 20,
  max_size_mb: 20,
  max_size_bytes: 20 * 1024 * 1024,
  accept: ".pdf,.jpg,.jpeg,.png",
};
const attachmentRules = computed(() => ({
  ...DEFAULT_ATTACHMENT_RULES,
  ...(session.meta?.attachment_rules || {}),
}));
const attachmentExtText = computed(() =>
  (attachmentRules.value.extensions || []).map((ext) => ext.toUpperCase()).join(" / ")
);
const managerForm = reactive({
  mode: "create",           // create | edit
  rowId: null,
  targetType: "user",       // user | department | position
  targetLabel: "",
  username: "",
  department_id: null,
  position_id: null,
  view: true,
  edit: true,
  files: true,
  delete: false,
});
const managerDialogTitle = computed(() =>
  managerForm.mode === "edit" ? "调整管理人权限" : "添加合同管理人"
);
const managerFormFlags = computed({
  get() {
    const list = [];
    if (managerForm.view) list.push("view");
    if (managerForm.edit) list.push("edit");
    if (managerForm.files) list.push("files");
    if (managerForm.delete) list.push("delete");
    return list;
  },
  set(list) {
    const selected = Array.isArray(list) ? list : [];
    const hasOther = selected.some((key) => ["edit", "files", "delete"].includes(key));
    managerForm.view = selected.includes("view") || hasOther;
    managerForm.edit = selected.includes("edit");
    managerForm.files = selected.includes("files");
    managerForm.delete = selected.includes("delete");
  },
});
const signForm = reactive({ signed_date: "", signer: "" });
const terminateForm = reactive({ reason: "" });
const deleteForm = reactive({ reason: "" });

const payments = ref([]);
const paymentSummary = ref(null);
const paymentPermission = ref(false);
const paymentCurrency = ref("CNY");

const paymentOpen = ref(false);
const paymentMode = ref("create");
const paymentForm = reactive({
  id: null, direction: "receivable", stage: "", due_date: "",
  amount: null, method: "", note: "",
});

const settleOpen = ref(false);
const settleForm = reactive({
  id: null, label: "", remaining: 0, amount: null, paid_date: "",
});

// ---- 补充协议 ----
const supplements = ref([]);
const supplementSummary = ref(null);
const supplementCurrency = ref("CNY");
const supplementPermission = ref(false);
const supplementTypes = ref([]);
const supplementStatuses = ref([]);
const supplementOpen = ref(false);
const supplementMode = ref("create");
const supplementForm = reactive({
  id: null, supplement_no: "", title: "", supp_type: "amount",
  signed_date: "", effective_date: "", amount_delta: null,
  new_end_date: "", reason: "", note: "", status: "effective",
});
const supplementFileTarget = ref(null);
const supplementFileInput = ref(null);

const contractId = computed(() => Number(route.params.id));
const contract = computed(() => detail.value?.contract || {});
const permissions = computed(() => detail.value?.permissions || {});
const nodes = computed(() => detail.value?.nodes || []);
const files = computed(() => detail.value?.files || []);
const managers = computed(() => detail.value?.managers || []);
const logs = computed(() => detail.value?.logs || []);
const instance = computed(() => detail.value?.instance || null);
const notifyRecipients = computed(() => detail.value?.notify_recipients || []);
const counterpartyProfile = computed(() => detail.value?.counterparty_profile || null);

const statusMap = computed(() =>
  Object.fromEntries((session.meta?.statuses || []).map((item) => [item.value, item.label]))
);
const pricingLabel = computed(() => {
  const code = contract.value?.pricing_type || "fixed_total";
  return (session.meta?.dicts?.pricing_type || []).find((p) => p.value === code)?.label || "付款";
});
const pricingDir = computed(() =>
  pricingDirection(contract.value?.pricing_type || "fixed_total")
);
const feeItems = computed(() => detail.value?.fee_items || []);
function isMarketFee(row) {
  return (row?.pricing_basis || "fixed") === "market";
}
function feeBasisLabel(row) {
  const code = row?.pricing_basis || "fixed";
  const found = (session.meta?.dicts?.fee_pricing_basis || []).find((b) => b.value === code);
  if (found) return found.label;
  return code === "market" ? "交易时市场行情价" : "固定单价";
}
const statusTag = {
  draft: "info",
  approving: "warning",
  approved: "primary",
  signed: "success",
  archived: "info",
  terminated: "danger",
};

const categoryLabel = { draft: "正文草稿", attachment: "普通附件", sealed_scan: "已盖章扫描件" };

const sealedRules = computed(() => ({
  extensions: ["pdf", "jpg", "jpeg", "png"],
  accept: ".pdf,.jpg,.jpeg,.png",
  ...(session.meta?.sealed_scan_rules || {}),
}));
const sealedExtText = computed(() =>
  (sealedRules.value.extensions || []).map((ext) => ext.toUpperCase()).join(" / ")
);

function fileTypeLabel(type) {
  if (!type) return "-";
  if (type === "main") return "主合同";
  if (type === "annex") return "盖章页";
  if (type === "supplement") return "补充协议";
  const page = /^page(\d+)$/.exec(type);
  if (page) return `第 ${page[1]} 页`;
  return type;
}
const resultLabel = { pending: "待处理", approved: "已通过", rejected: "已退回", transferred: "已转交" };
const resultTag = { approved: "success", rejected: "danger", transferred: "info", pending: "warning" };

const sealedCount = computed(() => files.value.filter((f) => f.file_category === "sealed_scan").length);

const sealedFiles = computed(() => files.value.filter((f) => f.file_category === "sealed_scan"));

const currentApprovalNode = computed(() => {
  if (!instance.value || instance.value.status !== "pending") return null;
  return nodes.value.find((n) => n.result === "pending") || null;
});
const missingSealedHint = computed(() =>
  Boolean(detail.value && !detail.value.has_sealed && ["approving", "approved"].includes(contract.value.status))
);
const ownerSummary = computed(() =>
  detail.value?.owner_name || (managers.value.length ? managers.value.map(managerLabel).join("、") : "")
);

// ---- 正文版本 ----
const bodyVersions = ref([]);
const bodyFrozenId = ref(null);

async function loadBodyVersions() {
  try {
    const response = await api.get(`/contracts/${contractId.value}/body-versions`);
    bodyVersions.value = response.data.items || [];
    bodyFrozenId.value = response.data.frozen_id || null;
  } catch (error) {
    // Non-critical: an older deployment may not expose this endpoint.
  }
}

async function viewBodyVersion(fileId) {
  try {
    await openPreview(
      `/contracts/${contractId.value}/body-versions/${fileId}/view`,
      `b:${contractId.value}:${fileId}`
    );
  } catch (error) {
    ElMessage.error(error.message || "打开正文失败。");
  }
}

function downloadBodyVersion(row) {
  downloadProtected(`/contracts/${contractId.value}/files/${row.id}`, `f:${contractId.value}:${row.id}`);
}

async function load({ silent = false } = {}) {
  if (!silent) loading.value = true;
  try {
    const response = await api.get(`/contracts/${contractId.value}`);
    detail.value = response.data;
    signForm.signed_date = response.data.contract.signed_date || "";
    signForm.signer = response.data.contract.signer || session.user?.display_name || "";
    await Promise.all([loadPayments(), loadSupplements(), loadBodyVersions()]);
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    if (!silent) loading.value = false;
  }
}

async function loadPayments() {
  try {
    const response = await api.get(`/contracts/${contractId.value}/payments`);
    payments.value = response.data.items;
    paymentSummary.value = response.data.summary;
    paymentPermission.value = Boolean(response.data.permissions?.can_edit_payments);
    paymentCurrency.value = response.data.currency || "CNY";
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function loadSupplements() {
  try {
    const response = await api.get(`/contracts/${contractId.value}/supplements`);
    supplements.value = response.data.items;
    supplementSummary.value = response.data.summary;
    supplementCurrency.value = response.data.currency || "CNY";
    supplementPermission.value = Boolean(response.data.permissions?.can_edit);
    supplementTypes.value = response.data.types || [];
    supplementStatuses.value = response.data.statuses || [];
  } catch (error) {
    ElMessage.error(error.message);
  }
}

const supplementTypeLabel = { amount: "金额变更", term: "期限变更", scope: "内容变更", other: "其他约定" };
const supplementTypeTag = { amount: "primary", term: "warning", scope: "info", other: "info" };
const supplementStatusTag = { effective: "success", draft: "info" };
const supplementDeltaClass = (value) => (Number(value) > 0 ? "delta-up" : Number(value) < 0 ? "delta-down" : "");

function supplementMoney(value) {
  return `${Number(value || 0).toLocaleString("zh-CN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })} ${supplementCurrency.value}`;
}

function openSupplementCreate() {
  supplementMode.value = "create";
  Object.assign(supplementForm, {
    id: null, supplement_no: "", title: "", supp_type: "amount",
    signed_date: todayIso(), effective_date: "", amount_delta: null,
    new_end_date: "", reason: "", note: "", status: "effective",
  });
  supplementOpen.value = true;
}

function openSupplementEdit(row) {
  supplementMode.value = "edit";
  Object.assign(supplementForm, {
    id: row.id, supplement_no: row.supplement_no, title: row.title,
    supp_type: row.supp_type, signed_date: row.signed_date || "",
    effective_date: row.effective_date || "", amount_delta: row.amount_delta,
    new_end_date: row.new_end_date || "", reason: row.reason || "",
    note: row.note || "", status: row.status,
  });
  supplementOpen.value = true;
}

async function saveSupplement() {
  const fieldError = firstFieldError(supplementForm, {
    supplement_no: "补充协议编号", title: "补充协议名称",
    amount_delta: "金额变动", reason: "变更原因", note: "备注",
  });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (supplementForm.effective_date && supplementForm.new_end_date
      && supplementForm.new_end_date < supplementForm.effective_date) {
    ElMessage.warning("变更后到期日不能早于生效日期。"); return;
  }
  if (!supplementForm.supplement_no || !supplementForm.title) {
    ElMessage.warning("请填写补充协议编号和名称。");
    return;
  }
  const payload = {
    supplement_no: supplementForm.supplement_no,
    title: supplementForm.title,
    supp_type: supplementForm.supp_type,
    signed_date: supplementForm.signed_date || "",
    effective_date: supplementForm.effective_date || "",
    amount_delta: supplementForm.amount_delta == null ? 0 : Number(supplementForm.amount_delta),
    new_end_date: supplementForm.new_end_date || "",
    reason: supplementForm.reason || "",
    note: supplementForm.note || "",
    status: supplementForm.status,
  };
  busy.value = true;
  try {
    const response = supplementMode.value === "create"
      ? await api.post(`/contracts/${contractId.value}/supplements`, payload)
      : await api.put(`/supplements/${supplementForm.id}`, payload);
    ElMessage.success(response.message);
    supplementOpen.value = false;
    await loadSupplements();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

async function deleteSupplement(row) {
  try {
    await ElMessageBox.confirm(
      `确认删除补充协议「${row.title}」？已应用到主合同的协议不可删除。`,
      "删除补充协议", { type: "warning" }
    );
  } catch (error) {
    return;
  }
  await runRow(row, "remove", async () => {
    try {
      const response = await api.del(`/supplements/${row.id}`);
      ElMessage.success(response.message);
      await loadSupplements();
    } catch (error) {
      if (error?.message) ElMessage.error(error.message);
    }
  });
}

async function applySupplement(row) {
  try {
    await ElMessageBox.confirm(
      `应用后「${row.title}」的金额变动（${row.delta_text}）${
        row.new_end_date ? `与到期日变更（${row.new_end_date}）` : ""
      }将写入主合同，且不可重复应用。确认继续？`,
      "应用补充协议", { type: "warning" }
    );
  } catch (error) {
    return;
  }
  await runRow(row, "apply", async () => {
    try {
      const response = await api.post(`/supplements/${row.id}/apply`, {});
      ElMessage.success(response.message);
      await load({ silent: true });
    } catch (error) {
      if (error?.message) ElMessage.error(error.message);
    }
  });
}

function pickSupplementFile(row) {
  supplementFileTarget.value = row;
  if (supplementFileInput.value) supplementFileInput.value.value = "";
  supplementFileInput.value?.click();
}

async function onSupplementFilePicked(event) {
  const file = event.target.files?.[0];
  const row = supplementFileTarget.value;
  if (!file || !row) return;
  const form = new FormData();
  form.append("file", file);
  supplementFileTarget.value = null;
  supplementUploadPercent.value = 0;
  await runRow(row, "upload", async () => {
    try {
      const response = await api.uploadWithProgress(
        `/contracts/${contractId.value}/supplements/${row.id}/attachment`,
        form,
        (p) => { supplementUploadPercent.value = p; }
      );
      ElMessage.success(response.message);
      await loadSupplements();
    } catch (error) {
      ElMessage.error(error.message);
    } finally {
      supplementUploadPercent.value = 0;
    }
  });
}

function downloadSupplementFile(row) {
  if (row.attachment?.id) {
    downloadProtected(
      `/contracts/${contractId.value}/files/${row.attachment.id}`,
      `f:${contractId.value}:${row.attachment.id}`
    );
  }
}

// Online preview: images open in an in-page dialog; PDF / DOCX / XLSX / PPTX
// open in a new tab using a real signed http(s) URL (no blob:). Text files are
// treated like documents. Other formats only download.
const PREVIEWABLE_EXTS = new Set([
  "pdf", "png", "jpg", "jpeg", "gif", "webp", "bmp", "txt", "csv",
  "docx", "xlsx", "pptx",
]);
const IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "gif", "webp", "bmp"]);
function fileExt(name) {
  const text = String(name || "");
  const dot = text.lastIndexOf(".");
  return dot >= 0 ? text.slice(dot + 1).toLowerCase() : "";
}
function canPreviewName(name) {
  return PREVIEWABLE_EXTS.has(fileExt(name));
}
function isImageName(name) {
  return IMAGE_EXTS.has(fileExt(name));
}
async function viewFile(row) {
  const path = `/contracts/${contractId.value}/files/${row.id}/view`;
  const res = `f:${contractId.value}:${row.id}`;
  if (isImageName(row.original_name)) {
    // 图片用弹窗查看，img src 直接指向票据化真实 URL。
    imagePreview.open = true;
    imagePreview.loading = true;
    imagePreview.title = row.original_name || "图片预览";
    imagePreview.url = "";
    try {
      imagePreview.url = await previewUrl(path, res);
    } catch (error) {
      imagePreview.open = false;
      ElMessage.error(error.message || "打开图片失败。");
    } finally {
      imagePreview.loading = false;
    }
    return;
  }
  // PDF / Office / 文本：新标签页打开真实 URL。
  try {
    await openPreview(path, res);
  } catch (error) {
    ElMessage.error(error.message || "打开文件失败。");
  }
}
async function viewSupplementFile(row) {
  if (!row.attachment?.id) return;
  await viewFile({ id: row.attachment.id, original_name: row.attachment.original_name });
}

const paymentStatusTag = { planned: "info", partial: "warning", overdue: "danger", paid: "success" };
const directionLabel = { receivable: "应收", payable: "应付" };
const summaryBuckets = computed(() => {
  const summary = paymentSummary.value;
  return summary ? [summary.receivable, summary.payable] : [];
});

function moneyText(value) {
  return `${Number(value || 0).toLocaleString("zh-CN", {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  })} ${paymentCurrency.value}`;
}

function todayIso() {
  return new Date().toLocaleDateString("sv-SE");
}

function openPaymentCreate(direction = "receivable") {
  paymentMode.value = "create";
  Object.assign(paymentForm, {
    id: null,
    direction,
    stage: "",
    due_date: "",
    amount: null,
    method: "",
    note: "",
  });
  paymentOpen.value = true;
}

function openPaymentEdit(row) {
  paymentMode.value = "edit";
  Object.assign(paymentForm, {
    id: row.id,
    direction: row.direction,
    stage: row.stage || "",
    due_date: row.due_date || "",
    amount: row.amount,
    method: row.method || "",
    note: row.note || "",
  });
  paymentOpen.value = true;
}

async function savePayment() {
  const fieldError = firstFieldError(paymentForm, {
    amount: "计划金额", stage: "阶段", method: "收付方式",
    note: "备注", due_date: "计划日期",
  });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (!paymentForm.amount || Number(paymentForm.amount) <= 0) {
    ElMessage.warning("请填写大于 0 的计划金额");
    return;
  }
  const payload = {
    direction: paymentForm.direction,
    stage: paymentForm.stage,
    due_date: paymentForm.due_date || "",
    amount: Number(paymentForm.amount),
    method: paymentForm.method,
    note: paymentForm.note,
  };
  busy.value = true;
  try {
    const response = paymentMode.value === "create"
      ? await api.post(`/contracts/${contractId.value}/payments`, payload)
      : await api.put(`/payments/${paymentForm.id}`, payload);
    ElMessage.success(response.message);
    paymentOpen.value = false;
    await loadPayments();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

async function deletePayment(row) {
  try {
    await ElMessageBox.confirm(
      `删除「${row.stage || directionLabel[row.direction] || "该期"}」计划后不可恢复，确定继续？`,
      "删除收付款计划",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  await runRow(row, "remove", async () => {
    try {
      const response = await api.del(`/payments/${row.id}`);
      ElMessage.success(response.message);
      await loadPayments();
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

function openSettle(row) {
  settleForm.id = row.id;
  settleForm.label = `${directionLabel[row.direction] || ""}${row.stage ? " · " + row.stage : ""}`;
  settleForm.remaining = row.outstanding;
  settleForm.amount = row.outstanding;
  settleForm.paid_date = todayIso();
  settleOpen.value = true;
}

async function doSettle() {
  const fieldError = firstFieldError(settleForm, {
    amount: "本次收付金额", paid_date: "收付日期",
  });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (!settleForm.amount || Number(settleForm.amount) <= 0) {
    ElMessage.warning("请填写大于 0 的本次金额");
    return;
  }
  busy.value = true;
  try {
    const response = await api.post(`/payments/${settleForm.id}/settle`, {
      amount: Number(settleForm.amount),
      paid_date: settleForm.paid_date || todayIso(),
    });
    ElMessage.success(response.message);
    settleOpen.value = false;
    await loadPayments();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

async function resetPayment(row) {
  try {
    await ElMessageBox.confirm(
      `清除「${row.stage || "该期"}」已登记的 ${moneyText(row.paid_amount)}，计划金额保持不变。确定继续？`,
      "清除收付记录",
      { confirmButtonText: "清除", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  await runRow(row, "reset", async () => {
    try {
      const response = await api.post(`/payments/${row.id}/reset`, {});
      ElMessage.success(response.message);
      await loadPayments();
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

async function runAction(path, payload, successMessage, method = "post") {
  busy.value = true;
  try {
    const response = method === "put"
      ? await api.put(path, payload)
      : await api.post(path, payload);
    ElMessage.success(response.message || successMessage);
    await load();
    return true;
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
    return false;
  } finally {
    busy.value = false;
  }
}

async function submitApproval() {
  const external = detail.value?.contract?.source === "external";
  const hint = external
    ? "提交后将进入外部合同审批流程（业务复核 → 法务审核 → 管理员终审），期间不能修改主要信息。确定提交？"
    : "提交后将按合同类型进入审批流程，期间不能修改主要信息。确定提交？";
  try {
    await ElMessageBox.confirm(
      hint,
      "提交审批",
      { confirmButtonText: "提交", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  await runAction(`/contracts/${contractId.value}/submit`, {}, "已提交审批。");
}

async function archive() {
  try {
    await ElMessageBox.confirm("归档后合同进入只读状态，文件与审批记录仍可查看。确定归档？", "归档合同", {
      confirmButtonText: "归档",
      cancelButtonText: "取消",
      type: "warning",
    });
  } catch (error) {
    return;
  }
  await runAction(`/contracts/${contractId.value}/archive`, {}, "合同已归档。");
}

async function doSign() {
  const fieldError = firstFieldError(signForm, { signer: "签署人" });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  const ok = await runAction(`/contracts/${contractId.value}/sign`, { ...signForm }, "合同已标记为已签署。");
  if (ok) signOpen.value = false;
}

async function doTerminate() {
  const fieldError = firstFieldError(terminateForm, { reason: "终止原因" });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  const ok = await runAction(`/contracts/${contractId.value}/terminate`, { ...terminateForm }, "合同已终止。");
  if (ok) {
    terminateOpen.value = false;
    terminateForm.reason = "";
  }
}

async function doDelete() {
  const fieldError = firstFieldError(deleteForm, { reason: "删除原因" });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  busy.value = true;
  try {
    const response = await api.del(`/contracts/${contractId.value}`, { reason: deleteForm.reason });
    ElMessage.success(response.message || "合同已删除。");
    deleteOpen.value = false;
    deleteForm.reason = "";
    router.replace("/contracts");
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

function managerSubjectType(row) {
  if (row.subject_type) return row.subject_type;
  if (row.user_id) return "user";
  if (row.position_id) return "position";
  return "department";
}

function managerLabel(row) {
  const type = managerSubjectType(row);
  if (type === "position") {
    const pos = `职位「${row.position_name || row.position_id}」`;
    return row.department_id
      ? `部门「${row.department_name || row.department_id}」 / ${pos}`
      : pos;
  }
  if (type === "department") {
    return `部门「${row.department_id ? (row.department_name || row.department_id) : "—"}」`;
  }
  return row.display_name || row.username || "-";
}

const managerPositionGroups = computed(() => {
  const list = detail.value?.positions || [];
  const scopeOf = (p) => p.scope || (p.department_id ? "department" : "shared");
  const groups = [
    { key: "shared", label: "部门通用（所有部门）" },
    { key: "department", label: "部门独有（含下级部门）" },
    { key: "independent", label: "独立于部门" },
  ];
  return groups
    .map((g) => ({
      ...g,
      items: list.filter((p) => scopeOf(p) === g.key),
    }))
    .filter((g) => g.items.length);
});

function managerFlagList(row) {
  const list = [];
  if (row.can_view) list.push({ label: "查看", type: "info" });
  if (row.can_edit) list.push({ label: "修改", type: "primary" });
  if (row.can_manage_files) list.push({ label: "管理文件", type: "success" });
  if (row.can_delete) list.push({ label: "删除", type: "danger" });
  return list;
}

function managerPermissionsPayload() {
  return {
    view: managerForm.view,
    edit: managerForm.edit,
    files: managerForm.files,
    delete: managerForm.delete,
  };
}

function openAddManager() {
  Object.assign(managerForm, {
    mode: "create",
    rowId: null,
    targetType: "user",
    targetLabel: "",
    username: "",
    department_id: null,
    position_id: null,
    view: true,
    edit: true,
    files: true,
    delete: false,
  });
  managerOpen.value = true;
}

function openEditManager(row) {
  Object.assign(managerForm, {
    mode: "edit",
    rowId: row.id,
    targetType: managerSubjectType(row),
    targetLabel: managerLabel(row),
    username: row.username || "",
    department_id: row.department_id || null,
    position_id: row.position_id || null,
    view: Boolean(row.can_view),
    edit: Boolean(row.can_edit),
    files: Boolean(row.can_manage_files),
    delete: Boolean(row.can_delete),
  });
  managerOpen.value = true;
}

async function submitManager() {
  const permissions = managerPermissionsPayload();
  if (!(permissions.view || permissions.edit || permissions.files || permissions.delete)) {
    ElMessage.warning("请至少勾选一项权限");
    return;
  }
  if (managerForm.mode === "edit") {
    const ok = await runAction(
      `/contracts/${contractId.value}/managers/${managerForm.rowId}`,
      { permissions },
      "管理人权限已更新。",
      "put"
    );
    if (ok) {
      managerOpen.value = false;
    }
    return;
  }
  let payload;
  if (managerForm.targetType === "department") {
    if (!managerForm.department_id) {
      ElMessage.warning("请选择部门");
      return;
    }
    payload = { department_id: managerForm.department_id, permissions };
  } else if (managerForm.targetType === "position") {
    if (!managerForm.position_id) {
      ElMessage.warning("请选择职位");
      return;
    }
    payload = { position_id: managerForm.position_id, permissions };
  } else {
    const fieldError = firstFieldError(
      { username: managerForm.username }, { username: "管理人名" }
    );
    if (fieldError) { ElMessage.warning(fieldError); return; }
    if (!managerForm.username) {
      ElMessage.warning("请选择用户");
      return;
    }
    payload = { username: managerForm.username, permissions };
  }
  const ok = await runAction(
    `/contracts/${contractId.value}/managers`, payload, "已授权。"
  );
  if (ok) {
    managerOpen.value = false;
  }
}

async function removeManager(row) {
  const label = managerLabel(row);
  try {
    await ElMessageBox.confirm(
      `移除后 ${label} 将失去对这份合同的管理权限。确定移除？`,
      "移除管理人",
      { confirmButtonText: "移除", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  await runRow(row, "remove", async () => {
    try {
      const response = await api.del(`/contracts/${contractId.value}/managers/row/${row.id}`);
      ElMessage.success(response.message);
      await load({ silent: true });
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

function openEditScopes() {
  scopeManagers.value = JSON.parse(JSON.stringify(managers.value || []));
  scopeEditOpen.value = true;
}

async function saveScopes() {
  scopeSaving.value = true;
  try {
    const response = await api.put(
      `/contracts/${contractId.value}/access-scopes`,
      { access_scopes: scopeManagers.value }
    );
    ElMessage.success(response.message || "归属与授权范围已更新。");
    scopeEditOpen.value = false;
    await load({ silent: true });
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    scopeSaving.value = false;
  }
}

function syncUploadFiles(_file, fileList) {
  uploadFiles.value = (fileList || [])
    .map((item) => item.raw)
    .filter(Boolean);
}

function clearUploadSelection() {
  uploadFiles.value = [];
  uploadRef.value?.clearFiles?.();
}

function onUploadCategoryChange() {
  clearUploadSelection();
}

function onUploadExceed() {
  ElMessage.warning(
    uploadForm.file_category === "attachment"
      ? `一次最多选择 ${attachmentRules.value.max_count} 个附件，请分批上传（可在数据字典调整上限）。`
      : "已盖章扫描件每次只能上传 1 个文件。"
  );
}

async function doUpload() {
  const fieldError = firstFieldError(uploadForm, { remark: "文件备注" });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (!uploadFiles.value.length) {
    ElMessage.warning("请选择要上传的文件");
    return;
  }
  if (uploadForm.file_category === "sealed_scan" && uploadFiles.value.length > 1) {
    ElMessage.warning("已盖章扫描件每次只能上传 1 个文件");
    return;
  }
  if (uploadForm.file_category === "attachment") {
    if (uploadFiles.value.length > attachmentRules.value.max_count) {
      ElMessage.warning(`一次最多上传 ${attachmentRules.value.max_count} 个附件`);
      return;
    }
    const tooBig = uploadFiles.value.find(
      (file) => file.size > attachmentRules.value.max_size_bytes
    );
    if (tooBig) {
      ElMessage.warning(
        `「${tooBig.name}」超过单个附件上限 ${attachmentRules.value.max_size_mb}MB（可在数据字典调整）`
      );
      return;
    }
  }
  busy.value = true;
  uploadPercent.value = 0;
  try {
    const payload = new FormData();
    uploadFiles.value.forEach((file) => payload.append("file", file));
    payload.append("file_category", uploadForm.file_category);
    if (uploadForm.file_category === "sealed_scan") payload.append("file_type", uploadForm.file_type);
    if (uploadForm.remark) payload.append("remark", uploadForm.remark);
    const response = await api.uploadWithProgress(
      `/contracts/${contractId.value}/files`, payload,
      (p) => { uploadPercent.value = p; }
    );
    ElMessage.success(response.message || "文件已上传。");
    uploadOpen.value = false;
    clearUploadSelection();
    uploadForm.remark = "";
    await load();
    activeTab.value = "files";
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
    uploadPercent.value = 0;
  }
}

async function setCurrent(row) {
  await runRow(row, "current", async () => {
    try {
      const response = await api.post(`/contracts/${contractId.value}/files/${row.id}/set-current`, {});
      ElMessage.success(response.message);
      await load({ silent: true });
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

async function deleteFile(row) {
  try {
    await ElMessageBox.confirm(
      `删除后「${row.original_name}」将从列表中隐藏（文件本身仍保留在存储中）。`,
      "删除文件",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  await runRow(row, "remove", async () => {
    try {
      const response = await api.del(`/contracts/${contractId.value}/files/${row.id}`);
      ElMessage.success(response.message);
      await load({ silent: true });
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

function downloadFile(row) {
  downloadProtected(`/contracts/${contractId.value}/files/${row.id}`, `f:${contractId.value}:${row.id}`);
}

const editingFileId = ref(null);
const editingSupplementId = ref(null);
const renameFileSaving = ref(false);

async function renameFile(row, newName) {
  renameFileSaving.value = true;
  try {
    const res = await api.patch(
      `/contracts/${contractId.value}/files/${row.id}`,
      { name: String(newName || "").trim() }
    );
    ElMessage.success(res.message);
    editingFileId.value = null;
    await load({ silent: true });
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    renameFileSaving.value = false;
  }
}

async function renameSupplementFile(row, newName) {
  if (!row.attachment?.id) return;
  renameFileSaving.value = true;
  try {
    const res = await api.patch(
      `/contracts/${contractId.value}/files/${row.attachment.id}`,
      { name: String(newName || "").trim() }
    );
    ElMessage.success(res.message);
    editingSupplementId.value = null;
    await loadSupplements();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    renameFileSaving.value = false;
  }
}

function nodeState(node) {
  const isCurrent =
    instance.value &&
    instance.value.status === "pending" &&
    node.result === "pending" &&
    node.node_order === instance.value.current_node_order;
  if (isCurrent) return { type: "primary", icon: "Loading", label: "审批中" };
  if (node.result === "approved") return { type: "success", icon: "CircleCheck", label: "已通过" };
  if (node.result === "rejected") return { type: "danger", icon: "CircleClose", label: "已退回" };
  if (node.result === "transferred") return { type: "info", icon: "Switch", label: "已转交" };
  return { type: "info", icon: "Clock", label: "待处理" };
}

onMounted(load);

// 合同详情下的补充协议、收付款、附件、操作日志等表格随写操作自动刷新。
useDataRefresh(() => {
  if (!busy.value) load({ silent: true });
}, { immediate: false });
</script>

<template>
  <div v-loading="loading">
    <div v-if="detail" class="detail-hero">
      <div style="min-width: 0; flex: 1 1 380px">
        <div class="detail-eyebrow">
          <span class="mono">{{ contract.contract_no }}</span>
          <span>·</span>
          <span>{{ detail.type_label }}</span>
          <el-tag v-if="contract.source === 'external'" type="warning" size="small" effect="plain">外部登记</el-tag>
          <el-tag v-else-if="contract.source === 'signed'" type="success" size="small" effect="plain">已签录入</el-tag>
          <el-tag v-if="contract.renewed_from_id" type="primary" size="small" effect="plain">续签合同</el-tag>
          <el-tag v-if="(detail.renewals || []).length" type="success" size="small" effect="plain">已续签</el-tag>
          <el-tag v-if="contract.group_name" type="info" size="small" effect="plain">{{ contract.group_name }}</el-tag>
        </div>
        <h1>{{ contract.title }}</h1>
        <div class="detail-chips">
          <el-tag :type="statusTag[contract.status] || 'info'" effect="dark">
            {{ statusMap[contract.status] || contract.status }}
          </el-tag>
          <span class="meta-chip"><el-icon><OfficeBuilding /></el-icon>{{ contract.counterparty }}</span>
          <span class="meta-chip"><el-icon><OfficeBuilding /></el-icon>归属：{{ contract.department || "未分配" }}</span>
          <span v-if="ownerSummary" class="meta-chip"><el-icon><UserFilled /></el-icon>管理：{{ ownerSummary }}</span>
          <span class="meta-chip">
            <el-icon><Money /></el-icon>
             {{ pricingDir }}金额 {{ contract.amount != null ? Number(contract.amount).toFixed(2) + " " + contract.currency : (isUnitOnlyMode(contract.pricing_type) ? `（${pricingLabel}，无金额）` : "未填写") }}
          </span>
          <span class="meta-chip"><el-icon><Calendar /></el-icon>{{ contract.start_date || "—" }} 至 {{ contract.end_date || "—" }}</span>
          <span class="meta-chip" v-if="contract.pricing_type && contract.pricing_type !== 'fixed_total'">计价方式：{{ pricingLabel }}</span>
          <span v-if="detail.days_left != null && detail.days_left < 0" class="meta-chip is-danger">
            <el-icon><WarningFilled /></el-icon>已逾期 {{ -detail.days_left }} 天
          </span>
          <span v-else-if="detail.days_left != null && detail.days_left <= 30" class="meta-chip is-warning">
            <el-icon><AlarmClock /></el-icon>剩余 {{ detail.days_left }} 天
          </span>
        </div>
      </div>

      <div class="page-actions">
        <el-button
          v-if="permissions.can_submit"
          type="primary"
          :loading="busy"
          @click="submitApproval"
        >
          <el-icon><Promotion /></el-icon>提交审批
        </el-button>
        <el-button
          v-if="permissions.can_sign"
          type="primary"
          :disabled="!detail.has_sealed"
          :title="detail.has_sealed ? '' : '请先上传当前有效的已盖章扫描件'"
          @click="signOpen = true"
        >
          <el-icon><EditPen /></el-icon>标记已签署
        </el-button>
        <el-button v-if="permissions.can_archive" type="info" @click="archive">
          <el-icon><Box /></el-icon>归档
        </el-button>
        <el-button v-if="permissions.can_renew" type="primary" plain @click="router.push(`/contracts/${contractId}/renew`)">
          <el-icon><RefreshRight /></el-icon>续期
        </el-button>

        <el-dropdown trigger="click">
          <el-button>更多操作<el-icon class="el-icon--right"><ArrowDown /></el-icon></el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item v-if="permissions.can_edit" @click="router.push(`/contracts/${contractId}/edit`)">
                <el-icon><EditPen /></el-icon>编辑合同信息
              </el-dropdown-item>
              <el-dropdown-item v-if="permissions.can_write_files" @click="uploadOpen = true">
                <el-icon><Upload /></el-icon>上传合同文件
              </el-dropdown-item>
              <el-dropdown-item v-if="permissions.can_grant" @click="openAddManager">
                <el-icon><UserFilled /></el-icon>添加合同管理人
              </el-dropdown-item>
              <el-dropdown-item divided v-if="permissions.can_terminate" @click="terminateOpen = true">
                <span style="color: #be123c"><el-icon><CircleClose /></el-icon>终止合同</span>
              </el-dropdown-item>
              <el-dropdown-item divided v-if="permissions.can_delete" @click="deleteOpen = true">
                <span style="color: #be123c"><el-icon><Delete /></el-icon>删除合同</span>
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </div>

    <div v-if="detail && (currentApprovalNode || missingSealedHint)" class="detail-alert-bar">
      <el-icon><WarningFilled /></el-icon>
      <span v-if="currentApprovalNode">
        当前审批节点：<strong>{{ currentApprovalNode.node_name }}</strong>
        <template v-if="currentApprovalNode.approver_name"> · 审批人 {{ currentApprovalNode.approver_name }}</template>
      </span>
      <span v-if="missingSealedHint">缺少当前有效的已盖章扫描件，签署前请先上传。</span>
      <div class="detail-alert-actions">
        <el-button v-if="currentApprovalNode" link type="primary" @click="activeTab = 'approval'; subApprovalTab = 'approval'">
          查看审批进度
        </el-button>
        <el-button v-if="missingSealedHint && permissions.can_write_files" link type="primary" @click="uploadOpen = true">
          上传盖章件
        </el-button>
      </div>
    </div>

    <div v-if="detail" class="panel">
      <el-tabs v-model="activeTab" class="detail-tabs">
        <el-tab-pane name="overview">
          <template #label><span class="tab-label"><el-icon><Document /></el-icon>概览</span></template>
          <div class="panel-body">
            <el-row :gutter="18">
              <el-col :xs="24" :lg="15">
                <div class="section-title">基本信息</div>
                <el-descriptions :column="isMobile ? 1 : 2" border size="small">
                  <el-descriptions-item label="来源">
                    {{ contract.source === "external" ? "外部登记" : contract.source === "signed" ? "已签录入" : "系统内创建" }}
                  </el-descriptions-item>
                  <el-descriptions-item label="分组">{{ contract.group_name || "-" }}</el-descriptions-item>
                  <el-descriptions-item label="合同标签" :span="isMobile ? 1 : 2">
                    <div v-if="(detail.tag_labels || []).length" class="tag-tags">
                      <el-tag
                        v-for="label in detail.tag_labels"
                        :key="label"
                        size="small"
                        effect="plain"
                      >{{ label }}</el-tag>
                    </div>
                    <span v-else>-</span>
                  </el-descriptions-item>
                  <el-descriptions-item label="负责人">{{ detail.owner_name || contract.owner_id }}</el-descriptions-item>
                  <el-descriptions-item label="部门">{{ contract.department || "-" }}</el-descriptions-item>
                  <el-descriptions-item label="签署日期">{{ contract.signed_date || "-" }}</el-descriptions-item>
                  <el-descriptions-item label="签署人">{{ contract.signer || "-" }}</el-descriptions-item>
                  <el-descriptions-item label="创建时间">{{ contract.created_at }}</el-descriptions-item>
                  <el-descriptions-item label="最近更新">{{ contract.updated_at }}</el-descriptions-item>
                  <el-descriptions-item v-if="detail.renewed_from" label="续签来源" :span="isMobile ? 1 : 2">
                    <el-button link type="primary" @click="router.push(`/contracts/${detail.renewed_from.id}`)">
                      {{ detail.renewed_from.contract_no }} · {{ detail.renewed_from.title }}
                    </el-button>
                  </el-descriptions-item>
                  <el-descriptions-item v-if="(detail.renewals || []).length" label="续签记录" :span="isMobile ? 1 : 2">
                    <div class="renewal-links">
                      <el-button
                        v-for="item in detail.renewals"
                        :key="item.id"
                        link
                        type="primary"
                        @click="router.push(`/contracts/${item.id}`)"
                      >
                        {{ item.contract_no }} · {{ item.title }}
                        <el-tag size="small" effect="plain" :type="statusTag[item.status] || 'info'" style="margin-left: 6px">
                          {{ statusMap[item.status] || item.status }}
                        </el-tag>
                      </el-button>
                    </div>
                  </el-descriptions-item>
                  <el-descriptions-item v-if="contract.remark" label="备注" :span="isMobile ? 1 : 2">
                    {{ contract.remark }}
                  </el-descriptions-item>
                </el-descriptions>

                <div v-if="feeItems.length" class="fee-detail-block">
                  <div class="section-title" style="margin-top: 18px">
                    处理费用明细
                    <span class="tool-hint">（固定单价或交易时市场行情价，均仅供商务参考，不计入金额统计）</span>
                  </div>
                  <el-table :data="feeItems" border size="small">
                    <el-table-column type="index" label="#" width="50" />
                    <el-table-column prop="item_name" label="处理项目" />
                    <el-table-column label="计价依据" width="150">
                      <template #default="{ row }">
                        <el-tag size="small" :type="isMarketFee(row) ? 'warning' : 'info'" effect="plain">
                          {{ feeBasisLabel(row) }}
                        </el-tag>
                      </template>
                    </el-table-column>
                    <el-table-column label="单价" align="right">
                      <template #default="{ row }">
                        <span v-if="isMarketFee(row)" class="tool-hint">按交易时市场行情价</span>
                        <span v-else>¥{{ Number(row.unit_price).toFixed(2) }}</span>
                      </template>
                    </el-table-column>
                    <el-table-column prop="price_unit" label="计价单位" width="110">
                      <template #default="{ row }">{{ row.price_unit || "-" }}</template>
                    </el-table-column>
                    <el-table-column label="说明" min-width="180">
                      <template #default="{ row }">
                        <span v-if="row.price_note">{{ row.price_note }}</span>
                        <span v-else class="tool-hint">{{ isMarketFee(row) ? "随交易时市场行情确定" : "-" }}</span>
                      </template>
                    </el-table-column>
                  </el-table>
                </div>

                <div v-if="counterpartyProfile" class="cp-block">
                  <div class="section-title" style="margin-top: 18px">
                    相对方档案
                    <el-tag v-if="counterpartyProfile.category" size="small" effect="plain">{{ counterpartyProfile.category }}</el-tag>
                  </div>
                  <el-descriptions :column="isMobile ? 1 : 2" border size="small">
                    <el-descriptions-item label="名称" :span="isMobile ? 1 : 2">{{ counterpartyProfile.name }}</el-descriptions-item>
                    <el-descriptions-item label="联系人">{{ counterpartyProfile.contact_person || "-" }}</el-descriptions-item>
                    <el-descriptions-item label="联系电话">{{ counterpartyProfile.contact_phone || "-" }}</el-descriptions-item>
                    <el-descriptions-item label="邮箱">{{ counterpartyProfile.email || "-" }}</el-descriptions-item>
                    <el-descriptions-item label="税号">{{ counterpartyProfile.tax_no || "-" }}</el-descriptions-item>
                    <el-descriptions-item label="地址" :span="isMobile ? 1 : 2">{{ counterpartyProfile.address || "-" }}</el-descriptions-item>
                    <el-descriptions-item label="银行账户" :span="isMobile ? 1 : 2">{{ counterpartyProfile.bank_account || "-" }}</el-descriptions-item>
                  </el-descriptions>
                </div>
                <div v-else class="tool-hint" style="margin-top: 14px">相对方尚未建档 <HintTip content="可在「相对方管理」中补充联系人、税号、银行账户等信息。" /></div>
              </el-col>

              <el-col :xs="24" :lg="9">
                <div class="section-title">
                  归属与授权范围
                  <span class="tool-hint">归属部门：{{ detail?.contract?.department || "未分配" }}</span>
                  <el-button v-if="permissions.can_grant" link type="primary" @click="openEditScopes">
                    <el-icon><EditPen /></el-icon>编辑授权范围
                  </el-button>
                </div>
                <DataTable :auto-height="false" :paginated="false" :data="managers" size="small" empty-text="暂无其他管理人">
                  <el-table-column label="对象" min-width="120">
                    <template #default="{ row }">
                      <strong>{{ managerLabel(row) }}</strong>
                      <div class="tool-hint">
                        <template v-if="managerSubjectType(row) === 'position'">
                          职位授权 · {{ row.department_id ? "限定所选部门及下级" : "无部门限定（全体任职者）" }}
                        </template>
                        <template v-else-if="managerSubjectType(row) === 'department'">
                          部门授权 · 含下级部门
                        </template>
                        <template v-else>{{ row.username }}</template>
                      </div>
                    </template>
                  </el-table-column>
                  <el-table-column label="部门" width="96">
                    <template #default="{ row }">
                      {{ managerSubjectType(row) === "user"
                        ? (row.department || "-")
                        : (row.department_name || "-") }}
                    </template>
                  </el-table-column>
                  <el-table-column label="权限" min-width="150">
                    <template #default="{ row }">
                      <div class="tag-cell">
                        <el-tag
                          v-for="flag in managerFlagList(row)"
                          :key="flag.label"
                          :type="flag.type"
                          size="small"
                          effect="plain"
                        >{{ flag.label }}</el-tag>
                      </div>
                    </template>
                  </el-table-column>
                  <el-table-column label="操作" width="110" align="right">
                    <template #default="{ row }">
                      <template v-if="permissions.can_grant">
                        <el-button link type="primary" @click="openEditManager(row)">权限</el-button>
                        <el-button link type="danger" :loading="isBusy(row, 'remove')" @click="removeManager(row)">移除</el-button>
                      </template>
                      <span v-else class="tool-hint">-</span>
                    </template>
                  </el-table-column>
                </DataTable>
                <div class="tool-hint" style="margin-top: 8px">
                  可授权给具体用户、整个部门（含下级部门）或职位（全体任职者），并按查看 / 修改 / 管理文件 / 删除单独控制权限。
                  发起人及 admin / legal 始终拥有管理权限。
                </div>
              </el-col>
            </el-row>
          </div>
        </el-tab-pane>
        <el-tab-pane name="files">
          <template #label><span class="tab-label"><el-icon><Paperclip /></el-icon>文件与正文<el-badge v-if="files.length" :value="files.length" type="info" class="tab-badge" /></span></template>
          <el-tabs v-model="subFileTab" class="sub-tabs">
            <el-tab-pane name="files">
              <template #label><span class="tab-label"><el-icon><Paperclip /></el-icon>合同文件与盖章件</span></template>
              <div class="panel-head">
                <span class="panel-title">
                  <el-icon><Paperclip /></el-icon>合同文件与盖章件
                  <span class="tool-hint">{{ files.length }} 个文件 · 盖章件 {{ sealedCount }}</span>
                </span>
                <el-button v-if="permissions.can_write_files" type="primary" size="small" @click="uploadOpen = true">
                  <el-icon><Upload /></el-icon>上传文件
                </el-button>
                <span v-else class="tool-hint">合同已归档或终止，文件为只读</span>
              </div>
              <DataTable :auto-height="false" :paginated="false" :data="files" size="small" empty-text="还没有上传任何文件">
                <el-table-column label="文件名" min-width="220">
                  <template #default="{ row }">
                    <template v-if="editingFileId === row.id">
                      <FileNameEdit
                        :name="row.original_name"
                        :saving="renameFileSaving"
                        @save="renameFile(row, $event)"
                        @cancel="editingFileId = null"
                      />
                    </template>
                    <template v-else>
                      <strong>{{ row.original_name }}</strong>
                      <div v-if="row.remark" class="tool-hint">{{ row.remark }}</div>
                    </template>
                  </template>
                </el-table-column>
                <el-table-column label="分类" width="120">
                  <template #default="{ row }">
                    <el-tag size="small" effect="plain" type="info">{{ categoryLabel[row.file_category] || row.file_category }}</el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="类型" width="100">
                  <template #default="{ row }">{{ fileTypeLabel(row.file_type) }}</template>
                </el-table-column>
                <el-table-column label="版本" width="92">
                  <template #default="{ row }">
                    <template v-if="row.file_category === 'attachment'">
                      <span class="tool-hint">-</span>
                    </template>
                    <template v-else>
                      <span class="num-strong">v{{ row.version_no }}</span>
                      <div v-if="row.frozen_at" class="tool-hint">{{ row.frozen_at }}</div>
                    </template>
                  </template>
                </el-table-column>
                <el-table-column label="状态" width="96">
                  <template #default="{ row }">
                    <el-tag v-if="row.file_category === 'attachment'" type="success" size="small">有效</el-tag>
                    <el-tag v-else-if="row.frozen_at" type="warning" size="small" effect="dark">已定版</el-tag>
                    <el-tag v-else-if="row.is_current" type="success" size="small">当前</el-tag>
                    <span v-else class="tool-hint">历史</span>
                  </template>
                </el-table-column>
                <el-table-column prop="uploader_name" label="上传人" width="100" />
                <el-table-column prop="uploaded_at" label="上传时间" width="160" />
                <el-table-column label="操作" width="290" align="right">
                  <template #default="{ row }">
                    <el-button v-if="canPreviewName(row.original_name)" link type="primary" @click="viewFile(row)">查看</el-button>
                    <el-button link type="primary" @click="downloadFile(row)">下载</el-button>
                    <el-button
                      v-if="permissions.can_write_files && row.file_category !== 'draft' && editingFileId !== row.id"
                      link
                      type="primary"
                      @click="editingFileId = row.id"
                    >改名</el-button>
                    <el-button
                      v-if="row.file_category === 'sealed_scan' && !row.is_current && permissions.editable"
                      link
                      type="primary"
                      :loading="isBusy(row, 'current')"
                      :disabled="isBusy(row)"
                      @click="setCurrent(row)"
                    >设为当前</el-button>
                    <el-button
                      v-if="permissions.editable && (permissions.can_write_files || row.uploaded_by === session.user.id)"
                      link
                      type="danger"
                      :loading="isBusy(row, 'remove')"
                      :disabled="isBusy(row)"
                      @click="deleteFile(row)"
                    >删除</el-button>
                  </template>
                </el-table-column>
              </DataTable>
            </el-tab-pane>
            <el-tab-pane name="body-versions">
              <template #label><span class="tab-label"><el-icon><Files /></el-icon>正文版本</span></template>
              <div class="panel-head">
                <span class="panel-title">
                  <el-icon><Files /></el-icon>合同正文版本
                  <span class="tool-hint">草稿与定版 <HintTip content="保存合同生成草稿；审批通过的版本为已定版，之后重新生成会产生新版本。" /></span>
                </span>
              </div>
              <DataTable :auto-height="false" :paginated="false" :data="bodyVersions" size="small" empty-text="还没有归档的正文版本">
                <el-table-column label="版本" width="90">
                  <template #default="{ row }"><span class="num-strong">v{{ row.version_no }}</span></template>
                </el-table-column>
                <el-table-column prop="original_name" label="文件名" min-width="200" />
                <el-table-column label="状态" width="110">
                  <template #default="{ row }">
                    <el-tag v-if="row.frozen" type="warning" size="small" effect="dark">已定版</el-tag>
                    <el-tag v-else-if="row.current" type="success" size="small">当前草稿</el-tag>
                    <span v-else class="tool-hint">历史</span>
                  </template>
                </el-table-column>
                <el-table-column prop="uploaded_at" label="生成时间" width="160" />
                <el-table-column prop="uploader_name" label="生成人" width="110" />
                <el-table-column prop="file_size" label="大小" width="100">
                  <template #default="{ row }">{{ row.file_size ? `${Math.round(row.file_size / 1024)} KB` : "-" }}</template>
                </el-table-column>
                <el-table-column label="操作" width="180" fixed="right">
                  <template #default="{ row }">
                    <el-button link type="primary" size="small" @click="viewBodyVersion(row.id)">查看</el-button>
                    <el-button link size="small" @click="downloadBodyVersion(row)">下载</el-button>
                  </template>
                </el-table-column>
              </DataTable>
              <div v-if="bodyFrozenId" class="tool-hint" style="margin-top: 10px">
                <el-icon><InfoFilled /></el-icon> 已定版版本为审批通过后锁定的正文，以该版本为准。
              </div>
            </el-tab-pane>
          </el-tabs>
        </el-tab-pane>
        <el-tab-pane name="payments">
          <template #label><span class="tab-label"><el-icon><Money /></el-icon>收付款与补充协议<el-badge v-if="payments.length + supplements.length" :value="payments.length + supplements.length" type="info" class="tab-badge" /></span></template>
          <el-tabs v-model="subPaymentTab" class="sub-tabs">
            <el-tab-pane name="payments">
              <template #label><span class="tab-label"><el-icon><Money /></el-icon>收付款</span></template>
              <div class="panel-body">
                <div class="pay-summary">
                  <div v-for="bucket in summaryBuckets" :key="bucket.direction" class="pay-sum-card">
                    <div class="pay-sum-head">
                      <span class="pay-sum-label">
                        {{ bucket.direction === "receivable" ? "应收" : "应付" }}
                        <span class="tool-hint">{{ bucket.direction === "receivable" ? "相对方欠我方" : "我方需支付" }}</span>
                      </span>
                      <el-tag v-if="bucket.overdue > 0" type="danger" size="small" effect="light">
                        逾期 {{ moneyText(bucket.overdue) }}
                      </el-tag>
                    </div>
                    <div class="pay-sum-value">{{ moneyText(bucket.outstanding) }}</div>
                    <div class="pay-sum-sub">
                      计划 {{ moneyText(bucket.plan) }} · 已{{ bucket.direction === "receivable" ? "收" : "付" }}
                      {{ moneyText(bucket.paid) }} · {{ bucket.count }} 期
                    </div>
                  </div>
                </div>

                <div class="pay-toolbar">
                  <span class="tool-hint">
                    {{ paymentPermission ? "按合同金额分期登记；登记收付后自动计算未收付与逾期。" : "合同已归档或终止，收付款记录为只读。" }}
                  </span>
                  <div class="page-actions">
                    <el-button v-if="paymentPermission" size="small" type="primary" plain @click="openPaymentCreate('receivable')">
                      <el-icon><Plus /></el-icon>添加应收
                    </el-button>
                    <el-button v-if="paymentPermission" size="small" @click="openPaymentCreate('payable')">
                      <el-icon><Plus /></el-icon>添加应付
                    </el-button>
                  </div>
                </div>

                <DataTable :auto-height="false" :paginated="false" :data="payments" size="small" empty-text="还没有登记收付款计划">
                  <el-table-column label="方向" width="76">
                    <template #default="{ row }">
                      <el-tag size="small" effect="plain" :type="row.direction === 'receivable' ? 'success' : 'warning'">
                        {{ directionLabel[row.direction] || row.direction }}
                      </el-tag>
                    </template>
                  </el-table-column>
                  <el-table-column label="期次" min-width="130">
                    <template #default="{ row }">
                      <strong>{{ row.stage || "未命名期次" }}</strong>
                      <div v-if="row.method" class="tool-hint">{{ row.method }}</div>
                    </template>
                  </el-table-column>
                  <el-table-column label="计划日期" width="120">
                    <template #default="{ row }">
                      <span>{{ row.due_date || "-" }}</span>
                      <div
                        v-if="row.status === 'overdue' && row.days_left != null"
                        class="tool-hint pay-overdue"
                      >逾期 {{ -row.days_left }} 天</div>
                    </template>
                  </el-table-column>
                  <el-table-column label="计划金额" width="130" align="right">
                    <template #default="{ row }"><span class="num-strong">{{ moneyText(row.amount) }}</span></template>
                  </el-table-column>
                  <el-table-column label="已收付" width="150">
                    <template #default="{ row }">
                      <span class="num-strong">{{ moneyText(row.paid_amount) }}</span>
                      <div v-if="row.paid_date" class="tool-hint">{{ row.paid_date }}</div>
                    </template>
                  </el-table-column>
                  <el-table-column label="未收付" width="130" align="right">
                    <template #default="{ row }">{{ moneyText(row.outstanding) }}</template>
                  </el-table-column>
                  <el-table-column label="状态" width="100">
                    <template #default="{ row }">
                      <el-tag size="small" :type="paymentStatusTag[row.status] || 'info'">{{ row.status_label }}</el-tag>
                    </template>
                  </el-table-column>
                  <el-table-column label="操作" width="190" align="right">
                    <template #default="{ row }">
                      <template v-if="paymentPermission">
                        <el-button v-if="row.outstanding > 0" link type="primary" @click="openSettle(row)">登记</el-button>
                        <el-button v-if="row.paid_amount > 0" link :loading="isBusy(row, 'reset')" :disabled="isBusy(row)" @click="resetPayment(row)">清除</el-button>
                        <el-button link type="primary" :disabled="isBusy(row)" @click="openPaymentEdit(row)">编辑</el-button>
                        <el-button link type="danger" :loading="isBusy(row, 'remove')" :disabled="isBusy(row)" @click="deletePayment(row)">删除</el-button>
                      </template>
                      <span v-else class="tool-hint">-</span>
                    </template>
                  </el-table-column>
                </DataTable>
              </div>
            </el-tab-pane>
            <el-tab-pane name="supplements">
              <template #label><span class="tab-label"><el-icon><Tickets /></el-icon>补充协议</span></template>
              <div class="panel-body">
                <div class="supp-summary">
                  <div class="supp-sum-card">
                    <div class="supp-sum-label">合同当前金额</div>
                    <div class="supp-sum-value">{{ supplementMoney(supplementSummary?.current_amount) }}</div>
                    <div class="supp-sum-sub">到期日 {{ supplementSummary?.current_end_date || "未设定" }}</div>
                  </div>
                  <div class="supp-sum-card">
                    <div class="supp-sum-label">待应用变更 / 预计金额</div>
                    <div class="supp-sum-value" :class="supplementDeltaClass(supplementSummary?.pending_delta)">
                      {{ (Number(supplementSummary?.pending_delta) || 0) >= 0 ? "+" : "" }}{{ supplementMoney(supplementSummary?.pending_delta) }}
                    </div>
                    <div class="supp-sum-sub">全部应用后约 {{ supplementMoney(supplementSummary?.adjusted_amount) }}</div>
                  </div>
                  <div class="supp-sum-card">
                    <div class="supp-sum-label">已生效 / 已应用</div>
                    <div class="supp-sum-value">{{ supplementSummary?.effective_count || 0 }} <span class="supp-sum-unit">份</span></div>
                    <div class="supp-sum-sub">其中 {{ supplementSummary?.applied_count || 0 }} 份已应用至主合同</div>
                  </div>
                </div>

                <div class="pay-toolbar">
                  <span class="tool-hint">
                    {{ supplementPermission
                      ? "记录签约后的金额与期限变更；应用后金额/到期日将写入主合同，按最新生效日期展示变更后到期日。"
                      : "合同已归档或终止，补充协议为只读。" }}
                  </span>
                  <el-button v-if="supplementPermission" size="small" type="primary" plain @click="openSupplementCreate">
                    <el-icon><Plus /></el-icon>添加补充协议
                  </el-button>
                </div>

                <DataTable :auto-height="false" :paginated="false" :data="supplements" size="small" empty-text="还没有登记补充协议">
                  <el-table-column label="编号 / 名称" min-width="180">
                    <template #default="{ row }">
                      <strong>{{ row.title }}</strong>
                      <div class="tool-hint mono">{{ row.supplement_no }}</div>
                    </template>
                  </el-table-column>
                  <el-table-column label="类型" width="100">
                    <template #default="{ row }">
                      <el-tag size="small" effect="plain" :type="supplementTypeTag[row.supp_type] || 'info'">
                        {{ supplementTypeLabel[row.supp_type] || row.type_label }}
                      </el-tag>
                    </template>
                  </el-table-column>
                  <el-table-column label="签署 / 生效" width="130">
                    <template #default="{ row }">
                      <span>{{ row.signed_date || "-" }}</span>
                      <div v-if="row.effective_date" class="tool-hint">生效 {{ row.effective_date }}</div>
                    </template>
                  </el-table-column>
                  <el-table-column label="金额变动" width="130" align="right">
                    <template #default="{ row }">
                      <span :class="supplementDeltaClass(row.amount_delta)">{{ row.delta_text }}</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="变更后到期日" width="120">
                    <template #default="{ row }">{{ row.new_end_date || "-" }}</template>
                  </el-table-column>
                  <el-table-column label="状态" width="110">
                    <template #default="{ row }">
                      <el-tag size="small" :type="supplementStatusTag[row.status] || 'info'" effect="light">
                        {{ row.status_label }}
                      </el-tag>
                      <div v-if="row.is_applied" class="tool-hint supp-applied">已应用</div>
                    </template>
                  </el-table-column>
                  <el-table-column label="盖章件" width="240">
                    <template #default="{ row }">
                      <FileNameEdit
                        v-if="editingSupplementId === row.id && row.attachment"
                        :name="row.attachment.original_name"
                        :saving="renameFileSaving"
                        @save="renameSupplementFile(row, $event)"
                        @cancel="editingSupplementId = null"
                      />
                      <template v-else-if="row.attachment">
                        <el-button v-if="canPreviewName(row.attachment.original_name)" link type="primary" @click="viewSupplementFile(row)">查看</el-button>
                        <el-button link type="primary" @click="downloadSupplementFile(row)">下载</el-button>
                        <el-button v-if="supplementPermission" link type="primary" @click="editingSupplementId = row.id">改名</el-button>
                      </template>
                      <el-button v-else-if="supplementPermission" link :loading="isBusy(row, 'upload')" :disabled="isBusy(row)" @click="pickSupplementFile(row)">上传</el-button>
                      <span v-else class="tool-hint">-</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="操作" width="200" align="right">
                    <template #default="{ row }">
                      <template v-if="supplementPermission">
                        <el-button v-if="!row.is_applied && row.status === 'effective'" link type="primary" :loading="isBusy(row, 'apply')" :disabled="isBusy(row)" @click="applySupplement(row)">应用</el-button>
                        <el-button v-if="row.attachment && supplementPermission" link :loading="isBusy(row, 'upload')" :disabled="isBusy(row)" @click="pickSupplementFile(row)">替换</el-button>
                        <el-button v-if="!row.is_applied" link type="primary" :disabled="isBusy(row)" @click="openSupplementEdit(row)">编辑</el-button>
                        <el-button v-if="!row.is_applied" link type="danger" :loading="isBusy(row, 'remove')" :disabled="isBusy(row)" @click="deleteSupplement(row)">删除</el-button>
                        <span v-if="row.is_applied" class="tool-hint">已锁定</span>
                      </template>
                      <span v-else class="tool-hint">-</span>
                    </template>
                  </el-table-column>
                </DataTable>
                <input
                  ref="supplementFileInput"
                  type="file"
                  accept=".pdf,.jpg,.jpeg,.png"
                  style="display: none"
                  @change="onSupplementFilePicked"
                />
                <div v-if="supplementUploadPercent > 0" class="upload-progress">
                  <div class="upload-progress-label">补充协议附件上传中 {{ supplementUploadPercent }}%</div>
                  <el-progress :percentage="supplementUploadPercent" :stroke-width="16" :text-inside="true" />
                </div>
              </div>
            </el-tab-pane>
          </el-tabs>
        </el-tab-pane>
        <el-tab-pane name="approval">
          <template #label><span class="tab-label"><el-icon><Stamp /></el-icon>审批与日志<el-badge v-if="nodes.length" :value="nodes.length" type="info" class="tab-badge" /></span></template>
          <el-tabs v-model="subApprovalTab" class="sub-tabs">
            <el-tab-pane name="approval">
              <template #label><span class="tab-label"><el-icon><Stamp /></el-icon>审批流程</span></template>
              <div class="panel-body">
                <el-row :gutter="18">
                  <el-col :xs="24" :lg="10">
                    <div class="section-title">
                      流程进度
                      <el-tag v-if="instance" size="small" :type="instance.status === 'pending' ? 'warning' : instance.status === 'approved' ? 'success' : 'danger'">
                        {{ instance.status === "pending" ? `进行中 · 第 ${instance.current_node_order} 节点` : instance.status === "approved" ? "全部通过" : "已退回" }}
                      </el-tag>
                    </div>
                    <el-timeline v-if="nodes.length">
                      <el-timeline-item
                        v-for="node in nodes"
                        :key="node.id"
                        :type="nodeState(node).type"
                        :hollow="nodeState(node).label === '待处理'"
                        :timestamp="node.acted_at || ''"
                      >
                        <div class="node-name">
                          {{ node.node_name }}
                          <el-tag size="small" effect="plain" :type="nodeState(node).type">{{ nodeState(node).label }}</el-tag>
                        </div>
                        <div class="tool-hint">审批人：{{ node.approver_name || "-" }}</div>
                        <div v-if="node.comment" class="node-comment">{{ node.comment }}</div>
                      </el-timeline-item>
                    </el-timeline>
                    <el-empty v-else description="尚未提交审批，暂无流程进度" :image-size="80" />
                    <div v-if="instance && instance.status === 'approved'" class="notify-summary">
                      <div class="section-title">审批完成通知</div>
                      <div v-if="notifyRecipients.length" class="notify-chips">
                        <el-tag v-for="person in notifyRecipients" :key="person.id" size="small" effect="plain" type="primary">
                          <el-icon><Bell /></el-icon>{{ person.display_name }}
                        </el-tag>
                      </div>
                      <div v-else class="tool-hint">未指定站内通知人员</div>
                      <div v-if="instance.notify_emails" class="tool-hint">外部邮箱：{{ instance.notify_emails }}</div>
                      <div v-if="instance.notify_message" class="node-comment">附言：{{ instance.notify_message }}</div>
                    </div>
                  </el-col>
                  <el-col :xs="24" :lg="14">
                    <div class="section-title">审批记录</div>
                    <DataTable :auto-height="false" :paginated="false" :data="nodes" size="small" empty-text="尚未提交审批">
                      <el-table-column prop="node_order" label="#" width="50" />
                      <el-table-column prop="node_name" label="节点" min-width="110" />
                      <el-table-column prop="approver_name" label="审批人" width="100" />
                      <el-table-column label="结果" width="90">
                        <template #default="{ row }">
                          <el-tag size="small" :type="resultTag[row.result] || 'info'">{{ resultLabel[row.result] || row.result }}</el-tag>
                        </template>
                      </el-table-column>
                      <el-table-column prop="comment" label="意见" min-width="120" show-overflow-tooltip>
                        <template #default="{ row }">{{ row.comment || "-" }}</template>
                      </el-table-column>
                      <el-table-column prop="acted_at" label="时间" width="150">
                        <template #default="{ row }">{{ row.acted_at || "-" }}</template>
                      </el-table-column>
                    </DataTable>
                  </el-col>
                </el-row>
              </div>
            </el-tab-pane>
            <el-tab-pane name="logs">
              <template #label><span class="tab-label"><el-icon><Clock /></el-icon>操作日志</span></template>
              <DataTable :auto-height="false" :paginated="false" :data="logs" size="small" empty-text="暂无日志">
                <el-table-column prop="created_at" label="时间" width="170" />
                <el-table-column prop="operator_name" label="操作人" width="110">
                  <template #default="{ row }">{{ row.operator_name || "系统" }}</template>
                </el-table-column>
                <el-table-column label="动作" width="120">
                  <template #default="{ row }"><el-tag size="small" effect="plain">{{ row.action }}</el-tag></template>
                </el-table-column>
                <el-table-column prop="detail" label="详情" min-width="260" />
              </DataTable>
            </el-tab-pane>
          </el-tabs>
        </el-tab-pane>
      </el-tabs>
    </div>

    <!-- 上传文件 -->
    <el-dialog v-model="uploadOpen" title="上传合同文件" width="520px">
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item label="文件分类">
              <el-select v-model="uploadForm.file_category" @change="onUploadCategoryChange">
                <el-option label="普通附件" value="attachment" />
                <el-option label="已盖章扫描件" value="sealed_scan" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col v-if="uploadForm.file_category === 'sealed_scan'" :xs="24" :sm="12">
            <el-form-item label="盖章件子类型">
              <el-select v-model="uploadForm.file_type">
                <el-option label="主合同（main）" value="main" />
                <el-option label="第 2 页" value="page2" />
                <el-option label="第 3 页" value="page3" />
                <el-option label="第 4 页" value="page4" />
                <el-option label="第 5 页" value="page5" />
              </el-select>
              <div class="tool-hint">多页扫描件请逐页上传，分别选择对应页码。</div>
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item :label="uploadForm.file_category === 'attachment' ? '选择文件（可多选）' : '选择文件'">
          <el-upload
            ref="uploadRef"
            :auto-upload="false"
            :multiple="uploadForm.file_category === 'attachment'"
            :limit="uploadForm.file_category === 'attachment' ? attachmentRules.max_count : 1"
            :accept="uploadForm.file_category === 'attachment' ? attachmentRules.accept : sealedRules.accept"
            :on-change="syncUploadFiles"
            :on-remove="syncUploadFiles"
            :on-exceed="onUploadExceed"
          >
            <el-button><el-icon><FolderOpened /></el-icon>选择文件</el-button>
            <template #tip>
              <div class="tool-hint" v-if="uploadForm.file_category === 'attachment'">
                支持 {{ attachmentExtText }}；单文件 ≤ {{ attachmentRules.max_size_mb }}MB，一次最多 {{ attachmentRules.max_count }} 个；每个附件独立保存。可在「数据字典」调整允许类型、数量与大小上限。
              </div>
              <div class="tool-hint" v-else>
                支持 {{ sealedExtText }}，单文件 ≤ 20MB；扫描件请逐页单选上传，同类型会保留版本历史。格式可在数据字典「合同文件上传类型」调整。
              </div>
            </template>
          </el-upload>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="uploadForm.remark" placeholder="可选，便于日后检索" />
        </el-form-item>
        <div v-if="busy && uploadPercent > 0" class="upload-progress">
          <div class="upload-progress-label">正在上传 {{ uploadPercent }}%</div>
          <el-progress :percentage="uploadPercent" :stroke-width="16" :text-inside="true" />
        </div>
      </el-form>
      <template #footer>
        <el-button @click="uploadOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="doUpload">确认上传</el-button>
      </template>
    </el-dialog>

    <!-- 添加 / 调整合同管理人 -->
    <el-dialog v-model="managerOpen" :title="managerDialogTitle" width="520px">
      <p class="tool-hint" style="margin-top: 0">
        被授权的用户、部门成员或职位任职者只能在本合同范围内行使勾选的权限；查看是其他权限的前提。
        部门授权同时覆盖其下级部门。
      </p>
      <el-form label-position="top">
        <template v-if="managerForm.mode === 'edit'">
          <el-form-item label="授权对象">
            <div><strong>{{ managerForm.targetLabel }}</strong></div>
          </el-form-item>
        </template>
        <template v-else>
          <el-form-item label="授权对象类型">
            <el-radio-group v-model="managerForm.targetType">
              <el-radio value="user">指定用户</el-radio>
              <el-radio value="department">整个部门</el-radio>
              <el-radio value="position">职位</el-radio>
            </el-radio-group>
          </el-form-item>
          <el-form-item v-if="managerForm.targetType === 'user'" label="选择用户">
            <el-select v-model="managerForm.username" filterable placeholder="搜索姓名或用户名" style="width: 100%">
              <el-option
                v-for="user in detail?.users || []"
                :key="user.username"
                :label="`${user.display_name}（${user.username}）· ${user.department || '未设部门'}`"
                :value="user.username"
              />
            </el-select>
          </el-form-item>
          <el-form-item v-else-if="managerForm.targetType === 'department'" label="选择部门">
            <el-select v-model="managerForm.department_id" filterable placeholder="选择部门（该部门及下级部门成员生效）" style="width: 100%">
              <el-option
                v-for="dept in detail?.departments || []"
                :key="dept.id"
                :label="dept.name"
                :value="dept.id"
              />
            </el-select>
          </el-form-item>
          <el-form-item v-else label="选择职位">
            <el-select v-model="managerForm.position_id" filterable placeholder="选择职位（该职位全体任职者生效）" style="width: 100%">
              <el-option-group
                v-for="grp in managerPositionGroups"
                :key="grp.key"
                :label="grp.label"
              >
                <el-option
                  v-for="pos in grp.items"
                  :key="pos.id"
                  :label="pos.department_name ? `${pos.name}（${pos.department_name}）` : pos.name"
                  :value="pos.id"
                />
              </el-option-group>
            </el-select>
            <div class="tool-hint">授权给职位后，当前及今后担任该职位的用户都会获得对应权限。</div>
          </el-form-item>
        </template>
        <el-form-item label="权限设置">
          <el-checkbox-group v-model="managerFormFlags">
            <el-checkbox value="view">查看</el-checkbox>
            <el-checkbox value="edit">修改</el-checkbox>
            <el-checkbox value="files">管理文件</el-checkbox>
            <el-checkbox value="delete">删除</el-checkbox>
          </el-checkbox-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="managerOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="submitManager">
          {{ managerForm.mode === "edit" ? "保存权限" : "确认授权" }}
        </el-button>
      </template>
    </el-dialog>

    <!-- 标记签署 -->
    <el-dialog v-model="signOpen" title="标记为已签署" width="460px">
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item label="签署日期">
              <el-date-picker v-model="signForm.signed_date" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="签署人">
              <el-input v-model="signForm.signer" />
            </el-form-item>
          </el-col>
        </el-row>
        <div class="tool-hint">当前盖章件：{{ sealedFiles.find((f) => f.is_current)?.original_name || "未上传" }}</div>
      </el-form>
      <template #footer>
        <el-button @click="signOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="doSign">确认签署</el-button>
      </template>
    </el-dialog>

    <!-- 终止 -->
    <el-dialog v-model="terminateOpen" title="终止合同" width="460px">
      <el-alert type="error" :closable="false" show-icon title="终止后合同进入只读状态，且无法恢复。" style="margin-bottom: 14px" />
      <el-form label-position="top">
        <el-form-item label="终止原因">
          <el-input v-model="terminateForm.reason" placeholder="请简要说明终止原因，将记录在日志中" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="terminateOpen = false">取消</el-button>
        <el-button type="danger" :loading="busy" @click="doTerminate">确认终止</el-button>
      </template>
    </el-dialog>

    <!-- 删除合同 -->
    <el-dialog v-model="deleteOpen" title="删除合同" width="480px">
      <el-alert
        type="error"
        :closable="false"
        show-icon
        title="删除后该合同将从台账与统计中移除，文件内容与操作日志仍保留。此操作会记入操作日志，且不可通过界面恢复。"
        style="margin-bottom: 14px"
      />
      <el-form label-position="top">
        <el-form-item label="删除原因（记入操作日志）">
          <el-input v-model="deleteForm.reason" placeholder="例如：误建 / 测试合同 / 重复录入" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="deleteOpen = false">取消</el-button>
        <el-button type="danger" :loading="busy" @click="doDelete">确认删除</el-button>
      </template>
    </el-dialog>

    <!-- 收付款计划 -->
    <el-dialog
      v-model="paymentOpen"
      :title="paymentMode === 'create' ? '添加收付款计划' : '编辑收付款计划'"
      width="540px"
    >
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item label="方向">
              <el-select v-model="paymentForm.direction" style="width: 100%">
                <el-option label="应收（相对方付我方）" value="receivable" />
                <el-option label="应付（我方付相对方）" value="payable" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="期次名称">
              <el-input v-model="paymentForm.stage" placeholder="如 首付款 / 尾款 / 质保金" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="计划日期">
              <el-date-picker
                v-model="paymentForm.due_date"
                type="date"
                value-format="YYYY-MM-DD"
                placeholder="YYYY-MM-DD"
                style="width: 100%"
              />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="计划金额">
              <el-input-number
                v-model="paymentForm.amount"
                :min="0"
                :precision="2"
                :step="1000"
                controls-position="right"
                style="width: 100%"
              />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="收付方式">
              <el-input v-model="paymentForm.method" placeholder="如 银行转账 / 商业承兑" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="备注">
              <el-input v-model="paymentForm.note" placeholder="可选" />
            </el-form-item>
          </el-col>
        </el-row>
      </el-form>
      <template #footer>
        <el-button @click="paymentOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="savePayment">确认保存</el-button>
      </template>
    </el-dialog>

    <!-- 登记收付款 -->
    <el-dialog v-model="settleOpen" title="登记收付款" width="440px">
      <div class="settle-head">
        <span>{{ settleForm.label }}</span>
        <span class="tool-hint">未收付 {{ moneyText(settleForm.remaining) }}</span>
      </div>
      <el-form label-position="top">
        <el-form-item label="本次金额">
          <el-input-number
            v-model="settleForm.amount"
            :min="0"
            :max="settleForm.remaining"
            :precision="2"
            :step="1000"
            controls-position="right"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="收付日期">
          <el-date-picker
            v-model="settleForm.paid_date"
            type="date"
            value-format="YYYY-MM-DD"
            style="width: 100%"
          />
        </el-form-item>
        <div class="tool-hint">可分次登记，累计金额达到计划金额后自动结清。</div>
      </el-form>
      <template #footer>
        <el-button @click="settleOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="doSettle">确认登记</el-button>
      </template>
    </el-dialog>

    <!-- 补充协议 -->
    <el-dialog
      v-model="supplementOpen"
      :title="supplementMode === 'create' ? '添加补充协议' : '编辑补充协议'"
      width="620px"
    >
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item label="补充协议编号" required>
              <el-input v-model="supplementForm.supplement_no" placeholder="如 BC-2026-001" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="名称" required>
              <el-input v-model="supplementForm.title" placeholder="如 关于调整合同金额的补充协议" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="变更类型">
              <el-select v-model="supplementForm.supp_type" style="width: 100%">
                <el-option v-for="t in supplementTypes" :key="t.value" :label="t.label" :value="t.value" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="状态">
              <el-select v-model="supplementForm.status" style="width: 100%">
                <el-option v-for="s in supplementStatuses" :key="s.value" :label="s.label" :value="s.value" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="签署日期">
              <el-date-picker v-model="supplementForm.signed_date" type="date" value-format="YYYY-MM-DD" placeholder="YYYY-MM-DD" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="生效日期">
              <el-date-picker v-model="supplementForm.effective_date" type="date" value-format="YYYY-MM-DD" placeholder="YYYY-MM-DD" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="金额变动">
              <el-input-number
                v-model="supplementForm.amount_delta"
                :precision="2"
                :step="1000"
                controls-position="right"
                style="width: 100%"
                placeholder="正数增加 / 负数减少"
              />
              <div class="tool-hint">正数表示增加合同金额，负数表示减少；0 表示不涉及金额。</div>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="变更后到期日">
              <el-date-picker v-model="supplementForm.new_end_date" type="date" value-format="YYYY-MM-DD" placeholder="YYYY-MM-DD" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :xs="24">
            <el-form-item label="变更事由 / 主要内容">
              <el-input v-model="supplementForm.reason" type="textarea" :rows="2" placeholder="简述本次变更的原因与内容" />
            </el-form-item>
          </el-col>
          <el-col :xs="24">
            <el-form-item label="备注">
              <el-input v-model="supplementForm.note" placeholder="可选" />
            </el-form-item>
          </el-col>
        </el-row>
      </el-form>
      <template #footer>
        <el-button @click="supplementOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="saveSupplement">确认保存</el-button>
      </template>
    </el-dialog>

    <!-- 图片预览弹窗：图片用弹窗查看，src 为票据化真实 URL -->
    <el-dialog
      v-model="imagePreview.open"
      :title="imagePreview.title"
      width="min(1000px, 94vw)"
      top="4vh"
      class="image-preview-dialog"
      destroy-on-close
    >
      <div v-loading="imagePreview.loading" class="image-preview-body">
        <img v-if="imagePreview.url" :src="imagePreview.url" :alt="imagePreview.title" />
        <div v-else class="tool-hint">图片加载中…</div>
      </div>
    </el-dialog>

    <el-dialog v-model="scopeEditOpen" title="编辑归属与授权范围" width="780px" destroy-on-close>
      <div class="tool-hint" style="margin-bottom: 10px">
        归属部门：{{ detail?.contract?.department || "未分配" }}（如需调整请在编辑合同页修改）。按 部门 → 职位 → 人员 勾选授权对象，每个对象可单独设置查看 / 修改 / 管理文件 / 删除权限。
      </div>
      <ContractOwnership
        v-model:managers="scopeManagers"
        :contract-id="contractId"
        :department-id="detail?.contract?.department_id || ''"
        :department="detail?.contract?.department || ''"
        :department-editable="false"
      />
      <template #footer>
        <el-button @click="scopeEditOpen = false">取消</el-button>
        <el-button type="primary" :loading="scopeSaving" @click="saveScopes">保存授权范围</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.upload-progress { margin: 6px 0 2px; }
.upload-progress-label { font-size: 12px; color: var(--app-muted); margin-bottom: 6px; }
.image-preview-body { min-height: 240px; display: flex; align-items: center; justify-content: center; }
.image-preview-body img { max-width: 100%; max-height: 76vh; object-fit: contain; border-radius: 8px; }
.detail-tabs :deep(.el-tabs__header) { margin: 0; padding: 0 16px; border-bottom: 1px solid var(--app-line-soft); }
.detail-tabs :deep(.el-tabs__nav-wrap::after) { display: none; }
.tab-label { display: inline-flex; align-items: center; gap: 5px; }
.tab-badge { margin-left: 6px; }
.tab-badge :deep(.el-badge__content) { font-size: 10px; height: 16px; line-height: 16px; padding: 0 5px; }
.section-title {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  font-weight: 750;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: #94a3b8;
  margin: 0 0 12px;
}
.node-name { font-weight: 650; display: flex; align-items: center; gap: 8px; }
.node-comment {
  margin-top: 6px;
  padding: 8px 10px;
  border-left: 3px solid var(--app-line);
  background: #f8f9fc;
  border-radius: 0 8px 8px 0;
  font-size: 13px;
}
.notify-summary { margin-top: 18px; padding-top: 14px; border-top: 1px solid var(--app-line); }
.notify-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.tag-tags { display: flex; flex-wrap: wrap; gap: 6px; }
.cp-block :deep(.el-descriptions__label) { width: 96px; }

.pay-summary {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}
.pay-sum-card {
  border: 1px solid var(--app-line);
  border-radius: 14px;
  background: linear-gradient(180deg, #fbfcff, #fff);
  padding: 13px 16px;
}
.pay-sum-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}
.pay-sum-label { font-size: 12px; font-weight: 750; color: var(--app-muted); letter-spacing: 0.04em; }
.pay-sum-value {
  font-size: 21px;
  font-weight: 760;
  letter-spacing: -0.02em;
  margin: 4px 0 3px;
  font-variant-numeric: tabular-nums;
}
.pay-sum-sub { font-size: 11.5px; color: var(--app-muted); }
.pay-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 0 12px;
}
.pay-overdue { color: #be123c; }
.settle-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  margin-bottom: 14px;
  border-radius: 10px;
  background: #f6f8fc;
  font-size: 13px;
  font-weight: 650;
}
/* ---- 补充协议 ---- */
.supp-summary {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 6px;
}
.supp-sum-card {
  border: 1px solid var(--app-line);
  border-radius: 14px;
  background: linear-gradient(180deg, #fbfcff, #fff);
  padding: 13px 16px;
}
.supp-sum-label { font-size: 12px; font-weight: 750; color: var(--app-muted); letter-spacing: 0.04em; }
.supp-sum-value {
  font-size: 20px;
  font-weight: 760;
  letter-spacing: -0.02em;
  margin: 4px 0 3px;
  font-variant-numeric: tabular-nums;
}
.supp-sum-unit { font-size: 12px; font-weight: 600; color: var(--app-muted); }
.supp-sum-sub { font-size: 11.5px; color: var(--app-muted); }
.delta-up { color: #be123c; }
.delta-down { color: #047857; }
.supp-applied { color: var(--app-primary); font-weight: 650; }
.renewal-links {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}
.renewal-links .el-button + .el-button { margin-left: 0; }
@media (max-width: 900px) {
  .supp-summary { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 640px) {
  .pay-summary { grid-template-columns: minmax(0, 1fr); }
  .supp-summary { grid-template-columns: minmax(0, 1fr); }
}
</style>
