/** 每次只投影一个文件，分别验证策略、凭据和模型描述的读取入口。 */
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { createPolicyReader, GuardFailure } from "../../src/labnow-open-etc/adapters/openclaw_web_guard.mjs";
import { createWorkspaceSource } from "../../src/labnow-open-etc/adapters/workspace_transport.mjs";

const stamp = "..2026_12_15_02_34_58.3362937922";
const encode = value => Buffer.from(JSON.stringify(value)).toString("base64url");
const token = [
  encode({ alg: "HS256", typ: "labnow-run+jwt", v: 1 }),
  encode({ aud: "labnow-console-workspace-model-v1", adapter: "openclaw", iat: 100, exp: 400 }),
  "a".repeat(43),
].join(".");
const policy = "openclaw-managed-identity.json", credentials = "openclaw-runtime-identity.json", model = "workspace-model.json";
const files = {
  [policy]: { version: 1, protected_env: ["LABNOW_RUN_TOKEN"] },
  [credentials]: { LABNOW_RUN_TOKEN: token },
  [model]: { version: 1, adapter_id: "openclaw", base_url: "https://console.invalid/console/api/token/runtime/v1", model: "labnow-managed", expires_at: 400 },
};

function fixture(t, name) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "secret-volume-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const dir = path.join(root, "volume"), generation = path.join(dir, stamp);
  const link = path.join(dir, name), data = path.join(dir, "..data"), file = path.join(generation, name);
  const entry = key => key === name ? link : path.join(root, key);
  fs.mkdirSync(generation, { recursive: true, mode: 0o755 });
  fs.chmodSync(dir, 0o1777);
  for (const [key, value] of Object.entries(files)) {
    fs.writeFileSync(key === name ? file : entry(key), JSON.stringify(value), { mode: key === credentials ? 0o400 : 0o444 });
  }
  fs.symlinkSync(stamp, data);
  fs.symlinkSync(`..data/${name}`, link);
  const mounts = [];
  function read(reject = null) {
    mounts.length = 0;
    function verifyDirectory(fd, directory) {
      if (directory === root) return true;
      const current = fs.fstatSync(fd), kind = current.isDirectory() ? "directory" : "file";
      mounts.push(kind);
      return directory === dir && current.ino === fs.statSync(kind === "directory" ? dir : link).ino && kind !== reject;
    }
    const reader = createPolicyReader({ policyFile: entry(policy), credentialsFile: entry(credentials), verifyDirectory });
    return createWorkspaceSource({ policy: reader, descriptorFile: entry(model), verifyDirectory, now: () => 100 }).read();
  }
  function denied(reject) {
    const error = name === model ? new Error("平台模型运行身份或固定传输入口不可用。") : new GuardFailure();
    assert.throws(() => read(reject), e => e.constructor === error.constructor && e.message === error.message);
  }
  return { dir, generation, link, file, data, mounts, read, denied };
}

for (const name of Object.keys(files)) {
  test(`${name} 在两种 Secret 卷权限下每次都核对目录与文件挂载`, t => {
    const f = fixture(t, name);
    for (const mode of [0o1777, 0o3777]) {
      fs.chmodSync(f.dir, mode);
      assert.equal(f.read().token, token);
      assert.deepEqual(f.mounts, ["directory", "file", "directory", "file"]);
    }
    f.denied("directory");
    f.denied("file");
  });

  test(`${name} 拒绝指向同一文件的非标准链接`, t => {
    const f = fixture(t, name);
    for (const target of ["./" + stamp, stamp + "/", stamp + "x", stamp + "\n", "..2026_12_15.1"]) {
      fs.unlinkSync(f.data);
      const other = path.join(f.dir, target);
      if (!target.includes("/")) fs.renameSync(f.generation, other);
      fs.symlinkSync(target, f.data);
      f.denied();
      if (!target.includes("/")) fs.renameSync(other, f.generation);
    }
    fs.unlinkSync(f.data);
    fs.symlinkSync(stamp, f.data);
    fs.unlinkSync(f.link);
    fs.symlinkSync(`${stamp}/${name}`, f.link);
    f.denied();
    fs.unlinkSync(f.link);
    fs.linkSync(f.file, f.link);
    f.denied();
  });

  test(`${name} 拒绝可写、非 root 或符号链接的时间戳目录`, t => {
    const f = fixture(t, name);
    fs.chmodSync(f.generation, 0o775);
    f.denied();
    fs.chmodSync(f.generation, 0o755);
    fs.chownSync(f.generation, 12345, 0);
    f.denied();
    fs.chownSync(f.generation, 0, 0);
    fs.renameSync(f.generation, path.join(f.dir, "other"));
    fs.symlinkSync("other", f.generation);
    f.denied();
  });

  test(`${name} 保留最终文件权限、大小和禁止链接检查`, t => {
    const f = fixture(t, name);
    fs.chmodSync(f.file, name === credentials ? 0o444 : 0o664);
    f.denied();
    fs.chmodSync(f.file, 0o600);
    fs.appendFileSync(f.file, " ".repeat(65536));
    f.denied();
    fs.truncateSync(f.file, Buffer.byteLength(JSON.stringify(files[name])));
    fs.renameSync(f.file, f.file + ".other");
    fs.symlinkSync(name + ".other", f.file);
    f.denied();
  });

  test(`${name} 的 Docker 分支只接受直接文件并沿用原挂载要求`, t => {
    const f = fixture(t, name);
    fs.chmodSync(f.dir, 0o755);
    f.denied();
    fs.unlinkSync(f.link);
    fs.renameSync(f.file, f.link);
    assert.equal(f.read().token, token);
    assert.deepEqual(f.mounts, name === policy ? [] : ["file", "file"]);
    if (name !== policy) f.denied("file");
  });
}
