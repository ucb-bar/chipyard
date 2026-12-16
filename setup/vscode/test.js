'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const run = require('node:util').promisify(require('node:child_process').execFile);
const { locations, source } = require('./trace');
const { modulesAt, githubRepo, prefix, References } = require('./references');

const pin = 'a'.repeat(40);
const tree = 'b'.repeat(40);
const mod = { path: 'generators/a', repo: 'owner/repo', pin };
const file = 'generators/chipyard/src/main/scala/iocell/IOCell.scala';

async function temporary(t) {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'chipyard-tools-'));
  t.after(() => fs.rm(root, { recursive: true, force: true }));
  return root;
}

test('ChipTop.sv location and grouped CIRCT source spans', () => {
  const line = '  wire pad; // @[' + file + ':177:24, :180:{2,8,12}, Foo.scala:7:3] @[Bar.scala:3:5]';
  const results = locations(line);
  assert.deepEqual(results.map(l => [l.file, l.line, l.column]), [
    [file, 177, 24], [file, 180, 2], [file, 180, 8], [file, 180, 12],
    ['Foo.scala', 7, 3], ['Bar.scala', 3, 5]
  ]);
  assert.deepEqual(results.map(l => line.slice(l.start, l.end)),
    [file + ':177:24', ':180:{2', '8', '12', 'Foo.scala:7:3', 'Bar.scala:3:5']);
  for (const input of ['// @[Bogus:2:3]', '// @[:2:7]', '// @[A.scala:0:2]', 'wire x;']) {
    assert.deepEqual(locations(input), []);
  }
});

test('resolve local Chisel first, fall back only for missing submodules, reject traversal', async t => {
  const root = await temporary(t);
  const filename = path.join(root, file);
  await fs.mkdir(path.dirname(filename), { recursive: true });
  await fs.writeFile(filename, 'class IOCell');
  const get = async () => [{ ...mod, root }];
  assert.deepEqual(await source(root, file, assert.fail), { filename });
  const virtual = await source(root, 'generators/a/Foo.scala', get);
  assert.equal(virtual.relative, 'Foo.scala');
  assert.equal(virtual.mod.pin, pin);
  await assert.rejects(source(root, '../outside.scala', get), /outside/);
  await assert.rejects(source(root, 'generators/ab/Foo.scala', get), /Cannot find/);
  if (process.platform !== 'win32') {
    await fs.symlink(os.tmpdir(), path.join(root, 'outside.scala'));
    await assert.rejects(source(root, 'outside.scala', get), /outside/);
  }
});

test('read the pin and URL from HEAD and skip initialized modules', async t => {
  const root = await temporary(t);
  const git = (...args) => run('git', args, { cwd: root });
  await git('init', '-q');
  await fs.writeFile(path.join(root, '.gitmodules'),
    '[submodule "different-name"]\n path = generators/a\n url = https://github.com/owner/repo.git\n');
  await git('add', '.gitmodules');
  await git('update-index', '--add', '--cacheinfo', '160000,' + pin + ',' + mod.path);
  await git('-c', 'user.name=Test', '-c', 'user.email=t@example.com', 'commit', '-qm', 'fixture');
  await fs.writeFile(path.join(root, '.gitmodules'), '');
  await git('update-index', '--cacheinfo', '160000,' + tree + ',' + mod.path);
  assert.deepEqual(await modulesAt(root), [{ ...mod, root }]);
  await fs.mkdir(path.join(root, mod.path), { recursive: true });
  await fs.writeFile(path.join(root, mod.path, '.git'), 'gitdir: placeholder');
  assert.deepEqual(await modulesAt(root), []);
  assert.equal(githubRepo('git@github.com:owner/repo.git'), mod.repo);
  for (const url of ['https://github.com.evil/a/b', 'https://github.com/a/..', 'file:///tmp/a']) {
    assert.equal(githubRepo(url), undefined);
  }
});

test('GitHub reads are lazy, pinned, cached per tree and checked against Git', async t => {
  const body = Buffer.from('class Foo\n');
  const blob = 'c389887ee5aa1b479ca31ee53cd0f49e7a41a197';  // git hash-object --stdin
  const calls = [];
  const original = global.fetch;
  t.after(() => { global.fetch = original; });
  global.fetch = async (url, options) => {
    const base = 'https://api.github.com/repos/owner/repo/git/';
    assert.ok(url.startsWith(base));
    const key = url.slice(base.length);
    calls.push(key);
    if (key === 'trees/' + pin) return Response.json({ tree: [{ path: 'src', type: 'tree', sha: tree }] });
    if (key === 'trees/' + tree) return Response.json({ tree: [
      { path: 'Foo.scala', type: 'blob', sha: blob, size: body.length },
      { path: '.git', type: 'blob', sha: blob }
    ] });
    assert.equal(key, 'blobs/' + blob);
    assert.equal(options.headers.Accept, 'application/vnd.github.raw+json');
    return new Response(body);
  };
  const refs = new References(async () => [mod]);
  const uri = prefix(mod);
  assert.equal((await refs.lookup(uri)).entry.sha, pin);
  assert.equal(await refs.lookup('/bad/repo/' + pin), undefined);
  assert.equal(await refs.lookup(uri + '/../secret'), undefined);
  assert.deepEqual(calls, []);
  const filename = uri + '/src/Foo.scala';
  const [found] = await Promise.all([refs.lookup(filename), refs.lookup(filename)]);
  assert.equal(await refs.lookup(uri + '/src/.git'), undefined);
  assert.deepEqual(calls, ['trees/' + pin, 'trees/' + tree]);
  assert.deepEqual(await refs.read(found), body);
  assert.equal(calls.length, 3);
  global.fetch = async () => new Response('unexpected');
  await assert.rejects(refs.read(found), /does not match/);
  await assert.rejects(refs.read({ entry: { type: 'blob', size: 6000000 } }), /exceeds/);
});

test('an incomplete or failed directory listing is not cached', async () => {
  let count = 0;
  const refs = new References(async () => [mod], async () => {
    if (++count === 1) throw new Error('offline');
    return Buffer.from(JSON.stringify({ tree: [], truncated: count === 2 }));
  });
  await assert.rejects(refs.tree(mod.repo, pin), /offline/);
  await assert.rejects(refs.tree(mod.repo, pin), /Incomplete/);
  assert.deepEqual(await refs.tree(mod.repo, pin), []);
});
