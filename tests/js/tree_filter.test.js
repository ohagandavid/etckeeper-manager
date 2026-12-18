const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const appSource = fs.readFileSync(
  path.resolve(
    __dirname,
    "../../src/etckeeper_manager/web/static/app.js"
  ),
  "utf8"
);

function makeFile(filePath, checked) {
  const checkbox = { checked: Boolean(checked) };
  return {
    hidden: false,
    checkbox: checkbox,
    getAttribute: function (name) {
      return name === "data-path" ? filePath : null;
    },
    querySelector: function (selector) {
      return selector === 'input[name="paths"]' ? checkbox : null;
    },
  };
}

function makeDir(open, files, dirs) {
  return {
    open: open,
    hidden: false,
    dataset: {},
    files: files || [],
    dirs: dirs || [],
    querySelector: function (selector) {
      if (selector !== ".tree-file:not([hidden])") {
        return null;
      }
      for (const file of this.files) {
        if (!file.hidden) {
          return file;
        }
      }
      for (const dir of this.dirs) {
        const found = dir.querySelector(selector);
        if (found) {
          return found;
        }
      }
      return null;
    },
  };
}

function createEnvironment() {
  const listeners = {};
  const storage = new Map();

  const fileA = makeFile("ssh/sshd_config", true);
  const fileC = makeFile("ssh/keys/host_key", false);
  const fileB = makeFile("apt/apt.conf", false);
  const keysDir = makeDir(false, [fileC]);
  const sshDir = makeDir(false, [fileA], [keysDir]);
  const aptDir = makeDir(true, [fileB]);
  const files = [fileA, fileB, fileC];
  const dirs = [sshDir, keysDir, aptDir];

  const tree = {
    querySelectorAll: function (selector) {
      if (selector === ".tree-file[data-path]") {
        return files;
      }
      if (selector === ".tree-dir") {
        return dirs;
      }
      return [];
    },
  };

  const input = {
    id: "tree-filter",
    value: "",
    focus: function () {
      this.focused = true;
    },
  };
  const clear = { id: "tree-filter-clear", hidden: true };
  const empty = { id: "tree-filter-empty", hidden: true };
  const byId = {
    "tree-filter": input,
    "tree-filter-clear": clear,
    "tree-filter-empty": empty,
  };

  const document = {
    addEventListener: function (type, handler) {
      (listeners[type] || (listeners[type] = [])).push(handler);
    },
    getElementById: function (id) {
      return byId[id] || null;
    },
    querySelector: function (selector) {
      return selector === ".tree" ? tree : null;
    },
  };
  const window = {
    sessionStorage: {
      getItem: function (key) {
        return storage.has(key) ? storage.get(key) : null;
      },
      setItem: function (key, value) {
        storage.set(key, value);
      },
      removeItem: function (key) {
        storage.delete(key);
      },
    },
  };

  const context = vm.createContext({ document, window, URL, console });
  vm.runInContext(appSource, context);

  return {
    context,
    listeners,
    storage,
    input,
    clear,
    empty,
    fileA,
    fileB,
    fileC,
    sshDir,
    keysDir,
    aptDir,
  };
}

test("filters files case-insensitively, hides empty directories, and restores state", () => {
  const env = createEnvironment();
  const ui = env.context.window.etckeeperUI;

  env.input.value = "SSH";
  ui.applyTreeFilter();
  assert.equal(env.fileA.hidden, false);
  assert.equal(env.fileC.hidden, false);
  assert.equal(env.fileB.hidden, true);
  assert.equal(env.sshDir.open, true);
  assert.equal(env.keysDir.open, true);
  assert.equal(env.sshDir.hidden, false);
  assert.equal(env.keysDir.hidden, false);
  assert.equal(env.aptDir.hidden, true);
  assert.equal(env.clear.hidden, false);
  assert.equal(env.empty.hidden, true);
  assert.equal(env.storage.get("etckeeper.treeFilter"), "SSH");

  env.input.value = "ssh config";
  ui.applyTreeFilter();
  assert.equal(env.fileA.hidden, false);
  assert.equal(env.fileC.hidden, true);
  assert.equal(env.keysDir.hidden, true);
  assert.equal(env.sshDir.hidden, false);

  env.input.value = "apt";
  ui.applyTreeFilter();
  assert.equal(env.fileA.hidden, true);
  assert.equal(env.fileA.checkbox.checked, false);
  assert.equal(env.fileB.hidden, false);
  assert.equal(env.sshDir.hidden, true);
  assert.equal(env.aptDir.hidden, false);

  env.input.value = "nothing-matches";
  ui.applyTreeFilter();
  assert.equal(env.empty.hidden, false);
  assert.equal(env.clear.hidden, false);

  env.input.value = "";
  ui.applyTreeFilter();
  assert.equal(env.fileA.hidden, false);
  assert.equal(env.fileB.hidden, false);
  assert.equal(env.fileC.hidden, false);
  assert.equal(env.sshDir.open, false);
  assert.equal(env.keysDir.open, false);
  assert.equal(env.aptDir.open, true);
  assert.equal(env.sshDir.hidden, false);
  assert.equal(env.empty.hidden, true);
  assert.equal(env.clear.hidden, true);
  assert.equal(env.storage.has("etckeeper.treeFilter"), false);

  env.input.value = "   ";
  ui.applyTreeFilter();
  assert.equal(env.fileA.hidden, false);
  assert.equal(env.clear.hidden, true);
});

test("restores saved filters and wires clear, Escape, and HTMX error handling", () => {
  const env = createEnvironment();
  const ui = env.context.window.etckeeperUI;
  env.storage.set("etckeeper.treeFilter", "apt");
  ui.initTreeFilter();
  assert.equal(env.input.value, "apt");
  assert.equal(env.fileB.hidden, false);
  assert.equal(env.fileA.hidden, true);

  env.input.value = "ssh";
  env.listeners.input[0]({ target: env.input });
  assert.equal(env.fileA.hidden, false);

  env.listeners.click[0]({ target: env.clear });
  assert.equal(env.input.value, "");
  assert.equal(env.fileA.hidden, false);
  assert.equal(env.storage.has("etckeeper.treeFilter"), false);

  env.input.value = "apt";
  ui.applyTreeFilter();
  env.listeners.keydown[0]({ key: "Escape", target: env.input });
  assert.equal(env.input.value, "");
  assert.equal(env.fileB.hidden, false);

  const detail = {
    target: { id: "diff-pane" },
    xhr: { status: 400 },
    shouldSwap: false,
    isError: true,
  };
  env.listeners["htmx:beforeSwap"][0]({ detail: detail });
  assert.equal(detail.shouldSwap, true);
  assert.equal(detail.isError, false);

  const dirty = {
    target: { id: "diff-pane" },
    xhr: { status: 409 },
    shouldSwap: false,
    isError: true,
  };
  env.listeners["htmx:beforeSwap"][0]({ detail: dirty });
  assert.equal(dirty.shouldSwap, true);
  assert.equal(dirty.isError, false);

  const expired = {
    target: { id: "diff-pane" },
    xhr: { status: 401 },
    shouldSwap: false,
    isError: true,
  };
  env.listeners["htmx:beforeSwap"][0]({ detail: expired });
  assert.equal(expired.shouldSwap, false);
  assert.equal(expired.isError, true);

  const unrelated = {
    target: { id: "other-pane" },
    xhr: { status: 400 },
    shouldSwap: false,
    isError: true,
  };
  env.listeners["htmx:beforeSwap"][0]({ detail: unrelated });
  assert.equal(unrelated.shouldSwap, false);
  assert.equal(unrelated.isError, true);
});
