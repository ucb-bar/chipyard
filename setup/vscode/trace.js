'use strict';

const fs = require('node:fs/promises');
const path = require('node:path');

// CIRCT abbreviates repeated files as :line:column and groups columns in braces.
// Keep offsets in UTF-16 units, as used by VS Code's Position.
function locations(text) {
  const result = [];
  const comment = text.indexOf('//');
  if (comment < 0) return result;
  for (const block of text.slice(comment).matchAll(/@\[([^\]]+)\]/g)) {
    let file;
    const entries = /(?:^|,\s*)([^,:{}]*):(\d+):(\d+|\{\d+(?:,\s*\d+)*\})/g;
    for (const entry of block[1].matchAll(entries)) {
      if (entry[1]) file = entry[1].trim();
      const line = Number(entry[2]);
      if (!file?.endsWith('.scala') || !Number.isSafeInteger(line) || line < 1) continue;
      const end = comment + block.index + 2 + entry.index + entry[0].length;
      const start = end - entry[3].length - entry[2].length - entry[1].length - 2;
      for (const number of entry[3].matchAll(/\d+/g)) {
        const column = Number(number[0]);
        if (!Number.isSafeInteger(column) || column < 1) continue;
        const offset = end - entry[3].length + number.index;
        result.push({ file, line, column, start: number.index <= 1 ? start : offset,
          end: offset + number[0].length });
      }
    }
  }
  return result;
}

function inside(root, filename) {
  const rel = path.relative(root, filename);
  return rel && rel !== '..' && !rel.startsWith('..' + path.sep) && !path.isAbsolute(rel);
}

async function source(root, file, getModules) {
  const filename = path.resolve(root, file);
  if (!inside(root, filename)) throw new Error('Chisel source is outside this checkout.');
  try {
    const real = await fs.realpath(filename);
    if (!inside(await fs.realpath(root), real)) throw new Error('Chisel source points outside this checkout.');
    if (!(await fs.stat(real)).isFile()) throw new Error('Chisel source is not a file.');
    return { filename };
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  const relative = path.relative(root, filename).split(path.sep).join('/');
  const mod = (await getModules()).find(m => m.root === root && relative.startsWith(m.path + '/'));
  if (!mod?.repo) throw new Error('Cannot find ' + relative + ' locally or in a pinned GitHub submodule.');
  return { mod, relative: relative.slice(mod.path.length + 1) };
}

module.exports = { locations, source };
