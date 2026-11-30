# 本机协议与登记配置

本服务运行 V2.7 交换流程。代理和平台使用不同的本机端口。代理返回本次平台的协议、端口及路径前缀。模型、项目、账号、令牌、资源和坐标均用于本机测试。

## 角色和接口

| 条款 | 调用者与传输 | 现场可观察的行为 |
|---|---|---|
| 4.1 | 专业软件向代理 POST `/getTicket` | 已登记的软件与版本取得本次身份的票据及平台前缀。可启用委托授权和本地 CEC 登录流程。 |
| 4.2 | 已停用的代理 POST `/logout` | 返回 HTTP 410，已获准的其他会话保留。客户端正常退出无需发送此请求。 |
| 4.3 | 软件 GET `/resource/modelResources` | `upload` 分方向取导航树和按对象登记的元数据，支持指定包或关联软件。 |
| 4.4–4.6 | 软件 GET `/resource/pageBosByArea`、`/resource/pageBosByBot`、`/projectBoRelInfo/getProjectList` | 按工区、项目、对象类型和关键词分页联动查询。 |
| 4.7 | 软件 POST `/exchange/saveResourceList` | 每资源提交逗号分隔的已上传文件 ID。按授权类型、对象、元数据校验整批，返回转换日志数组。可在提交成功后中断回复以实测恢复。 |
| 4.8 | 软件 POST `/exchange/getResourceList` | 按类型 ID、对象、项目、包、来源、时间等查询。资源、源文件、转换日志、转换后文件具有独立标识。 |
| 4.9–4.10 | 软件 POST `/exchange/downloadResources`、`/exchange/getDownloadStatus` | 申请转换保存 resourceId/logId 关联，以日志 ID 裸数组查询 WAIT、PROCESS、SUCCESS 或 FAIL。批量查询结果可与请求顺序不同。每个日志的终态持久化。 |
| 4.11 | 软件 GET `/basic/sourceList` | 返回登记的来源软件 ID、编码、版本、显示名。 |
| 4.12 | 软件或协同接收方 GET `/exchange/downloadFile/{fileId}` | 返回完整字节、长度与文件名。协同接收方只能查看已成功转换的成果。使用直发模式的接收软件须先完成自己的下载转换。 |
| 4.13 | 软件 POST `/exchange/uploadFile` | multipart 的文件字段为 `fileContent`，成功返回文件 ID。 |
| 4.14.1–4.14.3 | 软件 POST `/exchange/getMultipartlargefile`、`/exchange/multipartUploadlargefile`、`/exchange/mergeChunkedfiles` | 任务保留总大小、分片大小、各片状态和合并结果。中断后继续剩余片；同编号不同内容、缺片和长度不符会被拒绝。使用 multipart 文件字段 `partData`。 |
| 4.15 | 软件 GET `/exchange/packageNameList` | 分页取得可见上传包。直发接收软件只列出发给其测试用户且转换已成功的包。 |
| 4.16–4.18 | 协同平台 GET `/user/generateVDBTicket`、`/exchange/searchAllPackageList`、`/exchange/getResourceListBySynergistic` | 先以模拟协同平台登录身份换票，再分页选择已完成的成果包和资源，用查询返回的 vdbFileId 经 4.12 独立下载。 |
| 4.19 | 软件 POST `/crs/getCrsListByPage` | 按 EPSG 编码或名称查 WKT1。地理与投影坐标分别保存。井头模型以显式经纬度作为控制点支持 EPSG:4326、32650 和 3857，转换后的文件重新验证。其他模型遇到未登记的跨坐标系转换时记录 FAIL。 |
| 4.20 | 软件向代理 POST `/decryptTicket` | 从本机签发的当前软件票据取得其测试登录名、软件编码和版本。 |
| 4.21–4.22 | GET `/softScenarioMapping/queryDatasetMapping`，POST `/softScenarioMapping/queryDataItems` | 按场景、软件和版本取已登记场景组，再按映射 ID 取得本地登记的 JSON 字段对应关系。LAS 与 SEG-Y 走原文件交换，单元测试读实际文件头、曲线或道样点。 |
| 4.23–4.24 | 协同平台 POST `/exchangeResource/oioToSoftware`、`/pushDataMsg/resourceList?pushDataBachId=…` | 发送指定场景的切片，按批次分别读每条资源的成功或失败及原因。4.23 的布尔回执与工区发布结果分开核验。 |
| 4.25–4.26 | 软件 POST `/user/getDeptTree`、`/basic/relatedSoftwareList` | 从测试组织与共有数据集选择直发目标。独立接收软件用自己的代理票据走 4.15、4.3、4.8、4.9、4.10、4.12。 |

## 可选择的本地配置

