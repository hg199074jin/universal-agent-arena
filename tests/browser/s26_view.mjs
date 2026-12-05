#!/usr/bin/env node
/**
 * S26 browser leg: open the SAME synthetic run produced by the Python full-chain
 * test, load it on the shipped delivery page, verify the READY version and the
 * business body, export PDF through the real UI, and download the bytes.
 *
 * Invoked by tests/e2e/test_s26_full_chain.py with the server origin/cookie the
 * fixture printed. No mocks of the page or API are used.
 */
import { chromium } from "playwright";
import { createHash } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

function arg(name) {
  const index = process.argv.indexOf(name);
  return index >= 0 ? process.argv[index + 1] : undefined;
}

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

function browserExecutable() {
  if (process.env.ARENA_CHROMIUM_EXECUTABLE) return process.env.ARENA_CHROMIUM_EXECUTABLE;
  const cache = path.join(os.homedir(), "Library", "Caches", "ms-playwright");
  if (!fs.existsSync(cache)) return undefined;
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
  return undefined;
}

async function main() {
  const origin = arg("--origin");
  const cookieName = arg("--cookie-name");
  const cookieValue = arg("--cookie-value");
  const runId = arg("--run-id");
  const downloadDir = arg("--download-dir") || fs.mkdtempSync(path.join(os.tmpdir(), "s26-browser-"));
  assert(origin && cookieName && cookieValue && runId, "origin/cookie/run-id are required");
  fs.mkdirSync(downloadDir, { recursive: true });

  let browser;
  const pageErrors = [];
  try {
    browser = await chromium.launch({ headless: true, executablePath: browserExecutable() });
    const context = await browser.newContext({
      viewport: { width: 1280, height: 900 },
      acceptDownloads: true,
    });
    await context.addCookies([{
      name: cookieName, value: cookieValue, domain: "127.0.0.1", path: "/",
    }]);
    const page = await context.newPage();
    page.on("pageerror", (error) => pageErrors.push(error.stack || error.message));
    const consoleMessages = [];
    page.on("console", (message) => consoleMessages.push(`${message.type()}: ${message.text()}`));

    await page.goto(`${origin}/#/delivery`);
    await page.waitForSelector("#delivery-load");
    await page.fill('input[name="run_id"]', runId);
    await page.click("#delivery-load");

    // Loading the run performs a real preview request against the frozen
    // snapshot; READY is exposed only because the inventory re-hashed it.
    try {
      await page.waitForFunction(
        () => (document.querySelector("#delivery-preview-claims")?.textContent || "").includes("165.00"),
        { timeout: 30000 },
      );
    } catch (error) {
      console.error(JSON.stringify({
        status: await page.textContent("#delivery-status").catch(() => null),
        verdict: await page.textContent("#delivery-verdict").catch(() => null),
        preview: await page.textContent("#delivery-preview-claims").catch(() => null),
        versions: await page.textContent("#delivery-versions").catch(() => null),
        console: consoleMessages,
        page_errors: pageErrors,
      }));
      throw error;
    }
    const claimsText = await page.textContent("#delivery-preview-claims");
    assert(claimsText.includes("5000.00"), "browser preview lost the 5000.00 duplicate payment");
    assert(claimsText.includes("165.00"), "browser preview lost the 165.00 cap excess");
    assert(claimsText.includes("C04"), "browser preview lost the C04 material limitation");
    assert(!claimsText.includes("C02/INV002 存在重复支付"),
      "the withdrawn wrong claim reappeared in the delivery body");
    await page.waitForSelector("#delivery-ready-panel:not([hidden])");
    const versions = await page.textContent("#delivery-versions");
    assert(versions.includes("READY"), `delivery inventory is not READY: ${versions}`);

    await page.selectOption("#delivery-format", "pdf");
    await page.click("#delivery-export");
    try {
      await page.waitForFunction(
        () => (document.querySelector("#delivery-export-status")?.textContent || "").includes("已导出"),
        { timeout: 30000 },
      );
    } catch (error) {
      console.error(JSON.stringify({
        export_status: await page.textContent("#delivery-export-status").catch(() => null),
        delivery_status: await page.textContent("#delivery-status").catch(() => null),
        versions: await page.textContent("#delivery-versions").catch(() => null),
        console: consoleMessages,
        page_errors: pageErrors,
      }));
      throw error;
    }
    const link = page.locator("#delivery-export-status a");
    await link.waitFor();
    const downloadPromise = page.waitForEvent("download", { timeout: 30000 });
    await link.click();
    const download = await downloadPromise;
    const target = path.join(downloadDir, `s26-browser-${runId}.pdf`);
    await download.saveAs(target);
    const data = fs.readFileSync(target);
    const sha256 = createHash("sha256").update(data).digest("hex");
    const status = await page.textContent("#delivery-export-status");
    assert(status.includes(sha256.slice(0, 12)) || status.includes(sha256),
      "the UI did not report the downloaded artifact hash");
    assert(pageErrors.length === 0, `page errors: ${pageErrors.join(" | ")}`);

    console.log(JSON.stringify({
      run_id: runId,
      claims_text: claimsText,
      versions,
      pdf_path: target,
      pdf_sha256: sha256,
      page_errors: pageErrors,
    }));
  } finally {
    if (browser) await browser.close();
  }
}

main().catch((error) => {
  console.error(error.stack || error.message);
  process.exit(1);
});
