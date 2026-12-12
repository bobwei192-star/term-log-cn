#!/usr/bin/env bash
# 安装/卸载 term-log-cn 的“打开终端即自动翻译”注入。
#   ./install.sh            安装（写 ~/.bashrc，带幂等保护）
#   ./install.sh --uninstall 卸载（移除注入块）
#   ./install.sh --dry-run   只打印将要写入的内容，不改文件

set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# 探测可用的 Python 3.10+（优先显式 PYTHON，其次常见解释器）
pick_python() {
  local candidates=("${PYTHON:-}" "python3" "python3.13" "python3.12" "python3.11" "python3.10")
  local p
  for p in "${candidates[@]}"; do
    [ -n "$p" ] || continue
    if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' 2>/dev/null; then
      command -v "$p"
      return 0
    fi
  done
  return 1
}

if ! PY="$(pick_python)"; then
  echo "错误：找不到 Python 3.10+，请先安装或设置 PYTHON=路径" >&2
  exit 1
fi
ENTRY="$SRC_DIR/term_log_cn.py"

BASHRC="${HOME}/.bashrc"
BEGIN="# >>> term-log-cn auto-inject (managed by install.sh) >>>"
END="# <<< term-log-cn auto-inject (managed by install.sh) <<<"

BLOCK="$(cat <<EOF
$BEGIN
if [ -z "\${TERMLOGCN}" ] && [ -t 0 ] && [ ! -e "\${HOME}/.term_log_cn_off" ]; then
  export TERMLOGCN=1
  exec "$PY" "$ENTRY"
fi
$END
EOF
)"

action="install"
case "${1:-}" in
  --uninstall) action="uninstall" ;;
  --dry-run)   action="dry-run" ;;
  "")          ;;
  *) echo "用法: $0 [--uninstall|--dry-run]" >&2; exit 2 ;;
esac

echo "目标文件: $BASHRC"
echo "Python   : $PY"
echo "入口     : $ENTRY"

case "$action" in
  dry-run)
    echo "---- 将写入以下内容 ----"
    printf '%s\n' "$BLOCK"
    exit 0
    ;;
  uninstall)
    if [ ! -f "$BASHRC" ]; then
      echo "没有 $BASHRC，无需卸载"
      exit 0
    fi
    /usr/bin/env python3 - "$BASHRC" "$BEGIN" "$END" <<'PYEOF'
import sys
path, begin, end = sys.argv[1], sys.argv[2], sys.argv[3]
lines = open(path, encoding="utf-8").read().splitlines(keepends=True)
out, skipping = [], False
for line in lines:
    if line.rstrip("\n") == begin:
        skipping = True
        continue
    if skipping and line.rstrip("\n") == end:
        skipping = False
        continue
    if not skipping:
        out.append(line)
open(path, "w", encoding="utf-8").write("".join(out))
print("已移除注入块")
PYEOF
    rm -f "${HOME}/.local/bin/logcn"
    echo "已移除 logcn 命令"
    exit 0
    ;;
esac

if [ ! -f "$BASHRC" ]; then
  echo "警告: $BASHRC 不存在，创建它" >&2
  touch "$BASHRC"
fi

if grep -Fq "$BEGIN" "$BASHRC"; then
  echo "已安装（检测到注入块），跳过。若要更新路径，先 --uninstall 再安装。"
  exit 0
fi

cp "$BASHRC" "$BASHRC.termlogcn.bak"
printf '\n%s\n' "$BLOCK" >> "$BASHRC"
echo "已追加注入块到 $BASHRC"
echo "备份在 $BASHRC.termlogcn.bak"

# 把 logcn 命令装到 ~/.local/bin（PATH 上），供 off/on/status 使用。
# 生成式启动器：把项目路径写死进去，拷到哪里都能找到项目。
BIN_DIR="${HOME}/.local/bin"
mkdir -p "$BIN_DIR"
PROJ_DIR="$(cd "$(dirname "$0")" && pwd)"
cat > "$BIN_DIR/logcn" <<LAUNCHER
#!/usr/bin/env bash
# term-log-cn 启动器（由 install.sh 生成，勿手改）
exec "$PY" "$PROJ_DIR/term_log_cn.py" "\$@"
LAUNCHER
chmod +x "$BIN_DIR/logcn"
echo "已安装 logcn 命令到 $BIN_DIR/logcn"

echo
echo "开关: logcn off 关闭 / logcn on 开启 / logcn status 查看状态（只影响新开的终端）"
echo "完全卸载: $0 --uninstall"
echo "新开一个终端即可生效（当前终端需 source ~/.bashrc 或重开）。"
