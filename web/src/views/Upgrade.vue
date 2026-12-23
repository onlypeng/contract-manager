<script setup>
import { firstFieldError } from "../validators";
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, logout } from "../api";
import { usePermissions } from "../permissions";
import { useDataRefresh } from "../asyncTable";
import DataTable from "../components/DataTable.vue";

const loading = ref(false);
const status = ref(null);
const fileList = ref([]);
const force = ref(false);
const uploading = ref(false);
const uploadRef = ref(null);
const checkLoading = ref(false);
const autoBusy = ref(false);
const checkResult = ref(null);
const checkError = ref("");

const settingsForm = reactive({ proxy: "", github_proxy: "" });
const settingsBusy = ref(false);

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// ---- Upgrade / restore progress -------------------------------------------
const progress = reactive({
  visible: false,
  status: "idle", // idle | running | success | failed
  kind: "",
  jobId: "",
  percent: 0,
  stage: "",
  message: "",
  error: "",
  errors: [],
  targetVersion: "",
  uploading: false,
});
let pollToken = 0;

const STAGE_LABELS = {
  prepare: "准备",
  check: "检查更新",
  download: "下载升级包",
  verify: "校验安装包",
  extract: "解压升级包",
  validate: "代码校验",
  backup: "备份数据库",
  preflight: "预检数据库迁移",
  migrate: "执行数据库迁移",
  switch: "切换程序版本",
  restore_db: "恢复数据库备份",
  restart: "重启服务",
  done: "完成",
  failed: "失败",
};

const { can } = usePermissions();
const canManage = computed(() => can("system_upgrade"));
const enabled = computed(() => Boolean(status.value?.enabled));
const history = computed(() => status.value?.history || []);

const progressTitle = computed(() =>
  progress.kind === "restore" ? "版本还原进度" : "升级进度"
);
const jobRunning = computed(() => progress.status === "running" || uploading.value || autoBusy.value);
const canSaveSettings = computed(() => canManage.value && !jobRunning.value);

function stageLabel(stage) {
  return STAGE_LABELS[stage] || stage || "";
}

function resetProgress(kind, targetVersion = "", message = "") {
  pollToken += 1;
  progress.status = "running";
  progress.kind = kind;
  progress.jobId = "";
  progress.percent = 2;
  progress.stage = "prepare";
  progress.message = message || "准备中…";
  progress.error = "";
  progress.errors = [];
  progress.targetVersion = targetVersion || "";
  progress.uploading = false;
  progress.visible = true;
}

function applyJob(job) {
  if (!job) return;
  if (job.id) progress.jobId = job.id;
  if (job.percent != null) {
    progress.percent = Math.max(0, Math.min(100, Number(job.percent) || 0));
  }
  if (job.message) progress.message = job.message;
  if (job.stage) progress.stage = job.stage;
  if (job.kind) progress.kind = job.kind;
  if (job.target_version) progress.targetVersion = job.target_version;
}

function forceReload() {
  // Hard reload with a cache-busting query so the browser reloads index.html
  // and the freshly deployed hashed assets instead of a cached page.
  const url = new URL(window.location.href);
  url.searchParams.set("_upgrade", String(Date.now()));
  window.location.replace(url.toString());
}

