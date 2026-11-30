# VDB 本地模拟服务

这个仓库提供可单独运行的 VDB 测试平台、工作站代理、协同场景和接收方。服务只监听本机回环地址，使用 SQLite 保存文件、批次、转换日志和回传结果。它供岩相古地理数据底座的桌面工作站、SDK 和测试构建联调使用。运行服务和生成样本需要 Python 3.10 以上，生成测试证书另需 OpenSSL。使用 Git for Windows 时可直接使用其附带的 OpenSSL。

## 第一次运行

在本仓库目录执行以下命令。服务持续运行直到按 Ctrl+C，启动时会打印代理端口和业务前缀。

```sh
python -B server.py --state ../vdb-work/platform
```

初始登记为 `paleo-vdb-fixture / 1.0.0`，代理为 `http://127.0.0.1:19876/getTicket`，业务前缀为 `http://127.0.0.1:19877/vdb/sim`。正常客户端向代理提交软件编码和版本，使用返回的完整前缀和 Ticket 查询平台。设置 `--port 0 --helper-port 0` 可分配两个空闲端口。再次使用同一状态目录会保留数据；票据随服务重启重新签发。不同的模型配置使用不同状态目录。

| 本地操作 | 启动参数或入口 | 可核对的结果 |
|---|---|---|
| 从尚未发布的场景开始 | `--wait-for-scene` | §4.21–4.24 查映射、推送、查批次结果，工作站再发现已发布的资源 |
| 仿真 CEC 登录与隧道 | `--simulate-cec` | 账密、一次性验证码、隧道开关、向代理下发本地授权；断开后业务访问受阻 |
| 按手册模拟向代理下发测试凭据 | `--wait-for-grant` | 初始取票提示缺少凭据，配套的本地授权经 /save 到达后才能取票；全组验收自动执行 |
| 复现中软联调的井分层特征 | `--profile site-sample` | 8 条合成层顶、井筒与层底缺失、重复分页记录、关联软件接口 HTTP 500 |
| 观察应答丢失后的处理 | `--lose-first-submit-reply` | 平台已经接收的提交可从持久记录核对，避免重复发布 |
| 协同接收与专业软件直发 | 协同接收方会话，或单独的专业软件接收会话 | 按接收者自己的可见包、资源、文件引用重新下载，复核字段或原件摘要 |

CEC 的本机控制接口使用独立的 `/local-cec/` 前缀。示范登录名与测试口令见 `local_access.py`；验证码只投递到所选状态目录的 `local-cec-sms.json`。完整的登录、断开和恢复示例见 `test_local_access.py`。VDB 正式报文定义与这组仿真控制分开维护。

## 合成数据与文档边界

以下两条命令分别生成全量样本，及运行协议验收。每次指定新输出目录，可以并排保留多次结果。

```sh
python -B field_samples.py --output ../vdb-work/samples-01
python -B protocol_evidence.py --output ../vdb-work/protocol-01
```

统计表“Data_service（数据底座）”第 4–181 行共 25 个数据组、178 个数据项。生成结果保留原表行号、字段名、取值、单位、适用方向和该值的验证位置。原始二进制样本可在 `inputs/` 中直接检查。另有本地对象和交换绑定样本。已开放的 19 张 JSON 数据集模型表共 340 个标准键，其中 337 个可构造有类型的线路值。3 个缺少类型定义的键仅作为本地候选。所有井、井筒、深度、坐标、文件和编号均为合成样本。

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

全组验收从场景发起和授权查询开始，核对 18 组场景推送、21 组解析入库和工区重开、19 组独立接收方读回。运行结果包括逐组验收表、工作站读回、冻结版本、接收文件及其比对证据。侧钻用例先冻结成果 A，再编辑本地版本 B，接收端应读到 A。缺字段用例使用隔离工区保存待核对原件，停掉平台后重开底座，校验原始字节、8 行层顶以及业务与发送队列均未误发布。桌面入口可使用 `--project` 打开已有工区。

本地验收证明底座与这些模拟模型和报文的兼容性。实际软件登记、现场项目与井筒授权、接收人以及生产系统签收，仍由目标环境确认。
