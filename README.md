# VDB 本地模拟服务

这个仓库提供可单独运行的 VDB 测试平台、工作站代理、协同场景和接收方。服务只监听本机回环地址，使用 SQLite 保存文件、批次、转换日志和回传结果。它供岩相古地理数据底座的桌面工作站、SDK 和测试构建联调使用。运行服务和生成样本需要 Python 3.10 以上，生成测试证书另需 OpenSSL。使用 Git for Windows 时可直接使用其附带的 OpenSSL。

## 复现从冷启动到双向授权目录

使用下列命令可新建一次独立联调记录。默认按中软手册中的 `GeoScope / 4.0.1` 登记运行。软件名区分大小写。两份目录的标准编码和中文名称各 23 项；现场样型提供一份合成井分层。

```sh
python -B handshake_flow.py --output ../vdb-work/geoscope-login-01
```

入口从未登录、未获代理授权的状态开始，使用合成账号与本地一次性验证码。隧道关闭时，本机 HTTP 代理仍可访问，取票返回 HTTP 200、业务码 1 和 `Credential not found`。业务端在送出证书前关闭连接。隧道开启后，先向代理 `/save` 写入模拟授权，再以准确的软件名和版本调用 `/getTicket`。客户端核对返回的 HTTPS 前缀、受信证书与 IP SAN，分别查询下载和上传目录。输出目录中的 `handshake.json` 记录每步观测及拒绝结果。密码、验证码、访问票据和 TLS 私钥只用于本机临时测试。

`--profile standard` 选择岩相项目的合成登记。`--tls-mode chain` 验证海油手册中的根证书与下级 CA 配置。中软实测样型默认采用自签证书。CEC 的账号、短信和隧道开关由本机测试服务模拟，TLS 握手使用实际套接字和证书校验。厂商 VPN 报文、Windows 虚拟网卡路由和运营商短信属于真实客户端的运行环境。

## 单独启动业务服务

在本仓库目录执行以下命令。服务持续运行直到按 Ctrl+C，启动时会打印代理端口和业务前缀。

```sh
python -B server.py --state ../vdb-work/platform
```

初始登记为 `paleo-vdb-fixture / 1.0.0`，代理为 `http://127.0.0.1:19876/getTicket`，业务前缀为 `http://127.0.0.1:19877/vdb/sim`。正常客户端向代理提交软件编码和版本，使用返回的完整前缀和 Ticket 查询平台。设置 `--port 0 --helper-port 0` 可分配两个空闲端口。再次使用同一状态目录会保留数据；票据随服务重启重新签发。不同的模型配置使用不同状态目录。

| 本地操作 | 启动参数或入口 | 可核对的结果 |
|---|---|---|
| 从尚未发布的场景开始 | `--wait-for-scene` | §4.21–4.24 查映射、推送、查批次结果，工作站再发现已发布的资源 |
| 仿真 CEC 登录与隧道 | `--simulate-cec` | 账密、一次性验证码、隧道开关、向代理下发本地授权；断开后业务访问受阻 |
| 单独验证代理接收委托凭据 | `--wait-for-grant` | 初始取票提示缺少凭据，配套的本地授权经 /save 到达后才能取票 |
| 复现中软联调的井分层特征 | `--profile site-sample` | 8 条合成层顶、井筒与层底缺失、重复分页记录、关联软件接口 HTTP 500 |
| 观察应答丢失后的处理 | `--lose-first-submit-reply` | 平台已经接收的提交可从持久记录核对，避免重复发布 |
| 协同接收与专业软件直发 | 协同接收方会话，或单独的专业软件接收会话 | 按接收者自己的可见包、资源、文件引用重新下载，复核字段或原件摘要 |

CEC 的本机控制接口使用独立的 `/local-cec/` 前缀。示范登录名与测试口令见 `local_access.py`；验证码只投递到所选状态目录的 `local-cec-sms.json`。完整的登录、断开和恢复示例见 `test_local_access.py`。VDB 正式报文定义与这组仿真控制分开维护。

## 合成数据与文档边界

### 浏览器管理界面

在已安装的数据底座中打开工区，选择“本地 VDB → 在浏览器中打开 VDB 管理界面”。网页与工作站连接同一平台实例。单独运行模拟器时，在仓库目录执行以下命令。输出中的 `adminUrl` 是本次浏览器入口。

