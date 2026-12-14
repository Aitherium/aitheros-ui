"use strict";

/**
 * test_windows_launchers.cjs — Verification suite for Windows local-first desktop launchers:
 *   1. `node --check` syntax validation for aitherone-desktop.cjs, strata-desktop.cjs, mission-control-desktop.cjs, nexus-desktop.cjs, and this test
 *   2. Module exports, port/URL defaults, and server script resolution
 *   3. URL tab formatting (`buildAitherOneUrl` + `ensureAitherOneUrl({ tab })`)
 *   4. Fallback URL handling when local server cannot start (default & custom `fallbackUrl`)
 *   5. Live `ensureAitherOneUrl()`, `ensureStrataUrl()`, `ensureMissionControlUrl()`, and `ensureNexusUrl()` smoke checks + `/health` JSON verification
 */

const assert = require("assert");
const fs = require("fs");
const http = require("http");
const os = require("os");
const path = require("path");
const { execFile, execFileSync } = require("child_process");

const WIN_DIR = path.resolve(__dirname, "..");
const AITHERONE_FILE = path.join(WIN_DIR, "aitherone-desktop.cjs");
const STRATA_FILE = path.join(WIN_DIR, "strata-desktop.cjs");
const MISSION_CONTROL_FILE = path.join(WIN_DIR, "mission-control-desktop.cjs");
const NEXUS_FILE = path.join(WIN_DIR, "nexus-desktop.cjs");
const SHELL_NEXT_FILE = path.join(WIN_DIR, "shell-next-desktop.cjs");
const SELF_FILE = __filename;
const OFFLINE = process.env.AITHER_TEST_OFFLINE === "1";

function httpGetJson(url, timeoutMs = 2000) {
  return new Promise((resolve, reject) => {
    const req = http.get(url, { timeout: timeoutMs }, (res) => {
      let body = "";
      res.setEncoding("utf8");
      res.on("data", (chunk) => { body += chunk; });
      res.on("end", () => {
        try {
          resolve({ statusCode: res.statusCode, json: JSON.parse(body) });
        } catch (err) {
          reject(new Error(`Invalid JSON from ${url}: ${body.slice(0, 200)}`));
        }
      });
    });
    req.on("timeout", () => {
      req.destroy(new Error(`Timeout fetching ${url}`));
    });
    req.on("error", reject);
  });
}

function httpGetText(url, timeoutMs = 2000) {
  return new Promise((resolve, reject) => {
    const req = http.get(url, { timeout: timeoutMs }, (res) => {
      let body = "";
      res.setEncoding("utf8");
      res.on("data", (chunk) => { body += chunk; });
      res.on("end", () => {
        resolve({ statusCode: res.statusCode, body });
      });
    });
    req.on("timeout", () => {
      req.destroy(new Error(`Timeout fetching ${url}`));
    });
    req.on("error", reject);
  });
}

