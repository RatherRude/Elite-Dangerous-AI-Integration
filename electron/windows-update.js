import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { createWriteStream } from 'node:fs';
import { access, mkdtemp, readFile, rename, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { Readable, Transform } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import { setTimeout as delay } from 'node:timers/promises';

const releasePage = 'https://github.com/RatherRude/Elite-Dangerous-AI-Integration/releases';
const latestRelease = 'https://api.github.com/repos/RatherRude/Elite-Dangerous-AI-Integration/releases/latest';
const maxInstallerSize = 1024 ** 3;

export async function downloadWindowsUpdate(tag, tempPath, fetch) {
  if (typeof tag !== 'string' || !/^v?\d+\.\d+[.,]\d+$/.test(tag)) {
    throw new Error('Invalid release version.');
  }
  const signal = AbortSignal.timeout(10 * 60 * 1000);
  const metadata = await fetch(latestRelease, { signal });
  if (!metadata.ok) throw new Error('Could not check the official release.');
  const release = await metadata.json();
  if (release.tag_name !== tag || release.draft || release.prerelease) {
    throw new Error('The requested version is no longer the latest stable release.');
  }
  const name = `COVAS_NEXT_${tag}.msi`;
  const assetUrl = `${releasePage}/download/${encodeURIComponent(tag)}/${encodeURIComponent(name)}`;
  const asset = release.assets?.find(candidate => candidate.name === name);
  if (!asset || ![assetUrl, `${releasePage}/download/${tag}/${name}`].includes(asset.browser_download_url) ||
      !/^sha256:[a-f0-9]{64}$/.test(asset.digest) ||
      !Number.isSafeInteger(asset.size) || asset.size <= 0 || asset.size > maxInstallerSize) {
    throw new Error('The official release has no verifiable Windows installer.');
  }

  const directory = await mkdtemp(path.join(tempPath, 'covas-update-'));
  const installer = path.join(directory, name);
  try {
    const response = await fetch(assetUrl, { signal });
    if (!response.ok || !response.body) throw new Error('The installer download failed.');
    const hash = createHash('sha256');
    let bytes = 0;
    await pipeline(Readable.fromWeb(response.body), new Transform({
      transform(chunk, _encoding, callback) {
        bytes += chunk.length;
        if (bytes > asset.size) return callback(new Error('The installer exceeded its published size.'));
        hash.update(chunk);
        callback(null, chunk);
      },
    }), createWriteStream(`${installer}.part`, { flags: 'wx' }), { signal });
    const digest = hash.digest('hex');
    if (bytes !== asset.size || `sha256:${digest}` !== asset.digest) {
      throw new Error('The installer does not match the published size and checksum.');
    }
    await rename(`${installer}.part`, installer);
    // Keep Windows' Internet-zone checks for the downloaded MSI.
    await writeFile(`${installer}:Zone.Identifier`, `[ZoneTransfer]\r\nZoneId=3\r\nHostUrl=${assetUrl}\r\n`);
    await access(installer);
    return { directory, installer, digest };
  } catch (error) {
    await rm(directory, { recursive: true, force: true }).catch(() => {});
    throw error;
  }
}

export async function queueWindowsInstaller(download, { appExe, backendExe, parentPid, pids }) {
  const script = await readFile(new URL('./windows-update-launcher.ps1', import.meta.url), 'utf8');
  const ready = path.join(download.directory, 'launcher-ready');
  const status = path.join(download.directory, 'launcher-status');
  const system32 = path.join(process.env.SystemRoot, 'System32');
  const command = `
    $ErrorActionPreference = 'Stop'
    try {
      [IO.File]::WriteAllText($env:COVAS_UPDATE_STATUS, 'PowerShell started')
      & ([ScriptBlock]::Create($env:COVAS_UPDATE_SCRIPT))
    } catch {
      [IO.File]::AppendAllText($env:COVAS_UPDATE_STATUS, [Environment]::NewLine + $_.ToString())
      exit 1
    }
  `;
  const env = Object.fromEntries(Object.entries(process.env)
    .filter(([name]) => name.toLowerCase() !== 'psmodulepath'));
  const encoded = Buffer.from(command, 'utf16le').toString('base64');
  // Windows PowerShell exits without running commands when it has no console.
  // START gives it cmd's hidden console and lets it outlive the app.
  const launcher = spawn(path.join(system32, 'cmd.exe'), [
    '/d', '/s', '/c', `start "" /b "%COVAS_UPDATE_POWERSHELL%" -NoProfile -NonInteractive -EncodedCommand ${encoded}`,
  ], {
    windowsVerbatimArguments: true,
    windowsHide: true,
    stdio: ['ignore', 'ignore', 'pipe'],
    env: {
      ...env,
      COVAS_UPDATE_POWERSHELL: path.join(system32, 'WindowsPowerShell', 'v1.0', 'powershell.exe'),
      COVAS_UPDATE_SCRIPT: script,
      COVAS_UPDATE_INSTALLER: download.installer,
      COVAS_UPDATE_DIGEST: download.digest,
      COVAS_UPDATE_READY: ready,
      COVAS_UPDATE_STATUS: status,
      COVAS_UPDATE_PARENT: String(parentPid),
      COVAS_UPDATE_PIDS: pids.join(','),
      COVAS_UPDATE_APP: appExe,
      COVAS_UPDATE_BACKEND: backendExe,
    },
  });
  let spawnError;
  let diagnostics = '';
  launcher.once('error', error => { spawnError = error; });
  launcher.stderr.setEncoding('utf8');
  launcher.stderr.on('data', chunk => { diagnostics = (diagnostics + chunk).slice(-4096); });
  try {
    const deadline = Date.now() + 15_000;
    while (Date.now() < deadline) {
      if (spawnError) throw spawnError;
      if ((launcher.exitCode !== null && launcher.exitCode !== 0) || launcher.signalCode !== null) {
        const phase = await readFile(status, 'utf8').catch(() => 'No startup status was written');
        throw new Error(`The Windows installer launcher exited (${launcher.exitCode ?? launcher.signalCode}). ${phase}. ${diagnostics.trim()}`);
      }
      if (await access(ready).then(() => true, () => false)) {
        launcher.unref();
        launcher.stderr.destroy();
        return;
      }
      await delay(100);
    }
    const phase = await readFile(status, 'utf8').catch(() => 'No startup status was written');
    throw new Error(`The Windows installer launcher did not become ready. ${phase}. ${diagnostics.trim()}`);
  } catch (error) {
    launcher.kill();
    throw error;
  }
}
