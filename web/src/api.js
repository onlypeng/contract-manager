import { reactive } from "vue";
import { notifyDataChanged } from "./dataChange";
import { clearTagsView } from "./store/tagsView";

const TOKEN_KEY = "cm_token";

export const session = reactive({
  token: localStorage.getItem(TOKEN_KEY) || "",
  user: null,
  meta: null,
  loading: false,
});

// Shared, reactive unread counters so every screen sees badge updates the
// moment a notification is produced or acknowledged, without waiting for the
// header's periodic poll.
export const unread = reactive({ count: 0, todos: 0 });


function setToken(token) {
  session.token = token || "";
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

// Guards against the 401 → logout → /auth/logout 401 → logout recursion.
let loggingOut = false;

export async function logout(redirect = true) {
  if (loggingOut) {
    if (redirect) window.location.assign("/login");
    return;
  }
  loggingOut = true;
  // Clear the local session FIRST: any re-entrant request then sees no token.
  const token = session.token;
  setToken("");
  session.user = null;
  session.meta = null;
  unread.count = 0;
  unread.todos = 0;
  // Drop every open navigation tab and its cached page instances so the next
  // login starts from a clean workbench.
  clearTagsView();
  // Best-effort server-side revocation via NATIVE fetch. Calling api.post()
  // here would re-enter request()'s 401 interceptor when the token is already
  // expired/revoked, causing an infinite /auth/logout request storm.
  if (token) {
    try {
      await fetch("/api/auth/logout", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: "{}",
      });
    } catch (error) {
      // Network failure must not block a local logout.
    }
  }
  loggingOut = false;
  if (redirect) window.location.assign("/login");
}

/** Refresh the shared unread counters (safe to call from any screen). */
export async function refreshUnread() {
  if (!session.token) return;
  try {
    const data = await api.get("/notifications/unread-count");
    unread.count = data.data.count || 0;
    unread.todos = data.data.todos || 0;
  } catch (error) {
    // Badge refresh is best-effort.
  }
}

// Credentials are only ever sent in the Authorization header. URLs never carry
// tokens (they leak via access logs, history, Referer and screenshots).

function authHeaders(extra = {}) {
  const headers = { ...extra };
  if (session.token) headers.Authorization = `Bearer ${session.token}`;
  return headers;
}

function handleUnauthorizedStatus(status, path) {
  if (status === 401 && !path.startsWith("/auth/login")) {
    logout(false);
    if (!window.location.pathname.startsWith("/login")) {
      window.location.assign("/login");
    }
    throw new Error("登录状态已失效，请重新登录。");
  }
}

function handleUnauthorized(response, path) {
  handleUnauthorizedStatus(response.status, path);
}

function apiError(data, status) {
  const error = new Error(data?.error || `请求失败（${status}）`);
  error.errors = data?.errors || [];
  error.status = status;
  return error;
}

// 写操作后除了刷新当前表格，还同步刷新会影响到其他页面的关联元数据
// （字典选项、标签/分组、部门、权限等 session.meta），避免缓存页面的筛选器与下拉选项过期。
let metaRefreshTimer = null;
function scheduleBootstrapRefresh() {
  if (metaRefreshTimer) return;
  metaRefreshTimer = setTimeout(() => {
    metaRefreshTimer = null;
    if (session.token) loadBootstrap(true).catch(() => {});
  }, 0);
}

export async function request(path, options = {}) {
  const { method = "GET", body, form, raw = false } = options;
  const headers = authHeaders();

  let payload;
  if (form) {
    payload = form;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }

  const response = await fetch(`/api${path}`, {
    method,
    headers,
    body: payload,
  });

  // A 401 on /auth/login is a credential error, not an expired session.
  handleUnauthorized(response, path);

  if (raw) {
    if (!response.ok) throw new Error("请求失败");
    return response;
  }

  const contentType = response.headers.get("Content-Type") || "";
  const data = contentType.includes("application/json")
    ? await response.json()
    : null;

  if (!response.ok) {
    throw apiError(data, response.status);
  }
  // 任何写操作成功后通知全局：各页面及关联表格自动刷新（缓存中的页面在激活时刷新）。
  if (method !== "GET") {
    notifyDataChanged();
    if (!path.startsWith("/auth/")) scheduleBootstrapRefresh();
  }
  return data;
}

export const api = {
  get: (path) => request(path),
  post: (path, body) => request(path, { method: "POST", body }),
  put: (path, body) => request(path, { method: "PUT", body }),
  patch: (path, body) => request(path, { method: "PATCH", body }),
  del: (path, body) => request(path, { method: "DELETE", body }),
  upload: (path, form, method = "POST") => request(path, { method, form }),
  /** Multipart upload with XHR upload-progress reporting.
   *  onProgress receives 0..100. Returns the parsed JSON body on success. */
  uploadWithProgress: (path, form, onProgress, method = "POST") =>
    uploadWithProgress(path, form, onProgress, method),
};

