# Windows 上打开天天基金红包助手

[返回首页](../README.md) · [隔离和恢复](隔离验证和恢复.md)

解压到本机普通文件夹。可以直接打开，也可以用任意支持本机执行的智能体打开能看到 `README.md`、`demo.cmd` 和 `install.cmd` 的那一层。选择本地执行，用自己的 Windows 账户运行。下面的命令适用于项目目录下的 PowerShell。

**Windows 账户模式处于预览阶段，尚未完成 Windows 实机验收。** 推荐先试离线演示。遇到安全提示或设备策略限制时先停止，保留系统防护。

## 先看演示

需要 Python 3.10 或更高版本。双击 `demo.cmd`，或在 PowerShell 执行以下命令。

```powershell
.\demo.cmd
```

浏览器会打开[离线演示](http://127.0.0.1:18372/)。所有持仓和交易均为虚构。关闭命令窗口或按 Ctrl+C 停止。演示不依赖天天基金组件，不设置登录启动。

## 交给本机智能体检查

可以复制下面这段话。

> 请在我的 Windows 电脑本地检查这个目录的天天基金红包助手。先按 docs/windows.md 做离线验证，再执行 .\install.cmd --check。仅报告系统兼容性、检查是否通过和缺少的组件。不要安装、升级、注册启动项、登录或访问我的账户，不要在聊天里展示用户名、路径、凭证或账户数据。

账户模式面向 Windows 10/11 x64 和标准 64 位 CPython 3.10+。使用 [Python 官方发行版](https://www.python.org/downloads/windows/)，保留标准库和 `pythonw.exe`。以下命令中，若没有 `py`，可以把 `py -3` 换成 `python`。

```powershell
py -3 -B -m unittest discover -s tests -p "test_windows.py" -v
.\install.cmd --check
```

1. 第一个命令使用虚构数据。确认 `test_windows_appcontainer_and_dpapi` 显示 `ok`。它用测试文字检查当前用户的加解密功能，并检查隔离进程能否读取未获授权的测试文件。单独的 Node.js 转发测试在缺少 Node.js 时会跳过。
2. 第二个命令在临时目录校验隔离、读写权限、官方入口、运行文件及[四个业务包](../README.md)。它不注册启动项，不请求授权，不查询账户。若依赖缺失或指纹不同，先核实具体版本和来源。任何安装、重新安装或升级都要先向使用者报告变化及风险，再等待对该版本的明确同意。
3. 隔离测试失败、被跳过或依赖检查失败时请停在演示模式。不要通过修改校验值、关闭安全功能或用管理员权限运行来跳过检查。

## 检查通过后选择启动方式

**临时运行**时请执行以下命令，按 Ctrl+C 退出。

```powershell
py -3 -B server.py --live --open
```

**希望登录电脑后自动启动**时，先关闭临时服务，再双击 `install.cmd`。也可以让本机助手执行下列两条命令。第二条只检查进程是否可用。

```powershell
.\install.cmd --no-open
curl.exe -q --noproxy "*" -fsS --max-time 3 http://127.0.0.1:18373/health
```

看到 `fundday-live` 后，在本机浏览器打开[账户看板](http://127.0.0.1:18373/)。需要授权时本人在天天基金官方页面操作。不要把授权链接、二维码或截图发送给助手。检查成功仅代表服务在运行，授权和同步结果请在看板内确认。

| 操作 | 命令 |
| --- | --- |
| 暂停已安装的服务，下次登录仍会启动 | `.\install.cmd --stop` |
| 停用登录启动并停止已安装的服务 | `.\install.cmd --disable` |

两条命令均保留本地记录。临时服务由启动它的命令窗口控制。两种启动方式共用端口 18373，请勿同时运行。

## 文件和权限

- 看板安装在 `%LOCALAPPDATA%\FundDayOpen\app`。登录启动仅使用当前用户注册表 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 下的 `FundDayOpen` 值。企业策略可能限制[登录启动项](https://learn.microsoft.com/en-us/windows/win32/setupapi/run-and-runonce-registry-keys)。
- 账户数据保存在 `%LOCALAPPDATA%\FundDayOpen\state\account.sqlite3`。数据库没有单独加密。官方授权记录在本机使用 [Windows DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) 保护。不要分享数据目录、备份或诊断文件。
- ZIP 不包含第三方运行环境。账户模式运行时会临时复制本机的 Python 标准库、运行文件和已核验的官方 CLI，分别提供给两个 [AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/implementing-an-appcontainer) 进程。需要额外的本地磁盘空间。正常退出时清理这些临时副本，强制结束或断电可能留下临时文件。
- 默认入口是 `%LOCALAPPDATA%\TTFund\ttskill-base\bin\ttskill.cmd`。核验官方默认入口后，隔离进程通过经校验的 Node 和 JavaScript 副本运行相同命令。项目不执行自定义启动器，也不覆盖已有入口。
- 本版核对的 Windows x64 基础包为 [ttskill 0.1.2 官方清单](https://skills.tiantianfunds.com/ttskill/packages/base/0.1.2/win32/x64/ttskill-base-win32-x64-0.1.2.manifest.json) 对应的 ZIP，SHA-256 为 `7dffa6d3b6e3883a34091d5dab85e29a80119a96647bf1c432d63ccbb96a1db7`。逐文件指纹见 [vendor-win.json](../guard/vendor-win.json)。下载与安装请先核对[天天基金官方指南](https://skills.tiantianfunds.com/ttfund-skills/ttfund-skill-cli-install.md)。