async function run() {
  let passed = 0;
  function ok(label) {
    passed += 1;
    console.log(`PASS [${passed}]: ${label}`);
  }

  // 1. Syntax checks via `node --check`
  for (const file of [AITHERONE_FILE, STRATA_FILE, MISSION_CONTROL_FILE, NEXUS_FILE, SHELL_NEXT_FILE, SELF_FILE]) {
    execFileSync(process.execPath, ["--check", file], { stdio: "pipe" });
    ok(`node --check ${path.basename(file)}`);
  }

  // 2. Load modules and verify constants/exports/script resolution
  const aitherone = require(AITHERONE_FILE);
  const strata = require(STRATA_FILE);
  const missionControl = require(MISSION_CONTROL_FILE);
  const nexus = require(NEXUS_FILE);
  const shellNext = require(SHELL_NEXT_FILE);

  assert.strictEqual(aitherone.AITHERONE_PORT, Number(process.env.AITHERONE_PORT || process.env.AITHER_ONE_PORT || 8224));
  assert.strictEqual(aitherone.AITHERONE_LOCAL_URL, `http://127.0.0.1:${aitherone.AITHERONE_PORT}/`);
  assert.strictEqual(aitherone.AITHERONE_HEALTH_URL, `http://127.0.0.1:${aitherone.AITHERONE_PORT}/health`);
  assert.strictEqual(aitherone.AITHERONE_REMOTE_FALLBACK, "https://one.aitherium.com/");
  assert.strictEqual(typeof aitherone.buildAitherOneUrl, "function");
  assert.strictEqual(typeof aitherone.ensureAitherOneUrl, "function");
  assert.ok(aitherone.resolveServerScript(), "resolveServerScript() must find awnix-aitherone-server");
  ok("aitherone-desktop.cjs exports & script resolution");

  assert.strictEqual(strata.STRATA_PORT, Number(process.env.AWNIX_STRATA_PORT || process.env.STRATA_PORT || 9445));
  assert.strictEqual(strata.STRATA_LOCAL_URL, `http://127.0.0.1:${strata.STRATA_PORT}/`);
  assert.strictEqual(strata.STRATA_HEALTH_URL, `http://127.0.0.1:${strata.STRATA_PORT}/health`);
  assert.strictEqual(strata.STRATA_REMOTE_FALLBACK, "https://app.aitherium.com/workspace/storage");
  assert.strictEqual(typeof strata.ensureStrataUrl, "function");
  assert.ok(strata.resolveServerScript(), "resolveServerScript() must find awnix-strata-server");
  ok("strata-desktop.cjs exports & script resolution");

  assert.strictEqual(missionControl.MC_PORT, Number(process.env.AWNIX_MC_PORT || 9446));
  assert.strictEqual(missionControl.MC_LOCAL_BASE, `http://127.0.0.1:${missionControl.MC_PORT}`);
  assert.strictEqual(missionControl.MC_HEALTH_URL, `http://127.0.0.1:${missionControl.MC_PORT}/brain`);
  assert.strictEqual(missionControl.MC_REMOTE_FALLBACK, "https://app.aitherium.com/workspace/brain");
  assert.strictEqual(typeof missionControl.probeHealth, "function");
  assert.strictEqual(typeof missionControl.spawnLocalServer, "function");
  assert.strictEqual(typeof missionControl.ensureMissionControlUrl, "function");
  assert.ok(missionControl.resolveServerScript(), "resolveServerScript() must find awnix-mission-control-server");
  ok("mission-control-desktop.cjs exports & script resolution");

  assert.strictEqual(nexus.NEXUS_PORT, Number(process.env.AITHER_NEXUS_PORT || process.env.AWNIX_NEXUS_PORT || process.env.NEXUS_PORT || 8225));
  assert.strictEqual(nexus.NEXUS_LOCAL_URL, `http://127.0.0.1:${nexus.NEXUS_PORT}/nexus`);
  assert.strictEqual(nexus.NEXUS_HEALTH_URL, `http://127.0.0.1:${nexus.NEXUS_PORT}/health`);
  assert.strictEqual(nexus.NEXUS_REMOTE_FALLBACK, "https://app.aitherium.com/workspace/one?tab=knowledge");
  assert.strictEqual(typeof nexus.probeHealth, "function");
  assert.strictEqual(typeof nexus.spawnLocalServer, "function");
  assert.strictEqual(typeof nexus.buildNexusUrl, "function");
  assert.strictEqual(typeof nexus.ensureNexusUrl, "function");
  assert.ok(nexus.resolveServerScript(), "resolveServerScript() must find awnix-nexus-server");
  ok("nexus-desktop.cjs exports & script resolution");

  // 2b. Opt-in AitherOS Shell Next (aitheros-shell.exe) launcher contract & discovery
  assert.strictEqual(shellNext.SHELL_NEXT_BINARY_WIN, "aitheros-shell.exe");
  assert.strictEqual(shellNext.SHELL_NEXT_BINARY_UNIX, "aitheros-shell");
  assert.deepStrictEqual(Array.from(shellNext.SHELL_NEXT_RUNTIMES), ["auto", "blitz", "webview"]);
  assert.strictEqual(typeof shellNext.isShellNextOptIn, "function");
  assert.strictEqual(typeof shellNext.resolveShellNextBinary, "function");
  assert.strictEqual(typeof shellNext.buildShellNextLaunchSpec, "function");
  assert.strictEqual(typeof shellNext.launchShellNext, "function");
  assert.strictEqual(typeof shellNext.launchShellNextIfOptIn, "function");

  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "aither-shell-next-win-"));
  try {
    // Default opt-in must be false so apps/desk remains the default companion shell
    assert.strictEqual(shellNext.isShellNextOptIn({ env: {}, homeDir: tmpHome }), false);
    assert.strictEqual(shellNext.isShellNextOptIn({ env: { AITHEROS_SHELL_NEXT: "1" }, homeDir: tmpHome }), true);
    assert.strictEqual(shellNext.isShellNextOptIn({ env: { AITHER_COMPANION_SHELL: "shell-next" }, homeDir: tmpHome }), true);
    assert.strictEqual(shellNext.isShellNextOptIn({ env: { AITHEROS_SHELL_NEXT: "0", AITHER_COMPANION_SHELL: "shell-next" }, homeDir: tmpHome }), false);

    // Settings-based opt-in (~/.aither/settings.json)
    fs.mkdirSync(path.join(tmpHome, ".aither"), { recursive: true });
    fs.writeFileSync(
      path.join(tmpHome, ".aither", "settings.json"),
      JSON.stringify({ desktop: { companion_shell: "shell-next" } }),
      "utf8",
    );
    assert.strictEqual(shellNext.isShellNextOptIn({ env: {}, homeDir: tmpHome }), true);
    fs.unlinkSync(path.join(tmpHome, ".aither", "settings.json"));

    // Missing binary skips gracefully with fallback="apps/desk"
    const missingSpec = shellNext.buildShellNextLaunchSpec({
      platform: "win32",
      env: { PATH: "", LOCALAPPDATA: path.join(tmpHome, "AppData", "Local") },
      homeDir: tmpHome,
      repoRoot: tmpHome,
    });
    assert.strictEqual(missingSpec.ok, false);
    assert.strictEqual(missingSpec.reason, "binary_not_found");
    assert.strictEqual(missingSpec.fallback, "apps/desk");

    const skippedOptIn = shellNext.launchShellNextIfOptIn({
      platform: "win32",
      env: { PATH: "" },
      homeDir: tmpHome,
      repoRoot: tmpHome,
    });
    assert.strictEqual(skippedOptIn.launched, false);
    assert.strictEqual(skippedOptIn.skipped, true);
    assert.strictEqual(skippedOptIn.reason, "opt_in_disabled");
    assert.strictEqual(skippedOptIn.fallback, "apps/desk");

    // Stage fake Windows aitheros-shell.exe & runtime binaries in portable %LOCALAPPDATA%\AitherOS\shell-next
    const localAppData = path.join(tmpHome, "AppData", "Local");
    const installDir = path.join(localAppData, "AitherOS", "shell-next");
    fs.mkdirSync(installDir, { recursive: true });
    const winDefaultBin = path.join(installDir, "aitheros-shell.exe");
    const winBlitzBin = path.join(installDir, "aitheros-shell-blitz.exe");
    const winWebviewBin = path.join(installDir, "aitheros-shell-webview.exe");
    fs.writeFileSync(winDefaultBin, "MZ-stub", "utf8");
    fs.writeFileSync(winBlitzBin, "MZ-blitz", "utf8");
    fs.writeFileSync(winWebviewBin, "MZ-webview", "utf8");

    const resAuto = shellNext.resolveShellNextBinary({
      platform: "win32",
      env: { PATH: "", LOCALAPPDATA: localAppData },
      homeDir: tmpHome,
      repoRoot: tmpHome,
    });
    assert.strictEqual(resAuto.found, true);
    assert.strictEqual(resAuto.binPath, winDefaultBin);

    const resBlitz = shellNext.resolveShellNextBinary({
      runtime: "blitz",
      platform: "win32",
      env: { PATH: "", LOCALAPPDATA: localAppData },
      homeDir: tmpHome,
      repoRoot: tmpHome,
    });
    assert.strictEqual(resBlitz.found, true);
    assert.strictEqual(resBlitz.binPath, winBlitzBin);

    const resWebview = shellNext.resolveShellNextBinary({
      runtime: "webview",
      platform: "win32",
      env: { PATH: "", LOCALAPPDATA: localAppData },
      homeDir: tmpHome,
      repoRoot: tmpHome,
    });
    assert.strictEqual(resWebview.found, true);
    assert.strictEqual(resWebview.binPath, winWebviewBin);

    // Mock spawn via launchShellNextIfOptIn when opted in
    const spawnCalls = [];
    const launched = shellNext.launchShellNextIfOptIn({
      runtime: "blitz",
      blitzControl: true,
      extraArgs: ["--workspace", "tnt_aitherium"],
      platform: "win32",
      env: { PATH: "", LOCALAPPDATA: localAppData, AITHEROS_SHELL_NEXT: "1" },
      homeDir: tmpHome,
      repoRoot: tmpHome,
      spawnFn: (bin, args, opts) => {
        spawnCalls.push({ bin, args, opts });
        return { pid: 4242, on: () => {}, unref: () => {} };
      },
    });
    assert.strictEqual(launched.launched, true);
    assert.strictEqual(launched.pid, 4242);
    assert.strictEqual(launched.binPath, winBlitzBin);
    assert.deepStrictEqual(launched.args, ["--blitz-control", "--workspace", "tnt_aitherium"]);
    assert.strictEqual(spawnCalls.length, 1);
    assert.strictEqual(spawnCalls[0].opts.detached, true);
    assert.strictEqual(spawnCalls[0].opts.env.AITHEROS_SHELL_RUNTIME, "blitz");

    // Verify Windows fleet-checkin script includes opt-in aitheros-shell.exe detection alongside apps\desk
    const winCheckinPs1 = fs.readFileSync(path.join(WIN_DIR, "aither-windows-fleet-checkin.ps1"), "utf8");
    assert.ok(winCheckinPs1.includes("aitheros-shell.exe"), "aither-windows-fleet-checkin.ps1 must check for opt-in aitheros-shell.exe");
    assert.ok(winCheckinPs1.includes("shell_next_present"), "aither-windows-fleet-checkin.ps1 receipt must include shell_next_present");
    assert.ok(winCheckinPs1.includes("apps\\desk"), "aither-windows-fleet-checkin.ps1 must preserve apps\\desk restart flow");
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
  ok("shell-next-desktop.cjs opt-in gating, Windows aitheros-shell.exe discovery, mock spawn & fleet-checkin hook");

  // 3. URL tab formatting unit tests
  assert.strictEqual(
    aitherone.buildAitherOneUrl("http://127.0.0.1:8224/"),
    "http://127.0.0.1:8224/"
  );
  assert.strictEqual(
    aitherone.buildAitherOneUrl("http://127.0.0.1:8224/", ""),
    "http://127.0.0.1:8224/"
  );
  assert.strictEqual(
    aitherone.buildAitherOneUrl("http://127.0.0.1:8224/", "   "),
    "http://127.0.0.1:8224/"
  );
  assert.strictEqual(
    aitherone.buildAitherOneUrl("http://127.0.0.1:8224/", "docs"),
    "http://127.0.0.1:8224/?tab=docs"
  );
  assert.strictEqual(
    aitherone.buildAitherOneUrl("http://127.0.0.1:8224/", "  sheets  "),
    "http://127.0.0.1:8224/?tab=sheets"
  );
  assert.strictEqual(
    aitherone.buildAitherOneUrl("http://127.0.0.1:8224/?view=compact", "slides"),
    "http://127.0.0.1:8224/?view=compact&tab=slides"
  );
  const encodedUrl = new URL(aitherone.buildAitherOneUrl("http://127.0.0.1:8224/", "mail & chat"));
  assert.strictEqual(encodedUrl.searchParams.get("tab"), "mail & chat");
  ok("buildAitherOneUrl() tab formatting & encoding");

  // 4. Fallback URL tests in isolated child process with empty PATH and unused ports
  const fallbackScript = `
    (async () => {
      const a = require(${JSON.stringify(AITHERONE_FILE)});
      const s = require(${JSON.stringify(STRATA_FILE)});
      const mc = require(${JSON.stringify(MISSION_CONTROL_FILE)});
      const nx = require(${JSON.stringify(NEXUS_FILE)});
      const r1 = await a.ensureAitherOneUrl({ waitMs: 100 });
      const r2 = await a.ensureAitherOneUrl({ waitMs: 100, tab: "docs", fallbackUrl: "https://custom.aitherium.com/one" });
      const r3 = await s.ensureStrataUrl({ waitMs: 100 });
      const r4 = await s.ensureStrataUrl({ waitMs: 100, fallbackUrl: "https://custom.aitherium.com/strata" });
      const r5 = await mc.ensureMissionControlUrl({ waitMs: 100 });
      const r6 = await mc.ensureMissionControlUrl({ waitMs: 100, route: "/dreams", fallbackUrl: "https://custom.aitherium.com/brain" });
      const r7 = await nx.ensureNexusUrl({ waitMs: 100 });
      const r8 = await nx.ensureNexusUrl({ waitMs: 100, fallbackUrl: "https://custom.aitherium.com/nexus" });
      console.log(JSON.stringify({ r1, r2, r3, r4, r5, r6, r7, r8 }));
    })().catch((e) => { console.error(e); process.exit(1); });
  `;
  const fbOut = execFileSync(process.execPath, ["-e", fallbackScript], {
    env: {
      PATH: "",
      AITHERONE_PORT: "19424",
      AWNIX_STRATA_PORT: "19445",
      AWNIX_MC_PORT: "19446",
      AITHER_NEXUS_PORT: "19425",
    },
    encoding: "utf8",
  }).trim();
  const fb = JSON.parse(fbOut);
  assert.strictEqual(fb.r1, "https://one.aitherium.com/");
  assert.strictEqual(fb.r2, "https://custom.aitherium.com/one");
  assert.strictEqual(fb.r3, "https://app.aitherium.com/workspace/storage");
  assert.strictEqual(fb.r4, "https://custom.aitherium.com/strata");
  assert.strictEqual(fb.r5, "https://app.aitherium.com/workspace/brain");
  assert.strictEqual(fb.r6, "https://custom.aitherium.com/brain");
  assert.strictEqual(fb.r7, "https://app.aitherium.com/workspace/one?tab=knowledge");
  assert.strictEqual(fb.r8, "https://custom.aitherium.com/nexus");
  ok("remote fallback (default & custom fallbackUrl) for AitherOne, Strata, Mission Control, and AitherNexus");

  if (OFFLINE) {
    // 5a. Offline structural & contract assertions (no live daemon ports required)
    assert.strictEqual(strata.buildStrataUrl("http://127.0.0.1:9445/", ""), "http://127.0.0.1:9445/");
    assert.strictEqual(strata.buildStrataUrl("http://127.0.0.1:9445/", "/projects"), "http://127.0.0.1:9445/?path=%2Fprojects");
    assert.strictEqual(nexus.buildNexusUrl("http://127.0.0.1:8225/nexus", ""), "http://127.0.0.1:8225/nexus");
    assert.strictEqual(nexus.buildNexusUrl("http://127.0.0.1:8225/nexus", "graph"), "http://127.0.0.1:8225/nexus?tab=graph");
    ok("offline URL builders for Strata and AitherNexus");

    const serverExpectations = [
      ["aitherone", aitherone.resolveServerScript(), ["/health"]],
      ["strata", strata.resolveServerScript(), ["/health", "awnix-strata-server"]],
      ["mission-control", missionControl.resolveServerScript(), ["/health", "/brain", "/dreams", "/decisions", "/tasks", "awnix-mission-control"]],
      ["nexus", nexus.resolveServerScript(), ["/health", "/nexus", "AitherNexus-Local"]],
    ];
    for (const [label, scriptPath, markers] of serverExpectations) {
      assert.ok(scriptPath && fs.existsSync(scriptPath), `${label} server script missing: ${scriptPath}`);
      const raw = fs.readFileSync(scriptPath);
      assert.strictEqual(raw.includes(Buffer.from("\r\n")), false, `${label} server script must use LF line endings`);
      const text = raw.toString("utf8");
      for (const m of markers) {
        assert.ok(text.includes(m), `${label} server script missing contract marker ${m}`);
      }
      execFileSync("python3", ["-c", "import ast, pathlib, sys; ast.parse(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'))", scriptPath], { stdio: "pipe" });
      ok(`offline server script contract & syntax (${label})`);
    }

    // Ephemeral loopback mock server to test probeHealth + route normalization without hitting real :8224/:9445/:9446/:8225
    const mockSrv = http.createServer((req, res) => {
      if (req.url === "/health") {
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ ok: true }));
        return;
      }
      res.writeHead(200, { "Content-Type": "text/html" });
      res.end("<html><body>flame ok</body></html>");
    });
    await new Promise((resolve) => mockSrv.listen(0, "127.0.0.1", resolve));
    const mockPort = String(mockSrv.address().port);
    try {
      const mockCheckScript = `
        (async () => {
          const a = require(${JSON.stringify(AITHERONE_FILE)});
          const s = require(${JSON.stringify(STRATA_FILE)});
          const mc = require(${JSON.stringify(MISSION_CONTROL_FILE)});
          const nx = require(${JSON.stringify(NEXUS_FILE)});
          const oneUrl = await a.ensureAitherOneUrl({ waitMs: 500, tab: "docs" });
          const strataUrl = await s.ensureStrataUrl({ waitMs: 500, path: "/data" });
          const mcBrain = await mc.ensureMissionControlUrl({ waitMs: 500, route: "/brain#flame" });
          const mcDreams = await mc.ensureMissionControlUrl({ waitMs: 500, route: "dreams" });
          const nxUrl = await nx.ensureNexusUrl({ waitMs: 500, tab: "graph" });
          const probes = [
            await a.probeHealth(500),
            await s.probeHealth(500),
            await mc.probeHealth(500),
            await nx.probeHealth(500),
          ];
          console.log(JSON.stringify({ oneUrl, strataUrl, mcBrain, mcDreams, nxUrl, probes }));
        })().catch((e) => { console.error(e); process.exit(1); });
      `;
      const mockOut = await new Promise((resolve, reject) => {
        execFile(
          process.execPath,
          ["-e", mockCheckScript],
          {
            env: {
              PATH: "",
              AITHERONE_PORT: mockPort,
              AWNIX_STRATA_PORT: mockPort,
              AWNIX_MC_PORT: mockPort,
              AITHER_NEXUS_PORT: mockPort,
            },
            encoding: "utf8",
          },
          (err, stdout, stderr) => {
            if (err) {
              reject(new Error(`mockCheckScript failed: ${err.message}\n${stderr || ""}`));
              return;
            }
            resolve((stdout || "").trim());
          },
        );
      });
      const mockRes = JSON.parse(mockOut);
      assert.strictEqual(mockRes.oneUrl, `http://127.0.0.1:${mockPort}/?tab=docs`);
      assert.strictEqual(mockRes.strataUrl, `http://127.0.0.1:${mockPort}/?path=%2Fdata`);
      assert.strictEqual(mockRes.mcBrain, `http://127.0.0.1:${mockPort}/brain#flame`);
      assert.strictEqual(mockRes.mcDreams, `http://127.0.0.1:${mockPort}/dreams`);
      assert.strictEqual(mockRes.nxUrl, `http://127.0.0.1:${mockPort}/nexus?tab=graph`);
      assert.deepStrictEqual(mockRes.probes, [true, true, true, true]);
      ok("offline mock-port probeHealth & URL route normalization across all 4 launchers");
    } finally {
      await new Promise((resolve) => mockSrv.close(resolve));
    }

    console.log(`\nALL ${passed} OFFLINE TESTS PASSED`);
    return;
  }

  // 5. Live smoke checks: ensureAitherOneUrl() and ensureStrataUrl()
  const liveOneUrl = await aitherone.ensureAitherOneUrl({ waitMs: 5000 });
  assert.strictEqual(liveOneUrl, aitherone.AITHERONE_LOCAL_URL, `Expected local AitherOne URL, got ${liveOneUrl}`);
  assert.strictEqual(await aitherone.probeHealth(1000), true, "AitherOne health probe must succeed");
  const oneHealth = await httpGetJson(aitherone.AITHERONE_HEALTH_URL);
  assert.strictEqual(oneHealth.statusCode, 200);
  assert.strictEqual(oneHealth.json.ok, true);
  ok(`live ensureAitherOneUrl() -> ${liveOneUrl} (/health ok=true)`);

  const liveOneTabUrl = await aitherone.ensureAitherOneUrl({
    waitMs: 3500,
    tab: "docs",
    fallbackUrl: "https://fallback.example/one",
  });
  assert.strictEqual(liveOneTabUrl, `${aitherone.AITHERONE_LOCAL_URL}?tab=docs`);
  ok(`live ensureAitherOneUrl({ tab: "docs" }) -> ${liveOneTabUrl}`);

  const liveStrataUrl = await strata.ensureStrataUrl({ waitMs: 5000 });
  assert.strictEqual(liveStrataUrl, strata.STRATA_LOCAL_URL, `Expected local Strata URL, got ${liveStrataUrl}`);
  assert.strictEqual(await strata.probeHealth(1000), true, "Strata health probe must succeed");
  const strataHealth = await httpGetJson(strata.STRATA_HEALTH_URL);
  assert.strictEqual(strataHealth.statusCode, 200);
  assert.strictEqual(strataHealth.json.ok, true);
  assert.strictEqual(strataHealth.json.service, "awnix-strata-server");
  ok(`live ensureStrataUrl() -> ${liveStrataUrl} (/health ok=true, service=awnix-strata-server)`);

  // Mission Control (:9446) unit route normalization & live HTTP route checks
  assert.strictEqual(await missionControl.probeHealth(1000), true, "Mission Control health probe must succeed");
  const mcHealth = await httpGetJson(`${missionControl.MC_LOCAL_BASE}/health`);
  assert.strictEqual(mcHealth.statusCode, 200);
  assert.strictEqual(mcHealth.json.ok, true);
  assert.strictEqual(mcHealth.json.service, "awnix-mission-control");
  ok(`live Mission Control /health -> ok=true, service=${mcHealth.json.service}`);

  for (const [routeArg, expectedSuffix, expectedNeedle] of [
    ["/brain", "/brain", "flame"],
    ["/brain#flame", "/brain#flame", "flame"],
    ["/dreams", "/dreams", "<html"],
    ["dreams", "/dreams", "<html"],
    ["/decisions", "/decisions", "<html"],
    ["/tasks", "/tasks", "<html"],
  ]) {
    const resolved = await missionControl.ensureMissionControlUrl({
      waitMs: 5000,
      route: routeArg,
      fallbackUrl: "https://fallback.example/brain",
    });
    assert.strictEqual(resolved, `${missionControl.MC_LOCAL_BASE}${expectedSuffix}`);
    const fetchUrl = resolved.split("#")[0];
    const page = await httpGetText(fetchUrl);
    assert.strictEqual(page.statusCode, 200, `${fetchUrl} must return HTTP 200`);
    assert.ok(
      page.body.toLowerCase().includes(expectedNeedle.toLowerCase()),
      `${fetchUrl} body must contain ${expectedNeedle}`,
    );
    ok(`live ensureMissionControlUrl({ route: ${JSON.stringify(routeArg)} }) -> ${resolved} (HTTP 200)`);
  }

  // AitherNexus (:8225) live smoke check + /health JSON verification
  const liveNexusUrl = await nexus.ensureNexusUrl({ waitMs: 5000 });
  assert.strictEqual(liveNexusUrl, nexus.NEXUS_LOCAL_URL, `Expected local AitherNexus URL, got ${liveNexusUrl}`);
  assert.strictEqual(await nexus.probeHealth(1000), true, "AitherNexus health probe must succeed");
  const nexusHealth = await httpGetJson(nexus.NEXUS_HEALTH_URL);
  assert.strictEqual(nexusHealth.statusCode, 200);
  assert.strictEqual(nexusHealth.json.ok, true);
  assert.strictEqual(nexusHealth.json.service, "AitherNexus-Local");
  ok(`live ensureNexusUrl() -> ${liveNexusUrl} (/health ok=true, service=${nexusHealth.json.service})`);

  console.log(`\nALL ${passed} TESTS PASSED`);
}

run().catch((err) => {
  console.error("TEST FAILED:", err && err.stack ? err.stack : err);
  process.exit(1);
});
