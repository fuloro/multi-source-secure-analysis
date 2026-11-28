# 三主机部署与验收

三个角色使用同一版代码。A 运行机构 A 的上传服务和 P0，B 运行机构 B 的上传服务和 P1，C 运行分析网页、账号数据库、判定结果恢复服务和 P2。每个机构的浏览器直接向本机构提交文件。每方公开容量由批次模板固定为 4、8 或 16；Join 为容量平方个槽位预留空间，各槽位的内容和有效位保持秘密，只有业务条件的一个布尔值被恢复。

## 1. 准备三台主机

在三台设备解压同一份部署包，在解压目录执行以下命令。使用 Ubuntu 22.04、Python 3.11、SPU 0.9.5 和 CPU。已有项目虚拟环境的组员可直接激活；新环境可用项目已使用的 uv 创建。系统需要 OpenSSL 和 libgomp1。

```bash
uv venv --seed --python 3.11 ~/secrecy-project/.venv311
source ~/secrecy-project/.venv311/bin/activate
python -m pip install -r backend/groupby/requirements-py311-tested.txt -r backend/console/requirements.txt
python -m pip check
```

第一行只用于新环境。交付压缩包附带编译后的网页。如从源码检出，在 C 的 `frontend/console` 目录运行 `npm ci` 与 `npm run build`。三台设备使用相互可路由、浏览器可达的固定 IPv4 地址。使用 Windows/WSL 时先确认其他电脑可以访问 Linux 服务的地址；只在本机可用的 localhost 转发不能用于跨电脑部署。

## 2. 签发与分发

在可信的准备机生成全新目录。把下面三个示例地址依次换成 A、B、C 的实际地址：

```bash
python -m backend.console.cluster ~/secrecy-roles 192.168.10.11 192.168.10.12 192.168.10.13
```

使用团队已有的安全文件传输渠道，分别将 p0、p1、p2 目录交给对应主机，放在该用户的 `~/secrecy-roles/` 下。只给浏览器导入本次签发的公共 `ca.crt` 为可信根。私钥仅给所属主机，文件权限 600。角色包内含每台机器的地址、端口、私钥与证书，保存于 Linux 用户目录。证书绑定 IPv4，有效期一年；地址变动或证书轮换时重新签发并一起切换三台机器。离线生成的 CA 签名私钥随临时目录清理。

| 目的主机 | 浏览器访问 | 其他计算主机访问 |
|---|---|---|
| A | HTTPS 9021，直接上传 A 的文件 | TCP 19300（控制与份额）、19270（SPU） |
| B | HTTPS 9022，直接上传 B 的文件 | TCP 19301、19271 |
| C | HTTPS 9020，登录及检验 | TCP 19302、19272 |

在团队私网按表放行所需来源。SPU 端口在执行检验时监听。控制接口检查证书身份和角色权限，SPU/BRPC 使用双向 TLS 及项目 CA。完整通信验收要执行一次真实检验。

## 3. 启动、检查、停止

使用对应主机的终端，在部署包根目录运行其中一行，保持终端开启：

```bash
# A
python -B -m backend.console.start --config ~/secrecy-roles/p0/config.json
# B
python -B -m backend.console.start --config ~/secrecy-roles/p1/config.json
# C
python -B -m backend.console.start --config ~/secrecy-roles/p2/config.json
```

三个角色启动后，每台机器另开终端，在同一个虚拟环境运行下列检查，并将 p0 换成本机编号：

```bash
python -m backend.console.probe ~/secrecy-roles/p0/config.json
```

三个编号都应报“就绪”。浏览器访问 C 的 HTTPS 地址，例如 `https://192.168.10.13:9020`。三个预置业务账号首次初始化的密码会打印在 C 的终端；沿用现有 C 数据库会使用已有密码。C 默认使用 `~/.local/state/secrecy-console`，可在首次启动前设置 `CONSOLE_STATE` 指定另一个独立目录。

首次启用邀请注册时，在 C 的终端创建管理员。参见[管理员操作说明](ADMIN.md)和[新用户使用说明](../../frontend/console/ACCOUNTS.md)。

在每台主机按 Ctrl+C 停止。节点内存保存当前输入份额。重启、部分上传或检验中断后，让三台主机恢复在线，两家机构重新分发文件，再提交一次检验。账号、批次和历史结果保存在 C 上；旧版本的明细结果没有网页读取入口。

## 本机验收记录（2026-11-23）

三个角色通过不同回环 IP 启动，使用各自的证书和密钥。两套场景的 6 个边界判断符合预期。测试还覆盖 SQL 和 CSV 旧入口关闭、机构账号越权、上传凭证错用与重放、排队期间重复提交、无客户端证书、SPU 不信任对端证书、B 中断、部分份额送达，以及 B 重启后的重新分发与成功检验。Edge 使用三个独立会话验证了上传、按钮判断、切换分组或阈值清除结论和窄屏展示。

## 模板与容量验收（2026-11-25）

网页模板发布后以 SHA-256 摘要绑定版本和批次。机构上传凭证关联不可变批次，节点用上传版本及摘要对照双方份额；模板与份额不一致会拒绝执行。原有批次仍能解析预置 v1。网页流程和第三领域样例见 [操作说明](../../frontend/console/README.md)。

| 每方行数 | Join 槽位 | 通过次数 | 最慢一次 | 最高单节点工作进程 RSS |
|---|---:|---:|---:|---:|
| 8 | 64 | 20/20 | 5.348 秒 | 274.9 MiB |
| 16 | 256 | 20/20 | 5.869 秒 | 279.3 MiB |

测试环境为 WSL2、i7-14650HX、Python 3.11.18、SPU 0.9.5。每档按空表、满载、无匹配和高匹配四种输入各运行五次，逐次与明文谓词比较。每次都新起三个工作进程，计时包括启动、编译、BRPC/TLS 和 MPC 运行，取最慢节点的耗时。RSS 是单个工作进程的峰值。首次和后续各次耗时见 [逐次记录](capacity-report.json)。三台物理主机的网络耗时需现场测量。

在 WSL 项目环境执行 `python -B -m backend.console.benchmark --output /tmp/secrecy-capacity.json` 可独立复现。执行 `python -B -m backend.console.verify_web` 可验证网页 API、版本锁定、模板权限、映射与精度、旧场景和节点恢复。

## 4. 实机验收记录

用三个浏览器配置文件分别登录，依照 [演示步骤](../../frontend/console/README.md) 上传合成样例。复核医保的等号边界、消费均值的两侧阈值及空组。在检验期间停止 B，确认页面提示检验未完成；重启 B，重新上传，再运行应恢复。仅在测试批次做断线演示。

| 待组员填写 | A / P0 | B / P1 | C / P2 |
|---|---|---|---|
| 设备名称、系统与实际私网地址 | | | |
| 本机运行 probe 的结果 | | | |
| 检验批次号、预期／实际结论、恢复结果 | | | |

本机回环联调可用 `python -B -m backend.console.verify_web` 复现。它使用三份证书和三个独立服务入口、临时账号及模拟输入。真实三机验收记录留待另外两台主机到位后填写。
