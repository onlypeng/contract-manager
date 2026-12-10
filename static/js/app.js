// Small UX helpers; no framework needed.
function confirmDelete() {
  return window.confirm("确定要删除这个文件吗？此操作为逻辑删除，文件本身会保留在存储中。");
}

(function () {
  "use strict";

  var modalEl = document.getElementById("formModal");
  var frame = document.getElementById("formModalFrame");
  var label = document.getElementById("formModalLabel");
  var modal = window.bootstrap && modalEl
    ? window.bootstrap.Modal.getOrCreateInstance(modalEl)
    : null;

  // The iframe renders a normal standalone form page. Strip the surrounding
  // chrome and make every form post back through modal=1 so the backend can
  // signal success back to this page.
  function prepareFrame(doc, modalUrl) {
    var style = doc.createElement("style");
    style.textContent = [
      ".brand-nav,.navbar,.page-heading{display:none!important}",
      ".app-main{padding:0!important;max-width:none!important}",
      ".page-enter{margin:0!important}",
      ".card{border:0!important;box-shadow:none!important;border-radius:0!important}",
      ".card-header{padding-left:0!important;padding-right:0!important}",
      "body{background:#fff!important}"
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

  function openModal(link) {
    var url = link.getAttribute("href");
    if (!url || url.charAt(0) !== "/") return;
    // Bootstrap/CDN unavailable: fall back to the original full page.
    if (!modal || !frame) {
      window.location.href = url;
      return;
    }

    var modalUrl = url + (url.indexOf("?") >= 0 ? "&" : "?") + "modal=1";
    label.textContent = link.getAttribute("data-modal-title") || "表单";
    frame.style.height = "360px";
    frame.onload = function () {
      try {
        var doc = frame.contentDocument;
        if (doc && doc.head && doc.body) {
          prepareFrame(doc, modalUrl);
          var height = Math.min(
            Math.max(doc.body.scrollHeight + 24, 320),
            window.innerHeight - 170
          );
          frame.style.height = height + "px";
        }
      } catch (error) {
        // Cross-origin content cannot be styled; the form still works.
      }
    };
    // Cache-buster guarantees onload fires when reopening the same URL.
    frame.src = modalUrl + "&_t=" + Date.now();
    modal.show();
  }

  document.addEventListener("click", function (event) {
    var link = event.target.closest("[data-modal]");
    if (!link) return;
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
    event.preventDefault();
    openModal(link);
  });

  window.addEventListener("message", function (event) {
    if (event.origin !== window.location.origin) return;
    var data = event.data;
    if (!data || typeof data !== "object") return;
    if (data.type === "cm-modal-success") {
      if (modal) modal.hide();
      if (data.url) window.location.href = data.url;
      else window.location.reload();
    } else if (data.type === "cm-modal-close" && modal) {
      modal.hide();
    }
  });

  if (modalEl) {
    modalEl.addEventListener("hidden.bs.modal", function () {
      frame.src = "about:blank";
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    // Highlight the current section in the top navigation.
    var path = window.location.pathname;
    var section = "";
    if (path === "/") section = "dashboard";
    else if (path.indexOf("/contracts") === 0) section = "contracts";
    else if (path.indexOf("/approvals") === 0) section = "approvals";
    else if (path.indexOf("/groups") === 0) section = "groups";
    else if (path.indexOf("/templates") === 0) section = "templates";
    else if (path.indexOf("/admin") === 0) section = "admin";
    if (section) {
      var link = document.querySelector('[data-nav="' + section + '"]');
      if (link) link.classList.add("active");
    }

    // Generic confirmation for forms that opt in via data-confirm.
    document.querySelectorAll("form[data-confirm]").forEach(function (form) {
      form.addEventListener("submit", function (event) {
        if (!window.confirm(form.getAttribute("data-confirm"))) {
          event.preventDefault();
        }
      });
    });
  });
})();
