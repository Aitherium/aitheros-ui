"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const helper = require("./fetch-native-helper.cjs");

test("UI-05: REPO points to canonical Aitherium/aitheros-ui and never stale personal fork", () => {
  assert.equal(helper.REPO, "Aitherium/aitheros-ui");
  assert.equal(helper.TAG_PREFIX, "desk-v");
});

test("UI-05: selectDeskRelease filters drafts and non-desk tags and prefers desk-v* with Windows installer", () => {
  const releases = [
    { tag_name: "desk-v0.2.0", draft: true, published_at: "2026-12-20T00:00:00Z", assets: [{ name: "AitherOS-0.2.0-windows-x64-setup.exe" }] },
    { tag_name: "shell-v1.0.0", draft: false, published_at: "2026-12-19T00:00:00Z", assets: [{ name: "shell.tar.gz" }] },
    { tag_name: "desk-v0.1.51", draft: false, published_at: "2026-12-18T00:00:00Z", assets: [{ name: "SHA256SUMS.txt" }] },
    {
      tag_name: "desk-v0.1.50",
      draft: false,
      published_at: "2026-12-17T00:00:00Z",
      assets: [
        { name: "AitherOS-0.1.50-linux-x86_64.AppImage", browser_download_url: "https://example.invalid/linux" },
        { name: "AitherOS-0.1.50-windows-x64-setup.exe", browser_download_url: "https://example.invalid/win.exe" },
      ],
    },
  ];
  const picked = helper.selectDeskRelease(releases);
  assert.equal(picked.tag, "desk-v0.1.50");
  const asset = helper.findInstallerAsset(picked);
  assert.equal(asset.name, "AitherOS-0.1.50-windows-x64-setup.exe");
  assert.equal(asset.url, "https://example.invalid/win.exe");

  // Explicit tag matches exact tag even if it lacks the installer asset
  const explicit = helper.selectDeskRelease(releases, "desk-v0.1.51");
  assert.equal(explicit.tag, "desk-v0.1.51");
  assert.equal(helper.findInstallerAsset(explicit), null);
});

test("UI-05: fetchReleaseMeta falls back to unauthenticated GitHub REST API when gh is missing/unauthenticated", async () => {
  const seen = [];
  const fetchImpl = async (url, init) => {
    seen.push({ url, headers: init.headers });
    return {
      ok: true,
      status: 200,
      json: async () => [
        { tag_name: "v1.0.0-not-desk", draft: false, published_at: "2026-12-22T00:00:00Z", assets: [] },
        {
          tag_name: "desk-v0.1.55",
          draft: false,
          published_at: "2026-12-21T00:00:00Z",
          assets: [{ name: "AitherOS-0.1.55-windows-x64-setup.exe", browser_download_url: "https://github.com/Aitherium/aitheros-ui/releases/download/desk-v0.1.55/AitherOS-0.1.55-windows-x64-setup.exe" }],
        },
      ],
    };
  };
  const failingGh = () => { throw new Error("gh: not logged in"); };
  const res = await helper.fetchReleaseMeta({ fetchImpl, runGh: failingGh, env: {} });
  assert.equal(res.via, "rest");
  assert.equal(res.release.tag, "desk-v0.1.55");
  assert.equal(seen.length, 1);
  assert.equal(seen[0].url, "https://api.github.com/repos/Aitherium/aitheros-ui/releases?per_page=30");
  assert.equal(seen[0].headers.Authorization, undefined, "must work without GITHUB_TOKEN for public repo");
});