/** XHR-based multipart upload so we can report real upload progress.
 *  fetch() cannot observe upload progress, so uploads that want a progress bar
 *  go through this helper. Auth still uses the Bearer header (never the URL). */
export function uploadWithProgress(path, form, onProgress, method = "POST", options = {}) {
  const { absolute = false, notify = true, reportBytes = false } = options;
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open(method, absolute ? path : `/api${path}`, true);
    const headers = authHeaders();
    Object.entries(headers).forEach(([key, value]) => xhr.setRequestHeader(key, value));
    xhr.upload.onprogress = (event) => {
      if (!event.lengthComputable) return;
      const percent = Math.min(100, Math.round((event.loaded / event.total) * 100));
      if (typeof onProgress === "function") {
        if (reportBytes) onProgress(percent, event.loaded, event.total);
        else onProgress(percent);
      }
    };
    xhr.onload = () => {
      let data = null;
      const contentType = xhr.getResponseHeader("Content-Type") || "";
      try {
        if (contentType.includes("application/json")) data = JSON.parse(xhr.responseText);
      } catch (e) {
        // leave data as null; error path below handles non-JSON failures
      }
      try {
        handleUnauthorizedStatus(xhr.status, path);
      } catch (error) {
        reject(error);
        return;
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        if (notify) {
          notifyDataChanged();
          if (!path.startsWith("/auth/")) scheduleBootstrapRefresh();
        }
        resolve(data);
        return;
      }
      reject(apiError(data, xhr.status));
    };
    xhr.onerror = () => reject(new Error("网络错误，上传失败。"));
    xhr.onabort = () => reject(new Error("上传已取消。"));
    xhr.send(form);
  });
}

export async function login(username, password) {
  const data = await api.post("/auth/login", { username, password });
  setToken(data.data.token);
  session.user = data.data.user;
  await loadBootstrap();
  return data.data.user;
}

export async function loadBootstrap(force = false) {
  if (session.meta && !force) return session.meta;
  session.loading = true;
  try {
    const data = await api.get("/meta/bootstrap");
    session.meta = data.data;
    session.user = data.data.user;
    unread.count = data.data.unread_notifications || 0;
    unread.todos = data.data.unread_todos || 0;
    return session.meta;
  } finally {
    session.loading = false;
  }
}

/** GET a binary endpoint with the Authorization header and return a Blob. */
export async function fetchBlobGet(path) {
  const response = await fetch(`/api${path}`, {
    method: "GET",
    headers: authHeaders(),
  });
  handleUnauthorized(response, path);
  if (!response.ok) {
    let data = null;
    try { data = await response.json(); } catch (e) { /* non-JSON error */ }
    throw apiError(data, response.status);
  }
  return response.blob();
}

/** Mint a short-lived, resource-bound ticket and build a real http(s) URL.
 *
 * The long-lived login token is never placed in the URL; only a 10-minute,
 * single-resource preview ticket is. This lets <img src> and new tabs open a
 * normal URL instead of a blob: URL (which cannot be reloaded or shared).
 */
export async function previewUrl(path, resource) {
  const data = await api.post("/auth/preview-ticket", { res: resource });
  const ticket = encodeURIComponent(data.data.ticket);
  const join = path.includes("?") ? "&" : "?";
  return `/api${path}${join}ticket=${ticket}`;
}

/** Open a protected binary endpoint in a new tab using a real signed URL. */
export async function openPreview(path, resource) {
  const url = await previewUrl(path, resource);
  const win = window.open(url, "_blank");
  if (!win) throw new Error("预览窗口被浏览器拦截，请允许站点弹出窗口后重试。");
  return win;
}

/** Trigger a browser download for a token-protected endpoint.
 *  Dynamic/derived files (no persisted resource id) still use a Blob. */
export async function download(path, filename) {
  if (!path) return;
  const blob = await fetchBlobGet(path);
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  if (filename) link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Download a persisted, protected file via a real signed http(s) URL.
 *  The server sends Content-Disposition, so no Blob/filename is needed. */
export async function downloadProtected(path, resource) {
  const url = await previewUrl(path, resource);
  const link = document.createElement("a");
  link.href = url;
  document.body.appendChild(link);
  link.click();
  link.remove();
}

/** POST a JSON payload and return the binary response as a Blob (e.g. PDF preview). */
export async function fetchBlob(path, payload) {
  const headers = authHeaders({ "Content-Type": "application/json" });
  const response = await fetch(`/api${path}`, {
    method: "POST",
    headers,
    body: JSON.stringify(payload || {}),
  });
  handleUnauthorized(response, path);
  if (!response.ok) {
    let data = null;
    try { data = await response.json(); } catch (e) { /* non-JSON error */ }
    throw apiError(data, response.status);
  }
  return response.blob();
}

/** POST a JSON payload and download the binary response (e.g. filled DOCX). */
export async function downloadPost(path, payload, filename) {
  const blob = await fetchBlob(path, payload);
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename || "download";
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}
