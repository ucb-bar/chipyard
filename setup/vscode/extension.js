'use strict';

const vscode = require('vscode');
const fs = require('node:fs/promises');
const path = require('node:path');
const { locations, source } = require('./trace');
const { References, modulesAt, prefix } = require('./references');

const scheme = 'chipyard-ref';
const { FileType, FileSystemError, TreeItemCollapsibleState: State } = vscode;
const typeOf = e => e.type === 'tree' ? FileType.Directory : FileType.File;
const uriFor = mod => vscode.Uri.from({ scheme, path: prefix(mod) });

function filesystem(refs, changes) {
  async function lookup(uri) {
    const item = await refs.lookup(uri.path);
    if (!item) throw FileSystemError.FileNotFound(uri);
    return item;
  }
  function deny() { throw FileSystemError.NoPermissions('Chipyard references are read-only.'); }
  return {
    onDidChangeFile: changes.event,
    watch: () => new vscode.Disposable(() => {}),
    async stat(uri) {
      const { entry } = await lookup(uri);
      return { type: typeOf(entry), size: entry.size || 0, ctime: 0, mtime: 0,
        permissions: vscode.FilePermission.Readonly };
    },
    async readDirectory(uri) {
      const { repo, entry } = await lookup(uri);
      if (entry.type !== 'tree') throw FileSystemError.FileNotADirectory(uri);
      return (await refs.tree(repo, entry.sha)).map(e => [e.path, typeOf(e)]);
    },
    async readFile(uri) {
      const item = await lookup(uri);
      if (item.entry.type === 'tree') throw FileSystemError.FileIsADirectory(uri);
      return refs.read(item);
    },
    writeFile: deny, createDirectory: deny, delete: deny, rename: deny, copy: deny
  };
}

function explorer(getModules, changed) {
  return {
    onDidChangeTreeData: changed.event,
    getTreeItem(item) { return item; },
    async getChildren(parent) {
      if (!parent) {
        const modules = await getModules();
        return modules.map(mod => {
          const label = vscode.workspace.workspaceFolders.length > 1 ?
            path.basename(mod.root) + '/' + mod.path : mod.path;
          const item = new vscode.TreeItem(label, mod.repo ? State.Collapsed : State.None);
          item.description = mod.repo ? mod.pin.slice(0, 8) : 'Unsupported repository URL';
          item.iconPath = new vscode.ThemeIcon('repo');
          if (mod.repo) {
            item.tooltip = mod.repo + '@' + mod.pin;
            item.resourceUri = uriFor(mod);
          }
          return item;
        });
      }
      const entries = await vscode.workspace.fs.readDirectory(parent.resourceUri);
      entries.sort(([a, t], [b, u]) => u - t || a.localeCompare(b));
      return entries.map(([name, type]) => {
        const dir = type === FileType.Directory;
        const item = new vscode.TreeItem(name, dir ? State.Collapsed : State.None);
        item.resourceUri = vscode.Uri.joinPath(parent.resourceUri, name);
        item.iconPath = dir ? vscode.ThemeIcon.Folder : vscode.ThemeIcon.File;
        if (!dir) item.command = { title: 'Open Reference', command: 'vscode.open', arguments: [item.resourceUri] };
        return item;
      });
    }
  };
}

async function findRoot(folder) {
  if (folder.uri.scheme !== 'file') return;
  let dir = folder.uri.fsPath;
  while (true) {
    try {
      await Promise.all(['common.mk', 'build.sbt', '.gitmodules'].map(f => fs.access(path.join(dir, f))));
      return dir;
    } catch {
      if (dir === path.dirname(dir)) return;
      dir = path.dirname(dir);
    }
  }
}

