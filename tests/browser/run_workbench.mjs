#!/usr/bin/env node
/**
 * S25 / V10 — repository-local browser acceptance for the seven-page workbench.
 *
 * It creates an isolated temporary root, starts the real HTTP server with a
 * one-time session, performs the actual UI flow (pack -> task -> frozen run ->
 * review -> evidence decision -> READY delivery -> export/download -> agent /
 * history), parses the downloaded files with pandoc/pdftotext, and cleans up.
 *
 * No real credentials, runs or enterprise data are used. Exit code is non-zero
 * on any failed assertion; every step is printed as a JSON line.
 */
import { chromium } from "playwright";
import { spawn, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, "../..");
const PYTHON = process.env.PYTHON || "python3";
const FIXTURE = path.join(HERE, "fixture.py");
// CR-029: default the artifacts to a fresh temp directory — writing into the
// tracked docs/validation/ tree polluted the repository on every run. Set
// ARENA_BROWSER_ARTIFACTS to keep them somewhere specific.
const ARTIFACTS = process.env.ARENA_BROWSER_ARTIFACTS
  ? path.resolve(process.env.ARENA_BROWSER_ARTIFACTS)
  : fs.mkdtempSync(path.join(os.tmpdir(), "arena-browser-"));
const KEEP = process.env.ARENA_BROWSER_KEEP === "1";

function log(step, data = {}) {
  console.log(JSON.stringify({ step, ...data }));
}

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

function sha256(data) {
  return createHash("sha256").update(data).digest("hex");
}

function runFixture(args, { capture = true } = {}) {
  const proc = spawnSync(PYTHON, [FIXTURE, ...args], {
    cwd: REPO,
    encoding: "utf8",
    capture,
    env: { ...process.env, PYTHONPATH: path.join(REPO, "scripts") },
  });
  if (proc.status !== 0) {
    throw new Error(`fixture ${args[0]} failed: ${proc.stdout} ${proc.stderr}`);
  }
  return proc;
}

function startServer(root) {
  const proc = spawn(PYTHON, [FIXTURE, "serve", "--root", root], {
    cwd: REPO,
    env: { ...process.env, PYTHONPATH: path.join(REPO, "scripts") },
    stdio: ["ignore", "pipe", "pipe"],
  });
  return new Promise((resolve, reject) => {
    let buffer = "";
    const timer = setTimeout(() => reject(new Error("server did not print its port")), 15000);
    proc.stdout.on("data", (chunk) => {
      buffer += chunk.toString();
      const line = buffer.split("\n").find((item) => item.trim().startsWith("{"));
      if (!line) return;
      clearTimeout(timer);
      try {
        resolve({ proc, info: JSON.parse(line) });
      } catch (err) {
        reject(err);
      }
    });
    proc.on("exit", (code) => {
      clearTimeout(timer);
      reject(new Error(`server exited early: ${code}`));
    });
    proc.stderr.on("data", (chunk) => process.stderr.write(chunk));
  });
}

async function fetchJson(origin, cookie, pathname, options = {}) {
  const response = await fetch(origin + pathname, {
    ...options,
    headers: {
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      Cookie: `${cookie.name}=${cookie.value}`,
      ...(options.headers || {}),
    },
  });
  const text = await response.text();
  let body = {};
  try { body = text ? JSON.parse(text) : {}; } catch { body = { raw: text }; }
  return { status: response.status, body };
}

async function waitFor(fn, timeout = 60000, interval = 500) {
  const deadline = Date.now() + timeout;
  let last;
  while (Date.now() < deadline) {
    try {
      last = await fn();
      if (last) return last;
    } catch (err) {
      last = err;
    }
    await new Promise((resolve) => setTimeout(resolve, interval));
  }
  throw new Error(`timeout: ${last instanceof Error ? last.message : JSON.stringify(last)}`);
}