async function pollJob(jobId, targetVersion = "") {
  const token = ++pollToken;
  const startedAt = Date.now();
  let offlineSince = 0;
  while (Date.now() - startedAt < 180000) {
    if (token !== pollToken) return;
    await sleep(900);
    if (token !== pollToken) return;
    let job = null;
    try {
      const response = await api.get("/system/upgrade/progress");
      job = response.data?.job || null;
      offlineSince = 0;
    } catch (error) {
      // Service is restarting: keep polling until it answers again.
      if (!offlineSince) offlineSince = Date.now();
      if (progress.status === "running") {
        progress.stage = "restart";
        progress.percent = Math.max(progress.percent, 92);
        progress.message = "服务正在重启，等待新版本就绪…";
      }
      if (Date.now() - offlineSince > 90000) {
        progress.status = "failed";
        progress.error = "长时间无法连接服务，请点击「手动刷新页面」确认升级结果。";
        return;
      }
      continue;
    }
    if (job && job.id === jobId) {
      applyJob(job);
      if (job.status === "success") {
        progress.status = "success";
        progress.percent = 100;
        progress.stage = "done";
        progress.message = job.message || "升级完成，正在强制刷新页面…";
        progress.targetVersion = job.target_version || targetVersion || progress.targetVersion;
        await sleep(800);
        if (token === pollToken) forceReload();
        return;
      }
      if (job.status === "failed") {
        progress.status = "failed";
        progress.error = job.error || "升级失败";
        progress.errors = job.errors || [];
        progress.message = job.message || progress.error;
        ElMessage.error(progress.error);
        await load();
        return;
      }
    } else if (!job && targetVersion) {
      // No progress file survived (e.g. worker restarted without state):
      // compare the running version with the expected target.
      try {
        const statusResponse = await api.get("/system/upgrade");
        if (statusResponse.data?.version === targetVersion) {
          progress.status = "success";
          progress.percent = 100;
          progress.stage = "done";
          progress.message = `版本 ${targetVersion} 已生效，正在强制刷新页面…`;
          progress.targetVersion = targetVersion;
          await sleep(800);
          if (token === pollToken) forceReload();
          return;
        }
      } catch (error) {
        // Keep polling; service may still be starting.
      }
    }
  }
  if (token !== pollToken) return;
  if (progress.status === "running") {
    progress.status = "failed";
    progress.error = "升级任务超时未完成，请稍后刷新页面查看系统状态。";
  }
}

function resumeProgress(job) {
  resetProgress(job.kind || "auto", job.target_version || "", job.message || "任务进行中…");
  applyJob(job);
  pollJob(job.id, job.target_version || "");
}

// ---- Status / settings / update check -------------------------------------
function syncSettings(statusData) {
  const update = statusData?.update || {};
  settingsForm.proxy = update.proxy || "";
  settingsForm.github_proxy = update.github_proxy || "";
}

async function load({ silent = false } = {}) {
  if (!silent) loading.value = true;
  try {
    const response = await api.get("/system/upgrade");
    status.value = response.data;
    syncSettings(response.data);
    const job = response.data?.progress;
    if (job && job.status === "running" && !progress.visible) {
      resumeProgress(job);
    }
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    if (!silent) loading.value = false;
  }
}

async function saveSettings() {
  const fieldError = firstFieldError(settingsForm);
  if (fieldError) { ElMessage.warning(fieldError); return; }
  settingsBusy.value = true;
  try {
    const response = await api.put("/system/upgrade/settings", {
      proxy: settingsForm.proxy.trim(),
      github_proxy: settingsForm.github_proxy.trim(),
    });
    if (response.data?.settings) syncSettings({ update: response.data.settings });
    ElMessage.success(response.message || "在线升级网络设置已保存。");
    await load();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message || "保存设置失败");
  } finally {
    settingsBusy.value = false;
  }
}

async function checkUpdate(silent = false) {
  checkLoading.value = true;
  checkError.value = "";
  try {
    const response = await api.get("/system/upgrade/check");
    checkResult.value = response.data;
    if (!silent && !response.data.update_available) {
      ElMessage.success("当前已是最新版本");
    }
  } catch (error) {
    checkResult.value = null;
    checkError.value = error.errors?.join("；") || error.message || "检测更新失败";
    if (!silent) ElMessage.error(checkError.value);
  } finally {
    checkLoading.value = false;
  }
}