| 参数 | 验证内容 |
|---|---|
| `--profile standard` | 项目模型使用统计表已经确定的方向。默认开启。 |
| `--profile site-sample` | 井分层生产方模型允许八行合成层顶。资源为空工区、空对象归属。同一资源的全范围分页有重复，按包查询只有一条。下载模型可以转换该文件。项目端仍需检查自己的必填项。关联软件请求固定返回 HTTP 500。 |
| `--profile geoscope-catalog` | 采用手册实测的软件编码 `GeoScope`、版本 `4.0.1`，两个方向分别返回手册第 5 页的 23 组标准编码和名称。与上行使用同一份八行合成井分层文件，支持从冷启动登录、取票到双向目录读取及下载。 |
| `--software`、`--software-version` | 指定合成发送软件的精确登记，状态目录绑定该身份。模拟协同接收平台与测试接收软件使用独立会话。 |
| `--mapping-body array\|object` | 4.22 图示与参数表提供两种读法。默认仅接收裸数组；按部署选 `object` 时仅接收含 `mappingIds` 的对象。 |
| `--crs-parameters query\|body` | 默认选 4.19 参数表的 URL 参数方式；选择 `body` 时模拟其 JSON 调用示例。 |
| `--multipart-numbers integer\|string` | 对 4.14.1 的字节数采用所选类型。普通上传使用本机登记的十进制 4,000,000,000 字节上界；模拟分片允许较小测试文件验证断点和顺序。 |
| `--scene-batch`、`--wait-for-scene`、`--fail-scene-resource` | 场景协调方预先给出批次。选择资源可使其本次同步失败，并在 4.24 保留状态。4.23 采用请求示例中的字符串 dataSource 和 dtoList 数组。 |
| `--require-metadata` | 上传目录声明必填 `reviewRef` 字符串，提交资源时检查。 |
| `--strata-members main.json side.json` | 为井分层显式登记按顺序提交的两份文件。不同的文件 ID 由英文逗号连接；少件或次序不同会使整份资源被拒绝。协同接收方分别下载、逐件核对原始内容。默认登记为单文件。 |
| `--conversion-error` | 选择 V2.7 附录 5.2 的任一错误码，使转换循 WAIT、PROCESS、FAIL 完成，便于检查重开和用户诊断。 |

同一输入目录升级合成样本时，已签发的文件、日志和成果继续引用原字节。新样本使用新的文件标识和摘要。运行 `python -m unittest -v test_extended_protocol test_protocol` 可独立复现协议测试，完整工程验收见项目首页。

运行 `python -m unittest -v test_geoscope_catalog` 可复验 GeoScope 的冷启动、TLS 和双向目录。手册逐项给出 23 个编码和名称，并详细核查了井分层的井筒归属、结构化标志和空附加元数据。其余 22 项用于核对目录可见性，返回合成的 typeId、路径和对象容器。表类型标志按本机已登记的 JSON 标准模型赋值，其他条目采用文件类型占位。此配置只准备井分层字节样本。岩相项目统计表的 25 组继续使用 `standard` 独立验证。

本地场景仓库另存输入切片。A01 的 O 列已明确且推送方向开放时，4.22 返回原表的场景字段编码。例如井分层的场景顶深编码映射至 A02 的 MD。缺场景编码的可交换字段在本机注册时使用 `sim_src_` 前缀。4.23 从切片读取实际字节，执行字段映射、模型校验并保存输入与输出摘要，随后资源才可被软件发现；启用原件交换的 LAS 和 SEG-Y 逐字节保留。

## 数据转换及依据

| 文件及依据 | 交付时执行的规则 |
|---|---|
| VDB_1，A02《井头信息》L3 | 一行的井名、井筒名称仅一方有值时，将原字符串复制到另一方。缺键、null、空白字符串均视为缺值。两个独立名称都有值时分别保留。两方都缺或有非字符串时，转换失败。|
| VDB_3，A01 L27、K33–K34，A02《井分层》I7–I8 | 输出标准层顶测深 MD。收到 Top_MD 别名时转成 MD，同时有两键须数值一致。层级取界、系、统、组、段或亚段。MD 与 TVDSS 至少一项有值，两种参考深度保持独立。同单位的测深两端齐备时用 Bottom_MD 减 MD 计算缺失斜厚，垂深两端齐备时用 Bottom_TVD 减 TOP_TVD 计算缺失垂厚。与明示厚度冲突时留原件待核。|
| VDB_16，A02《时深关系》G6、H5:H6 | G6 将 TVDSS 列为必填。H5:H6 对 MD 与 TVDSS 的二选一描述与 G6 存在差异。当前接受含 TVDSS 的记录，单有 MD 的情况待登记方澄清。|
| VDB_4，A02《井斜数据》H18–H19 | 允许在有依据的本地登记中用米制投影井口 X、Y 分别加 DX、DY，计算缺失的测点坐标。要求井名、井筒名、投影坐标系和相对井口的位移基准全部匹配；已有坐标与算值冲突时留原件待核。没有确认基准时保留来件，坐标字段可空。|
| VDB_301、303、308 的 Index | 二期模型以 1、2、3……标记组。验证数值为正整数，VDB_301 的 double 声明允许 1.0。一个组内点的先后次序由原记录顺序保存。|
| VDB_17、314 空类型栏 | 单井相 Facies_Code、Description 采用 A01 第 159、160 行写明的字符串。深度域三维层位 Inline、Crossline、Survey_Name 缺少类型定义，出现非空值时转换返回 DataModelMappingMissError 并保留来源。深度域 Z 的单位冲突待确认。|

上述补全从场景材料、下载源文件或提交原件读入。触发转换时保存新文件和新标识，保留原始字节与摘要。可通过 `python -B -m unittest -v test_domain_conversions` 验证场景推送、文件下载、成果接收和模拟平台重开。

井斜默认登记仅适用于合成的 SYN-01 / SIDE-1 和其 EPSG:32650 米制井口。其他已确认的井口用 `--survey-origins <本机JSON文件>` 在新状态目录登记。该文件是本地模拟配置，登记保存在状态目录；显式传入空数组可测试缺少基准的情况。

```json
[{"wellName":"SYN-01","wellboreName":"SIDE-1","crs":"EPSG:32650","unit":"m","offsetReference":"wellhead","offsetReferenceEvidence":"synthetic model: VDB_4 wellhead E/N offsets in metres","x":501450.25,"y":3320410.75}]
```
