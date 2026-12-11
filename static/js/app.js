/* ============================================================
   全局交互脚本
   - 表单弹窗（iframe）：新建 / 编辑表单不再整页跳转
   - 通用确认弹窗：替代 window.confirm
   - 页签记忆、提示自动消失等小工具
   ============================================================ */
(function () {
  "use strict";

  var bs = window.bootstrap;

  /* ---------------------------------------------------------
     1. 表单弹窗
     --------------------------------------------------------- */
  var formModalEl = document.getElementById("formModal");
  var formDialog = document.getElementById("formModalDialog");
  var frame = document.getElementById("formModalFrame");
  var formLabel = document.getElementById("formModalLabel");
  var formSubtitle = document.getElementById("formModalSubtitle");
  var formLoading = document.getElementById("formModalLoading");
  var formModal = bs && formModalEl ? bs.Modal.getOrCreateInstance(formModalEl) : null;

  var SIZE_CLASS = {
    sm: "modal-sm",
    md: "",
    lg: "modal-lg",
    xl: "modal-xl"
  };

  function applyDialogSize(size) {
    if (!formDialog) return;
    formDialog.classList.remove("modal-sm", "modal-lg", "modal-xl");
    var cls = SIZE_CLASS[size];
    if (cls) formDialog.classList.add(cls);
  }

  // iframe 里是一个完整页面：隐藏导航与页头，只保留表单主体。
  function prepareFrame(doc, modalUrl) {
    var style = doc.createElement("style");
    style.textContent = [
      ".brand-nav,.navbar,.page-heading,.flash-stack{display:none!important}",
      ".app-main{padding:0!important;max-width:none!important}",
      ".page-enter{margin:0!important;animation:none!important}",
      ".card{border:0!important;box-shadow:none!important;border-radius:0!important;background:transparent!important}",
      ".card-header{display:none!important}",
      ".card-body{padding:20px 22px!important}",
      "body{background:#fff!important;min-height:auto!important}",
      "form > .d-flex.gap-2.pt-4{border-top:0!important;padding-top:6px!important;margin-top:4px!important}",
      "html{min-height:auto!important}"
    ].join("");
    doc.head.appendChild(style);

    doc.querySelectorAll("form").forEach(function (form) {
      var action = form.getAttribute("action");
      if (!action) {
        form.setAttribute("action", modalUrl);
      } else if (action.indexOf("modal=") < 0) {
        form.setAttribute(
          "action",
          action + (action.indexOf("?") >= 0 ? "&" : "?") + "modal=1"
        );
      }
    });

    doc.querySelectorAll("a.btn, a.text-decoration-none").forEach(function (link) {
      var text = (link.textContent || "").trim();
      if (/^(取消|返回|返回台账|返回列表|返回分组列表)$/.test(text)) {
        link.addEventListener("click", function (event) {
          event.preventDefault();
          parent.postMessage({ type: "cm-modal-close" }, window.location.origin);
        });
      }
    });
  }

  function measureFrame() {
    try {
      var doc = frame.contentDocument;
      if (!doc || !doc.body) return;
      var height = Math.min(
        Math.max(doc.body.scrollHeight + 8, 300),
        Math.max(window.innerHeight - 190, 320)
      );
      frame.style.height = height + "px";
    } catch (error) {
      /* 跨域内容无法测量，保持默认高度 */
    }
  }

  function openFormModal(link) {
    var url = link.getAttribute("href");
    if (!url || url.charAt(0) !== "/") return;
    if (!formModal || !frame) {
      window.location.href = url;
      return;
    }

    var modalUrl = url + (url.indexOf("?") >= 0 ? "&" : "?") + "modal=1";
    applyDialogSize(link.getAttribute("data-modal-size") || "xl");
    formLabel.textContent = link.getAttribute("data-modal-title") || "表单";
    var subtitle = link.getAttribute("data-modal-subtitle") || "";
    formSubtitle.textContent = subtitle;
    formSubtitle.classList.toggle("d-none", !subtitle);

    if (formLoading) formLoading.classList.remove("d-none");
    frame.style.height = "300px";
    frame.onload = function () {
      try {
        var doc = frame.contentDocument;
        if (doc && doc.head && doc.body) {
          prepareFrame(doc, modalUrl);
          if (formLoading) formLoading.classList.add("d-none");
          measureFrame();
        }
      } catch (error) {
        if (formLoading) formLoading.classList.add("d-none");
      }
    };
    // 缓存参数保证重复打开同一地址时也会触发 onload
    frame.src = modalUrl + "&_t=" + Date.now();
    formModal.show();
  }

  document.addEventListener("click", function (event) {
    var link = event.target.closest("[data-modal]");
    if (!link) return;
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
    event.preventDefault();
    openFormModal(link);
  });

  window.addEventListener("message", function (event) {
    if (event.origin !== window.location.origin) return;
    var data = event.data;
    if (!data || typeof data !== "object") return;
    if (data.type === "cm-modal-success") {
      if (formModal) formModal.hide();
      if (data.url) window.location.href = data.url;
      else window.location.reload();
    } else if (data.type === "cm-modal-close" && formModal) {
      formModal.hide();
    } else if (data.type === "cm-modal-resize") {
      measureFrame();
    }
  });

  if (formModalEl) {
    formModalEl.addEventListener("hidden.bs.modal", function () {
      frame.src = "about:blank";
      frame.style.height = "300px";
    });
  }

  /* ---------------------------------------------------------
     2. 通用确认弹窗
     用法：
       <form data-confirm="确定删除？" data-confirm-title="删除分组">…</form>
       <a data-confirm="…" href="/x">…</a>
       <button data-confirm="…" data-confirm-url="/x">…</button>
     --------------------------------------------------------- */
  var confirmEl = document.getElementById("confirmModal");
  var confirmTitleEl = document.getElementById("confirmTitle");
  var confirmMsgEl = document.getElementById("confirmMessage");
  var confirmExtraEl = document.getElementById("confirmExtra");
  var confirmOkEl = document.getElementById("confirmOk");
  var confirmIconEl = document.getElementById("confirmIcon");
  var confirmModal = bs && confirmEl ? bs.Modal.getOrCreateInstance(confirmEl) : null;
  var pendingAction = null;

  function askConfirm(options) {
    if (!confirmModal) {
      if (window.confirm(options.message || "确定执行该操作？")) {
        if (options.onConfirm) options.onConfirm();
      }
      return;
    }
    confirmTitleEl.textContent = options.title || "确认操作";
    confirmMsgEl.textContent = options.message || "";
    confirmMsgEl.classList.toggle("d-none", !options.message);

    if (confirmExtraEl) {
      confirmExtraEl.innerHTML = "";
      if (options.extraHtml) confirmExtraEl.innerHTML = options.extraHtml;
      confirmExtraEl.classList.toggle("d-none", !options.extraHtml);
    }

    var tone = options.tone || "danger";
    confirmOkEl.className = "btn btn-" + tone;
    confirmOkEl.textContent = options.okText || "确认";
    confirmIconEl.className = "confirm-icon tone-" + tone;
    confirmIconEl.innerHTML = '<i class="bi bi-' +
      (options.icon || (tone === "danger" ? "exclamation-triangle-fill" : "question-circle-fill")) +
      '"></i>';

    pendingAction = options.onConfirm || null;
    confirmModal.show();
  }

  if (confirmOkEl) {
    confirmOkEl.addEventListener("click", function () {
      var action = pendingAction;
      pendingAction = null;
      if (confirmModal) confirmModal.hide();
      if (action) action();
    });
  }
  if (confirmEl) {
    confirmEl.addEventListener("hidden.bs.modal", function () {
      pendingAction = null;
    });
  }

  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || !form.hasAttribute || !form.hasAttribute("data-confirm")) return;
    if (form.dataset.confirmed === "1") {
      form.dataset.confirmed = "0";
      return;
    }
    event.preventDefault();
    askConfirm({
      title: form.getAttribute("data-confirm-title") || "确认操作",
      message: form.getAttribute("data-confirm"),
      okText: form.getAttribute("data-confirm-ok") || "确认",
      tone: form.getAttribute("data-confirm-tone") || "danger",
      onConfirm: function () {
        form.dataset.confirmed = "1";
        try {
          if (typeof form.requestSubmit === "function") form.requestSubmit();
          else form.submit();
        } finally {
          // 校验未通过时不会真正提交，这里兜底复位，避免下次跳过确认
          window.setTimeout(function () { form.dataset.confirmed = "0"; }, 0);
        }
      }
    });
  }, true);

  document.addEventListener("click", function (event) {
    var el = event.target.closest("[data-confirm]");
    if (!el || el.tagName === "FORM") return;
    if (el.tagName === "BUTTON" && el.type === "submit") return;
    event.preventDefault();
    askConfirm({
      title: el.getAttribute("data-confirm-title") || "确认操作",
      message: el.getAttribute("data-confirm"),
      okText: el.getAttribute("data-confirm-ok") || "确认",
      tone: el.getAttribute("data-confirm-tone") || "danger",
      onConfirm: function () {
        var url = el.getAttribute("data-confirm-url") || el.getAttribute("href");
        if (url) window.location.href = url;
      }
    });
  });

  window.CM = window.CM || {};
  window.CM.confirm = askConfirm;

  /* ---------------------------------------------------------
     3. 页签记忆：刷新或表单回跳后停留在原来的页签
     <div data-persist-tabs="contract-12"> … nav-tabs … </div>
     --------------------------------------------------------- */
  function initPersistTabs() {
    document.querySelectorAll("[data-persist-tabs]").forEach(function (wrap) {
      var key = "cm:tabs:" + wrap.getAttribute("data-persist-tabs");
      var triggers = wrap.querySelectorAll('[data-bs-toggle="tab"]');
      if (!triggers.length) return;

      var stored = null;
      try { stored = window.sessionStorage.getItem(key); } catch (e) { /* ignore */ }

      // 优先级：URL 的 ?tab= 参数 > 上次停留的页签 > 锚点
      var target = null;
      var tabParam = new URLSearchParams(window.location.search).get("tab");
      if (tabParam) {
        target = wrap.querySelector('[data-bs-target="#pane-' + tabParam + '"]');
      }
      if (!target && stored) {
        target = wrap.querySelector('[data-bs-target="' + stored + '"]');
      }
      if (!target && window.location.hash) {
        target = wrap.querySelector('[data-bs-target="' + window.location.hash + '"]');
      }
      if (target && bs && bs.Tab) {
        bs.Tab.getOrCreateInstance(target).show();
      }

      triggers.forEach(function (trigger) {
        trigger.addEventListener("shown.bs.tab", function (event) {
          var selector = event.target.getAttribute("data-bs-target");
          try { window.sessionStorage.setItem(key, selector); } catch (e) { /* ignore */ }
        });
      });
    });
  }

  /* ---------------------------------------------------------
     4. 提示条自动消失
     --------------------------------------------------------- */
  function initFlashes() {
    document.querySelectorAll("[data-autodismiss]").forEach(function (alertEl) {
      var delay = parseInt(alertEl.getAttribute("data-autodismiss"), 10) || 4000;
      window.setTimeout(function () {
        if (!alertEl.isConnected) return;
        if (bs && bs.Alert) bs.Alert.getOrCreateInstance(alertEl).close();
        else alertEl.remove();
      }, delay);
    });
  }

  /* ---------------------------------------------------------
     5. 导航高亮
     --------------------------------------------------------- */
  function initNav() {
    var path = window.location.pathname;
    var section = "";
    if (path === "/") section = "dashboard";
    else if (path.indexOf("/contracts") === 0) section = "contracts";
    else if (path.indexOf("/approvals") === 0) section = "approvals";
    else if (path.indexOf("/groups") === 0) section = "groups";
    else if (path.indexOf("/templates") === 0) section = "templates";
    else if (path.indexOf("/admin") === 0 || path.indexOf("/departments") === 0 ||
             path.indexOf("/flows") === 0 || path.indexOf("/dictionaries") === 0) section = "admin";
    if (section) {
      var link = document.querySelector('[data-nav="' + section + '"]');
      if (link) link.classList.add("active");
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    initNav();
    initPersistTabs();
    initFlashes();
  });
})();
