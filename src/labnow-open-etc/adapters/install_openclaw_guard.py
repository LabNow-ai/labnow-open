"""在原生OpenClaw入口和源码上安装自有管理接口保护；不固定上游版本，装配失败必须中止构建。"""
from pathlib import Path
import re
import shutil
import sys

WRAP_IMPORT = 'import { wrapSecretsHandlers as _labnowWrapSecretsHandlers } from "./labnow_openclaw_guard.mjs";\n'
COERCE_IMPORT_RE = re.compile(
    r'^import \{ [A-Za-z_$][\w$]* as _labnowCoerceSecretRef \} from "\./types\.secrets-[^"]+\.mjs";\n'
)
EXPORT_BLOCK_RE = re.compile(r"export\s*\{([^}]+)\}\s*;?")
ORIGINAL_FN = "function createSecretsHandlers("
PATCHED_FN = "function _labnowOriginalCreateSecretsHandlers("
WRAPPER = (
    "\nfunction createSecretsHandlers(params) { "
    "return _labnowWrapSecretsHandlers(_labnowOriginalCreateSecretsHandlers(params), "
    "{ snapshot: getActiveSecretsRuntimeSnapshotState, coerceRef: _labnowCoerceSecretRef }); }\n"
)
# 兼容早期按函数体起止替换的旧补丁回退，保证重复安装幂等。
LEGACY_START = "function createSecretsHandlers(params) {\n\treturn {"
LEGACY_PATCHED_START = "function createSecretsHandlers(params) {\n\treturn _labnowWrapSecretsHandlers({"
LEGACY_END = "\t};\n}\n//#endregion\nexport { createSecretStoreWriteService, createSecretsHandlers };"
LEGACY_PATCHED_END = (
    "\t}, { snapshot: getActiveSecretsRuntimeSnapshotState, coerceRef: _labnowCoerceSecretRef });\n"
    "}\n//#endregion\nexport { createSecretStoreWriteService, createSecretsHandlers };"
)


def _fail(message):
    """装配环节失败：先给出 warning，再中止构建。"""
    print(f"WARNING: {message}", file=sys.stderr)
    raise RuntimeError(message) from None


def package_for_entry(entry):
    try:
        entry = entry.resolve(strict=True)
        raw = entry.read_bytes()
        last = raw.decode().splitlines()[-1]
    except (OSError, UnicodeDecodeError, IndexError) as error:
        _fail(f"无法读取 OpenClaw 命令入口 {entry}：{error}")
    prefix = "# cmd-shim-target="
    if not last.startswith(prefix):
        _fail(f"OpenClaw 命令入口 {entry} 缺少 {prefix} 标记，无法定位软件包根目录。")
    target = last.removeprefix(prefix)
    try:
        root = (entry.parent / target).resolve(strict=True).parent
    except OSError as error:
        _fail(f"OpenClaw 软件包路径不可用 {target}：{error}")
    return root


def _restore(source):
    restored = source
    if restored.startswith(WRAP_IMPORT):
        restored = restored.removeprefix(WRAP_IMPORT)
    match = COERCE_IMPORT_RE.match(restored)
    if match:
        restored = restored[match.end():]
    restored = (
        restored.replace(WRAPPER, "")
        .replace(PATCHED_FN, ORIGINAL_FN)
        .replace(LEGACY_PATCHED_START, LEGACY_START)
        .replace(LEGACY_PATCHED_END, LEGACY_END)
    )
    return restored


def _exports_symbol(text, symbol):
    return any(
        part.strip().split()[0] == symbol or part.strip().endswith(f" as {symbol}")
        for match in EXPORT_BLOCK_RE.finditer(text)
        for part in match.group(1).split(",")
        if part.strip()
    )


def _find_secrets_target(dist):
    candidates = []
    for path in sorted(dist.glob("secrets-*.mjs")):
        try:
            text = path.read_text()
        except (OSError, UnicodeDecodeError) as error:
            _fail(f"无法读取 OpenClaw 候选模块 {path}：{error}")
        restored = _restore(text)
        if ORIGINAL_FN in restored and _exports_symbol(restored, "createSecretsHandlers"):
            candidates.append((path, text, restored))
    if len(candidates) != 1:
        _fail(f"OpenClaw 秘密接口模块定位失败：在 {dist} 中匹配到 {len(candidates)} 个候选。")
    return candidates[0]


