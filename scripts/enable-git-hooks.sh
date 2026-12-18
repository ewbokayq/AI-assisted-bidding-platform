#!/usr/bin/env bash
# 一键启用当前仓库的安全 Git Hooks（仅修改本仓库 local 配置，绝不修改全局配置）。
# 可重复执行；若检测到已有自定义 Hook 或不同的本地 hooksPath，会自动提示并避免覆盖。

set -euo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || true)"
if [[ -z "${REPO_ROOT}" ]]; then
  echo "[错误] 当前目录不是有效的 Git 仓库，请在项目根目录运行本脚本。" >&2
  exit 1
fi

cd "${REPO_ROOT}"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[错误] 未找到 python3，安全检查钩子需要 Python 3 标准库运行环境。" >&2
  exit 1
fi

HOOKS_DIR="${REPO_ROOT}/.githooks"
for f in "pre-commit" "pre-push" "security_scanner.py"; do
  if [[ ! -f "${HOOKS_DIR}/${f}" ]]; then
    echo "[错误] 缺少必需文件：.githooks/${f}" >&2
    exit 1
  fi
done

# 检查本地 .git/hooks 目录是否已有非 .sample 的自定义有效钩子，避免覆盖已有功能
GIT_DIR="$(git rev-parse --git-dir)"
EXISTING_HOOKS=()
if [[ -d "${GIT_DIR}/hooks" ]]; then
  while IFS= read -r -d '' hook_file; do
    base_name="$(basename "${hook_file}")"
    if [[ "${base_name}" != *.sample ]]; then
      EXISTING_HOOKS+=("${base_name}")
    fi
  done < <(find "${GIT_DIR}/hooks" -maxdepth 1 -type f -print0)
fi

if [[ ${#EXISTING_HOOKS[@]} -gt 0 ]]; then
  echo "[警告] 检测到 ${GIT_DIR}/hooks 中已存在非示例钩子文件：${EXISTING_HOOKS[*]}" >&2
  echo "       为避免覆盖已有功能，脚本已停止自动修改。请人工确认并合并后再设置 core.hooksPath。" >&2
  exit 1
fi

# 检查当前仓库本地是否已配置了其他 core.hooksPath
CURRENT_LOCAL_HOOKS_PATH="$(git config --local --get core.hooksPath 2>/dev/null || true)"
if [[ -n "${CURRENT_LOCAL_HOOKS_PATH}" && "${CURRENT_LOCAL_HOOKS_PATH}" != ".githooks" ]]; then
  echo "[警告] 当前仓库本地已配置 core.hooksPath=${CURRENT_LOCAL_HOOKS_PATH}" >&2
  echo "       为避免覆盖已有配置，脚本已停止自动修改。请确认后手动调整。" >&2
  exit 1
fi

# 赋予执行权限
chmod +x "${HOOKS_DIR}/pre-commit" "${HOOKS_DIR}/pre-push" "${HOOKS_DIR}/security_scanner.py"

# 仅设置当前仓库本地配置，不影响全局或其他项目
git config --local core.hooksPath .githooks

APPLIED_PATH="$(git config --local --get core.hooksPath)"
echo "[成功] 已为当前仓库启用版本化安全检查钩子："
echo "       仓库目录：${REPO_ROOT}"
echo "       本地配置：core.hooksPath = ${APPLIED_PATH}"
echo "       已生效钩子：.githooks/pre-commit、.githooks/pre-push"
echo "       说明：仅作用于当前仓库，未修改全局 Git 配置，不影响其他项目。"