async function autoUpgrade() {
  if (!checkResult.value?.update_available) return;
  const target = checkResult.value.latest_version;
  const size = checkResult.value.size
    ? `（约 ${(checkResult.value.size / 1024 / 1024).toFixed(2)} MB）`
    : "";
  try {
    await ElMessageBox.confirm(
      `将自动下载 v${target} 升级包${size}，校验 SHA-256，先备份数据库并执行数据库迁移，然后切换版本并重启服务（约数秒）。`
        + "镜像内的 Python 依赖、字体与 LibreOffice 保持不变。升级过程会显示实时进度，完成后自动强制刷新页面。",
      "自动升级",
      { confirmButtonText: "开始自动升级", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  autoBusy.value = true;
  resetProgress("auto", target, "正在启动自动升级…");
  try {
    const response = await api.post("/system/upgrade/auto", {});
    const job = response.data?.job;
    if (!job?.id) throw new Error("服务端未返回升级任务。");
    applyJob(job);
    checkResult.value = null;
    await pollJob(job.id, target);
  } catch (error) {
    progress.status = "failed";
    progress.error = error.errors?.join("；") || error.message || "启动自动升级失败";
    progress.message = progress.error;
    ElMessage.error(progress.error);
  } finally {
    autoBusy.value = false;
  }
}

// ---- Manual upload with XHR upload progress -------------------------------
function uploadWithProgress(url, form, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    if (session.token) xhr.setRequestHeader("Authorization", `Bearer ${session.token}`);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded, event.total);
    };
    xhr.onload = () => {
      let data = null;
      try {
        data = JSON.parse(xhr.responseText || "{}");
      } catch (error) {
        data = null;
      }
      if (xhr.status === 401) {
        logout();
        reject(new Error("登录状态已失效，请重新登录。"));
        return;
      }
      if (xhr.status < 200 || xhr.status >= 300) {
        const error = new Error(data?.error || `上传失败（${xhr.status}）`);
        error.errors = data?.errors || [];
        error.status = xhr.status;
        reject(error);
        return;
      }
      resolve(data || {});
    };
    xhr.onerror = () => reject(new Error("上传失败：网络连接中断"));
    xhr.onabort = () => reject(new Error("上传已取消"));
    xhr.send(form);
  });
}

function onPick(_file, files) {
  fileList.value = (files || []).slice(-1);
}

function onRemove(_file, files) {
  fileList.value = files || [];
}

function clearSelection() {
  fileList.value = [];
  uploadRef.value?.clearFiles?.();
}