function findKey(value, wanted) {
  if (Array.isArray(value)) {
    for (const item of value) {
      const found = findKey(item, wanted);
      if (found !== undefined) return found;
    }
    return undefined;
  }
  if (value && typeof value === "object") {
    if (wanted in value) return value[wanted];
    for (const item of Object.values(value)) {
      const found = findKey(item, wanted);
      if (found !== undefined) return found;
    }
  }
  return undefined;
}

function walkFiles(directory, suffix, found = []) {
  if (!fs.existsSync(directory)) return found;
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const full = path.join(directory, entry.name);
    if (entry.isDirectory()) walkFiles(full, suffix, found);
    else if (entry.name.endsWith(suffix)) found.push(full);
  }
  return found;
}

function browserExecutable() {
  if (process.env.ARENA_CHROMIUM_EXECUTABLE) return process.env.ARENA_CHROMIUM_EXECUTABLE;
  const cache = path.join(os.homedir(), "Library", "Caches", "ms-playwright");
  if (fs.existsSync(cache)) {
    const candidates = fs.readdirSync(cache)
      .filter((name) => name.startsWith("chromium_headless_shell-"))
      .sort()
      .reverse();
    for (const name of candidates) {
      const candidate = path.join(
        cache, name, "chrome-headless-shell-mac-arm64", "chrome-headless-shell",
      );
      if (fs.existsSync(candidate)) return candidate;
    }
  }
  return undefined;
}

