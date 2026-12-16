# Read-only submodule references

The optional [Chipyard Tools extension](vscode/README.md) implements a
read-only virtual filesystem inside VS Code. It reads gitlinks from HEAD
and fetches public GitHub content on demand. It leaves the checkout and
build-setup unchanged.

## Alternatives outside VS Code

Start with an optional browser link for each uninitialized submodule,
pinned to the commit recorded by the checkout. Deriving the links requires
only local Git metadata. A user who needs to browse inside an editor or
shell could later opt into a lazy, read-only filesystem.

A mount can avoid downloading repositories during setup. It still has a
startup cost, and opening an uncached directory or file requires a network
round trip. Recursively indexing the mount would defeat the savings.

## Proposed design for an OS mount

1. Read the committed mode-160000 entries from `git ls-tree -r HEAD` and
   match them to paths and URLs from the same revision of `.gitmodules`.
   Skip initialized worktrees. Resolve GitHub repositories to their
   recorded commit, including when the default branch has moved. Leave
   unsupported hosts and unavailable private repositories clearly marked.
2. Keep the reference tree **outside the checkout**, with a separate path
   for each checkout. For example, a path ending in `tools/circt` would
   mirror the corresponding submodule. Leave the real submodule directories
   available for Git, setup and sbt. Keep reference trees outside VS Code's
   normal recursive search, file watching and build scans.
3. On Linux, use an explicitly requested [FUSE mount](https://www.kernel.org/doc/html/latest/filesystems/fuse/fuse.html)
   if the host allows it. Reject all mutations. Expose no `.git` directories,
   render symlinks as text, and show nested submodules as pinned links.
   Never execute repository content or follow links into the host filesystem.
4. Fetch one directory at a time using [GitHub Git trees](https://docs.github.com/en/rest/git/trees).
   Fetch [blobs](https://docs.github.com/en/rest/git/blobs) only when opened.
   Cache immutable objects by repository and SHA in a bounded memory cache.
   Start with no persistent cache. Limit concurrent reads and file size.
   Use existing GitHub credentials only for trusted GitHub hosts and keep
   credentials out of paths and logs.
5. On network failures, [rate limiting](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api)
   or missing permissions, return an explicit error quickly. Offer the pinned
   browser link if FUSE is unavailable. Refresh the reference list explicitly
   after switching branches or initializing modules. Unmount on exit.

## Acceptance checks before enabling a prototype

- Ordinary setup and opening Chipyard in VS Code incur zero additional API
  calls and store no reference objects.
- Listing available submodules reads local metadata only. Opening one file
  fetches only its path and contents. Measure cold and warm latency, bytes
  transferred, memory and disk use on both small and large repositories.
- A missing network connection, inaccessible pin or exhausted API quota
  cannot stall Git, setup or a build.
- Git status, the parent tree, sbt's generator selection and a subsequent
  real submodule initialization are identical with and without the mount.