function activate(context) {
  const { workspace, window, commands, languages } = vscode;
  const changed = new vscode.EventEmitter();
  const fileChanges = new vscode.EventEmitter();
  let roots, modules;
  function refresh() {
    modules = undefined;
    roots = Promise.all((workspace.workspaceFolders || []).map(findRoot))
      .then(found => [...new Set(found.filter(Boolean))]);
    changed.fire();
    return roots.then(list => commands.executeCommand('setContext', 'chipyard.active', list.length > 0));
  }
  function getModules() {
    if (!modules) {
      modules = roots.then(list => Promise.all(list.map(modulesAt))).then(groups => groups.flat())
        .catch(error => { modules = undefined; throw error; });
    }
    return modules;
  }
  async function rootOf(document) {
    const folder = workspace.getWorkspaceFolder(document.uri);
    if (!folder) return;
    return (await roots).find(root => folder.uri.fsPath === root ||
      folder.uri.fsPath.startsWith(root + path.sep));
  }
  async function target(root, loc) {
    const result = await source(root, loc.file, getModules);
    return result.filename ? vscode.Uri.file(result.filename) :
      vscode.Uri.joinPath(uriFor(result.mod), result.relative);
  }
  async function trace() {
    const editor = window.activeTextEditor;
    const root = editor && await rootOf(editor.document);
    if (!root) return window.showInformationMessage('Open a generated SV file in a Chipyard workspace.');
    const pos = editor.selection.active;
    const options = locations(editor.document.lineAt(pos.line).text);
    if (!options.length) return window.showInformationMessage('No CIRCT Chisel location on this line.');
    let loc = options.find(l => l.start <= pos.character && pos.character < l.end);
    if (!loc && options.length === 1) loc = options[0];
    if (!loc) {
      const pick = await window.showQuickPick(options.map(l => ({
        label: path.basename(l.file) + ':' + l.line + ':' + l.column, description: l.file, loc: l
      })), { placeHolder: 'Select a Chisel source location' });
      if (!pick) return;
      loc = pick.loc;
    }
    const uri = await target(root, loc);
    const point = new vscode.Position(loc.line - 1, loc.column - 1);
    await window.showTextDocument(uri, { selection: new vscode.Range(point, point) });
  }

  const links = {
    async provideDocumentLinks(document, token) {
      // Bound automatic work on very large generated modules. The command always works per line.
      if (document.lineCount > 20000) return [];
      const root = await rootOf(document);
      if (!root) return [];
      const result = [];
      for (let n = 0; n < document.lineCount && !token.isCancellationRequested; n++) {
        for (const loc of locations(document.lineAt(n).text)) {
          const link = new vscode.DocumentLink(new vscode.Range(n, loc.start, n, loc.end));
          link.tooltip = 'Go to ' + loc.file + ':' + loc.line + ':' + loc.column;
          result.push(Object.assign(link, { root, loc }));
        }
      }
      return result;
    },
    async resolveDocumentLink(link) {
      const uri = await target(link.root, link.loc);
      link.target = uri.with({ fragment: 'L' + link.loc.line + ',' + link.loc.column });
      return link;
    }
  };

  const refs = new References(getModules);
  context.subscriptions.push(changed, fileChanges,
    workspace.registerFileSystemProvider(scheme, filesystem(refs, fileChanges),
      { isReadonly: true, isCaseSensitive: true }),
    window.registerTreeDataProvider('chipyard.references', explorer(getModules, changed)),
    languages.registerDocumentLinkProvider({ scheme: 'file', pattern: '**/*.{sv,svh,v,vh}' }, links),
    workspace.onDidChangeWorkspaceFolders(refresh),
    commands.registerCommand('chipyard.refresh', refresh),
    commands.registerCommand('chipyard.browse', async () => {
      await refresh();
      if (!(await roots).length) return window.showInformationMessage('Open a Chipyard workspace first.');
      return commands.executeCommand('chipyard.references.focus');
    }),
    commands.registerCommand('chipyard.traceChisel', () => trace().catch(e => window.showErrorMessage(e.message)))
  );
  return refresh();
}

module.exports = { activate };
