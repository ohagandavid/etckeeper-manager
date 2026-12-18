// Progressive UI helpers for Etckeeper Manager.
(function () {
  function formatCountdown(totalSeconds) {
    var minutes = Math.floor(totalSeconds / 60);
    var seconds = totalSeconds % 60;
    return minutes + ":" + (seconds < 10 ? "0" : "") + seconds;
  }

  function startCountdown() {
    var element = document.getElementById("rollback-countdown");
    if (!element) {
      return;
    }
    var remaining = parseInt(
      element.getAttribute("data-remaining-seconds") || "0",
      10
    );
    if (isNaN(remaining) || remaining < 0) {
      remaining = 0;
    }
    element.textContent = formatCountdown(remaining);
    if (element.dataset.countdownTimer) {
      clearInterval(Number(element.dataset.countdownTimer));
    }
    var timer = setInterval(function () {
      if (!document.body.contains(element)) {
        clearInterval(timer);
        return;
      }
      remaining = Math.max(0, remaining - 1);
      element.textContent = formatCountdown(remaining);
      if (remaining === 0) {
        clearInterval(timer);
      }
    }, 1000);
    element.dataset.countdownTimer = String(timer);
  }

  function persistTreeFilter(value) {
    try {
      if (value) {
        window.sessionStorage.setItem("etckeeper.treeFilter", value);
      } else {
        window.sessionStorage.removeItem("etckeeper.treeFilter");
      }
    } catch (error) {
      // Storage may be unavailable in hardened browser configurations.
    }
  }

  function applyTreeFilter() {
    var input = document.getElementById("tree-filter");
    var tree = document.querySelector(".tree");
    if (!input || !tree) {
      return;
    }
    var trimmed = input.value.trim();
    var query = trimmed.toLowerCase();
    var terms = query ? query.split(/\s+/) : [];
    var files = tree.querySelectorAll(".tree-file[data-path]");
    var visibleCount = 0;

    files.forEach(function (file) {
      var path = (file.getAttribute("data-path") || "").toLowerCase();
      var matches = terms.every(function (term) {
        return path.indexOf(term) !== -1;
      });
      file.hidden = !matches;
      if (matches) {
        visibleCount += 1;
      } else {
        var checkbox = file.querySelector('input[name="paths"]');
        if (checkbox) {
          checkbox.checked = false;
        }
      }
    });

    var dirs = Array.prototype.slice.call(tree.querySelectorAll(".tree-dir"));
    dirs.reverse().forEach(function (dir) {
      var hasVisibleFile = dir.querySelector(".tree-file:not([hidden])");
      if (query) {
        if (dir.dataset.originalOpen === undefined) {
          dir.dataset.originalOpen = dir.open ? "1" : "0";
        }
        if (hasVisibleFile) {
          dir.open = true;
        }
      } else if (dir.dataset.originalOpen !== undefined) {
        dir.open = dir.dataset.originalOpen === "1";
        delete dir.dataset.originalOpen;
      }
      dir.hidden = !hasVisibleFile;
    });

    var empty = document.getElementById("tree-filter-empty");
    if (empty) {
      empty.hidden = visibleCount !== 0 || files.length === 0;
    }
    var clear = document.getElementById("tree-filter-clear");
    if (clear) {
      clear.hidden = trimmed === "";
    }
    persistTreeFilter(trimmed);
  }

  function initTreeFilter() {
    var input = document.getElementById("tree-filter");
    if (!input) {
      return;
    }
    if (!input.value) {
      try {
        input.value = window.sessionStorage.getItem("etckeeper.treeFilter") || "";
      } catch (error) {
        input.value = "";
      }
    }
    applyTreeFilter();
  }

  document.addEventListener("DOMContentLoaded", startCountdown);
  document.addEventListener("htmx:afterSwap", startCountdown);
  document.addEventListener("DOMContentLoaded", initTreeFilter);
  document.addEventListener("input", function (event) {
    if (event.target && event.target.id === "tree-filter") {
      applyTreeFilter();
    }
  });
  document.addEventListener("click", function (event) {
    if (!event.target || event.target.id !== "tree-filter-clear") {
      return;
    }
    var input = document.getElementById("tree-filter");
    if (input) {
      input.value = "";
      input.focus();
      applyTreeFilter();
    }
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && event.target && event.target.id === "tree-filter") {
      event.target.value = "";
      applyTreeFilter();
    }
  });
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || form.id !== "compact-form") {
      return;
    }
    var message = form.getAttribute("data-confirm");
    if (message && !window.confirm(message)) {
      event.preventDefault();
    }
  });
  document.addEventListener("htmx:beforeSwap", function (event) {
    var detail = event.detail;
    if (!detail || !detail.target || detail.target.id !== "diff-pane") {
      return;
    }
    var status = detail.xhr ? detail.xhr.status : 0;
    if (status === 400 || status === 409) {
      detail.shouldSwap = true;
      detail.isError = false;
    }
  });
  if (typeof window !== "undefined") {
    window.etckeeperUI = {
      applyTreeFilter: applyTreeFilter,
      initTreeFilter: initTreeFilter,
    };
  }
})();
