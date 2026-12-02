import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { access, mkdir, mkdtemp, readdir, readFile, rm, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { setTimeout as delay } from 'node:timers/promises';
import { downloadWindowsUpdate } from '../../electron/windows-update.js';

const tag = 'v4.4.2';
const installerBytes = Buffer.from('test MSI contents');
const assetUrl = 'https://github.com/RatherRude/Elite-Dangerous-AI-Integration/releases/download/v4.4.2/COVAS_NEXT_v4.4.2.msi';
const digest = createHash('sha256').update(installerBytes).digest('hex');
const asset = { name: 'COVAS_NEXT_v4.4.2.msi', browser_download_url: assetUrl, digest: `sha256:${digest}`, size: installerBytes.length };

function fetchRelease(options = {}) {
  const requests = [];
  return {
    requests,
    fetch: async url => {
      requests.push(url);
      if (url.endsWith('/releases/latest')) {
        return Response.json({ tag_name: tag, assets: [{ ...asset, ...options.asset }], ...options.release });
      }
      assert.equal(url, assetUrl);
      return new Response(options.bytes ?? installerBytes);
    },
  };
}

async function tempFor(t) {
  const directory = await mkdtemp(path.join(os.tmpdir(), 'covas-update-test-'));
  t.after(() => rm(directory, { recursive: true, force: true }));
  return directory;
}

test('downloads the official installer, checks its digest, and marks its Internet origin', async t => {
  const temp = await tempFor(t);
  const { fetch, requests } = fetchRelease();
  const update = await downloadWindowsUpdate(tag, temp, fetch);
  assert.equal(requests.length, 2);
  assert.equal(update.digest, digest);
  assert.deepEqual(await readFile(update.installer), installerBytes);
  assert.match(await readFile(`${update.installer}:Zone.Identifier`, 'utf8'), /ZoneId=3/);
});

test('rejects a stale tag, prerelease, untrusted URL, or missing digest before downloading', async t => {
  const temp = await tempFor(t);
  for (const options of [
    { release: { tag_name: 'v4.4.3' } },
    { release: { prerelease: true } },
    { asset: { browser_download_url: 'https://example.com/update.msi' } },
    { asset: { digest: undefined } },
  ]) {
    const { fetch, requests } = fetchRelease(options);
    await assert.rejects(downloadWindowsUpdate(tag, temp, fetch));
    assert.equal(requests.length, 1);
    assert.deepEqual(await readdir(temp), []);
  }
});

test('deletes truncated or corrupted downloads and never returns an installer path', async t => {
  const temp = await tempFor(t);
  for (const bytes of [installerBytes.subarray(0, -1), Buffer.alloc(installerBytes.length)]) {
    const { fetch } = fetchRelease({ bytes });
    await assert.rejects(downloadWindowsUpdate(tag, temp, fetch), /checksum/);
    assert.deepEqual(await readdir(temp), []);
  }
});

test('Windows launcher waits for both old app and backend before opening the installer', {
  skip: process.platform !== 'win32',
  timeout: 40_000,
}, async t => {
  const temp = await tempFor(t);
  const directory = path.join(temp, 'staging');
  await mkdir(directory);
  const marker = path.join(temp, 'started');
  const installer = path.join(directory, 'test-installer.cmd');
  const command = `@echo off\r\necho started>"${marker}"\r\n`;
  await writeFile(installer, command);

  const oldBackend = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { windowsHide: true });
  const moduleUrl = new URL('../../electron/windows-update.js', import.meta.url).href;
  const oldAppScript = `
    import { queueWindowsInstaller } from ${JSON.stringify(moduleUrl)};
    process.stdin.resume();
    await queueWindowsInstaller(${JSON.stringify({
      directory, installer, digest: createHash('sha256').update(command).digest('hex'),
    })}, {
      appExe: ${JSON.stringify(path.join(temp, 'covas-old-test.exe'))},
      backendExe: ${JSON.stringify(path.join(temp, 'covas-backend-test.exe'))},
      parentPid: process.pid,
      pids: [process.pid, ${oldBackend.pid}],
    });
    process.send('ready');
    process.stdin.once('end', () => process.disconnect());
  `;
  const oldApp = spawn(process.execPath, ['--input-type=module', '-e', oldAppScript], {
    stdio: ['pipe', 'ignore', 'inherit', 'ipc'],
    windowsHide: true,
  });
  t.after(() => {
    oldApp.kill();
    oldBackend.kill();
  });
  await Promise.race([
    once(oldApp, 'message'),
    once(oldApp, 'exit').then(([code]) => { throw new Error(`The app exited before the launcher was ready (${code}).`); }),
  ]);

  await assert.rejects(access(marker), { code: 'ENOENT' });
  const appExit = once(oldApp, 'exit');
  oldApp.stdin.end();
  assert.deepEqual(await appExit, [0, null]);
  await delay(750);
  await assert.rejects(access(marker), { code: 'ENOENT' });
  oldBackend.kill();

  const deadline = Date.now() + 10_000;
  while (Date.now() < deadline) {
    if (!await access(directory).then(() => true, () => false)) break;
    await delay(100);
  }
  assert.match(await readFile(marker, 'utf8'), /started/);
});
