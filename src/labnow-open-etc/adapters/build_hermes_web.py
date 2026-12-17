"""在 Hermes 前端源码上构建路径前缀兼容产物；不固定上游版本，装配失败必须中止构建。"""
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile


def _fail(message):
    """装配环节失败：先给出 warning，再中止构建。"""
    print(f"WARNING: {message}", file=sys.stderr)
    raise RuntimeError(message) from None


def resolve_vite_dir(root: Path) -> Path:
    for candidate in (root / "web/node_modules/vite", root / "node_modules/vite"):
        pkg = candidate / "package.json"
        cli = candidate / "bin/vite.js"
        if not pkg.is_file() or not cli.is_file():
            continue
        try:
            meta = json.loads(pkg.read_text())
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            _fail(f"无法读取 Hermes Vite 包元数据 {pkg}：{error}")
        if meta.get("name") == "vite":
            return candidate
    _fail(f"Hermes Vite 依赖定位失败：在 {root} 下未找到可用的 vite/bin/vite.js。")


def build(root: Path):
    config = root / "web/vite.config.ts"
    try:
        config_text = config.read_text()
    except (OSError, UnicodeDecodeError) as error:
        _fail(f"无法读取 Hermes 前端配置 {config}：{error}")
    if "defineConfig" not in config_text or "hermes_cli/web_dist" not in config_text:
        _fail(f"Hermes 前端配置结构不匹配，停止前缀适配构建：{config}")
    vite = resolve_vite_dir(root)
    web_dist = root / "hermes_cli/web_dist"
    existing_favicon = web_dist / "favicon.ico"
    public_favicon = root / "web/public/favicon.ico"
    source = Path(__file__).with_name("hermes_vite_prefix.config.mjs")
    target = root / "web/labnow.vite.config.mjs"
    shutil.copyfile(source, target)
    shutil.copyfile(
        Path(__file__).with_name("hermes_sidecar_reconnect.mjs"),
        root / "web/labnow.sidecar-reconnect.mjs",
    )
    with tempfile.TemporaryDirectory(prefix="hermes-web-preserve-") as preserve_dir:
        saved_favicon = None
        if existing_favicon.is_file() and not public_favicon.is_file():
            saved_favicon = Path(preserve_dir) / "favicon.ico"
            shutil.copyfile(existing_favicon, saved_favicon)
        subprocess.run(
            ["node", str(vite / "bin/vite.js"), "build", "--config", str(target)],
            cwd=root / "web",
            check=True,
        )
        if saved_favicon is not None and not existing_favicon.exists():
            shutil.copyfile(saved_favicon, existing_favicon)
    if not (web_dist / "index.html").is_file():
        _fail(f"Hermes 前端构建未生成预期入口文件：{web_dist / 'index.html'}")
    print("Hermes 前端已使用运行时 Lab 前缀重建；未安装依赖。")


if __name__ == "__main__":
    build(Path(sys.argv[1]))