```sh
python -B open_window.py --web-admin --open-browser --directory "../vdb-work/web-workstation"
```

1. 在“数据组目录”搜索组名或编码，打开详情查看项目表字段、样本和当前场景推送、软件下载、软件上传权限。标准模拟登记有 25 组、178 项，三个方向分别开放 18、21、19 组。
2. 选择有推送权限的样本，提交后在“推送记录”查看资源回执。以网页入口创建的全新平台会等待首次场景推送；再次打开同一状态目录会保留此前已发布的资源。现有模拟场景使用一个登记批次，同一资源重复推送会更新该资源在批次中的状态。
3. 在正式底座工作站中发现资源，按工区登记完成接收、井筒归属确认和解析。重开工区可检查持久化对象。选择其修订，在“成果回传”中发送给协同接收方。
4. 在网页“回传成果”刷新并打开成果。页内核对会以接收方身份下载文件，显示文件名、大小、格式检查和 SHA-256。可与同组样本或已知摘要比较，也可下载原件独立核实。编辑或坐标转换过的成果宜与该次发送的文件摘要比较。

浏览器管理地址只监听本机。网页操作由本机服务向既有 VDB 协议接口提交，浏览器无需持有 VDB 票据。业务 API 使用本机 CEC 模拟会话和受信的 HTTPS。状态目录和代码可分别位于不同磁盘。

在已经构建两端的开发环境中运行 `python -B web_roundtrip.py --driver "<构建目录>/vdb_site_sample_tests.exe" --agent "<安装目录>/paleo_vdb_local_agent.exe" --output "<新的验收目录>"`，可复验网页管理接口发起的井头样本推送、正式底座解析、工区重开、成果回传与独立接收方读回。网页手动推送后，使用相同命令并追加 `--after-browser-push --state "<状态目录>" --admin-url "<adminUrl>"`，可在当前实例完成余下环节。

以下两条命令分别生成全量样本，及运行协议验收。每次指定新输出目录，可以并排保留多次结果。

```sh
python -B field_samples.py --output ../vdb-work/samples-01
python -B protocol_evidence.py --output ../vdb-work/protocol-01
```

统计表“Data_service（数据底座）”第 4–181 行共 25 个数据组、178 个数据项。生成结果保留原表行号、字段名、取值、单位、适用方向和验证位置。原始二进制样本位于 `inputs/`，本地对象和交换绑定另附样本。已开放的 19 张 JSON 模型表共 340 个标准键，交换标准给出 335 个键的类型，项目表补充 2 个字符串类型。VDB_314 的 3 个键缺少类型定义，收到非空值时保留待核对。所有样本均为合成数据。[逐组规则与附件位置](WORKBOOK_RULES.md)

| 输出 | 用途 |
|---|---|
| `field-samples.json`、`逐字段样本覆盖.csv` | 按统计表原行查 178 项的具名样值 |
| `standard-field-samples.json` | 核对各 JSON 标准键的值和来源 |
| `pending-fields-and-directions.json` | 查看缺少登记、未确认的格式或方向、类型和单位差异 |
| `protocol.csv`、`tests.log`、`summary.json` | 基于服务端实际收到的 HTTP 请求，逐项核对 §4.1–4.26 及三步分片；§4.2 按停用项验证拒绝 |

持有受控工作簿时可以直接复核原表。运行库不依赖 Excel、原始附件或工作区绝对路径。

```sh
python -B verify_workbooks.py "<岩相古地理-VDB数据项表-V1.xlsx>" "<VDB二期数据交换标准格式_V2.3-20260918.xlsx>"
```

在完成下文的全组收发后，可在同一命令中追加 `--protocol "<专业软件接入VDB接口开发文档_V2.7.pdf>" --acceptance ../vdb-work/groups-01 --review-output ../vdb-work/review-fields-01`，导出逐项审阅、模型字段和待确认清单。下列命令把相同的缺字段、错类型和边界值文件分别交给平台及底座的原生解析器，并逐例记录两端判断。

```sh
python -B field_rule_matrix.py --native-batch "<build>/vdb_codec_tests.exe" --output ../vdb-work/field-rules-01
```

结构化成果按登记模型写 UTF-8 JSON 文件。测井曲线与三维地震体传 LAS、SEG-Y 原件。场景推送、软件下载、软件上传分别按统计表 H/I/J 三列判定。未取得独立登记的组在本地建立样本并验证限制。GeoScope 风格的井分层样本使用虚构的井名、层名和深度，验证“来源软件转换成功、岩相分层模型缺字段”的实际差异。

