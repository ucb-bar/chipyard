# Chipyard Tools for VS Code

## Install

From the Chipyard root, build the extension with Python 3 and install it in VS Code.

```sh
python3 setup/vscode/package.py
code --install-extension setup/vscode/chipyard-tools.vsix
```

You can also select **Extensions → … → Install from VSIX…** and choose
`setup/vscode/chipyard-tools.vsix`. For Remote SSH, install in the SSH window
on the host that has the checkout. Open the Chipyard root or a subdirectory
in a trusted workspace. The extension uses Git on that host. It needs no npm
packages, account settings, FUSE mount or changes to build-setup.

## Trace generated hardware

Open a generated `.sv` file. Right-click a line and select **Chipyard: Go to
Chisel Source**, or run that command from the palette. The cursor can be on
the signal itself. If there are several origins, select one from the list
or place the cursor on a specific location before invoking the command.

For example, in RocketConfig's `gen-collateral/ChipTop.sv`, a comment like
`// @[generators/chipyard/src/main/scala/iocell/IOCell.scala:177:24]`
opens `IOCell.scala` at line 177, column 24. You can also Ctrl+click
(Cmd+click on macOS) the location directly. Automatic links are limited to
files of 20,000 lines or fewer. The command works on larger files too.

Locations are relative to the checkout. The extension prefers the local
Scala file. If its submodule is uninitialized, it can open the pinned
GitHub file read-only. Regenerate the SV if line numbers have changed since
elaboration. Lines without source annotations cannot be traced.

## Browse without initializing submodules

Run **Chipyard: Browse Uninitialized Submodules** or expand **Chipyard
Submodules** in Explorer. The view shows top-level gitlinks without a local
`.git` entry, with their commit IDs from `HEAD`. Use the refresh button
after switching branches or initializing submodules.

Expanding a repository or directory requests that directory from the
[GitHub trees API](https://docs.github.com/en/rest/git/trees). Opening a
file fetches its [Git blob](https://docs.github.com/en/rest/git/blobs).
The `chipyard-ref:` filesystem keeps up to 64 directory listings in memory
and verifies file contents against their Git blob IDs. It never populates
submodule directories. These files are accessible from the Explorer view,
outside the build, workspace search and Quick Open.

Only public github.com repositories with absolute HTTPS or Git SSH URLs
are supported. Requests are unauthenticated and subject to GitHub rate
limits. The extension does not read tokens or Git credentials. Network
access to api.github.com is required on the workspace host. The limit is
5 MiB per response and 15 seconds per request. Symlinks display their target
as text and nested gitlinks display a commit ID. Neither is followed.

## Test

Run `node --test setup/vscode/test.js` with Node.js 18 or newer.
The tests use temporary Git repositories and simulated GitHub responses.