async function main() {
  const root = process.env.ARENA_BROWSER_ROOT || fs.mkdtempSync(path.join(os.tmpdir(), "arena-browser-"));
  fs.mkdirSync(ARTIFACTS, { recursive: true });
  const prepared = JSON.parse(runFixture(["prepare", "--root", root]).stdout.trim().split("\n").pop());
  log("prepared", { root, pack: prepared.pack_path });

  const { proc: server, info } = await startServer(root);
  const cookie = { name: info.cookie_name, value: info.cookie_value };
  const origin = info.origin;
  let browser;
  const evidenceStreamRequests = [];
  let page;
  try {
    browser = await chromium.launch({
      headless: true,
      executablePath: browserExecutable(),
    });
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    await context.addCookies([{
      name: cookie.name, value: cookie.value, domain: "127.0.0.1", path: "/",
    }]);
    page = await context.newPage();
    const pageErrors = [];
    page.on("pageerror", (error) => pageErrors.push(error.stack || error.message));
    page.on("request", (request) => {
      if (request.url().includes("/events")) evidenceStreamRequests.push(request.url());
    });

    // ---- Task page boots from the real cookie session --------------------
    await page.goto(`${origin}/#/task`);
    await page.waitForSelector("#create-form", { timeout: 15000 });
    await page.screenshot({ path: path.join(ARTIFACTS, "01-task.png"), fullPage: true });
    log("task-page", { title: await page.title() });

    // ---- Pack: local file -> preview -> confirm -> create task -----------
    await page.goto(`${origin}/#/packs`);
    await page.waitForSelector("#pack-file");
    await page.setInputFiles("#pack-file", prepared.pack_path);
    await page.fill("#pack-source", "browser fixture pack");
    await page.fill("#pack-auth", "operator browser confirmation");
    await page.click("#pack-preview");
    await page.waitForSelector("#pack-preview-panel:not([hidden])");
    const previewHash = (await page.textContent("#pack-preview-hash")).trim();
    const manifestRows = await page.locator("#pack-manifest-table tbody tr").count();
    const permissions = await page.textContent("#pack-permissions");
    assert(/^[0-9a-f]{64}$/.test(previewHash), `preview hash is not a sha256: ${previewHash}`);
    assert(manifestRows === 3, `expected 3 manifest rows, got ${manifestRows}`);
    assert(!permissions.includes("允许"), "fixture pack must not request permissions");
    await page.click("#pack-confirm");
    await page.waitForFunction(
      () => document.querySelector("#pack-import-status")?.textContent?.includes("已导入"),
    );
    await page.waitForFunction(
      () => [...document.querySelectorAll("#packs-table tbody tr")]
        .some((row) => row.textContent.includes("browser-pack")),
    );
    await page.screenshot({ path: path.join(ARTIFACTS, "02-packs.png"), fullPage: true });
    const packRow = page.locator("#packs-table tbody tr", { hasText: "browser-pack" }).first();
    assert((await packRow.textContent()).includes("已校验"), "pack row is not verified after import");
    await packRow.getByRole("button", { name: "创建任务" }).click();
    await page.waitForSelector("#create-form");
    await page.waitForFunction(
      () => [...document.querySelectorAll("#pack-select option")]
        .some((option) => option.value === "browser-pack@1.0.0"),
    );
    assert(
      (await page.locator("#pack-select").inputValue()) === "browser-pack@1.0.0",
      "pack handoff to the task form failed",
    );
    log("pack-imported", { previewHash, manifestRows });

    // ---- Task: real plan hash + start -----------------------------------
    await page.selectOption("#input-handles", prepared.input_handle);
    await page.selectOption("#config-handles", prepared.config_handle);
    await page.fill('textarea[name="task_text"]', "# Task\nReview the ledger and contracts.\n");
    await page.click("#plan-preview-btn");
    await page.waitForFunction(
      () => document.querySelector("#plan-preview")?.textContent?.includes("plan_hash"),
    );
    const planText = await page.textContent("#plan-preview");
    const previewedPlan = JSON.parse(planText);
    assert(/^[0-9a-f]{64}$/.test(previewedPlan.plan_hash), "plan preview is not a real plan");
    await page.click('#create-form button[type="submit"]');
    await page.waitForFunction(() => (document.querySelector("#run-id")?.textContent || "").length > 3);
    const runId = (await page.textContent("#run-id")).trim();
    log("run-created", { runId });

    const run = await waitFor(async () => {
      const result = await fetchJson(origin, cookie, `/api/v1/runs/${runId}`);
      if (["AWAITING_JUDGE", "COMPLETED", "FAILED"].includes(result.body.state)) return result.body;
      return null;
    });
    assert(run.state !== "FAILED", "worker run failed");
    const manifest = JSON.parse(fs.readFileSync(path.join(root, "runs", runId, "manifest.json")));
    const manifestPackHash = findKey(manifest, "pack_hash");
    assert(manifestPackHash === previewHash, "manifest pack_hash differs from preview");
    const planDoc = JSON.parse(fs.readFileSync(path.join(root, "plans", `${previewedPlan.plan_hash}.json`)));
    assert(planDoc.pack_hash === previewHash, "persisted plan did not bind the imported pack hash");
    assert(planDoc.plan_hash === previewedPlan.plan_hash, "persisted plan hash differs from the UI preview");
    const rubricFiles = walkFiles(path.join(root, "workspaces"), "RUBRIC.md");
    assert(rubricFiles.length > 0, "worker workspace did not receive pack/RUBRIC.md");
    log("worker-run", { state: run.state, manifestPackHash, rubricFiles: rubricFiles.length });

    const finalized = JSON.parse(
      runFixture(["finalize", "--root", root, "--run", runId]).stdout.trim().split("\n").pop(),
    );
    assert(finalized.claims.includes("A:F-1"), "snapshot did not contain the worker claim");
    log("frozen", finalized);

    // ---- Review page -----------------------------------------------------
    await page.goto(`${origin}/#/review/${runId}`);
    await page.waitForSelector("#verdict:not([hidden])");
    assert((await page.textContent("#verdict-text")).includes("Synthetic verdict"), "verdict missing");
    assert((await page.locator("#candidates article").count()) >= 1, "candidate cards missing");
    await page.screenshot({ path: path.join(ARTIFACTS, "03-review.png"), fullPage: true });

    // ---- Evidence: click claim -> real source -> decision -----------------
    await page.goto(`${origin}/#/evidence`);
    await page.waitForSelector("#evidence-run-id");
    await page.fill("#evidence-run-id", runId);
    await page.click("#evidence-load");
    await page.waitForSelector("#claims-list button.claim-item");
    await page.locator("#claims-list button.claim-item").first().click();
    await page.waitForFunction(
      () => (document.querySelector("#preview-text")?.textContent || "").includes("P001"),
    );
    const previewText = await page.textContent("#preview-text");
    assert(previewText.includes("P002"), "evidence preview did not show P002");
    assert(previewText.includes("5000.00"), "evidence preview did not show the amount");
    const checks = await page.textContent("#checks-body");
    for (const layer of ["L1", "L2", "L3", "L4"]) {
      assert(checks.includes(layer), `missing ${layer}`);
    }
    assert(checks.includes("support: supported"), "L3 support status missing");
    await page.selectOption("#decision-type", "accept");
    await page.fill("#decision-reason", "浏览器复核 P001/P002 两行后接受");
    await page.click("#decision-submit");
    await page.waitForFunction(
      () => (document.querySelector("#checks-body")?.textContent || "").includes("v1 accept"),
    );
    await page.screenshot({ path: path.join(ARTIFACTS, "04-evidence.png"), fullPage: true });
    log("evidence-decision", { previewChars: previewText.length });

    // Refresh: the decision and source view survive a reload.
    await page.reload();
    await page.fill("#evidence-run-id", runId);
    await page.click("#evidence-load");
    await page.waitForFunction(
      () => (document.querySelector("#claims-snapshot")?.textContent || "").includes("snapshot"),
    );
    await page.locator("#claims-list button.claim-item").first().click();
    await page.waitForFunction(
      () => (document.querySelector("#checks-body")?.textContent || "").includes("v1 accept"),
    );

    // SPA route switch (not a full page unload) must close the old SSE stream.
    await page.evaluate(() => {
      window.__streamClosed = null;
      document.addEventListener("arena:evidence-stream-closed", (event) => {
        window.__streamClosed = event.detail.run_id;
      }, { once: true });
    });
    await page.click('nav a[href="#/delivery"]');
    await page.waitForSelector("#delivery-load");
    const closedRun = await page.evaluate(() => window.__streamClosed);
    assert(closedRun === runId, `old SSE stream was not closed on route switch (${closedRun})`);

    // ---- Delivery: preview -> READY -> numeric version export/download ----
    await page.locator('[name="run_id"]').fill(runId);
    await page.getByRole("button", { name: "加载" }).click();
    await page.waitForFunction(
      () => (document.querySelector("#delivery-preview-claims")?.textContent || "").includes("A:F-1"),
    );
    await page.getByRole("button", { name: "生成交付（READY）" }).click();
    await page.waitForFunction(
      () => (document.querySelector("#delivery-ready-title")?.textContent || "").includes("READY"),
    );
    const firstTitle = await page.textContent("#delivery-ready-title");
    assert(firstTitle.includes("v1"), `first delivery is not v1: ${firstTitle}`);
    await page.getByRole("button", { name: "生成交付（READY）" }).click();
    await page.waitForFunction(
      () => (document.querySelector("#delivery-ready-title")?.textContent || "").includes("v2"),
    );
    await page.waitForFunction(
      () => (document.querySelector("#delivery-versions")?.textContent || "").includes("SUPERSEDED"),
    );

    const downloadDir = path.join(root, "downloads");
    fs.mkdirSync(downloadDir, { recursive: true });
    async function exportAndDownload(format, version, filename) {
      await page.selectOption("#delivery-format", format);
      await page.selectOption("#delivery-version", String(version));
      const previous = await page.locator("#delivery-export-status a").getAttribute("href").catch(() => null);
      await page.click("#delivery-export");
      await page.waitForFunction(
        (oldHref) => {
          const link = document.querySelector("#delivery-export-status a");
          return Boolean(link && link.getAttribute("href") !== oldHref);
        },
        previous,
      );
      const link = page.locator("#delivery-export-status a");
      const [download] = await Promise.all([
        page.waitForEvent("download"),
        link.click(),
      ]);
      const target = path.join(downloadDir, filename);
      await download.saveAs(target);
      return target;
    }
    const wordPath = await exportAndDownload("word", 2, "delivery-v2.docx");
    const pdfPath = await exportAndDownload("pdf", 2, "delivery-v2.pdf");

    // Stale numeric selection is refused by the server and shown in the UI.
    await page.selectOption("#delivery-format", "markdown");
    await page.selectOption("#delivery-version", "1");
    await page.click("#delivery-export");
    await page.waitForFunction(
      () => (document.querySelector("#delivery-export-status")?.textContent || "").includes("superseded"),
    );
    await page.screenshot({ path: path.join(ARTIFACTS, "05-delivery.png"), fullPage: true });
    log("delivery", { firstTitle, wordPath, pdfPath });

    const inventory = await fetchJson(origin, cookie, `/api/v1/runs/${runId}/deliveries`);
    assert(inventory.status === 200, "delivery inventory unavailable");
    const states = Object.fromEntries(inventory.body.versions.map((item) => [item.version, item.state]));
    assert(states[1] === "SUPERSEDED" && states[2] === "READY", `unexpected states ${JSON.stringify(states)}`);
    const wordRecord = inventory.body.exports.find((item) => item.format === "word" && item.version === 2);
    const pdfRecord = inventory.body.exports.find((item) => item.format === "pdf" && item.version === 2);
    assert(wordRecord && pdfRecord, "export records missing from inventory");
    assert(sha256(fs.readFileSync(wordPath)) === wordRecord.sha256, "word download hash mismatch");
    assert(sha256(fs.readFileSync(pdfPath)) === pdfRecord.sha256, "pdf download hash mismatch");

    const wordText = spawnSync(process.env.PANDOC || "pandoc", [wordPath, "-f", "docx", "-t", "plain"], { encoding: "utf8" });
    assert(wordText.status === 0, `pandoc failed: ${wordText.stderr}`);
    for (const needle of ["P001", "P002", "5000.00"]) {
      assert(wordText.stdout.includes(needle), `word export lost ${needle}`);
    }
    const pdfText = spawnSync(process.env.PDFTOTEXT || "pdftotext", ["-layout", pdfPath, "-"], { encoding: "utf8" });
    assert(pdfText.status === 0, `pdftotext failed: ${pdfText.stderr}`);
    for (const needle of ["P001", "P002", "5000.00"]) {
      assert(pdfText.stdout.includes(needle), `pdf export lost ${needle}`);
    }
    log("export-parsed", { wordSha: wordRecord.sha256, pdfSha: pdfRecord.sha256 });

    // ---- Agent page: effective config + honest observed status ------------
    await page.goto(`${origin}/#/agents`);
    await page.waitForSelector("#agents-table tbody tr");
    const agentText = await page.textContent("#agents-table");
    assert(agentText.includes("browser-test-model"), "requested model missing");
    assert(agentText.includes("仅配置，未观测"), "unobserved agent was presented as verified");
    assert(agentText.includes("cli_envelope_not_exposed"), "observed reason missing");
    const agentConfig = await page.textContent("#agents-config");
    assert(agentConfig.includes("repo_local"), "effective config source missing");
    assert(!agentText.includes("fake_ledger_agent"), "command path leaked into the agent page");
    await page.screenshot({ path: path.join(ARTIFACTS, "06-agents.png"), fullPage: true });

    // ---- History: separate cohorts + expandable samples -------------------
    await page.goto(`${origin}/#/history`);
    await page.waitForSelector("#metrics-btn");
    await page.click("#metrics-btn");
    await page.waitForFunction(
      () => (document.querySelector("#cohort-cards")?.textContent || "").includes("production"),
    );
    const cards = await page.textContent("#cohort-cards");
    assert(cards.includes("track"), "track cohort card missing");
    assert(cards.includes("production"), "production cohort card missing");
    const tpLine = cards.match(/TP\s+1\s+\/\s+FP/g) || [];
    assert(tpLine.length >= 1, "production TP was not displayed");
    const sampleButton = page.getByRole("button", { name: /样本/ }).first();
    await sampleButton.click();
    await page.waitForFunction(
      () => [...document.querySelectorAll("#profiles-body tr")].some((row) => !row.hidden && row.textContent.includes("hist-")),
    );
    await page.screenshot({ path: path.join(ARTIFACTS, "07-history.png"), fullPage: true });
    log("history", { cards: cards.slice(0, 220) });

    // ---- Narrow viewport (375px) and keyboard focus ----------------------
    await page.setViewportSize({ width: 375, height: 812 });
    await page.goto(`${origin}/#/evidence`);
    await page.fill("#evidence-run-id", runId);
    await page.click("#evidence-load");
    await page.waitForSelector("#claims-list button.claim-item");
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
    );
    assert(!overflow, "375px viewport has horizontal overflow");
    await page.keyboard.press("Tab");
    assert(await page.evaluate(() => document.activeElement?.tagName !== "BODY"), "keyboard focus is trapped");
    await page.screenshot({ path: path.join(ARTIFACTS, "08-evidence-narrow.png"), fullPage: true });
    log("narrow", { overflow });

    // ---- Unauthorized and cross-instance ---------------------------------
    const unauthorized = await fetch(origin + `/api/v1/runs/${runId}`);
    assert([401, 403].includes(unauthorized.status), `unauthorized run read returned ${unauthorized.status}`);
    const otherRoot = fs.mkdtempSync(path.join(os.tmpdir(), "arena-browser-other-"));
    runFixture(["prepare", "--root", otherRoot]);
    const other = await startServer(otherRoot);
    try {
      const cross = await fetchJson(origin, {
        name: other.info.cookie_name, value: other.info.cookie_value,
      }, `/api/v1/runs/${runId}`);
      assert([401, 403].includes(cross.status), `cross-instance read returned ${cross.status}`);
    } finally {
      other.proc.kill("SIGTERM");
      runFixture(["cleanup", "--root", otherRoot]);
    }

    // ---- Logout invalidates the session ----------------------------------
    const session = await page.evaluate(async () => {
      const response = await fetch("/api/v1/session", { credentials: "same-origin" });
      return response.json();
    });
    const logout = await page.evaluate(async (csrf) => {
      const response = await fetch("/api/v1/session/logout", {
        method: "POST", credentials: "same-origin",
        headers: { "X-CSRF-Token": csrf, Origin: location.origin },
      });
      return response.status;
    }, session.csrf_token);
    assert(logout === 204, `logout returned ${logout}`);
    await page.reload();
    await page.waitForFunction(
      () => (document.querySelector("#app")?.textContent || "").includes("会话已失效"),
    );
    log("logout", { status: logout });

    assert(pageErrors.length === 0, `page errors: ${pageErrors.join(" | ")}`);
    log("PASS", {
      runId, previewHash, wordSha: wordRecord.sha256, pdfSha: pdfRecord.sha256,
      artifacts: ARTIFACTS,
    });
  } finally {
    if (browser) await browser.close().catch(() => {});
    server.kill("SIGTERM");
    if (!KEEP) {
      try { runFixture(["cleanup", "--root", root]); } catch (err) { process.stderr.write(String(err)); }
    } else {
      process.stderr.write(`kept fixture root: ${root}\n`);
    }
  }
}

main().catch((error) => {
  console.error(JSON.stringify({ step: "FAIL", message: error.message, stack: error.stack }));
  process.exit(1);
});
