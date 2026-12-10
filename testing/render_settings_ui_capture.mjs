#!/usr/bin/env node
import fs from "node:fs/promises";
import { createRequire } from "node:module";
import path from "node:path";
import process from "node:process";

const require = createRequire(import.meta.url);
const { chromium } = require("playwright");

const SESSION_COOKIE_NAME = "pc1_admin_session";
const DEFAULT_OUTPUT_DIR = "testing/artifacts/ui";
const DEFAULT_BASE_URL = "http://127.0.0.1:5173";
const DEFAULT_TIMEOUT_MS = 45_000;
const DEFAULT_VIEWPORT_WIDTH = 480;
const DEFAULT_VIEWPORT_HEIGHT = 1200;
const DEFAULT_MODULE_PREFIX = "UI TEST :: ";

function parseArgs(argv) {
  const args = {
    baseUrl: DEFAULT_BASE_URL,
    outputDir: DEFAULT_OUTPUT_DIR,
    timeoutMs: DEFAULT_TIMEOUT_MS,
    headful: false,
    settingsPassword: "",
    skipModuleSeeding: false,
    modulePrefix: DEFAULT_MODULE_PREFIX,
    viewportWidth: DEFAULT_VIEWPORT_WIDTH,
    viewportHeight: DEFAULT_VIEWPORT_HEIGHT,
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    const next = () => {
      if (i + 1 >= argv.length) {
        throw new Error(`Missing value for ${arg}`);
      }
      i += 1;
      return argv[i];
    };

    switch (arg) {
      case "--base-url":
        args.baseUrl = next();
        break;
      case "--output-dir":
        args.outputDir = next();
        break;
      case "--timeout-ms":
        args.timeoutMs = Number(next());
        break;
      case "--settings-password":
        args.settingsPassword = next();
        break;
      case "--module-prefix":
        args.modulePrefix = next();
        break;
      case "--viewport-width":
        args.viewportWidth = Number(next());
        break;
      case "--viewport-height":
        args.viewportHeight = Number(next());
        break;
      case "--headful":
        args.headful = true;
        break;
      case "--skip-module-seeding":
        args.skipModuleSeeding = true;
        break;
      default:
        throw new Error(`Unknown argument: ${arg}`);
    }
  }

  args.baseUrl = String(args.baseUrl || DEFAULT_BASE_URL).replace(/\/+$/, "");
  if (!Number.isFinite(args.timeoutMs) || args.timeoutMs < 1_000) {
    args.timeoutMs = DEFAULT_TIMEOUT_MS;
  }
  if (!Number.isFinite(args.viewportWidth) || args.viewportWidth < 240) {
    args.viewportWidth = DEFAULT_VIEWPORT_WIDTH;
  }
  if (!Number.isFinite(args.viewportHeight) || args.viewportHeight < 320) {
    args.viewportHeight = DEFAULT_VIEWPORT_HEIGHT;
  }
  if (!args.modulePrefix) {
    args.modulePrefix = DEFAULT_MODULE_PREFIX;
  }

  return args;
}

