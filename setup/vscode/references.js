'use strict';

const { execFile } = require('node:child_process');
const { createHash } = require('node:crypto');
const fs = require('node:fs/promises');
const path = require('node:path');
const { promisify } = require('node:util');

const run = promisify(execFile);
const sha = /^[0-9a-f]{40}$/;
const maxBytes = 5 * 1024 * 1024;

function githubRepo(url) {
  const match = /^(?:https:\/\/github\.com\/|git@github\.com:|ssh:\/\/git@github\.com\/)([\w-]+\/[\w.-]+?)(?:\.git)?\/?$/i.exec(url);
  return match && !/\/\.{1,2}$/.test(match[1]) ? match[1] : undefined;
}

async function modulesAt(root) {
  async function git(...args) {
    const { stdout } = await run('git', args, { cwd: root, maxBuffer: 16 * 1024 * 1024, timeout: 10000 });
    return stdout;
  }
  // Read both the URLs and the gitlinks from one snapshot, even during a branch switch.
  const head = (await git('rev-parse', '--verify', 'HEAD')).trim();
  const [tree, config] = await Promise.all([
    git('ls-tree', '-rz', head),
    git('config', '-z', '--blob', head + ':.gitmodules', '--get-regexp', '^submodule\\..*\\.(path|url)$')
  ]);
  const byName = new Map();
  for (const field of config.split('\0')) {
    const match = /^submodule\.(.+)\.(path|url)\n(.+)$/.exec(field);
    if (!match) continue;
    const [, name, key, value] = match;
    if (!byName.has(name)) byName.set(name, {});
    byName.get(name)[key] = value;
  }
  const urls = new Map([...byName.values()].map(m => [m.path, m.url]));
  const links = tree.split('\0').filter(row => row.startsWith('160000 commit '));
  const modules = await Promise.all(links.map(async row => {
    const [meta, folder] = row.split('\t');
    const pin = meta.split(' ')[2];
    try {
      await fs.lstat(path.join(root, folder, '.git'));
      return undefined;
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
    }
    return { root, path: folder, pin, repo: githubRepo(urls.get(folder)) };
  }));
  return modules.filter(Boolean);
}

async function github(repo, kind, id) {
  const url = 'https://api.github.com/repos/' + repo + '/git/' + kind + '/' + id;
  let response;
  try {
    response = await fetch(url, {
      headers: { 'User-Agent': 'chipyard-tools', Accept: kind === 'blobs' ?
        'application/vnd.github.raw+json' : 'application/vnd.github+json' },
      redirect: 'error', signal: AbortSignal.timeout(15000)
    });
  } catch (error) {
    throw new Error('Cannot reach api.github.com for ' + repo + ': ' + (error.cause?.message || error.message));
  }
  if (!response.ok) {
    const detail = response.status === 404 ? 'private or missing repository or revision' :
      [403, 429].includes(response.status) ? 'access denied or API rate limit reached' : response.statusText;
    throw new Error(repo + ' (GitHub ' + response.status + '): ' + detail);
  }
  const chunks = [];
  let bytes = 0;
  for await (const chunk of response.body) {
    bytes += chunk.length;
    if (bytes > maxBytes) throw new Error('GitHub response exceeds 5 MiB.');
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

function safeName(name) {
  return name && !['.', '..', '.git'].includes(name.toLowerCase()) && !/[\\/\0]/.test(name);
}

function prefix(mod) {
  return '/' + mod.repo + '/' + mod.pin;
}

// Only pins discovered locally are addressable. Never use an arbitrary URI as a URL.
class References {
  constructor(getModules, request = github) {
    this.getModules = getModules;
    this.request = request;
    this.trees = new Map();
  }

  async tree(repo, id) {
    const key = repo + '/' + id;
    if (!this.trees.has(key)) {
      const load = async () => {
        const data = JSON.parse((await this.request(repo, 'trees', id)).toString());
        if (data.truncated || !Array.isArray(data.tree)) throw new Error('Incomplete GitHub directory listing.');
        return data.tree.filter(e => safeName(e.path) && sha.test(e.sha) &&
          ['tree', 'blob', 'commit'].includes(e.type));
      };
      if (this.trees.size >= 64) this.trees.delete(this.trees.keys().next().value);
      this.trees.set(key, load().catch(error => { this.trees.delete(key); throw error; }));
    }
    return this.trees.get(key);
  }

  async lookup(filename) {
    const mod = (await this.getModules()).find(m => m.repo &&
      (filename === prefix(m) || filename.startsWith(prefix(m) + '/')));
    if (!mod) return undefined;
    let entry = { type: 'tree', sha: mod.pin };
    for (const name of filename.slice(prefix(mod).length).split('/').slice(1)) {
      if (!safeName(name) || entry.type !== 'tree') return undefined;
      entry = (await this.tree(mod.repo, entry.sha)).find(e => e.path === name);
      if (!entry) return undefined;
    }
    return { repo: mod.repo, entry };
  }

  async read({ repo, entry }) {
    // A nested gitlink contains a commit ID. A symlink's blob contains its target as text.
    if (entry.type === 'commit') return Buffer.from('Subproject commit ' + entry.sha + '\n');
    if (entry.type !== 'blob') throw new Error('Expected a file.');
    if (entry.size > maxBytes) throw new Error('File exceeds 5 MiB.');
    const body = await this.request(repo, 'blobs', entry.sha);
    const digest = createHash('sha1').update('blob ' + body.length + '\0').update(body).digest('hex');
    if (digest !== entry.sha) throw new Error('File does not match the pinned Git blob.');
    return body;
  }
}

module.exports = { modulesAt, githubRepo, prefix, References };
