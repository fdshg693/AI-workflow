// lib/tools.mjs のテスト（閉じ込め・保護・read-only）。SDK もモデルも呼ばない。
import assert from "node:assert/strict"
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, symlinkSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { test } from "node:test"
import { makeTools, READ_TOOL_NAMES, WRITE_TOOL_NAMES } from "./lib/tools.mjs"

function setup({ allowWrite = true } = {}) {
  const outside = realpathSync(mkdtempSync(join(tmpdir(), "cline-tools-out-")))
  writeFileSync(join(outside, "secret.txt"), "outside secret\n")
  const root = realpathSync(mkdtempSync(join(tmpdir(), "cline-tools-")))
  writeFileSync(join(root, "a.txt"), "alpha\nneedle one\n")
  writeFileSync(join(root, "todo.json"), '{"needle": true}\n')
  mkdirSync(join(root, "sub"))
  writeFileSync(join(root, "sub", "b.py"), "print('needle two')\n")
  mkdirSync(join(root, "node_modules"))
  writeFileSync(join(root, "node_modules", "x.txt"), "needle skipped\n")
  symlinkSync(join(outside, "secret.txt"), join(root, "link.txt"))
  symlinkSync(outside, join(root, "outdir"))
  const { tools } = makeTools({ workdir: root, protectedPaths: [join(root, "todo.json")], allowWrite })
  const byName = Object.fromEntries(tools.map((t) => [t.name, t]))
  const call = (name, input) => byName[name].execute(input, {})
  return { root, outside, tools, byName, call }
}

test("read-only では書き込みツールを渡さない", () => {
  const ro = setup({ allowWrite: false })
  assert.deepEqual(ro.tools.map((t) => t.name), READ_TOOL_NAMES)
  const rw = setup()
  assert.deepEqual(rw.tools.map((t) => t.name), [...READ_TOOL_NAMES, ...WRITE_TOOL_NAMES])
})

test("read_file は行番号付きで返し、範囲を絞れる", async () => {
  const { call } = setup()
  const out = await call("read_file", { path: "a.txt", startLine: 2, endLine: 2 })
  assert.equal(out.path, "a.txt")
  assert.match(out.content, /^\s+2\| needle one\n$/)
})

test("作業ディレクトリの外は拒否する（相対・絶対・シンボリックリンク）", async () => {
  const { call, outside } = setup()
  await assert.rejects(call("read_file", { path: "../x" }), /outside the working directory/)
  await assert.rejects(call("read_file", { path: join(outside, "secret.txt") }), /outside the working directory/)
  await assert.rejects(call("read_file", { path: "link.txt" }), /outside the working directory/)
  await assert.rejects(call("write_file", { path: "outdir/new.txt", content: "x" }), /outside the working directory/)
  await assert.rejects(call("list_files", { path: "outdir" }), /outside the working directory/)
})

test("保護ファイルは読み書きとも拒否する（大文字小文字違いも）", async () => {
  const { call, root } = setup()
  await assert.rejects(call("read_file", { path: "todo.json" }), /not allowed/)
  await assert.rejects(call("read_file", { path: join(root, "sub", "..", "todo.json") }), /not allowed/)
  await assert.rejects(call("write_file", { path: "todo.json", content: "{}" }), /not allowed/)
  await assert.rejects(call("replace_in_file", { path: "TODO.json", oldString: "needle", newString: "x" }), /not allowed/)
  await assert.rejects(call("grep_search", { pattern: "needle", path: "todo.json" }), /not allowed/)
  assert.equal(readFileSync(join(root, "todo.json"), "utf-8"), '{"needle": true}\n')
})

test("list_files と grep_search は保護ファイル・外部へのリンク・依存フォルダを含めない", async () => {
  const { call } = setup()
  const listed = await call("list_files", {})
  assert.deepEqual(listed.files, ["a.txt", "sub/b.py"])
  const grep = await call("grep_search", { pattern: "NEEDLE" })
  assert.deepEqual(grep.matches.map((m) => m.path).sort(), ["a.txt", "sub/b.py"])
  const py = await call("grep_search", { pattern: "needle", glob: "*.py" })
  assert.deepEqual(py.matches.map((m) => [m.path, m.line]), [["sub/b.py", 1]])
  await assert.rejects(call("grep_search", { pattern: "(" }), /invalid regex/)
})

test("write_file は親フォルダを作って書き、replace_in_file は一意な文字列だけ置き換える", async () => {
  const { call, root } = setup()
  const created = await call("write_file", { path: "new/dir/c.txt", content: "x x\n" })
  assert.equal(created.created, true)
  assert.equal(readFileSync(join(root, "new/dir/c.txt"), "utf-8"), "x x\n")
  await assert.rejects(call("replace_in_file", { path: "new/dir/c.txt", oldString: "x", newString: "y" }), /occurs 2 times/)
  await assert.rejects(call("replace_in_file", { path: "new/dir/c.txt", oldString: "z", newString: "y" }), /not found/)
  const all = await call("replace_in_file", { path: "new/dir/c.txt", oldString: "x", newString: "$&y", replaceAll: true })
  assert.equal(all.replacements, 2)
  assert.equal(readFileSync(join(root, "new/dir/c.txt"), "utf-8"), "$&y $&y\n")
  await call("replace_in_file", { path: "a.txt", oldString: "alpha", newString: "$1beta" })
  assert.equal(readFileSync(join(root, "a.txt"), "utf-8"), "$1beta\nneedle one\n")
})