function sanitizeStem(name) {
  return String(name || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

function stripAnsi(value) {
  return String(value || "").replace(/\u001b\[[0-9;]*m/g, "");
}

async function ensureFreshOutputDir(outputDir) {
  await fs.mkdir(outputDir, { recursive: true });
  const entries = await fs.readdir(outputDir, { withFileTypes: true });
  for (const entry of entries) {
    if (!entry.isFile()) continue;
    if (
      entry.name.endsWith(".png") ||
      entry.name.endsWith(".txt") ||
      entry.name.endsWith(".json")
    ) {
      await fs.rm(path.join(outputDir, entry.name), { force: true });
    }
  }
}

async function writeLines(filePath, lines) {
  const text = `${lines.join("\n")}${lines.length ? "\n" : ""}`;
  await fs.writeFile(filePath, text, "utf-8");
}

function configForType(typeId) {
  switch (typeId) {
    case "news":
      return { news_api_key: "" };
    case "rss":
      return {
        sources: ["good_news", "nasa"],
        rss_feeds: ["https://example.com/feed.xml"],
        num_articles: 2,
        qr_codes: "each",
      };
    case "weather":
      return { temperature_unit: "fahrenheit" };
    case "email":
      return {
        email_host: "imap.gmail.com",
        email_user: "",
        email_password: "",
        polling_interval: 60,
      };
    case "sudoku":
    case "maze":
      return { difficulty: "Medium" };
    case "calendar":
      return {
        ical_sources: [
          { url: "https://calendar.google.com/calendar/ical/example/basic.ics", name: "Family" },
        ],
        view_mode: "month",
      };
    case "webhook":
      return {
        preset: "custom",
        url: "https://api.example.com/status",
        method: "GET",
        headers: { Accept: "application/json" },
        json_path: "",
      };
    case "print_webhook":
      return {
        token: "",
        endpoint_path: "",
        print_sender_ip: false,
        print_content_type: false,
        print_user_agent: false,
        accept_text: true,
        accept_images: true,
        accept_json: true,
        max_image_height_dots: 4096,
      };
    case "text":
      return {
        content_doc: { type: "doc", content: [{ type: "paragraph" }] },
      };
    case "qrcode":
      return { qr_type: "url", content: "https://example.com" };
    default:
      return {};
  }
}

function extractErrorDetail(status, json, text) {
  const detail =
    json?.detail || json?.message || json?.error || (text || "").slice(0, 120);
  return `HTTP ${status}${detail ? ` - ${detail}` : ""}`;
}

async function apiRequest(method, url, { auth = null, data, expected = [200] } = {}) {
  const headers = { Accept: "application/json" };
  if (auth?.cookie) {
    headers.Cookie = auth.cookie;
  }
  let body;
  if (data !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(data);
  }

  const response = await fetch(url, { method, headers, body });
  const text = await response.text();
  let json = null;
  if (text) {
    try {
      json = JSON.parse(text);
    } catch {
      json = null;
    }
  }

  if (!expected.includes(response.status)) {
    throw new Error(`${method} ${url} failed: ${extractErrorDetail(response.status, json, text)}`);
  }

  return {
    status: response.status,
    json,
    text,
    setCookie: response.headers.get("set-cookie") || "",
  };
}

async function ensureAuthCompatibility(baseUrl, settingsPassword) {
  const auth = await apiRequest("GET", `${baseUrl}/api/system/auth/status`, {
    expected: [200],
  });

  if (auth.json?.login_required && !settingsPassword) {
    throw new Error(
      "Device Password is required by backend. Re-run with --settings-password <password>."
    );
  }

  return auth.json || {};
}

async function createSessionAuth(baseUrl, settingsPassword) {
  const login = await apiRequest("POST", `${baseUrl}/api/system/auth/login`, {
    data: { password: settingsPassword, remember: false },
    expected: [200],
  });
  const cookie = login.setCookie.split(";")[0].trim();
  if (!cookie.startsWith(`${SESSION_COOKIE_NAME}=`)) {
    throw new Error("Login succeeded but session cookie was not returned.");
  }
  return { token: "", cookie };
}

async function removeExistingSeedModules(baseUrl, auth, modulePrefix, notes) {
  const modulesRes = await apiRequest("GET", `${baseUrl}/api/modules`, {
    auth,
    expected: [200],
  });
  const modules = Object.values(modulesRes.json?.modules || {});
  const stale = modules.filter(
    (module) =>
      module &&
      typeof module.name === "string" &&
      module.name.startsWith(modulePrefix)
  );

  for (const module of stale) {
    try {
      await apiRequest("DELETE", `${baseUrl}/api/modules/${module.id}`, {
        auth,
        expected: [200, 404],
      });
      notes.push(`Removed stale seeded module: ${module.id}`);
    } catch (error) {
      notes.push(`Could not remove stale module ${module.id}: ${error.message}`);
    }
  }
}

async function seedModulePerType(baseUrl, auth, modulePrefix) {
  const typesRes = await apiRequest("GET", `${baseUrl}/api/module-types`, {
    expected: [200],
  });
  const moduleTypes = Array.isArray(typesRes.json?.moduleTypes)
    ? typesRes.json.moduleTypes
    : [];

  const stamp = Date.now();
  const createdModules = [];
  for (let i = 0; i < moduleTypes.length; i += 1) {
    const type = moduleTypes[i];
    const moduleId = `ui-test-${type.id}-${stamp}-${i}`;
    const payload = {
      id: moduleId,
      type: type.id,
      name: `${modulePrefix}${type.id.toUpperCase()}`,
      config: configForType(type.id),
    };

    const created = await apiRequest("POST", `${baseUrl}/api/modules`, {
      auth,
      data: payload,
      expected: [200],
    });

    createdModules.push({
      id: created.json?.module?.id || moduleId,
      name: created.json?.module?.name || payload.name,
      type: type.id,
      label: type.label || type.id,
    });
  }

  return { moduleTypes, createdModules };
}

async function cleanupCreatedModules(baseUrl, auth, createdModules, failures) {
  for (const module of [...createdModules].reverse()) {
    try {
      await apiRequest("DELETE", `${baseUrl}/api/modules/${module.id}`, {
        auth,
        expected: [200, 404],
      });
    } catch (error) {
      failures.push(`cleanup:${module.id}: ${error.message}`);
    }
  }
}

function sessionCookieValue(cookie) {
  if (!cookie) return "";
  const [nameValue] = cookie.split(";");
  const eqIndex = nameValue.indexOf("=");
  if (eqIndex === -1) return "";
  return nameValue.slice(eqIndex + 1);
}

async function ensureBrowserAuthenticated(page, args) {
  const unlockHeading = page.getByRole("heading", { name: /Unlock Settings/i }).first();
  const needsLogin = await unlockHeading.isVisible().catch(() => false);
  if (!needsLogin) return;

  const password = String(args.settingsPassword || "").trim();
  if (!password) {
    throw new Error("Settings login screen is visible but no password was provided.");
  }

  const passwordInput = page.locator('input[type="password"]').first();
  await passwordInput.waitFor({ state: "visible", timeout: args.timeoutMs });
  await passwordInput.fill(password);
  await page.getByRole("button", { name: /Unlock Settings/i }).first().click();
  await page.getByRole("tab", { name: "GENERAL" }).first().waitFor({
    state: "visible",
    timeout: args.timeoutMs,
  });
  await page.waitForTimeout(300);
}

async function closeModal(page, timeoutMs) {
  // Module editor and picker use an icon close button; other modals use "×".
  const editorClose = page.locator(".ed-panel .ed-x").last();
  if (await editorClose.isVisible().catch(() => false)) {
    await editorClose.click();
    await page.waitForTimeout(250);
    // Closing an editor with problems shows a banner first; close anyway.
    const anyway = page.getByRole("button", { name: "Close anyway" });
    if (await anyway.isVisible().catch(() => false)) {
      await anyway.click();
      await page.waitForTimeout(250);
    }
    return;
  }
  const closeBtn = page.locator("button").filter({ hasText: "×" }).first();
  await closeBtn.waitFor({ state: "visible", timeout: timeoutMs });
  await closeBtn.click();
  await page.waitForTimeout(180);
}

async function clickTab(page, tabName, timeoutMs) {
  const tab = page.getByRole("tab", { name: tabName }).first();
  const fallbackButton = page.getByRole("button", { name: tabName }).first();
  const deadline = Date.now() + timeoutMs;

  if (await tab.isVisible().catch(() => false)) {
    await tab.click();
    await page.waitForTimeout(200);
    return;
  }
  if (await fallbackButton.isVisible().catch(() => false)) {
    await fallbackButton.click();
    await page.waitForTimeout(200);
    return;
  }

  while (Date.now() < deadline) {
    if (await tab.isVisible().catch(() => false)) {
      await tab.click();
      await page.waitForTimeout(200);
      return;
    }
    if (await fallbackButton.isVisible().catch(() => false)) {
      await fallbackButton.click();
      await page.waitForTimeout(200);
      return;
    }
    await page.waitForTimeout(250);
  }

  throw new Error(`Tab '${tabName}' not visible within timeout`);
}

async function withStep(state, stepName, fn) {
  console.log(`[settings-ui] step:start ${stepName}`);
  try {
    await fn();
    console.log(`[settings-ui] step:ok ${stepName}`);
  } catch (error) {
    state.failures.push(`${stepName}: ${stripAnsi(error.message)}`);
    console.log(`[settings-ui] step:fail ${stepName}`);
  }
}

async function capture(
  state,
  page,
  outputDir,
  stem,
  description,
  options = {}
) {
  state.captureIndex += 1;
  const fileName = `${String(state.captureIndex).padStart(2, "0")}_${sanitizeStem(stem)}.png`;
  const filePath = path.join(outputDir, fileName);
  const { locator = null, fullPage = true } = options;
  if (locator) {
    await locator.screenshot({ path: filePath });
  } else {
    await page.screenshot({ path: filePath, fullPage });
  }
  state.manifest.push(`${fileName}\t${description}`);
}

async function captureApWorkflow(state, page, args, outputDir) {
  await withStep(state, "ap_setup_screen", async () => {
    await page.getByRole("heading", { name: /WiFi Setup/i }).waitFor({
      state: "visible",
      timeout: args.timeoutMs,
    });
    await capture(state, page, outputDir, "wifi_setup", "WiFi setup screen (AP mode)");
  });

  await withStep(state, "ap_manual_entry", async () => {
    const manualEntry = page
      .getByRole("button", { name: /Enter network name manually/i })
      .first();
    await manualEntry.waitFor({ state: "visible", timeout: args.timeoutMs });
    await manualEntry.click();
    await capture(
      state,
      page,
      outputDir,
      "wifi_setup_manual_entry",
      "WiFi setup screen (manual SSID entry)"
    );
  });
}

async function captureClientWorkflow(state, page, args, outputDir, createdModules) {
  await withStep(state, "general_tab", async () => {
    await clickTab(page, "GENERAL", args.timeoutMs);
    await capture(state, page, outputDir, "general_tab", "General tab");
  });

  await withStep(state, "channels_tab", async () => {
    await clickTab(page, "CHANNELS", args.timeoutMs);
    await capture(state, page, outputDir, "channels_tab", "Channels tab");
  });

  await withStep(state, "schedule_modal", async () => {
    await clickTab(page, "CHANNELS", args.timeoutMs);
    const scheduleButton = page.locator('button[title="Configure Schedule"]').first();
    await scheduleButton.waitFor({ state: "visible", timeout: args.timeoutMs });
    await scheduleButton.click();
    await page.getByText(/Schedule Channel/i).first().waitFor({
      state: "visible",
      timeout: args.timeoutMs,
    });
    const scheduleModal = page
      .locator('.fixed.inset-0 div[class*="max-w-"]')
      .filter({ hasText: "Schedule Channel" })
      .last();
    await capture(state, page, outputDir, "schedule_modal", "Schedule modal", {
      locator: scheduleModal,
      fullPage: false,
    });
    await closeModal(page, args.timeoutMs);
  });

  await withStep(state, "add_module_to_channel_modal", async () => {
    await clickTab(page, "CHANNELS", args.timeoutMs);
    const addButton = page
      .locator('button[title="Add a module to this channel"]')
      .first();
    await addButton.waitFor({ state: "visible", timeout: args.timeoutMs });
    await addButton.scrollIntoViewIfNeeded();
    await addButton.click();
    await page.getByText(/Add a module to channel/i).first().waitFor({
      state: "visible",
      timeout: args.timeoutMs,
    });
    await fitViewportToPanel(page, args);
    const addChannelModal = page
      .locator(".ed-panel")
      .filter({ hasText: "Add a module to channel" })
      .last();
    await capture(
      state,
      page,
      outputDir,
      "add_module_modal_channel",
      "Add module modal (channel assignment)",
      { locator: addChannelModal, fullPage: false }
    );
    await closeModal(page, args.timeoutMs);
  });

  await withStep(state, "create_unassigned_modal", async () => {
    await clickTab(page, "CHANNELS", args.timeoutMs);
    const addUnassigned = page.locator('button[title="Add a new unassigned module"]');
    await addUnassigned.waitFor({ state: "visible", timeout: args.timeoutMs });
    await addUnassigned.scrollIntoViewIfNeeded();
    await addUnassigned.click();
    await page.getByText(/^Create a module$/).first().waitFor({
      state: "visible",
      timeout: args.timeoutMs,
    });
    await fitViewportToPanel(page, args);
    const addUnassignedModal = page
      .locator(".ed-panel")
      .filter({ hasText: "Create a module" })
      .last();
    await capture(
      state,
      page,
      outputDir,
      "add_module_modal_unassigned",
      "Create module modal (unassigned)",
      { locator: addUnassignedModal, fullPage: false }
    );
    await closeModal(page, args.timeoutMs);
  });

  const sortedModules = [...createdModules].sort((a, b) =>
    a.type.localeCompare(b.type)
  );
  for (const module of sortedModules) {
    await withStep(state, `edit_module_${module.type}`, async () => {
      await clickTab(page, "CHANNELS", args.timeoutMs);
      const card = page
        .locator('[data-dnd-item="true"]')
        .filter({ hasText: module.name })
        .first();
      await card.waitFor({ state: "visible", timeout: args.timeoutMs });
      await card.scrollIntoViewIfNeeded();
      await card.click();
      const editModal = page.locator('.ed-panel[aria-labelledby="edit-module-title"]').last();
      await editModal.waitFor({ state: "visible", timeout: args.timeoutMs });
      await page.mouse.move(0, 0);
      await waitForReceiptPreview(page);
      await fitViewportToPanel(page, args);
      await page.waitForTimeout(400);
      await capture(
        state,
        page,
        outputDir,
        `edit_module_${module.type}`,
        `Edit module modal (${module.type})`,
        { locator: editModal, fullPage: false }
      );
      if (module.type === "image") {
        await captureImageCropper(state, page, outputDir, editModal);
      }
      await closeModal(page, args.timeoutMs);
    });
  }
}

async function waitForReceiptPreview(page) {
  // The editor draws a receipt preview on PC-1; wait until it shows (or says why not).
  await page
    .waitForFunction(
      () => {
        const band = document.querySelector(".ed-pv");
        if (!band) return true;
        const img = band.querySelector(".ed-pv-paper img");
        if (img && img.complete && !band.querySelector(".busy")) return true;
        return /Nothing prints|Couldn/.test(band.textContent || "");
      },
      null,
      { timeout: 15000 }
    )
    .catch(() => {});
}

async function fitViewportToPanel(page, args) {
  // Size the window to the editor's content so the whole form is captured, the way it
  // looks scrolled: a full-height sheet on phones, a centred panel on desktop.
  // Start from the base size: a taller window would stretch scrollHeight to fill it.
  await page.setViewportSize({ width: args.viewportWidth, height: args.viewportHeight || 844 });
  await page.waitForTimeout(100);
  const needed = await page.evaluate(() => {
    const panel = document.querySelector(".ed-panel");
    if (!panel) return 0;
    const parts = [".ed-head", ".ed-foot"].map((sel) => panel.querySelector(sel)?.offsetHeight || 0);
    const scroll = panel.querySelector(".ed-scroll");
    return parts[0] + parts[1] + (scroll ? scroll.scrollHeight : 0) + 8;
  });
  if (!needed) return;
  const width = args.viewportWidth;
  const height = width < 640 ? Math.max(needed, 640) : Math.ceil(needed / 0.92) + 40;
  await page.setViewportSize({ width, height });
  await page.waitForTimeout(150);
}

async function captureImageCropper(state, page, outputDir, editModal) {
  // Pick a generated picture so the crop / zoom / rotate tools show.
  const dataUrl = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = 640;
    canvas.height = 480;
    const ctx = canvas.getContext("2d");
    const sky = ctx.createLinearGradient(0, 0, 0, 480);
    sky.addColorStop(0, "#9cc3e6");
    sky.addColorStop(1, "#f4e2c4");
    ctx.fillStyle = sky;
    ctx.fillRect(0, 0, 640, 480);
    ctx.fillStyle = "#f2b33d";
    ctx.beginPath();
    ctx.arc(470, 150, 60, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#4f6b3a";
    ctx.beginPath();
    ctx.moveTo(0, 480);
    ctx.lineTo(180, 260);
    ctx.lineTo(340, 400);
    ctx.lineTo(480, 300);
    ctx.lineTo(640, 480);
    ctx.fill();
    return canvas.toDataURL("image/png");
  });
  const buffer = Buffer.from(dataUrl.split(",")[1], "base64");
  await editModal.locator('input[type="file"]').first().setInputFiles({
    name: "hills.png",
    mimeType: "image/png",
    buffer,
  });
  await page.waitForTimeout(600);
  await waitForReceiptPreview(page);
  await fitViewportToPanel(page, { viewportWidth: page.viewportSize().width, viewportHeight: 0 });
  await page.waitForTimeout(400);
  await capture(
    state,
    page,
    outputDir,
    "edit_module_image_cropping",
    "Edit module modal (image, after choosing a picture)",
    { locator: editModal, fullPage: false }
  );
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const outputDir = path.resolve(args.outputDir);
  await ensureFreshOutputDir(outputDir);
  console.log(`[settings-ui] output_dir=${outputDir}`);

  const state = {
    captureIndex: 0,
    manifest: [],
    failures: [],
    warnings: [],
  };
  const notes = [];

  let createdModules = [];
  let browser = null;
  const apiAuth = { cookie: "" };
  try {
    console.log("[settings-ui] checking auth compatibility");
    const authStatus = await ensureAuthCompatibility(
      args.baseUrl,
      String(args.settingsPassword || "").trim()
    );
    notes.push(`auth_mode=${authStatus.auth_mode || "unknown"}`);

    if (authStatus.login_required && args.settingsPassword) {
      apiAuth.cookie = (await createSessionAuth(args.baseUrl, args.settingsPassword)).cookie;
      notes.push("auth_strategy=session_cookie");
    } else {
      notes.push("auth_strategy=none");
    }

    console.log("[settings-ui] fetching wifi status");
    const wifi = await apiRequest("GET", `${args.baseUrl}/api/wifi/status`, {
      auth: apiAuth,
      expected: [200],
    });
    const wifiMode = wifi.json?.mode || "unknown";
    notes.push(`wifi_mode=${wifiMode}`);

    if (!args.skipModuleSeeding && wifiMode !== "ap") {
      console.log("[settings-ui] seeding module instances for editor captures");
      await removeExistingSeedModules(
        args.baseUrl,
        apiAuth,
        args.modulePrefix,
        notes
      );
      const seeded = await seedModulePerType(
        args.baseUrl,
        apiAuth,
        args.modulePrefix
      );
      createdModules = seeded.createdModules;
      notes.push(`seeded_modules=${createdModules.length}`);
      console.log(`[settings-ui] seeded_modules=${createdModules.length}`);
    } else if (args.skipModuleSeeding) {
      notes.push("module_seeding=skipped_by_flag");
    } else {
      notes.push("module_seeding=skipped_ap_mode");
    }

    console.log("[settings-ui] launching browser");
    browser = await chromium.launch({ headless: !args.headful });
    const context = await browser.newContext({
      viewport: { width: args.viewportWidth, height: args.viewportHeight },
    });

    if (apiAuth.cookie) {
      await context.addCookies([
        {
          name: SESSION_COOKIE_NAME,
          value: sessionCookieValue(apiAuth.cookie),
          url: args.baseUrl,
          httpOnly: true,
          sameSite: "Lax",
        },
      ]);
    }

    const page = await context.newPage();

    page.on("dialog", async (dialog) => {
      const promptSecret = String(args.settingsPassword || "").trim();
      if (dialog.type() === "prompt" && promptSecret) {
        await dialog.accept(promptSecret);
      } else if (dialog.type() === "confirm") {
        await dialog.accept();
      } else {
        await dialog.dismiss();
      }
      state.warnings.push(`dialog:${dialog.type()}:${dialog.message()}`);
    });
    page.on("pageerror", (error) => {
      state.warnings.push(`pageerror:${error.message}`);
    });
    page.on("console", (msg) => {
      const type = msg.type();
      if (type === "error" || type === "warning") {
        state.warnings.push(`console.${type}:${msg.text()}`);
      }
    });

    await page.goto(args.baseUrl, {
      waitUntil: "domcontentloaded",
      timeout: args.timeoutMs,
    });
    console.log("[settings-ui] page loaded");
    await page.waitForTimeout(600);

    const isSettingsUi = await page
      .locator("h1", { hasText: "PC-1 SETTINGS" })
      .first()
      .isVisible()
      .catch(() => false);
    const isApUi = await page
      .getByRole("heading", { name: /WiFi Setup/i })
      .first()
      .isVisible()
      .catch(() => false);

    if (isApUi && !isSettingsUi) {
      await captureApWorkflow(state, page, args, outputDir);
    } else {
      await ensureBrowserAuthenticated(page, args);
      await captureClientWorkflow(state, page, args, outputDir, createdModules);
    }

    await context.close();
  } catch (error) {
    state.failures.push(`fatal:${stripAnsi(error.message)}`);
  } finally {
    if (browser) {
      await browser.close();
    }
    await cleanupCreatedModules(
      args.baseUrl,
      apiAuth,
      createdModules,
      state.failures
    );
  }

  await writeLines(path.join(outputDir, "manifest.txt"), state.manifest);
  await writeLines(
    path.join(outputDir, "failures.txt"),
    state.failures.length ? state.failures : ["OK"]
  );
  await writeLines(path.join(outputDir, "notes.txt"), notes);
  if (state.warnings.length) {
    await writeLines(path.join(outputDir, "runtime_warnings.txt"), state.warnings);
  }

  console.log(
    `[settings-ui] wrote ${state.manifest.length} screenshots to ${outputDir}`
  );
  if (state.failures.length) {
    console.error(
      `[settings-ui] completed with ${state.failures.length} failures. See failures.txt`
    );
    return 1;
  }
  return 0;
}

main()
  .then((code) => {
    process.exit(code);
  })
  .catch((error) => {
    console.error(`[settings-ui] fatal: ${error.message}`);
    process.exit(1);
  });
