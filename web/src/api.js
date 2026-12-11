import { reactive } from "vue";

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

export function logout(redirect = true) {
  setToken("");
  session.user = null;
  session.meta = null;
  unread.count = 0;
  unread.todos = 0;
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

export function withToken(path) {
  if (!path) return path;
  const joiner = path.includes("?") ? "&" : "?";
  return `${path}${joiner}token=${encodeURIComponent(session.token)}`;
}

export async function request(path, options = {}) {
  const { method = "GET", body, form, raw = false } = options;
  const headers = {};
  if (session.token) headers.Authorization = `Bearer ${session.token}`;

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
  if (response.status === 401 && !path.startsWith("/auth/login")) {
    logout(false);
    if (!window.location.pathname.startsWith("/login")) {
      window.location.assign("/login");
    }
    throw new Error("登录状态已失效，请重新登录。");
  }

  if (raw) {
    if (!response.ok) throw new Error("请求失败");
    return response;
  }

  const contentType = response.headers.get("Content-Type") || "";
  const data = contentType.includes("application/json")
    ? await response.json()
    : null;

  if (!response.ok) {
    const error = new Error(data?.error || `请求失败（${response.status}）`);
    error.errors = data?.errors || [];
    error.status = response.status;
    throw error;
  }
  return data;
}

export const api = {
  get: (path) => request(path),
  post: (path, body) => request(path, { method: "POST", body }),
  put: (path, body) => request(path, { method: "PUT", body }),
  del: (path, body) => request(path, { method: "DELETE", body }),
  upload: (path, form, method = "POST") => request(path, { method, form }),
};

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

/** Trigger a browser download for a token-protected endpoint. */
export function download(path, filename) {
  const link = document.createElement("a");
  link.href = withToken(path);
  if (filename) link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
}
