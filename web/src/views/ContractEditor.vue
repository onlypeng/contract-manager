<script setup>
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, downloadPost, fetchBlob, loadBootstrap, session } from "../api";
import { useViewport } from "../viewport";
import { tagGroupOptions, pruneTagsForGroup, feeItemOptions as pickFeeItemOptions } from "../tagOptions";
import { filterMasterItems } from "../masterFilter";
import { isPositiveAmount, isNonNegativeAmount, firstFieldError } from "../validators";
import { amountToChinese } from "../moneyText";
import DataTable from "../components/DataTable.vue";

const props = defineProps({
  external: { type: Boolean, default: false },
  renew: { type: Boolean, default: false },
});

const route = useRoute();
const router = useRouter();
const { isMobile } = useViewport();
const formRef = ref();
const loading = ref(false);
const saving = ref(false);
const uploadPercent = ref(0);   // 外部登记/含附件提交时的上传进度 0..100

const meta = computed(() => session.meta || {});
const types = computed(() => meta.value.dicts?.contract_type || []);
const currencies = computed(() => meta.value.dicts?.currency || []);
const pricingTypes = computed(() =>
  (meta.value.dicts?.pricing_type || []).filter((p) => p.is_active !== false)
);
const feeBasisOptions = computed(() => {
  const list = (meta.value.dicts?.fee_pricing_basis || [])
    .filter((b) => b.is_active !== false);
  return list.length
    ? list
    : [
        { value: "fixed", label: "固定单价" },
        { value: "market", label: "交易时市场行情价" },
      ];
});
function isMarketFeeRow(row) {
  return (row?.pricing_basis || "fixed") === "market";
}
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
const templates = computed(() => meta.value.templates || []);
// Whether our own company has an uploaded electronic seal to stamp on PDFs.
const companyHasSeal = computed(() => Boolean(meta.value.company?.has_seal));
// One-off service contracts usually have no ongoing term, so dates are optional.
const isOneOff = computed(() => form.contract_type === "一次性服务合同");

const contractId = computed(() => (route.params.id ? Number(route.params.id) : null));
const isRenew = computed(() => props.renew);
const renewFromId = computed(() => (isRenew.value ? contractId.value : null));
const isEdit = computed(() => Boolean(contractId.value) && !isRenew.value);
// External registration mode can also be used for renewals (renew + external).
const isExternal = computed(() => props.external && !isEdit.value);
const title = computed(() =>
  isRenew.value
    ? "合同续期"
    : isEdit.value
      ? "编辑合同"
      : isExternal.value
        ? "外部合同登记"
        : "新建合同"
);

const form = reactive({
  title: "",
  contract_type: "",
  counterparty: "",
  amount: "",
  pricing_type: "fixed_total",
  currency: "CNY",
  start_date: "",
  signed_date: "",
  end_date: "",
  department: "",
  group_name: "",
  template_id: "",
  remark: "",
  signer: "",
  tags: [],
});

// 处理费明细：每项一行（项目取自标签 + 单价 + 单位），仅按量/混合模式使用。
const feeItems = reactive([]);
const feeItemsEnabled = computed(
  () => form.pricing_type === "unit_price" || form.pricing_type === "mixed"
);
const isUnitOnly = computed(() => form.pricing_type === "unit_price");
const amountLabel = computed(() =>
  form.pricing_type === "fixed_total" ? "付款金额" : "付款金额"
);
// 处理项目下拉：仅显示合同已勾选的标签（标签本身已随分组裁剪），
// 同时保留处理费明细里已引用的项目，避免编辑旧合同时静默丢值。
const feeItemOptions = computed(() =>
  pickFeeItemOptions(tagOptions.value, form.tags, feeItems)
);

function addFeeItem() {
  feeItems.push({
    item_name: "",
    pricing_basis: "fixed",
    unit_price: "",
    price_unit: "",
    price_note: "",
  });
}
function removeFeeItem(index) {
  feeItems.splice(index, 1);
}
function loadFeeItems(items) {
  feeItems.splice(0, feeItems.length);
  (items || []).forEach((row) => {
    feeItems.push({
      item_name: row.item_name || "",
      pricing_basis: row.pricing_basis || "fixed",
      unit_price: row.unit_price ?? "",
      price_unit: row.price_unit || "",
      price_note: row.price_note || "",
    });
  });
}

const files = reactive({ sealed_scan: [], attachment: [] });
// Contract number is generated by the server; kept for template variables.
const contractNo = ref("");
// Stamp our company's electronic seal on generated PDFs (default on when set).
const useSeal = ref(true);

// The title is suggested from counterparty + type + year until the user edits
// it, so the most common title never has to be typed from scratch.
const titleTouched = ref(false);
const titleSuggestion = computed(() => {
  const label = types.value.find((t) => t.value === form.contract_type)?.label
    || form.contract_type
    || "";
  const party = String(form.counterparty || "").trim();
  const year = new Date().getFullYear();
  return [party, label, String(year)].filter(Boolean).join(" ");
});
watch(titleSuggestion, (next) => {
  if (titleTouched.value || isEdit.value) return;
  form.title = next;
});
watch(() => form.group_name, (next) => {
  form.tags = pruneTagsForGroup(form.tags, tagOptions.value, next);
});

// Remember the department / group last used, so repeated drafts skip them.
const MEMO_KEY = "contract-editor:last";
function readMemo() {
  try {
    return JSON.parse(localStorage.getItem(MEMO_KEY) || "{}");
  } catch (error) {
    return {};
  }
}
function writeMemo() {
  try {
    localStorage.setItem(
      MEMO_KEY,
      JSON.stringify({ department: form.department, group_name: form.group_name })
    );
  } catch (error) {
    /* storage may be unavailable; remembering is optional */
  }
}

function today() {
  const now = new Date();
  const offset = now.getTimezoneOffset() * 60000;
  return new Date(now.getTime() - offset).toISOString().slice(0, 10);
}