test("UI-05: isSourceNewer refuses stale release binaries and downloadFile enforces HTTPS", async () => {
  assert.equal(helper.isSourceNewer("2026-12-25T12:00:00Z", "2026-12-20T00:00:00Z"), true);
  assert.equal(helper.isSourceNewer("2026-12-19T00:00:00Z", "2026-12-20T00:00:00Z"), false);
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "fnh-test-"));
  const dest = path.join(tmp, "setup.exe");
  try {
    await assert.rejects(helper.downloadFile("http://insecure.example/win.exe", dest), /non-HTTPS/);
    await helper.downloadFile("https://github.com/Aitherium/aitheros-ui/releases/download/desk-v0.1.55/win.exe", dest, {
      fetchImpl: async () => ({ ok: true, status: 200, arrayBuffer: async () => Buffer.from("MZ-fake-exe") }),
      env: {},
    });
    assert.equal(fs.readFileSync(dest, "utf8"), "MZ-fake-exe");
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("UI-05: main refuses when helper source is newer than selected release", async () => {
  const code = await helper.main({
    argv: [],
    platform: "win32",
    findSevenZip: () => "7z",
    runGh: () => { throw new Error("no gh"); },
    runGit: () => "2026-12-25T00:00:00Z",
    fetchImpl: async () => ({
      ok: true,
      status: 200,
      json: async () => [{
        tag_name: "desk-v0.1.50",
        draft: false,
        published_at: "2026-12-01T00:00:00Z",
        assets: [{ name: "AitherOS-0.1.50-windows-x64-setup.exe", browser_download_url: "https://example.invalid/w.exe" }],
      }],
    }),
    env: {},
  });
  assert.equal(code, 1);
});

test("UI-05: fetchReleaseMeta via gh skips desk-v* releases lacking windows-x64-setup.exe and picks first matching release", async () => {
  const viewedTags = [];
  const fakeGh = (_cmd, args) => {
    if (args[0] === "release" && args[1] === "list") {
      return JSON.stringify([
        { tagName: "desk-v0.2.0", isDraft: true, publishedAt: "2026-12-24T00:00:00Z" },
        { tagName: "shell-v1.2.0", isDraft: false, publishedAt: "2026-12-23T00:00:00Z" },
        { tagName: "desk-v0.1.56", isDraft: false, publishedAt: "2026-12-22T00:00:00Z" },
        { tagName: "desk-v0.1.55", isDraft: false, publishedAt: "2026-12-21T00:00:00Z" },
      ]);
    }
    if (args[0] === "release" && args[1] === "view") {
      const tag = args[2];
      viewedTags.push(tag);
      if (tag === "desk-v0.1.56") {
        return JSON.stringify({
          tagName: "desk-v0.1.56",
          isDraft: false,
          publishedAt: "2026-12-22T00:00:00Z",
          assets: [{ name: "AitherOS-0.1.56-linux-x86_64.AppImage", url: "https://example.invalid/linux" }],
        });
      }
      if (tag === "desk-v0.1.55") {
        return JSON.stringify({
          tagName: "desk-v0.1.55",
          isDraft: false,
          publishedAt: "2026-12-21T00:00:00Z",
          assets: [{ name: "AitherOS-0.1.55-windows-x64-setup.exe", url: "https://example.invalid/win.exe" }],
        });
      }
    }
    throw new Error(`unexpected gh args: ${args.join(" ")}`);
  };
  const res = await helper.fetchReleaseMeta({
    runGh: fakeGh,
    fetchImpl: async () => { throw new Error("should not hit REST when gh finds installer"); },
    env: {},
  });
  assert.equal(res.via, "gh");
  assert.equal(res.release.tag, "desk-v0.1.55");
  assert.deepEqual(viewedTags, ["desk-v0.1.56", "desk-v0.1.55"]);
});

test("UI-05: fetchReleaseMeta falls back to REST when no gh-viewed desk-v* release has a Windows installer", async () => {
  const fakeGh = (_cmd, args) => {
    if (args[1] === "list") {
      return JSON.stringify([{ tagName: "desk-v0.1.56", isDraft: false, publishedAt: "2026-12-22T00:00:00Z" }]);
    }
    return JSON.stringify({
      tagName: "desk-v0.1.56",
      isDraft: false,
      publishedAt: "2026-12-22T00:00:00Z",
      assets: [{ name: "SHA256SUMS.txt", url: "https://example.invalid/sums" }],
    });
  };
  const res = await helper.fetchReleaseMeta({
    runGh: fakeGh,
    fetchImpl: async () => ({
      ok: true,
      status: 200,
      json: async () => [{
        tag_name: "desk-v0.1.54",
        draft: false,
        published_at: "2026-12-20T00:00:00Z",
        assets: [{ name: "AitherOS-0.1.54-windows-x64-setup.exe", browser_download_url: "https://example.invalid/win.exe" }],
      }],
    }),
    env: {},
  });
  assert.equal(res.via, "rest");
  assert.equal(res.release.tag, "desk-v0.1.54");
});

test("T5-B01: rejects traversal asset names, untrusted hosts, cross-host token leak, and HTTP downgrade redirects", async () => {
  assert.equal(helper.isSafeAssetName("../../escaped-windows-x64-setup.exe"), false);
  assert.equal(helper.isSafeAssetName("subdir/AitherOS-windows-x64-setup.exe"), false);
  assert.equal(helper.isSafeAssetName("subdir\\AitherOS-windows-x64-setup.exe"), false);
  assert.equal(helper.isSafeAssetName("AitherOS-0.1.55-windows-x64-setup.exe"), true);
  assert.equal(
    helper.findInstallerAsset({
      assets: [{ name: "../../escaped-windows-x64-setup.exe", url: "https://github.com/x" }],
    }),
    null,
  );

  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "fnh-sec-"));
  const dest = path.join(tmp, "setup.exe");
  try {
    // Untrusted host refused
    await assert.rejects(
      helper.downloadFile("https://evil.example/payload.exe", dest, {
        fetchImpl: async () => { throw new Error("must not call fetch"); },
        env: { GITHUB_TOKEN: "ghp_SUPERSECRETTOKEN1234567890" },
      }),
      /untrusted download host/,
    );

    // Cross-host redirect strips Authorization header on objects.githubusercontent.com
    const seen = [];
    await helper.downloadFile(
      "https://github.com/Aitherium/aitheros-ui/releases/download/desk-v0.1.55/AitherOS-0.1.55-windows-x64-setup.exe",
      dest,
      {
        env: { GITHUB_TOKEN: "ghp_SUPERSECRETTOKEN1234567890" },
        fetchImpl: async (u, init) => {
          seen.push({ url: u, headers: init.headers, redirect: init.redirect });
          if (seen.length === 1) {
            return {
              ok: false,
              status: 302,
              headers: new Headers({ location: "https://objects.githubusercontent.com/github-production-release-asset/blob.exe" }),
            };
          }
          return {
            ok: true,
            status: 200,
            url: u,
            arrayBuffer: async () => Buffer.from("MZ-OK"),
          };
        },
      },
    );
    assert.equal(seen.length, 2);
    assert.equal(seen[0].redirect, "manual");
    assert.equal(seen[0].headers.Authorization, "Bearer ghp_SUPERSECRETTOKEN1234567890");
    assert.equal(seen[1].headers.Authorization, undefined, "GITHUB_TOKEN must never be forwarded to objects.githubusercontent.com");
    assert.equal(fs.readFileSync(dest, "utf8"), "MZ-OK");

    // HTTPS -> HTTP downgrade redirect refused
    await assert.rejects(
      helper.downloadFile(
        "https://github.com/Aitherium/aitheros-ui/releases/download/desk-v0.1.55/AitherOS-0.1.55-windows-x64-setup.exe",
        dest,
        {
          env: {},
          fetchImpl: async () => ({
            ok: false,
            status: 302,
            headers: new Headers({ location: "http://objects.githubusercontent.com/downgraded.exe" }),
          }),
        },
      ),
      /non-HTTPS/,
    );

    // Leading-hyphen asset name and malformed *.githubusercontent.com hosts refused
    assert.equal(helper.isSafeAssetName("-oEvil-windows-x64-setup.exe"), false);
    assert.equal(helper.isSafeAssetName(".hidden-windows-x64-setup.exe"), false);
    assert.equal(helper.isAllowedDownloadHost(".githubusercontent.com"), false);
    assert.equal(helper.isAllowedDownloadHost("a..githubusercontent.com"), false);
    assert.equal(helper.isAllowedDownloadHost("-a.githubusercontent.com"), false);
    assert.equal(helper.isAllowedDownloadHost("objects.githubusercontent.com"), true);

    // Embedded userinfo and non-standard HTTPS port refused before fetchImpl (no token leak)
    await assert.rejects(
      helper.downloadFile("https://user:pass@github.com/Aitherium/aitheros-ui/releases/download/v1/a.exe", dest, {
        env: { GITHUB_TOKEN: "ghp_SUPERSECRETTOKEN1234567890" },
        fetchImpl: async () => { throw new Error("must not call fetch on userinfo URL"); },
      }),
      /embedded credentials/,
    );
    await assert.rejects(
      helper.downloadFile("https://github.com:8443/Aitherium/aitheros-ui/releases/download/v1/a.exe", dest, {
        env: { GITHUB_TOKEN: "ghp_SUPERSECRETTOKEN1234567890" },
        fetchImpl: async () => { throw new Error("must not call fetch on non-443 port"); },
      }),
      /non-standard HTTPS port/,
    );
    await assert.rejects(
      helper.downloadFile("https://.githubusercontent.com/a.exe", dest, {
        env: {},
        fetchImpl: async () => { throw new Error("must not call fetch on malformed host"); },
      }),
      /untrusted download host/,
    );
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});