def _resolve_coerce_import(dist):
    candidates = sorted(dist.glob("types.secrets-*.mjs"))
    # 优先绑定定义 coerceSecretRef 的实现分块，其次接受再导出分块。
    ordered = sorted(
        candidates,
        key=lambda p: (0 if "function coerceSecretRef(" in p.read_text(errors="ignore") else 1, p.name),
    )
    for path in ordered:
        try:
            text = path.read_text()
        except (OSError, UnicodeDecodeError) as error:
            _fail(f"无法读取 OpenClaw SecretRef 类型模块 {path}：{error}")
        for match in EXPORT_BLOCK_RE.finditer(text):
            for raw_item in match.group(1).split(","):
                item = raw_item.strip()
                alias = re.fullmatch(r"coerceSecretRef\s+as\s+([A-Za-z_$][\w$]*)", item)
                if alias:
                    return f'import {{ {alias.group(1)} as _labnowCoerceSecretRef }} from "./{path.name}";\n'
                if item == "coerceSecretRef":
                    return f'import {{ coerceSecretRef as _labnowCoerceSecretRef }} from "./{path.name}";\n'
    _fail(f"OpenClaw SecretRef 解析函数定位失败：在 {dist} 中未找到导出 coerceSecretRef 的 types.secrets-*.mjs。")


def install(root, adapter):
    dist = Path(root) / "dist"
    if not dist.is_dir():
        _fail(f"OpenClaw 构建目录不存在：{dist}")
    target, _raw_source, restored = _find_secrets_target(dist)
    coerce_import = _resolve_coerce_import(dist)
    if "getActiveSecretsRuntimeSnapshotState" not in restored:
        _fail(f"OpenClaw 秘密接口缺少活跃快照引用：{target}")
    export_matches = [
        match
        for match in EXPORT_BLOCK_RE.finditer(restored)
        if any(
            part.strip() == "createSecretsHandlers" or part.strip().endswith(" as createSecretsHandlers")
            for part in match.group(1).split(",")
        )
    ]
    if restored.count(ORIGINAL_FN) != 1 or len(export_matches) != 1:
        _fail(
            f"OpenClaw 秘密接口装配结构不匹配：函数声明 {restored.count(ORIGINAL_FN)} 处，"
            f"导出块 {len(export_matches)} 处。"
        )
    export_start = export_matches[0].start()
    renamed = restored[:export_start].replace(ORIGINAL_FN, PATCHED_FN, 1)
    patched = WRAP_IMPORT + coerce_import + renamed + WRAPPER + restored[export_start:]
    if patched.count(PATCHED_FN) != 1 or patched.count(WRAPPER) != 1:
        _fail("OpenClaw 秘密接口替换未按预期生效。")
    dest = dist / "labnow_openclaw_guard.mjs"
    raw = adapter.read_bytes()
    if dest.exists() and dest.read_bytes() != raw:
        _fail(f"已有不同的OpenClaw保护适配 {dest}，停止覆盖。")
    if not dest.exists():
        shutil.copyfile(adapter, dest)
        dest.chmod(0o444)
    target.write_text(patched)
    print("OpenClaw平台运行身份管理接口保护已安装；托管启动仍须核实系统策略。")


if __name__ == "__main__":
    command = shutil.which("openclaw")
    if command is None:
        _fail("OpenClaw命令不存在。")
    # 固定镜像同时包含全局和项目级CLI；两处均保护，不能只补测试使用的副本。
    entries = [Path(command), Path("/opt/openclaw/node_modules/.bin/openclaw")]
    roots = {package_for_entry(entry) for entry in entries if entry.exists()}
    for root in sorted(roots):
        install(root, Path(__file__).with_name("openclaw_web_guard.mjs"))