// ---- Renewal date helpers --------------------------------------------------
function parseIsoDate(value) {
  if (!value) return null;
  const parsed = new Date(`${value}T00:00:00`);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

function formatIsoDate(dateObj) {
  const y = dateObj.getFullYear();
  const m = String(dateObj.getMonth() + 1).padStart(2, "0");
  const d = String(dateObj.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

/** Day after the old expiry date; empty when the source date is unusable. */
function renewalStart(endDate) {
  const end = parseIsoDate(endDate);
  if (!end) return "";
  end.setDate(end.getDate() + 1);
  return formatIsoDate(end);
}

/** Keep the same contract term length as the source contract. */
function renewalEnd(startDate, endDate, newStart) {
  const start = parseIsoDate(startDate);
  const end = parseIsoDate(endDate);
  const nextStart = parseIsoDate(newStart);
  if (!start || !end || !nextStart) return "";
  const spanDays = Math.round((end - start) / 86400000);
  if (spanDays < 0) return "";
  const nextEnd = new Date(nextStart);
  nextEnd.setDate(nextEnd.getDate() + spanDays);
  return formatIsoDate(nextEnd);
}


// --- Template field filling -------------------------------------------------
const templateFields = ref([]);
const templateFillable = ref(false);
const templateReason = ref("");
const templateValues = reactive({});
// Table fields keep a list of row objects instead of one scalar string.
// The backend expands the marked Word row once per entry when rendering.
const tableHint = "在 Word 表格的重复行写 {{表格:表格名}}，单元格写 {{列:列名}}（也可直接写 {{列名}}）；创建合同时可增删行。";
// Manual overrides for auto-filled variables. Only fields the user actually
// edits are stored here; untouched ones keep following their source profile.
const autoOverrides = reactive({});
const fieldsLoading = ref(false);
// Each action owns its loading flag so triggering one never spins the others.
const printing = ref(false);          // print PDF
const pdfPreviewing = ref(false);     // preview (source or filled)
const downloadingPdf = ref(false);    // download PDF
const downloadingWord = ref(false);   // download filled DOCX
// All previews/prints share one PDF path. "source" = original doc/docx via the
// WPS layout engine; "filled" = the contract body that is archived on save.
const pdfUrl = ref("");
const pdfPreviewOpen = ref(false);
const pdfPreviewMode = ref("filled");
const pdfPreviewTitle = computed(() =>
  pdfPreviewMode.value === "source" ? "模板原样预览（与 WPS 打开一致）" : "合同正文预览（PDF）"
);
const pdfPreviewHint = computed(() =>
  pdfPreviewMode.value === "source"
    ? "原始文档由排版引擎直接生成，字体、表格、图片与在 WPS 中打开一致；占位符保持原样。"
    : "由所选模板与当前填写内容实时生成，与保存时归档的正文一致。"
);

const selectedTemplate = computed(() =>
  templates.value.find((t) => String(t.id) === String(form.template_id))
);

// Group / tag filters narrow the template and counterparty selectors so the
// right choices are near the top instead of buried in a long list. An
// ungrouped record is universal, and the current selection is always kept so
// editing an old contract never silently loses its template/counterparty.
const strictGroupFilter = ref(false);
const availableTemplates = computed(() => {
  const byType = templates.value.filter(
    (t) => !form.contract_type || t.contract_type === form.contract_type
  );
  return filterMasterItems(byType, form.group_name, form.tags, {
    keepIds: [form.template_id],
    strictGroup: strictGroupFilter.value,
  });
});
const availableCounterparties = computed(() => filterMasterItems(
  counterparties.value, form.group_name, form.tags,
  { keepValues: [form.counterparty], strictGroup: strictGroupFilter.value }
));
const filterActive = computed(() => Boolean(
  String(form.group_name || "").trim() || (form.tags || []).length
));
const filterHint = computed(() => {
  if (!filterActive.value) return "";
  return `已按分组/标签过滤：模板 ${availableTemplates.value.length}/${templates.value.length} 个，`
    + `相对方 ${availableCounterparties.value.length}/${counterparties.value.length} 个，`
    + `处理项目 ${feeItemOptions.value.length}/${tagOptions.value.length} 个`
    + (strictGroupFilter.value ? "（仅本分组）" : "（含未分组的通用项）");
});

// Fixed variables are described by the back end (auto_source = "scope.field"),
// so the alias table lives in one place. Values resolve locally for the live
// "auto-filled" panel: our company, the selected counterparty, the contract.
const selectedCounterparty = computed(() => {
  const name = String(form.counterparty || "").trim();
  if (!name) return null;
  // Compare trimmed so a trailing space while typing still matches the record.
  return counterparties.value.find((item) => String(item.name).trim() === name) || null;
});

// The value resolved from its source (company profile / counterparty / form).
function systemAutoValue(field) {
  const [scope, key] = String(field.auto_source || "").split(".");
  if (!key) return "";
  if (scope === "company") return (meta.value.company || {})[key] || "";
  if (scope === "counterparty") {
    const value = (selectedCounterparty.value || {})[key] || "";
    // A hand-typed counterparty has no master record; mirror the server's
    // fallback to the name written on the contract.
    if (!value && key === "name") return form.counterparty || "";
    return value;
  }
  if (scope === "contract") {
    if (key === "contract_no") return contractNo.value || "";
    // 合同金额大写（即付款金额）：由输入实时推导，无需手工填写
    if (key === "amount_upper") return amountToChinese(form.amount);
    // 计价方式在正文里显示字典标签，而非机器码
    if (key === "pricing_type") {
      return pricingTypes.value.find((p) => p.value === form.pricing_type)?.label
        || form.pricing_type || "";
    }
    return form[key] || "";
  }
  return "";
}

// A manual override wins; otherwise the value is resolved live from its source.
// Note: use direct index access (not Object.prototype.hasOwnProperty.call) so
// Vue's reactive get() trap tracks the key and the input refreshes on edit.
function autoValue(field) {
  const name = field && field.name;
  if (name && autoOverrides[name] !== undefined) {
    return autoOverrides[name];
  }
  return systemAutoValue(field);
}

function setAutoOverride(field, value) {
  if (!field || !field.name) return;
  const system = systemAutoValue(field);
  const next = value ?? "";
  // Typing the resolved default back cancels the override; any other value —
  // including an empty string while the user re-types — is kept verbatim so
  // the box never snaps back to the auto value mid-edit.
  if (String(next) === String(system ?? "")) {
    delete autoOverrides[field.name];
  } else {
    autoOverrides[field.name] = next;
  }
}

function resetAutoOverride(field) {
  if (field && field.name) delete autoOverrides[field.name];
}

function isOverridden(field) {
  return Boolean(field && autoOverrides[field.name] !== undefined);
}

// Empty values that are expected rather than a configuration gap:
// the contract number exists only after saving, and 合同金额大写 appears as
// soon as an amount is entered.
function isDeferred(field) {
  if (field.auto_source === "contract.contract_no") return !contractNo.value;
  if (field.auto_source === "contract.amount_upper") return !String(form.amount ?? "").trim();
  return false;
}

function tagType(field) {
  if (!field.empty) return "success";
  return isDeferred(field) ? "info" : "danger";
}

function tagText(field) {
  if (!field.empty) return field.value;
  if (field.auto_source === "contract.contract_no") return "保存后生成";
  if (field.auto_source === "contract.amount_upper") return "填写金额后生成";
  return "（未配置）";
}

// Fields the program fills automatically (never typed) vs fields only the
// template has (shown as inputs).
const autoFields = computed(() =>
  templateFields.value
    .filter((field) => field.auto)
    .map((field) => ({
      ...field,
      value: autoValue(field),
      system: systemAutoValue(field),
      overridden: isOverridden(field),
      empty: !String(autoValue(field)).trim(),
    }))
);
const ownFields = computed(() =>
  templateFields.value.filter((field) => !field.auto)
);

// Auto fields grouped for display, keeping the back-end ordering.
const autoGroups = computed(() => {
  const groups = [];
  autoFields.value.forEach((field) => {
    const name = field.auto_group || "系统变量";
    let group = groups.find((item) => item.name === name);
    if (!group) {
      group = { name, fields: [] };
      groups.push(group);
    }
    group.fields.push(field);
  });
  return groups;
});

// --- Table-field helpers ---------------------------------------------------
function tableRows(field) {
  const rows = templateValues[field?.name];
  return Array.isArray(rows) ? rows : [];
}

function blankTableRow(field) {
  const row = {};
  (field?.columns || []).forEach((column) => { row[column] = ""; });
  return row;
}

function addTableRow(field) {
  if (!Array.isArray(templateValues[field.name])) templateValues[field.name] = [];
  templateValues[field.name].push(blankTableRow(field));
}

function removeTableRow(field, index) {
  const rows = tableRows(field);
  if (index >= 0 && index < rows.length) rows.splice(index, 1);
}

function tableComplete(field) {
  const rows = tableRows(field);
  if (!rows.length) return false;
  return rows.every((row) =>
    (field.columns || []).every((column) => String(row?.[column] ?? "").trim() !== "")
  );
}

function filledValue(field) {
  if (field.kind === "table") return tableComplete(field);
  return String(templateValues[field.name] ?? "").trim() !== "";
}

const filledCount = computed(
  () => ownFields.value.filter(filledValue).length
);
const pendingFields = computed(() =>
  ownFields.value.filter((field) => !filledValue(field)).map((field) => field.name)
);

function effectiveValue(field) {
  if (field.kind === "table") return tableRows(field);
  return field.auto ? autoValue(field) : templateValues[field.name] ?? "";
}

const missingRequired = computed(() =>
  templateFields.value
    .filter((field) => field.required && !filledValue(field))
    .map((field) => field.name)
);

// Variables that stay empty because the underlying profile is incomplete.
const missingAuto = computed(() =>
  autoFields.value.filter((field) => field.empty && !isDeferred(field))
);

function markTouched() {
  // Values are resolved live from their source now, so no dirty tracking.
}

async function loadTemplateFields() {
  templateFields.value = [];
  templateFillable.value = false;
  templateReason.value = "";
  Object.keys(templateValues).forEach((key) => delete templateValues[key]);
  Object.keys(autoOverrides).forEach((key) => delete autoOverrides[key]);
  if (!form.template_id) return;
  fieldsLoading.value = true;
  try {
    const response = await api.get(`/templates/${form.template_id}/fields`);
    templateFields.value = response.data.items || [];
    templateFillable.value = Boolean(response.data.fillable);
    templateReason.value = response.data.reason || "";
    // Only template-specific fields get an input box; automatic variables are
    // resolved live from the company profile and the selected counterparty.
    templateFields.value.forEach((field) => {
      if (field.auto) return;
      templateValues[field.name] = field.kind === "table" ? [] : "";
    });
  } catch (error) {
    templateReason.value = error.message || "字段识别失败。";
  } finally {
    fieldsLoading.value = false;
  }
}

// Contract context lets the back end resolve company / counterparty / date
// variables identically to how it does when the contract is saved.
function contractContext() {
  return {
    contract_no: contractNo.value,
    title: form.title,
    counterparty: form.counterparty,
    amount: form.amount,
    pricing_type: form.pricing_type,
    fee_items: feeItemsEnabled.value
      ? feeItems.map((row) => ({
          item_name: row.item_name,
          pricing_basis: row.pricing_basis || "fixed",
          unit_price: row.unit_price,
          price_unit: row.price_unit || "",
          price_note: row.price_note || "",
        }))
      : [],
    currency: form.currency,
    start_date: form.start_date,
    signed_date: form.signed_date,
    end_date: form.end_date,
    department: form.department,
    remark: form.remark,
  };
}

// Values sent to render / save: typed fields plus manual overrides only.
// Untouched auto variables are left out so the back end resolves the latest
// profile value; overridden ones are sent so the user's edit wins.
function collectValues() {
  // Unwrap Vue proxies and clone table rows so POST bodies stay plain JSON.
  const values = {};
  Object.keys(templateValues).forEach((name) => {
    const value = templateValues[name];
    values[name] = Array.isArray(value)
      ? value.map((row) => ({ ...row }))
      : value;
  });
  Object.keys(autoOverrides).forEach((name) => {
    values[name] = autoOverrides[name];
  });
  // 处理费明细作为「处理费用」表格变量注入正文渲染。
  if (feeItemsEnabled.value && feeItems.length) {
    values["处理费用"] = feeItems.map((row) => {
      const market = isMarketFeeRow(row);
      const basis = feeBasisOptions.value.find((b) => b.value === (row.pricing_basis || "fixed"));
      return {
        项目: row.item_name,
        计价方式: basis?.label || (market ? "交易时市场行情价" : "固定单价"),
        单价: market ? "市场行情价" : row.unit_price,
        单位: row.price_unit || "",
        说明: market ? (row.price_note || "") : "",
      };
    });
  }
  return values;
}

async function downloadFilled() {
  if (!selectedTemplate.value || !templateFillable.value) {
    ElMessage.warning("请先选择一个可填写的模板（DOCX / DOC / PDF）。");
    return;
  }
  downloadingWord.value = true;
  try {
    const base = (selectedTemplate.value.name || "合同模板").replace(/[\\/:*?"<>|]/g, "");
    await downloadPost(
      `/templates/${form.template_id}/render/docx`,
      { values: collectValues(), contract: contractContext() },
      `${base}（已填写）.docx`
    );
    ElMessage.success("已填写模板已开始下载。");
  } catch (error) {
    ElMessage.error(error.message || "下载失败。");
  } finally {
    downloadingWord.value = false;
  }
}

function pdfPayload() {
  return {
    values: collectValues(),
    contract: contractContext(),
    seal: companyHasSeal.value && useSeal.value,
    // Sealing previews are bound to an existing editable contract; new
    // contracts preview unsealed until saved.
    ...(isEdit.value ? { contract_id: contractId.value } : {}),
  };
}

function releasePdfUrl() {
  if (pdfUrl.value) {
    URL.revokeObjectURL(pdfUrl.value);
    pdfUrl.value = "";
  }
}

// ---- 统一 PDF 入口：所有预览 / 打印 / 下载都走这里 -----------------------
// kind = "source"：原始 doc/docx/pdf 模板，由排版引擎直接转换，与 WPS 打开一致
// kind = "filled"：填写后的合同正文，与保存时归档的正文同一渲染路径
// 两条路径都返回真正的 PDF（WPS/LibreOffice 排版），不再使用有损的 HTML 提取。
async function makePdf(kind) {
  if (!form.template_id) {
    ElMessage.warning("请先选择合同模板。");
    return null;
  }
  if (kind === "filled" && !templateFillable.value) {
    ElMessage.warning("当前模板不支持在线填写。");
    return null;
  }
  const path = kind === "source"
    ? `/templates/${form.template_id}/preview-source/pdf`
    : `/templates/${form.template_id}/render/pdf`;
  const payload = kind === "source" ? {} : pdfPayload();
  try {
    return await fetchBlob(path, payload);
  } catch (error) {
    ElMessage.error(error.message || "生成 PDF 失败。");
    return null;
  }
}

// 方法 1 · 预览：原始 doc/docx（source）或填写后的合同 PDF（filled）
async function previewDocument(kind) {
  pdfPreviewing.value = true;
  try {
    const blob = await makePdf(kind);
    if (!blob) return;
    releasePdfUrl();
    pdfUrl.value = URL.createObjectURL(blob);
    pdfPreviewMode.value = kind;
    pdfPreviewOpen.value = true;
  } finally {
    pdfPreviewing.value = false;
  }
}

// 方法 2 · 打印：后端把 WPS 生成的合同 PDF 逐页转成内嵌图片的 A4 打印页，
// 页面加载后自动唤起打印对话框。打印内容 100% 是合同，样式与 WPS 一致。
// kind="source" 打印模板原样，否则打印填写后的合同正文。
async function printDocument(kind) {
  kind = kind === "source" ? "source" : "filled";
  if (!form.template_id) {
    ElMessage.warning("请先选择合同模板。");
    return;
  }
  printing.value = true;

  // 同步开窗，避免 await 后用户手势过期被浏览器拦截。
  const win = window.open("", "_blank");
  if (!win) {
    printing.value = false;
    ElMessage.warning("打印窗口被浏览器拦截，请允许本站点弹出窗口后重试。");
    return;
  }

  try {
    const payload = kind === "source"
      ? { kind: "source" }
      : { ...pdfPayload(), kind: "filled" };
    const blob = await fetchBlob(`/templates/${form.template_id}/print/html`, payload);
    const html = await blob.text();
    win.document.open();
    win.document.write(html);
    win.document.close();
    win.focus();
    ElMessage.info("打印窗口已打开，请在对话框中确认打印；若未自动弹出请按 Ctrl+P。");
  } catch (error) {
    win.close();
    ElMessage.error(error?.message || "打印失败。");
  } finally {
    printing.value = false;
  }
}

function openPdfInNewTab() {
  if (!pdfUrl.value) return;
  const win = window.open(pdfUrl.value, "_blank");
  if (!win) ElMessage.warning("预览窗口被浏览器拦截，请允许弹出窗口后重试。");
}

// 下载复用统一 PDF 入口，保证下载内容与预览完全一致。
async function downloadPdf(kind) {
  downloadingPdf.value = true;
  try {
    const blob = await makePdf(kind);
    if (!blob) return;
    const name = selectedTemplate.value?.name || (kind === "source" ? "模板" : "合同");
    const base = String(name).replace(/[\\/:*?"<>|]/g, "");
    const link = document.createElement("a");
    const url = URL.createObjectURL(blob);
    link.href = url;
    link.download = kind === "source" ? `${base}（模板原样）.pdf` : `${base}.pdf`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } finally {
    downloadingPdf.value = false;
  }
}

// Restored values from an existing contract, merged after fields are loaded.
const pendingValues = ref(null);

async function onTemplateChange() {
  // A template belongs to one contract type; adopting it saves a choice and
  // keeps the template list and the saved contract consistent.
  const picked = selectedTemplate.value;
  if (picked && picked.contract_type && form.contract_type !== picked.contract_type) {
    form.contract_type = picked.contract_type;
  }
  await loadTemplateFields();
  if (pendingValues.value) {
    restorePendingValues();
  }
}

// Restore a saved contract's values. Typed fields go to templateValues;
// saved auto variables become manual overrides when they differ from the
// currently resolved system value, so a hand-edited value survives reload.
function restorePendingValues() {
  Object.entries(pendingValues.value || {}).forEach(([key, value]) => {
    if (key in templateValues) {
      templateValues[key] = value;
      return;
    }
    const field = templateFields.value.find((f) => f.name === key && f.auto);
    if (field && String(value ?? "") !== String(systemAutoValue(field) ?? "")) {
      autoOverrides[key] = value;
    }
  });
  pendingValues.value = null;
}

function clearTemplate() {
  form.template_id = "";
  onTemplateChange();
}

// Creating a contract: picking a type with exactly one matching template
// applies it automatically, so the template is used without extra clicks.
async function onContractTypeChange() {
  if (isEdit.value || isExternal.value || form.template_id) return;
  const matches = availableTemplates.value.filter((t) => t.contract_type === form.contract_type);
  if (matches.length === 1) {
    form.template_id = String(matches[0].id);
    await onTemplateChange();
    if (templateFields.value.length) {
      ElMessage.info(`已自动套用模板「${matches[0].name}」`);
    } else {
      form.template_id = "";
      await onTemplateChange();
    }
  }
}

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

async function loadRenewalSource() {
  loading.value = true;
  try {
    const response = await api.get(`/contracts/${renewFromId.value}`);
    const data = response.data;
    const source = data.contract;
    // Carry over every editable field, then shift the term forward: the new
    // contract starts the day after the old expiry and keeps its duration.
    const newStart = renewalStart(source.end_date);
    Object.assign(form, {
      title: `${source.title}（续签）`,
      contract_type: source.contract_type,
      counterparty: source.counterparty,
      amount: source.amount ?? "",
      pricing_type: source.pricing_type || "fixed_total",
      currency: source.currency || "CNY",
      start_date: newStart,
      signed_date: today(),
      end_date: renewalEnd(source.start_date, source.end_date, newStart),
      department: source.department || "",
      group_name: source.group_name || "",
      template_id: source.template_id ? String(source.template_id) : "",
      remark: source.remark || "",
      signer: source.signer || "",
      tags: [...(data.tags || data.waste_types || [])],
    });
    loadFeeItems(data.fee_items || source.fee_items);
    contractNo.value = "";
    titleTouched.value = true;
    useSeal.value = source.seal_enabled !== 0 && source.seal_enabled !== false;
    pendingValues.value = data.template_values || null;
    if (form.template_id) await loadTemplateFields();
    if (pendingValues.value) restorePendingValues();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

async function load() {
  if (isRenew.value) {
    await loadRenewalSource();
    return;
  }
  if (!contractId.value) {
    const memo = readMemo();
    form.currency = meta.value.dicts?.currency?.find((c) => c.is_default)?.value || "CNY";
    form.pricing_type = pricingTypes.value.find((p) => p.is_default)?.value || "fixed_total";
    form.department = memo.department || session.user?.department || "";
    form.group_name = memo.group_name || "";
    form.start_date = today();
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
      pricing_type: contract.pricing_type || "fixed_total",
      currency: contract.currency || "CNY",
      start_date: contract.start_date || "",
      signed_date: contract.signed_date || "",
      end_date: contract.end_date || "",
      department: contract.department || "",
      group_name: contract.group_name || "",
      template_id: contract.template_id ? String(contract.template_id) : "",
      remark: contract.remark || "",
      signer: contract.signer || "",
      tags: [...(data.tags || data.waste_types || [])],
    });
    loadFeeItems(data.fee_items);
    contractNo.value = contract.contract_no || "";
    titleTouched.value = true;
    useSeal.value = contract.seal_enabled !== 0 && contract.seal_enabled !== false;
    pendingValues.value = data.template_values || null;
    if (form.template_id) await loadTemplateFields();
    if (pendingValues.value) {
      restorePendingValues();
    }
    if (!data.permissions.can_edit) {
      ElMessage.warning("当前状态不可编辑，已切换为只读。");
    }
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

function onAttachmentChange(_file, fileList) {
  files.attachment = (fileList || []).map((item) => item.raw).filter(Boolean);
}

function onAttachmentExceed() {
  ElMessage.warning(`其他附件最多上传 ${attachmentRules.value.max_count} 个文件，请分批上传（可在数据字典调整上限）。`);
}

function onSealedChange(_file, fileList) {
  files.sealed_scan = fileList.map((item) => item.raw).filter(Boolean);
}

function onSealedRemove(_file, fileList) {
  files.sealed_scan = fileList.map((item) => item.raw).filter(Boolean);
}

function onSealedExceed() {
  ElMessage.warning("盖章件最多上传 9 个文件，请合并或分批上传。");
}

async function submit(mode = "draft") {
  const fieldError = firstFieldError(form, {
    title: "合同标题", counterparty: "相对方", signer: "签署人", remark: "备注",
  });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (!formRef.value) return;
  const amountText = String(form.amount ?? "").trim();
  if (isUnitOnly.value) {
    if (amountText) {
      ElMessage.warning("按量计费的合同金额应留空，只有付款金额才计入统计。");
      return;
    }
  } else if (!isPositiveAmount(form.amount)) {
    ElMessage.warning("付款金额必须是大于 0 的数字（最多两位小数）。");
    return;
  }
  if (feeItemsEnabled.value) {
    if (!feeItems.length) {
      ElMessage.warning("请至少填写一项处理费用。");
      return;
    }
    for (let i = 0; i < feeItems.length; i += 1) {
      const row = feeItems[i];
      if (!String(row.item_name || "").trim()) {
        ElMessage.warning(`处理费用第 ${i + 1} 项请选择处理项目。`);
        return;
      }
      if (!isMarketFeeRow(row) && !isNonNegativeAmount(row.unit_price)) {
        ElMessage.warning(`处理费用第 ${i + 1} 项的单价必须是数字（可为 0，最多两位小数）。`);
        return;
      }
    }
  }
  if (isExternal.value && !files.sealed_scan.length) {
    ElMessage.error("请上传对方盖章的合同扫描件或照片（PDF / JPG / PNG）。");
    return;
  }
  try {
    await formRef.value.validate();
  } catch (error) {
    return;
  }
  // Mandatory template fields are enforced, not just warned about.
  if (!isExternal.value && form.template_id && missingRequired.value.length) {
    const names = missingRequired.value.join("、");
    ElMessage.error(`模板必填字段未填写：${names}`);
    return;
  }

  // Other template fields are optional, but an explicit prompt prevents
  // creating a contract with an obviously incomplete body.
  if (!isExternal.value && form.template_id && pendingFields.value.length) {
    const names = pendingFields.value.slice(0, 5).join("、");
    const rest = pendingFields.value.length > 5 ? " 等" : "";
    try {
      await ElMessageBox.confirm(
        `还有 ${pendingFields.value.length} 个模板字段未填写：${names}${rest}。仍要保存吗？`,
        "模板字段未填写完整",
        { type: "warning", confirmButtonText: "仍然保存", cancelButtonText: "返回填写" }
      );
    } catch (error) {
      return;
    }
  }
  saving.value = true;
  uploadPercent.value = 0;
  try {
    if (isExternal.value) {
      const payload = new FormData();
      Object.entries(form).forEach(([key, value]) => {
        if (Array.isArray(value)) {
          value.forEach((item) => payload.append(key, item));
        } else if (value !== "" && value !== null) {
          payload.append(key, value);
        }
      });
      files.sealed_scan.forEach((file) => payload.append("sealed_scan", file));
      files.attachment.forEach((file) => payload.append("attachment", file));
      if (isRenew.value) payload.append("renewed_from_id", renewFromId.value);
      if (feeItemsEnabled.value) {
        payload.append(
          "fee_items",
          JSON.stringify(
            feeItems.map((row) => ({
              item_name: row.item_name,
              pricing_basis: row.pricing_basis || "fixed",
              unit_price: row.unit_price,
              price_unit: row.price_unit || "",
              price_note: row.price_note || "",
            }))
          )
        );
      }
      payload.append("submit", mode === "submit" ? "1" : "0");
      const response = await api.uploadWithProgress(
        "/contracts/external", payload, (p) => { uploadPercent.value = p; }
      );
      const warnings = response.data.warnings || [];
      ElMessage.success(response.message || "外部合同已登记。");
      warnings.forEach((item) => ElMessage.warning(item));
      router.replace(`/contracts/${response.data.id}`);
      return;
    }

    const payload = {
      ...form,
      template_id: form.template_id || null,
      template_values: form.template_id ? collectValues() : null,
      fee_items: feeItemsEnabled.value
        ? feeItems.map((row) => ({
            item_name: row.item_name,
            pricing_basis: row.pricing_basis || "fixed",
            unit_price: row.unit_price,
            price_unit: row.price_unit || "",
            price_note: row.price_note || "",
          }))
        : [],
      seal: companyHasSeal.value && useSeal.value,
    };
    if (isRenew.value) payload.renewed_from_id = renewFromId.value;
    if (isEdit.value) {
      const response = await api.put(`/contracts/${contractId.value}`, payload);
      writeMemo();
      ElMessage.success(response.message || "合同已更新。");
      router.replace(`/contracts/${contractId.value}`);
    } else {
      const response = await api.post("/contracts", payload);
      writeMemo();
      const newId = response.data.id;
      if (mode === "submit") {
        // Create-and-submit in one flow: no detour through the detail page.
        try {
          await api.post(`/contracts/${newId}/submit`);
          ElMessage.success(
            isRenew.value ? "续期合同已创建并提交审批。" : "合同已创建并提交审批。"
          );
        } catch (error) {
          ElMessage.warning(
            `合同已保存为草稿，但提交审批失败：${error.message || "请稍后重试"}`
          );
        }
      } else {
        ElMessage.success(
          response.message || (isRenew.value ? "续期合同已保存为草稿。" : "合同已创建。")
        );
      }
      router.replace(`/contracts/${newId}`);
    }
  } catch (error) {
    const detail = error.errors?.length ? error.errors.join("；") : error.message;
    ElMessage.error(detail);
  } finally {
    saving.value = false;
    uploadPercent.value = 0;
  }
}

onMounted(async () => {
  // Refresh company / counterparty profiles so the auto-filled variables use
  // the latest data instead of whatever the session cached at login.
  try {
    await loadBootstrap(true);
  } catch (error) {
    /* offline refresh is optional; the cached payload still works */
  }
  await load();
  // "用此模板新建合同" links here with ?template=<id>.
  const preset = route.query.template;
  if (preset && !isExternal.value && !form.template_id) {
    if (templates.value.some((t) => String(t.id) === String(preset))) {
      form.template_id = String(preset);
      if (selectedTemplate.value) {
        if (!form.contract_type) form.contract_type = selectedTemplate.value.contract_type;
        // "用此模板新建合同" carries the template's classification over so the
        // counterparty list is filtered from the very first screen.
        if (!form.group_name && selectedTemplate.value.group_name) {
          form.group_name = selectedTemplate.value.group_name;
        }
        if (!form.tags.length && (selectedTemplate.value.tags || []).length) {
          form.tags = pruneTagsForGroup(
            selectedTemplate.value.tags, tagOptions.value, form.group_name
          );
        }
      }
      await onTemplateChange();
    }
  }
});
</script>

<template>
  <div v-loading="loading">
    <div v-if="isEdit || isRenew || isExternal" class="page-heading">
      <div class="page-actions">
        <el-button @click="router.back()"><el-icon><Back /></el-icon>返回</el-button>
      </div>
    </div>

    <el-form ref="formRef" :model="form" :rules="rules" label-position="top">
      <div class="panel mb filter-start">
        <div class="panel-head">
          <span class="panel-title"><el-icon><Collection /></el-icon>01 · 分组与标签（先选，后续选项自动过滤）</span>
          <span class="tool-hint">分组/标签也可在「分组维护」与「标签管理」中维护</span>
        </div>
        <div class="panel-body">
          <el-row :gutter="16">
            <el-col :xs="24" :sm="12" :md="6">
              <el-form-item label="分组">
                <el-select v-model="form.group_name" clearable filterable placeholder="不分组（通用）" style="width: 100%">
                  <el-option v-for="g in groups" :key="g.id" :label="g.name" :value="g.name" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="12">
              <el-form-item>
                <template #label>
                  合同标签
                  <HintTip content="可多选；选择分组后只显示该分组的标签（未分组标签仍可选）。下方模板与相对方会按这里的分组和标签过滤。" />
                </template>
                <el-select
                  v-model="form.tags"
                  multiple
                  collapse-tags
                  collapse-tags-tooltip
                  clearable
                  placeholder="可多选，用于过滤模板与相对方"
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
            </el-col>
            <el-col :xs="24" :md="6">
              <div class="filter-meta">
                <el-checkbox v-model="strictGroupFilter">仅看本分组（排除通用项）</el-checkbox>
                <div v-if="filterActive" class="tool-hint filter-hint">{{ filterHint }}</div>
                <el-button v-if="filterActive" link type="primary" @click="form.group_name = ''; form.tags = []">
                  清除筛选条件
                </el-button>
              </div>
            </el-col>
          </el-row>
        </div>
      </div>

      <div v-if="!isExternal" class="panel mb template-start">
        <div class="panel-head">
          <span class="panel-title"><el-icon><Files /></el-icon>02 · 合同类型与模板</span>
          <span class="tool-hint">先定类型，模板按类型、分组和标签筛选；选中模板会自动带入类型与填写表单</span>
        </div>
        <div class="panel-body">
          <el-row :gutter="16">
            <el-col :xs="24" :md="6">
              <el-form-item label="合同类型" prop="contract_type">
                <el-select v-model="form.contract_type" placeholder="请选择" @change="onContractTypeChange">
                  <el-option v-for="t in types" :key="t.value" :label="t.label" :value="t.value" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="11">
              <el-form-item label="合同模板">
                <el-select
                  v-model="form.template_id"
                  clearable
                  filterable
                  placeholder="不使用模板，直接手填"
                  style="width: 100%"
                  @change="onTemplateChange"
                >
                  <el-option
                    v-for="t in availableTemplates"
                    :key="t.id"
                    :label="t.name"
                    :value="String(t.id)"
                  >
                    <span>{{ t.name }}</span>
                    <span class="tool-hint" style="float: right">
                      {{ [t.group_name || '通用', t.contract_type].filter(Boolean).join(' · ') }}
                    </span>
                  </el-option>
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="7">
              <div class="template-meta">
                <template v-if="form.template_id">
                  <el-tag v-if="templateFields.length" size="small" effect="plain" type="success">
                    {{ templateFields.length }} 个字段 · 专属 {{ ownFields.length }}
                  </el-tag>
                  <el-tag v-else-if="fieldsLoading" size="small" effect="plain">识别中…</el-tag>
                  <el-button link type="primary" :loading="pdfPreviewing" @click="previewDocument('source')">
                    <el-icon><View /></el-icon>预览模板
                  </el-button>
                  <el-button link @click="clearTemplate">清除</el-button>
                </template>
                <span v-else class="tool-hint">未选择模板时，合同仅保存基本信息。</span>
              </div>
            </el-col>
          </el-row>
          <div v-if="!availableTemplates.length" class="tool-hint">
            当前筛选条件下暂无可用模板：可清除分组/标签筛选，或到「模板管理」上传并关联分组与标签。
          </div>
        </div>
      </div>

      <div class="panel mb">
        <div class="panel-head">
          <span class="panel-title"><el-icon><Document /></el-icon>03 · 合同主体</span>
          <span class="tool-hint">标题会按相对方与类型自动建议，可直接修改</span>
        </div>
        <div class="panel-body">
          <el-row :gutter="16">
            <el-col :xs="24">
              <el-form-item label="合同标题" prop="title">
                <el-input
                  v-model="form.title"
                  placeholder="例如：2026 年度云服务采购合同"
                  @input="titleTouched = true"
                />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="12">
              <el-form-item label="相对方" prop="counterparty">
                <el-select
                  v-model="form.counterparty"
                  filterable
                  allow-create
                  clearable
                  default-first-option
                  placeholder="选择或输入相对方（按上方分组/标签过滤）"
                  style="width: 100%"
                >
                  <el-option
                    v-for="cp in availableCounterparties"
                    :key="cp.id || cp.name"
                    :label="cp.name"
                    :value="cp.name"
                  >
                    <span>{{ cp.name }}</span>
                    <span class="tool-hint" style="float: right">
                      {{ [cp.group_name || '通用', cp.category].filter(Boolean).join(' · ') }}
                    </span>
                  </el-option>
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="6">
              <el-form-item :label="isUnitOnly ? '金额（按量模式留空）' : '付款金额'">
                <el-input v-model="form.amount" :placeholder="isUnitOnly ? '留空' : '0.00'" :disabled="isUnitOnly">
                  <template #prefix>¥</template>
                </el-input>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="6">
              <el-form-item label="币种">
                <el-select v-model="form.currency">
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
            <el-col :xs="24" :sm="12" :md="16">
              <div class="tool-hint" style="padding-top: 6px; line-height: 1.5">
                <template v-if="isUnitOnly">
                按量计费：付款金额留空，仅登记各处理项目的计价依据（固定单价如污泥 800 元/吨，或交易时市场行情价）；实际消费金额不参与统计。
                </template>
                <template v-else-if="form.pricing_type === 'mixed'">
                  付款+按量：填写付款金额（计入统计）并登记各处理项目单价；处理费仅作商务条款，不计入统计。
                </template>
                <template v-else>
                  付款：金额即签约应付金额，计入台账、看板与金额大写；不登记处理费单价。
                </template>
              </div>
            </el-col>
          </el-row>
          <el-row v-if="feeItemsEnabled">
            <el-col :span="24">
              <div class="fee-items">
                <div class="fee-items-head">
                  <span class="tool-hint">处理费用明细（项目仅可选上方已勾选的合同标签，可多项；可选固定单价或交易时市场行情价；单价不计入金额统计）</span>
                  <el-button link type="primary" @click="addFeeItem"><el-icon><Plus /></el-icon>添加一项</el-button>
                </div>
                <div v-if="!feeItemOptions.length" class="tool-hint fee-empty-hint">
                  <template v-if="!tagOptions.length">暂无标签，请先到「标签管理」创建处理项目标签。</template>
                  <template v-else>请先在上方「合同标签」勾选相关标签，处理项目将只从已勾选标签中选择。</template>
                </div>
                <div v-for="(row, index) in feeItems" :key="index" class="fee-item-row">
                  <el-select
                    v-model="row.item_name"
                    filterable
                    clearable
                    placeholder="从已勾选标签中选择处理项目"
                    style="width: 25%"
                  >
                    <el-option
                      v-for="opt in feeItemOptions"
                      :key="opt.value || opt.label"
                      :label="opt.label || opt.value"
                      :value="opt.value || opt.label"
                    />
                  </el-select>
                  <el-select v-model="row.pricing_basis" style="width: 19%">
                    <el-option
                      v-for="b in feeBasisOptions"
                      :key="b.value"
                      :label="b.label"
                      :value="b.value"
                    />
                  </el-select>
                  <el-input
                    v-if="!isMarketFeeRow(row)"
                    v-model="row.unit_price"
                    placeholder="单价 0.00"
                    style="width: 18%"
                  >
                    <template #prefix>¥</template>
                  </el-input>
                  <el-input
                    v-else
                    v-model="row.price_note"
                    placeholder="行情说明，如：按交易当日市场行情价"
                    maxlength="200"
                    style="width: 25%"
                  />
                  <el-input
                    v-model="row.price_unit"
                    placeholder="单位（吨/立方米）"
                    maxlength="20"
                    :style="{ width: isMarketFeeRow(row) ? '16%' : '22%' }"
                  />
                  <el-button link type="danger" @click="removeFeeItem(index)"><el-icon><Delete /></el-icon></el-button>
                </div>
              </div>
            </el-col>
          </el-row>
        </div>
      </div>

      <div class="panel mb">
        <div class="panel-head">
          <span class="panel-title"><el-icon><Calendar /></el-icon>04 · 日期与签署</span>
          <span class="tool-hint">起止日期选填 <HintTip content="一次性服务合同可不填起止日期，仅填签订日期即可。" /></span>
        </div>
        <div class="panel-body">
          <el-row :gutter="16">
            <el-col :xs="24" :sm="12" :md="6">
              <el-form-item label="开始日期">
                <el-date-picker
                  v-model="form.start_date"
                  type="date"
                  value-format="YYYY-MM-DD"
                  :placeholder="isOneOff ? '一次性服务可不填' : (isExternal ? '选择日期' : '选择日期（选填）')"
                  style="width: 100%"
                />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="6">
              <el-form-item label="签订日期" :prop="isExternal ? 'signed_date' : undefined">
                <el-date-picker
                  v-model="form.signed_date"
                  type="date"
                  value-format="YYYY-MM-DD"
                  :placeholder="isExternal ? '选择日期' : '选择日期（选填）'"
                  style="width: 100%"
                />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="6">
              <el-form-item label="结束日期" :prop="isExternal ? 'end_date' : undefined">
                <el-date-picker
                  v-model="form.end_date"
                  type="date"
                  value-format="YYYY-MM-DD"
                  :placeholder="isOneOff ? '一次性服务可不填' : (isExternal ? '选择日期' : '选择日期（选填）')"
                  style="width: 100%"
                />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12" :md="6">
              <el-form-item label="所属部门">
                <el-select v-model="form.department" filterable allow-create clearable placeholder="选择或输入部门">
                  <el-option v-for="d in departments" :key="d.id" :label="d.label" :value="d.name" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col v-if="isExternal" :xs="24" :sm="12" :md="6">
              <el-form-item label="签署人">
                <el-input v-model="form.signer" :placeholder="session.user?.display_name" />
              </el-form-item>
            </el-col>
          </el-row>
        </div>
      </div>

      <div v-if="!isExternal && form.template_id" class="panel mb">
        <div class="panel-head">
          <span class="panel-title"><el-icon><EditPen /></el-icon>05 · 模板填写与打印</span>
          <span v-if="selectedTemplate" class="tool-hint">
            模板：{{ selectedTemplate.name }}　专属字段已填 {{ filledCount }}/{{ ownFields.length }}
          </span>
        </div>
        <div class="panel-body" v-loading="fieldsLoading">
          <template v-if="templateFillable">
            <div v-if="autoFields.length" class="link-note">
              <el-icon><Link /></el-icon>
              <div class="link-note-body">
                <div class="link-note-title">
                  {{ autoFields.length }} 个变量自动填充，可手动覆盖 <HintTip content="已显示当前值；手动修改后不再随档案自动更新，可点还原恢复。" />
                </div>
                <div v-for="group in autoGroups" :key="group.name" class="auto-group">
                  <span class="auto-group-name">{{ group.name }}</span>
                  <el-row :gutter="10">
                    <el-col
                      v-for="item in group.fields"
                      :key="item.name"
                      :xs="24"
                      :sm="12"
                      :md="8"
                    >
                      <el-form-item class="auto-edit-item" :label="item.name">
                        <el-input
                          :model-value="item.value"
                          size="small"
                          clearable
                          :placeholder="isDeferred(item) ? (item.auto_source === 'contract.amount_upper' ? '填写金额后生成' : '保存后生成') : (item.empty ? '自动值为空，可手动填写' : '自动填充')"
                          @update:model-value="(val) => setAutoOverride(item, val)"
                        >
                          <template v-if="item.overridden" #suffix>
                            <el-tooltip content="已手动修改，点击还原为自动值" placement="top">
                              <el-button
                                link
                                type="warning"
                                size="small"
                                class="auto-reset-btn"
                                @click="resetAutoOverride(item)"
                              >还原</el-button>
                            </el-tooltip>
                          </template>
                        </el-input>
                      </el-form-item>
                    </el-col>
                  </el-row>
                </div>
                <div v-if="missingAuto.length" class="auto-warn">
                  <div>
                    有 {{ missingAuto.length }} 个变量为空：
                    {{ missingAuto.map((f) => f.name).join("、") }}
                  </div>
                  <div class="auto-warn-actions">
                    <el-button link type="primary" size="small" @click="$router.push('/admin/company')">
                      维护公司信息
                    </el-button>
                    <el-button link type="primary" size="small" @click="$router.push('/counterparties')">
                      维护相对方档案
                    </el-button>
                  </div>
                </div>
              </div>
            </div>
            <el-alert
              v-if="missingRequired.length"
              type="error"
              :closable="false"
              show-icon
              :title="`还有 ${missingRequired.length} 个必填字段未填写：${missingRequired.join('、')}`"
              style="margin-bottom: 12px"
            />
            <div class="tool-hint" style="margin-bottom: 12px">
              模板专有字段（带 <span style="color: #dc2626">*</span> 为必填） <HintTip content="仅列出模板特有字段，与合同信息重复的已合并、改上方即可同步。必填项未填不能保存；保存时正文归档为草稿，审批通过后定为一个版本。" />
            </div>
            <el-row :gutter="16">
              <el-col
                v-for="field in ownFields"
                :key="field.name"
                :xs="24"
                :sm="field.kind === 'textarea' || field.kind === 'table' ? 24 : 12"
                :md="field.kind === 'textarea' || field.kind === 'table' ? 24 : 8"
              >
                <div v-if="field.kind === 'table'" class="table-field">
                  <div class="table-field-head">
                    <span class="table-field-title">
                      {{ field.name }}
                      <span v-if="field.required" style="color: #dc2626">*</span>
                    </span>
                    <span class="tool-hint">已填 {{ tableRows(field).length }} 行</span>
                  </div>
                  <DataTable :auto-height="false" :paginated="false" v-if="!isMobile" :data="tableRows(field)" size="small" border empty-text="暂无数据行，请点击添加">
                    <el-table-column
                      v-for="column in field.columns || []"
                      :key="column"
                      :label="column"
                      min-width="120"
                    >
                      <template #default="{ row }">
                        <el-input
                          v-model="row[column]"
                          size="small"
                          :placeholder="`请输入${column}`"
                        />
                      </template>
                    </el-table-column>
                    <el-table-column label="操作" width="72" align="center">
                      <template #default="{ $index }">
                        <el-button link type="danger" size="small" @click="removeTableRow(field, $index)">
                          删除
                        </el-button>
                      </template>
                    </el-table-column>
                  </DataTable>
                  <div v-else class="table-mobile">
                    <div v-if="!tableRows(field).length" class="table-mobile-empty">
                      暂无数据行，请点击下方「添加一行」
                    </div>
                    <div
                      v-for="(row, rowIndex) in tableRows(field)"
                      :key="rowIndex"
                      class="table-mobile-row"
                    >
                      <div class="table-mobile-row-head">
                        <span>第 {{ rowIndex + 1 }} 行</span>
                        <el-button link type="danger" size="small" @click="removeTableRow(field, rowIndex)">
                          删除
                        </el-button>
                      </div>
                      <label
                        v-for="column in field.columns || []"
                        :key="column"
                        class="table-mobile-cell"
                      >
                        <span class="table-mobile-label">{{ column }}</span>
                        <el-input
                          v-model="row[column]"
                          size="small"
                          :placeholder="`请输入${column}`"
                        />
                      </label>
                    </div>
                  </div>
                  <div class="table-field-foot">
                    <el-button size="small" @click="addTableRow(field)">
                      <el-icon><Plus /></el-icon>添加一行
                    </el-button>
                    <span class="tool-hint" v-text="tableHint" />
                  </div>
                </div>
                <el-form-item v-else :label="field.name" :required="field.required">
                  <el-date-picker
                    v-if="field.kind === 'date'"
                    v-model="templateValues[field.name]"
                    type="date"
                    value-format="YYYY-MM-DD"
                    placeholder="选择日期"
                    style="width: 100%"
                    @change="markTouched(field.name)"
                  />
                  <el-select
                    v-else-if="field.kind === 'select'"
                    v-model="templateValues[field.name]"
                    clearable
                    filterable
                    allow-create
                    placeholder="请选择或输入"
                    style="width: 100%"
                    @change="markTouched(field.name)"
                  >
                    <el-option
                      v-for="option in field.options || []"
                      :key="option"
                      :label="option"
                      :value="option"
                    />
                  </el-select>
                  <el-input
                    v-else-if="field.kind === 'textarea'"
                    v-model="templateValues[field.name]"
                    type="textarea"
                    :rows="2"
                    :placeholder="`请输入${field.name}`"
                    @input="markTouched(field.name)"
                  />
                  <el-input
                    v-else
                    v-model="templateValues[field.name]"
                    :placeholder="`请输入${field.name}`"
                    @input="markTouched(field.name)"
                  />
                </el-form-item>
              </el-col>
            </el-row>
            <el-empty
              v-if="!ownFields.length"
              description="该模板的字段全部与合同信息对应，无需额外填写"
              :image-size="60"
            />
            <div class="template-actions">
              <template v-if="companyHasSeal">
                <el-switch
                  v-model="useSeal"
                  active-text="加盖本公司电子章"
                  class="seal-switch"
                />
              </template>
              <el-button
                v-else-if="session.meta?.permissions?.can_manage_company"
                link
                type="primary"
                @click="$router.push('/admin/company')"
              >
                上传本公司电子印章
              </el-button>
              <el-button type="primary" :loading="pdfPreviewing" @click="previewDocument('filled')">
                <el-icon><View /></el-icon>预览合同
              </el-button>
              <el-button :loading="printing" @click="printDocument('filled')">
                <el-icon><Printer /></el-icon>打印合同
              </el-button>
              <el-button :loading="downloadingPdf" @click="downloadPdf('filled')">
                <el-icon><Download /></el-icon>下载 PDF
              </el-button>
              <el-button :loading="downloadingWord" @click="downloadFilled">
                <el-icon><Download /></el-icon>下载已填写 Word
              </el-button>
            </div>
          </template>
          <el-alert
            v-else
            type="warning"
            :closable="false"
            show-icon
            :title="templateReason || '该模板暂无可填写字段。'"
          />
        </div>
      </div>

      <div class="panel mb">
        <div class="panel-head"><span class="panel-title"><el-icon><Box /></el-icon>05 · 归档信息</span></div>
        <div class="panel-body">
          <el-row :gutter="16">
            <el-col :xs="24">
              <el-form-item label="备注">
                <el-input v-model="form.remark" placeholder="可选" />
              </el-form-item>
            </el-col>
          </el-row>

          <el-row v-if="isExternal" :gutter="16">
            <el-col :xs="24" :md="12">
              <el-form-item label="对方盖章的合同扫描件 / 照片（必填，可多页）">
                <el-upload
                  :auto-upload="false"
                  multiple
                  :limit="9"
                  :accept="sealedRules.accept"
                  :on-change="onSealedChange"
                  :on-remove="onSealedRemove"
                  :on-exceed="onSealedExceed"
                >
                  <el-button><el-icon><Upload /></el-icon>选择扫描件或照片</el-button>
                  <template #tip>
                    <div class="tool-hint">
                      支持 {{ sealedExtText }}，可一次选择多张（最多 9 个）；第 1 个为主合同，其余按顺序记为续页。
                      登记后进入外部合同专属审批流程，审批通过自动变为「已签署」。格式可在数据字典「合同文件上传类型」调整。
                    </div>
                  </template>
                </el-upload>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="12">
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
                  <el-button><el-icon><Paperclip /></el-icon>选择附件</el-button>
                  <template #tip>
                    <div class="tool-hint">支持 {{ attachmentExtText }}；单文件 ≤ {{ attachmentRules.max_size_mb }}MB，最多 {{ attachmentRules.max_count }} 个；每个附件独立保存。</div>
                  </template>
                </el-upload>
              </el-form-item>
            </el-col>
          </el-row>
        </div>
      </div>

      <div v-if="isExternal && saving && uploadPercent > 0" class="form-upload-progress">
        <span>文件上传中 {{ uploadPercent }}%</span>
        <el-progress :percentage="uploadPercent" :stroke-width="14" :text-inside="true" style="flex: 1" />
      </div>
      <div class="form-actions">
        <template v-if="isEdit || isExternal">
          <template v-if="isExternal">
            <el-button type="primary" :loading="saving" @click="submit('submit')">
              <el-icon><Promotion /></el-icon>登记并提交审批
            </el-button>
            <el-button :loading="saving" @click="submit()">
              <el-icon><Check /></el-icon>保存草稿
            </el-button>
          </template>
          <el-button v-else type="primary" :loading="saving" @click="submit()">
            <el-icon><Check /></el-icon>保存修改
          </el-button>
        </template>
        <template v-else>
          <el-button type="primary" :loading="saving" @click="submit('submit')">
            <el-icon><Promotion /></el-icon>保存并提交审批
          </el-button>
          <el-button :loading="saving" @click="submit()">
            <el-icon><Check /></el-icon>保存草稿
          </el-button>
        </template>
        <el-button @click="router.back()">取消</el-button>
      </div>
    </el-form>

    <el-dialog
      v-model="pdfPreviewOpen"
      :title="pdfPreviewTitle"
      width="min(900px, 94vw)"
      class="pdf-preview-dialog"
      destroy-on-close
      @closed="releasePdfUrl"
    >
      <div class="pdf-preview-toolbar">
        <span class="tool-hint">{{ pdfPreviewHint }}</span>
        <div class="pdf-preview-buttons">
          <el-button link type="primary" @click="openPdfInNewTab">
            <el-icon><View /></el-icon>新窗口打开
          </el-button>
          <el-button link type="primary" :loading="printing" @click="printDocument(pdfPreviewMode)">
            <el-icon><Printer /></el-icon>打印
          </el-button>
          <el-button link type="primary" :loading="downloadingPdf" @click="downloadPdf(pdfPreviewMode)">
            <el-icon><Download /></el-icon>下载 PDF
          </el-button>
        </div>
      </div>
      <iframe v-if="pdfUrl" :src="pdfUrl" class="pdf-preview-frame" title="合同正文预览"></iframe>
      <el-skeleton v-else :rows="12" animated />
    </el-dialog>
  </div>
</template>

<style scoped>
.mb { margin-bottom: 14px; }
.form-actions { display: flex; gap: 10px; padding: 4px 0 20px; }
.form-upload-progress { display: flex; align-items: center; gap: 12px; padding: 4px 0 12px; font-size: 12px; color: var(--app-muted); }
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
.template-actions { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 4px; }
.link-note {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  margin-bottom: 12px;
  border: 1px dashed #a7f3d0;
  border-radius: 10px;
  background: #f0fdf4;
}
.link-note .el-icon { color: #059669; font-size: 16px; margin-top: 2px; }
.link-note-body { min-width: 0; width: 100%; }
.link-note-title { font-size: 12.5px; color: #065f46; line-height: 1.6; }
.link-note-tags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
.auto-group { margin-top: 10px; }
.auto-group-name {
  display: inline-block;
  font-size: 11.5px;
  color: #047857;
  font-weight: 600;
  margin-bottom: 2px;
}
.auto-edit-item { margin-bottom: 4px; }
.auto-edit-item :deep(.el-form-item__label) {
  font-size: 11.5px;
  color: #047857;
  padding-bottom: 2px;
}
.auto-edit-item :deep(.el-form-item__content) { line-height: normal; }
.auto-reset-btn { font-size: 11px; padding: 0 2px; height: auto; }
.auto-warn {
  margin-top: 8px;
  font-size: 12px;
  color: var(--app-warn-ink, #b45309);
  line-height: 1.6;
}
.auto-warn-actions { display: flex; gap: 14px; margin-top: 2px; }
.template-start .panel-head { align-items: flex-start; }
.filter-meta {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  min-height: 32px;
  padding-top: 28px;
}
.filter-hint { line-height: 1.5; }
.template-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  min-height: 32px;
  padding-top: 28px;
}
.pdf-preview-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}
.pdf-preview-buttons { display: flex; gap: 12px; }
.pdf-preview-frame {
  width: 100%;
  height: 68vh;
  min-height: 420px;
  border: 1px solid var(--app-border, #e5e7eb);
  border-radius: 8px;
  background: #fff;
}
.table-field {
  width: 100%;
  padding: 10px 12px 12px;
  border: 1px solid var(--app-line);
  border-radius: 10px;
  background: var(--app-surface, #fff);
}
.table-field-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 8px;
}
.table-field-title { font-weight: 700; color: var(--app-ink); }
.table-field-foot {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 10px;
}
.table-field-foot .tool-hint { flex: 1 1 260px; line-height: 1.6; }
.table-mobile { display: flex; flex-direction: column; gap: 10px; }
.table-mobile-empty {
  padding: 16px 10px;
  text-align: center;
  color: var(--app-muted);
  font-size: 12.5px;
  border: 1px dashed var(--app-line);
  border-radius: 8px;
}
.table-mobile-row {
  padding: 10px;
  border: 1px solid var(--app-line);
  border-radius: 8px;
  background: #fbfcfe;
}
.table-mobile-row-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
  font-size: 12.5px;
  font-weight: 700;
  color: var(--app-ink-soft);
}
.table-mobile-cell { display: block; margin-bottom: 8px; }
.table-mobile-cell:last-child { margin-bottom: 0; }
.table-mobile-label {
  display: block;
  margin-bottom: 4px;
  font-size: 12px;
  font-weight: 600;
  color: var(--app-muted);
}
.fee-items {
  border: 1px solid var(--app-border);
  border-radius: 8px;
  padding: 10px 12px;
  background: var(--app-surface-soft, #fff);
}
.fee-items-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}
.fee-empty-hint { padding: 4px 0; }
.fee-item-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.fee-item-row:last-child { margin-bottom: 0; }
@media (max-width: 768px) {
  .template-meta { padding-top: 0; }
  .pdf-preview-frame { height: 60vh; min-height: 320px; }
  .table-field { padding: 8px; }
  .table-field-head { flex-wrap: wrap; gap: 4px; }
  .table-field-foot { gap: 8px; }
  .table-field-foot .el-button { width: 100%; }
  .fee-item-row { flex-wrap: wrap; }
  .fee-item-row > * { width: 100% !important; }
}
</style>
