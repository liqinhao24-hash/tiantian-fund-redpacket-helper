#!/bin/zsh
set -eu
umask 077
cd "${0:A:h}"
case "${1:-}" in
    --help|-h)
        echo '用法：zsh install.command [--check | --no-open]'
        echo '默认安装账户模式，设置登录启动并打开看板。'
        echo '--check    仅检查依赖，不登录、不安装、不启动服务。'
        echo '--no-open  安装并启动服务，跳过打开浏览器。'
        exit 0 ;;
    ''|--check|--no-open) ;;
    *) echo '未知选项，请用 zsh install.command --help 查看用法。' >&2; exit 2 ;;
esac
if (( $# > 1 )); then echo '每次只能指定一个选项。' >&2; exit 2; fi
[[ "$OSTYPE" == darwin* ]] || { echo '当前账户安装脚本仅支持 macOS。'; exit 1; }
python_bin="$(command -v python3)" || { echo '请先安装 Python 3.10 或更高版本。'; exit 1; }
"$python_bin" -B -c 'import sys; sys.exit(sys.version_info < (3,10))' || {
    echo '需要 Python 3.10 或更高版本。'
    exit 1
}
if [[ "${1:-}" == --check ]]; then
    exec "$python_bin" -ISB gate.py check
fi
"$python_bin" -ISB install_guard.py
echo '天天基金红包助手已启动 http://127.0.0.1:18373/'
echo '已有有效授权时可直接刷新数据。如看板提示授权，请在官方页面按提示完成。'
if [[ "${1:-}" != --no-open ]]; then /usr/bin/open 'http://127.0.0.1:18373/'; fi