## HTTPS 与协议约定

各条款的调用方、请求形状、分页与验证方式列在[协议对照表](PROTOCOL.md)。具有明确文件成员清单的合成井分层配置可用 `--strata-members main.json side.json` 启动，测试覆盖缺件、顺序错误及接收方逐件读回。

生成的证书仅用于本机，使用独立状态目录保存。开发自签配置使用 `--mode self-signed`；模拟根证书、签发 CA 和服务证书使用 `--mode chain`。把 `trust.crt` 配置到客户端，采用两级信任链的底座另指定 `issuer.crt`。

```sh
python -B local_tls.py ../vdb-work/certs --mode chain
python -B server.py --state ../vdb-work/https-platform --tls-cert ../vdb-work/certs/server.pem --tls-key ../vdb-work/certs/server.key
```

§4.14 使用取得任务、上传各片、合并三次 POST；模拟转换可用小文件覆盖全部分片步骤，底座的大文件测试另外跨越 4 GiB 边界。§4.19 默认用查询参数，`--crs-parameters body` 选择文档另一示例。§4.22 默认采用裸数组，`--mapping-body object` 选择参数表包装。§4.23 模拟登记使用字符串数据来源、资源数组；场景批次、软件上传包和转换日志分别记录。协议中未定的映射保留在待确认清单。

## 用正式底座验收

在 Data_service 的 VDB 测试构建中设置 CMake 参数 `PDS_VDB_SIMULATOR_ROOT` 为本仓库的绝对路径。沿用底座仓库现有的 Qt、编译器和原生依赖配置。以下命令在已配置的开发终端运行，程序路径按构建目录替换；Windows 的原生程序使用 `.exe` 后缀。

```sh
python -B all_groups.py --driver "<build>/vdb_group_acceptance.exe" --agent "<build>/paleo_vdb_local_agent.exe" --output ../vdb-work/groups-01
python -B acceptance.py --driver "<build>/vdb_simulator_e2e.exe" --agent "<build>/paleo_vdb_local_agent.exe" --helper-port 0 --port 0 --output ../vdb-work/side-01
python -B "../Data_service/tests/vdb_site_sample.py" --simulator . --driver "<build>/vdb_site_sample_tests.exe" --agent "<build>/paleo_vdb_local_agent.exe" --output ../vdb-work/review-01
python -B open_window.py --build "<build>" --directory ../vdb-work/desktop --helper-port 0 --port 0
```

全组验收先走完整的模拟 CEC 登录、代理与 HTTPS 握手，再使用同一平台运行场景发起、方向授权、18 组场景推送、21 组解析入库和工区重开、19 组独立接收方读回。`helper-bootstrap.json` 留存握手证据，逐组验收表记录业务结果。侧钻用例先冻结成果 A，再编辑本地版本 B，接收端应读到 A。缺字段用例使用隔离工区保存待核对原件，停掉平台后重开底座，校验原始字节、8 行层顶以及业务与发送队列均未误发布。

桌面入口 `open_window.py` 默认为完整握手，首次运行在新目录生成自签证书和 `handshake.json`，随后启动正式工作站。`--project` 可打开已有工区，重开已授权的模拟服务会复用当前会话。原有预授权 HTTP 演示可通过 `--quick-demo` 在其独立目录使用。

从数据底座主程序接入时，安装包依据 `desktop-runtime.json` 携带所需平台模块。宿主可用以下入口启动本机模拟服务。状态目录选择用户可写的独立目录，端口设为 0 时首次自动分配。多窗口会复用同一服务和证书，重开前再次核查双方目录权限。

```sh
python -B open_window.py --session-only --directory "<用户状态目录>" --helper-port 0 --port 0
```

启动成功后，标准输出返回包含 `protocolVersion`（1）、`helperPort`、`apiPort`、`base`、`instanceId` 和 `trustAnchor` 的 JSON。账户、验证码与票据仅在模拟服务和本机代理之间使用。宿主自行打开用户选择的工区。设置 `PALEO_VDB_SIM_OPENSSL` 可为受限启动环境指定已安装的 OpenSSL 可执行文件绝对路径。

本地验收证明底座与这些模拟模型和报文的兼容性。实际软件登记、现场项目与井筒授权、接收人以及生产系统签收，仍由目标环境确认。