async function startUpgrade() {
  const file = fileList.value[0]?.raw;
  if (!file) {
    ElMessage.warning("请选择升级包（.zip）");
    return;
  }
  if (!file.name.toLowerCase().endsWith(".zip")) {
    ElMessage.warning("升级包必须是 .zip 文件");
    return;
  }
  try {
    await ElMessageBox.confirm(
      `将部署升级包「${file.name}」。系统会先备份数据库，然后把代码切换到新版本并自动重启服务（约数秒）。`
        + "升级过程会显示实时进度，完成后自动强制刷新页面。镜像内的 Python 依赖、字体与 LibreOffice 保持不变，无需重建或重新下载镜像。",
      "确认升级",
      { confirmButtonText: "开始升级", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  uploading.value = true;
  resetProgress("upload", "", `正在上传升级包「${file.name}」…`);
  progress.uploading = true;
  const form = new FormData();
  form.append("package", file);
  if (force.value) form.append("force", "1");
  try {
    const response = await uploadWithProgress("/api/system/upgrade", form, (loaded, total) => {
      if (!total) return;
      const mb = (value) => (value / 1024 / 1024).toFixed(2);
      progress.percent = Math.max(1, Math.min(16, Math.round((loaded / total) * 16)));
      progress.message = `正在上传升级包… ${mb(loaded)} / ${mb(total)} MB`;
    });
    const job = response?.data?.job;
    if (!job?.id) throw new Error(response?.error || "服务端未返回升级任务。");
    clearSelection();
    force.value = false;
    progress.uploading = false;
    applyJob(job);
    await pollJob(job.id, job.target_version || "");
  } catch (error) {
    progress.status = "failed";
    progress.error = error.errors?.join("；") || error.message || "上传或升级失败";
    progress.message = progress.error;
    ElMessage.error(progress.error);
  } finally {
    uploading.value = false;
    progress.uploading = false;
  }
}

// ---- Restore historical version -------------------------------------------
function dbChangeDetail(row) {
  const parts = [];
  if (row.db_schema_changed) parts.push("结构变更");
  if (row.db_data_changed) parts.push("数据变更");
  if (!parts.length) return row.db_change_known ? "数据库未发生变化" : "记录为执行过数据库迁移";
  return `数据库已变更：${parts.join("、")}`;
}

function sourceLabel(row) {
  if (row.source === "auto") return "自动";
  if (row.source === "restore") return "还原";
  return "上传";
}

async function confirmRestore(row) {
  const info = row.restore;
  if (!info) return;
  const lines = [
    `将当前版本 ${status.value?.version || ""} 还原到历史版本 ${info.version}。`,
    info.message,
    info.backup ? "还原前会自动备份当前数据库；若需找回被还原的数据，可从备份文件（data/upgrade/backups）手工恢复。" : "",
  ].filter(Boolean);
  try {
    await ElMessageBox.confirm(lines.join(" "), info.data_loss ? "还原将丢失数据，请确认" : "确认还原历史版本", {
      confirmButtonText: info.data_loss ? "确认还原（将丢失数据）" : "确认还原",
      cancelButtonText: "取消",
      type: info.data_loss ? "error" : "warning",
    });
  } catch (error) {
    return;
  }
  resetProgress("restore", info.version, `正在启动还原到版本 ${info.version}…`);
  try {
    const response = await api.post("/system/upgrade/restore", {
      release: info.release,
      version: info.version,
    });
    const job = response.data?.job;
    if (!job?.id) throw new Error("服务端未返回还原任务。");
    applyJob(job);
    await pollJob(job.id, info.version);
  } catch (error) {
    progress.status = "failed";
    progress.error = error.errors?.join("；") || error.message || "启动还原失败";
    progress.message = progress.error;
    ElMessage.error(progress.error);
  }
}

onMounted(async () => {
  const cleanUrl = new URL(window.location.href);
  if (cleanUrl.searchParams.has("_upgrade")) {
    cleanUrl.searchParams.delete("_upgrade");
    window.history.replaceState({}, "", cleanUrl.toString());
  }
  await load();
  if (status.value?.enabled) checkUpdate(true);
});

// 升级 / 还原等写操作完成后自动刷新升级历史与状态。
useDataRefresh(() => load({ silent: true }), { immediate: false });
</script>

<template>
  <div v-loading="loading">
    <div class="page-heading">
      <div class="page-actions">
        <el-button @click="load"><el-icon><Refresh /></el-icon>刷新</el-button>
      </div>
    </div>

    <div class="stat-grid stat-grid-3">
      <div class="stat-card tone-indigo">
        <div class="stat-top">
          <div>
            <div class="stat-value">{{ status?.version || "-" }}</div>
            <div class="stat-label">当前运行版本</div>
          </div>
          <div class="stat-icon"><el-icon><Monitor /></el-icon></div>
        </div>
      </div>
      <div class="stat-card" :class="enabled ? 'tone-green' : 'tone-amber'">
        <div class="stat-top">
          <div>
            <div class="stat-value">{{ enabled ? "已启用" : "未启用" }}</div>
            <div class="stat-label">在线升级通道</div>
          </div>
          <div class="stat-icon"><el-icon><UploadFilled /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-amber">
        <div class="stat-top">
          <div>
            <div class="stat-value">{{ history.length }}</div>
            <div class="stat-label">升级记录</div>
          </div>
          <div class="stat-icon"><el-icon><Clock /></el-icon></div>
        </div>
      </div>
    </div>

    <div v-if="!enabled && status" class="panel" style="margin-bottom: 14px">
      <div class="panel-head">
        <span class="panel-title"><el-icon><WarningFilled /></el-icon>在线升级未启用</span>
      </div>
      <div class="panel-body tool-hint" style="line-height: 1.8">
        后台在线升级依赖 Docker 部署的代码卷与内置 supervisor。请使用生产编排
        <code>docker-compose.prod.yml</code> 启动（已设置
        <code>APP_UPGRADE_ENABLED=1</code> 与入口进程），升级包会解压到数据卷的
        <code>releases/</code> 目录并由 supervisor 自动重启 gunicorn，不需要更新 Docker
        镜像或重新下载 LibreOffice / Python 依赖。本地开发模式（<code>python wsgi.py</code>）不提供在线升级。
      </div>
    </div>

    <div class="panel" style="margin-bottom: 14px">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Refresh /></el-icon>版本更新</span>
        <div class="update-actions">
          <el-button size="small" :loading="checkLoading" @click="checkUpdate(false)">
            <el-icon><Search /></el-icon>检查更新
          </el-button>
          <el-button
            v-if="checkResult?.update_available"
            size="small"
            type="primary"
            :loading="autoBusy"
            :disabled="!enabled || !canManage || jobRunning"
            @click="autoUpgrade"
          >
            <el-icon><Download /></el-icon>自动下载并升级
          </el-button>
        </div>
      </div>
      <div class="panel-body">
        <div v-if="checkError" class="update-error">检测更新失败：{{ checkError }}</div>
        <div v-else-if="checkResult" class="update-result">
          <div class="update-row">
            <el-tag :type="checkResult.update_available ? 'warning' : 'success'" effect="plain">
              {{ checkResult.update_available ? `发现新版本 ${checkResult.latest_version}` : "已是最新版本" }}
            </el-tag>
            <span class="tool-hint">当前版本 {{ checkResult.current_version }} · 检测时间 {{ checkResult.checked_at }}</span>
          </div>
          <template v-if="checkResult.update_available">
            <div class="tool-hint" style="margin-top: 8px">
              升级包 SHA-256：<span class="mono">{{ checkResult.sha256 }}</span>
              <span v-if="checkResult.size"> · {{ (checkResult.size / 1024 / 1024).toFixed(2) }} MB</span>
              <span v-if="checkResult.published_at"> · {{ checkResult.published_at }}</span>
            </div>
            <pre v-if="checkResult.notes" class="release-notes">{{ checkResult.notes }}</pre>
            <div v-if="!enabled" class="tool-hint" style="margin-top: 6px">在线升级未启用，无法自动下载安装。</div>
          </template>
          <div v-else class="tool-hint" style="margin-top: 8px">
            自动升级流程：检测最新版本 → 下载升级包 → 校验 SHA-256 → 备份数据库 → 预检并迁移数据库 → 切换版本 → 重启服务。
          </div>
        </div>
        <div v-else class="tool-hint">
          {{ checkLoading ? "正在检测最新版本…" : "尚未检测更新" }}。可在 .env 中设置
          <code>UPDATE_AUTO_UPGRADE=1</code> 与 <code>UPDATE_GITHUB_TOKEN</code>（私有仓库）
          启用后台定时自动检测、下载、校验并升级。
        </div>
      </div>
    </div>

    <div class="panel" style="margin-bottom: 14px">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Connection /></el-icon>在线升级网络设置</span>
        <span class="tool-hint">适用于检查更新与下载升级包，保存后立即生效</span>
      </div>
      <div class="panel-body">
        <el-form label-position="top">
          <el-row :gutter="14">
            <el-col :xs="24" :md="12">
              <el-form-item label="网络代理（HTTP/HTTPS，可选）">
                <el-input
                  v-model="settingsForm.proxy"
                  clearable
                  placeholder="例如 http://127.0.0.1:7890"
                  :disabled="!canManage || jobRunning"
                />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="12">
              <el-form-item label="GitHub 代理（可选）">
                <el-input
                  v-model="settingsForm.github_proxy"
                  clearable
                  placeholder="例如 https://ghproxy.net/"
                  :disabled="!canManage || jobRunning"
                />
              </el-form-item>
            </el-col>
          </el-row>
          <div class="tool-hint" style="margin-bottom: 10px; line-height: 1.8">
            网络代理用于访问更新源（GitHub API）与下载升级包；GitHub 代理是下载加速前缀，仅作用于
            github.com 等 GitHub 下载地址（自动拼接在原地址前，如
            <code>https://ghproxy.net/https://github.com/...</code>）。留空表示不使用；
            环境变量 <code>UPDATE_PROXY</code> / <code>UPDATE_GITHUB_PROXY</code> 可作为默认值，
            页面保存后以页面设置为准。
          </div>
          <el-form-item>
            <el-button
              type="primary"
              :loading="settingsBusy"
              :disabled="!canSaveSettings"
              @click="saveSettings"
            >
              <el-icon><Check /></el-icon>保存设置
            </el-button>
            <span v-if="!canManage" class="tool-hint" style="margin-left: 10px">
              需要「执行系统升级」权限
            </span>
          </el-form-item>
        </el-form>
      </div>
    </div>

    <div class="panel" style="margin-bottom: 14px">
      <div class="panel-head">
        <span class="panel-title"><el-icon><UploadFilled /></el-icon>上传升级包</span>
        <span class="tool-hint">升级包只含程序代码与前端页面；升级前自动备份数据库</span>
      </div>
      <div class="panel-body">
        <el-form label-position="top">
          <el-form-item label="升级包（.zip）">
            <el-upload
              ref="uploadRef"
              :auto-upload="false"
              :limit="1"
              accept=".zip"
              :on-change="onPick"
              :on-remove="onRemove"
              :disabled="!enabled || jobRunning"
            >
              <el-button :disabled="!enabled || jobRunning">
                <el-icon><FolderOpened /></el-icon>选择升级包
              </el-button>
              <template #tip>
                <div class="tool-hint">
                  在代码仓库运行 <code>python scripts/build_release.py</code>，生成
                  <code>dist/contract-manager-release-&lt;版本&gt;.zip</code> 后上传。
                  镜像只需构建一次（内含 Python 依赖、字体与 LibreOffice），后续升级不再重建镜像。
                </div>
              </template>
            </el-upload>
          </el-form-item>
          <el-form-item>
            <el-checkbox v-model="force" :disabled="!enabled || jobRunning">
              强制覆盖当前版本（升级包版本与当前版本相同时）
            </el-checkbox>
          </el-form-item>
          <el-form-item>
            <el-button
              type="primary"
              :loading="uploading"
              :disabled="!enabled || !canManage || !fileList.length || jobRunning"
              @click="startUpgrade"
            >
              <el-icon><Upload /></el-icon>开始升级
            </el-button>
            <span v-if="enabled && !canManage" class="tool-hint" style="margin-left: 10px">
              需要「执行系统升级」权限
            </span>
          </el-form-item>
        </el-form>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Clock /></el-icon>升级历史</span>
        <span class="tool-hint">记录每次升级/还原及数据库变更；旧版本目录保留在数据卷，可用于还原</span>
      </div>
      <DataTable :data="history" :auto-height="false" :paginated="false" size="small" empty-text="暂无升级记录">
        <el-table-column prop="version" label="版本" width="110">
          <template #default="{ row }"><span class="mono">{{ row.version }}</span></template>
        </el-table-column>
        <el-table-column prop="from_version" label="原版本" width="110">
          <template #default="{ row }"><span class="mono">{{ row.from_version || "-" }}</span></template>
        </el-table-column>
        <el-table-column prop="release" label="发布目录" min-width="190" show-overflow-tooltip />
        <el-table-column prop="applied_at" label="应用时间" width="165" />
        <el-table-column prop="applied_by" label="操作人" width="100" />
        <el-table-column label="方式" width="76">
          <template #default="{ row }">{{ sourceLabel(row) }}</template>
        </el-table-column>
        <el-table-column label="数据库" width="110">
          <template #default="{ row }">
            <el-tooltip v-if="row.db_changed" :content="dbChangeDetail(row)" placement="top">
              <el-tag size="small" type="warning">已变更</el-tag>
            </el-tooltip>
            <el-tag v-else-if="row.db_change_known" size="small" type="success">无变更</el-tag>
            <el-tooltip v-else content="旧记录仅记录执行过数据库迁移，未细分是否实际变更" placement="top">
              <el-tag size="small" type="info">已迁移</el-tag>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column label="数据库备份" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">
            <span v-if="row.backup" class="mono">{{ row.backup }}</span>
            <span v-else class="tool-hint">-</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="176" fixed="right">
          <template #default="{ row }">
            <template v-if="row.restore">
              <el-tooltip :disabled="row.restore.available" content="在线升级/还原未启用" placement="top">
                <span>
                  <el-button
                    link
                    type="primary"
                    :disabled="!row.restore.available || jobRunning"
                    @click="confirmRestore(row)"
                  >
                    <el-icon><RefreshLeft /></el-icon>还原到 {{ row.restore.version }}
                  </el-button>
                </span>
              </el-tooltip>
            </template>
            <el-tooltip v-else :content="row.is_current ? '当前版本无法还原到自身' : '发布目录不存在，无法还原'" placement="top">
              <span><el-button link disabled>还原</el-button></span>
            </el-tooltip>
          </template>
        </el-table-column>
      </DataTable>
    </div>

    <el-dialog
      v-model="progress.visible"
      :title="progressTitle"
      width="560px"
      :close-on-click-modal="false"
      :close-on-press-escape="progress.status !== 'running'"
      :show-close="progress.status !== 'running'"
    >
      <div class="upgrade-progress">
        <el-progress
          :percentage="progress.percent"
          :status="progress.status === 'failed' ? 'exception' : progress.status === 'success' ? 'success' : ''"
          :stroke-width="14"
          :striped="progress.status === 'running'"
          :striped-flow="progress.status === 'running'"
        />
        <div class="progress-message">
          <el-icon v-if="progress.status === 'running'" class="is-loading"><Loading /></el-icon>
          <span>{{ progress.message }}</span>
        </div>
        <div class="progress-meta tool-hint">
          <span v-if="progress.targetVersion">目标版本：{{ progress.targetVersion }}</span>
          <span v-if="progress.stage">当前阶段：{{ stageLabel(progress.stage) }}</span>
        </div>
        <el-alert
          v-if="progress.status === 'failed'"
          type="error"
          :closable="false"
          show-icon
          :title="progress.error"
          style="margin-top: 12px"
        >
          <ul v-if="progress.errors?.length" class="progress-errors">
            <li v-for="(item, index) in progress.errors" :key="index">{{ item }}</li>
          </ul>
        </el-alert>
        <div v-if="progress.status === 'success'" class="tool-hint" style="margin-top: 12px">
          新版本资源已就绪，界面即将强制刷新以加载最新页面…
        </div>
      </div>
      <template #footer>
        <el-button v-if="progress.status !== 'running'" @click="progress.visible = false">关闭</el-button>
        <el-button v-if="progress.status === 'failed'" type="primary" @click="forceReload">
          手动刷新页面
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.stat-grid-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
@media (max-width: 900px) {
  .stat-grid-3 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.update-actions { display: flex; gap: 8px; align-items: center; }
.update-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
.update-error { color: #b45309; font-size: 12.5px; line-height: 1.7; }
.release-notes {
  margin: 10px 0 0;
  padding: 10px 12px;
  max-height: 160px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
  background: #f8fafc;
  border: 1px solid var(--app-line);
  border-radius: 8px;
  font-family: inherit;
  font-size: 12.5px;
  color: var(--app-ink-soft);
  line-height: 1.7;
}
.upgrade-progress { padding: 4px 2px; }
.progress-message {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 14px;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--app-ink);
  line-height: 1.6;
}
.progress-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  margin-top: 6px;
}
.progress-errors {
  margin: 6px 0 0;
  padding-left: 18px;
  line-height: 1.7;
}
code {
  padding: 1px 5px;
  border-radius: 4px;
  background: #f1f5f9;
  font-size: 12px;
}
</style>
