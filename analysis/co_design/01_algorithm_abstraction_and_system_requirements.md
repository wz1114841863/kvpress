# Predictor-driven Sparse KV Cache：算法抽象与系统需求定义

初次调查：2026-11-13；设计复核与修订：2026-11-16；Phase 2阶段进展复核：2026-11-18；基线验收规则与helper接入规划修订：2026-11-23；Paged局部规则、Triton实现与状态收口、冻结后职责/KEEP交接审查：2026-11-24；4096步长Decode结果复核：2026-11-25。研究主线：System-Hardware Co-design Architecture Exploration（此前称Phase II）。
本主线内 **Phase 1 = Algorithm Abstraction & System Requirements**，
**Phase 2 = Software Reference & GPU Baseline**；历史Phase I指R1—R6/H1—H4，不能与新Phase 1混用。
**当前状态：§9/§10记录最小闭环和本地两条Gather基线；§11已完成远程192-token复验及真实4k/16k快照基线。§12三路径的4步与4k/16k各128步实验已完成，2340项GPU正确性检查通过；直接PyTorch持久更新在已测8/32/128步未回本。完整Phase 2、部署收益、derived迁移与RTL仍未验收或未开展。**
§13已完成CPU/上传/筛选/拼接/Attention分项诊断：最慢的高保留层17主要受CPU历史集合与位置处理影响，780步插桩/普通路径精确对应；当时只提出最小优化方案。
2026-11-17阶段汇总见§7.6：保留§13停止点的状态，并按§18更新当前验收；已形成声明合同内的公平比较，完整瓶颈与硬件机会仍待完成。
随后用户授权逐步调整GPU实现：§14首步CPU位置/集合Tensor化及远程复测已完成，原GPU复制不变，高保留层持续费用明显下降但仍未回本。
§15直接写出候选已完成74项CPU检查及独立远程复测：正确性通过、逻辑复制减少，但全部已测配对前缀更慢；当前持久性能配置保留Tensor元数据＋concat。
§16落实统一计费合同、Paged Consumer调查和257步生命周期验收；§17整页cold＋有界tail候选通过111项CPU检查及5835项五路径GPU数值检查，前128条新生KV的3072条head/record链通过；该轮只做功能验证。
随后§18独立测量已全部结束并复核：相关CPU检查137项，4步/257步分别60/3855项GPU检查通过；257步60个独立峰值窗口释放自洽。真实4k单请求三层中，所有已测Sparse前缀均慢于Full-KV，Paged主要改善私有显存而未实现时间回本。**GPU软件基线已在这一范围建立**；Phase 2剩余工作是瓶颈分析、必要优化与硬件机会判断，不再将“基线未建立”作为阶段结论。
§19已完成同一4k/257轨迹Paged诊断，144项CPU检查及12＋771项真实插桩/普通/独立raw检查通过；CPU生命周期处理与tail多小操作提交显著，FA不是观察到的主要Host开销。最小优化仅提出，原基线保持，尚无优化后收益。
随后用户授权§20首轮CPU冗余优化：仅合并重复归约、复用已知计数并去掉严格可推导的重复检查；必要输入/生命周期校验保留，Consumer和tail GPU操作不混改。结果以§20实际验证为准，不覆盖原基线。
§20现已完成：161项CPU检查和12＋771项真实对照通过；同轮257步新版本29/30配对更快，三层同组耗时下降中位约3.97%/3.97%/3.15%，短输出不保证改善。plan下降、validate及初始化未受益，GPU操作/字节账/显存不变；保留有限正收益版本并结束本轮，不自动继续微调。
§21据此分析剩余瓶颈与软硬件职责：已具备条件性架构可行性探索的输入，不必先把GPU软件优化到上限；尚未证明硬件必要、未冻结布局/微架构、未进入RTL。本节只读既有结果并做设计推断，没有新实验。
§22按用户授权完成工作包A：执行/安全/诊断职责调查和Consumer输入就绪测量，86项CPU及234项真实FA数值检查通过。
在原4k/257轨迹的30个选点，metadata-ready连续/Paged varlen调用约98—104µs，Full kvcache约47—48µs，配对消费差额均为负；
这是当前API/布局的热调用诊断，非纯kernel或全生命周期。优先讨论补一个已有kvcache入口的Sparse控制以分离入口差异，暂不自动进入B或RTL。
随后用户授权的§22.7同入口对照已完成：88项CPU和234项新FA检查通过。Full与Paged均用kvcache后，
prepared的30点配对消费余量转为正约8.6—18.8µs，同轮Paged varlen仍更慢；此前大额负余量主要受入口实现/调度差异影响。
wrapper包含准备时只余约−1.4—7.3µs，层17四点中位数为负；仍未证明完整更新回本，继续停在A，不自动启动B。
随后用户授权§23工作包B：NativeBatchPagedKV及四路径共同计费已实现，114项相关CPU检查通过；
48＋3084项真实GPU检查及36＋48个显存窗口已复核。批量路径相对同轮原Paged约快3.6—3.9倍，但仍慢于Index和Full；
峰值比原Paged多约3.2—3.4MiB，仍低于Full。声明合同内比较通过，已测范围无时间回本；B首版有界完成，不继续优化或进入C/RTL。
随后用户授权§24工作包C：同任务专用执行器的离线条件预算已完成，保留B初始化、任务/软件策略与Consumer，未继续优化GPU。
已给出逐trial时间上限、真实任务读写量、非零软件/交接参数的敏感性及buffer/接口成本；257步存在条件可行区域，保留B初始化的4步不能胜Full。
当前结论为条件继续：实际保留费用、提交/可见性及可兑现带宽仍Unknown，未证明硬件收益或批准进入RTL/冻结微架构。
随后§25按用户授权补充B的完整257步分项：147项CPU检查、24＋1542项新raw数值检查及对应Frozen B精确对照通过。
普通Batch仍约为同轮Full的6.8—6.9倍；主要Host调用组为局部KV计划/状态与整理，CPU task约30µs/步。
完整Decode trace确认Full每步5个kernel，Batch每步42个kernel＋2次小复制；Attention设备活动减少，但额外索引/整理/状态活动更多。
当前实现归因已有完整轨迹证据，未来引擎路径的保留费用/交接与收益仍Unknown；未优化GPU或进入RTL。
2026-11-23按用户确认采用Drive讨论第十五节：§7.6补充五项Qualified GPU Baseline验收、机制/系统两种公平性和有限停止条件。
当时已有GPU功能/诊断基线及合同内公平比较继续有效，竞争性验收记为**Competitive Baseline Pending**；当前有界冻结结论见§7.6及§27.10，不以必须胜Full或优化至GPU极限为门槛。
§27第一步形成标量规则与CPU参考；第二步接入三个Triton kernel；第三步清理无用索引状态并验证Attention交接。§27.9已取回复核三路径完整测量：Local在257步相对原Batch约快2.66—2.69倍，但仍耗时约为Full的2.60倍；私有峰值更低，已测前缀无时间回本。首次JIT隔离、声明合同内公平比较通过；分项诊断的扰动及旧解析器遗漏CUDA Driver归属已明确记录。
§26记录“KVzap选择＋Head-contiguous＋FastKVzip CUDA追加helper”的调查、接入和独立实验。§26.11已取回复核GPU6结果：同布局helper相对Torch累计wall减少约26.5%—29.4%，但系统对照中helper仍约为同轮Full的6.33—7.16倍；无时间回本，高保留层峰值仍超过Full。没有该候选的分项Profiler，不把源码复制账直接当时间归因。
**当前工作（2026-11-24）：** §27.10冻结基线和helper独立结果保留；§29固定上下文C/D有界验证已完成，未建立稳定时间回本。用户随后授权§30单步CUDA Graph提交验证：同固定输入/设备位置接口下比较Full与Sparse的普通提交/Graph，并保留原Full和当前设备KEEP路径。只改必要输入与提交接口，不改KVzap选择、局部更新规则或Attention算法，不进入RTL。实现、功能与测量进度以§30的明确状态为准，Graph收益尚未验证。
§11.7补充Packing、Full-KV及复用回本的解释；§11.8保留当时仅修订记录与计划的建议。
随后用户授权执行该建议：§12记录新增持久更新参考、不同Decode长度的实验协议与远程任务状态；旧节停止点保留为历史，不限制本次授权。
首次调查读取源码/官方接口及本地、远程既有制品，并在CPU上提取真实集合示例；本次复核修正快照前驱链与回收条件，
登记stream风险及远程访问限制。§8区分首次证据、复核结果与仍缺的运行验证。
2026-11-16按用户确认收窄兼容性：成熟KEEP不撤销、DROP不复活；官方fixed-budget仅保留作对照，
任意REPLACE不再是首版能力。FastKVzip-derived任务精度由其他对话验证，本项目只引用其明确结论。
Phase 2执行顺序确定为KVzap最小软件闭环→KVzap GPU基线；derived后置为迁移与兼容性验证，不是启动前提。
Phase 1当时没有实现Adapter/参考或运行模型；随后用户授权了§9的有界功能/数值验证，不能将两轮范围混淆。
下文“首版”为共同设计范围，已实现/实际验证的子集以§9—§18的明确状态为准；二进制接口和微架构未冻结。

本文逐项使用以下三种状态；同一主题的证据和建议分开标记：

| 状态 | 含义与证据边界 |
|---|---|
| **Verified** | 原论文、当前代码/官方接口可直接核查，或已有指定范围的实验/模型结果。正文注明来源；论文提出/报告的内容不等于本项目复现，代码能力、模型估计与实验通过不互相替代 |
| **Proposed** | 本阶段提出的抽象、职责、首版范围或验证要求；文档写成不等于功能已经实现 |
| **Unknown** | 当前尚无足够证据的问题，包括未选定的实现、未验证的适配和未测收益；不按零成本处理 |

**Verified（历史证据）：** [项目总览](../project_overview_20261111.md)、算法R1—R6及硬件H1—H4
继续保存Phase I结果。约2.96×是指定Qwen3-8B/45条predictor-only trace的逻辑压缩；
129.52×是旧RD1＋WCG1控制投影的cell-area比。二者均不能作为本阶段系统收益。
旧RTL部分路径已有功能证据，完整持续执行、数值连接、存储成本和时序仍有缺口。

## 1. Research Scope

### 1.1 研究目标与适用范围

**Proposed：** 暂定方向为 **Software-Hardware Co-design for Predictor-driven Sparse KV Cache Management**。
研究预测驱动算法如何向系统提供明确的保留集合，软件如何组织存储与任务，以及有界的数据搬运硬件
能否在复用既有Attention和内存基础设施时，改善稀疏KV管理的时间、资源或能量成本。

**Proposed（本次确定的兼容性边界）：** 面向能够在声明边界提供一次性最终剪枝决定的预测驱动稀疏KV算法。
主线为KVzap与FastKVzip-derived：复用各自重要性估计/Gate，由前端按已声明profile输出最终结果，
共同采用“新建/受保护→最终KEEP或DROP；成熟KEEP在请求内不撤销，DROP不复活”的保存规则。
不以固定总量预算重新淘汰最终KEEP，保留容量可随请求增长；请求终止后的释放属于资源回收。
各前端无需统一score标度、阈值数值、保护长度或决策批次，但必须提供准确集合、稳定身份、原位置及生效边界。

**Proposed：** 新算法满足上述合同即可通过Adapter接入共同Runtime和搬运任务；需要持续重选/撤销成熟KEEP的
原始策略不属于首版支持范围。允许明确适配其保存策略后再研究接入，策略质量另行验证。
官方FastKVzip fixed-budget保留作历史行为和算法质量对照，不要求系统原样实现其完整生命周期。

**Proposed：** 首个实现切片为：单请求、合法prefill后选择、逐KV head变长数据、源目标分离的
一次packing、现有Attention多次读取及安全释放。软件参考还须表达decode新增、保护记录首次成熟KEEP/DROP、
成熟保留集合追加；不要求任意成熟KEEP撤销或通用mutable后端。BF16/head_dim128可作为
首个具体实例，不成为抽象常数。保留零项的单流如何处理由consumer适配明确规定。

**Proposed：** 本阶段不训练predictor；FastKVzip-derived采用已声明的统一保存策略，后端不得再改变该profile的最终mask。
Gate计算组织保持各profile约定，不在本对话调阈值或开展生成准确率验证。不设计完整LLM
推理/生产级serving系统、HBM controller/PHY或新的Attention算术单元，不重建旧R1—R6。
不迁移或重写Phase I冻结结果；旧Route-A保留为历史架构和成本参照。

### 1.2 职责和部署假设

| 层次 | 状态 | 本阶段职责 |
|---|---|---|
| Algorithm / selection frontend | Proposed | 复用各自predictor/Gate；按KVzap或derived profile处理阈值、tie、保护与生效时点，输出共同生命周期下的完整集合 |
| Software runtime / scheduler | Proposed | 维护集合版本、backing与布局、分配、packing策略、任务批次、read plan及回收；后续区分host与设备端软件 |
| Sparse KV movement engine | Proposed | 执行有限任务中的索引/读取、数据整理和写出，保存必要的局部在途状态，返回明确完成/失败 |
| Existing Attention / memory infrastructure | Proposed | 复用其计算与内存服务；适配、共享带宽、可见性和同步成本仍计入 |

**Proposed：** 主要架构研究假设为引擎与Attention能够访问同一HBM地址域，软件提交粗粒度任务；
这是一种拟评估的集成条件。外置设备可以另作部署情形，但需计入额外互连与数据复制。

**Unknown：** 具体平台、地址可达性、GPU缓存一致性、写入可见性fence、内存仲裁和共享带宽尚未选定。
现有GPU不能因规格提出了引擎就被认为能够直接调用它。CPU还是设备端软件产生高频任务、提交开销多大，
也未测量。Python参考只回答语义和工作量，不能代表高效runtime的延迟。

### 1.3 研究问题与收益口径

| 状态 | 需要回答的问题 |
|---|---|
| Proposed | 同一profile的选择能否被准确表达、搬运和消费，覆盖新增、保护记录首次成熟DROP及在途读取？ |
| Proposed | 何种源布局、保留密度、批量和head偏斜下，packing及后续读取值得执行？ |
| Proposed | 专用引擎相对合理GPU实现改善了哪些工作：packing延迟、SM占用、能量或共享资源竞争？ |
| Unknown | 完整管理与集成成本计入后，净收益区域、面积代价及跨算法泛化范围有多大？ |

**Proposed：** Full-KV用于系统基线；GPU Sparse KV与Proposed使用同一已选profile的选择、调度和输出布局，
分离搬运硬件贡献。同集合K/V与Attention数值正确性由本项目验证；derived自由生成准确率及与官方budget的质量比较
由其他对话开展，本报告只引用结果，不把质量实验加入Phase 2。质量尚未通过不阻止有界接口/同集合研究，
但所有derived系统结果须注明其策略身份和质量状态，不能宣称原算法等价或质量已通过。
GPU实测、引擎仿真/综合、内存模型与系统延迟估计分别报告。旧控制比不是新架构的公平性能基线。

### 1.4 两阶段的工作边界

| 阶段 | 状态 | 要完成的工作 | 此阶段不承担的工作 |
|---|---|---|---|
| Phase 1：Algorithm Abstraction & System Requirements | 首版范围内设计复核通过；逻辑v0仍Proposed，非实现验证 | 三项设计调查：算法接口、Consumer与布局、系统职责与执行合同；结果见§8 | 不启动统一Adapter/调度参考实现、GPU Benchmark或RTL；不要求先测出收益 |
| Phase 2：Software Reference & GPU Baseline | §27.9/§27.10代表性GPU基线有界验收并冻结；helper独立结果已复核；完整硬件空间未验收 | §28完成职责/KEEP审查与合同设计；经授权再做一版设备驻留执行对照S及同策略硬件预算H；derived后置 | 本轮只改文档，不修改执行代码或运行新实验；不同时启动布局搜索、长上下文扩展/RTL |
| Phase 3：Hardware Architecture | Proposed；§24预算支持条件继续，尚无硬件收益/共享平台证据 | 后续以可兑现的软件/交接与带宽条件筛选架构；同任务比较与完整成本预算不省略 | 尚未冻结prefix-sum、lane/bank数、页大小、buffer规模或最终引擎，未进入RTL |

**Proposed：** Phase 1的设计验收与Phase 2的运行验收分开；接口建议被接受后仍是Proposed设计，
只有实际运行结果才补充Verified证据。任务、交接、验收清单及仍需确认的问题集中在§7。

## 2. Algorithm Characteristics

### 2.0 原论文、代码与历史实验的证据分工

2026-11-13调查直接核对原论文相关章节、源码和已有结果，以下不只依据研究摘要；本次访问限制见§8.1。

| 来源与状态 | 可据此确认的内容 | 不得据此推出的内容 |
|---|---|---|
| Verified（原论文）：[KVzap本地v1](../../papers/KVzap.pdf)，§2.3、Algorithm 1及§3实验设置 | 以hidden state预测逐head重要性、阈值与recent window；论文所报实验在attention后压缩 | 论文伪代码中的索引操作不证明本仓库fake-key路径减少了dense tensor；约2.96×来自本项目trace而非论文 |
| Verified（原论文）：[FastKVzip v3](https://arxiv.org/html/2601.17668v3)，§3.1、Appendix A.5 | Gate与retention policy分工、chunked prefill、decode hidden buffering和周期性预算裁剪 | 精确比较符号、ties及旧KEEP撤销次数需看当前源码/实验，不能全部归于论文 |
| Verified（代码）：§2.1所列当前实现 | 真实比较、保护、cache重建和决策调用时点 | 代码存在不证明新Adapter、数值标准或性能通过 |
| Verified（历史制品）：[F1原JSON](../../../FastKVzip/research/experiments/fastkvzip_f1_gate_equivalence_20261103_r1/artifacts/f1_gate_report.json)、[F3原JSON](../../../FastKVzip/research/experiments/fastkvzip_f3_policy_comparison_20261103_r1/comparison.json)；F2原报告保留于[阶段文档归档](../../../FastKVzip/research/archive/step_documents_20261113.tar.gz) | 指定环境/输入下的Gate组织负结果、生命周期和离线选择对照；归档按原路径只读查看，未解包覆盖 | Synthetic trace不变成真实请求质量/性能分布，原预算4096与归一化预算1229不混算 |
| Verified（历史记录）：[F4 profile](../../../FastKVzip/research/experiments/fastkvzip_f4_global_threshold_candidate_20261103_r1/profile.json)、[初步校准](../../../FastKVzip/research/experiments/fastkvzip_f4v0_calibration_scores_20261103_r1/preliminary_calibration.json)、[收尾汇总](../../../FastKVzip/research/experiments/fastkvzip_f4v0_calibration_scores_20261103_r1/summary_finalized.json) | 80条已处理，28 eligible/52 short，存在初步校准；profile仍为候选，原64条目标未达到 | 不属于正式阈值冻结、盲验证质量或官方FastKVzip等价支持，本轮不读取盲验证 |

**Verified（历史研究，按各报告范围）：** R1—R6/H1—H4的含义仍分别保留，本文没有改写它们：

| 报告 | 本阶段直接继承的限制/经验 |
|---|---|
| [R1](../algorithm_reports/01_reproduction_and_route_selection.md) / [R2](../algorithm_reports/02_packing_scheduling_and_amortization.md) | 原mask机会不等于物理收益；短输出、dispatch/merge、启动与未来长度影响回本 |
| [R3](../algorithm_reports/03_functional_reference_and_execution_observations.md) / [R4](../algorithm_reports/04_cross_model_and_frontend_boundaries.md) | 同mask/数值配对与独立在线生成不同；跨前端共同字段不证明共用低成本cache |
| [R5](../algorithm_reports/05_pending_and_metadata_resource_exploration.md) / [R6](../algorithm_reports/06_pre_rtl_cost_ledger_and_architecture_entry.md) | 容量、服务量与在途责任分开；前RTL公平账本是含遗漏项的条件性机会 |
| [H1](../hardware_reports/01_architecture_and_software_hardware_boundaries.md) / [H2](../hardware_reports/02_rtl_implementation_and_sustained_execution_scope.md) | 必要语义不唯一决定模块；首次使用和小规模两读不等于完整持续/数值链 |
| [H3](../hardware_reports/03_storage_measurement_boundary_and_complete_cost.md) / [H4](../hardware_reports/04_area_timing_optimization_and_design_review.md) | 信息、接口与物理存储代价分开；局部面积改善不能替代顶层时序或完整系统成本 |

### 2.1 当前可核查的选择机制

下表均为 **Verified（代码；实验范围另列）**，不表示已验证任意请求的质量或性能。
其中官方FastKVzip prefill/fixed-budget列为原算法调查和对照；首版主线的derived定义见§2.3。

| 属性 | KVzap当前研究路径 | FastKVzip chunked prefill路径 | FastKVzip fixed-budget decode路径 |
|---|---|---|---|
| Score | 模型专用MLP/linear处理该层输入hidden，产生per-token/per-KV-head score | Chunk forward中计算Gate score | 积累hidden，在compression epoch计算Gate score |
| 选择域 | 离开保护窗口的最旧新成熟记录 | 本轮刚成熟的cohort，在所读pair配置下跨layer/head选择 | 当前完整retained score pool，跨layer/head选择 |
| Selection Epoch | 原生每层forward hook决策事件；研究重放profile为被消费的保存gate事件/当前append边界 | Chunk完成后的prune事件 | 全局compression epoch；中间新增受保护KV不必触发新global selection |
| 比较与tie | `score < threshold`为DROP，等号KEEP | pair阈值路径为`score > threshold` | 排序确定自适应threshold，再用`score >= threshold` |
| 保护 | 最近window；Qwen主线128是实验配置 | 系统prompt sink及recent window；所读F2-P配置window4096 | first tokens与recent window在score中置1；所读F2-D为first4/window128 |
| 旧mature KEEP | 当前路径不重新选择 | 已测cohort路径不重新选择 | 后续epoch可以再次淘汰 |
| 决定生效 | 原生DMSPress在attention后hook更新；Route-A policy研究后端在数值attention前append/mature，必须另标profile，见下文 | Chunk forward完成后prune | Decoder stack forward完成后`compress_post`；其后追加新KV，再形成下一调用的完整输入 |
| 数据保存 | 原fake-key路径仍保留dense K/V；external-cold是另行验证的软件参考 | Boolean gather实际重建保留K/V及逐head长度 | Boolean gather实际重建当前retained K/V及逐head长度 |
| K/V Record Identity（现有） | 原生以batch/head/cache index定位；研究参考有_Record.position，但未实现本统一ID接口 | 生产cache用每head保留行及flatten offset，trace另跟踪logical identity | 同样没有本统一持久ID；gather改变rank，trace旁路跟踪原logical position |
| Original Position来源 | 原cache_position及保存mask event；本例研究路径要求连续位置 | 原模型position/RoPE与F2旁路logical-position数组 | 模型逻辑seen/position与F2 before/after/attention_visible数组；不能由压缩rank反推 |

**Verified（源码位置）：** KVzap见[打分](../../kvpress/presses/kvzap_press.py)、
[forward hook注册](../../kvpress/presses/base_press.py)、[窗口与裁剪](../../kvpress/presses/dms_press.py)
及[fake-key路径](../../kvpress/attention_patch.py)。FastKVzip为本机相邻仓库：
[prefill调度](../../../FastKVzip/prefill/model/wrapper.py)、
[pair threshold](../../../FastKVzip/prefill/attention/score.py)、
[prefill cache](../../../FastKVzip/prefill/attention/kvcache.py)、
[decode选择](../../../FastKVzip/math/method/compression/fastkvzip.py)、
[decode调用时点](../../../FastKVzip/math/method/modeling.py)。相邻仓库链接不是kvpress checkout自带文件。

**Verified（代码）：** Decode的`budget_total = budget × layers × KV_heads`是目标，`>=`比较
在边界有并列score时可能多留记录，不能改写成精确top-k。Prefill与decode比较符号不同；
后端消费实际mask/count，不重新根据ratio或budget猜测集合。

**Verified（本轮源码核查）：** 原生[BasePress](../../kvpress/presses/base_press.py#L203)注册forward hook，
但[Route-A policy后端](../../kvpress/route_a_policy_backend.py#L323)在pre-hook捕获/重放keep决策，
其[attention入口](../../kvpress/route_a_policy_backend.py#L652)先`_append_state`，再计算所选head的数值输出。
两者的mask来源与生效边界不能混为一谈；本轮真实KVzap示例见§8，明确其来自哪条路径。
这项修正只纠正本文的归属说明，不修改算法、旧实验或它们的验收标准。

### 2.2 已有证据、负结果与不能升级的结论

| 状态 | 证据与适用范围 | 对新阶段的约束 |
|---|---|---|
| Verified（结构观察） | [R1](../algorithm_reports/01_reproduction_and_route_selection.md)：指定45条Qwen trace中逐head位置不规则，逻辑压缩约2.96× | 可作为不规则输入实例；不能当真实容量或速度 |
| Verified（有界软件实验） | [R3](../algorithm_reports/03_functional_reference_and_execution_observations.md)：同mask三源与external-cold功能；独立在线mask存在少量分歧，部分严格ULP检查失败，Python参考较慢 | 原mask配对、数值标准和性能实现分开；不强求独立生成永远一致 |
| Verified（有界生命周期实验） | [FastKVzip F2汇总](../../../FastKVzip/docs/official_behavior_and_compatibility.md)：synthetic Qwen输入的prefill/decode路径；decode两个完整epoch分别观察35,654/36,529次旧mature KEEP→EVICT | 说明官方fixed-budget超出共同保存合同，保留作对照；不再由此要求首版实现任意撤销 |
| Verified（负实验） | [FastKVzip F1汇总](../../../FastKVzip/docs/official_behavior_and_compatibility.md)：指定BF16 Gate/合成hidden下改变计算批量，12/12 ratio-mode出现mask翻转 | 移动任务批处理不授权重组Gate计算后声称同mask；先消费canonical选择 |
| Verified（离线比较） | [FastKVzip F3汇总](../../../FastKVzip/docs/official_behavior_and_compatibility.md)：单一synthetic score trace中fixed-threshold不撤销旧mature KEEP | 只是替代策略的生命周期证据，不是官方decode等价 |
| Proposed（本项目主线采用） | [F4系列](../../../FastKVzip/docs/threshold_policy_and_validation.md)的fixed-global-threshold候选；初步校准及当前代码状态见§2.3 | 复用Gate并统一保存策略；不称官方fixed-budget等价，精度验证由其他对话同步 |
| Unknown | 上述F4候选的质量与可部署参数；初步校准不能替代长程容量和盲验证，本轮未读取blind validation或复验远程制品 | 不把候选注册或校准升级为算法质量或支持能力PASS |

**Proposed：** KVzap与derived共同要求成熟KEEP单调；完整visible set仍可因保护记录首次成熟DROP而减少，
这不等于撤销最终KEEP，也不要求通用REPLACE。此次按用户授权显式采用derived保存策略，
替代此前“原样保持所有官方生命周期”的兼容目标；原fixed-budget证据和身份继续保留。

**Unknown：** 两算法在新consumer、不同计算组织和真实workload上的数值/质量、更新频率分布、
最坏live集合及统一低成本实现均未建立。R4对SnapKV/DMS的共同性证据可辅助定义身份/顺序，
不扩大本阶段已支持的算法范围。

### 2.3 主线FastKVzip-derived及外部质量边界

**Verified（当前源码/外部研究记录）：** [在线压缩器](../../../FastKVzip/math/method/compression/fastkvzip.py#L92)
区分budget自适应阈值与threshold固定标量分支，复用官方Gate和K/V gather。
[候选定义](../../../FastKVzip/docs/threshold_policy_and_validation.md#2-候选策略及范围)规定：前4096逻辑token warm-up，
first4/window128保护，固定全局阈值`0.04080379381775856`，每128 token处理新成熟记录，成熟KEEP不撤销。
这些是当前候选参数，不是系统或硬件常数；§8.1D的F3 synthetic阈值是不同历史profile，不能混用。

**Verified（外部记录范围）：** [2026-11-16实施记录](../../../FastKVzip/docs/threshold_policy_and_validation.md#67-2026-11-16实现与远程启动)
已记录在线候选实现及GPU结构检查通过、pilot修复重跑；本轮只读该文档与代码，没有确认远程实时进度或运行测试。
该记录不证明本项目统一Adapter/Consumer已通过，候选质量仍为 **Unknown**。

**Proposed（职责边界）：** FastKVzip-derived自由生成精度、阈值质量和官方budget质量对照由其他对话验证，
本项目仅引用可追溯结论及适用profile，不启动、轮询或重复这些实验。保留更多KV不自动证明质量不降；
当前候选也不保证每时刻包含官方全部KEEP。这里研究的是共同系统/硬件输入和同集合执行，不等待质量结论来定义接口。

## 3. Unified Sparse KV Abstraction

### 3.1 描述什么：集合语义、数据绑定与执行任务分开

**Proposed：** `SparseKVStateDescriptor`首先是软件参考中的逻辑对象，不是硬件包。
它描述特定流在声明执行边界上的完整保留集合；用于Attention的快照必须包含该次调用全部可见记录。
算法前端必须将算法特定的score、threshold、ranking、
tie行为和保护规则按已声明的KVzap/derived profile转换成共同生命周期下的canonical retention set；系统后端只消费实际selected records，
不得重新计算、近似选择，或按目标budget再次截断。

> **Proposed — interface rule:** Algorithm frontend is responsible for converting algorithm-specific
> scores, thresholds, ranking and protection rules into a canonical retention set under the declared
> irreversible-KEEP policy. The system backend
> consumes the actual selected records and must not recompute or approximate the selection decision.

**Proposed：** Score不属于该接口的输入，不要求跨算法统一其数值含义。前端profile标识只用于说明
选择来源与语义，后端不根据它执行score-to-mask。算法诊断/质量研究可另行保留score，不能用诊断数据
替代已确定的集合；预算与ratio也不能代替实际mask/count。表示转换和集合核对不等于重新选择。

**Proposed：** 四个对象分开，责任方如下。Runtime通过共同的scope、record identity和版本将算法状态
与backing关联；算法对象既不包含物理HBM地址，也不包含`backing_view`引用、tensor指针或布局版本。
调度器再组合逻辑集合与数据绑定，生成任务和read plan。一个批次可携带多个流，不要求逐token命令。

| 对象 | 状态 | 回答的问题 | 责任方 |
|---|---|---|---|
| `SparseKVStateDescriptor` | Proposed | 哪些KV必须保留，何时对Attention生效？ | Algorithm frontend |
| `KVBackingView` | Proposed | 这些KV实际在哪里、什么布局、何时可读？ | Runtime / Memory Manager |
| `PackingTask` | Proposed | 如何将选中记录组织到目标布局？ | Software Scheduler |
| `AttentionReadPlan` | Proposed | 本次Attention读取哪一选择版本及哪些物理来源？ | Software Scheduler |

| 字段组 | 状态 | 最小含义 |
|---|---|---|
| `scope` | Proposed | Request/sequence实例、模型及算法profile引用、layer、KV head；不同请求实例不混淆 |
| `snapshot_version` | Proposed | 该scope内的不可变快照版本；不与物理layout版本或任务身份混用 |
| `selection_epoch` | Proposed | 前端定稿首次最终KEEP/DROP的决策批次；derived可按成熟cohort批次，KVzap可按该层hook事件；不要求数值等于snapshot_version |
| `decision_available_at` | Proposed | 选择决定何时已知；不能倒用于已完成的attention调用 |
| `effective_epoch` | Proposed | 明确的生效边界及适用query范围：可以是两次调用之间的`cache_commit`，或已完成本次必要append的`attention_input`边界；不是快照编号或DMA完成时间 |
| `record_ids` / `selected` | Proposed | 声明域内记录身份和完整可见mask，包含受保护项；也可用等价索引列表表达 |
| `protected` / `protected_record_ids` | Proposed | selected的子集；当前必须可见、尚未最终决定的记录，配合selected区分首次成熟DROP与撤销最终KEEP；不传给搬运硬件 |
| `original_positions` | Proposed | 与身份对应的原位置；与压缩后rank、内存地址分开。位置编码由profile说明 |
| `supersedes` | Proposed | 同一scope的前一snapshot_version；初始快照为空。不是物理数据销毁命令 |
| `traversal_order` | Proposed | 首版候选为保持原始相对顺序；如改变原实现遍历顺序，单独验证数值 |
| `semantic_requirements` | Proposed | 前端/模型声明的因果、位置、保护与必须保持的遍历约束引用；不包含选定Consumer、kernel参数或物理布局 |

**Proposed：** `KVBackingView`声明record到K/V源区域的映射、布局版本、shape/stride、dtype、
head_dim、K是否已经应用RoPE、位置来源、数据就绪依赖及存活承诺。规则布局优先用base/stride或
segment表达，确有需要时才用逐记录地址。描述字段是语义义务，不要求每层重复存一张宽表。

**Proposed：** `record_ids`明确声明域，`selected`与之逐项对应且长度相等，
`selected_count = sum(selected)`。索引列表表示必须无重复、指向同一声明域并保持约定顺序；
完整snapshot覆盖整个scope的可见集合，不能只给当前packing batch而省略其他仍合法的记录。

**Proposed（最小生命周期信息）：** 令`S=selected`，`P=protected`且`P⊆S`，最终KEEP集合为`F=S−P`，
无需重复传一份F。Bitmap编码用同域的selected/protected位图；有序selected-ID列表给每项附protected类别。
P不固定等于最近window：derived激活前尚未最终决定的warm-up记录也属于P，待批次决策的记录必须继续可见；
sink由profile声明永久保护或直接最终KEEP。KVzap即使已知创建时预测，也不提前把仍受保护的记录标为最终KEEP。
完整Snapshot携带S/P，不新增delta或永久DROP目录；DROP不复活由前端及Runtime已知的创建身份共同保证。

**Proposed：** 四种时间/版本明确分开：selection epoch标识算法决策，snapshot version标识适配器输出的
状态对象，effective epoch约束状态提交或本次Attention输入的边界，supersedes指向同scope最近的前一snapshot version。
例如两次compression之间新增受保护KV，可以产生新snapshot，而最近一次selection epoch不变。
实际Reader仍按具体调用确定完整集合，不能只在compression时更新一次snapshot并漏掉随后新增KV。

**Proposed（复核后的边界规则）：** `cache_commit`与`attention_input`使用同一个Descriptor，不增加新的状态对象。
Post-hook/prune/compression后的快照先提交为完整cache state，可以没有Reader；其删除规则从该提交边界生效。
下一次调用按已选profile追加new/protected KV后，再提交新的完整快照，ReadPlan只绑定这次调用的`attention_input`快照。
不能把“删除对下一调用生效”理解成“压缩后集合已经是下一调用的全部输入”；两者之间不能漏掉append。
Cache-state提交仍须有合法backing及明确ready/存活依赖，但不要求每次提交都启动PackingTask或Attention。

**Proposed（字段归属建议）：** 以上为Phase 1设计复核采用的逻辑v0字段；没有C/RTL ABI，运行发现矛盾时须显式回修。

| 字段/事实 | 归属与责任方 | 不进入哪里 |
|---|---|---|
| Scope、完整S/P、record identity、original position、四种时间/版本及共同保存约束 | 算法接口；由前端Adapter输出，identity命名与Runtime对齐 | 不要求硬件解析生命周期或保存全部长期snapshot |
| Record到K/V位置、content/representation与layout版本、shape/stride/dtype、RoPE provenance、ready依赖及存活期 | 系统数据管理；Runtime / Memory Manager的KVBackingView | 不回写到SparseKVStateDescriptor |
| 选定Consumer、Q/GQA绑定、数值标准、读取哪些区域/长度及准备方式 | Scheduler的AttentionReadPlan及其Consumer配置 | 不成为原算法的selection输入 |
| Batch、源/目标范围、mask/index引用、输出顺序/容量、依赖和完成身份 | Scheduler生成PackingTask，GPU或候选引擎执行 | 不携带重新执行score/ranking的义务 |

**Proposed（明确两个入口）：** 系统入口是完整S/P快照加独立KVBackingView，软件据此校验共同生命周期、
绑定数据和准备Attention输入。硬件入口是§5.6编译后的有限批搬运任务：源定位/格式、冻结mask或有序index、
独立目标/容量、实际count/顺序、task身份及必要ready/completion接口。Score、阈值、保护策略和APPEND/REPLACE均不是硬件输入。

**Proposed（KVBackingView适配起点）：** KVzap当前规则源可用`[B,Hkv,T,D]`的tensor、stride与
显式identity映射定位；FastKVzip flatten源可用`cu_len_k[h] + local_rank`定位每head现存行。
这只是地址计算起点，local_rank不是原位置。两者的tensor指针/offset都只在Runtime侧保存。
FastKVzip布尔gather时，Adapter须对旁路identity/position映射施加同一原mask；不能从压缩后rank推回位置。
**Unknown：** 这些绑定在新Adapter中的完整性、数据就绪/存活和更新逻辑，须到Phase 2验证。

### 3.2 必须维持的解释规则

以下均为 **Proposed（新参考模型的正确性要求）**；必要性可由
[R4共同字段](../algorithm_reports/04_cross_model_and_frontend_boundaries.md)与
[H1语义/实现区分](../hardware_reports/01_architecture_and_software_hardware_boundaries.md)解释，尚无新实现PASS。

1. **身份稳定。** `record_id`采用§3.4的scope＋创建序号建议，不使用position、compact offset或地址直接冒充身份。
   同一record的K、V、position必须一起对应；迁移不生成新逻辑记录。
2. **集合完整。** 声明域与快照组合能够确定该调用需要的全部记录。未列入当前packing batch不表示DROP。
   `selected=false`、数据未就绪和未决策是不同事实；未决策但受保护项仍可visible。
3. **最终决定不可逆。** 活跃请求内`F_prev⊆F_next`，最终KEEP不能撤销或退回P；首次最终DROP不能复活。
   旧P可以首次成熟KEEP/DROP；新增可见身份须来自Runtime已知的新创建记录。选择仍必须有合法backing。
4. **选择与布局分离。** Packing不能改变集合、原位置或规定顺序；算法epoch与layout版本分别管理。
   Snapshot版本也独立于两者。实际selected count从集合得到，不能从预算推测。
5. **生效边界明确。** 同一快照若不能正确描述多query的不同可见范围，就拆为多个区间或携带consumer可执行的mask；
   不把terminal prefill集合倒用于此前所有query。
6. **数据有效。** 被选择记录的数据必须已就绪，或有显式依赖；搬运及合法旧reader排空前不能覆盖源。
7. **表示等价另验。** Bitmap/index/segment间转换、重排和batching均验证集合与顺序，不能借机重算score改变mask。

### 3.3 完整Snapshot的更新规则与最小例子

**Proposed：** 第一版只传完整集合、`snapshot_version`、`selection_epoch`、`supersedes`、`effective_epoch`及上述语义字段。
不定义delta传输、独立的任意DELETE事件或多版本并发提交协议。每scope按supersedes链串行提交，
最多一个当前版本和一个待生效版本；未解决的前驱不能被后继越过。初始完整快照的supersedes为空，无需REPLACE命令。
不同scope可并行组织任务，不要求全系统只有一个版本。

**Proposed：** 同一scope先完成post-compression的cache-state逻辑提交，再创建下一append快照，
因此可以保留“一个current＋至多一个pending”的范围；无需等待一个不存在的cache-state Reader。
每次更新的`supersedes`均指最近已提交版本，不指上一次compression的采样快照。
Cache-state逻辑提交、packing完成和Attention ReadPlan发布是不同事实，后两者还须满足§5的依赖。

**Proposed（共同更新合同）：** 请求活跃期间保持`F_prev⊆F_next`、`F_prev∩P_next=∅`。
S中旧记录的移出只允许来自旧P的首次最终DROP；新可见身份来自合法新建记录，不复活旧DROP。
请求结束后的释放是终止/回收，不作为保留策略驱逐。成熟KEEP若被撤销，首版显式报告profile不符合合同，
不自动启用另一套后端语义，也不要求硬件处理该行为。

**Proposed（诊断而非操作接口）：** `update_kind`从最小必填Descriptor中移除。此前APPEND/REPLACE术语
仅用于历史对照或软件集合关系诊断，不作为系统提交类型或硬件指令；诊断标签不授权改变生命周期。

| 集合关系诊断 | 状态 | 所描述的数学关系 | 与首版能力的关系 |
|---|---|---|---|
| `APPEND` | Proposed | `S_prev⊆S_next` | 仍传完整S/P，不保证可以在物理内存零复制追加 |
| `REPLACE` | Proposed | 完整S有旧项移出或替换 | 首版只接受旧P首次成熟DROP造成的移出；任意最终KEEP撤销不支持 |

**Proposed：** 已启动旧reader可以在固定旧read plan下排空，不接受新的旧版本reader；
旧引用只因排空而短暂存活，不构成任意多版本并发提交。首版可保守等待旧reader结束后再完成下一轮
布局切换，软件参考先验证串行路径，不以支持多版本并行为前提。

**Proposed：** Scheduler可以按稳定身份计算交集、新增及旧P首次DROP，仅用于布局、引用转移与数据复用，
不重新选择。首版不要求为任意成熟KEEP撤销设计交集复用、失效页更新或通用mutable管理。
首版允许out-of-place完整复制作为正确性基线；后续可研究复用交集backing、增量搬运新增项或按需
重整理。复用还要求K/V内容未改变、位置及编码关联一致、backing仍可读且版本匹配；相同record_id
本身不授权覆盖、复用失效地址或跳过必要布局转换。
**Unknown：** Consumer能否有效消费复用后的多个segment/含洞page、相关生命周期代价和净收益；
交集大不自动意味着少搬运，仍可能受目标布局约束。

**Proposed（说明性合成例子，不是实验）：** 省略共同scope，按原位置排列。

| 场景 | 前一快照可见记录 | 后一快照可见记录 | 系统要表达什么 |
|---|---|---|---|
| 成熟保留追加 | `F={0,3}, P={}` | `F={0,3,6}, P={}` | 接收完整快照，检查F单调；集合关系可记APPEND |
| KVzap式，window2 | `F={0,3}, P={4,5}` | `F={0,3}, P={5,6}`，4首次成熟DROP | 合法共同更新；S有旧项移出不要求任意REPLACE能力 |
| 官方mutable对照 | `F={a,b,c}`＋保护集合 | `F={a,c,d}`＋新保护集合 | 撤销最终KEEP的b，超出首版合同；仅保留作对照 |

**Unknown：** 最经济的snapshot编码、字段位宽、分片粒度、epoch提交方式和跨流协调尚未选定。
Phase 2先验证共同合同的真实前端输入；不为对照中的任意撤销增加首版字段或硬件端口。

### 3.4 Record ID、Original Position、Compact Rank和Physical Address

以下均为 **Proposed（Phase 1 Task 1的身份规则建议）**，不是声称原生cache已有这些字段：

| 概念 | 推荐逻辑规则 | 何时改变 |
|---|---|---|
| Record ID | 完整身份为`(sequence_instance, layer, kv_head, record_serial)`；scope可提取前三项。serial在本序列创建KV时由Adapter分配/观察并保持，不复用 | 搬运不改变；另一次请求/执行轨迹使用新sequence_instance |
| Original Position | 该KV在模型原始序列中的位置，显式绑定到Record ID；位置编码的position_ids另按模型profile说明 | 搬运不改变；不能由compact rank反推 |
| Compact Rank | 某个layout version内该head的存储排列序号 | 筛选、重排或追加时可改变 |
| Physical Address | KVBackingView中的buffer/区域加字节offset；不固定为某种HBM地址编码 | 复制、分配或区域复用时可改变 |

**Proposed（合成示例）：** 同一scope的`r17`可具有original position1024，先在layout A的rank0/address A，
后在layout B的rank5/address B；ID和position不变。另一请求的position1024使用另一sequence_instance。
在当前普通线性序列中serial可以恰与position数值相等，但仅是Adapter的一种显式映射，接口不依赖等式。
首版不支持beam分支、回滚、共享prefix和原位置重算覆盖；出现这些操作时不能静默沿用旧ID。

**Proposed：** Runtime另维护K/V内容与representation版本。相同ID不证明地址仍live、数据未被覆盖，
也不证明不同dtype/RoPE表示可直接复用。记录内容若重新计算而变化，需要明确新执行实例/记录或版本规则，
不属于首版隐式行为。

**Verified（代码/历史trace）：** 当前FastKVzip生产cache没有本统一Record ID接口，研究
[prefill tracer](../../../FastKVzip/research/prefill_trace.py)与
[decode tracer](../../../FastKVzip/research/decode_trace.py)另行重建logical position。
**Unknown：** 首版Adapter能否完整旁路维护上述身份映射、对齐所有gather/append，尚未运行验证。

### 3.5 主线前端映射与官方对照边界

**Proposed（基于§2源码时点的映射示例；不是新执行结果）：**

| 输入路径 | Snapshot与更新 | 时间/版本映射 | 必须保留的原行为 |
|---|---|---|---|
| 主线：原生KVzap/DMSPress，prefill后 | F为全部mature KEEP，P为仍受保护记录；初始完整cache state的supersedes为空，下一调用追加后再形成完整输入 | selection epoch=该层已完成hook事件；先post-hook提交，再追加；不能影响刚完成的attention | 该KVzap profile的threshold、保护窗口、等号KEEP及最终mask |
| KVzap Route-A policy研究profile | 保存的creation keep决策加当前hot规则形成完整集合；独立标明原mask重放来源 | pre-hook重放决策，append/maturity在当前policy数值attention前；不能套用原生post-hook的Effective Epoch | 只证明指定研究路径；不宣称两种调用时点是未经验证的原生等价实现 |
| 主线：KVzap，后续新增/成熟 | 完整S/P；F不撤销，旧P首次成熟KEEP或DROP | supersedes=最近已提交快照；原生为append→Attention→post-hook提交，研究profile为append/mature→Attention | 保留两种时点的区别；不能仅输出本轮packing batch |
| 主线：FastKVzip-derived | warm-up未决记录和保护项属于P，首次及后续成熟批次决定F/DROP，旧F持续保留 | 当前候选在decoder stack之后定稿；cache commit→下一append→完整Attention快照；纯append可沿用最近selection epoch | 官方Gate计算与固定阈值profile；不执行global budget重选，不重算旧F的决定 |
| 历史/接口参照：原FastKVzip chunked prefill | 保留新成熟cohort选择及完整现存集合的已有证据，不列为额外首版前端 | prune后cache state不能倒用于当前chunk；下一输入仍须包含新增KV | 保留原pair阈值和严格`>`的源码事实，不扩展本项目Prefill算法实现范围 |
| 官方对照：FastKVzip fixed-budget decode | 允许撤销旧mature KEEP，因此超出共同合同；§8.1C保留真实例子 | 保留原pre→post→append时点分析，不要求实现官方通用mutable后端 | 保留`>=`、budget和ties事实，不作为本项目同集合硬件基线 |

**Proposed：** 首版以完整S/P快照表达初始选择、decode新增、保护记录首次成熟及F追加；
APPEND/REPLACE只是可选集合诊断。新增满足共同合同的算法应增加Adapter，不增加硬件生命周期命令。
合法“prefill后packing”指在已选profile允许的选择边界整理；不把derived的4096激活改为任意prefill结束即裁剪。

**Proposed（独立算法profile）：** FastKVzip-derived fixed-global-threshold使用官方Gate但更换retention
policy；旧mature KEEP不撤销，以容量增长换取共同生命周期。它是用户已明确采用的主线候选，与官方fixed-budget
使用不同profile身份；其质量结论由其他对话同步。后端固定该profile的最终选择，不静默替换阈值或保护规则。
**Unknown：** derived长期容量、任务质量及可部署范围；不阻止定义接口与同集合功能研究，不据此宣称质量通过。

## 4. Attention Consumer Interface

### 4.1 调查依据与版本范围

**Verified（接口/代码）：** 本节查阅2026-11-13可访问的官方资料及本地FastKVzip源码。
FlashAttention以固定[v2.7.3 Python接口](https://github.com/Dao-AILab/flash-attention/blob/v2.7.3/flash_attn/flash_attn_interface.py)
及[C++检查](https://github.com/Dao-AILab/flash-attention/blob/v2.7.3/csrc/flash_attn/flash_api.cpp)为可复核版本；
这是FastKVzip README的推荐版本，非所有历史运行版本。
FlashInfer以[官方KV布局文档](https://docs.flashinfer.ai/tutorials/kv_layout.html)及
[Attention API](https://docs.flashinfer.ai/api/attention.html#flashinfer.decode.BatchDecodeWithPagedKVCacheWrapper)
为调查依据，所查文档标示0.7.4；网页可能随版本变化，实际实现前须选定版本。

**Verified（静态安装文件）：** 本地FastKVzip环境的
[`METADATA`](../../../FastKVzip/.venv/lib/python3.12/site-packages/flash_attn-2.8.3.post2.dist-info/METADATA)
记录2.8.3.post2，其Python接口也注明上述paged入口的256倍数要求。
安装文件版本不证明远程实验实际导入版本；不把README推荐版本当作历史运行环境。

**Unknown（Phase 1调查时）：** 当时没有导入/运行这些库，不能由接口存在推运行能力。
Phase 2的首个native输入切片已有§9有界FA功能证据；其余profile、部署和性能不能随之升级。

### 4.2 真实输入布局与逐head稀疏的适配

下表为 **Verified（指定接口和源码）**；“需要适配”是接口形状的分析，不是新增运行结果。

| Consumer | 数据和控制入口 | 对本项目的含义 |
|---|---|---|
| FlashAttention `flash_attn_varlen_func` | Q为`[total_q,Hq,D]`，普通K/V为`[total_k,Hkv,D]`；`cu_seqlens_q/k`描述每条sequence的边界，另传max长度、causal等 | 同一sequence内的多个KV heads共享sequence边界；逐head独立长度需要适配 |
| FlashAttention `flash_attn_with_kvcache` | 普通cache为`[B_cache,S_cache,Hkv,D]`；`cache_seqlens`描述每sequence长度；可接受新K/V、位置相关参数及`block_table` | 标准入口不直接提供每个原始KV head独立长度数组；原位置不可由compact长度冒充 |
| 上述FA的paged入口 | 以`block_table`寻页，paged K/V为`[num_blocks,page_block_size,Hkv,D]`；v2.7.3要求page block size为256的倍数 | 旧Route-A P64不能假定逐页直接接入此版本；需选其他page几何、segment或明确转换 |
| FlashInfer ragged KV | NHD为`[sum(lengths),Hkv,D]`，`kv_indptr`按request划分；Q有自己的`qo_indptr` | Request变长不自动等于同request逐head独立变长 |
| FlashInfer paged KV | K/V可分开为`[pages,P,Hkv,D]`或HND；也可合并增加K/V维；以`paged_kv_indptr/indices/last_page_len`描述每request的页 | Page内部多个heads共享该request的页序列；需要选择适配方式，不能只凭“支持page”宣称可用 |
| FastKVzip当前prefill/flatten decode | 各KV head作为pseudo-sequence；K/V为`[sum_h Lh,1,D]`，Q为`[sum_h Qh,G,D]`，G为该KV head的query group；逐head累计长度传入FA varlen | 已有具体的GQA与逐head变长适配代码，可作为首个consumer候选 |

**Verified（本地代码）：** FastKVzip prefill的
[`EvictCache.prepare`及`_sample_cache`](../../../FastKVzip/prefill/attention/kvcache.py)
与[`llama_qwen_attn_forward`](../../../FastKVzip/prefill/attention/attn.py)，以及decode的
[`EvictCache.prepare`](../../../FastKVzip/math/method/kvcache.py)和
[`QwenLlamaAttention_forward`](../../../FastKVzip/math/method/modeling.py)负责reshape、逐head长度和FA调用。
两条路径的cache类同名但实现不同；所读adapter的长度元数据按KV head建立，不能由reshape中的bsz变量
推断已支持任意batch。首版限定batch1，batch-general适配属于Unknown。

**Verified（代码）：** Prefill的`update_flatten_view`在追加时复制旧segment并插入新行，
见[CUDA实现](../../../FastKVzip/csrc/csrc/cuda_api.cu)；decode flatten路径也有cache更新/重建工作。
因此只比较一次prune的gather会遗漏持续追加成本。该代码观察没有给出运行耗时或真实HBM事务量。

**Verified（官方API）：** FA的`cu_seqlens_q/k`为int32、长度`Nseq+1`，GQA要求Hq能被Hkv整除。
FlashInfer ragged wrapper通过`plan(qo_indptr, kv_indptr, num_qo_heads, num_kv_heads, head_dim_qk, ...)`
后`run(q, k, v, ...)`；paged decode wrapper通过
`plan(indptr, indices, last_page_len, num_qo_heads, num_kv_heads, head_dim, page_size, ...)`
后`run(q, paged_kv_cache, ...)`。其页指针/索引按所查文档为int32；这些是接口摘要，不是已执行的调用。

**Verified（官方布局）：** 标准`last_page_len`只描述末页尾部，前面的页按满页解释，不能表示任意
页内失效洞。**Proposed：** Mutable集合需要重整理，或使用consumer明确支持并验证的mask/索引适配，
不能仅修改有效数量就认为旧页已表达新集合。

### 4.3 Causal、位置及多来源消费

| 状态 | 要求或已知边界 |
|---|---|
| Verified（官方接口） | FA v2.7.3 causal mask在Q/K长度不等时按右下对齐，其判断基于输入sequence索引；sliding window也基于索引。它没有因此获知任意原始token间距 |
| Verified（代码） | FastKVzip所读模型路径先应用RoPE，再更新cache；已旋转K不能在新布局下按compact rank重新旋转并称等价 |
| Proposed | 首个compute probe用单query decode；所选KV的原position不晚于query，满足该profile选择/因果范围，K已正确RoPE；保留GQA与稳定原始顺序，独立核对同集合dense参考 |
| Unknown | 多token question/chunk、sliding window、相对位置bias及混合位置要求下，压缩索引的causal/window mask是否等价；需逐profile验证，必要时custom mask或拆分调用 |
| Proposed | 软件read plan显式列出protected/new与packed来源。首版可将其组织为一个consumer可接受的输入；为此新增的拼接/复制计费 |
| Unknown | 现有consumer能否直接消费这些来源而避免每步重建大tensor；若拆成多次attention，正确合并结果由谁完成、代价多少 |

**Proposed：** 输出候选同时保留“每head连续segment”和“每head页链”，不先冻结Page Formation。
首选调查FastKVzip现有varlen适配，再评估FlashInfer或FA paged变体；不同时实现全部consumer。
复用Attention不等于适配、mask、GQA重排和必要合并没有成本。

**Unknown：** 新consumer适配的数值标准与性能。Phase I各前端不同的ULP/FP32标准不能直接合并为
统一硬件精度；新路径须预先声明比较容差，保留失败，不能因最终argmax相同便宣告所有数值检查通过。

### 4.4 Attention Consumer Capability

**Proposed：** 以下表格面向系统选型：左列是需要的能力，中列只登记现有证据，右列明确新架构仍待验证
的部分。官方API或旧adapter有代码不等于新backend已经运行通过；合法集合更新后的交接是系统责任，
不要求Attention库提供APPEND/REPLACE语义。

| Consumer能力 | 已具备的证据及状态 | 新架构需要验证的内容及状态 |
|---|---|---|
| Per-head variable length | Verified（代码）：FastKVzip batch1的head-as-sequence适配、逐head累计长度和FA varlen调用 | Unknown：新输入/布局下独立运行与数值对应、空head处理及适配开销；任意batch支持未建立 |
| GQA | Verified（代码/API）：每条pseudo-sequence一个KV head、G个query heads；FA有对应GQA接口 | Unknown：不同head长度下的query归属、输出还原、正确性和实际复用/性能 |
| Original position preservation | Verified（代码）：FastKVzip先按模型原位置RoPE后保存K；本文§4.3列出索引/位置区别 | Unknown：新布局中K/V/身份/position的完整对应，多query、window/bias以及是否需传输position sidecar |
| Multiple segments | Verified（接口边界）：ragged的多条sequence不能直接当作同一query的多个来源；本项目尚无共同多segment合同 | Unknown：是否拼接复制、映射成pages或分次计算/合并，正确性及准备/合并成本 |
| Paged KV | Verified（官方API）：FA/FlashInfer有paged入口和各自页表/几何约束，见§4.2 | Unknown：逐head稀疏适配、page大小、尾页/失效洞、GQA及实际服务效率 |
| Decode append | Verified（代码）：FastKVzip有更新与长度维护，所读flatten追加会复制旧segment | Unknown：能否避免重复复制历史数据，并保持长度、位置、read plan和数值正确 |
| 共同生命周期更新 | Proposed：新增、保护项首次成熟及F追加后的完整snapshot/read-plan交接，见§3.3/§5 | Unknown：合法更新后的数据准备、历史复制与安全交接；任意最终KEEP撤销不在首版范围 |

**Verified（后续有界证据）：** §9已在3层/单请求的真实native输入上验证per-head变长、GQA、K/V/位置对应、
单query消费与串行交接；本表其余Unknown包括未覆盖profile、零head、多query及实际成本，不由这一切片自动消除。

**Proposed：** Head-contiguous优先复用现有varlen适配，Segment-based必须先解决同一query跨segment
消费，Page-based必须满足所选consumer的页几何与逐head映射。三者按上述能力及实测/模型中的
追加、重整理、适配和生命周期成本选择；本表不提前宣布某一布局胜出。

### 4.5 Phase 1 Task 2的首选建议及适配边界

**Proposed（明确的首选，尚未运行验收）：** 使用`flash_attn_varlen_func`，复用FastKVzip的
head-as-sequence方法；首选布局为Head-contiguous：每层K/V按KV head顺序紧凑排列，每head内部保持
所选记录的原始相对顺序。首个实例为batch1、Qwen3-8B、BF16、单query full-context decode，K在写入源时
已按模型原position完成RoPE；不要求重新执行裁剪前的prefill attention。

| 接口项 | 状态 | 首版建议 |
|---|---|---|
| Q与GQA | Proposed | Hkv条pseudo-sequence，每条一个KV head、G个query heads；Q为`[Hkv*Lq,G,D]`，首轮Lq=1；query-head按原模型group对应并还原输出 |
| K/V | Proposed | `[sum_h Lh,1,D]`；两者使用同一record顺序、有效长度与位置绑定；不是将每条KV复制G份 |
| 长度metadata | Proposed | 逐head int32 `cu_seqlens_q/k`及max lengths，与真实行数对应；准备/host scalar同步成本在Phase 2记录 |
| hot/new与cold | Proposed | Scheduler先按准确snapshot形成每head的一条完整输入；不同backing的数据显式gather/拼接到目标，计入复制，不能把多个独立sequence当成一个softmax |
| 位置与因果 | Proposed | 所选position不晚于query并满足前端scope；已旋转K不重新RoPE，压缩长度不冒充逻辑position；多query/window/bias扩展另验 |
| 空head | Proposed | 抽象允许零selected，首版adapter显式检测并报告；Consumer若未验证零长度则拒绝该执行profile，不凭空保留KV或静默改mask |

**Verified（代码＋历史执行）：** FastKVzip已有该类具体adapter，F2原生trace-off/on实验实际覆盖了
相应路径并记录prepare metadata检查。既有F2不能替代新Adapter验收；§9已有首个native切片的独立same-set dense证据。
**Unknown：** 性能、其他profile及完整覆盖范围仍待验证。

**Proposed（必要适配工作，Phase 2才实现）：** 原选择旁路输出→绑定稳定identity/position→生成每head
长度和排列→准备已RoPE的K/V及相应Q/GQA→调用varlen→还原query-head输出；原输入/mask独立构造dense
reference。记录每次tensor分配、gather/concat、重建和scratch，不因复用现有kernel而省略准备费用。

**Verified（所查接口/代码）：** 当前普通varlen路径的cumulative lengths界定紧密排列的head segment；
所查本地2.8.3.post2接口没有独立`seqused_k`参数来自动跳过任意预留空洞。
因此“每head预留容量、只追加新行且保持同一紧凑输出”不能直接假定成立。
**Proposed：** Phase 2的Persistent Incremental方案必须记录维持紧凑边界的重建；或明确作为
`with_kvcache`按pseudo-sequence预留容量/长度、paged等Consumer/布局变体独立比较。
后者不能与相同输出格式的微kernel对照混算，padding、准备和同步仍计费。

**Proposed：** Phase 1 Task 2结束时应交付此首选的shape/stride/dtype、长度/GQA/位置说明、准备步骤及限制，
同时保留Segment/Page备选的适配清单。它是设计选型，不是断言所有能力已经运行通过或布局全局最优。

### 4.6 Attention Consumer Specification：首版设计依据

**Proposed（设计结果，不是运行PASS）：** 首版采用FastKVzip已有组织方式调用
`flash_attn_varlen_func`。此表将§4.5的首选落实为一个具体Consumer profile：

| 参数 | 首版规格 | 依据/证据边界 |
|---|---|---|
| 工作范围 | Batch1，逐layer，Qwen3-8B，BF16，D=128，单query decode/full-context | §9已有3层/单请求有界执行证据，其余范围及性能Unknown |
| Q输入 | `[8,4,128]`，连续元素stride `(512,128,1)` | 8个KV-head pseudo-sequence，每个GQA group4个query heads |
| K/V输入 | 各为`[sum(Lh),1,128]`，连续元素stride `(128,128,1)` | Head-contiguous目标；源可以不连续，准备复制需显式列出 |
| Head长度 | `Lh>0`；CUDA int32 `cu_seqlens_k=[0,L0,L0+L1,...]`，shape `[9]` | 现有EvictCache.prepare的组织；零head暂不纳入首版执行profile |
| Query长度 | CUDA int32 `cu_seqlens_q=arange(9)`，`max_seqlen_q=1`；`max_seqlen_k=max(Lh)` | Max scalar准备/同步费用以后记录，不假定免费 |
| 算术参数 | dropout0、causal=True、full window、scale=`1/sqrt(128)`；不启用ALiBi/softcap | 原模型full-context单query范围；滑动窗口/位置bias另验 |
| 输出 | `[8,4,128]`还原原32个query heads；`query_head=4*kv_head+consumer` | 保持GQA绑定，不将KV复制四份 |
| Position | Original position在Runtime identity映射中；K已经原位置RoPE，按相同值搬运 | 首版kernel不需要新增8 B/record位置输入；不等于系统可以丢掉位置 |

**Verified（源码依据）：** [prefill准备](../../../FastKVzip/prefill/attention/kvcache.py#L204)、
[decode准备](../../../FastKVzip/math/method/kvcache.py#L166)、
[原始位置RoPE与调用](../../../FastKVzip/math/method/modeling.py#L45)、
[varlen及输出还原](../../../FastKVzip/math/method/modeling.py#L119)，以及
[本地2.8.3.post2接口](../../../FastKVzip/.venv/lib/python3.12/site-packages/flash_attn/flash_attn_interface.py#L1370)。
上述stride是拟形成连续目标时的形状计算，不声称所有现存源tensor已有相同stride。

**Proposed（固定准备次序）：** 绑定本次真实完整snapshot与query→定位每head全部合法cold/protected/new
记录→按规定顺序gather/concat成连续K/V→建立identity/rank对应与实际Lh→准备Q/GQA及长度→等待ready→
调用varlen→还原输出→Reader完成。多个独立源不能通过多个sequence条目变成一个联合softmax。
Prefill后选择只影响其合法生效边界之后的消费，首版不重新计算全部历史prefill attention。

**Proposed（Phase 2预先声明的比较规则）：** 搬运前后K/V、ID、position必须与原selected records独立
索引得到的结果精确一致。Attention固定同一Q/原selected K/V，使用固定参考算法：关闭TF32，
FP32内部计算且先缩放Q的dense结果记为`R32`，`O_ref=R32.to(BF16)`；执行dtype PyTorch baseline
`O_pt`采用下述官方`attention_ref(upcast=False, reorder_ops=True)`算法（缩放K、相同mask/GQA），
不能故意换成误差更大的baseline。Dropout0、无bias/window，softmax及输出cast遵循该参考算法。
R32另保留作FP32诊断；BF16误差门槛比较的是三个BF16输出提升到FP32后的值：

```text
E_fa = maxabs(O_FA - O_ref)
E_pt = maxabs(O_pt - O_ref)
require finite outputs AND E_fa <= 2 * E_pt
```

**Verified（规则来源）：** [FlashAttention v2.8.3官方测试](https://github.com/Dao-AILab/flash-attention/blob/v2.8.3/tests/test_flash_attn.py)
的`attention_ref`和测试断言提供上述算法及相对误差依据；其upcast参考最终也返回原dtype。
**Proposed：** 本profile逐测试例使用该门槛，并另报逐head、
max/mean absolute error和ULP诊断；`E_pt=0`时不静默加floor。FP32参考构造不能从候选状态导出全部数据。
这不是历史16-ULP合同的改写，也不是应用质量保证。**Unknown：** 新路径能否通过；失败时保留原失败，
不能事后放宽门槛而仍称同一次验证通过。

## 5. System Requirements

### 5.1 软件必须维护的最小状态

下表均为 **Proposed**；这是功能责任清单，不要求每项各建一个模块或逐token大目录。

| 状态 | 最小用途与存活期 |
|---|---|
| Selection state | 每scope的当前/至多一个待生效完整snapshot、版本、supersedes与effective_epoch；串行提交，旧reader仅保留固定旧plan排空 |
| Backing/layout state | 源与目标区域、版本、每head长度/offset或page列表、尾部有效数、位置绑定、数据就绪依赖 |
| Allocation state | 目标容量与scratch预留、所有权和待回收区域；不假设原tensor一删mask就释放 |
| Packing state | 未提交/在途/完成/失败task及依赖；有限队列满时工作留在谁处 |
| Attention read plan | 为具体调用选定准确集合和可读backing、consumer布局及准备成本；发布后对该reader保持稳定 |
| Reader/completion state | 尚在使用的旧plan、搬运读和attention读完成事件；用于安全回收 |

**Proposed：** 软件可用事件、版本化对象或等价方式跟踪责任，具体机制后续选择。
尚未packed的合法记录继续保存在源backing；不要求完整硬件Pending FIFO。
新协议关闭已排空任务/epoch，不继承旧wrapper的无限late lookup。已关闭与从未存在分开处理，
也不能由“当前组未包含该记录”推断其非法。

**Verified（历史依据）：** [H2](../hardware_reports/02_rtl_implementation_and_sustained_execution_scope.md)
区分长期页、临时S2服务、组工作区及journal寿命；admission budget限制单次服务量，不能代表总pending。
[H3](../hardware_reports/03_storage_measurement_boundary_and_complete_cost.md)区分信息、接口和物理表示成本。

**Proposed（对新系统的职责判断）：** 下列正确性责任仍要落实，旧实现形式不自动继承。
旧形式的事实依据为[H1](../hardware_reports/01_architecture_and_software_hardware_boundaries.md)至H3，
新形式尚未实现或证明更经济。

| 必须承担的责任 | 旧Route-A形式 | 本阶段允许重新选择的实现 |
|---|---|---|
| 保留且未整理的记录仍可读 | Hot/pending/packed及direct pending endpoint | 源tensor/segment与软件read plan，不要求三个物理模块 |
| 选择与物理布局对应 | R3逐成员关联、M2/P3及R5联动 | 软件编译的任务与版本化布局，不默认两张36×64 compact表或opaque64字段 |
| 新数据就绪后才切换读取 | 固定metadata publication与跨owner交接 | Task completion＋内存可见性＋软件read-plan发布 |
| 页/区域回收不影响合法读取 | 硬件R5分配、generation与reclaim | 软件分配/回收加局部在途保护，不要求完整硬件Page Manager |
| 不把旧引用误认成新对象 | 精确journal与旧接口的late lookup历史 | 明确对象存活区间、版本匹配和关闭边界，不保存无限任务历史 |
| Attention按正确集合计算 | 分源partial/R4协议与外部数值服务 | 先复用已选consumer；必要的适配/合并仍须实现和计价 |

### 5.2 Task与完成交接

**Proposed：** 软件生成batch-level `PackingTask`，最少包含：任务身份、源layout版本、selection
snapshot或mask/index引用、K/V源布局、目标区域/容量、各流边界、目标布局与顺序、源就绪依赖。
算法descriptor与backing的关联在scheduler侧完成，物理源/目标不回写到算法对象。
软件可以一次提交多个layer/head任务；不要求每token host往返。首版out-of-place，不支持原地覆盖、
任意取消或自动重试；后续确有收益再扩展。

**Proposed：** 任务身份绑定不可变的snapshot_version、selection_epoch、effective_epoch及源/目标layout版本；mask/index自身在任务结束前
也保持稳定。源及selection引用从任务排队起保留至完成结果处理及相关访存排空；尚未开始gather也不能回收。
迟到或不匹配completion不能发布已经复用的目标或新版本，不预先规定ID位宽或永久历史表。

**Proposed：** Completion最少报告task身份、写完成/失败、各流实际输出数、写入范围及visibility依赖。
`WRITE_COMPLETE`与Consumer可见性分开：只有所需K/V及侧信息已完成写入、且目标对Consumer可见，
才满足用于发布的成功条件（§5.7）。仅接受写请求或发完最后一个beat不足以发布read plan。
具体硬件done与系统fence如何组合属于Unknown。

**Proposed：** 首个参考交接顺序如下。可用软件屏障实现，无须复制旧跨owner事务网络：

```text
绑定准确snapshot，等待源就绪并固定源存活期
  → 预留独立目标，提交task
  → 搬运完成，目标写入满足可见性要求
  → 核对完成身份、count、范围及输出语义
  → 在算法允许的边界发布新read plan
  → 等待旧reader和搬运读均结束
  → 释放不再被引用的旧区域和任务状态
```

**Proposed：** 故障不发布半成品，保留可恢复的合法源；缺失所选数据显式报错。
有限队列满则延迟接收并由生产者保持任务，不能静默丢弃。未支持的consumer/profile显式拒绝，
不通过Full-KV fallback伪装成同集合执行。

### 5.3 算法epoch与异步搬运的关系

**Proposed：** Packing完成时间不能推迟已选profile要求的首次成熟DROP。新边界生效后，新Attention
必须读取新集合：可从旧backing精确筛选，也可等待新packed输出就绪；这两种方式的成本分别记录。
此前合法启动的旧epoch reader按既定边界排空。旧源的回收同时受gather与旧reader约束。

**Proposed（合成检查例子）：** E0为`F={a,c}, P={b}`，E1为`F={a,c}, P={d}`，b首次最终DROP。
完整S从`{a,b,c}`变为`{a,c,d}`，没有撤销最终KEEP。E1 packing等待期间，
若E1 reader仍直接读取完整E0，就错误保留b且遗漏d。新布局未就绪时应精确绑定a/c/d的源或等待，
不能以“物理整理尚未完成”为理由继续使用旧mask。若d源未就绪，则reader有显式依赖。

**Unknown：** 多流成熟决策批次与逐layer消费怎样同步、可重叠多少工作，以及软件目录/事件的
代价。这里的正确性要求不预设所有layer必须同拍提交，也不允许软件提前使用未来决策。

### 5.4 策略、账本与首轮验证

**Verified（离线模型）：** [R2](../algorithm_reports/02_packing_scheduling_and_amortization.md)
已给出短输出亏损、高cap仍早停、延迟启动仍有负前缀等反例；max_new_tokens不是最低剩余长度。

**Proposed：** 在线策略只用当前/历史状态及明确外部承诺。Trace未来可用于事后账本和oracle诊断，
不能作为在线策略输入。每个策略分支演化自己的布局、任务和已付成本。记录至少包括：

- Task数量、批量、等待时间、每流selected数、源读/目标写、索引/位置/目录及追加重建工作。
- 每次Attention读取的准确集合、字节、适配工作，以及初始化、warm-up、drain和真实依赖。
- 峰值容量`old backing + new backing + scratch + metadata`，包括搬运期间的副本。
- 启动与持续成本、逐前缀回本、短输出/少保留/偏斜等亏损场景；并行阶段按依赖和资源竞争计算完成时间。

**Proposed：** 逻辑payload bytes、按声明粒度估算的事务和实测HBM计数分别记录；Python账本不能
称为真实HBM流量。引擎吞吐上界、仿真完成时间、GPU实测和系统估计也使用各自的证据标签。

**Proposed：** 不做算法总量预算驱逐不等于物理容量无限；仍记录随上下文增长的live rows、峰值副本及可容纳范围。
资源不足须明确停止/报告或等待合法资源，不能静默重新淘汰最终KEEP；不为维持容量引入另一种保存策略。

**Proposed：** 软件参考的首轮检查直接服务于下一步实现，不另建复杂验证体系：

| 检查对象 | 设计要求；已执行子集分别见§9—§13，未覆盖项仍待验证 |
|---|---|
| 集合与数据 | 从原输入和原mask独立构造参考；K/V/position不漏、不重、不串head，不只从候选状态导出对照 |
| 输入边界 | 零/全保留、不同head长度、尾部、warm-up及保护项首次成熟；count以实际集合为准 |
| Snapshot更新 | 完整S/P、F不撤销、DROP不复活；版本/supersedes串行，生效前后reader准确；拒绝不符合合同的成熟KEEP撤销，不要求实现任意REPLACE |
| 连续任务 | 无reset多批周转；completion延迟、队列背压时不提前发布，不覆盖在途源 |
| Consumer | 先验证单query、GQA及位置处理，再扩展多query；按预先声明的数值标准比较 |
| 资源/失败 | 峰值副本与scratch可解释；目标不足、缺源、失败任务显式停止或报告，不静默放宽选择 |

**Proposed：** Phase 1的目标是语义、接口调查与需求定义，当前在首版范围内通过设计复核（§8），逻辑v0作为后续依据。
Phase 2已执行§9最小功能/数值闭环及§10—§13三路径GPU测量/诊断，合理GPU基线与完整回本判断尚未完成，不要求先验收RTL。若Consumer必须大规模重建或无法保持
因果语义，应明确回修布局/接口；若测得瓶颈不在搬运，则调整硬件假设，不默默扩大模块范围。

### 5.5 Phase 1 Task 3的职责与首版执行合同

以下均为 **Proposed（Phase 1设计复核采用的职责）**，不是已接入GPU的专用硬件系统：

| 角色 | 首版职责 | 保留在边界外的工作 |
|---|---|---|
| CPU / Host | 选择request/profile、粗粒度packing策略、资源预算、分配/回收策略与实验配置 | 不默认每step把全部layer/head mask/count取回CPU再逐token往返 |
| GPU Device Runtime | 衔接KVzap/derived完整S/P，检查共同生命周期，维护tensor紧邻identity/位置/长度，准备mask/index、backing、task/read plan和GPU依赖 | 不改变已选profile的Gate计算或最终mask；不承担官方fixed-budget重选；Phase 2先做参考再分离计时区高频实现 |
| 候选专用引擎 | 执行有限batch中的索引、gather/整理/写出，局部buffer/credit与准确完成/错误 | 不承担全局selection、完整Page Manager、无限late-query journal或请求级生命周期 |
| HBM / Memory Infrastructure | 接受声明范围内的读写、顺序与完成/visibility服务，仲裁共享带宽 | 地址可达性、一致性、PHY与外部引擎接入尚未实证；不是免费额外端口/带宽 |
| Existing Attention Engine | 等待ReadPlan就绪，按query/GQA/因果配置读取并报告Reader结束 | 不替Scheduler选择KV或维护全局目录；输入准备与数值边界不自动解决 |

**Proposed：** 一次`Batch-level PackingTask`可包含多个layer/head的有限工作，明确各子流的snapshot、
源/目标和count。首版按批串行，目标预分配，out-of-place；不要求跨批重叠、任意取消、原地覆盖、
复杂journal或多组并发生命周期。多个任务依次无reset周转属于Phase 2正确性范围，不等于多组并发。

**Proposed：** 首版软件以`source-ready → submitted → writes-complete → consumer-visible → plan-published
→ old-readers-drained → reclaimable`描述执行阶段；这些名称不规定硬件FSM。Phase 2使用真实GPU
stream/event建立依赖，先采用保守串行次序；task失败或缺少visibility时不发布目标。
新增或保护项首次DROP生效后必须在新reader前按准确集合处理或等待，不能用旧plan继续计算新epoch。

**Proposed：** `AttentionReadPlan`最少绑定query调用/原position范围、snapshot version、selection/effective
epoch、consumer配置、K/V backing/layout版本、逐head长度/遍历与ready依赖；Reader结束后交还引用。
它回答“本次读什么与从哪里读”，不参与重新选择。部分旧源仍由新plan复用时，只回收没有任何reader、
gather或新plan引用的区域。

**Unknown（部署）：** 主要候选是专用引擎与GPU/Attention共享HBM地址域；尚无选定平台证明可达性、
GPU cache可见性、DMA fence和仲裁。Phase 2 GPU内核可验证软件次序，不能因此宣称未来引擎completion
已实现硬件—GPU可见性。Phase 1必须登记该假设及若不成立时的复制/互连代价，不能默认平台支持。

### 5.6 Minimal PackingTask与AttentionReadPlan：Phase 1设计结果

**Proposed（设计复核采用的逻辑接口v0，非可执行调度器/硬件ABI）：** 一个batch包含有限个stream工作，
每个stream必须与一个完整snapshot精确关联；首版全batch完成后统一发布，不做部分成功发布或跨批并发。
下表是Scheduler的完整逻辑任务，不表示每个字段都成为硬件端口：snapshot、保护类别和算法epoch由软件解释。

| PackingTask字段 | 必须表达的事实 | 产生/保持者 |
|---|---|---|
| `task_id` | sequence实例＋本实例单调batch序号；在途及未消费完成结果期间不复用 | Scheduler；执行者回传原值 |
| `snapshot_refs[]` | scope、snapshot_version、selection/effective epoch的不可变引用；对应已选profile的S，软件侧校验S/P共同合同 | Algorithm Adapter提供，Scheduler绑定；硬件可仅回传不透明task关联 |
| `source_views[]` | KVBackingView对象/内容/布局版本、K/V区域和record定位方式；包括mask/index数据自身的存活 | Runtime / Memory Manager |
| `source_ready[]` | 数据生产完成与执行所需可读性的依赖，不是“已分配buffer” | Producer / Runtime提供，执行前满足 |
| `selection_views[]` | 完整snapshot选中记录的等价有序bitmap/index视图；逐stream边界与实际count | Device Runtime生成，不重新排序score或截budget |
| `destination` | 独占、预留的K/V目标区域、容量、目标layout版本；首版与所有源范围分离 | Runtime分配，Scheduler编译 |
| `output_contract` | Head-contiguous、原始相对顺序、dtype/head_dim、逐head预期输出count及必要身份/位置关联 | Scheduler；Consumer规格约束 |
| `completion_ref` | 回传队列/事件槽的逻辑引用；能够唯一匹配此task，保持至Runtime接收 | Runtime/执行者，不规定门铃或总线 |

**Proposed（首版硬件实际需要的逻辑输入）：** 有限batch的opaque task ID、各子流源地址/offset/stride/dtype/head_dim、
冻结后的最终bitmap或有序indices、独占目标范围/容量、实际输出count及稳定顺序、必要就绪依赖与完成返回位置。
Runtime先满足生产者依赖或映射成平台支持的依赖机制；引擎不解释profile、protected类别、selection/effective epoch或score，
仅执行最终bitmap/index指定的操作。
这些软件关联信息通过task记录追溯，具体ABI和fence仍待后续平台定义。

**Proposed：** `KVBackingView`的最小绑定是`(view_id, content_version, layout_version, scope/record_map,
K/V buffer+offset/stride/shape/dtype, RoPE_provenance, ready_dependencies, lifetime_owner)`。
这些字段都在Runtime侧。ID相同但内容、编码或存活版本不一致时，不能复用旧字节。
首版不设计统一物理地址位宽、页表或逐token硬件目录。

| AttentionReadPlan字段 | 需要的约束 | 责任方 |
|---|---|---|
| `plan_id / query_binding` | sequence、layer、调用号、query原position与GQA query→KV head映射 | Scheduler由模型调用绑定 |
| `snapshot_refs[]` | 本次调用完整S及准确版本/生效边界，不能读入已首次DROP的旧P | Scheduler |
| `consumer_profile` | §4.5首选的形状、dtype、scale、causal/window/position约束和输出还原规则 | Consumer Adapter配置 |
| `read_views[] / lengths` | 精确K/V backing/layout版本、各head长度和累计长度、顺序；首版每head形成一条连续序列 | Runtime绑定、Device Runtime准备 |
| `ready_dependencies` | 完整目标或精确源输入达到consumer-visible；准备gather/concat也在依赖内 | Runtime；Attention等待 |
| `reader_completion_ref` | 这次消费何时真正结束，用于释放plan及backing引用；launch/accept不等于完成 | Attention执行侧回报，Runtime回收 |

**Proposed：** 第一版允许计划生成时尚未ready，但禁止执行或发布为可消费plan；所有长度/位置映射必须
与引用snapshot对应，且该快照已包含本次调用按已选profile加入的new/protected KV，不能直接使用cache-only快照。
若packing基于较早cache state，其completion仍绑定原版本；后续ReadPlan须另外绑定append后的完整输入及准备依赖。
Hot/new与cold来自不同区域时，计划列出准备复制，直到一条合法连续输入形成才调用
首选Consumer。不能仅增加多个`cu_seqlens`条目替代同query的多源合并。

### 5.7 Completion、Visibility与回收的最小执行合同

**Proposed：** 执行者回传`Completion(task_id, snapshot/layout refs, WRITE_COMPLETE|FAILED,
actual_counts, written_ranges, visibility_dependency)`。`WRITE_COMPLETE`要求本任务全部目标写实际完成，
不是只发出请求；它与GPU能否看到这些字节仍是两个事实。用于发布的成功条件为：

```text
Publishable = matched_completion
           AND status == WRITE_COMPLETE
           AND counts/ranges == output_contract
           AND visibility_dependency_satisfied
           AND snapshot_is_next_for_its_effective_boundary
           AND snapshot_covers_current_attention_after_required_append

Reclaimable(region) = no_outstanding_task_reference
                  AND no_inflight_memory_access
                  AND no_reader_reference
                  AND no_published_or_pending_plan_reference
                  AND no_live_backing_ownership_reference
```

**Proposed：** 上述发布判据用于本次ReadPlan：`matched_completion`核对各producer任务原有的
task/snapshot/layout绑定，不改写旧packing任务的版本；`snapshot_covers_current_attention_after_required_append`
检查的是本次ReadPlan绑定的完整快照。若复用较早cache-state的packing结果，后续append/gather/concat等
输入准备也必须ready，不能仅凭旧packing completion宣布整个新输入完成。

**Proposed（回收条件的引用范围）：** Task引用包括已排队、在途及完成结果尚未处理的任务对源、目标和
mask/index区域的引用；Reader包括所有仍合法使用该区域的读者。Backing所有权包括Runtime仍需为当前/待提交
完整集合保留的实际数据，不能因为暂时没有Reader或gather就释放。迁移并安全转移backing映射后可以释放旧所有权，
不要求每个历史逻辑snapshot永久固定旧源。`FAILED`回报本身不证明相关读写已排空，失败源/目标也须满足同一回收条件。

**Proposed：** 首版顺序为：固定snapshot/源及mask-index存活→等源ready→预留独立目标→提交整批→
匹配写完成→满足Consumer可见性→发布新plan，阻止新发起的旧版本reader→已有旧reader与gather排空→
只回收无引用区域。可先停止新旧reader并等待排空后再切换，保守串行实现不要求硬件支持并发版本。

**Proposed：** 失败、错误count、错版本/迟到completion、目标不足或visibility未知均不发布；缺少合法
源时显式失败或等待依赖，不退回不同集合的Full-KV。有限入口满则producer保持未接收task。
合法新增/首次DROP只改变新plan；旧reader继续其合法旧plan，仍被引用的backing不能整体释放。

**Unknown：** 未来硬件的visibility token由何种平台fence/cache协议实现。Phase 2可用GPU stream/event
验证GPU域内次序，不能因此把设备外引擎—GPU的一致性标为Verified。该合同也不证明当前已有任务队列、
生命周期状态机或故障恢复实现。

**Verified（软件API依据）：** [PyTorch v2.7.0 Stream/Event源码](https://github.com/pytorch/pytorch/blob/v2.7.0/torch/cuda/streams.py)
定义record、wait、query/synchronize等接口；wait约束随后提交的工作，不等于CPU已经等待完成。
**Proposed：** Phase 2据此实现GPU域内ready/drain依赖；该API证据不覆盖候选引擎的共享地址或cache协议。

**Verified（本次源码复核）：** FastKVzip的
[`update_flatten_view` launch](../../../FastKVzip/csrc/csrc/cuda_api.cu#L100)为`kernel<<<grid, block, 0>>>`，
没有显式传入PyTorch当前CUDA stream。**Unknown：** 新Adapter若在非默认stream复用该helper，
当前stream上的ready/completion事件是否覆盖其真实执行，尚未运行验证。
**Proposed（Phase 2实现约束）：** 首版可把相关操作明确限定在默认stream，或正确接入实际执行stream并建立依赖；
在此之前不能假定跨stream安全，也不能据此发布ReadPlan、回收区域或给出可靠计时。本轮只登记风险，不修改helper。

## 6. Initial Hardware Hypothesis

### 6.1 候选能力及需要证明的作用

**Proposed：** 主要候选为 **Sparse KV Compaction Accelerator**，在已声明的共享内存条件下
执行软件编译的有限搬运任务。下表是可选择的能力，不要求全部集成，也未选定prefix-sum、lane数、
page大小、buffer容量、端口或频率。

| 候选能力 | 状态 | 要检验的收益假设与代价 |
|---|---|---|
| Mask/index processing | Proposed | 若bitmap为原生输入，减少GPU端扫描/索引生成；若前端已有indices，比较直接索引入口，避免重复compaction |
| Parallel gather | Proposed | 对逐head离散记录保持足够在途读与有效带宽；代价包括地址生成、顺序恢复、buffer和互连 |
| Stable compaction | Proposed | 按规定顺序排出K/V及必要位置；prefix-sum、分块计数或其他网络由输入与代价决定 |
| Segment/page formation | Proposed | 直接产生选定consumer需要的布局；只有page确有价值时才增加页形成逻辑 |
| Burst-oriented write | Proposed | 合并连续目标写、处理尾部并与下一批重叠；评估burst利用率和额外padding，不假设源随机读也自动连续 |
| Local task/buffer control | Proposed | 有限队列、buffer credit、传输完成和错误处理；软件全局管理仍需要硬件准确报告在途事实 |

**Proposed：** 全局Page Manager、长期pending/journal、全局selection、复杂metadata事务、请求级调度
以及专用Attention partial/merge优先由软件或既有设施承担。确有必要的局部仲裁、边界检查、保持状态和
在途完成仍由引擎负责；其成本不能随职责迁移被删除。

### 6.2 尚未验证的关键假设

| 问题 | 状态 | 后续需要的证据 |
|---|---|---|
| Gather是否是主要瓶颈 | Unknown | 合理GPU基线的分项测量；区分selection、索引、payload移动、cache追加及提交同步 |
| 输入不规则性如何落到事务 | Unknown | 基于真实K/V布局、记录大小、run-length、stride及head偏斜的请求/事务统计；不把token不连续直接当作每个标量随机读取 |
| 专用硬件是否优于GPU | Unknown | 相同选择与输出语义，匹配或明确归一化的存储条件；GPU实测与引擎模型/综合分别报告 |
| 搬运能否与Attention重叠 | Unknown | 软件依赖、源/目标生命周期、共享HBM争用与consumer时间模型；不能把两个峰值带宽独立相加 |
| 节省SM能否改善系统 | Unknown | Packing占用和实际并发工作/调度证据；单独少用SM不自动等于更快decode |
| 动态能量和面积是否值得 | Unknown | 真实buffer/端口/外围、索引/目录访问、搬运及同步活动，区分共同设施与增量；不同工艺proxy不直接相加 |

### 6.3 进入架构/RTL前的研究判断

**Proposed：** 首先完成“canonical选择 → 软件task → GPU packing/consumer”的可执行切片，
定位瓶颈并量化专用引擎可改善的空间。可在consumer允许时增加不做持久packing的稀疏读取诊断对照，
检验一次性搬运是否必要。旧Python Route-A用于语义参照，其性能不作为强GPU基线。

**Proposed：** 后续硬件功能应说明改善了哪个被测瓶颈、代价和适用条件；若GPU路径已经接近可用
带宽且卸载/能量价值不足，或consumer转换吃掉收益，应缩减/改变候选而非继续堆叠RTL。
首个RTL至少覆盖多个任务连续周转、真实数据对应和完成交接，避免再次只证明一次首次使用。

**Unknown：** 本阶段没有新的软件原型PASS、GPU吞吐、完整引擎面积/时序、动态能量或端到端收益。
这份定义确立了后续检验的对象，不构成硬件实现或性能承诺。

## 7. Phase 1 / Phase 2研究规划、交接与验收

### 7.1 Phase 1的三个任务：设计与需求定义

以下保留任务要求，设计内容均为 **Proposed**；实际调查/设计交付及当前验收见§8。
所有结果继续更新本文，不另建重复报告。

| 任务 | 输入与具体工作 | 必须交付的设计结果 | 本任务的验收界限 |
|---|---|---|---|
| Task 1：Algorithm Abstraction Interface | 明确一次最终剪枝类算法、KVzap/derived共同保存合同，核对真实输出、完整S/P及四类身份；官方budget只作对照 | 推荐字段及归属、主线profile映射、保护/首次成熟/追加和生效示例；明确系统与硬件分别接收什么 | 能在不改变已选profile最终mask的前提下表达共同生命周期；不要求原样兼容官方fixed-budget或任意REPLACE；无须实现Adapter |
| Task 2：Attention Consumer Interface Investigation | 核查EvictCache、FA varlen/kvcache/paged和FlashInfer ragged/paged实际shape/调用；比较三种布局及位置、GQA、因果和追加 | 至少一个首选Consumer和布局（§4.5），输入/输出形状、必要数据准备、可能复制点、数值比较方案、已实现/API可表达/新适配未验的能力表 | 首选有源码依据，能给出从backing到Consumer的具体步骤；不能仅列API名。新适配运行与Benchmark留到Phase 2 |
| Task 3：System Responsibility and Execution Contract | 明确Host/Device Runtime/引擎/既有服务的职责；梳理串行batch与源/目标/Reader生命周期 | §5的职责、任务字段、Completion/visibility、read-plan发布/回收次序；首版支持/排除项；共享HBM及平台Unknown | 每个交接事实有责任方，故障/未就绪不能被当成功；平台未落定可保留Unknown，但不得暗中假设免费可见性或搬运 |

**Proposed：** Task 1与Task 2可并行调查；Task 3根据两者形成合同，然后回查字段/Consumer是否自洽。
阶段内允许小型逻辑示例和手工接口走查，不启动完整软件原型、模型、GPU Benchmark或RTL。

### 7.2 Phase 1验收清单与当前状态

下列为 **Proposed（阶段验收标准）**；2026-11-16在首版范围内完成设计复核，结果见§8.6。
勾选仅表示设计内容及证据范围已检查，不表示新Adapter/Consumer运行通过。

- [x] **算法类别与统一表达：** 面向成熟后一次最终KEEP/DROP的预测剪枝算法；KVzap/derived输出完整S/P，
  F不撤销、DROP不复活；官方fixed-budget仅对照。系统只消费最终选择，硬件只消费编译后的搬运任务。
- [x] **集合更新：** 采用完整Snapshot，APPEND/REPLACE仅为可选诊断，不要求任意最终KEEP撤销；版本与epoch
  分开，保留cache-state提交→下一append→Attention完整快照的前驱链；不引入DELETE/delta或多版本并发提交。
- [x] **身份规则：** Record ID/Original Position/Compact Rank/Physical Address及内容/布局版本的责任
  明确，已有源能如何提供/旁路维护identity和position有具体方案，不从rank臆造原位置。
- [x] **消费布局：** 首选Consumer、Head-contiguous输入、GQA/长度/位置/causal范围和数据准备步骤明确；
  跨segment、paged、append重建及空head限制可解释，待Phase 2验证内容列明。
- [x] **执行合同：** CPU/Device/引擎职责、batch task、源pin、Completion与visibility、read-plan切换及所有
  task/Reader/plan/backing引用排空条件明确；单请求、prefill后、out-of-place、串行批范围和排除项一致。
- [x] **后续验证安排：** 给出Phase 2的小规模输入来源和获取计划、候选运行平台、同集合数值标准及测量范围。
  缺K/V/Q或logical-position provenance等问题显式列为前置缺口，不以文件/文档检查代替实验。
  KVzap先闭环再测GPU基线，derived迁移后置且不阻断启动；其生成精度由其他对话同步，本项目不安排质量实验。

**Proposed（设计复核采用的结论）：** 已能回答“哪类算法可接入、系统/硬件输入是什么、如何更新、Consumer接受什么、谁负责什么、
首版支持什么、还有哪些假设未验”。这形成后续采用的逻辑接口v0及实验约束；仍不冻结硬件ABI或微架构，
也不把接口设计、历史F2执行覆盖和新Adapter通过混同。

**Unknown（当前尚需验证）：** §3身份旁路维护、selection/effective映射和§4.6比较标准的新运行结果，
以及首批完整K/V/Q与运行环境的可用性仍须Phase 2检查。规则/映射与比较方法的设计已经交付，不等于运行验收。
共享HBM硬件集成可在Phase 1结束时仍为Unknown，只要其对后续结论的限制与成本责任明确。

### 7.3 Phase 1 → Phase 2的交接

**Proposed：** 交接对象是本文中已确认范围的逻辑设计及输入/验证约束，最少包括：

1. 共同不可撤销KEEP规则、完整S/P、身份/版本/生效规则；启动时先明确一个KVzap profile及调用边界，score不进入后端选择。
2. KVBackingView、PackingTask、AttentionReadPlan各自字段、版本关联、batch和完成/回收合同。
3. 首选Consumer、布局、shape/dtype/长度/GQA/RoPE/causal范围，必要的准备复制与不支持项。
4. 小规模输入计划、独立same-set dense reference构造方式、拷贝应保持的精确数据对应和Attention数值标准。
5. KVzap最小闭环→GPU基线的任务/测量范围、部署假设和执行前待确认项；不要求先实现第二Adapter。
6. 后置derived迁移的输入/profile、外部质量结论引用及Unknown；它们不作为KVzap启动条件，不将官方budget变成本项目实现任务。

**Verified（输入范围）：** R1的predictor-only trace可以提供score/mask结构，但本身不等于完整K/V/Q
执行样本。F3/derived外部记录可提供主线输入参考，F2保留作历史/接口参照；均不意味着完整K/V/Q或环境已可用。
**Proposed：** Phase 1只做源格式/位置和可用性调查，不下载权重或生成样本；Phase 2再按确认计划获取
少量完整数据。合成边界用例与真实算法输出分别标记，不能用合成输入冒充真实Adapter已验。
KVzap首批输入须包含同次执行的Q/K/V、最终选择、身份/原位置及调用边界；先核查已有完整制品，缺失时再按后续授权捕获。
KVzap启动只依赖其所选profile的输入与环境，不等待derived精度、Adapter或F2/F3远程数组。

**Proposed：** 若Phase 2发现字段缺失、Consumer不兼容或数值合同不成立，回到本文明确修订范围/版本，
再继续受影响路径。只更换数据布局不授权更换已选profile的mask、阈值、保护规则或Gate计算组织；
采用derived是本次已明确的保存策略适配，不等于后续可在系统实验中继续变更其选择。

### 7.4 Phase 2的三个核心任务与后置迁移：Software Reference & GPU Baseline

以下为实施与验收计划，设计仍为 **Proposed**；§9记录Task 1＋2，Task 3 Boolean/Index子集结果见§10/§11，持久更新执行见§12，分项诊断见§13；后置迁移未启动。Phase 2不以设计文档
替代可运行参考，也不以GPU必须缓慢作为研究目标。
当前核心探索只用KVzap，接口继续遵守§3共同保存合同；不为尚未接入的derived增加专用状态或调度分支。

| 任务 | 要实现的内容 | 必要验证与输出 |
|---|---|---|
| Task 1：KVzap Adapter and Software Reference | 先将一个明确KVzap profile的最终选择接为完整S/P Descriptor，绑定KVBackingView，生成PackingTask/AttentionReadPlan并实现串行共同生命周期 | KVzap mask不变，K/V/ID/position精确关联；覆盖初始保护、新增、P首次成熟KEEP/DROP、F追加、完成交接及Reader排空；不要求derived Adapter |
| Task 2：KVzap Attention Consumer Adapter | 按§4.5首选varlen＋Head-contiguous接通KVzap输出，形成从真实选择到Attention及回收的最小闭环 | Per-head变长、GQA/输出还原、单query因果、自身新K/V、合法选择后重复读取及更新后准确集合；独立same-set dense数值比较，记录准备/重建和数据寿命 |
| Task 3：KVzap GPU Packing Baseline and Bottleneck Analysis | Task 1＋2闭环通过后，实现Boolean mask＋gather、index-based gather＋compact、persistent layout＋增量追加；Consumer允许时增加sparse access诊断 | 固定同一KVzap profile/输入/选择/布局/Attention语义；测分项、复制/峰值、启动/追加/重建/同步和亏损例，判断硬件机会；不等待第二前端 |

**Proposed（执行先后）：** 第一段为Task 1＋Task 2的KVzap最小软件闭环，必要GPU调用只用于功能/数值检查；
第二段才开展Task 3的GPU性能基线，不对未通过闭环的配置给性能结论。首次执行前固定KVzap profile及
selection/effective边界，原生post-hook与研究重放路径不能混成同一次执行。真实输出可截获/replay，是否运行完整模型取决于后续范围，
不默认先跑大模型/完整serving。旧research共享计算可复用，不能因复用旧类而继承全部Route-A接口。

**Proposed（后置：FastKVzip-derived迁移与兼容性验证）：** 在KVzap闭环与GPU基线之后，待derived保存策略/参数
稳定且相应输入可用，再增加第二Adapter；外部精度结果仅同步引用，不在本项目重跑。重点验证完整S/P、身份/位置、
生效边界能否接入同一Runtime、PackingTask和Consumer，不为该算法重建后端。
先做少量真实选择及有界更新/同集合数值检查；若密度、head偏斜或决策批次带来不同瓶颈，再补代表性测量，
不默认复制KVzap全套矩阵。迁移未完成不阻断KVzap探索；跨算法兼容性实证须等迁移验证通过后才能提出。

**Proposed（本对话明确排除）：** 不运行derived自由生成准确率、阈值校准或与官方fixed-budget的任务质量比较。
这些由外部研究同步；本Phase 2的“数值正确”指固定同一Q/K/V/最终集合下搬运与Attention对应，不指任务精度非劣。

**Proposed（数值与身份）：** 搬运结果的K/V值、ID及position应与已选profile原始输出mask索引得到的参考精确对应；
Attention在固定同一Q/K/V/选择下按预先选定FP32及执行dtype标准检查。不得从候选状态导出全部参考，
也不以token/argmax相同替代数值检查。独立自由生成的mask漂移和任务质量另行研究，不能混入搬运正确性。

### 7.5 GPU基线的公平性、测量和回本

| 路径 | 状态 | 公平实现约束 |
|---|---|---|
| Boolean mask＋gather | Proposed | 当前使用已选KVzap最终mask；布尔选择通常已包含索引/整理与拷贝，融合的费用如实记录，不再重复计一次“compaction” |
| Index-based gather＋compact | Proposed | 从同一mask构造等价有序index并计构造成本；若输入本来有index，另外给出相应边界，不能只让该路径免费获得indices |
| Persistent layout＋incremental update | Proposed | 保持同一准确集合；测F追加及P推进/首次DROP，计连续布局边界迁移和历史复制。不要求任意成熟KEEP撤销的复用优化；紧凑格式不支持零复制时记重建，布局/Consumer变体单列 |
| 无持久packing的sparse access | Proposed（条件性） | 仅在Consumer真正可表达同集合时执行；需要每次gather或merge则计费，若接口不支持，记录限制，不静默改变Attention集合 |

**Proposed：** 三条主要路径先用同一输入、保留集合、输出布局和Consumer。布局/Consumer变体的
微kernel比较与包含适配的完整执行比较分开；当前运行相同KVzap profile的现有GPU路径作为实际参照，
旧慢Python参考不能代表合理GPU基线。Full-KV属于不同集合的系统基线；官方fixed-budget只引用历史/外部对照，
不在本项目安排其生命周期实现或任务质量实验。

**Proposed（需实际记录的测量）：**

| 范围 | 测量和解释 |
|---|---|
| Mask/index、gather、compaction | 分别标明输入已知条件、融合kernel边界与可分计时；不能从源码行数推时间 |
| Tensor rebuild/copy、decode append、保护成熟 | 记录历史重复复制、cold追加、P推进、分配/迁移及生效等待；不能只测首次packing，也不预设F只增就没有历史重建 |
| Attention及输入准备 | 单独与合并区间都报告；计cu-length/max-length准备、reshape/concat、GQA还原及必要mask/merge |
| 提交与同步 | GPU段用适当CUDA events，Host段用host clock；说明stream、warm-up、reset、计时范围/重复次数和同步点；不把Profiler开销混入正常重复计时 |
| HBM统计 | 区分逻辑读写bytes、声明事务估计与可获得的真实计数器；不可获得的counter明确Unknown，不用payload bytes冒充HBM transactions |
| 显存和资源 | 报old＋new＋scratch＋metadata峰值、allocated/reserved及初始化基点；能获得时报告SM活动/占用，不能仅从卸载假设推资源收益 |
| 动态能量 | 如有合适设备计量，说明范围/分辨率/空闲基线；不可获得则保留Unknown，proxy不冒充实测，也不能直接得出新硬件能量优势 |

**Proposed：** 代表性范围至少覆盖：合法prefill后一次整理、不同head长度/保留密度、短/长复用、
decode新增、P首次成熟DROP和F追加，含少量实际前端输出；合成边界补充零/全保留、尾部及强偏斜。
运行前选定小规模点和重复数，不将每个组合当作独立真实请求，也不自行扩成大规模采集。

**Proposed：** 回本针对相同观察范围，比较“准备/packing＋更新＋提交同步＋后续消费”与可行的
不持久packing/重建读取路径，分别报告容量、时间、资源和能量；另与Full-KV报告系统观察。
串行首版可按同单位累计成本，存在重叠时按真实依赖/竞争解释完成时间，不直接相加嵌套区间。
报告逐前缀回本和失败窗口；在线策略不能使用已知未来输出长度，max_new_tokens仍只是上限。

### 7.6 Phase 2核心探索验收、后置迁移与Phase 3交接

以下标准为 **Proposed（验收标准）**；实际完成项以§9—§27明确的运行/模型证据及边界为准，§28新增的是职责审查和设计，不是运行验证。不能把组件检查或条件模型当完整核心探索通过。先验收KVzap核心探索：

- [x] **生命周期正确（§9有界切片）：** Task 1已选KVzap profile选择不变，完整S/P/身份/backing正确；连续串行批、初始保护、新增、
  P首次成熟KEEP/DROP、F不撤销、DROP不复活和Reader回收实际验证，无提前发布/释放或静默fallback；任意成熟KEEP撤销不作为通过项。
- [x] **消费正确（§9有界切片）：** Task 2用KVzap输入实际接通首选Consumer，per-head变长/GQA/位置/RoPE/causal/单query及
  prefill后重复读满足同集合数值标准；逐帧全量重建的复制路径明确，峰值测量另见§10，不将§9功能通过当作显存验收。
- [x] **GPU基线已建立且可比（§18声明合同内）：** 同一真实KVzap轨迹上的Full-KV、Boolean、Index、Tensor＋concat及Paged独立计费、计时与峰值已复核；
  Paged的布局/Consumer差异单列，不隐藏源维护或重建。已接通Consumer尚无从原dense直接按任意逐record mask零packing读取的路径，
  不将Paged当作“不做packing”对照；最优软件、其他Consumer和端到端公平性仍未证明。
- [x] **代表性GPU基线有界验收并冻结（2026-11-24）：** §27.9的Full／原Batch／Local三路径在指定4k/257、单请求三层、单stream范围满足下表五Gate；按用户决定冻结，状态为**Qualified GPU Baseline — Frozen（限定范围）**。
  §27已经实测回应原Paged通用重建/多小操作的结构性缺口；§26.11另补现有CUDA head追加机制的独立成本对照。
  此项不表示最优GPU、完整Phase 2或专用硬件收益已验收。未来硬件主张若改变共同软件策略，仍需相应GPU控制，不能独占公共改善。
- [x] **瓶颈可定位（§25当前B实现，有界）：** 分项与完整范围测量一致，selection/index、搬运、历史重建、Attention准备、
  append、同步各有归因；计数器/能量不可获得时明确缺口，不伪造硬件统计。
  §19已定位当前Paged显著CPU计划/检查及多小操作提交，并识别实际同步；全历史检查与有界tail计划的内部份额、必要优化后的剩余成本仍待验证。
  §20首轮CPU去重已有有限净收益，剩余工作及可改善预算仍非硬件下界，不以继续微调直到获胜作为阶段要求。
  §23 B进一步确认批量合同减少当前费用，仍有非融合小操作/nonzero同步；§24不将8步Profiler外推为普通257步的保留软件/Consumer分项，后者仍Unknown。
  §25随后完成完整257步Host与设备归因：普通/Frozen对照、逐步raw数值和当前合同分项通过；未来引擎r/h、真实HBM/能量和其他输入仍Unknown，不将当前费用当GPU下界。
- [ ] **回本与硬件空间可判断：** 给出有效区域及亏损例、主瓶颈、专用硬件可改善的工作量/时间或资源上界，
  以及其必须承担的带宽、buffer/在途、命令、适配和同步义务；不要求此时已有引擎面积/PPA。
  §24已形成同任务条件预算、短输出否决及资源需求；实际r/h、共享内存接入和可兑现Beff未闭合，故不将条件区域升级为硬件必要性或完整验收通过。
- [x] **结论范围准确（§18本次有界复核）：** 核心探索结论限于已测KVzap profile/workload；不要求derived迁移通过或质量结果已到位，
  也不据此宣称跨算法实证兼容。derived质量引用外部结果/Unknown，本项目同集合通过不宣称质量通过。
  不同策略的容量变化不归因于搬运硬件，不因物理资源不足静默淘汰最终KEEP。

**Proposed（2026-11-23采用的Baseline Acceptance Gate）：** 依据
[Drive讨论第十五节](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)，
Phase 2的目的是获得可信的GPU执行成本并判断硬件机会；稀疏GPU路径慢于Full也可以合格。
采用“正确参考→代表性GPU基线→硬件机会/预算→针对具体主张的有限GPU挑战→Phase 3”推进，
不将全Runtime优化、重写Attention或穷尽kernel参数作为阶段前提。

| Gate | Proposed验收要求 | 当前证据与最小待补项 |
|---|---|---|
| 1 Correctness | 原生选择、W128及成熟/生效边界、ID/原位置、K/V顺序、same-set Attention和完整更新生命周期正确，不免费预知未来决定 | Verified：§27.9三路径真实验证及3,072条唯一目标链通过；§26.11的helper另有独立raw验证，不继承旧PASS |
| 2 Cost Completeness | 在共同起止点计必要源维护、初始化、分配、当前mask/index与metadata、筛选/追加、上传、Consumer、提交/同步及范围内回收 | Verified：§27.9累计计时、36个私有峰值窗口及释放闭合，首次JIT分离；§26.11另有完整helper总账。共同Adapter/输入驻留等排除项不变，不改称整模型端到端 |
| 3 Implementation Credibility | 使用现有GPU能力，或对可能改变硬件结论的主导性低效补一次结构性对照；不能仅以大量可合并小操作证明融合硬件价值 | Verified（限定范围）：§27利用成熟KEEP/DROP将原42 kernel/步改为更新3＋Attention2，减少通用重建，实际收益已测；§26.11验证现有CUDA追加helper。残余Python/提交成本不是GPU下界，不因负结果继续无限优化 |
| 4 Bottleneck Attribution | 区分共同软件/安全、数据执行、Consumer与交接；分开Host span、Runtime、真实设备活动、逻辑payload和HBM事务；重叠费用不相加 | Verified（Local有界）：§27.9.3区分Host任务/检查/调用、KEEP同步、设备更新及Attention；Driver漏归属已离线核对，插桩扰动单列。Unknown：helper分项、HBM事务、未来引擎保留费用，不能把所有Host费用归硬件 |
| 5 Reproducibility & Scope | 保存版本、原输入、环境/命令、选择与数值门槛、组间轮换/配对、全部样本及统计范围；明确模型/层/长度/步数/Consumer，允许负结果 | Verified：§27.9/§27.10现有启动代码包、原结果和协议保留；§26.11独立保存helper制品，不拼接排名。未锁频、采样限制及原六head真实新生KEEP覆盖缺口继续登记 |

**Proposed（状态解释）：** 仅功能/诊断证据标为`Functional/Diagnostic Baseline`；存在会明显改变硬件判断的
执行缺口时标为`Competitive Baseline Pending`；五Gate在指定范围均满足后才标为
`Qualified GPU Baseline — Frozen`。冻结不是GPU极限证明或Full胜出证明。
每个未通过Gate记录主要缺口及最小补证，不用不断增加小优化维持无限Pending；新路径的Gate状态须以实际运行填写。

**Proposed（两种公平性与三类对照）：**

- **机制公平：** 对明确硬件任务，GPU和引擎保持相同选择、布局、任务边界、软件策略与Consumer。
  批任务/驻留metadata等公共改善双方均可用；若硬件主张Paged更新，连续helper不替代同Paged任务的GPU挑战。
- **系统竞争公平：** 同一算法和输入下，与可行Index、连续helper等合理GPU系统路径及Full比较完整成本。
  跨布局/Consumer的差额属于整个候选系统，不能全归某个追加kernel或硬件数据通路。
- 独立same-set oracle负责正确性，代表性GPU执行负责成本，Full负责系统回本参照。
  Full保存轨迹重放不等于独立Full模型生成；FastKVzip完整模型8192步和本项目单层257步不能共用性能分母。

**Proposed（Gate 2的具体边界）：** 沿用当前“post-prefill原始K/V及canonical S/P已就绪→
N次Attention完成、对应post逻辑提交”的合同。模型/predictor、共同Adapter和输入H2D一致排除；候选当前任务/索引/长度准备均在内。
中途旧backing的安全释放计入各自执行；终态仍持有当前Cache和最后输出，不虚构N+1次整理。
独立峰值窗口的最终释放用于泄漏/所有权核对，位于计时终点之外，不能宣称已测请求退出总时延。
若以后研究请求级销毁成本，须给所有对照共同扩展终点，不能只改一条路径。

**Proposed（阶段终点与停止规则）：** 取得至少一个范围限定的合格竞争性基线，解释已测正常/较长上下文的回本或亏损，
并针对明确候选硬件任务给出同任务GPU挑战、非零保留软件/交接费用、敏感性和继续/缩小/否决判断。
§26.11的4k/257 helper对照已完成；当前按§28先完成职责/KEEP交接及合同设计，后续经授权只做一版设备驻留执行对照，再区分系统组织S与硬件增量H。新合同下16k/32k是否必要由预算敏感项决定，不把旧快照或FastKVzip 64k Prefill收益当持续Decode证据。
完成一版最小适配、正确性、同轮总账和主要归因即停，慢于Full也可完成。
冻结后只有可能直接推翻某项硬件贡献的热点才触发一次有限补证，不自动进入新布局、Paged融合、长输入或RTL。
尚无真实SM/能量证据时，不能将延迟失败自动改称资源/能量成功。

**§13阶段复核（保留当时状态；后续当前验收见§18—§24）：**

| 工作 | 状态与当前结果 | 尚未完成的部分 |
|---|---|---|
| KVzap Adapter与串行软件参考 | **Verified，有界通过。** §9真实Q/K/V/mask接通Descriptor、Backing、Task、ReadPlan及完成/回收；原生post-hook边界不变 | 未替换原模型Cache，串行参考不等于异步部署Runtime |
| Attention Consumer | **Verified，有界通过。** 同一保留集合下的逐head变长、GQA、位置对应及单query FA通过既定数值门槛 | 其他模型/profile、多query、零长度head等未覆盖；无需为继续当前单query探索先扩展这些能力 |
| Boolean / Index Gather | **Verified，初测完成。** §10/§11覆盖192及真实4k/16k快照，已有分项、完整计时、峰值和平台复验 | 是每次重新整理的路径；Index不是所有场景的统一胜者，全保留Gather也不是可直接读Cache的Full-KV基线 |
| Persistent packed更新 | **Verified，功能与初测完成。** §12三路径2340项Decode检查通过，已有8/32/128步累计费用与复制账；直接参考未回本 | CPU历史集合/位置循环及逐head再flatten的重复复制仍在，不代表合理优化GPU实现 |
| 分项瓶颈诊断 | **Verified，已有测量。** §13的780步插桩路径等价，并区分CPU span、提交区间与真实CUDA活动；**Proposed归因：** 高保留层17主要受CPU历史集合/位置维护影响 | 尚未用最小优化复测因果与剩余瓶颈；低保留层的提交/小操作开销不能照搬层17归因 |
| 系统比较与硬件交接 | **Unknown，未验收。** 现有ready-source测量合同及其限制已明确 | 源Cache维护计费未统一，Full-KV系统对照、合理GPU路径的回本区域和硬件可改善上界尚未建立 |

**Proposed（后续最小执行顺序；随后用户已授权逐步调整，首步实施与复测见§14）：**

1. 先按§13.4将Python列表/set/逐记录位置循环改为整数Tensor批量处理；保持Snapshot、原mask、F/P、native生效边界、Head-contiguous布局与FA不变。
   用现有参考检查selector、K/V、ID/position和Attention，再复测同一8/32/128轨迹，计入真实CPU、上传及同步费用。
2. 根据复测结果决定是否消除逐head拼接后再次flatten的历史复制，优先用现有PyTorch直接写最终目标；不预先要求自定义CUDA或更换Consumer。
   CPU费用减少后才判断剩余搬运、分配、小kernel和提交开销，不能把原参考的全部慢时间当作硬件收益。
3. 形成可供架构判断的对照前，统一各路径的源Cache追加/维护边界；保留ready-source组件测量，另计实际生命周期成本。
   补充有效Full-KV执行对照，以及少量超过128步、实际覆盖Decode新建记录成熟的轨迹；报告准备、持续更新、Attention及峰值，重新判断回本。

**Proposed（后续验收重点）：** 不以Persistent必须获胜为通过标准；应能说明合理GPU路径的性能、亏损条件、
剩余瓶颈和专用硬件可能改善的部分。Full-KV属于不同选择集合的执行对照，不能替代same-set dense数值oracle，
也不能直接使用旧输入中被fake-key覆盖的DROP K。重放输入常驻显存须与实际live Cache及scratch分开；
只有将来需要模型级端到端或真实模型显存结论时，才必须接管原模型Cache，当前不扩为完整Serving。
FastKVzip-derived迁移仍后置，完整模型在线集成、多请求服务和其他Consumer不作为下一轮最小优化的前提。

**Verified（当前授权子集，§10/§11）：** Boolean/Index已有本地192-token及远程192/4096/16384-token的正确性、
分项/完整计时与峰值；远程共45份真实层调用输入×2路径=90项通过，保留配对event/wall及同期GPU状态。
这覆盖了指定长上下文的快照整理，不是持续Decode或独立多请求覆盖。当时完整核心探索未通过：
§12进一步完成第三条直接PyTorch持久更新及指定4k/16k轨迹的三路径比较，已测前缀未回本；
但源Cache维护未计入、路径未优化、条件性sparse access及完整部署比较未闭合，不能把这些有界结果视为完整核心探索通过。
§13进一步定位高保留层17的CPU历史集合/位置处理瓶颈，获得实际CUDA活动与配对插桩扰动证据；软件优化及其复测尚未开展，不能将原参考的巨大开销直接当硬件机会。
随后§14已完成Tensor元数据优化及同轮配对复测，确认高保留层显著改善而三路径中仍未回本；§15直接写出虽减少复制却更慢，保留Tensor＋concat作当前持久主配置，完整系统费用仍未闭合。
§16/§17进一步定义统一生命周期起止点并实现独立source维护、Paged直接消费和真实257步功能验证；该轮尚无新计时/显存峰值。
§18随后完成独立生命周期测量与复核，五路径在单请求/三层/固定容量/串行合同内可比，已测4/128/130/257步均无时间回本，
故“基线可比”现已在上述范围勾选。Paged当前分项及可改善上界仍Unknown，“瓶颈可定位”和“回本与硬件空间可判断”保持未完成；
不能把旧§13诊断直接套用为新Paged路径的归因，也不能从约18倍慢推定相应硬件加速空间。
§22/§23后续完成同入口Consumer控制与批量任务候选；§24离线预算给出继续/否决线，未运行新GPU实验。
C的条件预算有界完成，完整Phase 2核心验收仍受上述保留/交接费用与部署缺口限制，不以未执行derived迁移为阻碍。

**Proposed（后置迁移单独验收，不作为KVzap核心通过条件）：**

- [ ] derived的稳定profile、真实选择及必要数据可用，外部质量状态明确标注。
- [ ] 第二Adapter复用共同Runtime/任务/Consumer，S/P、身份、位置、生效边界及同集合数值检查通过；适配差异如实记录。
- [ ] 跨前端兼容性结论限定在实际覆盖范围；需要时补代表性测量，未做迁移前保持泛化Unknown。

**Proposed：** KVzap核心探索应先回答：参考是否正确、GPU能否执行相同组织与计算、主要开销在哪里、
packing何时回本、专用硬件可能改善什么及需要支付哪些成本。结果可以是“GPU已足够高效，硬件机会不足”，
这仍是有效研究结果。若某核心适配失败，记录失败并回修Phase 1，不能宣布通过后继续硬件实现。

**Proposed：** 交给Phase 3的是实测瓶颈、适用输入范围、硬件所需服务/状态及允许成本预算/敏感性，
不是GPU时间自动换算的RTL性能。KVzap证据足以支持其已测范围内的硬件架构探索，不把后置derived迁移设成前置门槛；
跨算法泛化仍待迁移验证。硬件的吞吐、面积、时序、外围与能量仍需后续独立实现/评价，后续阶段不在本轮启动。

### 7.7 关键Unknown与是否具备开始条件

| 当前Unknown | 应在哪里解决/约束 |
|---|---|
| 身份/位置及selection/effective映射在未测profile和derived中的适配 | KVzap已测切片见§9/§12；其他profile和derived留待后置验证，不由KVzap通过推定 |
| 首选varlen的零head/multi-query/window等扩展 | KVzap单query已按§4.6规则有界通过；其他扩展单独验证，不阻断当前基线优化 |
| hot/new与cold同Consumer消费时，如何减少历史重建并保持准确集合 | §17/§18直接消费cold＋tail，§23批量候选仍需有效tail更新/固定scratch；§24流式免中间量仅为模型，GPU同样可融合，不承诺零复制 |
| 未来保留软件/Consumer、引擎提交/可见性成本及跨平台稳定性 | §25已测当前B完整257步CPU任务/Host调用与设备活动；这些重叠观察不能直接相加为未来r，平台h与融合执行后成本仍Unknown |
| FastKVzip追加helper的可用二进制、CUDA stream和新KVzap路径正确性/成本 | §26优先连续候选；本地当前venv未发现helper/FA，远程现有环境需运行前只读核查；不改依赖或假定可执行，首版规划默认stream |
| F2/F3远程原始数组的当前可重读性 | §8.1保留历史读取和先前SSH失败；不阻断KVzap启动，后置迁移确需时再检查，不绕过校验 |
| 引擎共享HBM地址、GPU cache可见性、fence与争用 | Phase 1 Task 3显式约束；平台支持与真实集成后续验证。GPU内实验通过不消除此Unknown |
| 主瓶颈与回本、硬件性能/能耗/资源收益和完整成本 | Phase 2提供实测依据/预算，Phase 3及后续再验证硬件；Phase I模型/DC不替代 |
| FastKVzip-derived任务质量与候选阈值的质量有效性 | 由其他对话验证并同步明确profile结果；本项目仍测系统容量/成本，不把接口/同集合通过当作质量PASS |
| 共同后端是否已实证跨算法兼容 | KVzap闭环/基线仅证明已测KVzap范围；derived后置迁移通过后才能补充跨前端证据，不提前宣称泛化 |

**Proposed（阶段边界）：** 以上为后续采用的计划。当前Phase 1在首版范围内通过设计复核，具体结果与缺失见§8；
逻辑v0已用于§9 KVzap最小软件闭环、§10/§11两条GPU Gather基线，以及§12/§13持久更新与诊断。
随后用户授权的软件首步优化见§14；derived迁移及Phase 3未启动，不从小规模软件运行推导硬件集成、收益或ABI/微架构冻结。

## 8. Phase 1正式设计结果与验收报告（设计复核通过）

初次调查：2026-11-13；验收复核与修订：2026-11-16。本节记录§7三项任务的真实输出、设计结果和证据分级。
§8.1的远程原数组读取均为首次调查的历史证据，先前复核的访问限制另列；A的本地gate投影在此前复核已再次核对。
本次兼容性修订不重新读取数组或重试远程。A/D支撑主线生命周期说明，B为原prefill参照，C为明确排除的官方budget对照。
§7保留任务与验收要求。**Phase 1设计复核当时没有实现Adapter/参考/Consumer或运行模型、GPU、RTL、仿真、综合。**
当时已有NPZ/JSON的CPU读取属于证据调查；设计复核不升级为实现Verified。随后Phase 2的实际工作独立记录在§9。

### 8.1 Task 1：真实输出、集合变化与Descriptor映射

**Verified（来源/解析）：** 下列位置均为zero-based，区间`[a,b)`左闭右开。所列集合公式是完整集合，
不是省略号预览；A由完整保存gate字段与hot规则精确投影，B/C/D与直接保存的完整集合数组核对相等。
新统一scope、snapshot版本和Record ID命名属于
**Proposed映射**，不是旧制品原生字段。对这些线性trace，Adapter可将已保存的logical/cache position
显式映射为稳定record_serial；该数值映射不改变§3.4的四类概念区分。

**A．KVzap当前研究profile：真实gate输出上的确定性投影。**

本地来源为
[replay_mask_events.npz](../experiments/route_a4146_replay_source_all_layers_budget512_01/replay_mask_events.npz)、
[来源manifest](../experiments/route_a4146_replay_source_all_layers_budget512_01/a41_replay_mask_source_manifest.json)，
及引用同一replay source的
[既有配对结果](../experiments/route_a4146_qwen_all_layers_allheads_budget512_quantization_aware_pages_01/a4146_qwen_alllayer_allhead_quantization_aware_native_storage_page_state_manifest.json)。
Request为`builtin_retrieval_trace`，268,992条事件＝36层×8 heads×934位置；每流位置唯一且连续0…933。
CPU核对layer0/head0的934条保存事件`keep == (saved_score >= -4)`，不重新预测或更改threshold。

取layer0/head0，q927与q928的共同成熟KEEP集合完整为：

```text
C = {0,73,76,147,150,221,224,295,298,369,372,
     443,446,460,531,534,605,608,679,682,753,756}
S927 = C union [800,928)   # 150 records
S928 = C union [801,929)   # 150 records
removed = {800}; added = {928}; intersection_count = 149
```

**Verified（既有真实决策＋确定性集合投影）：** 此处用NPZ实际keep与研究参考的hot128规则得到
append/maturity后的完整集合。Position800保存score为−5.0625、keep=false，离开hot后被删；928为
−5.46875、keep=false，但仍受保护。C未撤销，完整集合有旧保护项移出且count仍为150；旧稿称其集合关系为REPLACE，
本次只将其解释为保护记录800首次成熟DROP，不据此要求任意最终KEEP撤销。
该源保存字段为`layer/kv_head/cache_position/keep/score`，没有直接保存逐调用完整visible mask；
因此这不是直接捕获的原生DMSPress当前attention集合。

**Proposed（真实输出的接口实例）：** scope绑定此来源执行/layer0/head0，令v0对应S927、v1对应S928，
`supersedes=v0`，`P927=[800,928)`、`P928=[801,929)`，`F927=F928=C`；这些P/F名称是新接口映射。
完整S/P足以表达此次更新，无需update_kind字段。Selection引用所消费的原gate事件，Effective Boundary采用
`kvzap_research_replayed_same_mask`的append-before-current-policy-attention边界（q928），
不能改标为原生post-hook“下一forward”。原生`kvzap_native_post_hook`按§2/§3.5另行描述。
**Unknown/缺失：** 本例没有K/V/Q、真实字节地址或原生DMSPress逐调用完整visible数组；不能由它验证
新KVBackingView、Consumer数值，也不能推断两种profile在当前调用时点完全等价。

**B．原FastKVzip Prefill参照：直接读取保存的selected positions。**

**Verified（2026-11-13远程原始制品读取；本次复核未重读）：**

```text
algorithm_new:/home/myserver/san/zsy/zsy_2/Cache/FastKVzip_F2/results/
  fastkvzip_f2p_prefill_lifecycle_20261103_r4/summary.json
  fastkvzip_f2p_prefill_lifecycle_20261103_r4/trace_arrays.npz
keys: epoch_0_layer_1_head_5_after, epoch_1_layer_1_head_5_after
```

取layer1/head5，保存数组为int32逻辑位置：

| 原记录 | 完整selected set | Count |
|---|---|---:|
| Epoch0 after | `[0,28) ∪ {7118} ∪ [11904,16000)` | 4125 |
| Epoch1 after | `[0,28) ∪ {7118,12824} ∪ [15932,20028)` | 4126 |

**Verified：** 交集98，旧集合撤销4027，新增4028即`[16000,20028)`。旧成熟KEEP7118仍在，
12824从旧window进入成熟KEEP；完整集合有旧保护项首次成熟DROP，同时新增更多记录，旧稿诊断为REPLACE。原配置sink28/window4096，
新成熟cohort分别`[28,11904)`及`[11904,15932)`，pair threshold严格`>`。
[wrapper源码](../../../FastKVzip/prefill/model/wrapper.py#L196)先完成chunk forward再prune，
epoch1 after不能用于刚完成的chunk attention。

**Proposed（接口实例）：** scope为该run/layer1/head5；将prune1前最近完整状态命名`p1_pre`，
prune1后为`p1_post`，`supersedes=p1_pre, selection_epoch=prefill_prune_1`，无需REPLACE操作字段。
`p1_post`完整selected记录取第二行，original position按保存数组绑定，effective epoch为prune1后的`cache_commit`。
按该profile将sink和recent记录映射为P时，两个采样的F分别为`{7118}`和`{7118,12824}`，没有撤销成熟KEEP。
Epoch0 after仅作历史集合比较，不冒充`p1_post`的直接前驱；下一chunk/query追加新KV后再产生其完整Attention快照。
此映射不把整个prefill重算为裁剪后集合，也不宣称新增了多query Consumer支持。

**C．官方fixed-budget Decode对照：旧mature KEEP撤销与生效边界（非首版支持要求）。**

**Verified（2026-11-13远程原始制品读取；本次复核未重读）：**

```text
algorithm_new:/home/myserver/san/zsy/zsy_2/Cache/FastKVzip_F2/results/
  fastkvzip_f2d_decode_lifecycle_20261103_r1/summary.json
  fastkvzip_f2d_decode_lifecycle_20261103_r1/trace_arrays.npz
keys: epoch_1_layer_2_head_2_after, epoch_2_layer_2_head_2_after,
      epoch_2_layer_2_head_2_before, epoch_2_layer_2_head_2_attention_visible
```

| Layer2/head2保存记录 | 完整集合 | Count |
|---|---|---:|
| Epoch1 after | `[0,4097)` | 4097 |
| Epoch2 before / attention_visible | `[0,4225)` | 4225 |
| Epoch2 after | `[0,4225) \ {1878}` | 4224 |

**Verified：** 相比epoch1 after，epoch2 after交集4096、撤销1878、新增`[4097,4225)`共128。
1878已经成熟。`attention_visible == before`且仍含1878；summary记录该compression forward的
`step_index=128, logical_seen=4225`。结合[post-forward压缩源码](../../../FastKVzip/math/method/modeling.py#L196)，
新集合用于其后调用。原global budget4096是平均目标，本例某head保留4224不违反全局预算语义。

**Proposed（新边界下的归属）：** 删除1878是撤销旧最终KEEP，违反主线`F_prev⊆F_next`合同。
以下完整前驱链保留作为官方对照和时点分析，不要求首版Adapter、调度器或硬件执行该撤销。
需要接入共同后端的FastKVzip使用derived profile；不把本对照重标为derived选择。

**Proposed（修订后的串行前驱链，统一名称不是旧trace原生字段）：** 前两行集合来自上述保存数组；
第三行是按源码“下一单query先追加新KV”的逻辑映射，不是捕获的新输出。假定继续普通线性decode且没有其他更新：

| 版本 | 完整集合与边界 | 前驱与更新 | 选择epoch/消费关系 |
|---|---|---|---|
| `v_pre128` | `[0,4225)`；step128完成append、进入Attention前 | 前驱为step127最近已提交完整快照，此处不展开；不能以epoch1 after跳过中间append | 仍引用compression1；Attention128使用该完整集合 |
| `v_post128` | `[0,4225)−{1878}`；compression2后、下一append前的`cache_commit` | `supersedes=v_pre128`，REPLACE | compression2；可作为packing输入，不直接发布为下一Attention输入 |
| `v_read129` | `[0,4226)−{1878}`；下一步追加position4225后的`attention_input` | `supersedes=v_post128`，APPEND，仍传完整集合 | selection epoch仍为compression2；Attention129绑定此快照 |

`v_pre128`→`v_post128`先完成逻辑提交，再生成`v_read129`，不并发提交多个后继。
Epoch1 after与epoch2 after的差异用于证明旧mature KEEP撤销，不是连续执行的整个snapshot链。

**Proposed（旧通用表达设计的对照实例，非当前v0可接受输入，不是已实现Adapter）：**

```text
scope = (fastkvzip_f2d_decode_lifecycle_20261103_r1, layer2, head2)
snapshot_version = v_post128
selection_epoch = decode_compression_2
decision_available_at = after_decoder_stack_forward_and_compress_post(step_index=128)
effective_epoch = cache_commit(after_compression_2, before_next_append)
supersedes = v_pre128
legacy_set_relation = REPLACE  # 仅历史诊断；不是当前v0必填字段或硬件命令
encoding = ordered_selected_records
selected_records = {(RecordID(scope, p), original_position=p)
                    for p in ([0,4225) minus {1878})}  # complete, count4224
```

此处`encoding/selected_records`保留此前有序selected-ID表示，用于说明真实完整集合；
不只传删除1878的delta，不包含任何物理地址。Original position和serial在本例有显式对应，仍分别存义。
`v_post128`没有本次Reader；不能因其packing完成就把它直接标为Attention129的完整输入。
下一步新增4225后，Runtime还需按`v_read129`准备完整K/V及ready依赖，才能发布该次ReadPlan。
上述时点原则适用于共同保存策略，但本例的成熟撤销能力本身已排除，不能按此例增加首版功能。

**D．FastKVzip-derived fixed threshold：成熟集合单调与完整集合诊断。**

**Verified（2026-11-13读取的离线策略输出，不是官方native decode；本次复核未重读）：**

```text
algorithm_new:/home/myserver/san/zsy/zsy_2/Cache/FastKVzip_F3/results/
  fastkvzip_f3_policy_comparison_20261103_r1/policy_masks.npz
keys: fixed_global_threshold_epoch_1  # bool [36,8,4097]
      fixed_global_threshold_epoch_2  # bool [36,8,4225]
```

取layer13/head2，完整集合`E1=[0,4097)\X`、`E2=[0,4225)\X`，X完整为58项：

```text
X = {13,43,91,135,164,184,224,227,240,268,287,288,291,302,
     377,390,417,435,442,443,444,523,532,541,546,600,612,
     751,755,782,822,862,866,920,984,1061,1062,1065,1083,
     1128,1227,1343,1362,1368,1403,1429,1459,1465,1516,
     1547,1987,2230,2513,2558,2575,2582,2680,3916}
```

**Verified：** E1/E2实际count4039/4167，撤销0，交集4039，新增恰`[4097,4225)`128条。
首次调查直接读取保存mask，没有重算selection。**Proposed映射：** 两个离线采样完整snapshot为t1/t2，
在此离线采样序列中`t2.supersedes=t1`，集合关系可诊断为APPEND；这不是v0操作字段。
P按本profile的first4与recent128显式映射，F取S−P，最终KEEP保持单调；selection epoch指向这份离线replay，不能伪装成
曾经实际执行的候选模型forward。Effective Boundary只是该策略拟遵循的后续消费边界，属Proposed。
此处APPEND是两个采样集合的包含关系；不将`t1→t2`冒充包含每次native decode append的完整在线前驱链。

**Verified（同一制品的反例）：** Layer0/head0的完整集合605→620，旧window撤销113、新增128，
旧稿据此诊断为REPLACE；这些是旧保护记录首次DROP，其mature cold则473→488且旧KEEP撤销0，
仍符合共同保存合同，不要求任意成熟KEEP撤销。阈值为F3 synthetic参考
0.031696561723947525，归一化average budget1229，与官方budget4096不是同一配置。
**Unknown：** F4真实请求候选的质量/部署支持；不能把以上离线APPEND映射称为原FastKVzip等价。

**Verified（访问记录与缺失边界）：** F2/F3上述NPZ无本地独立副本。2026-11-13首次调查经现有
`algorithm_new`配置只读读取，未同步或写入；远程路径不是本机文件链接。2026-11-16验收复核的一次
有界只读SSH访问因`Host key verification failed`失败，未绕过校验或修改SSH配置，本次修订不重试。
因此B/C/D保留为首次读取原制品的历史证据，不能称本次重新独立核对；当前原数组的可重读性仍为Unknown。
本地维护报告/JSON与tracer源码可读，不能替代未读取的远程原数组。现有本地维护入口见§2。
这些集合足以给出真实membership/position接口实例；没有因此验证新Adapter、数据字节或Consumer执行。

### 8.2 Task 1结论：统一接口的支持范围

**Proposed（正式设计建议）：** 采用§3字段及四对象分工，以scope内稳定Record ID表达完整canonical
S/P，附snapshot/selection/effective epoch与supersedes；所有更新均传完整Snapshot。
主线为KVzap/derived的最终KEEP不撤销、DROP不复活；APPEND/REPLACE仅可选诊断。
前端输出已选profile结果，Runtime绑定backing并检查共同合同，Scheduler生成任务与ReadPlan，硬件只执行有界搬运。

**Verified（首次证据调查；此前复核重读A，本次不重读）：** A—D的真实保存输出可列出完整集合，包含protected项首次成熟
删除、旧mature KEEP撤销及真实whole-set APPEND。**Proposed归属：** A/D用于主线映射，B为prefill参照，
C的成熟撤销是排除项而非验收需求；这些历史证据没有被改成新策略结果。**Unknown：** 自动Adapter、K/V关联与多次执行的
正确性尚需Phase 2；本轮没有以四个例子宣称所有合法输入已获得形式证明。

### 8.3 Task 2与Task 3交付定位

| 设计交付 | 本文正式结果 | 当前状态与依据 |
|---|---|---|
| Attention Consumer Specification | §4.6的varlen、batch1、8 pseudo-sequences、GQA4、BF16/D128、Head-contiguous、单query full-context；§4.5/4.6给准备及比较方法 | Proposed设计；§4原API/实际代码/历史执行证据支持调查结论，新路径运行Unknown |
| System Responsibility Matrix | §5.5分别列CPU/Host、GPU Device Runtime、Sparse KV Hardware、Memory Infrastructure、Attention Engine | Proposed职责；旧方案必要性/成本依据为H1—H4，不继承旧M2/R5/R6组织 |
| Minimal Execution Contract | §5.6的KVBackingView/PackingTask/AttentionReadPlan及§5.7的WRITE_COMPLETE、visibility、publication、Reader drain与reclaimable条件 | Proposed逻辑合同；不声称已经有队列/引擎或跨设备fence实现 |

### 8.4 First-version Scope

| 项目 | 设计复核采用的首版范围（Proposed） | 仍需Phase 2或后续验证 |
|---|---|---|
| 算法类别/语义 | 共同合同面向KVzap/derived；首个执行前端仅选定KVzap profile，完整S/P、F不撤销、DROP不复活 | derived后置迁移，不要求双Adapter同时完成；未迁移前不宣称跨算法实证兼容 |
| 执行切片 | 单请求，profile合法选择后packing，source/destination分离，batch级、按批串行，completion后发布、旧reader排空后回收 | 软件参考还覆盖warm-up、decode新增、首次成熟及F追加；不要求任意REPLACE或多组并发 |
| Consumer | §4.6首选；所有合法selected position不晚于query；hot/new/cold明确材料化为连续输入 | 多query、window/ALiBi、零head、任意batch、分源零复制不在首版执行范围 |
| 身份与存储 | 新命名只在Adapter/Runtime；记录原position、内容/表示及layout版本 | 未验证物理地址/真实K/V数据绑定；不固定硬件地址/ID位宽 |
| 排除项 | 任意最终KEEP撤销/官方budget后端、原地覆盖、任意取消、自动重试、永久journal、共享prefix/beam/回滚、多版本并发提交、完整serving | 官方budget只留对照；不支持输入显式报告，不以容量不足静默重选 |
| 质量职责 | 其他对话验证derived任务准确率，本项目引用profile及明确结果 | 本项目保留同集合实现数值检查，不运行质量矩阵、不重复外部实验 |
| 执行顺序/验收 | KVzap Adapter/参考＋Consumer最小闭环→KVzap GPU基线；derived后置迁移单独验收 | 不以第二Adapter、derived精度或FastKVzip环境阻断KVzap核心探索 |
| 部署 | 评估共享HBM域的候选引擎，GPU内reference可先独立实现 | 实际引擎接入/一致性/仲裁Unknown，不阻止提交设计，但限制硬件收益主张 |

**Proposed（输入/运行安排，当前仅执行§9功能切片）：** 首先选定KVzap profile，使用可支持该profile及首选Consumer的环境，
核查同次执行的完整Q/K/V、最终集合、身份/原位置及调用边界。本文membership示例不含完整执行样本；不足时再按
后续授权捕获一个短请求，不以重算score或拼接不同执行轨迹充当真实同集合输入。先接通最小闭环，再测GPU基线。
历史FastKVzip的A100/Transformers4.51.3/FA2.8.3.post2仅供Consumer环境调查参考，不要求两个仓库共用环境，
也不据安装文件声称KVzap新路径已可运行。derived profile/数据及外部质量状态在后置迁移前另行确认。
当前有界输入采集与功能验证记录在§9；没有安装依赖或开始GPU性能Benchmark。

### 8.5 Verified / Proposed / Unknown Evidence Ledger

以下是本轮实际结论的账本，不新建哈希清单或重复证据包。

| 内容 | 状态 | 直接依据/仍缺什么 |
|---|---|---|
| Importance/retention/protection、selection scope和调用时点 | Verified（论文＋源码） | §2论文、原DMSPress/研究backend区分、FastKVzip wrapper/policy/modeling；论文不替代当前实现细节 |
| KVzap A的150→150完整集合及800删除/928保护 | Verified（保存决策上的确定性投影） | §8.1A本地NPZ/manifest；不是直接捕获原生visible mask，缺本例K/V/Q |
| 官方FastKVzip prefill/decode B/C的完整集合与生效反例 | Verified（2026-11-13原始trace数组读取） | §8.1B/C远程NPZ/summary及精确key；本地副本缺失，此前验收复核SSH校验失败，本次修订未重读或重跑 |
| Derived D的成熟KEEP单调及完整集合APPEND/REPLACE诊断 | Verified（2026-11-13已保存离线策略输出读取） | §8.1D的policy_masks；旧保护项首次DROP不构成最终KEEP撤销；本次未重读，不是F4质量验收 |
| Record ID/epoch对象、字段归属和完整Snapshot逻辑接口 | Proposed设计；native子集实现见§9 | §3/§8.1；原文件无统一Record ID，§9验证首版连续序列的自动映射，不扩大至derived |
| Varlen/Paged/Ragged/GQA API与现有FastKVzip布局/复制 | Verified（API＋当前代码，历史运行另列） | §4.1—4.4与源码；不意味着新consumer已通过 |
| 首选Consumer、五方职责、最小任务/ReadPlan/交接与首版范围 | Proposed设计；有界软件证据见§9 | §4.6、§5.5—5.7、§8.4；§9不是全部系统/硬件实现 |
| Cache-state提交→下一append→Attention快照及全部引用回收条件 | Proposed（本次复核修订，设计问题已关闭） | §3.1/3.3/3.5、§5.7及§8.1B/C；不是新Adapter执行结果 |
| FastKVzip追加helper未显式传PyTorch当前CUDA stream | Verified（源码）；新路径依赖正确性Unknown | §5.7的cuda_api.cu launch；Phase 2实现前须限定默认stream或正确桥接，本次未改代码 |
| 先前验收复核的远程证据访问失败 | Verified（访问结果）；当前原数组可重读性Unknown | §8.1记录SSH主机密钥校验失败；本次不重试，不抹去首次历史读取 |
| KVzap＋derived共同保存策略、完整S/P、软件/硬件输入及任意REPLACE退出首版 | Proposed（用户明确的新研究边界） | §1/§3/§5及本次规划修订；原fixed-budget事实仍为Verified对照，不变成首版能力 |
| KVzap闭环优先、GPU基线随后、derived迁移后置且单独验收 | Proposed（用户确认的执行顺序） | §7.4/7.6及§8.4；不是新运行结果，不以单前端结论证明跨算法泛化 |
| 外部derived在线候选及结构检查记录 | Verified（源码/研究记录范围） | §2.3代码及FastKVzip系列6.7节；不是本项目Adapter运行PASS，未核实远程实时状态 |
| FastKVzip-derived任务准确率和质量适用范围 | Unknown（其他对话验证） | 本项目只接收可追溯profile结论，不新增质量实验，不从更多保留或结构PASS推质量 |
| Native Adapter、K/V字节与FA同集合数值 | Verified（§9有界功能） | 同次真实输入的3层/15调用及30次读取；不是全层/多请求质量或性能证明 |
| Tensor复制成本/峰值、提交开销、回本 | §10/§11快照、§12累计费用及§13分项/实际CUDA活动Verified；直接持久参考在已测前缀未回本 | 高保留层17主导费用是CPU集合/位置维护；源已就绪的重放不是完整部署，优化路径/真实回本仍Unknown |
| 引擎地址可达性、cache可见性、fence、共享带宽/完整成本 | Unknown | 未选定并验证平台；GPU事件不能替代真实跨设备协议 |

### 8.6 Phase 1 Acceptance Report

**结论（2026-11-16兼容性修订）：Phase 1按§8.4共同保存策略范围完成设计复核，明确适用算法类、系统输入和硬件输入；逻辑v0可作为后续Phase 2实现依据。**
这里通过的是调查与设计验收，不是新Adapter、Consumer、调度器或硬件的运行验收；所有新接口与职责仍为Proposed。
最终ABI与微架构未冻结。本结论记录Phase 1设计验收，后续Phase 2功能执行见§9，不把两者混为同一次通过。

| Phase 1验收问题 | 本轮结果 | 限制 |
|---|---|---|
| 1. 面向哪类算法 | 一次最终剪枝的预测算法；KVzap/derived主线、F不撤销、DROP不复活，官方budget仅对照 | 不承诺兼容任意算法的原始保存策略；derived质量Unknown |
| 2. 算法向系统输入什么 | §3的完整S/P、scope/ID/position/版本/边界，配合独立KVBackingView；不传score或物理地址到算法对象 | 自动Adapter和数据绑定待Phase 2；P/F是Proposed映射而非旧制品原生字段 |
| 3. 集合变化与生效如何表达 | 初始快照→首次成熟cache commit→下一append→完整Attention输入；supersedes指最近版本，无任意REPLACE要求 | 保留native与研究profile的时点差别；旧budget链仅作对照 |
| 4. 如何避免身份/位置混淆 | §3.4区分Record ID、Original Position、Compact Rank与Address | 新ID/旁路映射未运行，历史mask不证明K/V字节对应 |
| 5. 谁管理，硬件接收什么 | §5五方职责与四对象分开；硬件接收有限batch的源/最终mask-index/目标/count/顺序/依赖/完成身份 | 软件校验共同保存规则；硬件不解析score、保护策略或APPEND/REPLACE；ABI未冻结 |
| 6. Attention消费什么布局 | §4.6的varlen＋Head-contiguous、单query/GQA、原位置RoPE及比较方法 | 新输入数值、重建/复制成本未知，不承诺零复制 |
| 7. 何时发布和回收 | 写完成、可见性及当前完整输入满足后发布；全部任务/Reader/plan/backing引用和访存排空后回收 | stream桥接/平台visibility待验；FAILED不等于可回收 |
| 8. 首版与后续验证范围 | §7/§8.4：KVzap闭环→KVzap GPU基线；derived后置迁移单独验收且不阻断启动，质量另对话同步 | 后续§9/§10是有界功能及两条Gather测量；跨算法兼容性及系统收益仍Unknown |

**仍需后续解决的Unknown：** 先验证KVzap Adapter、身份/K/V对应、单query Consumer和连续更新/回收，闭环通过后
再测重建/峰值/回本。启动前确认所选KVzap输入、环境与所需依赖；derived数据/Adapter/外部质量不作为启动前提。
derived后置迁移前，跨算法兼容性仍为Unknown，不能由KVzap核心通过推断。
共享HBM、跨设备fence和仲裁不阻断GPU软件参考，但未建立前不能声称引擎已可接入或已有硬件净收益。

**阶段交接：** Phase 1设计复核的原停止点已由用户启动Phase 2 Task 1＋2的新授权接续；当前执行范围和结果见下节。

## 9. Phase 2：KVzap最小软件闭环

### 9.1 路径、真实输入与复用范围

**Verified（代码/库存检查）：** 选用`kvzap_native_post_hook`：现有`KVzapPress`官方MLP和
`DMSPress(decoding=True)`保持threshold −4、window128，使用原生post-forward hook产生的成熟DROP结果，
不使用旧Route-A append-before-attention路径。Adapter不读取Score重新决定，只接收原生masked indices及DMS trace callback。

**Proposed（本次固定切片）：** 单请求/连续cache position，BF16、8 KV heads、GQA4、D128，观测层0/17/35，
短输入和少量Decode调用；只做功能/数值，不计时、不做任务准确率。原生current P为上次post-hook P加本次新增KV，
单query时可有129项；本次Attention后才成熟并回到128项，不能用当前last128提前删除。

**Verified（现有制品边界）：** 本轮检查到的87个本地数组制品均为score/mask或其他决策/拓扑NPZ，没有完整Q/K/V。
旧R3/A4功能结果不替代本次输入。新采集使用现有LongBench `longbench__qasper__row000037` 请求的token前缀，
真实模型Q/K/V在原fake-key wrapper之前复制，当前选择直接读取native masked indices，post-state读取原DMS结果。
Prefill仅检查最后一个query的原all-visible输入，不把terminal sparse选择倒用于历史prefill query。
以前已经DROP的K行可能早被fake覆盖，只有合法selected行用于搬运和数值参考；不声称所有dense行仍为原始有效K。

**Verified（实现范围）：** 新的[sparse_kv.py](../../kvpress/research/sparse_kv.py)集中实现按layer打包的S/P Descriptor、
`NativeKVzapAdapter`、`KVBackingView`、串行`PackingTask`及`AttentionReadPlan`。每head的Record ID显式为
`(sequence_instance, layer, head, creation_serial)`；首个连续序列实例的serial与cache position有显式数值映射。
source为独立clone，目标为Head-contiguous；GPU事件分别处理ready、写完成和GPU域可见依赖，计划发布及全部引用排空后回收。
完成身份为`(execution_namespace, layer, batch)`，不只使用容易跨实例重号的局部整数；验证器以保存输入制品限定执行命名空间。
这只回收参考拥有的副本，不替换/释放原模型cache，不构成显存节约或在线加速证据。

**Verified（Consumer实现）：** [sparse_kv_attention.py](../../kvpress/research/sparse_kv_attention.py)复用FastKVzip调查中
已有的head-as-sequence/GQA组织和FA varlen接口。独立dense参考按§4.6官方算法，从原Q/K/V和native选择索引，
而不是从packed候选生成参考；执行dtype门槛保持`finite AND E_fa <= 2*E_pt`，不加floor。原Route-A partial/merge
参考因归约方式及成熟时点不同，没有被拿来充当该路径的唯一oracle。

### 9.2 本轮执行与已知验证

**Verified（环境检查）：** 本地kvpress环境为Torch2.11.0+cu130，可用RTX3060 Laptop，但没有flash_attn；
现有相邻FastKVzip环境为Torch2.7.0+cu128、FA2.8.3.post2，可运行首选kernel。功能验证按文件加载纯Torch研究模块，
不把不同Python环境的site-packages混接，也不安装依赖。远程真实模型采集复用已有HeadKV环境的Torch2.11.0、Transformers5.2.0，
与旧FastKVzip Transformers4.51.3分开，保持当前DMS cache/hook API；官方模型及predictor未修改。

**Verified（CPU功能）：** `.venv/bin/python -m pytest tests/test_sparse_kv_software.py tests/presses/test_dms_trace.py -q`
得到9 passed，仅既有Swig弃用警告。测试用真实DMS hook＋合成固定分数独立验证native边界、tie KEEP、不同head长度、
精确K/V/身份、不可逆决定、排队pin、visibility、旧Reader及错completion拒绝。合成测试不冒充真实模型输入。

**Verified（GPU组件检查，合成）：** 现有FA环境实际运行BF16/D128/GQA4，逐head长度不同；常数参考exact通过。
另一个固定随机组件输入的`E_fa=E_pt=0.00390625`、允许上限`0.0078125`，满足预定规则；损坏packed K会被拒绝。
没有性能计时。这只证明组件/环境，不是下面真实输入的最终验收。

**Verified（真实采集终态）：** 远程独立根`Cache/KVzap_Phase2/20261116_native_r1/`，tmux为
`kvzap_phase2_native_r1:capture`，日志`capture.log`；模型Qwen3-8B revision `b968826d9c46dd6066d109eabc6255188de91218`，
官方MLP predictor来自本地已有revision `bd5c5917846617da4311539859c137a262a6348b`的隔离副本。
192-token请求前缀、4次有界greedy Decode，进程exit0并保存15份逐层调用输入。原始远程制品保留；本地定向取回
[capture.json](../experiments/co_design_kvzap_native_loop_20261116_r1/capture.json)和
[attention_inputs.pt](../experiments/co_design_kvzap_native_loop_20261116_r1/attention_inputs.pt)，没有覆盖旧数据。
远程访问使用与已有可信公钥精确匹配的临时known_hosts/HostKeyAlias，保留StrictHostKeyChecking，未修改全局配置。

### 9.3 真实输入结果与当前验收边界

**Verified（有界软件闭环，最终代码复验）：** [validation_r2/summary.json](../experiments/co_design_kvzap_native_loop_20261116_r1/validation_r2/summary.json)
记录15份真实输入全部通过，每个packed destination在不重新packing的条件下消费两次，共30次FA数值检查。
验证从原native masked indices独立构造当前集合，从原score-buffer length构造post P；K/V按原mask独立索引精确对应，
位置/身份、完成匹配、发布、旧Reader固定引用与排空后回收均满足本切片检查，参考所有payload views最终均已回收。
原[validation_r1](../experiments/co_design_kvzap_native_loop_20261116_r1/validation_r1/summary.json)已数值通过；代码复核后
补强跨请求/层的completion身份及其CPU用例，再读取同一份输入复验r2，9项CPU回归和30次数值检查仍通过。
逐帧数值结果与r1完全相同；没有重跑真实模型或覆盖r1数据，ULP追查仍保留在r1目录。

| 本次观察 | 实际结果与范围 |
|---|---|
| 模型/请求 | Qwen3-8B官方权重及MLP，LongBench qasper row37的192-token前缀；不是完整题目质量评测 |
| 观测范围 | 层0/17/35，各1次prefill末query和4次Decode；36层模型正常执行，不将3层观测称为全层验证 |
| 稀疏输入与head变长 | 12份Decode输入均有实际DROP且head长度不等；例如layer0首次Decode为`[132,129,129,131,129,129,146,129]` |
| Native保护边界 | Prefill当前P为192，post P为128；随后每次Decode当前P为129，post P为128，未提前成熟 |
| 数值门槛 | 30次均finite且`E_fa <= 2*E_pt`；最大`E_fa=0.03125`、最大`E_pt=0.125`，各自门槛逐调用计算 |
| 最差门槛占比 | `E_fa/(2*E_pt)`最大为0.36363636；没有加floor或失败fallback |
| ULP诊断 | 最大29099，只作为执行dtype诊断；本次不是严格ULP通过，不能改写历史ULP限制 |
| 数据/生命周期 | 原mask/保护、K/V和ID/position对应；source与destination分离，同一packed布局两读，旧Reader结束前回收被拒绝，最后排空释放 |

**Verified（ULP追查，未改变验收标准）：**
[ulp_diagnostic.json](../experiments/co_design_kvzap_native_loop_20261116_r1/validation_r1/ulp_diagnostic.json)
定位最大ULP到layer35/call3/query-head25/维125：FA值`−0.0002174377`，FP32参考`0.0000475198`，
BF16参考`0.0000474453`，BF16 PyTorch baseline为`0.0061340332`。
该分量跨过零，绝对误差约`0.0002648830`，baseline该分量误差约`0.0060865879`；因此较大ULP距离与本次
预定绝对误差门槛通过并不矛盾，但不能称bitwise或严格ULP一致。该追查只复核一个分量，不调整floor、阈值或策略。

**Proposed（按计划的验收结论）：** Task 1＋2的首个KVzap最小功能/数值切片通过；§7.6仅前两项标注有界通过，
GPU基线、瓶颈/回本及完整Phase 2核心探索尚未验收。算法类别和通用设计仍为Proposed，derived迁移/泛化仍Unknown。
最终数值gate是FA与独立same-set dense；捕获文件中的native SDPA输出只保留为原始观察，本轮未据此宣布native输出等价。
本轮没有把参考后端回接完整模型cache，也没有释放原模型cache；这些结果不是在线端到端、物理显存或硬件收益。

验证入口为[run_kvzap_software_loop.py](../../tools/run_kvzap_software_loop.py)的`capture/validate`子命令，
拒绝覆盖输出目录。复核本地已保存输入可使用现有FA环境，必须指定新的输出目录：

```bash
/home/wz/AI/FastKVzip/.venv/bin/python tools/run_kvzap_software_loop.py validate \
  --input analysis/experiments/co_design_kvzap_native_loop_20261116_r1/attention_inputs.pt \
  --output analysis/experiments/co_design_kvzap_native_loop_20261116_r1/validation_new \
  --device cuda
```

命令从kvpress根目录执行；这是使用既有FA库，不导入FastKVzip算法或改其环境。

**§9当时的停止范围：** 未开展Task 3 GPU性能基线、derived Adapter或质量实验、RTL/仿真/综合。
随后用户授权的Boolean/Index GPU子集独立记录在§10；跨算法、硬件集成和收益仍为Unknown。

## 10. Phase 2：Boolean Gather与Index Gather的首轮GPU基线

### 10.1 范围、实现与正确性

**Verified（2026-11-16，指定实现）：** [sparse_kv_gather.py](../../kvpress/research/sparse_kv_gather.py)
实现两条纯PyTorch eager路径；[run_kvzap_gather_baseline.py](../../tools/run_kvzap_gather_baseline.py)
提供分开的`check/bench`入口。原算法、原软件参考和旧结果不修改，不使用`tiny_api_cuda`、JIT编译或新增依赖。
复用现有FastKVzip环境的Python3.12.3、Torch2.7.0+cu128和FA2.8.3.post2；只是使用已安装的库，不接入FastKVzip算法。
设备为RTX3060 Laptop、sm86、6GiB，属于本机GPU小规模测量，不是服务器HBM或硬件引擎实验。

| 路径 | 输入与实际操作 | 费用边界 |
|---|---|---|
| Boolean Gather | 同一GPU bool mask；分别对K/V的head-major rows做布尔索引，得到`[sumL,1,128]` | PyTorch隐式查找索引、动态输出与K/V分配全部在Packing内；不再另外加一笔索引生成 |
| Index Gather | 同一mask先`nonzero`得到共享int64有序行索引；K/V分别`index_select` | 单计索引生成；Packing组件的indices已知，完整路径必须重新生成，不能免费获赠 |
| 共同Consumer | GPU上计算逐head lengths、int32累计长度及max length，Q按GQA4重排，调用与§9相同的FA varlen参数 | metadata的sum/cumsum、分配及max.item同步单计；FA组件使用预备metadata，完整路径包括全部准备 |

**Verified（选择与边界）：** 继续读取§9原始`attention_inputs.pt`，不新跑模型、不合成或扩大真实输入。
每层按原生顺序重建Attention snapshot→post-hook cache commit→下一append，直接对照保存的native indices和score-buffer length。
本轮mask是本次Attention实际可见集合，不用post-hook的新mask倒改当前输入；Decode仍是当前P129、post P128。
BF16、8 KV heads、GQA4、D128不变。源K/V已连续，flatten只是view，无额外source clone；源位置和head顺序不改变。
每帧独立打包全部S，没有跨步持久Cache、增量append或凑满一批才packing的策略。

**Verified（先正确性，后计时）：**
[correctness/summary.json](../experiments/co_design_kvzap_gather_baseline_20261116_r1/correctness/summary.json)
记录15帧×2路径共30项全部通过：K/V和长度精确对应、独立same-set Dense规则`finite AND E_fa <= 2*E_pt`满足，
新prepared-FA的cu_q/cu_k/max精确对应原长度，且其输出与§9原Consumer逐值相同。
最大E_fa仍为0.03125，最大门槛占比0.36363636；不宣称bitwise等于Dense或严格ULP通过。
新增[5项Gather CPU测试](../../tests/test_sparse_kv_gather.py)覆盖BF16顺序、不同head长度、尾记录、全/空选择及metadata；
连同原软件闭环和DMS trace测试共14 passed，只有既有Swig弃用警告。空Gather测试不扩展FA的非空head限制。

### 10.2 测量合同与结果

**Verified（首轮测量）：**
[benchmark/summary.json](../experiments/co_design_kvzap_gather_baseline_20261116_r1/benchmark/summary.json)
记录4个已通过正确性的小场景：layer0/call0的Prefill末Query，以及layer0/17/35的首次Decode。
tmux `kvzap_gpu_gather_r1:baseline`，日志为同实验目录`benchmark.log`，进程exit0；不是远程模型任务。
每项预热5次、3组×20次调用，结果为各组每调用平均值的中位数和范围，保留全部3组值。
单stream串行，各case交替路径先后；单case内不是逐trial随机交替，不据此声称消除了温度、频率或Host调度偏差。

**Verified（计费范围）：** 输入Q/K/V和完整bool mask常驻GPU。计时外为采集、H2D、CPU Adapter/身份检查、Dense oracle及逐项比较。
分项为metadata、显式索引生成（Index）、Packing、metadata已备好的Attention；另独立测完整mask→metadata/index→Packing→FA，
分项中位数不直接相加冒充完整路径。CUDA event interval可能包含提交/隐式同步形成的空隙，不是纯kernel执行时间；
同步Host wall覆盖调用及结束等待。空循环仪表对照中位数为event 0.154µs/call、wall 8.895µs/call，仅记录，不扣除或设floor。

下表为 **Verified（本轮观测，µs/call）**；除CUDA列外均为同步Host wall中位数。Boolean索引栏的“含于Packing”不是零费用。

| layer:call | 路径 | 索引生成 | Packing | metadata | Attention已备 | 完整wall | 完整CUDA interval |
|---|---|---:|---:|---:|---:|---:|---:|
| 0:0 | Boolean | 含于Packing | 303.9 | 218.2 | 175.1 | 712.2 | 678.6 |
| 0:0 | Index | 114.4 | 43.5 | 255.3 | 141.0 | 618.9 | 589.2 |
| 0:1 | Boolean | 含于Packing | 287.8 | 213.5 | 155.3 | 685.4 | 653.1 |
| 0:1 | Index | 111.7 | 29.9 | 265.2 | 145.1 | 704.7 | 670.0 |
| 17:1 | Boolean | 含于Packing | 268.3 | 225.8 | 140.0 | 864.2 | 824.9 |
| 17:1 | Index | 126.5 | 29.6 | 234.5 | 150.7 | 619.7 | 589.5 |
| 35:1 | Boolean | 含于Packing | 230.6 | 263.4 | 142.5 | 728.5 | 685.9 |
| 35:1 | Index | 146.1 | 30.6 | 227.7 | 143.6 | 578.5 | 548.6 |

**Verified（峰值口径）：** 在独立、不计时的一次完整调用前释放Oracle/其它路径输出及组件预备indices/metadata，
同步并empty_cache，再reset_peak_memory_stats。基点仍持有源Q/K/V与mask；peak包含目标、临时索引/metadata及FA工作区，
end保留本次输出。以下两条路径的allocated峰值相同；完整JSON同时保留baseline/peak/end的allocated和reserved。

| layer:call | 源K/V逻辑bytes | 紧凑K/V逻辑bytes | baseline allocated bytes | peak allocated bytes | peak增量bytes |
|---|---:|---:|---:|---:|---:|
| 0:0 | 786432 | 786432 | 796160 | 1626112 | 829952 |
| 0:1 | 790528 | 539648 | 800768 | 1383936 | 583168 |
| 17:1 | 790528 | 644096 | 800768 | 1488384 | 687616 |
| 35:1 | 790528 | 537600 | 800768 | 1381888 | 581120 |

**Verified（统计范围）：** 本轮各case的reserved baseline/peak均为2097152 B；这是PyTorch缓存分配器口径，
不代表设备全部显存，也不证明模型物理显存节省。这里源与目标共存，紧凑payload变小不意味着总峰值低于源。

### 10.3 结果分析、限制与验收

**Verified（观测）：** indices已知时Index Packing较低，但索引生成仍需111.7～146.1µs/call的wall中位数；
metadata约213.5～265.2µs/call，动态输出和Host同步不能忽略。完整路径没有一致胜者：0:1的Index为704.7µs，
Boolean为685.4µs。其它case的中位数差异不升级为稳定速度结论，更不能把Index已知时的Packing单独用作硬件加速空间。
两路径的Attention实现完全相同，其时间差主要需结合测量波动看待，不能当作算法收益。

**Verified（保留长尾）：** 0:0 Boolean的Attention组件有一组wall为21372.3µs/call，另两组173.6/175.1µs；
长尾同组event interval为86.6µs/call。所有原值保留，没有剔除重跑或改gate。两口径显著不同；
**Unknown**：尚未定位Host调度、结束同步或其它运行环境因素的具体贡献，不将该长尾归因于FA内核本身。

**Proposed（本轮验收结论）：** 用户授权的两条非持久Gather基线已完成小规模正确性与分项/完整耗时、峰值测量；
完整Task 3/Phase 2仍未通过。当前是约192-token同输入反复读取的热缓存microbenchmark，可能反映提交/同步开销，
不代表长上下文HBM带宽或生产GPU软件的最优水平。没有Full-KV数值/速度对照、原生cache接管、模型端到端、
持续append、packing回本、SM资源计数、HBM计数或能量结论；旧DROP K可能fake，也不能用这份源直接作完整有效Full-KV参考。
持久Cache、额外CUDA编译、依赖修改、derived适配及RTL保持未开展。

**Proposed（若随后继续）：** 先依据本轮同步/提交观察确定是否扩展输入规模和计时控制，再决定后续工作；
不预设GPU必然低效，不由短输入自动冻结Compaction Engine架构。本轮不自动增加长输入采集或持久更新实现。
随后用户明确授权的远程复验和真实长输入工作见§11，不改写§10原始结果。

复核/复测命令如下；输出必须使用尚不存在的新目录，不覆盖本轮记录：

```bash
/home/wz/AI/FastKVzip/.venv/bin/python tools/run_kvzap_gather_baseline.py check \
  --input analysis/experiments/co_design_kvzap_native_loop_20261116_r1/attention_inputs.pt \
  --output /tmp/kvzap_gather_check_new

/home/wz/AI/FastKVzip/.venv/bin/python tools/run_kvzap_gather_baseline.py bench \
  --input analysis/experiments/co_design_kvzap_native_loop_20261116_r1/attention_inputs.pt \
  --validated /tmp/kvzap_gather_check_new/summary.json \
  --output /tmp/kvzap_gather_bench_new --cases 0:0 0:1 17:1 35:1 \
  --warmup 5 --iterations 20 --trials 3
```

## 11. Phase 2：远程平台复验与真实4k/16k输入

### 11.1 授权范围、环境与执行准备

**Proposed（本轮范围）：** 先在同一远程GPU重放§9原始192-token输入，再采集真实4096/16384-token输入；
Boolean/Index每个配置均先正确性、后计时，保持native post-hook、threshold−4、window128、单query/full-context、
BF16/GQA4/D128及层0/17/35范围。只研究非持久的快照整理，不实现持久Cache、不额外编译CUDA、不安装或修改依赖。
不把更换平台的差异与增长上下文的差异混为同一项收益，不默认长输入就已证明HBM带宽瓶颈。

**Verified（只读远程检查）：** GPU0/2/4/7当时为A100-PCIE-40GB、约17MiB占用、0%利用率；
GPU1/3/5/6有既有进程，未干预。选GPU0，按UUID绑定；这是启动前快照，不宣称获得了全程独占资源。
采集复用HeadKV环境（Torch2.11.0+cu128、Transformers5.2.0，无flash_attn）；
重放复用服务器已有FastKVZip环境（Torch2.7.0+cu128、FA2.8.3.post2、Transformers4.51.3）。
两环境分开启动进程，不混用site-packages。官方Qwen3-8B原revision的5个权重分片均存在且非空，复用原predictor目录。
本地[environment_preflight.log](../experiments/co_design_kvzap_gather_remote_20261116_r1/environment_preflight.log)
保留实际环境、模型分片和原生接口检查；没有下载或覆盖模型。

**Verified（输入与计时入口修改）：** [采集入口](../../tools/run_kvzap_software_loop.py)支持按真实request_id选择，
严格要求实际Token数不少于请求长度，然后取精确前缀；不重复、填充或静默缩短。记录source_total_tokens、
requested/actual context及request identity。Prefill/Decode仅保留末位置logits（logits_to_keep=1），
以减少不使用的LM-head输出；不改Attention、predictor、阈值或post-hook。远程原生接口已确认支持该参数。

**Verified（测量实现，实际结果见§11.3/11.5）：** [基线入口](../../tools/run_kvzap_gather_baseline.py)改为同一case、同一stage
内按trial交替Boolean/Index；正式参数为warmup5、4组×20次调用，每路径先后次数相同。
所有计时event先实际record/synchronize初始化，再进入计时；prepared Attention组件共用一份已验证等价的packed输入。
完整路径与峰值前释放组件预制数据，GPU只保留当前case的一份源及mask。schema为`kvzap-gather-baseline-2`，
每组保存trial/order、UTC纳秒起止和配对event/wall。数值标准不变，不把组平均误称单次延迟分布。
新增6项输入选择/严格长度测试及2项模拟event测量测试，连同此前14项共22 passed；没有因修改测量而重复跑本地GPU实验。

### 11.2 远程任务与状态采样

**Verified（r1终态）：** 独立tmux为`kvzap_gather_remote_r1:pipeline`，任务根为
`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261116_gather_remote_r1/`，主日志`pipeline.log`。
脚本[run_remote.sh](../experiments/co_design_kvzap_gather_remote_20261116_r1/run_remote.sh)原计划依次执行：

1. 原192输入15帧两路径正确性；通过后测与§10相同的4个case。
2. 用原Tokenizer统计已有45条真实请求，选择实际Token足够的长请求，保存request和选择记录。
3. 4096真实前缀采集、15帧两路径正确性；通过后测同样4个case。
4. 16384真实前缀按相同顺序执行。任一步失败停止，不修改gate或覆盖失败制品。

**Verified（采样设置，实际结果见§11.3/11.5）：** 每阶段前检查目标GPU进程/空闲显存，采集进程退出后才开始重放，
不会把模型权重继续留在同一GPU进程中计入组件峰值。`gpu_state.csv`每秒记录UTC时间、UUID、显存total/used/free、
GPU/内存利用率、SM/显存频率、功率/上限和温度；`gpu_processes.log`记录阶段边界的进程，`stages.tsv`记录阶段时间。
它们与测量组UTC关联，监控在外部运行，不进入计时循环。没有锁时钟或修改驱动配置；共享争用和动态频率仍需据日志解释。
1秒状态采样只能定位较粗粒度环境变化，不能单独解释每个微秒级事件或证明没有任何瞬时干扰。

**Verified（失败保留）：** r1的步骤1正确性与计时均通过；步骤2发现45条原pilot的最长真实Token数为16053，
不足16384，因此按严格长度检查停止，`pipeline_exit_code=1`。步骤3/4没有执行，没有填充、重复或将16053写成16384。
原pilot的历史分桶上界为16384（不含），见`pilot_inputs/longbench_balanced_v2.manifest.json`；此失败属于输入覆盖不足，
不推翻192结果，也不说明算法/Consumer失败。原任务目录、[pipeline.log](../experiments/co_design_kvzap_gather_remote_20261116_r1/received/pipeline.log)
及退出码保持原样，不覆盖失败根或重新跑192。

### 11.3 192-token平台复验的实际结果

**Verified（有界通过）：**
[192正确性](../experiments/co_design_kvzap_gather_remote_20261116_r1/received/192/correctness/summary.json)
记录15帧×2路径全部通过；[192计时](../experiments/co_design_kvzap_gather_remote_20261116_r1/received/192/benchmark/summary.json)
记录4个case、每组交替先后与配对时间。以下均为µs/call中位数，峰值仍为allocated bytes，两路径一致：

| layer:call | Boolean event/wall | Index event/wall | peak allocated bytes |
|---|---:|---:|---:|
| 0:0 | 362.93 / 363.42 | 320.54 / 321.03 | 1626112 |
| 0:1 | 359.78 / 360.28 | 317.26 / 317.76 | 1383936 |
| 17:1 | 363.62 / 364.09 | 318.49 / 318.97 | 1488384 |
| 35:1 | 365.77 / 366.29 | 322.28 / 322.79 | 1381888 |

**Verified（噪声边界）：** 所有stage逐组样本的最大wall−event约1.018µs/call，本轮未出现§10的Host-only长尾。
仍有17:1 Boolean完整路径trial0的event/wall为673.02/673.49µs，其余三组约362～365µs；两口径共同变大，原值保留。
远程平台与计时协议都改变，不能把波动改善唯一归因为服务器、显存空闲或event初始化，也不据此宣称稳定的跨GPU加速比。

**Verified（同期状态）：** [gpu_state.csv](../experiments/co_design_kvzap_gather_remote_20261116_r1/received/gpu_state.csv)
在实际trial范围11:57:00.784—11:57:04.228 UTC内有3个1秒样本：used515MiB、free39812MiB、SM765MHz、
显存频率1215MHz、GPU利用率0～9%、功率34.80～34.98W、温度31℃。全部35个监控样本used17～557MiB，
SM210～765MHz；阶段边界未见其它compute进程。没有容量压力的证据，但1秒采样不证明没有瞬时竞争。

### 11.4 真实长文本的独立续跑

**Verified（实际输入）：** 服务器另有带`short_book_title/publication_date/url/text`字段的原始文本Arrow缓存，
不是原45条LongBench pilot。续跑选中第一条足长记录`cached_book__row000000`，原文经同一Tokenizer得到57721 Token，
actual/requested分别严格为4096/4096及16384/16384。来源文件/行号、书名、1908年及Gutenberg URL均保存在
[input_choice.json](../experiments/co_design_kvzap_gather_long_20261116_r2/received/input_choice.json)与两份capture.json中；
4096/16384为同一记录的真实嵌套前缀，不重复、不拼接，不当作两个独立请求。此输入不加入历史45条的质量/压缩统计。
采集制品的input_selection已改为通用真实request描述，并保存request_source_metadata，避免把新文本误标为LongBench。

**Verified（续跑终态）：** 新根为`Cache/KVzap_Phase2/20261116_gather_long_r2/`，
tmux为`kvzap_gather_long_r2:pipeline`；[续跑脚本](../experiments/co_design_kvzap_gather_long_20261116_r2/run_remote.sh)
只做真实长输入选择及4k/16k采集→正确性→计时，不重跑192。使用同一GPU UUID、同一已有环境、原模型/predictor和测量规则，
采集进程退出后才重放，保留独立GPU状态、阶段和失败记录。

### 11.5 4k/16k的实际结果与同期状态

**Verified（逐阶段验收）：** [stages.tsv](../experiments/co_design_kvzap_gather_long_20261116_r2/received/stages.tsv)
记录两长度均按采集→正确性→计时执行，最终`pipeline_exit_code=0`；进一步核对实际制品如下，不只看退出码：

| 长度 | 输入与正确性证据 | 结果 |
|---|---|---|
| 4096 | [capture.json](../experiments/co_design_kvzap_gather_long_20261116_r2/received/4096/capture/capture.json)、[correctness](../experiments/co_design_kvzap_gather_long_20261116_r2/received/4096/correctness/summary.json) | 15帧×2路径共30项通过；最大E_fa/(2E_pt)=0.5 |
| 16384 | [capture.json](../experiments/co_design_kvzap_gather_long_20261116_r2/received/16384/capture/capture.json)、[correctness](../experiments/co_design_kvzap_gather_long_20261116_r2/received/16384/correctness/summary.json) | 15帧×2路径共30项通过；最大E_fa/(2E_pt)=1/3 |

**Verified（内容）：** finite、K/V exact、metadata exact、prepared Consumer exact及原BF16 gate全部通过，没有放宽gate。
每长度的12份Decode输入均真实稀疏且逐head长度不等，3份Prefill末Query仍全保留，不将15帧都称为稀疏。
当前Decode的P全部129；远程`load_cases`已按raw post-hook buffer检查前驱/保护链，本地小JSON未输出逐帧post P明细，
不声称本次本地重新读取了所有post-hook数组。阈值、window、KV身份/原位置与生效时点保持所选native profile。

下表为 **Verified（完整路径中位数，event/wall均为µs/call；peak为两路径相同的allocated MiB）**。
完整逐组配对、所有分项与峰值bytes见[4096计时](../experiments/co_design_kvzap_gather_long_20261116_r2/received/4096/benchmark/summary.json)
和[16384计时](../experiments/co_design_kvzap_gather_long_20261116_r2/received/16384/benchmark/summary.json)。

| 长度 | layer:call | Boolean event/wall | Index event/wall | peak allocated MiB |
|---|---|---:|---:|---:|
| 4096 | 0:0 | 431.36 / 431.85 | 382.03 / 382.52 | 32.3008 |
| 4096 | 0:1 | 414.52 / 414.98 | 361.34 / 361.84 | 17.4199 |
| 4096 | 17:1 | 399.28 / 399.78 | 324.61 / 325.10 | 25.5532 |
| 4096 | 35:1 | 384.82 / 385.28 | 329.55 / 330.01 | 16.8662 |
| 16384 | 0:0 | 763.24 / 763.74 | 946.38 / 946.92 | 129.1338 |
| 16384 | 0:1 | 370.94 / 371.36 | 320.95 / 321.38 | 68.3794 |
| 16384 | 17:1 | 458.27 / 458.69 | 485.12 / 485.51 | 104.7529 |
| 16384 | 35:1 | 371.40 / 371.80 | 320.23 / 320.62 | 65.8496 |

**Verified（同期设备记录）：** [gpu_state.csv](../experiments/co_design_kvzap_gather_long_20261116_r2/received/gpu_state.csv)
与每组UTC关联，下面仅统计实际计时trial区间，不混入前面模型采集的显存/负载：

| 长度 | 实际trial UTC范围 | 1秒采样点 | 整卡used/free MiB | SM MHz | GPU利用率 | 温度 | 功率W |
|---|---|---:|---|---|---|---|---|
| 4096 | 12:08:16.017—12:08:21.058 | 5 | 535～555 / 39772～39792 | 765～825 | 0～29% | 32℃ | 35.29～42.95 |
| 16384 | 12:08:58.280—12:09:02.055 | 4 | 585～645 / 39682～39742 | 1005～1410 | 0～62% | 33～34℃ | 37.37～54.60 |

显存频率均1215MHz，阶段边界未见其它compute进程；没有容量压力证据。1Hz及边界快照不能证明没有短时竞争。
4k/16k的SM频率范围不同，且保留集合/密度随输入变化，跨长度差异不能只归因于数据量。

**Verified（配对噪声）：** 全部stage逐组wall−event最大分别为4k的1.349µs/call和16k的0.576µs/call，
未复现§10的Host-only长尾。16k layer35 Index完整路径第4组wall345.96µs，其余约318.08～321.60µs，
event也一起升高；保留原值，具体成因Unknown，不以4组平均给出单次p99。

**Verified（制品保留）：** 本地只取回上述JSON、日志和GPU状态，原始Q/K/V文件仍在远程r2各长度的
`capture/attention_inputs.pt`，大小分别270555149 B和1081178765 B。r1原192输入、停止记录和全部旧结果也保留。
Git checkout不保证恢复这些数据；本轮没有移动或删除原始Cache、权重及历史结果。

### 11.6 当前能得出的结论与停止范围

**Verified（输入相关的执行差异）：** 16k全保留case的Index完整wall946.92µs，高于Boolean763.74µs；
layer17首次Decode的Index485.51µs，也高于Boolean458.69µs。其Index Packing组件分别703.72/309.38µs，
Boolean为569.03/290.46µs；还需另计Index的52.77/41.22µs索引生成。不能将短输入中Index的优势推广到所有长度/密度。
反之，16k layer0/35较稀疏时Index完整路径较低；具体集合和head偏斜均见原JSON。

**Proposed（分析，非内核归因）：** 低保留量时，长度/索引准备、调用同步和Attention仍占显著份额；
保留KV的数据量大时，Packing费用明显增加。两路径选优需要结合真实数据量、head长度和已知输入形式，不能把所有开销都归为HBM，
也不能把当前PyTorch eager/FA varlen看作GPU性能上限。没有Profiler/事务计数，本轮不声称已定位纯kernel或HBM带宽极限。
Prefill末Query全保留case是整理操作的诊断对照；其源本就连续，后续可研究直接view/跳过无必要整理，
本轮未实现该策略，更不能把这部分费用当作算法或专用硬件必须承担的下界。

**Proposed（本轮验收）：** 用户授权的远程环境检查、192重放、真实4k/16k、先正确性后计时、逐组交替、配对时间、
显存峰值与同期GPU记录均完成。共45份真实层调用输入×2路径=90项正确性检查通过；不是45条独立请求。
这仍是快照组件基线，不是持久更新、Decode append、原生Cache替换或端到端推理测量；不证明模型显存节约、质量或硬件收益。
未开展持久Cache、额外CUDA编译、依赖修改、derived适配或RTL；本轮停止，不自动扩展规模或开始新方案。

### 11.7 Packing、Full-KV与复用回本的解释

**Verified（当前代码）：** 本次Packing是把原始head-major源中实际选中的K/V，按原位置顺序复制为
`[sum(Lh),1,128]`的Head-contiguous Tensor，并用各head长度/累计偏移供现有FA读取。
见[Boolean/Index操作](../../kvpress/research/sparse_kv_gather.py#L13)；它不重新运行predictor、不改变选择、不重新计算KV，也不降低精度。
当前整理全部可见S（包括保护中的P），不是只搬成熟KEEP，也没有沿用旧Route-A的pending/page凑批规则。

**Verified（当前测量边界）：** [complete](../../tools/run_kvzap_gather_baseline.py#L244)每次从同一保存的GPU源和mask出发，
重新准备长度/偏移，显式或隐式生成索引，分配并Gather K/V，再调用FA。Boolean的索引处理已含在Packing；
Index的完整路径包含`nonzero`，不能免费使用组件测试预制的indices。
这里“完整”指mask到Attention输出的组件路径，不是一次完整模型推理；计时中的20次重复不推进20步真实Decode，
也没有跨调用保留packed结果。因此这些时间不能再除以假定输出长度，作为已经测得的均摊收益。

**Proposed（Full-KV比较边界）：** Full-KV不需要因稀疏选择而筛选、压紧记录；它仍可能承担其cache实现中的
追加、分配或复制，后续比较须如实计入。§11全保留行仍执行Gather，只是整理操作诊断，不能当作合理Full-KV基线。
源布局已适合消费时应考虑直接view/跳过整理；本轮未实现。当前重放峰值同时包含快照源Tensor与目标等分配；
该路径未接管原生Cache或验证其释放，不能由packed payload较少推导模型显存已经下降。
旧DROP K行可能已被原生fake-key改写，现存源不能直接充当完整有效Full-KV数值参考。

**Proposed（与旧Route-A发现的关系）：** 共同问题是一次整理费用能否由后续较便宜的读取抵偿。
历史[R2的packing/调度与均摊分析](../algorithm_reports/02_packing_scheduling_and_amortization.md)是有条件的离线byte/cycle模型，
其中短输出可能亏损；本次GPU实验测的是指定输入快照的整理费用，不能沿用旧模型的具体回本点。
输入上下文长度/保留量影响本次整理的数据量；输出生成长度影响后续更新与读取次数，两者必须分开。
可用同一范围的累计成本表示待测问题：

```text
持久路径累计成本(n) = 首次整理 + Σ(每步更新/必要重建 + 输入准备 + Attention + 提交同步)
逐步重建累计成本(n) = Σ(从源重新生成索引/整理 + 输入准备 + Attention + 提交同步)
```

仅当持久结果被实际复用且后续净节省为正，首次整理的平均分摊才可能随使用次数下降；
这不表示已支付的总费用减少，也不保证输出越长一定回本。Full-KV是不同保留集合的独立系统对照，不能与上述同集合比较混算。
**Unknown：** 持久路径的历史复制、每步净节省、实际累计回本点与硬件可改善份额，本轮均未测。

### 11.8 下一步建议：KVzap持久Cache与更新基线

**Verified（FastKVzip执行源码）：** 现有[_sample_cache](../../../FastKVzip/prefill/attention/kvcache.py#L190)
用Boolean mask复制K/V，[prepare](../../../FastKVzip/prefill/attention/kvcache.py#L204)按KV head分组Q、flatten K/V并传长度；
当前Boolean Gather＋FA已复用这一类一次整理的执行思路，不等于接入FastKVzip算法或完整EvictCache。
其[追加调用](../../../FastKVzip/prefill/attention/kvcache.py#L85)使用自定义`update_flatten_view`：
[CUDA源码](../../../FastKVzip/csrc/csrc/cuda_api.cu#L41)会复制旧segments、插入新行，并在第86—87行分配完整新输出。
所以“保留逻辑Cache”不等于“只复制新增KV”。第100行launch仍有§5.7登记的stream风险；本轮只核查源码，没有编译或调用该扩展。

**Proposed（下一项研究，尚未实施）：** 继续使用KVzap的真实选择和native post-hook边界，建立
“从上一packed状态更新”的第三条基线，与已有“每次从原始源重新Gather”比较。
这里借鉴FastKVzip的数据组织与更新思路，不接入其fixed-budget策略；FastKVzip-derived Adapter仍后置。
首版优先现有PyTorch与FA，不把编译自定义CUDA、替换原模型Cache或更换Consumer设为启动前提。

| 顺序 | 最小工作与输入 | 验收与费用边界 |
|---|---|---|
| 1. 持久状态正确性 | 优先用已有真实连续帧，首次整理后保留K/V及ID/position/长度；下一帧从上一状态和真实新增记录更新，完整旧源只供独立参考 | 逐步K/V/身份/位置与同集合源参考精确对应，FA满足既定gate；不能每步暗中重新Gather完整旧源并称持久更新 |
| 2. 原生边界与布局更新 | post状态P128→加入新KV→当前Attention的P129→post-hook首次成熟KEEP/DROP→下一状态；保持F不撤销 | 没有提前DROP或漏掉新增KV；继续采用head-contiguous Consumer时，逐head长度增长可能移动其它head边界，必要concat/重建及旧数据复制全部计费，不承诺零复制 |
| 3. 同范围GPU对照 | 正确性通过后比较已有Boolean/Index逐步重建与第三条状态更新；同一输入序列/集合/Consumer，记录首次整理和所有后续开销 | 报准备、更新/重建、历史与新增逻辑复制bytes、Attention、同步及源/目标/scratch峰值；无硬件counter时不把逻辑bytes称为实测HBM流量。固定快照重复读只能作为复用诊断，不替代真实Decode |
| 4. 累计成本与回本 | 现有每长度4步Decode可先检查短序列；若判断长输出回本需要更多真实步，另行确定并授权最小采集范围 | 在相同前缀累计首次与持续成本，保留无收益/亏损结果；4步或静态重复不足时，回本保持Unknown。Full-KV对照需有效未改写的KV和明确测量范围，不能复用fake旧行冒充 |

**Proposed（完成条件）：** 第三路径必须真正复用跨步状态、保持同集合与生效边界，给出实际更新/历史复制和完整累计费用，
才补齐§7.6“基线可比”的主要缺项；这仍不自动完成完整Phase 2验收。若紧凑布局的历史重建占主导，
再用其证据决定是否调查预留容量、segment或paged布局/Consumer，不在本次冻结新布局或硬件微架构。
后续只有获得执行授权才实现或测量；本次仅补记解释、源码依据与建议顺序，没有启动新实验。

## 12. Phase 2：持久Cache更新与不同Decode长度

### 12.1 本次授权、实现与正确性边界

**Proposed（本次执行协议）：** 用户在§11.8及输出长度讨论后授权依次实验。先在已有真实4步轨迹验证第三条
持久更新路径，再检查短序列费用，最后在同一请求的真实128步轨迹上比较8/32/128步前缀。
以4096输入先行，16384作为后续扩展；保留Qwen3-8B、官方MLP、threshold−4、window128、native post-hook、
层0/17/35、BF16/GQA4/D128及现有FA。没有启动derived适配、额外CUDA编译、依赖修改或RTL。

**Verified（新增实现，GPU结果见§12.4）：**

- [sparse_kv_persistent.py](../../kvpress/research/sparse_kv_persistent.py)保存Head-contiguous K/V、逐head长度和原位置；
  初始化读取post-prefill选择。更新的历史K/V只来自上一packed backing，新增K/V来自真实当前帧，不从完整旧源补取历史数据。
  CPU位置/集合编译、selector上传、旧行筛选、逐head拼接和最终flatten均显式发生，不能免费排除。
- [采集入口](../../tools/run_kvzap_software_loop.py)新增可选`--compact-decode`：初次保存完整Prefill K/V，
  后续只保存真实新K/V、Query、原始indices与post-hook。`iter_native_frames`在CPU按层惰性恢复原位置源；
  默认旧输入格式保持兼容，不修改算法选择。新格式的旧K来自创建时原值，不保留fake-key改写，但仍属于原生稀疏模型轨迹，
  不是另一次Full-KV模型执行。记录tokenizer EOS及首次遇到步号；仍执行固定步数，不把它等同于服务中的自然回答长度。
- [序列入口](../../tools/run_kvzap_persistent_baseline.py)支持三路径`check/bench`、真实前缀累计计时、首次整理诊断、
  逻辑复制量和独立峰值窗口；正确性逐步使用原始indices、Adapter及独立same-set dense reference，沿用既定BF16 gate。

**Verified（本地检查）：** 与原有软件/Gather/DMS检查合并后共39 passed，保留2项既有Swig警告；
`py_compile`、远程脚本`bash -n`及`git diff --check`通过。这些是CPU/静态检查，GPU通过另据§12.4实际制品。
新测试覆盖连续更新K/V/位置、DROP不复活、原packed数据不被覆盖、compact输入还原及三路径均衡计时。

**Proposed（生命周期和比较边界）：** 初始post状态P128→加入新KV→当前Attention的P129→post-hook成熟→下一状态。
允许把post-hook后的物理DROP压紧推迟到下一真实更新，但下一Attention必须精确排除DROP；不为不存在的N+1额外压紧。
Prefill原始Attention已完成，首次整理不能回溯改变它。此路径是串行数据组织参考，未接管原模型Cache，未增加异步调度或多Reader实现。
原生scope内creation serial与position一致；request/layer/head命名空间仍保留，不能把这条限定规则推广到任意模型身份机制。

### 12.2 输入矩阵与费用口径

| 顺序 | 真实输入 | 本次验证/测量 |
|---|---|---|
| 1 | §11已有4096-token、4步Decode、3层的原始输入 | 先逐步检查Boolean/Index/Persistent及初始对应；通过后测1/2/4步前缀 |
| 2 | 同一cached book请求的4096-token前缀，重新采集128步真实贪心续写 | 先检查全部128步与三路径，再测8/32/128步累计费用 |
| 3 | 同一记录的16384-token前缀，另一次真实128步续写 | 按同样顺序检查后计时，不能把它与4k当作独立请求或仅改变长度的纯对照 |

**Proposed：** 各长度内的8/32/128来自同一条连续轨迹；计时重复只重放该轨迹，不把重复数当输出长度。
这些是实际处理的Decode调用数，未测512步或自然停止的输出分布；任何回本结论都只限已测前缀和已声明成本边界。

**Verified（测量代码，实际结果见§12.4）：**

- 三路径从post-prefill源与选择已就绪开始。Persistent首次整理计入其累计时间；Boolean/Index直接整理首次Decode集合，
  不给它们强加无须执行的初始化Packing。初始化诊断与累计前缀均在实际测量窗口内，不能相加组件中位数代替总时间。
- Boolean/Index的每步完整dense源在计时前已经就绪，生成/追加该源Cache的费用未计入；Persistent的packed更新则计入。
  因此这是“给定dense源已就绪”的执行对照，不是同等部署生命周期的端到端回本。候选需要的CPU位置/selector编译及上传在窗口内；
  算法前端、独立Adapter验证、源重建与输入H2D不计时，各项排除如实登记。
- 每个trial重新初始化状态。warmup1、六组循环/反向顺序让每路径在三个位置各出现两次；event先实际初始化，保存配对event/wall、UTC和原始组值。
  初始化及每个请求前缀处有共同同步屏障，累计时间含此前屏障；这是一条保守串行路径，不是孤立kernel或重叠执行时间。
- 源快照、Query与mask按层预载GPU；16k/128的全部dense源本身可能约8GiB。这些属于重放输入，
  显存报告须区分常驻baseline、增量峰值及末状态，不能称实际Cache容量或模型显存节约。
- `copy_bytes`是实际Torch复制操作的逻辑K/V写入payload，可对历史记录重复计数；不冒充HBM事务。
  直接逐head拼接和再次flatten可能重复复制历史数据，其性能不代表优化GPU上界，也不自动构成专用硬件收益。

### 12.3 远程任务与当前状态

**Verified（启动前检查与启动）：** 2026-11-16只读检查确认GPU0为A100-PCIE-40GB、约17MiB占用/0%利用率；
复用HeadKV的Torch2.11.0+cu128采集环境及FastKVZip的Torch2.7.0+cu128/已有FA重放环境。
已检查既有tmux和存储/内存余量，在新目录复制本次源码，未覆盖旧结果或原项目代码。
独立tmux `kvzap_persistent_r1:pipeline`执行本轮任务，启动记录见[launch.log](../experiments/co_design_kvzap_persistent_20261116_r1/launch.log)。

远程根目录：`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261116_persistent_r1/`。
[run_remote.sh](../experiments/co_design_kvzap_persistent_20261116_r1/run_remote.sh)按上表顺序执行，任何检查失败即停止；
`pipeline.log`、`stages.tsv`、`gpu_state.csv`及各阶段日志留在该目录，退出时写`pipeline_exit_code`。
每阶段重新检查GPU空闲状态，1Hz状态及阶段进程快照不进入计时；不锁时钟、不干预其它任务。

**Verified（终态）：** [stages.tsv](../experiments/co_design_kvzap_persistent_20261116_r1/received/stages.tsv)
记录上述全部阶段通过，2026-11-16 13:22:04 UTC结束（北京时间21:22:04），
[pipeline_exit_code](../experiments/co_design_kvzap_persistent_20261116_r1/received/pipeline_exit_code)为0。
仅取回JSON和日志/状态；新128步原始输入仍在远程各长度的`capture/attention_inputs.pt`，未移动或覆盖旧输入、模型和结果。

### 12.4 实际结果、限制与本轮验收

**Verified（正确性）：**

| 输入 | 原始制品 | Decode数值检查 |
|---|---|---|
| 已有4096/4步 | [correctness](../experiments/co_design_kvzap_persistent_20261116_r1/received/short/correctness/summary.json)、[benchmark](../experiments/co_design_kvzap_persistent_20261116_r1/received/short/benchmark/summary.json) | 3层×4步×3路径=36项通过 |
| 新4096/128步 | [capture](../experiments/co_design_kvzap_persistent_20261116_r1/received/4096/capture/capture.json)、[correctness](../experiments/co_design_kvzap_persistent_20261116_r1/received/4096/correctness/summary.json)、[benchmark](../experiments/co_design_kvzap_persistent_20261116_r1/received/4096/benchmark/summary.json) | 1152项通过；最大E_fa/(2E_pt)=0.5 |
| 新16384/128步 | [capture](../experiments/co_design_kvzap_persistent_20261116_r1/received/16384/capture/capture.json)、[correctness](../experiments/co_design_kvzap_persistent_20261116_r1/received/16384/correctness/summary.json)、[benchmark](../experiments/co_design_kvzap_persistent_20261116_r1/received/16384/benchmark/summary.json) | 1152项通过；最大E_fa/(2E_pt)=4/7 |

共2340项Decode检查，另外每层检查初始post-prefill精确K/V与位置，不把初始化算成一遍Prefill Attention。
新轨迹各有3层×129调用=387帧；全程Decode current P129、post P128，初始post P128，K/V复制精确、
位置/identity对应、prepared Consumer及既定finite/BF16 gate通过，没有放宽标准。
两条新轨迹的tokenizer EOS首次遇到步号均为None；仍只是固定128步执行，不作为自然输出分布或任务精度证据。

下表为 **Verified（完整真实前缀累计wall中位数，ms；每格顺序为Boolean / Index / Persistent）**：

| 输入 | Layer | 8步 | 32步 | 128步 |
|---|---:|---:|---:|---:|
| 4096 | 0 | 3.273 / 2.813 / 17.975 | 12.847 / 11.176 / 72.660 | 52.396 / 44.565 / 287.869 |
| 4096 | 17 | 3.474 / 3.288 / 52.903 | 13.828 / 12.930 / 210.595 | 54.653 / 51.771 / 857.819 |
| 4096 | 35 | 3.271 / 2.866 / 15.411 | 13.105 / 11.344 / 61.933 | 51.703 / 45.549 / 250.818 |
| 16384 | 0 | 3.340 / 2.804 / 31.175 | 13.055 / 10.962 / 123.521 | 51.789 / 44.273 / 497.576 |
| 16384 | 17 | 5.287 / 5.964 / 191.528 | 20.696 / 23.618 / 775.397 | 82.684 / 93.979 / 3127.179 |
| 16384 | 35 | 3.351 / 2.972 / 21.993 | 13.105 / 11.577 / 89.059 | 53.562 / 45.703 / 355.319 |

**Verified（首次费用与持续复制）：** 以下初始化诊断已经包含在累计区间内，不能再次相加。
峰值为128步的allocated增量MiB；复制为显式操作累计逻辑K/V写入payload MiB，不是HBM流量。

| 输入 | Layer | Persistent首次整理wall µs | B/I峰值增量 | Persistent峰值增量 | B/I Gather写入 | Persistent总写入 |
|---|---:|---:|---:|---:|---:|---:|
| 4096 | 0 | 419.71 | 2.524 | 3.819 | 158.212 | 454.430 |
| 4096 | 17 | 826.51 | 20.167 | 29.690 | 1207.030 | 2717.173 |
| 4096 | 35 | 391.21 | 1.536 | 2.349 | 96.541 | 287.281 |
| 16384 | 0 | 712.20 | 7.091 | 10.611 | 447.670 | 1277.323 |
| 16384 | 17 | 2625.98 | 80.629 | 121.106 | 5054.941 | 11007.912 |
| 16384 | 35 | 594.57 | 3.109 | 4.712 | 196.045 | 578.319 |

4k、16k的常驻allocated基点分别2101.844、8305.844MiB；即使8步前缀也保留全部128步输入，
总峰值不能解释为生产Cache随输出长度的占用。B/I约20µs的初始化诊断是共同空初始化/屏障费用，不称Packing费用。

**Verified（配对与噪声）：** 所有层均为六个不同顺序、每路径在每个位置各两次。
short、4k、16k所有累计样本最大wall−event分别12.511、16.094、25.810µs，是整个前缀的差值。
short层0 Boolean的4步trial1保留配对长尾：event/wall为5151.744/5160.671µs，而wall中位数1693.952µs；
两口径一起变大，成因Unknown。4k/16k未见超过同层/路径/前缀中位数1.2倍的样本；这不是p99或稳定性证明。
event区间包含CPU提交空隙，event接近wall不能证明CPU准备很少或GPU kernel占满该区间。

**Verified（同期GPU）：** [gpu_state.csv](../experiments/co_design_kvzap_persistent_20261116_r1/received/gpu_state.csv)
只按实际trial group区间并集筛选，排除模型采集及各层源预载间隔；显存时钟均1215MHz：

| 输入 | 1Hz样本数 | 整卡used/free MiB | SM MHz | GPU利用率 | 功率W | 温度 |
|---|---:|---|---|---|---|---|
| 4096 | 9 | 3103～3153 / 37174～37224 | 765～930 | 5～38% | 36.27～50.94 | 32～33℃ |
| 16384 | 26 | 9305～9443 / 30884～31022 | 765～1410 | 1～73% | 36.19～76.43 | 32～33℃ |

未见容量压力证据；1Hz与阶段快照仍不能排除瞬时干扰，也不能据利用率定位HBM瓶颈。

**Proposed（解释，非Profiler归因）：** 这版Persistent在全部已测8/32/128步都慢于两条重建路径，未观察到回本。
例如4k层17，首次整理826.51µs分摊到128步仅6.46µs/步，而累计平均仍6701.71µs/步；
差距不能解释成“首次Packing还没摊够”。源码及复制账显示，每步仍进行CPU集合/位置处理、必要旧行筛选、
逐head拼接和最终flatten，历史payload可能复制多遍；持久保留逻辑状态本身没有消除这些工作。
缺少分项Profiler，不能把差距全部归给CPU、kernel或HBM，也不能由此证明持久布局无价值、GPU达到极限或专用硬件必需。
16k高保留的层17仍是Boolean优于Index，不能把一种Gather路径当作统一胜者。

**Proposed（本轮验收与停止）：** 用户授权的小规模正确性、三路径短序列、4k/16k真实128步及8/32/128前缀测量已完成，
结果是正确性通过、直接持久参考在给定ready-source边界下未回本；保留全部负结果。
这没有闭合完整Phase 2：下一步应先针对CPU位置/selector编译、重复历史复制和head边界迁移做最小软件瓶颈诊断，
再决定是否改用GPU侧映射/减少拼接或调整Consumer布局；任何硬件候选都应基于改进后的合理GPU路径比较。
本轮停止，不自动进入新优化、额外CUDA、derived或RTL。

**Unknown：** 未计入的dense源Cache维护对完整部署比较的影响、优化GPU更新路径、Full-KV系统对照、真实HBM/能量与硬件收益；
自然停止和128步以外输出。128步恰好覆盖初始128保护记录的成熟，首个Decode新建记录要到第129步才首次成熟，
本轮不宣称覆盖“Decode出生记录再成熟”的完整周期或更长输出回本。

## 13. Phase 2：持久更新的CPU与GPU分项诊断

### 13.1 问题、源码差异与本次范围

**Proposed（本次授权）：** 用户要求先拆分CPU位置/集合、索引上传、历史KV筛选与拼接、Attention，
确认主要瓶颈后提出最小优化方案。本轮只增加诊断，不应用优化，不修改KVzap策略、Consumer、依赖或RTL。
复用§12已有4步及4k/16k各128步真实输入，不重新运行模型或采集轨迹。

**Verified（当前执行位置）：**

| 工作 | 本实现的位置与代码 |
|---|---|
| Snapshot成员匹配、旧位置扫描、生成行选择、更新位置记录 | CPU Python/CPU Tensor；[transition_selection](../../kvpress/research/sparse_kv_persistent.py#L63)及update_packed位置处理 |
| 整数行索引上传 | CPU Tensor的`.to(cuda)`；原索引在CPU生成，上传调用可能等待此前GPU工作 |
| K/V筛选、逐head拼接、最终flatten拼接 | CUDA Tensor上的PyTorch操作，由现有GPU kernels执行；不是在CPU复制KV |
| 长度/累计偏移、Attention | GPU归约/分配及带Host同步的max.item，随后调用已有FlashAttention；CPU负责提交 |

**Verified（FastKVzip代码与本实现的区别）：** 原[EvictCache追加](../../../FastKVzip/prefill/attention/kvcache.py#L85)
对K/V分别调用`update_flatten_view`；[CUDA实现](../../../FastKVzip/csrc/csrc/cuda_api.cu#L86)分配完整新Tensor，
随后每次用一个kernel把旧segment和新行直接写入最终输出。它仍复制历史KV，并不是原地/零复制追加。
本实现没有调用该扩展，而是普通PyTorch逐head临时拼接、再整体拼接；还额外维护CPU Python集合和逐记录位置。
这些额外CPU循环/第二次完整复制不能归因于FastKVzip不可避免的策略成本，更不能归因于KVzap选择算法。
扩展文件可定位不等于本轮已加载、兼容或测量；本轮没有额外编译或调用其CUDA扩展，原stream风险仍按§5.7保留。

### 13.2 测量实现与口径

**Verified（代码及CPU检查）：** [update_packed](../../kvpress/research/sparse_kv_persistent.py#L91)新增可选
`measure(label,function)`，默认分支保持原Torch操作，诊断分支只包围相同工作；没有把实际工作移出计时。
[序列入口](../../tools/run_kvzap_persistent_baseline.py)新增`profile` action，schema为`kvzap-persistent-profile-1`。
相关CPU测试包括插桩/普通结果一致、条件性标签顺序、event预初始化、单位和统计分离；初版48 passed，后述trace分类补检后为49 passed。
`py_compile`、`bash -n`及`git diff --check`通过。GPU语义检查须另读实际制品，不能由此宣布GPU通过。

| 标签 | 包含的工作 | 可解释的测量 |
|---|---|---|
| cpu_selection | 完整transition_selection，含历史成员/身份可用性检查及selector创建 | 纯CPU Host span |
| cpu_index_processing | 每head selector.all及必要的CPU where | 纯CPU Host span |
| cpu_position_update | selector.tolist、历史位置遍历、新旧身份顺序检查与追加 | 纯CPU Host span |
| index_upload | CPU int64索引转到CUDA | Host调用时间及提交包含型CUDA区间；Host可能等之前的队列 |
| old_filter | 旧K/V的index_select | Host提交时间及CUDA区间 |
| head_concat / flatten_concat | 各head旧＋新拼接 / 最终整体拼接 | 分别记录，不能将两次复制当成一次 |
| attention_metadata / attention | 长度/累计偏移/max.item / 原FA调用 | Host与CUDA分别记录，max.item可能等之前的拼接 |
| initial_pack / residual | 首次整理 / 检查、切片、控制、测量及末同步等未归属工作 | 首次整理单列，residual不伪装成某个GPU算子 |

**Proposed（执行协议，实际结果见§13.4）：**

1. 先复核旧PASS的输入/profile/环境，再用真实StageRecorder插桩路径与普通路径逐步比较K/V、位置、长度、复制账及FA输出精确一致。
2. 小规模4步先行；完整诊断分别为4k/16k、层0/17/35、128步。warmup1，每层4组control/instrumented交替先后，状态每次重新初始化。
   CPU用Host时钟，GPU段加预先实际初始化的event对；不逐段加同步，只在完整轨迹末同步。保存配对总时间、逐段/逐步值及插桩增加的费用。
3. 仅层17另用前8步运行已有Torch Profiler，关闭shape/stack/memory采集。只有实际CUDA活动非零，才报告scoped inclusive device时间与Memcpy活动；
   嵌套算子互相重叠，不能累加。trace是诊断制品，不作为正常性能计时；失败/无CUDA活动明确Unknown，不安装修复或伪造GPU时间。

CPU处理可以与先前GPU工作重叠；上传和metadata的Host时间可以含等待。手动event区间仍包含提交空隙，
不能当纯kernel时间，也不能将CPU span与GPU区间相加凑成100%。Host residual包括插桩本身，须结合无插桩控制与Profiler判断。
本action不重新测峰值，只报告常驻重放输入基点；§12的显存/ready-source边界继续适用。

### 13.3 任务状态与验收要求

**Verified（启动）：** 空闲检查后仍使用GPU0的A100-PCIE-40GB与已有FastKVZip环境。
独立tmux为`kvzap_persistent_profile_r1:pipeline`，远程根为
`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261116_persistent_profile_r1/`，
按[run_remote.sh](../experiments/co_design_kvzap_persistent_profile_20261116_r1/run_remote.sh)先4步、再4k、再16k；
[launch.log](../experiments/co_design_kvzap_persistent_profile_20261116_r1/launch.log)记录启动，旧结果不覆盖。
阶段、配对UTC与1Hz GPU记录继续保留。
**Verified（终态）：** [stages.tsv](../experiments/co_design_kvzap_persistent_profile_20261116_r1/received/stages.tsv)
记录全部阶段通过，2026-11-16 14:54:35 UTC结束（北京时间22:54:35）；
[pipeline_exit_code](../experiments/co_design_kvzap_persistent_profile_20261116_r1/received/pipeline_exit_code)为0。

**Proposed（验收）：** 正确性等价、配对计时和测量扰动、CPU各段、上传/复制/Attention区间都须有实际记录；
纯kernel归因还需实际CUDA活动支持。优化方案必须针对已确认的主要费用，并明确哪些是本参考的实现选择，
哪些是当前布局的历史搬运义务；本轮不以单个范围的结果证明硬件收益或完整Phase 2通过。

### 13.4 实际分项、瓶颈判断与最小优化建议

**Verified（实际制品与正确性）：**
[4步结果](../experiments/co_design_kvzap_persistent_profile_20261116_r1/received/short/summary.json)、
[4k结果](../experiments/co_design_kvzap_persistent_profile_20261116_r1/received/4096/summary.json)、
[16k结果](../experiments/co_design_kvzap_persistent_profile_20261116_r1/received/16384/summary.json)均为PASS。
共3层×(4＋128＋128)=780步真实StageRecorder路径与普通路径的K/V、位置、长度、复制账和FA输出精确一致；
各组control/instrumented先后均衡，逐组复制账一致。对应输入沿用§12原始same-set BF16 gate的PASS证据，
本轮不把精确等价检查称为重新跑了一遍2340项独立dense reference或任务质量验证。

下表为 **Verified（128步Host累计中位数，ms）**。CPU合计为各trial内三项纯CPU span之和再取中位数；
配对额外费用为每组“插桩－控制”的差值中位数，不要求等于两个独立中位数相减：

| 输入 | Layer | 无插桩控制 | 插桩完整路径 | 纯CPU合计 | 纯CPU/插桩Host | 配对插桩额外费用 |
|---|---:|---:|---:|---:|---:|---:|
| 4096 | 0 | 286.211 | 385.629 | 154.256 | 40.00% | 99.180 |
| 4096 | 17 | 849.406 | 912.234 | 728.550 | 79.86% | 62.828 |
| 4096 | 35 | 285.246 | 401.678 | 116.348 | 28.97% | 116.432 |
| 16384 | 0 | 495.735 | 595.779 | 359.193 | 60.29% | 100.045 |
| 16384 | 17 | 3045.695 | 3101.913 | 2891.244 | 93.21% | 52.493 |
| 16384 | 35 | 376.201 | 490.315 | 205.492 | 41.91% | 113.540 |

Host占比表示插桩路径中主机线程被这些工作占用的时间，不是删除它们后必然可获得的加速比例。
层17插桩增加相对control约7.40%/1.72%；其它层约20%～41%，细粒度event/提交开销有明显扰动。
本action不含§12旧benchmark的中间prefix屏障，且运行时环境可能波动，跨轮差异不解释为优化收益。

**Verified（层17手动分项，128步各段累计中位数除以128，µs/步）：**

| 工作 | 4k Host | 16k Host | 解释 |
|---|---:|---:|---|
| CPU成员/集合处理 | 4519.673 | 18206.106 | 含Python全历史扫描、集合与selector构造 |
| CPU位置更新 | 1040.678 | 4186.830 | 含tolist、逐位置遍历及新旧位置记录 |
| CPU索引处理 | 128.514 | 188.132 | selector.all及必要CPU where |
| 索引上传调用 | 85.387 | 90.956 | 含提交/潜在等待，不是纯H2D传输时间 |
| 历史K/V筛选调用 | 81.962 | 71.197 | Host侧Torch调用时间，不是完整设备执行时间 |
| 逐head拼接调用 | 283.743 | 292.372 | Host侧所有head K/V调用累计 |
| 最终整体拼接调用 | 30.200 | 30.164 | 异步提交可能先返回，不能从Host短推设备没有费用 |
| Attention metadata调用 | 125.824 | 140.778 | 含max.item等待可能性 |
| FA调用 | 142.295 | 167.509 | Host提交费用；CUDA活动另列 |

首次整理、控制/切片、event记录与结束同步另在原JSON中；不能通过相加这些阶段中位数精确重构总中位数。

**Verified（独立8步Profiler，层17）：** 两长度都有实际kernel与Memcpy记录。
[4k trace](../experiments/co_design_kvzap_persistent_profile_20261116_r1/received/4096/layer_17_profiler_trace.json)
含282个kernel＋35个Memcpy，累计分别2459.365/109.952µs；
[16k trace](../experiments/co_design_kvzap_persistent_profile_20261116_r1/received/16384/layer_17_profiler_trace.json)
为258＋23，累计4928.335/99.744µs。只按`kernel/gpu_memcpy/gpu_memset`分类，不包含GPU用户注解区间。
以下为CPU scope所关联的CUDA子工作累计µs（8步，不是128步，也不是正常基准计时）：

| 阶段 | 4k关联CUDA时间 | 16k关联CUDA时间 |
|---|---:|---:|
| 索引上传 | 79.520 | 58.368 |
| 历史KV筛选 | 444.609 | 384.385 |
| 逐head拼接 | 904.032 | 2138.151 |
| 整体flatten拼接 | 271.712 | 997.281 |
| Attention metadata | 452.002 | 432.642 |
| Attention | 287.617 | 662.787 |

同期Profiler的CPU集合scope为38036.494/147052.530µs，CPU位置scope为9283.145/36000.091µs，
明显大于上述设备工作。CPU与GPU可重叠，scope统计含子操作，不能把两种时钟或嵌套算子相加成为总时间/百分比。

**Verified（Profiler分类复核）：** 原summary的`scoped_operations`存在同名CPU record_function与GPU annotation两类行；
带CPU时间的行，其device_total是所关联的CUDA工作；CPU为0的同名行可能只是较长的GPU注解区间。
原`cuda_activity_count`的454/394包含137/113个注解，不等于kernel数。
本次解释按CPU scope与trace真实类别核查；原JSON/trace保持原样。
随后只修正解析器，未来输出显式区分device_type、CPU scopes、GPU annotations及真实设备活动，并在原trace上复核分类；
新增分类测试后相关CPU测试49 passed，无需重跑GPU，也没有因此改动更新操作或算法。

**Verified（环境边界）：** 配对trial区间并集内，4k有15个1Hz点、整卡used3105～3153MiB/free37174～37222MiB；
16k有31点、used9305～9483/free30844～31022MiB。所采样SM时钟均765MHz；没有容量压力证据，
仍不能用1Hz排除瞬时干扰或直接推带宽瓶颈。该诊断没有另做峰值/模型显存测量。

**Proposed（瓶颈判断）：** 对最慢且保留量高的层17，手动纯CPU span、未插桩控制和真实CUDA活动共同支持：
当前主要费用是本参考的CPU全历史集合/位置维护，不是Attention，也不能把巨大差距归因于FastKVzip分配新Tensor本身。
低保留层尚有较显著的小操作/提交及插桩扰动，不能把层17的80%/93%泛化到所有输入。
FastKVzip的历史复制确有成本，但它的追加kernel直接写最终输出；本参考的Python集合扫描和双重拼接是额外实现选择。

**Proposed（最小优化方案，本轮不实施）：**

1. **先只替换CPU集合与位置处理。** 持久位置/creation serial改用整数Tensor，按完整Snapshot做批量索引和比较，
   生成old-row selector及更新后的位置；避免每步转Python列表、重建set和逐记录循环。
   保留同样的成员、身份/位置及DROP不复活检查，不改变Snapshot输入、F/P规则、native边界、KV布局或FA Consumer。
2. **先验证再计时。** 与现有参考逐步比较K/V、ID/position、selector和FA输出；重放同一8/32/128前缀及三条路径，
   计CPU与上传的实际费用，不将移走CPU处理当作免费。验证收益和新瓶颈后再继续。
3. **再决定是否消除双重拼接。** 若搬运/提交成为主要费用，再研究一次分配最终Tensor、按head直接写目标，
   减少中间Tensor及第二遍历史复制；优先现有PyTorch能力。是否需要融合CUDA、预留空间或其它Consumer仍待后续证据，
   不因原FastKVzip已有kernel就默认本项目扩展可直接兼容或获益。

**Proposed（本轮验收与停止）：** 用户要求的分项测量及瓶颈复核已完成，GPU执行位置和FastKVzip差异已有源码/活动证据。
最小优化仅为设计建议，没有应用、没有性能承诺；完整Phase 2与硬件价值仍未通过，不开始RTL、derived适配或依赖修改。

## 14. Phase 2：首步位置与集合Tensor化

### 14.1 授权、修改与不变的比较条件

**Proposed（2026-11-17执行范围）：** 用户授权按§7.6/§13.4顺序逐步调整。先处理已定位的CPU历史集合/位置开销，
验证并复测后再决定是否消除双重拼接；本轮未预先实施后者。继续采用KVzap原生post-hook、window128、
相同完整Snapshot和原始选择，保持现有Head-contiguous BF16 K/V、单query/GQA4及FA Consumer。

**Verified（代码）：** [sparse_kv_persistent.py](../../kvpress/research/sparse_kv_persistent.py)保留默认
`position_mode="python"`作对照；新增`pack_initial(..., position_mode="tensor")`：

- 每head位置使用CPU int64 Tensor，历史selector由完整Snapshot按原位置批量索引得到。
- 批量检查位置有界且严格递增；历史选中数量必须与Snapshot一致，拒绝缺失记录复活。
- 位置保留和追加用Tensor操作，热路径不再将全部历史记录转列表、建set或逐条Python遍历。
- CPU/GPU职责和K/V操作序列保持：CPU产生行索引并上传，GPU执行原有历史`index_select`、逐head拼接和最终flatten拼接。
  K/V逻辑复制账保持同一口径；位置Tensor创建和处理继续计入完整时间，新增位置Tensor构建位于分项标签之外，计入residual。

**Verified（执行入口）：** [run_kvzap_persistent_baseline.py](../../tools/run_kvzap_persistent_baseline.py)
新增`--position-mode tensor`，check逐步比较旧Python参考的selector、K/V、位置、长度、复制账和FA输出，
并继续执行独立same-set dense数值gate。模式写入结果并参与正确性证明匹配，不能用旧python PASS替代Tensor路径检查。
`position_tuples()`只在未计时的正确性区转换，不在更新热路径中转换。

### 14.2 正确性与测量协议

**Verified（CPU检查）：** 原相关回归合计 **64 passed**，保留2项既有Swig警告。
新增覆盖多步Tensor/Python逐步一致、全保留/部分DROP/空旧head/多记录追加、重复或无序身份、复活拒绝及插桩一致；
计时检查覆盖两种位置模式的交替顺序、独立轨迹及相同prefix协议。`py_compile`、远程脚本`bash -n`通过。
CPU通过不替代下面尚未验收的真实GPU结果。

**Proposed（远程协议；实际结果待验收）：** 复用§12已有真实输入，不重跑模型或改变选择：

| 顺序 | 输入及门槛 | 测量 |
|---|---|---|
| 1 | 旧4096-token、4步轨迹，3层；Tensor与Python及same-set dense均须通过 | 三路径1/2/4步；额外Python/Tensor持久路径配对 |
| 2 | 旧4096-token、128步轨迹，3层；同样先检查 | 三路径8/32/128步；额外持久模式配对；分项诊断 |
| 3 | 旧16384-token、128步轨迹，3层；同样先检查 | 同上 |

**Verified（测量代码）：** 三路径仍采用6组循环/反向顺序；另加`--compare-position-modes`，
两条持久轨迹各自重新初始化，6组Python/Tensor顺序交替，各先执行3次，逐组检查累计复制账一致。
该额外比较要求偶数trial，并与三路径结果分别记录；包含首次整理、位置/索引处理、上传、原GPU操作及相同prefix同步。
分项诊断沿用普通/插桩配对和独立8步Profiler，不将Profiler作为正式计时。
两条Gather仍使用已就绪dense源，源Cache维护未计费；重放常驻显存与真实Cache容量、逻辑复制量与HBM事务仍分别解释。

### 14.3 远程任务与当前验收状态

**Verified（预检与启动）：** GPU0 A100-PCIE-40GB、UUID `GPU-8717ce45-fab9-4849-e76a-4e6b0e4f92b8`
预检17MiB/0%、无计算进程；旧输入及FastKVZip/HeadKV环境存在。新建隔离源码副本，未修改环境或覆盖旧结果。
已启动独立tmux **`kvzap_persistent_tensor_r1:pipeline`**；
[launch.log](../experiments/co_design_kvzap_persistent_tensor_20261117_r1/launch.log)和
[run_remote.sh](../experiments/co_design_kvzap_persistent_tensor_20261117_r1/run_remote.sh)保留本地启动记录与协议。

远程根：`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261117_persistent_tensor_r1/`。
`pipeline.log`、`stages.tsv`、`gpu_state.csv`及逐阶段日志位于该根；每次检查失败即停止，结束写`pipeline_exit_code`。
后续先核查终态与各PASS/FAIL，再分析同轮配对结果；启动不等于GPU正确性或性能通过，不反复轮询。

### 14.4 实际结果与后续判断

**Verified（终态与正确性）：** [pipeline_exit_code](../experiments/co_design_kvzap_persistent_tensor_20261117_r1/received/pipeline_exit_code)
为0，[stages.tsv](../experiments/co_design_kvzap_persistent_tensor_20261117_r1/received/stages.tsv)记录全部通过，
2026-11-17 03:12:39 UTC结束（北京时间11:12:39）。
[short](../experiments/co_design_kvzap_persistent_tensor_20261117_r1/received/short/correctness/summary.json)、
[4k](../experiments/co_design_kvzap_persistent_tensor_20261117_r1/received/4096/correctness/summary.json)、
[16k](../experiments/co_design_kvzap_persistent_tensor_20261117_r1/received/16384/correctness/summary.json)
共2340项三路径same-set Decode检查通过，另外780步Tensor与Python原参考selector、K/V、位置、长度和FA精确对应。
两长度分项诊断的768步普通/插桩对应另有记录，不将其算作新增独立dense oracle检查。

以下为 **Verified（128步累计wall中位数，ms；比值为逐trial Python/Tensor比值的中位数）**，
来自同轮两模式配对，不用两个独立中位数相除代替配对比值：

| 输入 | Layer | Python | Tensor | 配对时间比中位数 |
|---|---:|---:|---:|---:|
| 4096 | 0 | 283.647 | 225.621 | 1.260× |
| 4096 | 17 | 848.007 | 244.798 | 3.462× |
| 4096 | 35 | 246.523 | 227.085 | 1.085× |
| 16384 | 0 | 498.589 | 251.058 | 1.987× |
| 16384 | 17 | 3019.103 | 386.981 | 7.844× |
| 16384 | 35 | 334.068 | 231.938 | 1.439× |

每模式先执行3次，逐组每个前缀的K/V复制账精确相同；本次没有减少GPU K/V复制。
所有已测前缀的allocated增量峰值与§12相同。以上是持久路径相对旧CPU实现的改善，非Full-KV或模型端到端加速。

**Verified（三路径组独立测量）：**
[4k benchmark](../experiments/co_design_kvzap_persistent_tensor_20261117_r1/received/4096/benchmark/summary.json)、
[16k benchmark](../experiments/co_design_kvzap_persistent_tensor_20261117_r1/received/16384/benchmark/summary.json)
中，Tensor Persistent在8/32/128步仍慢于Boolean/Index。例如128步layer17，4k三路径为
56.185/49.328/252.720ms；16k为61.766/67.643/401.840ms。该Tensor值与上表来自不同测量组，不能混作同一paired样本；
Boolean/Index跨轮也有波动，不将其变化归因于Tensor优化。

**Verified（分项和扰动）：** 4k/16k layer17的纯CPU/插桩Host为42.33%/59.03%，配对插桩额外费用/control约27.43%/20.30%。
16k前8步Profiler实际关联CUDA子工作：head concat2136.931µs、flatten997.380µs、FA663.391µs；
CPU集合/位置/索引scope为9220.259/11914.255/3011.015µs。CPU仍有显著费用，不能把剩余全部归因于搬运，
也不能把scope相加成为完整时间。原JSON/trace保留于各长度的`profile/`。

**Verified（噪声和显存）：** 配对event/wall最大差在4k benchmark/profile为14.336/16.339µs，16k为22.328/27.799µs，均为整段区间；
短输入layer17配对Tensor N4 trial2、4k layer17 Boolean N128 trial1、16k layer0 Persistent N8 trial3存在超过各组中位数1.2倍的原始样本。
同期GPU未见容量压力，SM时钟有变化；1Hz采样不能解释全部长尾或证明HBM瓶颈。

**Proposed（验收与下一步）：** 首步在限定轨迹内通过正确性和同轮配对检查，支持“原CPU逐记录处理是可减少的实现开销”。
拼接确有可削减CUDA工作，但元数据和提交费用仍显著；据此进入§15直接写出对照，是否值得仍由实际结果决定。
统一源Cache维护、有效Full-KV执行对照和完整Phase 2回本尚未闭合，不由本轮改善推定硬件价值。

## 15. Phase 2：最终目标一次分配与直接写出对照

### 15.1 单变量候选与正确性

**Proposed（依据）：** §14测量后按已授权顺序研究双重拼接。本轮固定CPU Tensor位置/集合处理、Snapshot、KVzap选择/生效边界、
Head-contiguous布局和FA，仅改变K/V写出方式。保留`write_mode="concat"`控制；新增`write_mode="direct"`：
先计实际selector数量并分配最终K/V，再逐head将保留旧行及新行写入目标切片；有DROP时用现有Torch
`index_select(..., out=目标切片)`，其余用`copy_`。不产生旧行筛选的K/V中间Tensor、逐head拼接Tensor或最终flatten复制。
这些是现有PyTorch操作，不引入额外CUDA编译或依赖。

**Verified（代码与CPU）：** 入口增加`--write-mode direct`并纳入proof匹配；check仍以原Python concat参考检查selector、K/V、
位置、长度及FA，允许明确的复制账变化，另检查direct的输出payload。普通/插桩路径均采用选定write mode。
新增空旧head、多记录追加、部分/全部保留、源数据不变、直接目标切片及插桩检查，相关回归共 **74 passed**、2项既有Swig警告。
direct专项使用warning-as-error亦通过；CPU无resize警告不替代GPU数值检查。

**Proposed（成本口径）：** direct的K/V逻辑写入记为一遍输出payload；源读、CPU布局计数、目标分配、行索引上传、多个`copy_`/`index_select`
及提交费用均继续计时。减少逻辑复制不保证更快，更多小操作可能抵消收益；这不等于零复制、原地追加或HBM实测流量。

### 15.2 远程协议与验收状态

**Verified（协议代码与启动）：** 复用§14相同旧输入，仍先4步，再4k/16k各128步；每阶段先真实正确性再计时。
三路径仍6组轮换/反向，额外`--compare-write-modes`在相同CPU Tensor处理下交替配对concat/direct，6组各先执行3次，
各自fresh初始化并计首次整理、输出布局、分配及更新；copy账预期不同，分别报告。
另按相同规则采集普通/插桩配对和8步Profiler，新增`cpu_output_layout`、`allocate_output`、`direct_write`标签。

独立tmux **`kvzap_persistent_direct_r1:pipeline`**已启动；
[launch.log](../experiments/co_design_kvzap_persistent_direct_20261117_r1/launch.log)、
[run_remote.sh](../experiments/co_design_kvzap_persistent_direct_20261117_r1/run_remote.sh)记录启动和协议。
远程根：`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261117_persistent_direct_r1/`，
保留`pipeline.log`、`stages.tsv`、GPU状态及各阶段输出；旧代码快照/结果不覆盖。

### 15.3 实际结果与采用结论

**Verified（终态）：** [pipeline_exit_code](../experiments/co_design_kvzap_persistent_direct_20261117_r1/received/pipeline_exit_code)为0，
[stages.tsv](../experiments/co_design_kvzap_persistent_direct_20261117_r1/received/stages.tsv)全部阶段通过，
2026-11-17 03:27:35 UTC结束（北京时间11:27:35）。
[short](../experiments/co_design_kvzap_persistent_direct_20261117_r1/received/short/correctness/summary.json)、
[4k](../experiments/co_design_kvzap_persistent_direct_20261117_r1/received/4096/correctness/summary.json)、
[16k](../experiments/co_design_kvzap_persistent_direct_20261117_r1/received/16384/correctness/summary.json)
共2340项三路径same-set检查通过；780步与原Python concat的selector、K/V、位置、长度和FA精确对应，direct每步写入payload另行通过。
既定数值gate不变，最大门槛占比4k为0.5、16k为4/7。两长度profile共768步普通/插桩精确对应。

以下为 **Verified（128步累计wall中位数，ms）**，来自同轮concat/direct配对；比值为逐trial比值中位数，
不是独立三路径组，也不以跨轮差值作为直接写出的收益：

| 输入 | Layer | Tensor concat | Tensor direct | concat/direct配对比值 |
|---|---:|---:|---:|---:|
| 4096 | 0 | 224.574 | 231.108 | 0.973× |
| 4096 | 17 | 244.944 | 264.488 | 0.925× |
| 4096 | 35 | 225.803 | 230.614 | 0.980× |
| 16384 | 0 | 270.791 | 276.638 | 0.973× |
| 16384 | 17 | 379.114 | 398.514 | 0.947× |
| 16384 | 35 | 238.251 | 242.513 | 0.982× |

[4k benchmark](../experiments/co_design_kvzap_persistent_direct_20261117_r1/received/4096/benchmark/summary.json)、
[16k benchmark](../experiments/co_design_kvzap_persistent_direct_20261117_r1/received/16384/benchmark/summary.json)
及short的全部已测层/前缀，concat/direct配对比值中位数均小于1，direct更慢。
独立三路径组的direct仍慢于Boolean/Index；128步layer17分别为4k 56.259/50.802/277.497ms，16k 62.429/71.131/402.642ms。

**Verified（减少复制的实际范围）：** 下表复制量来自本轮配对账，单位为逻辑K/V写入MiB，不是HBM事务。
本轮memory窗口仅测direct及Boolean/Index；concat峰值若引用§14属于另一轮，不能称本轮配对峰值。

| 128步layer17 | concat逻辑写入 | direct逻辑写入 | direct allocated峰值增量MiB |
|---|---:|---:|---:|
| 4096 | 2717.173 | 1216.305 | 20.044 |
| 16384 | 11007.912 | 5094.263 | 80.124 |

**Verified（设备操作机制）：** 各长度前8步layer17诊断中，§14 concat与本轮direct的真实kernel/Memcpy数分别为
4k `282/35 → 138/243`，16k `258/23 → 114/255`；direct有208/232次DtoD Memcpy。
kernel数减少，但所有真实设备leaf活动反而为`317→381`、`281→369`；不含GPU用户注解。
这来自两轮独立Profiler，只用于机制说明；延迟判断仍以上述同轮配对为准。
direct新增输出长度计数，且逐head旧/新切片的复制调用更多；CPU元数据/小操作/提交仍显著，不能归因于HBM带宽已成为主瓶颈。
profile的CPU/插桩Host在4k layer17为42.31%、16k为61.89%，插桩额外/control约24.27%/16.95%；不能据此承诺可消除的比例。

**Verified（噪声和环境）：** 4k benchmark/profile最大整段|wall−event|为13.997/13.770µs，16k为19.695/12.219µs。
short layer0 Index N2 trial0及16k layer0配对direct N8 trial3有超过各组中位数1.2倍的样本，event/wall同时增大，成因Unknown。
同期未见容量压力；SM时钟变化、1Hz采样及插桩扰动仍限制细粒度归因，不将低利用率当作带宽或能量结论。

**Proposed（采用结论）：** 保留 **`--position-mode tensor --write-mode concat`** 为当前持久路径的主性能配置；
direct作为减少逻辑复制/临时峰值的诊断分支，未获延迟收益，不自动替换主配置。Boolean/Index继续作为实际性能对照，按场景分别报告。
CLI默认position mode仍为python以保留旧调用，优化配置须显式指定；模块默认和旧结果不因候选存在而改写。

**Proposed（后续最小工作）：** CPU位置更新仍会在已编译selector/行索引后再做布尔位置选择，可在既有实现内研究复用CPU行索引，
all-keep复用旧位置，再做同轮验证；不删无复活或身份检查。完整执行比较还须统一dense源追加/维护计费，补有效Full-KV对照及Decode新建记录成熟范围。
这些工作尚未实施，不能用本轮局部改善或direct负结果宣布完整Phase 2通过、GPU达到上限或硬件必需。
本轮两项调整和相应远程复测已完成；没有改动算法、依赖、原生模型Cache或RTL。

## 16. Phase 2：统一生命周期计费、Paged Consumer与最小增量布局

### 16.1 正式记录与本轮范围

**Proposed（2026-11-17用户授权）：** 将Drive讨论中的GPU基线、公平比较、布局和长Decode问题落实为本地设计依据，
先调查Consumer与明确验收，再实现一个最小增量布局并做小规模GPU正确性检查。本节不是新的性能结论；
§9—§15的旧结果和适用范围继续保留。**本地仓库及原始制品为正式记录，Drive仅是讨论与决策的中间媒介。**
KVzap仍是首个真实前端，不等待FastKVzip-derived Adapter；借鉴其存储组织不改变KVzap阈值、窗口或post-hook生效边界。

### 16.2 统一计费合同

**Proposed：** 保留§10—§15的ready-source组件结果，另建立共同起止点的生命周期比较；两种口径不混算。
起点为原始Prefill K/V与post-prefill完整S/P就绪、候选尚未建立运行backing；计入首次整理、容量预留和metadata初始化。
每步只提供真实Q、新K/V及当前/随后post-hook canonical S/P，不预载未来每步完整dense源。
前端规范化/Adapter检查作为所有路径一致的共同成本单列或一致排除；各路径自行产生的selection/index、上传和适配不能免费排除。

| 路径 | 必须自行维护、计费的状态与消费 |
|---|---|
| Full-KV执行对照 | Dense容量`[H,T0+max_append,1,D]`，逐步写新行，readonly FA kvcache直接消费实际长度；不强迫全量Gather |
| Boolean / Index | 各自维护与Full-KV相同规则的dense源并追加，再按相同KVzap集合Gather＋varlen；计索引、源维护及目标整理 |
| Tensor＋concat控制 | 沿用当前持久语义，首次Packing及历史筛选/复制、位置维护、追加和varlen消费全部计费 |
| 最小Paged增量候选 | 自行维护cold/tail、Page目录和实际长度，直接Paged消费；计tail整理、页写入/分配、metadata与Consumer适配 |

**Proposed：** 各路径包含CPU处理、索引上传、源append、分配/扩容、ReadPlan准备/发布、Attention metadata、FA、
同步及旧状态寿命；终点是N次Attention Reader结束且实际post-hook逻辑提交，不为不存在的N+1强行整理。
默认单请求、串行stream，源/旧Reader必须排空后才可覆盖或释放；重叠执行须另行建立依赖和计时合同。
Predictor、真实模型采集、输入H2D staging、独立oracle单列，不混入本轮backend费用；不得据此宣称模型端到端速度。

**Proposed：** Full-KV使用同一Q/原始KV轨迹计算全保留集合，是执行对照，不是独立Full-KV模型生成或质量结果；
同集合Dense仍是Sparse正确性oracle。Full-KV只接受创建时K/V完整的compact输入，拒绝以旧fake-key DROP K补全。
声明`max_append=257`是容量上界，不使用未来实际mask精确预分配；容量不足显式失败，不驱逐最终KEEP。
报告输入常驻基点、pool allocated/reserved、live页、空槽、tail/scratch、旧新并存峰值及显式逻辑读写payload，
不将pool空闲当物理显存压缩，也不将payload当HBM事务或能量实测。

### 16.3 Paged Consumer调查与选择门槛

**Verified（接口/源码，不是新probe通过）：** §4已记录FA/FlashInfer的request-level页表不能直接证明per-head独立页链可用。
本地既有[FA 2.8.3.post2接口](../../../FastKVzip/.venv/lib/python3.12/site-packages/flash_attn/flash_attn_interface.py#L1370)
中，`flash_attn_varlen_func`有`block_table`；[readonly kvcache入口](../../../FastKVzip/.venv/lib/python3.12/site-packages/flash_attn/flash_attn_interface.py#L1464)
支持paged K/V、逐sequence `cache_seqlens`及int32页表，page大小要求256的倍数。

**Proposed：** 首版取`P=256`，8个原KV heads映射为8条pseudo-sequence，每条Hkv1/Hq4，paged K/V为
`[num_pages,256,1,128]`。Varlen用Q`[8,4,128]`与逐head累计长度；readonly kvcache用Q`[8,1,4,128]`、
`cache_seqlens[8]`及`block_table[8,max_pages]`。沿用BF16、原位置已RoPE的Q/K、最新单Query和实际可见长度，
不按compact rank重新RoPE。probe比较不等head长度、跨页、尾页、非顺序物理页及GQA输出，再从两入口择一。

**Unknown：** 当前GPU上该映射的独立运行、数值gate、页表/长度准备和尾部消费费用；官方API存在不升级为适配通过。
只有通过独立same-set Dense及现有varlen对照后，才采用Paged Consumer；不因失败静默转为Gather并宣称Paged已成功。

### 16.4 最小增量布局与安全交接

**Proposed（首版选择）：** 每head使用不可变的完整cold pages，加一个有界、可重写tail。
tail含不足P条尚未封页的成熟KEEP及保护记录，读取前整理出含新KV的准确集合，并将满P的稳定KEEP前缀封页；
封页后可见tail上限为`(P−1)+129=384`条，封页前scratch最多可有385条。所有非末页必须有效满页，末页以实际长度界定，不允许cold空槽成为页链中间洞。
保护记录首次成熟KEEP进入逻辑cold，凑满P才发生物理seal；二者是不同事件。DROP必须按下一Attention边界排除，
不能为了等待整批而推迟裁剪生效；未满页的KEEP仍在tail参与计算。

**Proposed：** 每head静态pool按初始实际post选择数`initial_count_h + max_append`取整页容量，
不移动整段cold、不因某head增长搬移其他head；只整理有界tail，满页seal后保持地址、身份和K/V不变。
默认stream内先排空旧Reader，将旧tail保留为源，经独立scratch形成下一tail，再覆盖目标并发布新ReadPlan；
不是任意原地覆盖协议。pool、tail与scratch的预留及写入均计费，不引入旧Route-A的全局Admission/Journal体系。

### 16.5 长Decode验收事件与执行顺序

**Verified（现有代码边界）：** [DMS成熟事件](../../kvpress/presses/dms_press.py#L109)和
[原始post-hook采集](../../tools/run_kvzap_software_loop.py#L183)保留`matured_start/matured_drop_mask/score_buffer_length`；
[Adapter](../../kvpress/research/sparse_kv.py#L80)要求当前输入继承上次post状态。
对window128、Decode出生步b，成熟发生在`post(b+128)`，首次消费成熟结果为`Attention(b+129)`。

| 必查事件 | 实际输入与后端验收 |
|---|---|
| 出生与保护推进 | step1新KV原位置T0；每步当前P129、post P128，Q/K/V/ID/原位置对应，保护期间不能提前DROP |
| 新生KEEP | 原始事件给出KEEP后，下一读存在且不再受保护；以后不撤销，逻辑cold与物理seal分别记录 |
| 新生DROP | 原始事件给出DROP后，下一读排除且以后不复活；按实际head/record统计，不凭步数假定分支覆盖 |
| 成熟后读取 | step1在post129成熟→Attention130；step128在post256成熟→Attention257，保留每条实际前驱链 |
| 存储与寿命 | cold页封存后不变；页界/尾部/实际长度精确，无洞、越界或pool超用；源retire和scratch覆盖必须晚于旧读 |

**Proposed（最小矩阵）：** 先用旧4步与128步输入复验Sparse路径和Consumer；旧4步若不是compact，仅作same-set回归，
不伪造Full-KV对照。随后采集同一真实4k请求、层0/17/35、257次Decode的compact轨迹，重点检查
4/128/129/130/256/257边界，逐head统计真实新生KEEP/DROP及其后继读。缺分支明确记未覆盖，再决定最小补充；
257步不代表所有新生KV均成熟，末尾仍受保护是正常状态。真实cold seal可延后，不能把未封页误判为KEEP未生效。

**Unknown（本轮待验收）：** 上述Consumer probe、最小布局实现、真实257步和新的统一生命周期比较结果尚未产出。
本轮先小GPU probe与真实正确性，不启动新性能Benchmark；后续计时只允许使用同输入、同实现配置已完成的正确性gate。
本节由CPU/GPU实际结果继续更新，Drive建议不自动变为Verified，也不据此进入RTL。

## 17. Phase 2：最小Paged增量参考的实现与验证

### 17.1 Consumer调查落实与代码范围

**Verified（源码/API）：** 对照现有FA 2.8.3.post2与
[官方Python入口](https://github.com/Dao-AILab/flash-attention/blob/v2.8.3/flash_attn/flash_attn_interface.py)、
[C++检查](https://github.com/Dao-AILab/flash-attention/blob/v2.8.3/csrc/flash_attn/flash_api.cpp)，
varlen的`block_table`和readonly `with_kvcache`均可表达head-as-pseudo-sequence的分页读取。
每head长度必须单独传CUDA int32向量，不能用Python单个长度替代；页表末维连续、行stride可以保留，
只传实际max长度使用的页表列。两者均不接收新K/V或额外rotary，避免重复RoPE。
FlashInfer仍为[官方布局](https://docs.flashinfer.ai/tutorials/kv_layout.html)调查备选，没有新增安装、JIT或运行适配；首版优先复用现有FA。

**Verified（实现，GPU结果待验收）：**

- [sparse_kv_attention.py](../../kvpress/research/sparse_kv_attention.py)增加paged varlen/kvcache与dense kvcache读取；
  `validate_attention(actual_output=...)`检查实际Consumer输出，继续使用独立原始K/V及固定FP32/BF16 gate，不放宽容差。
- [sparse_kv_paged.py](../../kvpress/research/sparse_kv_paged.py)实现P256的逐head固定页预留、整页cold封存和有界tail；
  一次初始化pool，后续只筛选/拼接/写出tail。旧cold地址和K/V保持，成熟不足页KEEP继续在tail消费。
  `positions/materialize`仅作正确性readback，不在Paged Attention前重建完整连续Tensor。
- [sparse_kv.py](../../kvpress/research/sparse_kv.py)增加raw post-hook事件审计，明确目标出生记录的成熟、后继读取及实际KEEP/DROP覆盖。
- [run_kvzap_incremental_reference.py](../../tools/run_kvzap_incremental_reference.py)提供`probe/check`，没有性能Benchmark子命令。
  五路径分别建立自己的backing：Full-KV、Boolean、Index各有私有预分配dense源；Tensor＋concat控制；Paged候选。
  每步只提供真实新KV与Q，dense源自行append，Gather mask按本路径容量stride准备；不预载未来完整dense GPU快照。
  当前原始dense输入只作为当步独立oracle scratch，Full-KV Consumer直接读Cache，不使用oracle的materialize结果计算。

**Proposed（范围）：** 首选paged varlen，另以readonly paged kvcache作独立probe。当前只是按§16合同组织的功能参考，
五路径及oracle在正确性过程并存，不能把这一进程的时间或显存当作公平Benchmark。后续测量必须每路径独立初始化，
计本路径source/metadata/分配/上传/更新/消费；shared staging和frontend规范化单列，不能从check函数整段推性能。
默认串行stream使旧Reader先于tail覆盖完成；新tail经独立scratch形成，池内覆盖不等于通用异步原地管理协议。

### 17.2 实际CPU验证与长轨迹门槛

**Verified（CPU/静态）：** 相关回归 **111 passed**，2项既有Swig警告；`py_compile`、脚本`bash -n`及`git diff --check`通过。
新增14项Paged检查覆盖cold不变、跨页/封页、tail384/scratch385、空旧head、多记录追加、容量耗尽、成熟KEEP撤销/重新保护拒绝及DROP复活拒绝。
新入口13项CPU检查覆盖dense源独立、固定容量append和NaN padding、Boolean/Index真实选集、错误追加与实际Consumer输出gate。
raw事件检查覆盖短前缀INCOMPLETE、成熟尚未读、KEEP/DROP后继读取、缺分支及篡改拒绝；CPU输入不是新增真实模型证据。

**Proposed（GPU验收）：** probe采用8个不等head长度`[1,127,128,129,255,256,257,513]`、乱序物理页号、
未用槽NaN poison、跨页与row-strided页表，检查两Paged入口、dense kvcache及既有varlen，且读取后pool逐bit不变。
真实旧compact 4k输入先截4步再128步，五路径同集合/Full-KV分别采用各自正确oracle；不把Full-KV输出与Sparse输出直接比较。
随后新4k257步逐层检查当前P129/post P128、KV/身份/位置、sealed cold不改写、Paged两次读取一致，
审计前128个Decode出生位置的`post(b+128)→Attention(b+129)`链；各head缺失的KEEP/DROP分支独立记录。
真实轨迹若未发生新cold seal要如实报告，不能从synthetic seal测试推定真实seal发生。

### 17.3 远程资源、启动与当前状态

**Verified（首次资源拦截）：** `20261117_incremental_pages_r1`启动前guard发现GPU0在预检后被另一进程占用，
记录`GPU no longer idle`并exit1，尚未进入Consumer probe。保留
[startup_check.log](../experiments/co_design_kvzap_incremental_pages_20261117_r1/startup_check.log)，没有干预他人进程或覆盖旧结果。
重新只读检查后选择空闲GPU1，UUID `GPU-1e39b4bf-5d45-c1da-67ac-996f3c63d552`，新建r2隔离目录。

**Verified（重选空闲GPU后启动）：** tmux **`kvzap_incremental_pages_r2:pipeline`**；
[launch.log](../experiments/co_design_kvzap_incremental_pages_20261117_r2/launch.log)、
[run_remote.sh](../experiments/co_design_kvzap_incremental_pages_20261117_r2/run_remote.sh)记录协议和启动。
远程根：`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261117_incremental_pages_r2/`。
顺序为probe→旧compact4步→旧compact128步→真实4k257步采集→257步五路径check；每阶段先guard且任一失败即停止。
复用现有FA与HeadKV采集环境、已有Qwen3-8B/官方predictor和同一cached-book请求，不修改依赖或裁剪策略。

### 17.4 终态、Consumer及五路径正确性

**Verified（终态）：** [pipeline_exit_code](../experiments/co_design_kvzap_incremental_pages_20261117_r2/received/pipeline_exit_code)为0，
[stages.tsv](../experiments/co_design_kvzap_incremental_pages_20261117_r2/received/stages.tsv)全部阶段通过，
2026-11-17 09:11:59 UTC结束（北京时间17:11:59）。r1仅资源guard退出，r2复用GPU1完成；没有环境安装或算法变更。

**Verified（现有binary）：** [probe](../experiments/co_design_kvzap_incremental_pages_20261117_r2/received/probe/summary.json)
中paged varlen、paged kvcache、dense kvcache、dense varlen四入口均通过既定gate，最大E_fa为0.0009765625、允许值0.001953125。
乱序page IDs、page边界、不等head长度、NaN padding及readonly pool逐bit不变均通过。
这是合成组件probe，不能替代真实模型输入；首版真实轨迹采用paged varlen，未在失败后静默Gather。

| 实际输入及原始制品 | 逐层调用数 | 五路径数值检查 | 生命周期目标链 |
|---|---:|---:|---|
| 旧compact 4k/128轨迹的4步前缀：[old_4](../experiments/co_design_kvzap_incremental_pages_20261117_r2/received/old_4/summary.json) | 3×4=12 | 60通过 | 新生记录尚未成熟，INCOMPLETE，0/1024每层 |
| 同一旧compact轨迹128步：[old_128](../experiments/co_design_kvzap_incremental_pages_20261117_r2/received/old_128/summary.json) | 3×128=384 | 1920通过 | INCOMPLETE，0/1024每层 |
| 新4k/257轨迹：[capture](../experiments/co_design_kvzap_incremental_pages_20261117_r2/received/257/capture/capture.json)、[correctness](../experiments/co_design_kvzap_incremental_pages_20261117_r2/received/257/correctness/summary.json) | 3×257=771 | 3855通过 | PASS，1024/1024每层 |

共5835项数值检查，其中1167项Full-KV对全保留oracle，4668项Sparse对KVzap同集合oracle；不能把五路径称为同一个mask。
本轮4步确实来自已有compact128轨迹，不是早期非compact四步数据，因此Full-KV创建时K/V有效。
新捕获有774帧，threshold−4/window128/层0、17、35不变，未遇tokenizer EOS；257是固定执行调用数，不是自然输出或质量评估。
每步current P129/post P128、K/V与身份位置、sealed cold不变、Paged两次读取均通过。
新轨迹Sparse最大`E_fa/(2E_pt)`为层0 0.8、层17 1.0、层35 0.5；层17 call248恰好达到原≤门槛，未加floor或放宽，不称bitwise或严格ULP通过。

### 17.5 真实长Decode事件、页状态与逻辑工作量

**Verified（原始事件及后继读取）：** 前128条Decode新生记录×8 heads×3层，共3072条目标链均完成。
原位置4096为出生step1→post129成熟→Attention130；原位置4223为出生step128→post256成熟→Attention257。
KEEP在后继读保留，DROP在后继读排除；“消费DROP决定”不是读取已DROP的数据。其余末尾新生记录仍可受保护，不能声称257个新生记录全部成熟。

| Layer | 目标KEEP／DROP | 未观察到KEEP的head | 运行中新封cold页 | 最大已发布tail／封页前scratch |
|---|---:|---|---:|---:|
| 0 | 55／969 | 2、4、7 | 0 | 339／339 |
| 17 | 616／408 | 无，8 heads均覆盖两分支 | 6 | 384／385 |
| 35 | 18／1006 | 0、1、3 | 0 | 217／217 |

三个层均有实际KEEP与DROP；24个head均有DROP，18个head有KEEP，缺失的6个head分支明确未覆盖，不由其他head代替。
层17初始66个完整cold页，最终72个；新页发生于Decode29(h4)、51(h1)、107(h0)、141(h3)、173(h6)、240(h5)。
前三次仍来自Prefill保护记录成熟，后三次发生于新生记录开始成熟之后；不能把早期seal当作新生完整生命周期。
层0/35保留初始4/1个cold页，没有新增seal；成熟KEEP可合法停留未满页tail，后继读取已通过。

下表为 **Verified（同一新257步输入的对象尺寸与显式操作账）**。pool是K/V对象预留，不是allocator峰值；写入是逻辑K/V payload MiB，不是HBM计数器。

| Layer | Paged累计写入MiB | Tensor＋concat累计写入MiB | Paged K/V pool MiB | 末次有效prefix payload MiB |
|---|---:|---:|---:|---:|
| 0 | 562.877 | 921.377 | 2.750 | 1.274 |
| 17 | 582.402 | 5542.652 | 10.750 | 9.882 |
| 35 | 483.805 | 578.430 | 2.125 | 0.766 |

分开列出的已分配slots／末次prefix records／尾页空槽／未用预留页槽分别为：
层0 `5632/2610/974/2048`，层17 `22016/20238/754/1024`，层35 `4352/1569/735/2048`，
均满足`allocated=prefix records+尾页空槽+预留页槽`。GPU页表/length为224/512/128 B；CPU position数组20880/161904/12552 B，不代表完整CPU元数据。
Full-KV自有K/V pool每层17.00390625 MiB，按声明4353记录/head容量直接追加和消费，不做Gather；它仍采用head-as-pseudo-batch映射，不宣称最优原生Full-KV性能。
对象账对应最后一次Attention的current P129布局；post257逻辑提交P128后，不强行执行不存在的N+1物理整理。
逻辑写入减少不能推出加速或真实HBM同比下降；正确性过程五个backing与oracle共存，未测scratch/allocator/Consumer临时空间峰值。

### 17.6 本轮验收与保留Unknown

**Proposed（本轮验收结论）：** 统一计费合同、Paged Consumer调查、长Decode事件定义及首个最小增量布局实现已完成。
现有FA分页入口、真实KVzap同集合读取、整页cold不动和有界tail在上述范围内有运行证据，可作为下一轮独立生命周期测量的实现依据。
本地报告、源码与原始制品是正式记录；Drive继续仅作讨论中介，本轮未改Drive或历史R/H报告。

**Unknown：** 新布局的实际CPU/GPU分项时间、提交开销、独立峰值、回本条件、16k/多请求泛化、六个head未出现的KEEP分支、
完整模型Cache接管及未来硬件平台可见性/能量。新的统一生命周期性能比较尚未启动，完整Phase 2仍未验收，不进入RTL。
下一步只需在同一合同下分别初始化和测各路径，避免把含oracle与多backing的check时间当Benchmark；是否有净收益仍由测量决定。
新257步原始输入保留远程`257/capture/attention_inputs.pt`，仅JSON/日志取回本地，没有移动或覆盖旧模型、输入与结果。

## 18. Phase 2：独立生命周期测量入口

### 18.1 实现与共同计费边界

**Verified（代码）：** 在既有[增量参考入口](../../tools/run_kvzap_incremental_reference.py)新增`validate`与`bench`，
保留§17同时持有五种backing和oracle的`check`作为旧功能检查。新入口复用同一组
`initialize_candidate / candidate_step / run_candidate_sequence`；`validate`只在计时外插入逐步独立数值/KV检查，
`bench`不创建oracle、不调用Paged的`materialize/positions`读回，也不保存各步输出或历史Cache。
Full-KV、Boolean、Index、Tensor＋concat、Paged每次各自从新状态运行，前一候选释放后再运行下一候选。

**Verified（代码）：** 每层只共同常驻初始原始K/V及真实逐步Q/新K/V增量；完整canonical S/P在CPU。
Adapter、模型/predictor、输入staging和独立oracle一致排除；各路径自己的CPU集合/位置处理、mask/index上传、
源append、首次packing、容量分配、metadata、后续复制/页更新、Attention及逻辑post提交均在窗口内。
不向Boolean/Index免费提供逐步完整dense源。Full-KV直接append并调用readonly dense kvcache，不强迫Gather。
所有Sparse路径继续使用原生KVzap post-hook的同一选择与边界；本轮不修改算法、阈值或窗口。

**Verified（代码）：** 同一次正式比较的所有4/128/130/257步前缀都按声明`max_append=257`建立容量，
不按前缀长度缩小预留，也不利用未来mask。起点是候选建立自有backing之前，终点为对应Reader完成及post逻辑提交。
物理Cache保留最后一次current-Attention布局，不虚构N+1整理；对象账同时报告canonical sparse post计数和路径自身逻辑计数，
Full-KV的逻辑计数是全部已创建记录。末次输出在终态显存中保留，所有路径一致。

### 18.2 时间、显存与正确性证明

**Verified（实现协议）：** 每条候选先做窗口外kernel预热；每个样本前执行gc、同步与`empty_cache`，
然后从冷allocator重新分配并计入初始化。CUDA events先实际record/synchronize以排除首次event建立。
每组五路径按循环移位及反向执行；10组中每条路径在每个位置各出现两次，保存逐组配对event/wall原始样本、
初始化时点和累计前缀。0/请求前缀均同步；较长前缀包含较短checkpoint的barrier和轻量记录开销。
`cuda_interval_us`包含CPU提交空隙，是提交过程的CUDA区间，不能称为纯kernel忙碌时间；
同步wall包含CPU准备、分配、提交和等待。此处冷allocator策略是已声明的比较条件，不等于生产runtime最佳实现。

**Verified（实现协议）：** 显存另开不计时窗口，每次只运行一个fresh候选：gc/sync/empty→baseline→reset peak→执行→sync→
peak/end→释放→released。报告allocated与reserved绝对值/增量、末次Cache＋输出、共同输入基点及对象/逻辑写入账。
allocator统计不是模型显存压缩，逻辑payload不是HBM事务；位置/页统计只在窗口结束后读取，避免进入后续累计计时。
复核需检查每个窗口释放后allocated回到baseline、同层baseline与共同输入基点一致；reserved单独解释。

**Verified（正确性入口约束）：** `bench --validated`要求`validate`的PASS与当前输入路径/大小/mtime、环境、
profile、Consumer、steps、容量、路径及页大小一致，且覆盖所测层。§17旧多backing `check`不能代替此证明。
不新增哈希框架；制品记录用于确认同一输入和配置，不代替实际数值正确性。
Full-KV逐步对照全保留raw K/V；四条Sparse逐步对照相同KVzap集合，保持既有finite及`E_FA <= 2 E_PT`数值gate。
Full-KV输入仍来自同一Sparse模型轨迹，不是独立Full-KV自由生成或质量比较。

### 18.3 验证、任务与当前状态

**Verified（本地CPU）：** 新增[独立计时测试](../../tests/test_kvzap_incremental_timing.py)，覆盖fresh状态、固定容量、
仅staging真实增量、无hot-path读回、证明不匹配拒绝、event单位/初始化、峰值与释放顺序、Full-KV逻辑计数。
与既有capture/Adapter/Gather/persistent/Paged检查合计**137项通过**，存在原有Swig弃用warning；Python编译与shell语法检查通过。
未改依赖环境，未新增CUDA编译、模型采集、derived或RTL。

**Verified（启动记录，现已结束）：** 使用既有FA环境与GPU1，在独立tmux `kvzap_incremental_measurement_r1:pipeline`运行
[run_remote.sh](../experiments/co_design_kvzap_incremental_measurement_20261117_r1/run_remote.sh)。
远程根`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261117_incremental_measurement_r1/`，
输入是§17已保存的真实4k/257步compact轨迹；逐阶段guard要求无其他compute进程且空闲显存至少35000MiB，
记录1Hz GPU状态和进程、环境、stage及exit marker。先4步逐路径验证→1/2/4步计时，
再257步逐路径验证→4/128/130/257步计时；每轮10组五路径，层0/17/35；Paged与Gather/concat用varlen，Full-KV用readonly dense kvcache。

**Verified（本次复核）：** 257步正确性、独立计时/峰值和声明合同内比较已通过复核，完整结果见§18.5—§18.8。
**Unknown：** 16k/多请求泛化、GPU端canonical descriptor、最优Full-KV配置、原生模型Cache接管、
当前Paged分项瓶颈、真实HBM事务/SM占用/能量及专用硬件收益仍未回答。

### 18.4 已完成的小规模GPU入口验证

**Verified（4步重放）：** [validation](../experiments/co_design_kvzap_incremental_measurement_20261117_r1/received/small/validation/summary.json)
与[benchmark](../experiments/co_design_kvzap_incremental_measurement_20261117_r1/received/small/benchmark/summary.json)均PASS。
同一已有4k轨迹的层0/17/35共60项独立GPU检查通过，其中Full-KV全保留12项、四条Sparse同集合48项。
10组×5路径×3层保存150个fresh计时样本及各自1/2/4步前缀；45个独立显存窗口均满足
`released.allocated == baseline.allocated == common_input.allocated`，每层共同基点为16826368 B。
小规模容量明确为`max_append=4`，仅用来验收入口；不与正式`max_append=257`的4步前缀混算。

下表每格为“4步累计同步wall中位数ms / 峰值allocated相对共同基点的增量MiB”，包含首次初始化与0/1/2/4同步：

| 层 | Full-KV | Boolean | Index | Tensor＋concat | Paged |
|---|---|---|---|---|---|
| 0 | 1.901 / 16.292 | 3.765 / 17.424 | 3.527 / 17.424 | 8.730 / 3.740 | 13.342 / 2.107 |
| 17 | 1.987 / 16.292 | 4.071 / 25.564 | 3.898 / 25.564 | 12.038 / 27.956 | 12.771 / 10.185 |
| 35 | 1.955 / 16.292 | 3.703 / 16.924 | 3.445 / 16.924 | 8.307 / 2.318 | 12.180 / 1.364 |

**Verified（有界观察）：** 此短样本Paged降低了峰值增量，仍比其余路径慢；Tensor＋concat高保留层的旧新KV与拼接临时量
使峰值高于Full-KV。层0 Boolean有7.458ms的单次长尾，约为其中位数1.98倍，保留原始配对样本不删点。
初始化本身的路径/层中位数为0.736—2.240ms；不能将4步总费用当steady-state每步费用。
event/wall接近不能证明GPU持续忙碌，因为event区间包含CPU提交空隙。
三个样本存在从初始化延续到所有prefix的固定正`wall−event`差：层0 concat trial9约270µs、
层17 concat trial1约271µs、层35 Paged trial4约269µs。保留两套原始时间，原因仍Unknown；
不删点、不扣时，也不把固定起点差解释为每步新增成本。完整同期GPU监控现已取回，复核见§18.5。
上述结果先证明新入口可正确运行、样本独立且显存释放自洽，不能替代257步回本分析或宣布硬件机会。

### 18.5 257步终态、正确性与环境复核

**Verified（终态及取回）：** [pipeline_exit_code](../experiments/co_design_kvzap_incremental_measurement_20261117_r1/received/pipeline_exit_code)为0，
[stages.tsv](../experiments/co_design_kvzap_incremental_measurement_20261117_r1/received/stages.tsv)全部阶段通过，
任务于2026-11-17北京时间19:21:25结束。脚本结束使唯一tmux窗口/会话随之退出；会话消失不表示结果丢失。
本次只读取已结束制品，取回全部JSON、日志、1Hz GPU状态及实际代码快照；已有本地文件与远程逐字节一致，未覆盖差异数据。
远程快照的8份Python源文件与当前对应源码逐字节相同，没有新增哈希清单。
约1GB的原始Q/K/V输入仍保存在§17远程capture目录，本次没有重采模型、运行GPU/RTL或修改依赖。

**Verified（正确性）：** [257 validation](../experiments/co_design_kvzap_incremental_measurement_20261117_r1/received/257/validation/summary.json)
与[257 benchmark](../experiments/co_design_kvzap_incremental_measurement_20261117_r1/received/257/benchmark/summary.json)均PASS，
输入路径/大小/mtime、环境、profile、Consumer、steps、容量、路径和页大小等proof配置匹配。
3层×5路径×257步共**3855项检查**通过，其中Full-KV全保留771项、四Sparse同集合3084项，全部finite、K/V exact及数值gate通过。
Sparse最大`E_FA/allowed`为层0 0.8、层17 1.0、层35 0.5；层17四路径在call248达到允许上界，不写成有额外数值余量或bitwise等价。
三层各1024条、合计**3072条**出生→首次成熟→后继读取链匹配；KEEP/DROP分别为55/969、616/408、18/1006。
层0 heads2/4/7、层35 heads0/1/3仍缺真实KEEP分支，不由总步数补齐覆盖。
本轮逐步验证数据、位置和最终页状态；六次具体seal及旧cold逐页不变的witness继续引用§17，
不把旧`check`的额外观察重复计为新`validate`检查。

**Verified（环境观察）：** [environment](../experiments/co_design_kvzap_incremental_measurement_20261117_r1/received/environment.txt)
为A100-PCIE-40GB、Torch2.7.0+cu128、FA2.8.3.post2，使用既有环境。
[GPU状态](../experiments/co_design_kvzap_incremental_measurement_20261117_r1/received/gpu_state.csv)共241条1Hz记录且stderr为空；
[阶段进程记录](../experiments/co_design_kvzap_incremental_measurement_20261117_r1/received/gpu_processes.log)在阶段边界没有其他compute进程，
各阶段guard均记录空闲40310MiB。正式benchmark阶段102条采样中显存占用17—591MiB、空闲至少39736MiB、温度36—37℃，
未见显存容量压力；SM时钟210—1035MHz、显存时钟1215MHz，未锁频。
1Hz GPU利用率中位数14%、范围0—38%，这些是粗粒度环境观察，不是kernel占用率、带宽瓶颈或能量证据。

**Unknown（监控分辨率）：** 进程列表只在阶段边界采样，不能排除间隔内短时活动；1Hz不足以检查每个短Full-KV样本的频率或干扰。
与正式计时窗口重合的采样点只有Boolean2条、Index6条、concat14条、Paged25条，Full-KV为0条，已覆盖点的SM时钟均765MHz。
因此不能声称每个配对都在已证实的恒定频率下执行；CPU调度和event/wall固定偏移原因也未定位。

### 18.6 五路径耗时、长尾与时间回本

**Verified（原始样本复算）：** 每层10组轮换/反向顺序中，每路径每位置各出现两次；候选UTC区间不重叠。
原始trial与汇总中位数、trials一致，初始化及各prefix的event/wall累计单调。
下表为**累计同步wall中位数ms**，含首次初始化、真实源维护/更新、Attention及此前checkpoint；
所有前缀固定`max_append=257`，不能与§18.4的小容量4步行直接混算，不是模型端到端时间。

| 层 | 路径 | 4步 | 128步 | 130步 | 257步 |
|---|---|---:|---:|---:|---:|
| 0 | Full-KV | 1.820 | 18.867 | 19.215 | 36.808 |
| 0 | Boolean | 3.880 | 67.658 | 68.729 | 134.067 |
| 0 | Index | 3.537 | 59.467 | 60.396 | 118.342 |
| 0 | Tensor＋concat | 8.873 | 234.097 | 237.719 | 467.450 |
| 0 | Paged | 12.746 | 333.519 | 338.743 | 671.675 |
| 17 | Full-KV | 1.874 | 19.009 | 19.354 | 36.955 |
| 17 | Boolean | 4.011 | 68.837 | 69.915 | 136.239 |
| 17 | Index | 3.732 | 67.149 | 68.250 | 134.495 |
| 17 | Tensor＋concat | 12.665 | 271.151 | 275.177 | 538.514 |
| 17 | Paged | 13.981 | 335.102 | 340.113 | 666.353 |
| 35 | Full-KV | 1.915 | 18.765 | 19.099 | 36.346 |
| 35 | Boolean | 3.727 | 66.849 | 67.890 | 132.436 |
| 35 | Index | 3.483 | 59.135 | 60.060 | 117.167 |
| 35 | Tensor＋concat | 8.652 | 237.828 | 241.533 | 473.624 |
| 35 | Paged | 12.542 | 331.659 | 336.926 | 666.933 |

**Verified（配对回本）：** 3层×4前缀×4Sparse×10组的480个Sparse/Full-KV配对全部更慢，**已测范围无时间回本点**。
257步逐组`Sparse/Full`比值的中位数如下；这是同组比值中位数，不是上表两个中位数相除：

| 层 | Boolean/Full | Index/Full | concat/Full | Paged/Full |
|---|---:|---:|---:|---:|
| 0 | 3.689 | 3.248 | 12.612 | 18.289 |
| 17 | 3.835 | 3.678 | 15.103 | 18.261 |
| 35 | 3.672 | 3.240 | 13.194 | 18.445 |

Paged相对同组concat的257步时间比中位数为1.441/1.196/1.409，也未回本；两条持久路径都慢于两条非持久Gather。
“时间回本”须与特定对照及范围一起报告，不从显存节省自动推出时间收益。

**Verified（初始化已摊薄，持续成本仍在）：** 逐trial用`(T257−Tinit)/257`计算，再取中位数，
三层的post-init平均每步范围为Full-KV137—140µs、Boolean511—526µs、Index453—520µs、
concat1814—2091µs、Paged2583—2607µs。
Paged初始化占其257步总wall的配对中位比例仅0.25%—0.34%；131—257晚段仍约2.57—2.62ms/步，Full-KV约0.136—0.138ms/步。
因此这轮亏损已经包含持续更新/提交/消费费用，不能只用“首次packing还没均摊”解释，也不能断言继续延长输出必然回本。
这些是采样区间内的串行平均，含同步/记录影响，不是稳定GPU kernel吞吐。

**Verified（保留长尾与双时钟）：** 层0 Boolean trial0的4步为5.983ms，是中位数1.54倍；
层17 concat trial5的257步为733.437ms，是中位数1.36倍。原始样本完整保留，不删点或对异常单独重跑。
四组样本从初始化继承约0.26—0.27ms固定正`wall−event`差：层0 concat trial3、层17 concat trial8、
层35 Full trial3及Index trial0；原因未确证，不按每步扣除。CUDA event区间仍含CPU提交空隙，不能据event/wall接近推断GPU忙碌。

**Proposed（待证归因）：** 当前源码确有CPU逐head元数据/位置维护、同步点、多个小Tensor/复制与Consumer准备；
Paged减少完整cold重建也会引入tail gather/concat/write及页/length操作。上述是可能的开销来源，
本次没有新的分项profile，尚不能给它们分配时间比例，或将§13旧实现的CPU占比直接套用过来。
更不能把Paged与Full-KV的全部差额视为专用硬件可消除的时间。

### 18.7 显存、容量与逻辑复制

**Verified（60窗口隔离）：** 正式3层×5路径×4前缀全部满足
`released.allocated == baseline.allocated == common_input.allocated == 19935232 B`。
共同输入为19.01171875MiB＝16MiB初始raw K/V＋257步Q/new-KV的3.01171875MiB，所有候选一致常驻，oracle未进入窗口。
所有终态私有增量均逐字节对应自有K/V、持久GPU metadata及最后8KiB输出，计入各allocation的512B对齐后无差额，
未发现旧backing、Gather临时Tensor或历史输出残留。

下表对应**实际执行257步的窗口**，每格为“**峰值allocated增量 / 终态私有allocated，MiB**”；增量相对上述共同基点，
绝对allocator峰值需要再加19.01171875MiB。全部按257容量执行：Dense为4353记录/head，Paged按各head初选＋257预留整页。

| 层 | Full-KV | Boolean | Index | Tensor＋concat | Paged |
|---|---|---|---|---|---|
| 0 | 17.296 / 17.012 | 18.464 / 17.046 | 18.464 / 17.046 | 3.890 / 1.282 | 3.127 / 2.759 |
| 17 | 17.296 / 17.012 | 27.166 / 17.046 | 27.166 / 17.046 | 29.993 / 9.890 | 11.212 / 10.759 |
| 35 | 17.296 / 17.012 | 17.938 / 17.046 | 17.938 / 17.046 | 2.368 / 0.774 | 2.375 / 2.134 |

**Verified（解释）：** Boolean/Index保留完整dense源，终态接近Full-KV，Gather目标使峰值更高；
concat终态紧凑，但旧packed、逐head拼接和最终新Tensor在更新期间可暂时共存，层17峰值29.993MiB高于Full-KV。
Paged避免完整cold反复重建，层17峰值降为11.212MiB，但按head预留和尾页padding使终态高于concat。
不能写成Paged每层峰值都小于concat：层35 Paged比concat恰高8KiB；两者在低保留场景的峰值很接近。
释放后reserved为24—78MiB，下一窗口清理后baseline.reserved均24MiB；这是allocator保留段，不是数据泄漏或live容量。

**Verified（Paged容量账）：** 最后一次current-Attention的`allocated slots = live records + 尾页padding + 未用reserve`：
层0为`5632 = 2610 + 974 + 2048`；层17为`22016 = 20238 + 754 + 1024`；层35为`4352 = 1569 + 735 + 2048`。
最终cold页数4/72/1；发布tail最大339/384/217，封页前scratch最大339/385/217，符合有界设计。
post257已逻辑提交，物理backing仍是最后Reader读取的current集合；不以额外N+1整理改善终态表。

**Verified（显式逻辑K/V写入，含初始化，MiB）：**

| 层 | Full-KV | Boolean / Index | Tensor＋concat | Paged |
|---|---:|---:|---:|---:|
| 0 | 17.004 | 337.871 | 921.377 | 562.877 |
| 17 | 17.004 | 2479.402 | 5542.652 | 582.402 |
| 35 | 17.004 | 211.760 | 578.430 | 483.805 |

Paged相对concat减少高保留层17的重复写入，但低保留层的tail gather＋concat＋write可能多于一次Gather。
这些计数是源码显式目标写入payload，不含所有隐式读写、metadata或事务，**不是实测HBM Read/Write**。
Full-KV的Attention需要读取更多记录，不能只比较上表写入就断言总访问或能量更低。

**Unknown（模型显存结论）：** 重放仍共同保留初始raw K/V及预载的未来Q/new-KV；实际集成中持久路径可在packing和旧Reader结束后回收source，
本harness未实际回收它，也未接管原生模型Cache或包含模型权重。因此私有pool/峰值差是已测backend结果，不能直接称整模型显存压缩。

### 18.8 本次验收、公平性与后续边界

**Proposed（依据上述Verified结果采用的验收结论）：** 本次五路径在**单个真实4k请求、三层、257步、BF16/GQA4、单stream、固定容量、冷allocator及声明起止点**下，
正确性、统一生命周期计费、独立event/wall和显存隔离复核通过，已经实现这一合同内的公平比较。
**GPU基线建立这一项认定为有界完成**：负结果同样是可用基线，不要求Paged先快于Full-KV或达到软件性能上限。
后续以这版结果为参照开展诊断，不改写旧计时/显存，也不将Phase 2剩余分析重新称为“尚无GPU基线”。
本次相较旧ready-source结果补齐了各路径源追加维护、有效Full-KV对照、首次整理、长期成熟事件和单候选峰值，
不再因为“没有可比测量入口”而无法判断这组实现的盈亏。按累计wall中位数，已测结论为：**Full-KV最快，Index次之；
两条持久路径无时间回本，Paged有私有显存收益，但当前实现仍最慢。**

公平比较的边界同时明确：

| 项目 | 本轮已满足 | 尚未证明/未计入 |
|---|---|---|
| 输入与选择 | 同一真实Q/K/V；Sparse保留结果、位置和native post-hook边界相同；Full全保留另作执行对照 | 独立Full-KV模型生成、质量、其他请求/16k在新合同下的结论 |
| 生命周期费用 | 自有源、初始化/预留、索引/metadata上传、更新、Attention、同步及post逻辑提交计费 | 模型/predictor、共同Adapter和输入H2D排除；高效GPU端descriptor生成未实现 |
| 布局与Consumer | Gather/concat是head-contiguous varlen，Paged是paged-varlen，Full为readonly dense kvcache；实际适配费用包含 | 这是布局＋Runtime＋Consumer整体执行对照，不能单独归因compaction；并非统一kernel微基准 |
| 显存 | 单候选、固定257容量、共同基点、无oracle污染、峰值/终态/释放自洽 | 原始source实际释放、生产allocator复用和整模型显存未实现 |
| Full-KV效率 | 直接append/read，无全量Gather | 仍从共同输入复制进私有池并用head-as-pseudo-batch；原生Cache可复用现有backing时可能更省初始化，未证明Full最优 |
| 测量与平台 | 10组顺序平衡、原始配对event/wall、完整日志和GPU状态 | 冷allocator/串行条件不同于生产重叠；未锁频，1Hz不能排除短时干扰，未获取真实HBM/SM/能量计数 |

**Unknown（§18停止点；§19随后补充分项证据）：** 当前Paged持续费用的分项及可消除上界、合理的软件改善空间、
更广工作负载的回本区域，以及专用引擎必须支付的提交/同步/带宽/存储和集成成本。
六个head缺KEEP仍是覆盖限制；跨算法迁移和原生Cache接管未完成，不能由本轮通过推出泛化或系统收益。
本轮负结果不能证明GPU本质不适合，也不能证明专用硬件必需；约18倍时间比不是硬件收益预算。

**Proposed（后续方向，本次不执行）：** 优先针对现有Paged/concat的CPU位置/metadata、同步与提交、tail搬运和Consumer做最小分项归因，
复用已有真实输入，确认哪部分软件可减少，再选择最小优化或新增验证点；不为追求正结果直接扩大输出/上下文矩阵，
不先冻结硬件。进一步实验、实现或16k新合同复测需后续用户授权。
本次仅取回、离线复算JSON/CSV、比对代码并修订本报告、README及项目总览，没有重跑原有CPU/GPU测试或启动新实验，Drive未修改。

## 19. Phase 2：Paged分项诊断

### 19.1 基线地位与本轮范围

**Proposed（用户确认的阶段结论）：** §18的GPU基线已在真实4k/257步/层0、17、35及其声明合同内建立。
本轮复用同一输入，诊断Paged的CPU处理、metadata上传、tail整理/写回、Attention和同步；先定位再提出最小优化，
不修改KVzap选择、保护规则、post-hook生效边界、页大小或依赖环境，也不覆盖§18制品。

**Verified（代码）：** Paged create/update与Paged Attention新增默认关闭的`measure(label, fn)`，
复用既有StageRecorder和Profiler解析器；已有普通入口与§18代码快照/结果继续保留。
CPU snapshot/历史成员检查、逐head计划与提交单列；index/length及初始化metadata上传、tail gather/concat/write分别计时。
Attention包装层拆开CPU布局、Q准备、cu-length metadata、实际FA及`lengths_cuda.max().item()`；
后者包含设备归约与主机等待，不能归为FA kernel。库内不新增事件或同步，只有外部诊断器记录时钟。

### 19.2 正确性、计时与扰动协议

**Verified（已执行协议）：** 先4步再257步，层0/17/35；每层先真实event-hook与普通路径逐步比较K/V、位置、长度、
页/字节账及FA输出，并重新执行独立raw same-set数值gate；终态accounting还须与§18保存的PASS一致，之后才计时。
fresh control/instrumented各4次，交替顺序；沿用冷allocator起点，初始化计费，事件预先实际record/sync。
诊断器只在轨迹末尾额外同步，不在每个stage或prefix插入fence，原有阻塞上传及`.item()`同步照常执行；
因此这些diagnostic control时间不能替换§18含prefix barrier的正式基线。
初始化和逐步stage行都保留，CPU span、Host提交span、CUDA区间及末同步等待并列；CPU/GPU重叠，不混加成100%。
`consumer_length_sync`和阻塞上传可能等待前序工作，末同步只代表最后的等待，不能视为全部同步费用。
`unassigned_host_us`为总wall减去不重叠的所有stage Host span，已包含末同步等待及计时器/事件记录等残差；
不得再与`ending_sync_host_us`相加，也不把残差全部分给某一算法或GPU操作。
层17另用最小8步Torch Profiler诊断；只将`kernel/gpu_memcpy/gpu_memset`当真实设备活动，排除annotation，
Profiler时间不作正常性能基准，不宣称HBM计数或能量。

**Verified（插桩边界）：** 将原操作分组为局部函数会增加Python调用边界，临时Tensor寿命也可能略有变化。
本轮未应用性能优化；新普通control用于同轮诊断，配对差额记录插桩影响及运行波动，§18旧性能/显存保持原样。
已有CPU对照还检查冻结Paged库与新默认库的518个合成生命周期状态，K/V、位置、accounting、seal事件精确一致。
这不代替真实GPU gate；实际GPU结果及最小优化建议见§19.5—§19.8。

### 19.3 CPU检查与远程任务

**Verified（CPU）：** 新增[profile检查](../../tests/test_sparse_kv_paged_profile.py)7项，覆盖258步全KEEP/混合DROP、
实际成熟与封页、无部分写入、varlen/kvcache调用组装以及stage分类/事件单位与诊断driver；
其中FA plumbing使用stub，不冒充GPU验证。与既有capture/Adapter/Gather/persistent/Paged检查合计**144项通过**，
2项原有Swig warning；Python编译、CLI与shell语法、`git diff --check`通过。

**Verified（资源拦截）：** GPU1预检已占用；GPU2在预检后又被其他进程占用，r1于GPU初始化/实验前guard退出1，
[pipeline.log](../experiments/co_design_kvzap_paged_profile_20261117_r1/received/pipeline.log)保留5,628MiB占用、34,676MiB空闲的拒绝信息。
没有干预他人进程；r1结果目录和tmux窗口保留，失败不算功能或计时结果。

**Verified（新启动）：** 重新预检GPU7空闲，在新根`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261117_paged_profile_r2/`
和独立tmux `kvzap_paged_profile_r2:profile`启动[run_remote.sh](../experiments/co_design_kvzap_paged_profile_20261117_r2/run_remote.sh)。
脚本返回后保留交互shell，并设置本窗口`remain-on-exit`，避免结果完成即看不到会话。
使用§18同一FA环境及同一4k/257输入；先4步再257步，每阶段启动前guard检查空闲/无其他compute进程，连续记录GPU状态。
本地源码只增加诊断hook、复用记录器及`profile`入口，没有更改原算法、依赖或应用优化；Drive未修改。
R2现已正常结束，终态与完整结果见§19.5—§19.8；启动记录和r1拦截记录继续保留。

### 19.4 已完成的4步诊断gate

**Verified（小规模）：** [small profile](../experiments/co_design_kvzap_paged_profile_20261117_r2/received/small/profile/summary.json)为PASS。
3层×4步共12次真实event-hook/普通路径的K/V、position、长度、页/字节账及FA输出精确一致，独立raw gate通过，
最大gate比层0/17/35为0.1667/0.4444/0.5；终态与§18原small proof accounting一致。
4组交替顺序、stage rows→totals及`whole_wall = stage Host spans + residual`复算自洽。

| 层 | control同步wall中位ms | instrumented中位ms | 同组额外wall中位ms |
|---|---:|---:|---:|
| 0 | 13.580 | 17.308 | 3.633 |
| 17 | 13.311 | 15.955 | 2.713 |
| 35 | 12.541 | 16.233 | 3.661 |

**Verified（有界信号）：** 插桩轨迹中纯CPU span占其wall的逐trial比例中位约39%—45%；
最大CPU阶段是`cpu_plan`（4步累计2.89—3.46ms），其次`cpu_validate`（1.72—1.97ms）。
tail concat/write各有约1.1—1.45ms Host调用span，实际FA调用的Host span约0.63ms，末同步约8—10µs。
小规模不采Profiler，不能把这些Host或CUDA区间叫纯设备kernel时间。
配对差额单列，比例不直接套到普通control，也不把纯CPU span全部视为硬件可移走时间；完整257步与最小优化结论见下节。

### 19.5 257步终态、正确性与资源

**Verified（终态）：** R2的[pipeline_exit_code](../experiments/co_design_kvzap_paged_profile_20261117_r2/received/pipeline_exit_code)为0，
[stages](../experiments/co_design_kvzap_paged_profile_20261117_r2/received/stages.tsv)全部通过，任务于2026-11-17北京时间20:49:01结束。
完整JSON、日志、Profiler trace、GPU状态及9份Python代码快照已取回；快照与对应当前源码逐字节相同。
会话`kvzap_paged_profile_r2`保留交互shell，r1失败会话和制品也保留，没有干预他人进程。

**Verified（真实GPU gate）：** [257 profile](../experiments/co_design_kvzap_paged_profile_20261117_r2/received/257/profile/summary.json)为PASS。
3层×257步共**771项**实际event-hook与普通路径K/V、position、长度、页/字节账及FA输出精确一致，独立raw数值gate全部通过；
Sparse最大gate比层0/17/35为0.8/1.0/0.5，仍保留层17等号边界。每个配对的终态accounting与§18原257 proof完全一致。
加上small 12项共783项，不能重复记为新的模型质量或自由生成结果。
4组交替顺序、UTC不重叠、stage原始值与汇总及Host闭合复算通过，计时内没有oracle或materialize。

**Verified（资源观察）：** [gpu_state](../experiments/co_design_kvzap_paged_profile_20261117_r2/received/gpu_state.csv)共80条1Hz记录，stderr为空；
正式阶段67条中used17—697MiB、free至少39630MiB、温度31℃，无容量或热压力迹象；阶段边界compute列表为空。
GPU7为A100-PCIE-40GB，Torch2.7.0+cu128/FA2.8.3.post2与§18相同，没有环境修改。

**Unknown（扰动与平台限制）：** 未锁频，正式阶段SM为210—945MHz。
落在control计时窗口内的10条采样均765MHz；instrumented的12条中5条765MHz，其余795—945MHz。
配对差额因此混有不同动态频率、主机调度和记录器影响，不能严格称纯observer开销；1Hz及阶段进程采样也不能排除短时干扰。
新control含新增局部函数边界且不设prefix barrier，也不同于§18当轮运行条件，不能据两轮绝对时间差宣称退化或优化收益。

### 19.6 CPU、上传、tail、Attention与同步

**Verified（同轮诊断，ms）：**

| 层 | control同步wall中位数 | instrumented中位数 | 同组额外wall中位数 |
|---|---:|---:|---:|
| 0 | 789.864 | 1051.771 | 257.436 |
| 17 | 728.364 | 898.707 | 154.641 |
| 35 | 910.738 | 1199.763 | 299.018 |

同组额外时间/control比例中位约32.5%/22.0%/32.8%，故分项结果用于归因，不替换正式基线时间。
以下为**互斥Host span分组**，先每trial求和再取中位，单位ms；每trial各组和精确闭合总wall，
但各组中位数不能重新相加当总时长中位数。CUDA区间另存在JSON中，不与Host相加。

| Host分组 | 层0 | 层17 | 层35 |
|---|---:|---:|---:|
| 初始化各阶段 | 1.580 | 1.802 | 1.699 |
| CPU生命周期处理：validate/plan/head commit/commit/post | 364.587 | 371.215 | 370.750 |
| index/length上传调用 | 55.198 | 26.504 | 64.826 |
| tail gather＋concat＋write调用 | 218.548 | 175.484 | 287.052 |
| Consumer布局、Q和metadata准备 | 29.151 | 27.554 | 35.112 |
| 实际FA调用的Host span | 36.601 | 34.705 | 41.267 |
| Consumer长度归约/回读及等待 | 10.885 | 10.342 | 12.668 |
| 末尾显式同步等待 | 0.010 | 0.010 | 0.009 |
| 其余Host残差，已扣末同步 | 334.749 | 252.626 | 384.475 |

**Verified（持续CPU工作）：** 全部纯CPU spans占插桩wall的逐trial比例中位约35.2%/42.2%/31.4%，不能换算成普通路径可消除比例。
其中`cpu_plan`约223/239/222ms，`cpu_validate`约98/95/104ms，是显著高频CPU工作；
CPU生命周期处理平均约1.4ms/步，早1—128步和晚131—257步相近，初始化仅占插桩整段约0.14%—0.20%。
`cpu_plan`混合全历史cold/可用性检查与有界tail选择、位置计划；`cpu_validate`混合形状/容量及完整S/P扫描。
**Unknown：** 内部份额尚未分开，不能将整个scope当作重复检查、可删除代码或硬件可省时间。

**Verified（多小操作频率）：** 每层tail concat/write/head commit各2056次＝257×8heads；
index上传与tail gather次数为1946/814/2014。高保留层17更常`keep.all()`而跳过筛选，
低保留层成熟DROP更多，反而频繁触发逐head上传/gather；因此不能只用保留payload预测更新费用。
tail Host调用的持续费用显著，但既包含CPU提交，也可能包含等待，不能称实测GPU搬运时间或带宽瓶颈。

**Verified（同步边界）：** 末尾wait很小，不代表总同步成本接近零。
逐步`.max().item()`、阻塞上传及Consumer metadata内部标量写入都会形成同步，设备trace见下节。
Host残差还含event记录、stage记录器和未包围Python/view等开销，不把约253—384ms残差全算生产Runtime调度费。
当前证据支持：CPU生命周期及细碎操作的Host处理/提交是优先改善对象，实际FA调用不是主要观察到的Host费用。

### 19.7 最小Profiler的真实设备证据

**Verified（层17首8步＋初始化，诊断而非普通计时）：**
[trace](../experiments/co_design_kvzap_paged_profile_20261117_r2/received/257/profile/layer_17_profiler_trace.json)
中426个真实设备叶活动＝240个kernel/1646.950µs＋186次memcpy/613.664µs，正确排除226个GPU annotation；无memset。
这些是活动持续时间累计，不是整257步时长、GPU忙碌率或HBM访问计数。

| 真实设备工作 | 8步关联累计µs | 观察 |
|---|---:|---|
| Attention两个kernel | 280.802 | 各8次，约35.10µs/读；Host/提交空隙不在此累计中 |
| tail concat | 741.380 | 128个cat kernel，逐head分别处理K/V |
| tail写回 | 474.305 | 128次DtoD，与逐head K/V写回对应 |
| tail gather | 318.207 | 不含初始化gather；总indexSelect64个＝初始化16＋更新48 |
| length max归约 | 48.095 | 每步1次，共8次 |
| length scalar回读 | 20.224 | 8次DtoH，与`.item()`对应 |

**Verified（实际同步）：** trace记录58次`cudaStreamSynchronize`：初始化index/table/length共10次，
逐head index上传24次、length上传8次、length scalar回读8次、Consumer metadata内8次。
metadata中的同步位于`aten::copy_` CPU算子内，对应源码`cu_k[0]=0`的标量写入，不能把整个metadata scope称纯GPU构造。
50次HtoD＝初始化10＋index24＋length8＋metadata标量8；加8次DtoH与128次DtoD，恰为186次memcpy。
Q布局scope没有实际CUDA工作，本轨迹不支持优先优化Q布局。

**Unknown（外推边界）：** 本trace没有覆盖后来六次seal和新生记录成熟，不把8步设备活动比例线性外推到257步，
也不把Profiler CPU时间或嵌套算子关联device_total相加当正常总时间。
设备活动和源码对应表明确实存在大量小提交/同步，但尚无可用HBM事务或带宽占用测量，不能直接宣称HBM瓶颈。

### 19.8 瓶颈判断、最小优化建议与停止点

**Proposed（基于本轮Verified证据的判断）：** Paged的数据通路避免了完整cold重建，但CPU计划/验证和操作发射尚未同步变为高效增量路径。
显著开销已定位到CPU生命周期处理及多个小操作的Host调用；实际FA设备计算也已有有界活动证据，
不能再仅用首次packing或Attention算量解释总时间。此结论属于本软件实现，不是算法或GPU的必然下界。

**Proposed（第一个最小性能改动，仅方案）：** 优先只处理CPU snapshot/plan的重复计算与检查，暂时保持页布局、
tail GPU gather/concat/write、FA Consumer和操作顺序不变，以便隔离效果。
将全历史不变量验证与本步tail选择/位置计划明确分开，复用已有Adapter按同一输入建立的验证结果及逐head counts/flags，
利用成熟KEEP不可撤销的合同减少后端每步重复全域/cold扫描；保留必要的身份、数据可用性、新增、保护成熟及tail映射检查。
不能直接删整个`cpu_plan`，也不能把移出的额外前端工作免费排除；需要时先给这两个CPU内部部分加极少量标记，
再决定确切替换范围。约324—334ms的plan＋validate scope是待处理范围，不是承诺可省时间。

**Proposed（随后独立的小候选，不与首步混改）：** 复用固定`cu_q`/`cu_k`缓冲和零位、由已维护的CPU lengths提供max，
研究减少每步GPU `.max().item()`及metadata标量写入；再考虑一次批量上传各head indices，使用GPU view分头消费。
所有长度、页表边界和读取集合保持精确，实际上传/同步费用仍计入。同步可能承接前序等待，不能承诺将其Host span全额消除。
仅在这些改动后仍有必要时，再研究tail小cat/copy的批量化或减少中间Tensor；当前不要求额外CUDA编译或专用硬件。

**Proposed（后续改动的验收）：** 与冻结§18基线及本次普通路径逐步核对同一输入的K/V、位置、选择、页/字节账和FA，
覆盖真实新生KEEP/DROP、seal和后继读；计时使用同轮普通对照，单列Host/设备及所有新增前端工作，保留原始结果。
首先回答首个CPU改动是否改善完整轨迹及剩余瓶颈，不以Paged必须获胜为门槛，不把CPU span或约18倍旧差额直接兑换硬件收益。

**Verified（本轮完成与停止）：** GPU基线已建立的结论已写入本地，Paged分项诊断与结果复核完成，最小优化方案已提出。
未应用上述性能优化，未改变KVzap选择/生效边界/依赖环境，未新采模型输入、未做derived或RTL；原基线和r1失败记录完整保留。

## 20. Phase 2：首轮CPU冗余去重

### 20.1 审计后的范围与停止条件

**Proposed（2026-11-18用户授权后的首轮范围）：** 先检查可避免的冗余，再实施一次最小优化；只修改Paged的CPU snapshot/plan，
不追求GPU性能上限或Paged必须获胜。旧§18基线、§19诊断及其代码快照完整保留。
选定四项不依赖可信标记、无需改变Adapter或计费边界的CPU去重：

| 项目 | 已核查的重复工作 | 本轮处理 |
|---|---|---|
| protected计数/suffix | 每head分别sum及单独检查suffix | 一次按head归约；只在最大保护长度的小矩阵中批量校验suffix，保留完整P⊆S检查 |
| 历史selected数 | plan循环每head各自扫描历史S求和 | 每步一次按head求和，循环复用结果 |
| tail全保留判断 | 已计算keep.sum后再次keep.all | 复用keep_count，与tail长度比较；空tail同样等价 |
| 两个派生不变量 | 再检查flags成熟/保护顺序和封页后tail上界 | 删除可由前置条件和构造严格推出的重复检查及仅为检查创建的view，真实flags/promotion不变 |

**Verified（推导）：** 初始`torch.where`位置有序，之后保序筛选并追加更大的连续ID，故tail中的pos严格递增。
P为原位置连续suffix且P⊆S；cold仍选中/不受保护，加上历史可用性计数相等，保证全部P恰在新tail且位于末端。
令F为tail内成熟KEEP数量，`promote=P_size*floor(F/P_size)`，则封页后长度为
`F % P_size + protected_count ≤ P_size−1 + window + new_rows`，无需再次逐head验证这两条派生性质。
该去重没有改动选择、位置、flags值、封页时刻或数据可见边界。

**Verified（不能当冗余删除）：** Adapter已验证KEEP/DROP/P生命周期，但Paged独立API接收裸S/P，不能据通常来源直接跳过校验。
本轮继续检查cold及成熟tail KEEP不可撤销/再保护、全部selected历史数据实际可供读取、DROP不复活、P⊆S与连续suffix、
新K/V形状/dtype/device/身份/容量；仍需全部head计划通过后才写GPU，不加入`trusted=True`或验证证书体系。

**Proposed（明确后置）：** GPU长度max回读、固定cu_q、cu_k分配/零位写确有复用候选，但需要同版本长度、缓冲寿命及stream依赖验证，
本轮不实施；cumsum与实际长度/页表准备仍必要。批量index上传、tail GPU gather/concat/write、Attention、页大小与保护窗口均不改。
所有本轮CPU运算仍在普通执行计时内，不把计算移到准备阶段后免费排除。

### 20.2 实现及验证安排

**Verified（代码）：** [PagedKV](../../kvpress/research/sparse_kv_paged.py)实施上述四项CPU去重，API、持久状态、accounting及measure标签保持。
新增[CPU验证](../../tests/test_sparse_kv_paged_profile.py)覆盖不同head保护数量/零保护、空head/tail、多记录追加、258步成熟/封页，
与冻结§19旧库对比K/V、位置、页/字节账、seal及数据操作stage序列，并验证必要非法输入仍拒绝且无部分写入。
CPU通过和代数推导不保证更快；批量归约可能触发Torch线程阈值，收益必须以同轮测量为准。

**Verified（已执行的最小复测）：** 复用同一真实4k/257输入及冻结§19 Paged源码，两个modules只在Paged类上不同，Attention共同保持不变。
先4步再257步，层0/17/35；逐步比较old/new数据、位置、长度、页/复制账与FA，重新执行独立raw gate及旧proof终态对照。
普通完整计时采用同轮fresh、冷allocator和交替顺序，初始化及4/128/130/257前缀同步，容量统一按声明257预留，CPU处理全部计费。
另外仅用小组分项记录核对cpu_validate/cpu_plan的变化，不把插桩时间当普通性能；不重新采模型、不编译CUDA、不改依赖。
无论性能正负，都记录结果并停止本轮，不自动继续Consumer或其它优化。

**Verified（远程定位）：** 本轮发现`ssh algorithm`指向另一台服务器且旧/tmp SSH参数已不存在；通过现有`ssh algorithm_new`
找回原node01/myserver及原输入、旧proof、代码与FA环境，没有修改SSH配置或重新生成数据。
后续作业以原node01与原GPU型号/输入为准，启动前重新guard；不拿另一台SXM机器替代原PCIe比较。

### 20.3 本地检查与同轮比较入口

**Verified（CPU）：** 当前相关检查合计**161项通过**，保留2项既有Swig warning；没有skip冻结库对照，原§19源码制品实际存在。
Python编译、CLI和shell语法、`git diff --check`通过。
测试增加各head不同P长度/全零/全域保护、空head/tail、多记录追加、258步old/new精确状态与数据操作stage序列，
以及7类非法输入的同错误和无部分写入；计时检查确认两variant fresh/交替、容量不随前缀缩小及参考仅独立替换Paged模块。

**Verified（入口）：** [compare-cpu](../../tools/run_kvzap_incremental_reference.py)独立加载冻结旧Paged，
两variant共用Attention、Q/K/V和规范化Snapshot，不global monkeypatch。普通计时10组、每variant先执行5次；
额外4组分项只用于cpu_validate/cpu_plan归因，不替代普通前缀计时；终点显存分别测量。
现有五路径bench/profile默认行为保留，不重新生成原基线。

**Verified（新启动）：** 在原node01/GPU7启动独立tmux `kvzap_paged_cpu_20261118_r1:comparison`，结束后保留shell窗口。
远程根`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261118_paged_cpu_r1/`，
[run_remote.sh](../experiments/co_design_kvzap_paged_cpu_20261118_r1/run_remote.sh)记录先4步后257步协议；
原参考源码只复制到新目录，旧代码/制品不改写。任务现已结束并复核，实际结果见§20.5—§20.7。

### 20.4 4步gate与短样本

**Verified（小规模）：** [small comparison](../experiments/co_design_kvzap_paged_cpu_20261118_r1/received/small/comparison/summary.json)为PASS，
3层×4步共12次新旧Paged的K/V、位置、长度、页/字节账及FA精确一致，独立raw数值gate通过，终态与原proof一致。
下面为4步累计同步wall中位数ms；最后列为每组`reference/new`比值的中位数，不是前两列相除。

| 层 | 冻结旧Paged | CPU去重新Paged | 同组旧/新时间比 |
|---|---:|---:|---:|
| 0 | 13.932 | 13.979 | 1.000 |
| 17 | 12.909 | 12.799 | 1.031 |
| 35 | 12.821 | 12.715 | 1.012 |

**Verified（有界观察）：** 短样本整体近乎持平，不能以局部CPU阶段下降直接宣称完整加速。
诊断中cpu_plan中位数略降，层35 cpu_validate又有偏高样本；原因尚未确定，不通过修改线程环境或删点回避。
正式257步、完整前缀配对和残余费用见下节，原基线不更新为短样本结果。

### 20.5 257步正确性与普通同轮计时

**Verified（终态）：** [pipeline_exit_code](../experiments/co_design_kvzap_paged_cpu_20261118_r1/received/pipeline_exit_code)为0，
[stages](../experiments/co_design_kvzap_paged_cpu_20261118_r1/received/stages.tsv)全部通过，任务于2026-11-18北京时间11:26:13结束。
[257 comparison](../experiments/co_design_kvzap_paged_cpu_20261118_r1/received/257/comparison/summary.json)为PASS；
9份当前代码快照逐字节匹配，本轮独立reference文件与冻结§19 R2旧Paged源码一致，原目录未改写。
输入路径/大小/mtime、profile、环境、Consumer、页大小、steps、capacity及层等proof共同字段匹配；本轮只测两个Paged variant，不冒称重测五路径。

**Verified（真实GPU gate）：** 3层×257步共**771项**old/new K/V、position、长度、页/复制账、FA精确一致及独立raw gate通过；
最大gate比为层0 0.8、层17 1.0、层35 0.5。与small合计783项，所有普通/诊断终态accounting均等于原冻结proof。
4组诊断中每层old/new的全部GPU stage `(decode_call, label)`序列逐条相同；tail concat/write各2056次、
index上传/gather为1946/814/2014、length/FA/item各257次。静态对照也确认CPU plan后的数据路径及提交语句与旧版相同。
这是CPU工作去重，不是减少K/V、改变mask或隐藏GPU复制。

**Verified（普通计时）：** 10组交替，旧/新各先执行5次；raw与汇总、单位、UTC隔离和累计event/wall单调一致。
以下每格为旧／新同步wall中位数ms，均含初始化及此前prefix barrier，所有前缀固定`max_append=257`：

| 层 | 4步 | 128步 | 130步 | 257步 |
|---|---|---|---|---|
| 0 | 12.390 / 12.077 | 335.996 / 318.993 | 341.159 / 323.930 | 667.793 / 640.538 |
| 17 | 13.491 / 13.083 | 331.234 / 322.521 | 336.008 / 327.163 | 650.653 / 639.351 |
| 35 | 12.400 / 12.165 | 340.717 / 325.335 | 345.970 / 330.408 | 678.473 / 654.543 |

**Verified（逐组比较，257步）：** 比值和节省比例均先在每组内计算再取中位数：

| 层 | 同组旧/新时间比中位数 | 同组`(旧−新)/旧`中位数 | 新版更快组数 |
|---|---:|---:|---:|
| 0 | 1.041369× | 3.9725% | 10/10 |
| 17 | 1.041348× | 3.9699% | 10/10 |
| 35 | 1.032567× | 3.1536% | 9/10 |

层17存在跨trial时间趋势，两个总中位数相除约1.018×，与逐组比值中位1.041×不同；不混用这两种统计。
全部正式4/128/130/257前缀共107/120配对更快，257终点29/30更快，**只支持本轮约3%—4%的小幅同组净改善**。

**Verified（亏损与长尾保留）：** small容量4的首步层0仅1/10组更快，总中位数5.313→5.580ms，层35首步仅4/10更快。
新初始化更贵：small三层中位数分别增加约0.68—0.75ms；正式257容量的旧／新初始化为
1.750/2.132、2.018/2.406、1.759/2.119ms。不能写成所有输出长度都改善。
层35 new trial6有750.022ms长尾，对应旧值687.905ms，是257步唯一输组，保留不删点。
层17 new trial7从初始化约257µs继承到末尾约261µs的正wall−event偏移，原因未定，不扣时。

### 20.6 CPU诊断、显存与资源边界

**Verified（额外4组诊断，ms）：** CPU plan＋validate组先每trial相加再取中位数；最后列先每组求旧−新再取中位数。
诊断仍有记录器/频率扰动，不能将其差额直接当普通轨迹可省时间：

| 层 | cpu_plan旧→新 | cpu_validate旧→新 | plan＋validate组旧→新 | 同组净省中位数 |
|---|---|---|---|---:|
| 0 | 200.767→164.228 | 83.424→85.107 | 284.644→249.336 | 34.443 |
| 17 | 225.897→188.962 | 83.518→92.562 | 309.406→283.092 | 25.960 |
| 35 | 203.424→166.936 | 91.446→98.047 | 294.871→264.983 | 30.729 |

plan同组约省36.3—36.5ms，而validate同组反增加约2.4/9.3/5.6ms；snapshot批量化未显示独立收益，初始化也更贵。
故不能宣称四项改动每项都加速。具体CPU算子、线程阈值/调度原因仍**Unknown**，不改线程环境或继续微调追求正结果。
层35small validate的偏高中位数包含单step6152/13071µs尖峰，多数相同形状step约393—430µs；旧/新都出现长尾，不能确证确定性线程阈值归因。

**Verified（GPU显存和写入不变）：** 6个独立终点窗口的旧/新统计整字典相同，均释放回共同allocator基点。
257步私有峰值/终态MiB为层0 `3.1699/2.7588`、层17 `11.2959/10.7588`、层35 `2.4165/2.1338`。
所有GPU写入、metadata上传payload及页/空槽账也保持相同；本轮没有GPU显存或字节量收益，不能称整模型显存优化。

**Unknown（共同固定Runtime分配）：** small共同allocated基点25346048B，而理论输入payload为16826368B；
257步基点28454912B，而理论payload为19935232B，两者均多出固定8.125MiB。
这部分是对两variant一致的固定Runtime分配，来源未确证，不将整个基点都称输入payload或归因泄漏；
raw gate可能创建持久workspace，但该解释未验证。私有增量及释放比较仍自洽，不为解释它重跑或静默清理环境。

**Verified（环境观察）：** [gpu_state](../experiments/co_design_kvzap_paged_cpu_20261118_r1/received/gpu_state.csv)149条，正式阶段119条，stderr为空；
阶段边界compute列表为空，used17—697MiB、free至少39630MiB、温度31—32℃，无容量或热压力迹象。
未锁频，全阶段SM210—1005MHz；落在普通计时窗口内的旧19条、新24条采样均765MHz，诊断窗口频率更分散。
1Hz仍不能排除短时干扰或主机调度差异；各类时钟、活动和Host等待不混加。

### 20.7 本轮结论与停止

**Proposed（依据Verified结果采用的结论）：** 保留这版有限正收益的CPU去重实现及全部旧基线，结束本轮优化。
这轮确认部分重复归约和派生检查确实贡献了成本，整体去重观察到约3%—4%的257步同组改善；
代价是初始化与部分短场景亏损，不能当全场景最优，也没有证明全部原CPU span都属于冗余。
本轮没有新的Full-KV/Index同轮测量，不重算跨轮配对速度比，也没有新增相对它们回本的证据。

剩余费用仍包含逐head cold/可用性校验、tail真实选择与位置计划、页/长度状态维护、多次小上传、tail操作提交和同步。
这些工作中的必要语义与Python/Tensor表达方式仍需区分，不能把本轮剩余费用视为GPU或算法下界、硬件可全额回收的预算。
后续可以据这些实际任务讨论软硬件职责、批任务、设备侧元数据驻留与局部搬运的成本；本轮不自动继续Consumer、批上传或CUDA微调，
也不把Paged必须获胜设为继续条件。

**Verified（完成范围）：** 优化范围先审计后明确，四项CPU去重已实施，161项CPU及783项真实输入检查通过，普通同轮比较、额外诊断和制品复核完成。
KVzap选择、生效边界、页布局、tail GPU/Attention和依赖环境未改；原结果、原代码快照与输入保留，未采新模型、未做derived或RTL。

## 21. 剩余瓶颈、软硬件职责与架构探索条件

### 21.1 去重后仍有哪些问题

**Verified（当前证据）：** §20仅修改CPU工作，观察到约3%—4%的257步同组改善，GPU操作序列、复制账、页和显存不变。
这证明部分实现冗余影响了执行，并没有证明剩余开销都属于算法必要成本或GPU下界。
§18仍是五路径基线：在其当轮合同内Full-KV最快、Index次之，Paged改善部分私有显存指标但没有时间回本。
§20没有重测Full/Index，不能用新Paged约639ms除以旧Full约37ms形成新的配对速度比。

**Verified（新版额外诊断）：** 下表为§20新Paged的257步**插桩Host累计span中位数ms**，
各行按非重叠Host scope求组和后取中位数；CPU snapshot/plan之外仍有head/状态提交等CPU工作。
这些不是普通计时，更不是GPU kernel时间；不与普通总时长或CUDA区间混加，各组中位数不能直接相加成整段中位数。

| 观察项 | 层0 | 层17 | 层35 |
|---|---:|---:|---:|
| CPU snapshot＋plan | 249.336 | 283.092 | 264.983 |
| tail gather/concat/write的Host调用 | 195.043 | 164.401 | 196.808 |
| index/length上传的Host调用 | 51.581 | 25.391 | 53.207 |
| Consumer布局、Q与metadata准备 | 26.883 | 26.437 | 27.070 |
| FA调用的Host span | 33.030 | 32.989 | 33.295 |
| 长度归约/回读及等待 | 10.100 | 9.954 | 10.028 |

全部纯CPU spans约294—327ms（含表中snapshot/plan及其他CPU scope），不再与表内各行重复相加。
另有约237—299ms Host残差，包含诊断记录器、events及未包围Python/view等，不把它全部算生产Runtime费用。
每层仍有2056组tail concat/write、814—2014次index上传/gather及每step长度回读。§19的首8步真实trace验证了多个小kernel、
memcpy与同步；§20源码及stage序列保持，不把旧8步设备持续时间外推为新版257步设备占比。

**Proposed（瓶颈解释）：** 当前应优先关注高频CPU状态处理、细碎GPU操作的提交和元数据往返；
实际Attention不是主要观察到的Host费用。数据搬运本身仍有成本，但尚无证据认定HBM带宽是主瓶颈。
“只整理有界tail”已经成立，“以少量操作高效执行tail更新”尚未实现；两者应分开判断。

### 21.2 软件与硬件分别承担什么

以下为**Proposed（候选职责分工）**，不是已验证的硬件收益：

| 工作 | 软件优先承担 | 专用硬件值得探索的部分 |
|---|---|---|
| profile、packing时机、资源预算、分配/回收 | Host/Runtime作全局策略，维护版本、引用和生命周期 | 不重建全局Page Manager、Admission、Journal或旧M2/R5/R6 |
| Sparse Snapshot、身份/原位置与可供数据映射 | Adapter/Runtime保证准确集合及源数据关联；判断哪些验证应在边界、哪些状态可增量维护 | 仅执行当前任务必需的局部边界/容量检查；不把现有CPU完整扫描逐行翻成RTL |
| indices、长度、页表及Consumer metadata | GPU Device Runtime可研究驻留、复用、批量生成与提交，避免不必要Host回读；这些是合理GPU软件对照也应具有的能力 | 接收设备侧bitmap/indices及预分配目标后自主执行有限任务，产出局部有效数量/映射或完成信息，减少Host逐项组织 |
| tail Gather/Compaction/写入 | 软件选择何时执行、源目标、容量和读取边界 | 主要数据通路候选：融合Gather、保序整理、page/tile写出，减少中间Tensor与多次命令，局部流水执行 |
| Attention适配、ReadPlan发布、旧Reader排空 | 复用现有Consumer，软件维护正确依赖与发布/回收 | 提供匹配task的Completion和可见性服务；不重新设计Attention算术或Partial/Merge |
| HBM服务与部署 | 软件/平台提供地址、内存服务和资源仲裁 | 引擎支付实际读写、buffer/在途、仲裁及fence成本；不能假定免费带宽或直接可接入GPU |

**Proposed（研究重点）：** 候选应回答“一个较粗任务能否替代许多按head的小操作和CPU往返”，而不只提高Copy带宽。
硬件只消费前端已确定的bitmap/indices及其数据视图，不重新计算score、阈值、排名或预算选择。
若Host仍逐head准备所有细粒度命令并逐项等待，只增加一个快速搬运单元可能保留主要瓶颈。
逻辑ID/原位置映射也不能消失：应明确由Device Runtime维护，或随任务以局部sidecar整理并回交，不能把CPU计划费免费归零。

**Unknown：** 上述设备侧Runtime尚未实现，其批处理/驻留本身能省多少、专用引擎还能额外改善多少，需分开评价。
GPU软件同样可采用批处理与融合，这些机制的收益不能自动归为专用硬件贡献。

### 21.3 是否可以开始不写RTL的架构探索

**Proposed（阶段判断）：可以开始条件性架构可行性探索。** 依据是已有真实输入、准确算法/生命周期合同、
可工作的Attention Consumer、统一计费基线、分项证据和一次有界去重。无需继续优化Python直到Paged获胜，
也无需先消除所有Unknown才能筛选架构假设；这不等于完整Phase 2或硬件收益已验收。

首轮探索应并列比较：

1. **软件批任务＋GPU数据处理**：减少Host参与，保留可行GPU实现作为实质对照。
2. **相同软件策略＋有界专用引擎**：只替换已明确的局部数据处理/执行工作，额外计入引擎接口和服务成本。

首选研究对象可暂称Sparse KV Update/Compaction Engine，但保留Head-contiguous和Paged输出候选，不因已有Paged原型就冻结最终布局。
Prefill后的bulk packing与Decode的有界tail更新分开建模：前者可有较大就绪批次，后者包含持续管理成本。
首版batch优先合并同一有效边界内已就绪的heads/工作项；跨层或请求合批须服从依赖，
不能为了凑多步batch而延期DROP。成熟KEEP可以等待凑满页seal，但后继Attention仍必须看到准确集合。

**Proposed（预算而非实测）：** 在首版串行假设下，用不重叠的执行阶段构建完整成本：

```text
T候选 = T初始化 + Σ步(
  T软件计划 + T提交 + T引擎读/整理/写
  + T完成/可见性 + TConsumer准备 + TAttention + T必要同步/回收)
```

这不是把现有Host span、CUDA区间和Profiler累计直接相加；若后续引入重叠，按实际依赖的关键路径比较。
同布局替换应先判断“提交＋引擎＋完成/可见性＋新增适配”能否低于GPU执行对应工作的成本，
然后再检验完整候选相对可用Index/Full-KV路径的时间、容量或资源价值，不仅胜过最慢Paged。
CPU参与量、命令/同步数、GPU管理资源和能量可以作为评价目标，但当前没有SM/能量收益实测。

**Proposed（已有的任务规模约束）：** 当前P256/W128/BF16/D128布局每head封页前最多385条记录，
K＋V每条512B，合192.5KiB payload。这是该布局下单head单次tail更新涉及的K/V记录payload上界，
源/目标/scratch并存以及indices、页表、队列等空间须另计，不是全部物理working set上界或片上buffer/并行lane的硬下界；
流式处理、分块、并行度、buffer与HBM突发效率应探索，不能据此冻结SRAM大小或微架构。

### 21.4 探索的最小产出和否决条件

**Proposed：** 先形成有限的任务合同/职责矩阵、部署与布局候选、字节及命令工作量、
提交/可见性/吞吐/buffer成本预算和敏感性；本轮不写RTL、仿真、综合或新软件实验。
尤其需明确引擎与GPU/Attention共享HBM可达性、缓存可见性、GPU侧提交/完成和仲裁。
若只能外接设备或每step经CPU往返，互连/复制/等待全部计费，这些条件目前仍**Unknown**。

若完整计费的乐观预算也不能优于可行GPU方案，或收益只来自把同样的软件批处理只给硬件路径，
应缩小/否定候选；有可解释余量后再决定是否实现RTL。剩余约327ms CPU span、旧约18倍差距、
以及8步FA kernel时间均不是硬件可回收预算或257步性能下界。

**Verified（本次范围）：** 只读取既有源码/结果并复算新版Host分组，更新本报告和阅读入口，没有修改算法/执行代码、启动实验或开发RTL。

**Verified（Drive讨论同步，2026-11-18）：** 已将§16—§21的规划、五路径基线、Paged诊断、有限CPU去重、剩余Unknown与待讨论决策，
增量更新到[KVZap Phase 2讨论文档](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)第十节，并回读核对正文与三张新增表格；
原第一至第九节讨论与五张历史表格保留。Drive仅用于与GPT讨论，本报告及本地实验结果仍为正式依据。
当前停在讨论交接点，首轮架构探索尚未开始；待用户带回讨论意见后再确定具体工作。本次同步未启动新实验、实现或RTL。

## 22. Phase 2工作包A：执行职责与Consumer成本

### 22.1 采用的收敛计划与停止条件

**Proposed（2026-11-18用户授权执行）：** 采用Drive讨论文档§11的收敛顺序，先完成A，不同时启动B—D。
保留§18五路径和§20有限CPU去重版本、输入及结果。A1区分实际执行、安全校验和诊断职责；
A2复用原node01的真实4k/257步、层0/17/35，比较输入就绪后的Full-KV、Head-contiguous sparse与Paged sparse Consumer。
本轮不改变KVzap native post-hook、阈值、W128、BF16/GQA4、最终选择、原位置和生效时点；
不开发批处理更新器、改依赖环境、采集新模型输入、扩展16k、接管原生Cache或设计RTL。

**Verified（已有边界）：** 正式bench已经排除独立oracle、materialize和数值读回；
当前剩余snapshot/plan检查包含裸S/P API的合法性与生成执行数据的职责，不能预设可直接删除。
本轮A1先形成职责依据，不直接改变热路径或把必要工作移到计时外。

**Proposed（诊断合同）：** 分别观察“KV与输入选择已就绪、Consumer内准备仍计费”及
“Q/长度/页表/varlen前缀和等元数据全部就绪”的已有FA入口调用；完整记录排除的源追加、Gather/Packing、
分配、选择生成/上传及依赖等待。两者为局部诊断，重复读取使用热输入，不代表在线总账或严格性能下界。
保存配对event/wall和原始顺序；CUDA区间仍可能含CPU提交间隙，不称纯kernel时间。
先小规模正确性，再按已有事件选点，覆盖普通调用、首次新生成熟与后继读、真实KEEP/DROP及seal附近；
不按测量结果挑选有利调用，真实缺失分支单列。数值规则沿用独立raw同集合门槛，不放宽容差。

**Proposed（A停止条件）：** 交付职责表、Consumer调用/排除项、必要更新工作量与依赖、
初步消费节省及其限制、一层多head有界任务草案，然后判断进入B、补一项关键证据或缩小候选。
不以Paged胜出为条件，不从旧Host spans相减制造新时间，不将局部差额直接认定为硬件预算。

### 22.2 A1执行职责检查结果

**Verified（当前源码调查）：** 当前`bench`没有混入独立数值oracle；`validate_isolated_layer`才通过observer执行raw/KV/position/FA验收。
`cpu_validate`和`cpu_plan`均混合运行安全与真实计划数据生成，不能按scope名称整体排除。
本轮只分类，不新增省略检查模式；§18与§20执行路径不改。

| 操作与源码依据 | 当前职责 | 本轮判定及后续条件 |
|---|---|---|
| [K/V、新位置、容量检查](../../kvpress/research/sparse_kv_paged.py#L188) | 必要运行安全，避免越界和身份错配 | 保留；静态binding能否只检查一次需要另行定义寿命 |
| [完整S/P、P⊆S、保护suffix及protected counts](../../kvpress/research/sparse_kv_paged.py#L24) | 裸输入合法性＋实际封页计划计数 | 不整体排除；未来局部描述/增量状态是否可替代全扫描仍Proposed |
| [历史selected、cold/tail KEEP、可供性及DROP不复活](../../kvpress/research/sparse_kv_paged.py#L211) | 当前API必要安全，全部head通过后才写入 | 当前不可无条件删除；成熟不撤销语义必要，逐步扫描全部cold不是算法必然 |
| [tail indices、位置、flags及promote](../../kvpress/research/sparse_kv_paged.py#L220) | 产生Gather、目标长度、封页及下次计划所用的数据 | 在线需计费；可改变执行位置/粒度，不能免费预计算未来任务 |
| [index上传、Gather、Concat、写回](../../kvpress/research/sparse_kv_paged.py#L245) | 当前布局更新；scratch避免覆盖仍需读取的源 | 必须计入总账；是否批量/融合留给B，本轮不优化 |
| [cold/tail位置、保护状态、长度与上传](../../kvpress/research/sparse_kv_paged.py#L269) | 后续计划状态及Consumer实际长度 | 实际执行状态需维护；cold历史表示可否收窄仍Unknown |
| seal_events、最大tail/scratch、字节计数 | 纯诊断/研究计账 | 可讨论独立模式，但本轮保留，不从旧wall直接扣减；同函数内appended/total_tokens是运行状态 |
| positions/materialize/accounting及独立FP32/BF16 oracle | 完整验收、终态统计 | 已在普通bench热路径外，不列为新发现的大块可省费用 |
| [Consumer布局/max回读/页表/Q及cu-seqlens](../../kvpress/research/sparse_kv_attention.py#L100) | 当前接口参数与安全检查；回读可能等前序工作 | 在线需提供并计费；A另测metadata-ready调用只是局部诊断 |
| post_version/post_selected逻辑提交 | 标识后继调用可用的post状态 | 保留；当前post不可提前用于当前Attention |
| profiler、stage events及checkpoint | 研究观测/声明同步协议 | 改协议需单列，不与旧总时长直接配对相减 |

**Verified（A1结论）：** 存在纯诊断记录，但未发现可无条件从当前裸S/P API删除的大块合法性检查。
**Proposed：** 完整Snapshot继续作为逻辑描述与独立参考，执行侧将来可采用经验证的局部任务/增量状态；
这是一项明确合同变化，不能作为本轮未经测量的加速结论。

### 22.3 必要依赖、任务草案与既有工作量

**Verified（当前语义）：** `Attention(t−1)`旧tail读取满足stream顺序，且`post(t−1)`和`new_KV(t)`已就绪后，
`U(t)`可落实前驱DROP并追加新KV；写入与长度对Consumer可见后执行`Attention(t)`，
随后才产生/提交`post(t)`，供`U(t+1)`与后继读取使用。同stream排序不要求每条边都Host synchronize。
不得将`post(t)`提前用于`Attention(t)`，不得跨未来Decode攒批延期DROP。

**Proposed（A交付的任务草案，未实现B）：** 一个合法边界内一层8个KV heads，输入为任务/前驱post版本、
已确定的合法局部保留信息、当前新K/V、现有cold/tail视图和身份/位置、预留目标及ready/Reader依赖；
输出为保序更新的tail/新增完整页、每head有效长度与身份关联、匹配版本的完成和可见状态。
完整cold页不动；执行者不重算score，不做全局页分配/请求生命周期或成熟KEEP再驱逐。
前驱post删除与本次追加可以在同一个U(t)中处理，因为二者此时已就绪；当前Attention后的新选择不能并入。
P256/W128下385条/head、8head最多3080条记录只约束当前payload规模，不是物理working set或SRAM下界。

**Verified（复算既有结果，不是新实验）：** 依据§17逐步长度、初始cold及seal，复算257步tail写出并与原字节账一致：

| 层 | tail更新记录总数 | 单head最大记录 | 每步8-head记录合计 min/median/max | tail写出payload MiB |
|---|---:|---:|---|---:|
| 0 | 393967 | 339 | 1484 / 1531 / 1586 | 192.366699 |
| 17 | 495663 | 385 | 1673 / 1915 / 2254 | 242.022949 |
| 35 | 333069 | 217 | 1279 / 1295 / 1313 | 162.631348 |

这只是**当前实现**的逻辑工作量，不是必要最小搬运或HBM事务；还需承担同量Concat目标写入及额外Gather。
共同新KV仅`257×8×512B=1.00390625MiB`；有界tail持续维护远多于新增payload，是否能减少仍须后续实质对照。
前128条新生KEEP/DROP为55/969、616/408、18/1006，六个head缺真实KEEP的限制沿用§17。

### 22.4 A2诊断入口、选点与当前执行状态

**Verified（代码）：** 复用[原入口](../../tools/run_kvzap_incremental_reference.py)新增`consumer`，
不改Full/Index/Paged数据更新或Consumer库。实际当前backing由原`initialize_candidate/candidate_step`逐步建立，
准备过程不在Consumer-only窗口；每个被测wrapper及metadata-ready原生FA入口先执行独立raw同集合gate，
并检查位置、只读K/V及metadata逐字节不变、最终accounting与旧proof一致。
Full读全部记录，不能要求与Sparse输出相同；两种Sparse读相同准确选择。

**Verified（实际执行协议，结果见§22.5）：** 先4步小规模（calls1/2/4），再原4k/257步三层，
固定calls `1,128,129,130,140,141,142,153,248,257`：
1为普通早期，128—130覆盖首次新生成熟和后继读，140—142围绕层17 seal，153补层35首次新生KEEP后继读，
248为既有最紧数值gate回归，257为终点。选点依据既有事件，不按性能挑选；并非测完全部257次Consumer或外推累计时间。
六条件（3布局×2准备口径）12组轮换/反向、每位置两次，各重复16次，预热2次；
每个block输入ready同步在外、完成同步在内，保留wall/event和逐组Full−Sparse有符号差值。
prepared口径额外排除Q/长度/前缀和/active页表准备；wrapper仍计当前Consumer内准备。
三种backing及只读见证共存、重复读取为热输入，不测峰值，不称纯kernel或严格下界，不替代在线总账。

**Verified（本地检查）：** 新增事件选点、三种FA入口shape/GQA/长度/页表/因果/不再RoPE及12组配对聚合检查；
原Paged非法输入不部分写入测试曾因`torch.empty`空槽NaN的浮点比较失败，改为逐字节比较完整池，未改实现或降低检查。
本轮相关CPU检查合计**86项通过**，Python编译、CLI及shell语法、`git diff --check`通过。
远程终态及实际GPU结果见§22.5；本轮不删除必要安全检查，不启动工作包B—D。

### 22.5 A2真实测量、正确性与环境

**Verified（完成）：** 原node01/GPU7的`zsy_2:kvzap_a_consumer_r1`已结束，保留退出窗口。
远程根`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261118_consumer_a_r1/`；
[运行脚本](../experiments/co_design_kvzap_consumer_a_20261118_r1/run_remote.sh)、
[stages](../experiments/co_design_kvzap_consumer_a_20261118_r1/received/stages.tsv)及`pipeline_exit_code=0`支持小规模→正式顺序，
北京时间15:40:41结束。复用原输入与现有Python3.12.15/Torch2.7.0+cu128/FA2.8.3.post2，未修改环境、采模型或编译CUDA。
9份取回源码与当前运行文件逐字节相同；两份结果的输入/环境/容量均通过原proof匹配。

**Verified（实际GPU检查）：** [small](../experiments/co_design_kvzap_consumer_a_20261118_r1/received/small/consumer/summary.json)
为PASS，3层×3点×6入口=54项；[257选点](../experiments/co_design_kvzap_consumer_a_20261118_r1/received/257/consumer/summary.json)
为PASS，3层×10点×6入口=180项，合计**234项**独立raw同集合检查。
正式最大`E_FA/(2E_PT)`为0.5/1.0/0.5，未放宽原gate；39个实际选点K/V与metadata完整只读bit检查通过，
三个backing的最终accounting与原独立proof相同。层17 call141实际封一页；call130、153的成熟KEEP/DROP消费证据存在。
这不是重新检查全部3072条链；未观察到KEEP的六个head仍沿用原覆盖缺口，不称全部分支通过。

**Verified（时间，µs/调用）：** 下表为各层10个既定选点的**组中位数范围**，不是把十点平均成257步总时长。
每点12配对组，每条件16次重复；raw顺序、wall和event都保留。

| 层 | Full wrapper | 连续Sparse wrapper | Paged wrapper | Full prepared | 连续Sparse prepared | Paged prepared |
|---|---:|---:|---:|---:|---:|---:|
| 0 | 102.50—104.25 | 249.95—254.82 | 249.94—256.30 | 47.14—47.63 | 97.61—99.19 | 99.23—102.15 |
| 17 | 102.43—105.37 | 251.83—256.00 | 252.44—256.58 | 47.16—48.25 | 98.26—100.01 | 100.74—104.01 |
| 35 | 102.06—103.96 | 251.98—254.98 | 253.64—256.07 | 47.13—47.47 | 98.43—100.28 | 101.23—101.95 |

prepared仍调用既有FA Python/C++入口并付出内部参数/分配/提交/排队，不等于纯GPU kernel；
event中位数通常比wall低约0.5—0.7µs，也不能由此判断GPU忙碌或算术更慢。
wrapper−prepared同时改变布局检查、Q、max回读和cu-seqlens准备，不解释成纯metadata费用。

**Verified（有符号配对差额）：** 先各组算`Full−Sparse`再取每点中位数，30点全部为负：

| 口径/对照 | 30点配对中位数范围 µs | 原始360组中正差额组数 |
|---|---:|---:|
| wrapper：Full−连续Sparse | −152.72—−147.15 | 1 |
| wrapper：Full−Paged | −154.32—−147.72 | 1 |
| prepared：Full−连续Sparse | −53.16—−50.45 | 0 |
| prepared：Full−Paged | −55.63—−52.11 | 0 |

保留全部波动：层17 call142的连续prepared最大组为中位数约5.26倍，层0 call153 Full wrapper约3.44倍；
不能说所有wrapper原始配对均更慢，也不删长尾或重跑挑点。上述均为本轮局部调用同组比较，不拼接§18/§20总中位数。

**Verified（资源）：** 两阶段起点guard通过、边界进程列表无其他GPU7计算任务；
32条1Hz GPU状态记录、stderr为空，free至少39548MiB，温度32—33℃；未见显存或热压力。
GPU未锁频，SM采样210—915MHz，内存1215MHz；1Hz不能排除短时干扰或CPU调度。
三种backing、只读见证和共同输入共存且热重复，不据此报告峰值、整模型显存或冷读取性能。

### 22.6 初步可用时间与A的验收结论

**Verified（当前局部观测）：** 在选定4k调用、当前head-as-pseudo-batch和varlen Sparse/kvcache Full组合下，
即使输入和Consumer元数据就绪，Sparse调用也没有观测到正的消费时间节省。
层0/35有效记录远少于Full、层17保留较多，但本轮三层的Sparse调用仍约98—104µs，Full约47—48µs；
不能再预设“只要更新器足够快，当前消费路径自然回本”。

**Proposed（有条件预算解释）：** 将本轮`Full prepared−Sparse prepared`视为该观察条件下的初步消费余量，
为负，故不能提供支付非负更新/提交/交接费用的正预算。
这只是**当前Consumer调用组织与场景**下的局部否决线索，不是严格性能下界，不是C的完整同任务硬件预算，
更不是稀疏Attention算术或全部布局/长上下文无收益的证明。必要初始化、合法选择、搬运与可见性并未因诊断排除而消失。

**Unknown（决定下一步的关键项）：** Full用`flash_attn_with_kvcache`，连续/Paged用`flash_attn_varlen_func`，
差额仍混合入口实现、提交与布局；当前无法将它分解为“少读KV”及“不同Consumer”的独立贡献。
已有Paged `consumer=kvcache`代码与§17小规模功能probe，不等于此次同协议性能对照已完成。

**Proposed（收敛建议，未执行）：** A完成后先补一项Consumer控制：在已有同一kvcache入口下比较Full与合法Sparse（优先已有Paged kvcache），
明确仍需的准备与输入布局；这不要求新Attention算术或第三种存储布局。
先回答当前负余量是否主要受入口选择影响，再决定进入B的有界多head更新对照、补长上下文或缩小延迟主张。
本轮不因负结果自动继续实验，不启动B—D/RTL，也不把容量收益改写为硬件贡献。

**Proposed（A验收）：** A1职责分类、A2两口径Consumer表、实际更新工作量、合法依赖及8head任务草案均已交付；
结论为“当前Consumer组合无正的局部消费余量，需先隔离入口差异”。保留原五路径/去重版本与所有负结果；
完整Phase 2及硬件收益仍未验收。下一项范围经用户审阅后确定。

**Verified（讨论同步）：** 已将A的职责、实际测量、负消费余量与关键Consumer Unknown更新到原Drive讨论文档§12，
回读确认正文/表格及原有讨论保留；本地本节和原始结果仍为正式依据。

### 22.7 A补充：Full与Paged的同kvcache入口对照

**Proposed（2026-11-18用户授权）：** 复用已有`flash_attn_with_kvcache`，对照Full与Paged Sparse，
并同轮保留相同Paged backing的varlen控制，以区分入口差异与KV数量/布局。新增`consumer --compare-kvcache`，
六条件为Full kvcache、Paged varlen、Paged kvcache各wrapper/prepared，继续12组轮换/反向、预热2、每组16次重复，
沿用4步calls1/2/4及正式十点、event/wall与有符号配对差额。以Paged kvcache替换原计时条件中的Index，
三种backing仍照原路径重放/驻留，原六条件模式与既有结果不改；不跨轮直接配对中位数。
先独立raw同集合数值与只读bit检查，再计时，原proof/终态/位置检查不变；
不修改数据更新、KVzap选择/生效边界、输入、依赖或Attention算术，不启动工作包B。
实际正确性、计时与验收在本节结果产生后补充，当前不预判余量正负。

**Verified（本地及启动）：** 相关CPU检查88项通过（计时/接口37项＋Paged/引用51项），CLI、Python编译、shell语法及diff检查通过。
同入口测试覆盖相同GQA形状、逐head实际长度、非连续页表切片、不追加/不再RoPE、wrapper路由与逐组入口差值。
只读见证在首次数值调用前保存，数值检查后与计时后均逐字节检查完整K/V和metadata；不影响计时范围。
原node01/GPU7启动独立窗口`zsy_2:kvzap_a_kvcache_r1`，
远程根`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261118_consumer_kvcache_r1/`，
[脚本](../experiments/co_design_kvzap_consumer_kvcache_20261118_r1/run_remote.sh)先small后257选点，旧输入/结果不覆盖。
同入口仍不等于同kernel：Full无页表、Paged有页表，长度/切表和内部调度差异需保留在解释中。

**Verified（远程终态与正确性）：** [small](../experiments/co_design_kvzap_consumer_kvcache_20261118_r1/received/small/consumer/summary.json)
与[正式结果](../experiments/co_design_kvzap_consumer_kvcache_20261118_r1/received/257/consumer/summary.json)均PASS，
54＋180＝**234项新FA检查**通过，正式三层最大gate比仍为0.5/1.0/0.5；只读见证覆盖首次正确性调用及计时，
39个选点通过，三路径终态逐字典等于原proof，实际Paged工作量和seal未改。
输入路径/大小/mtime、模型profile、请求、选择轨迹、选点/容量和环境均与原A匹配；9份源码与取回快照一致。
[stages](../experiments/co_design_kvzap_consumer_kvcache_20261118_r1/received/stages.tsv)记录先small后正式，
2026-11-18北京时间16:06:40结束，exit0且窗口保留；不只是依据退出码认定通过。

**Verified（同轮时间，µs/调用）：** 仍为十个选点的12组同步wall中位数范围，非257步累计时间。

| 层 | Full kvcache wrapper | Paged varlen wrapper | Paged kvcache wrapper | Full kvcache prepared | Paged varlen prepared | Paged kvcache prepared |
|---|---:|---:|---:|---:|---:|---:|
| 0 | 102.88—105.44 | 246.67—256.80 | 96.32—99.94 | 46.99—48.42 | 99.68—103.62 | 30.05—30.94 |
| 17 | 96.93—105.37 | 251.71—255.63 | 97.57—99.75 | 45.04—48.13 | 101.76—102.85 | 36.28—38.72 |
| 35 | 103.35—104.40 | 253.88—257.05 | 98.09—99.80 | 47.12—47.53 | 101.68—103.72 | 28.55—28.84 |

**Verified（先逐组相减、再取每点中位数）：**

| 层 | Full−Paged kvcache wrapper µs | Full−Paged kvcache prepared µs | Paged varlen−kvcache prepared µs |
|---|---:|---:|---:|
| 0 | 3.27—6.70 | 16.50—17.74 | 69.56—72.88 |
| 17 | −1.41—7.26 | 8.64—9.71 | 63.30—66.60 |
| 35 | 4.00—5.47 | 18.23—18.77 | 72.96—74.89 |

同轮`Full−Paged varlen prepared`仍为负约−52.7至−57.7µs；改为同kvcache后30点prepared配对中位数全部为正，
原始360组中358正、2负；wrapper为26/30点中位数正，原始329/360组正。
层17 call142/153/248/257 wrapper配对中位数为−0.722/−1.414/−0.230/−0.006µs，保留且不解释为稳定获益。
同Paged backing的varlen−kvcache prepared原始359/360组正，入口实现组合确实改变了结论。
这些是同轮、同组观测；不把中位数范围相加、不拼接两轮差额计算归因比例。

**Verified（波动与资源）：** 正式2160个区间无重叠、六条件每位置两次，wall/event差值与汇总复算一致。
保留层0 call142 Paged kvcache prepared最大组270.201µs（约中位数8.95倍）、层35 call141 Paged varlen prepared
721.869µs（约7.09倍），不删除/重跑。32条1Hz状态记录中free至少39510MiB、温度31—32℃、
SM210—975MHz、内存1215MHz，guard和阶段边界无其他GPU7任务，stderr为空；未锁频，不能排除采样间干扰或CPU长尾。
event仍含API提交空隙，不能因wall接近event就当纯kernel。

**Proposed（按新Verified结果修订A结论）：** 先前约−50至−56µs的prepared负余量，
主要受Sparse varlen与Full kvcache的**入口实现及内部调度差异**影响；同入口使它转为约9—19µs正消费余量。
这支持继续研究稀疏更新，但不证明这些时间全部来自少读KV，也不等同纯Python入口费用。
Full与Paged物理布局/有效长度/切表与kernel选择仍不同。

prepared正余量只是当Q和metadata均就绪时的局部毛节省；生成长度/页表、任务提交、选择与更新、可见性及初始化仍需付费。
wrapper已把部分Consumer准备加回，观察到的余量仅约−1.4至7.3µs，且尚未加入本轮排除的tail更新。
因此**A的关键Unknown已缩小：现有Consumer能够显示正消费空间，完整更新能否在相同准备/提交条件下利用它仍未知**。
旧§22.5/§22.6保留为原入口组合的历史结论，由本节补充修正，不覆盖原基线或宣称生命周期回本。

**Proposed（下一步边界）：** 可以据同kvcache Consumer讨论驻留metadata与有界更新任务的合理计费，
但仅有9—19µs毛余量不能直接批准硬件或当作完整执行器预算；本轮不启动B、不优化metadata/tail，
不扩展新输入/算法/布局、不修改依赖或开发RTL。下一项工作由用户审阅后确定。

**Verified（同步）：** 同入口结果与修订结论已同步原Drive文档§13并回读核对，§12原负结果和全部历史讨论/表格保留。

## 23. 工作包B：有界8-head更新GPU对照

### 23.1 实现范围与合同

**Proposed（2026-11-18用户授权）：** 完成一版P256/W128、单请求、单层8head、每次新增1条KV的批量更新路径；
沿用原4k/257步、层0/17/35、native post-hook、原始选择/位置和BF16/GQA4，不接管原生Cache、不扩算法/输入/布局或RTL。
优先现有PyTorch，不安装依赖、改环境或编译新增CUDA内核。四路径为Full、Index、原Paged及batch Paged，同轮计费。

**Verified（源码推导）：** 初始backing是post0/P128；U1只追加，current1为P129。
U(t≥2)处理前驱post的唯一成熟位置`m=old_extent−129=T+t−130`，U2首先处理T−128，U130才消费Decode birth1的位置T。
旧tail成熟项rank为`tail_count−129`；DROP后输出rank j对应旧rank `j+(drop且j≥mature_rank)`，最后追加新KV。
完整cold页保持不动，封页只推进边界；不能用当前Attention之后的选择，也不能跨未来步攒批。

**Proposed（新局部任务API）：** 输入当前call/extent、前驱post版本、成熟位置（U1为无）、最终keep[8]及新K/V/原位置。
任务在每次实际更新边界从当前canonical S/P编译，编译/上传均计费，不在prepare_layer提前生成未来任务。
共同Native Adapter仍验证完整Snapshot；局部API通过结构、连续身份/容量和单次成熟限制保持安全，
不声称接受任意裸S/P而跳过检查。原Paged裸API的重复全历史校验保留，该差异属于软件合同/组织收益，不是硬件贡献。

**Proposed（首版数据执行）：** GPU驻留cold/tail counts、有效长度及位置sidecar，用固定8×385源索引批量Gather，
形成完整scratch后对有效唯一目标写回，避免覆盖在途源和cold。一次PyTorch nonzero的动态形状同步与一次8字节上传如实计费，
不称最优GPU实现或性能下界。初始化复用原Paged packing，新增sidecar、scratch与所有临时空间计入峰值。

### 23.2 公平计费与停止条件

**Proposed：** Full、原Paged、batch Paged共用readonly kvcache，采用已分配容量/完整预留页表与GPU实际长度，
不每步max.item回读；同样的软件准备策略给予对照。完整表宽可改变内部调度，记录为B新协议，不拼接A的中位数。
Index保留现有varlen及自身mask/index/metadata费用，Consumer差异单列。
从私有backing创建前开始，计初始化、源追加、当前任务编译/上传、更新、Consumer及必要同步/逻辑post提交。
四路径8组轮换/反向、各位置两次，固定257容量与4/128/130/257前缀，独立候选峰值/释放检查。

**Proposed：** 新路径产生自己的逐步raw同集合proof，检查K/V、身份/位置、长度、cold不可变、KEEP/DROP和Attention gate；
先CPU与4步，再真实257步，数值gate不放宽。完成一版功能与同轮总账即停止，不要求胜出，不自动继续融合或进入C。
若仍存在显著Python/非融合/同步费用，将其标为当前实现限制，不把全部剩余差额归为GPU固有瓶颈或硬件预算。

### 23.3 已实现与本地验证

**Verified（代码）：** [NativeBatchPagedKV](../../kvpress/research/sparse_kv_paged.py)追加在原文件，
原PagedKV未改；初始packing复用，新增GPU cold/tail计数及位置sidecar、直接rank批量Gather/有效唯一地址写回。
没有GPU item回读，仍有一次8字节上传及动态nonzero同步，固定385行scratch带来额外数据工作，均计费。
[capacity Reader](../../kvpress/research/sparse_kv_attention.py)为Full及两条Paged提供共同准备策略。
[原入口](../../tools/run_kvzap_incremental_reference.py)新增`batch-validate/batch-bench`，旧动作默认行为保留。
新proof明确action、mode、Consumer、四路径与输入配置，不以旧五路径proof直接批准新实现。

**Verified（CPU）：** 当前相关四文件联合**114项通过**；Python编译、CLI、shell语法与diff检查通过。
覆盖258步native数据/位置/cold逐步精确对照、U2封页/U130新生消费、非法任务无部分写入、
实际边界编译及前驱版本、无未来任务预编、共同Reader无item回读、四路径8组平衡、累计计时/显存真实使用新runner。
CPU通过不等于CUDA路径或性能已验证；GPU结果另行记录。

**Verified（远程启动）：** 原node01/GPU7独立窗口`zsy_2:kvzap_batch_b_r1`，
根`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261118_batch_b_r1/`，
[运行脚本](../experiments/co_design_kvzap_batch_b_20261118_r1/run_remote.sh)依次执行small validate/bench与257 validate/bench，
正式层17另取前8步Profiler诊断，不用其设备比例外推整段。GPU环境/空闲重新guard，失败保留输出，不覆盖旧证据。
该段保留启动时状态；完成与验收以§23.4—§23.8为准，不因tmux存在或进程退出就认定通过。

**Verified（启动后首次确认）：** `SMALL_VALIDATE_PASS`与`SMALL_BENCH_PASS`已记录，随后进入`FULL_VALIDATE_BEGIN`；
当时尚未取回完整257步结果，未提前给出正式性能/回本或B验收结论。以下补充实际取回后的证据。

### 23.4 完整终态与正确性复核

**Verified（取回复核）：** 原node01/GPU7的`zsy_2:kvzap_batch_b_r1`已结束、退出窗口保留。
[stages](../experiments/co_design_kvzap_batch_b_20261118_r1/received/stages.tsv)按small validate→bench→257 validate→bench全部通过，
于2026-11-18北京时间17:05:45结束，`pipeline_exit_code=0`。
[small validation](../experiments/co_design_kvzap_batch_b_20261118_r1/received/small/validation/summary.json)、
[small benchmark](../experiments/co_design_kvzap_batch_b_20261118_r1/received/small/benchmark/summary.json)、
[257 validation](../experiments/co_design_kvzap_batch_b_20261118_r1/received/257/validation/summary.json)、
[257 benchmark](../experiments/co_design_kvzap_batch_b_20261118_r1/received/257/benchmark/summary.json)均为PASS。
9份冻结运行源码与本地逐字节一致；新proof与bench的input/大小/mtime、profile、环境、Consumer、路径、层、steps/P256/容量匹配，
没有用旧五路径proof替代新路径验证。输入、KVzap选择、保护窗口和生效边界未改，未安装依赖或编译新CUDA。

**Verified（GPU正确性）：** small为3层×4路径×4步＝**48项**；正式为3层×4路径×257步＝**3084项**，均finite且K/V精确对应。
三条Sparse逐层最大`E_FA/(2E_PT)`为0.8/1.0/0.5，Full为约0.727/0.8/0.667；保留原gate，未放宽标准。
实际验证runner逐步检查位置、完整K/V、旧cold不可变、任务前驱post/成熟位置和Attention，非仅比终态。
重新audit前128条新生记录的3072条born→mature→next-read链通过；KEEP/DROP为55/969、616/408、18/1006。
层0 head2/4/7、层35 head0/1/3仍缺真实新生KEEP，不能称全部分支覆盖。
Full仍是Sparse模型既有轨迹的全记录执行对照，不是独立Full-KV生成或质量实验。

**更正（单位）：** 前轮报告与源码注释的“8bit/H-bit上传”用词不准确。keep[8]是8个`torch.bool`，
每项1字节，因此每步上传**8字节（64bit）**，没有bit packing；257步为2056字节。
代码按`numel×element_size`计账正确，本轮仅更正文档；原始运行源码、JSON scope文字及结果原样保留。

### 23.5 四路径时间、长尾与回本

**Verified（本轮累计同步wall中位数，ms）：** 每层8组四路径轮换/反向，每路径每位置两次，
96个完整候选UTC窗口无重叠；初始化及4/128/130/257前缀event/wall累计单调，raw与汇总一致。
计时包含私有初始化、当前任务编译/上传、源追加/更新、Consumer、同步和逻辑post提交，固定257容量。
event仍含CPU提交空隙，以下不是GPU kernel时间或模型端到端时长。

| 层 | 路径 | 4步 | 128步 | 130步 | 257步 |
|---|---|---:|---:|---:|---:|
| 0 | Full-KV | 1.528 | 11.902 | 12.124 | 22.733 |
| 0 | Index Gather | 3.445 | 58.412 | 59.329 | 115.995 |
| 0 | 原Paged | 11.970 | 315.595 | 320.583 | 637.932 |
| 0 | Batch Paged | 6.768 | 82.165 | 83.430 | 160.306 |
| 17 | Full-KV | 1.497 | 12.021 | 12.245 | 22.897 |
| 17 | Index Gather | 3.719 | 64.228 | 65.248 | 127.809 |
| 17 | 原Paged | 12.605 | 304.829 | 309.386 | 615.950 |
| 17 | Batch Paged | 7.318 | 82.991 | 84.248 | 161.089 |
| 35 | Full-KV | 1.702 | 15.386 | 15.667 | 29.542 |
| 35 | Index Gather | 3.790 | 72.045 | 73.155 | 141.877 |
| 35 | 原Paged | 13.953 | 371.171 | 377.030 | 748.258 |
| 35 | Batch Paged | 8.227 | 106.265 | 107.875 | 207.739 |

**Verified（257步同组比值/节省的中位数，非上表两总中位数相除）：**

| 层 | 原Paged/Batch | Batch耗时下降 | Batch/Index | Batch/Full |
|---|---:|---:|---:|---:|
| 0 | 3.8988× | 74.35% | 1.3847× | 7.0991× |
| 17 | 3.8458× | 74.00% | 1.2606× | 7.0402× |
| 35 | 3.6119× | 72.31% | 1.4620× | 7.0646× |

正式3层×4前缀×8组中，Batch对原Paged **96/96组更快**、对Index **96/96组更慢**。
三条Sparse对Full的**288个配对全部更慢**：在已测前缀范围无相对Full的时间回本；Batch也未相对可用Index回本。
容量4的small首步Batch对原Paged仅6/8、6/8、1/8组更快，初始化和短输出有亏损，不能写成所有长度都改善。

**Verified（持续费用）：** 原Paged初始化中位数为2.339/3.022/2.729ms，Batch为3.191/3.778/3.609ms，初始化更贵。
逐trial扣各自初始化后取平均再汇总，Batch约611.6/612.0/793.7µs每步，原Paged约2472.5/2384.8/2900.9µs；
晚段131—257步Batch仍约606.7/606.4/779.5µs每步，Full约85/85/111µs每步。
Batch初始化占257步仅约1.75%—2.35%，持续更新/提交费用仍在，不能只用更长输出均摊首次packing来保证回本。

**Verified（波动/环境）：** 保留层17原Paged trial7的257步715.346ms长尾、层0Batch trial1的4步9.310ms等全部样本。
wall−event有负值（最小−10.748µs，中位约1.601µs、最大14.178µs），不扣费、不要求wall恒大于event。
177条1Hz状态、stderr为空，free至少39614MiB、温度32—33℃、SM210—975MHz、内存1215MHz，阶段边界无其他GPU7进程。
正式采样层0为SM765/810/840MHz、层17为765/840/855MHz、层35为765MHz；未锁频，不排除短时干扰/主机调度。
层35四路径均较慢，具体跨层时间趋势原因**Unknown**，不能归因于该层保留率或Batch搬运量；主要比较采用同层同组。

### 23.6 显存、容量和数据工作量

**Verified（独立窗口）：** small36＋正式48共**84个窗口**均释放回allocated基点，终态对象账精确闭合。
正式共同基点为`19,935,232B = 16MiB初始KV + 257×12,288B真实Q/newKV`，即19.01171875MiB；
本轮没有§20的额外未知8.125MiB分配。下表为执行257步的**候选私有allocated增量，峰值/终态MiB**，不含共同基点。

| 层 | Full-KV | Index Gather | 原Paged | Batch Paged |
|---|---:|---:|---:|---:|
| 0 | 17.296 / 17.012 | 18.464 / 17.046 | 3.170 / 2.759 | 6.348 / 2.808 |
| 17 | 17.296 / 17.012 | 27.166 / 17.046 | 11.296 / 10.759 | 14.646 / 10.933 |
| 35 | 17.296 / 17.012 | 17.938 / 17.046 | 2.417 / 2.134 | 5.643 / 2.173 |

全部84个终态均对应K/V池、逐Tensor512B对齐metadata及最后8KiB输出，没有额外历史backing或输出泄漏。
终态物理Cache为最后current-Attention布局，post已逻辑提交；没有虚构第N+1次整理改善终态指标。
reserved释放后仍有24—64MiB等缓存段，不是live数据泄漏。
Batch相对原Paged峰值增加3.178/3.351/3.226MiB，终态增加50/178/40KiB，反映固定scratch、选源临时Tensor和GPU位置sidecar。
Batch私有峰值仍比Full低63.30%/15.32%/67.38%；这一容量收益来自稀疏存储，不是额外专用硬件贡献。
共同原始source仍驻留、未来Q/newKV预载、模型权重和原生Cache未纳入，不能据此宣称整模型显存节省。

**Verified（减少上传，增加固定数据工作）：** 含初始化的metadata上传为原Paged 2858.55/1582.23/2544.84KiB，
Batch 41.54/299.57/26.24KiB；新位置sidecar初始化上传已付费。
只计257步更新，原Paged上传2,906,928/1,467,728/2,593,568B，Batch三层均为2056B（每步8字节）。
旧逐head索引与长度上传被局部KEEP上传和GPU驻留状态取代；任务提取与上传仍在计时内。

| 层 | 两Paged有效tail写出 MiB（相同） | 原Paged K/V显式目标总写入 MiB | Batch K/V显式目标总写入 MiB | Batch位置目标写入 MiB |
|---|---:|---:|---:|---:|
| 0 | 192.367 | 562.877 | 1158.962 | 18.090 |
| 17 | 242.023 | 582.402 | 1266.329 | 19.641 |
| 35 | 162.631 | 483.805 | 1099.016 | 17.160 |

Batch固定385行Gather/Compact与有效选源仍产生多个Tensor，K/V显式目标写入反而更多。
source请求读另列386.504MiB K/V与6.039MiB位置，含padding/重复地址；不与writes相加冒充实测HBM事务或能量。
本轮改善不来自KV字节减少，而是用更多固定数据工作/scratch换取较少CPU历史管理、逐head组织和metadata上传。

### 23.7 改善机制、剩余限制与公平性

**Verified（源码与实际功能）：** 原Paged逐步接受完整S/P、重复检查历史并维护CPU位置，逐head组织indices/Gather/Concat/Copy及上传长度。
Batch在当前合法边界提取8项成熟KEEP，GPU维护cold/tail/位置/长度并批量执行；不预编未来任务，不重新计算score或改变mask。
同轮原/新Paged的pool、实际有效长度、cold/tail与容量一致，Reader均为完整预留页表的capacity-bound kvcache。
Full获得相同免除max回读的准备策略；这不是只给新路径免费的Consumer优化。
加速混合**局部任务合同/安全职责重组与GPU批量执行**，未分别测出每项贡献，不能把72%—74%的整体下降全称为GPU搬运加速。

**Verified（前8步独立Profiler）：** 层17正式计时/显存之后另跑初始化＋首8步，
[trace](../experiments/co_design_kvzap_batch_b_20261118_r1/received/257/benchmark/layer_17_batch_trace.json)含403个真实设备叶活动：
356个kernel/2326.947µs＋47次memcpy/143.745µs，无memset，排除1个GPU annotation。
16次Attention kernel合270.112µs，仍有大量index/where/算术等小kernel和38次stream synchronize。
8次DtoH各4字节对应动态nonzero输出大小；8次decode KEEP上传各8字节，初始化metadata/位置另付。
这证明同步和细碎操作仍存在，不将其全部归为8次KEEP上传或单一瓶颈。
没有同轮原Paged设备trace，不能借旧A/§19 trace声称本轮kernel总数或设备时间减少了某个比例。
Profiler不混入普通计时，不外推257步设备占比、GPU利用率或HBM带宽瓶颈。

**Proposed（验收的比较边界）：** 本轮在声明的真实4k单请求/三层/257步、BF16/GQA4、固定容量、单stream、冷allocator、
统一起止点及独立峰值条件下，**四条完整软件路径可公平比较**，负结果有效。
共同Adapter/输入staging与独立oracle统一排除；初始化、当前任务编译、上传、更新、Consumer和同步计入。
旧Paged接受裸S/P并重复复验，新Batch只接受受限合法native任务；该差异是显式研究对象，不是偷偷删除语义检查。
Index使用varlen、三条cache路径使用kvcache，因此它是整体路径对照，不是相同Consumer的纯Packing微基准。
完整reserved table可改变内部调度，不能与A的9—19µs毛节省或旧五路径中位数直接配对。
这不是最优GPU/fused实现、独立Full模型质量、生产Serving或专用硬件收益；仍有Host任务、nonzero同步及非融合scratch限制。

### 23.8 B阶段结论与停止点

**Proposed（依据上述Verified结果）：** 工作包B的一版有界PyTorch候选、逐步正确性、同轮总时间和私有峰值已完成验收。
它把原Paged约616—748ms降至160—208ms，但仍慢于Index的116—142ms和Full的23—30ms；已测范围没有时间回本。
GPU批量化/软件组织有明确价值，部分私有容量收益也保留；代价是更多scratch/写入和比原Paged更高峰值。
剩余时间仍包含当前PyTorch小算子/动态同步和必要更新，不认定为GPU固有下界或专用引擎可全额回收预算。

**Verified（本次工作范围）：** 本次仅取回已有制品、逐字节核对源码、离线复算JSON/trace与更新本地报告/入口，
没有重跑CPU或GPU测试、修改执行代码/依赖、继续优化或进入工作包C/RTL。原始结果与旧基线保留。

## 24. 工作包C：同任务专用执行器的条件预算

### 24.1 目标、替换范围和证据等级

**Proposed（2026-11-18用户授权）：** 基于冻结B，评估相同任务、软件策略、P256布局、位置sidecar和capacity-bound kvcache下的
专用局部执行器。主指标仍是包含初始化/准备/交接的延迟；同时给资源与能量的成本边界，不运行新模型/GPU/RTL实验，不继续优化GPU。
当前仅评估native单记录成熟的8-head任务，不宣称已经通用于全部predictor前端。

| 工作 | C中的责任/计价 | 状态 |
|---|---|---|
| canonical选择、当前任务编译、call/extent/前驱版本、预留空间 | 继续由共同软件/Runtime承担；不能从engine路径免费删除 | Verified：B已有；C保留为Proposed合同 |
| update_native的shape/身份/容量头检查、KEEP输送 | 仍由软件binding或局部执行器保证，明确归入保留软件或交接费用 | Proposed；时间Unknown |
| rank、旧tail读、新KV追加、保序写出、位置与cold/tail/长度提交 | 专用引擎替换的有限执行工作；cold完整页不动 | Proposed；B有同任务GPU功能证据，未实现引擎 |
| Consumer及Attention | 原B kvcache与准备策略继续付费，不重设计Attention | Verified：B可运行；C普通窗口费用分项Unknown |
| Reader依赖、完成、GPU可见性和发布 | 旧Reader安全后才能更新；数据/位置/长度可见后才能读取 | Proposed平台合同，具体提交/fence服务Unknown |
| 请求、页池、全局生命周期/回收 | 保留在软件；不恢复旧M2/R5/R6或全局Journal | Proposed |

**Proposed（主要部署假设）：** 与原Attention共享HBM地址域的集成式辅助引擎。
GPU Tensor可达性、地址翻译/保护、memory client、GPU侧提交/完成、缓存/fence和仲裁尚无平台实现证据，
不能声称可直接把此引擎接入现有A100。B提供软件比较点，C只是对应集成条件的模型。
若改成外接设备或每step经过CPU/PCIe往返，所有复制/互连/等待另行计费，不使用本节示例的低交接参数作为事实。

### 24.2 相同任务的工作量与数据服务预算

**Verified（B重建）：** 由逐head真实长度重建初始cold及每步tail，和冻结有效写出/cold终态逐项一致。
U1只追加；后续每head最多DROP一条。以下DROP含Prefill保护记录和Decode新生记录，不与仅128条新生链的DROP数混用。

| 层 | 257步tail输出记录 | 保留旧记录 | 成熟DROP总数 | 每任务8head输出 min/median/max |
|---|---:|---:|---:|---|
| 0 | 393967 | 391911 | 1946 | 1484 / 1531 / 1586 |
| 17 | 495663 | 493607 | 814 | 1673 / 1915 / 2254 |
| 35 | 333069 | 331013 | 2014 | 1279 / 1295 / 1313 |

层17六次seal仍为29/51/107/141/173/240；其余层无新增seal。每步新KV为8×512B＝4KiB，257步合1.00390625MiB。

**Verified（任务形态）/Proposed（架构含义）：** 本B profile每head只处理一个成熟决定并追加一个新记录，
局部源rank可由该成熟记录和KEEP推导；不是每步对任意大mask做通用稀疏Gather。
这些任务不能证明通用prefix-sum或复杂mask引擎是必要能力。首次Prefill的任意选择仍留在I_B中，
若后续将其一并加速，需要另建bulk任务及初始化账本，不用Decode小任务证据替代。

**Proposed（执行实现，保持相同任务/布局）：** 对每个有效tail做保序流式重写，读取保留旧K/V和新K/V，
写同一有效前缀及位置，不把PyTorch gather/where/select的中间Tensor落HBM。该融合组织GPU同样可以采用，
不能把去掉中间量全部称为硬件独有贡献。本轮不再额外采用KEEP跳写未变前缀等策略优化。

| 层 | 旧KV读 MiB | 新KV读 MiB | KV写 MiB | 旧位置读 MiB | 位置写 MiB | 逻辑R/W合计 MiB |
|---|---:|---:|---:|---:|---:|---:|
| 0 | 191.363 | 1.004 | 192.367 | 2.990 | 3.006 | 390.729 |
| 17 | 241.019 | 1.004 | 242.023 | 3.766 | 3.782 | 491.593 |
| 35 | 161.627 | 1.004 | 162.631 | 2.525 | 2.541 | 330.329 |

工作量数字为**Verified算术＋Proposed执行法**，不是实测HBM事务。
平均每任务约1557/1959/1316KiB；实际事务放大、cache命中、共享带宽和排队未知。
另按保留B的64位base/capacity/cold/tail与32位有效长度，模型每任务计descriptor128B、completion32B、
8head状态读取256B/写入160B，共576B控制服务；descriptor/completion大小是预算建议，未冻结ABI。
生产/消费descriptor、doorbell和可见性开销仍由后述h支付，不能因576B较小而把交接延迟设零。

**Proposed（参数服务时间，µs/8-head任务）：** Beff是逻辑R/W总量除以整个局部执行器服务时间的有效处理率，
已经包括其局部处理停顿、共享服务和事务效率；不是HBM峰值，不再重复乘同一效率损失。

| Beff参数 GB/s | 层0 | 层17 | 层35 |
|---|---:|---:|---:|
| 25 | 63.791 | 80.252 | 53.934 |
| 50 | 31.896 | 40.126 | 26.967 |
| 100 | 15.948 | 20.063 | 13.483 |
| 200 | 7.974 | 10.032 | 6.742 |

这些是给定参数后的服务时间，不是引擎实测或平台能力承诺。

### 24.3 时间总账和可识别的必要上限

**Proposed（首轮串行模型）：** 保留每个B trial的初始化I_B，不加速首次packing；新增引擎初始化I_extra另付。
同一任务保持依赖，无跨Decode攒批，也不预设搬运与Attention免费重叠：

```text
T候选 = I_B + I_extra + Σt(r_t + h_t + E_t)
r_t = 保留的CPU/Runtime任务编译与安全准备 + 原Consumer/Attention + 未归入h的必要同步
h_t = KEEP/descriptor输送 + 提交/启动 + completion消费 + GPU可见性/交接的额外延迟
E_t = 当前有效tail与局部状态逻辑R/W / Beff
```

各项按互斥责任定义。h须扣除已在E的576B控制服务中计入的descriptor读取/completion写出等服务；
若未来测得的是完整提交/完成往返，应拆分或改写总式，不能再无条件叠加这些字节服务。
r不含已交给引擎的局部metadata更新；若Beff已包含执行器局部停顿，不再把同一停顿计入h。
保留软件与Attention费用r、真实h尚未在B普通257步窗口中独立识别，不能把它们设零后将剩余量叫执行器预算。
B的611—794µs每步、160—208ms总时长均包含多种费用；A的9—19µs来自不同Reader边界，8步Profiler也不能外推作分项。

**Verified（同B trial复算）：** 不扣未知r/h时，`(T比较对象−I_B)/257`只是**全部后续软件＋引擎＋交接**共同拥有的上限：

| 层 | 胜Full的上限中位数 µs/步 | 原始8组最小上限 | 胜Index的上限中位数 | 胜当前Batch的上限中位数 |
|---|---:|---:|---:|---:|
| 0 | 75.879 | 64.787 | 438.925 | 611.632 |
| 17 | 74.250 | 73.732 | 482.799 | 612.003 |
| 35 | 100.682 | 99.660 | 537.340 | 793.725 |

净执行器预算应继续扣掉`I_extra/257 + mean(r+h)`。例如先只假定r+h=60µs，
中位数可留给E约15.9/14.3/40.7µs；若r+h=80µs，层0/17即使E瞬时也不能胜Full。
这只是给定初始化/串行/Consumer和场景下的条件否决，不是否定全部部署。

**Verified（短输出否决条件）：** 固定本轮初始化时，4步前缀的`(Full−I_B)/4`中位数为−434.261/−576.889/−524.057µs，
三层各8/8组为负。即使后续工作免费也不能胜Full；若将首次packing也改给引擎，则需重新计I_new，不能沿用该否决或令初始化免费。

### 24.4 可复算的敏感性区域

**Proposed（坐标而非预测）：** 用r=30/50/70/90µs、h=1/5/10µs、Beff=10/25/50/100/200GB/s，
以及I_extra=20µs分析。它们全部是未知成本的敏感性坐标，没有目标平台测量支持；
较低r不等于已经达到，仍必须保留相同Consumer/Attention及软件安全职责。
模型与每个冻结trial同范围比较，不能视为新硬件/GPU测量。

| 参数点(r,h,Beff) | 候选257步模型ms：层0/17/35 | 胜冻结Full目标组数：层0/17/35 |
|---|---|---|
| (50µs,5µs,50GB/s) | 25.543 / 28.246 / 24.695 | 0/8，0/8，8/8 |
| (50µs,5µs,100GB/s) | 21.445 / 23.090 / 21.230 | 7/8，1/8，8/8 |
| (50µs,5µs,200GB/s) | 19.396 / 20.512 / 19.497 | 8/8，8/8，8/8 |
| (70µs,10µs,25GB/s) | 40.166 / 44.983 / 38.050 | 0/8，0/8，0/8 |

这些点均能在模型中胜当前Batch/Index，不足以肯定硬件价值：当前PyTorch非融合/动态同步仍可能由GPU软件改进。
只胜原Paged不作为C继续门槛；必须同时报告同任务Batch、可用Index及Full目标。

**Proposed（需求线）：** 固定r=50µs、h=5µs、I_extra=20µs时，胜Full所需Beff逐trial阈值的中位数约
76.674/104.651/29.569GB/s；要覆盖冻结8组全部目标，则分别至少约164.262/107.552/30.244GB/s，
等号仅为持平，要严格胜过必须大于该门槛并保留余量。这是对应未知r/h假设的需求，不是已有硬件带宽。
层0包含较低时间上限的样本，不能只用三层中位数筛选出看似稳定的正结果。

每步h或r增加1µs，257步总账增加0.257ms；在(50,5,100)点层17距Full仅约0.229ms的配对中位差，
对接口/软件费用很敏感。不能把该临界点称为稳健可行。

**Verified（离线工具与核对）：** 新增[纯标准库分析入口](../../tools/analyze_kvzap_batch_engine_budget.py)，
正式[模型结果r2](../experiments/co_design_kvzap_engine_budget_20261118_r2/summary.json)保存工作量、全部参数点、逐trial预算与缓冲坐标。
逐步tail与B有效写出/最终cold一致；独立复算`总payload R/W=1040×tail记录−64×任务数`、GB/s换算、
每µs开销的257倍增量和4步负上限通过。r1草稿按紧凑计数字段估计，r2按B真实64位状态修正控制量；草稿保留，不作为结论。

```bash
.venv/bin/python -m tools.analyze_kvzap_batch_engine_budget \
  --validation analysis/experiments/co_design_kvzap_batch_b_20261118_r1/received/257/validation/summary.json \
  --benchmark analysis/experiments/co_design_kvzap_batch_b_20261118_r1/received/257/benchmark/summary.json \
  --output <新的输出目录>
```

### 24.5 局部资源、接口与能量成本

**Proposed（流式安全）：** 旧Reader满足依赖后，按rank递增先读取一块完整K/V/位置，再写该块的相同或更低目标rank，
之后处理后续块。有效目标不高于源且源序递增，允许有限buffer的原地左移；不要求一次保存385条或整个8head。
只有数据、位置和GPU有效长度均完成且可见，才能发布给原Consumer。Completion不自动等于GPU可见。

**Proposed（数据buffer坐标）：** 同时g个heads、每head b个buffer、每块q条记录，
`S_data ≈ g×b×q×(512+8)B`。单buffer q32为16.25KiB、q64为32.5KiB；
双buffer q32时，g1约32.5KiB，g8约260KiB，另付新KV4KiB、任务/完成队列、head状态、inflight、对齐/ECC/端口与跨域缓冲。
每head385条的192.5KiB K/V或含位置195.5KiB只是任务规模，不是SRAM下界；也不能把上述数据buffer当完整面积。

**Proposed（吞吐必须由资源支持）：** 内部每周期总服务宽度W bytes、频率f GHz、有效率η时，
对应吞吐不超过`W×f×η GB/s`；若同一端口承担读写，不能把两方向各计一次免费吞吐。
举例64B/cycle、1GHz的总原始速率仅64GB/s，不能支撑200GB/s参数点。
带宽延迟积要求在途读数据至少`B_read×L_memory`；若逻辑总200GB/s中约一半为读且延迟500ns，
约需50KB读在途量，假定256B burst则约196个在途读请求。这是需求例，不是已选HBM协议或实测延迟。
小buffer、窄端口或不足的credit若无法支持所需Beff，应降低模型速率/否决该参数点。
buffer表只是容量坐标，不能将任意g/q选择与200GB/s自由配对并宣称形成可实现架构。

| 成本 | 本轮可以明确的预算 | 仍为Unknown，不能计零 |
|---|---|---|
| 数据通路 | 同任务rank、K/V/位置读写、每步8head计数和长度输出 | 频率、lane/端口、流水停顿及实际Beff |
| 存储/控制 | 分块buffer坐标、有限队列、局部状态及读写依赖 | SRAM宏/多端口、仲裁、翻译、ECC/CDC、clock/reset接口 |
| 面积 | 应包含datapath＋所有buffer/ports＋queue/control＋平台接口 | 未选工艺/库/频率，不能给可信mm²；旧Route-A控制面积不移植 |
| 能量 | 可用`实际HBM读/写×系数＋buffer访问＋控制＋静态功耗×时间＋剩余CPU/GPU`建立总账 | 实际事务、pJ/B、buffer能量、leakage、GPU baseline能量均未测，不能给节能比例 |
| GPU显存 | 原B pool/位置/长度保留，专用流式实现有望免去Torch scratch | 该免除GPU融合也可获得，未测净GPU峰值；引擎buffer/metadata及接口存储另付 |

本轮没有硬件面积、能量、SM释放或真实系统容量改善测量。延迟失败后不能自动改称容量/能量成功。

### 24.6 继续、条件继续与否决门槛

| 判定 | 必须满足的条件 |
|---|---|
| 继续有限架构设计 | 相同任务/软件/Consumer下，非零r/h与实际可支持Beff的保守区间仍有清楚余量；同任务GPU、Index、Full各自目标明确；buffer/接口/共享服务成本已列入 |
| 条件继续 | 仅部分参数可行，或结论由r/h、部署可见性、实际服务率之一决定；下一步只补最敏感的一项，不重启全面GPU优化 |
| 缩小/否决当前延迟主张 | 给定初始化/平台/Consumer下，连乐观但完整计费的预算也无余量；或只有令r/h为零、提供免费带宽/可见性、延期DROP才获益 |
| 不接受归因 | 只胜最慢原Paged；将共同批处理、流式融合、算法裁剪或页式容量都归为硬件独占收益 |
| 改变目标 | 若改为容量、SM或能量，另定可检验主张与证据，不作为当前延迟候选的自动成功 |

**Proposed（C阶段结论）：** 已形成同任务替换合同、可复算的必要上限/敏感性、资源需求和否决条件，C的条件预算有界完成。
存在能胜Full的参数区域，也存在即使瞬时执行器也失败的短输出/高保留费用条件；尚不能肯定专用引擎值得实现。
**当前为条件继续，未通过直接进入RTL或冻结Phase 3微架构的门槛。** 最大证据缺口是相同观察范围内的r、实际提交/完成/可见性h，
以及能兑现所需Beff的共享内存平台。融合GPU可达到何种同任务费用仍未知，当前B不是专用硬件必要性的证明。
本轮不新增这些测量或优化；后续最小补证/架构工作由用户审阅C后确定。

**Verified（本次范围）：** 只读冻结B、离线重建/模型计算及更新现有报告和入口；没有加载模型、运行GPU/RTL/综合、
修改B执行代码、安装依赖或开展新的GPU优化。旧B/A与Phase I结果保留，模型结果不升级为硬件实测。

## 25. B完整轨迹分项诊断：当前费用与实现冗余

### 25.1 范围、入口与计量合同

**Verified（2026-11-18新诊断）：** 复用B同一真实4k/257输入、KVzap官方MLP/−4/W128、层0/17/35、P256、BF16/GQA4及capacity-bound kvcache。
只测Full与Batch Paged，用来解释当前候选与Full的差距；Index及其他旧结果保留，未重新测量，不拼成新的多路径排名。
新增[独立诊断入口](../../tools/profile_kvzap_batch_b.py)，复用B的prepare/validator/task compiler/runner与原StageRecorder。
[局部更新](../../kvpress/research/sparse_kv_paged.py)和[capacity Consumer](../../kvpress/research/sparse_kv_attention.py)仅增加可选分项hook，
Tensor操作、顺序和选择未优化。普通对照独立加载B冻结code中的原Paged和Attention，原B driver及选择代码未改。

**Verified（实际方法）：** 每层8组Full/Batch×普通/插桩四variant轮换及反向，每个variant在每个位置各两次。
初始化和0/4/128/130/257累计checkpoint与B一致；4步验证使用0/4和容量4，不能充当新生KV成熟覆盖。
Host recorder不加入逐stage CUDA events或fence；保留纯CPU、GPU API调用span、checkpoint等待及loop/记录残差。
设备计算/复制/Runtime API由计时之后的独立**完整257步trace**提供，trace也保留同一checkpoint集合。
GPU活动通过External id→CPU op/Runtime→所属stage关联，不能按异步GPU时间落入CPU范围判断。

| 口径 | 包含什么 | 不得如何使用 |
|---|---|---|
| 普通同步wall | 冻结实现的初始化、当前任务、更新、Attention、提交和checkpoint | 不替换原B结果或称整模型时间 |
| 插桩Host span | 每段函数在Host上的耗时；GPU调用可包含提交、调度和等待 | 不全称CPU计算、GPU执行或可省时间 |
| 真实设备leaf活动 | 指定trace的kernel/copy时长、次数及归属 | 不加到Host span，不外推普通wall占比 |
| Runtime API | CUDA launch/copy/synchronize等调用的Host耗时 | 已包含于对应Host scope，不再额外相加 |
| checkpoint/residual | 明确等待；未落入stage的loop、记录等费用 | 末尾wait小不等于没有内部同步，residual不全是算法成本 |

按每个trial满足`所有Host scopes＋checkpoint等待＋residual＝whole wall`；各组中位数不能直接相加。
共同模型/predictor、canonical Adapter/full Snapshot验证及初始输入H2D仍按B一致排除；CPU task不是完整前端CPU成本。
已就绪输入重放允许Host/设备和相邻提交重叠，不能将本节不同口径相加构造真实在线模型或未来引擎延迟。

### 25.2 制品、正确性和环境

**Verified：** [small](../experiments/co_design_kvzap_batch_diagnosis_20261118_r1/received/small/profile/summary.json)和
[257结果](../experiments/co_design_kvzap_batch_diagnosis_20261118_r1/received/257/profile/summary.json)均PASS；
[stages](../experiments/co_design_kvzap_batch_diagnosis_20261118_r1/received/stages.tsv)于北京时间21:15:18开始、21:16:49退出0，全部指定阶段完成。
远程node01/GPU7窗口`zsy_2:kvzap_batch_diag_r1`保留，根为`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261118_batch_diagnosis_r1/`。
输入/大小/mtime/profile/环境/Consumer/P256/steps/容量等配置与相应B proof一致，取回10份Python源码逐字节等于本轮代码。

- **CPU检查：147项通过。** 覆盖258步hook/普通生命周期、KEEP/DROP/封页、非法任务无部分写入、Consumer参数及输出、无stage event/fence、Host分账与异步External-id归因。
- **新GPU raw检查：small24＋正式1542项。** 同时分别24＋1542项逐步Frozen B精确等价检查通过；K/V、位置、长度、计账及Attention输出一致。
  正式Batch最大gate比0.8/1.0/0.5，沿用原门槛，层17仍触及允许上界。
- **正式生命周期：3072条链PASS。** KEEP/DROP仍为55/969、616/408、18/1006；U130对应首条Decode新生记录的生效读取。
  层17六次seal仍为29/h4、51/h1、107/h0、141/h3、173/h6、240/h5。旧六个head缺真实新生KEEP的限制保留；small链为INCOMPLETE，不计成熟覆盖。
- 普通、插桩和Profiler终态accounting均精确等于各自B proof；每个Host trial的分账闭合，未发生提前N+1整理。

**Verified（环境）/Unknown（短时波动）：** 复用A100-PCIE-40GB、Torch2.7.0+cu128、FA2.8.3.post2，没有安装依赖或新增CUDA编译。
91条1Hz GPU记录显示free至少39584MiB、used17—743MiB、32—33℃、SM210—915MHz、显存1215MHz，阶段边界无其他GPU7 compute进程。
未锁频，短trial对应采样稀少，层17四variant均无落入窗口的状态点；不能声称恒频或将跨层时间差归因保留率。

### 25.3 普通时间与插桩扰动

**Verified（同步wall中位数，ms/单层257步）：**

| 层 | Full普通 | Batch普通 | Full插桩 | Batch插桩 | 普通Batch/Full同组比值中位数 |
|---|---:|---:|---:|---:|---:|
| 0 | 24.104 | 165.111 | 27.855 | 179.429 | 6.8809× |
| 17 | 30.889 | 210.644 | 34.818 | 225.731 | 6.8214× |
| 35 | 30.694 | 210.555 | 34.388 | 227.504 | 6.8861× |

当前Batch仍明显慢于Full，未回本。新普通对照保留当前运行波动，不能与§23不同轮数值直接计算优化收益。
逐组先做“插桩−普通”再取中位数，Full增加3.726/4.020/3.638ms（约15.33%/13.01%/11.83%），
Batch增加13.854/15.105/15.599ms（8.39%/7.17%/7.42%）。48个同路径配对均为正。
插桩有可见扰动，不能以插桩时间替代普通基线，也不把差额全部称为纯timer成本或在各stage上平均扣除。

### 25.4 CPU与GPU调用的Host分项

下表均为 **Verified（插桩Host span，ms/257步，不含初始化）**：每trial先合并指定stage，再取8组中位数。
GPU调用span包含提交/可能等待，不能称为纯GPU执行。

| 分组 | 层0 | 层17 | 层35 |
|---|---:|---:|---:|
| CPU task编译＋合法性检查＋update提交 | 7.639 | 7.612 | 7.767 |
| 索引/有效行/目标计划＋GPU计数/长度提交 | 76.005 | 98.473 | 99.123 |
| KV Gather＋where组装＋筛选/写回 | 45.041 | 60.302 | 60.932 |
| KEEP上传调用 | 6.043 | 6.996 | 7.006 |
| 动态nonzero调用 | 12.460 | 16.343 | 16.491 |
| Consumer准备：shape＋Q layout＋output view | 5.338 | 5.692 | 5.772 |
| Attention API调用 | 9.900 | 12.895 | 13.010 |

CPU post提交另约0.14ms。KV计划/状态与整理合并的逐trial中位数为121.035/158.792/160.056ms，
占插桩whole的67.55%/70.33%/70.41%；这是**调用组主导Host路径**，不是70%纯CPU计算或可消除比例。
CPU task三项仅约29.72/29.62/30.22µs/步；全部`cpu_*`标签为9.757/9.762/9.970ms，约38µs/步。
这些标签及本次Q layout在trace中没有设备活动或CUDA Runtime调用；Q连续化本例是CPU view/no-op。
但CPU标签未包含全部准备/依赖和Attention，不能直接拿38µs当未来引擎路径的r。

Batch显式checkpoint等待合计仅约0.041ms，loop/记录残差约13.4—13.7ms；
大量等待已经发生在KEEP/nonzero内部，不能由末尾wait小推定同步免费。
KEEP调用可能等待前一步Attention，nonzero可能等待本步先前索引/Gather/组装；其整个Host span不等于8B/4B传输时间。

### 25.5 完整Decode的设备计算、提交与同步

**Verified（六份独立完整trace，排除初始化）：** call1—257齐全，External-id冲突为0，所有真实GPU leaf活动均已归因。
仅Profiler结束时约6µs的`cudaDeviceSynchronize`为unassigned Runtime，非未归因GPU工作。

| 257步设备活动 | Full：层0/17/35 | Batch：层0/17/35 |
|---|---|---|
| kernel数 | 各1285＝5/步 | 各10794＝42/步 |
| GPU copy数 | 0 | 各514＝2/步 |
| kernel时长合计 ms | 14.909 / 14.900 / 14.894 | 65.256 / 67.900 / 64.024 |
| 其中Attention kernel ms | 11.011 / 11.009 / 11.005 | 6.937 / 8.643 / 6.259 |
| copy设备时长 ms | 0 | 1.121 / 1.114 / 1.129 |

Batch每步42个kernel具体为：index plan12、Gather3、form4、valid plan2、nonzero3、destination plan3、
select/writeback6、state commit7、Attention2。Full为append3＋Attention2。
Batch索引/有效行/目标相关kernel合约25.5ms，Gather/form/writeback为26.4—27.7ms，状态更新约5.9ms。
**在这些trace中Attention确实更省，但新增局部更新设备工作更多。** 这不证明HBM带宽受限，也不将Profiler时长占比外推普通wall。

**Verified（同trace Runtime API，非额外费用）：** Decode Batch launch/copy API11308次，Host API累计约70.2ms；
Full1285次，约9ms。Batch同步API518次＝KEEP上传257＋nonzero257＋checkpoint4，Full仅checkpoint4。
KEEP为257×8B＝2056B HtoD，设备copy约0.463ms、关联同步约2.50—2.53ms；
nonzero为257×4B＝1028B DtoH，copy约0.650—0.666ms、关联同步约2.75—2.83ms。
Runtime API、scope和设备时长相互重叠，不相加；这些小控制复制也不是KV的HBM总读写。
可以确认当前非融合执行包含大量小操作、提交和依赖边界，不能把CPU提交定为唯一瓶颈。

**Unknown（初始化设备捕获完整性）：** Full初始化三层均记录3次launch，但捕获kernel为3/1/0；
Batch初始化51次launch/copy对应leaf51/49/47，存在漏捕迹象，原因未确证。
因此初始化device活动只保留实际捕获，不用于比较初始化设备成本；正常初始化wall仍有效。
Decode每call活动数量闭合，本节设备归因与结论限定在该完整Decode部分。

### 25.6 必要工作、布局义务与实现冗余

下表将 **Verified源码/行为** 与 **Proposed可改变的实现方式** 分开。必要语义不等于当前每个物理操作都必要。

| 层次 | 当前证据和必须保持的内容 | 不由此要求的实现 |
|---|---|---|
| 算法/执行语义 | 最终KEEP/DROP、生效边界、稳定身份/原位置及K/V对应；成熟KEEP不撤销 | 不要求CPU逐token往返或每步重写全部tail |
| 数据安全 | 容量、前驱与连续任务合法，旧Reader→更新→新Attention有序，cold不被覆盖 | 检查可由合法producer/binding/执行器分担；不必重建旧全局M2/R5/R6 |
| 选定P256无洞布局 | 有效前缀、每head长度与条件seal必须正确；完整cold页不动 | KEEP时已有旧KV可原位；DROP后的局部移动不要求改写未受影响前缀 |
| 当前PyTorch实现 | 每步固定8×385 Gather含padding/重复地址，where和valid-row筛选产生多轮中间Tensor；42个kernel和2次小copy已观察 | 固定scratch、多轮Tensor、动态nonzero回Host、分散scalar算子不是算法必需；GPU与引擎都可研究减少 |
| 位置sidecar | B采用GPU int64物理位置数组，并按原选择正确维护 | 不代表所有后端都必须同样存储；替代表示仍须证明身份/位置正确并计价 |

**Verified（索引关系）/Proposed（候选工作量，未实现）：** `mature_rank=old_tail_count−129`，
因此在当前无洞顺序布局中，DROP后只有其后的128条旧记录需要左移；KEEP时可以不移动已有KV，另追加新KV，seal只推进边界。
按B任务离线复算，若采用“仅DROP移128＋追加”的数据法，257步K/V目标写出示例为：

| 层 | 成熟KEEP / DROP（每层2048个决定） | B有效tail写出 MiB | 候选DROP-shift＋append写出 MiB |
|---|---|---:|---:|
| 0 | 102 / 1946 | 192.367 | 122.629 |
| 17 | 1234 / 814 | 242.023 | 51.879 |
| 35 | 34 / 2014 | 162.631 | 126.879 |

候选按`(128×DROP数＋8×257)×512B`，不含初始化、位置/metadata/中间量；不是物理流量下界、实测优化或硬件专属收益。
高KEEP的层17尤其说明整tail重写是可研究的执行选择，不宜先把当前流量当算法必然需求。
本轮没有实现此候选、融合kernel、改变tail布局或调节packing/选择策略。

### 25.7 本轮结论与停止点

**Proposed（基于本节Verified证据）：** 第1项已补齐**当前B实现**的完整轨迹分项；第3项已有源码、实际活动与工作量证据。
主要问题位于局部更新的执行组织：索引/状态被分散成许多小kernel，KV经过多轮整理/写回，同时存在提交与同步费用。
CPU task本身约30µs/步，不支持“CPU计算集合是全部慢因”的解释；Attention设备活动已下降，不能解释整体约6.8倍亏损。
但Batch的40个更新kernel、全tail重写和中间Tensor不是算法下界，当前B也不是融合GPU的性能下界。

**Unknown（仍需区分）：** 未来引擎部署、地址可达/可见性和提交h；采用共同合理策略后保留软件/Consumer的r；
真实HBM事务/SM占用/能量；相同改进同时用于GPU后专用引擎还有多少额外优势。
本次Host标签、Runtime API与设备活动不能直接相加成r或硬件可省预算，§24参数仍是条件坐标。
GPU内正确性不证明共享HBM引擎可直接接入A100，初始化设备漏捕和时钟波动也未消除。

**Verified（本次范围）：** 仅增加诊断hook/入口、必要CPU检查，复用B输入完成small→257分项及更新本地记录；
未重新运行模型、改变KVzap选择/原生post-hook边界/依赖环境、优化GPU或开发RTL。原A/B/C及历史数据保留，停止于定位与分析。

### 25.8 FastKVzip追加内核的复用边界与当前研究判断

**Verified（2026-11-23源码复核；不是新增实验）：** 当前GPU基线没有调用FastKVzip的
`tiny_api_cuda.update_flatten_view`；不能将§18、§23或§25的耗时称为“KVzap接入FastKVzip追加内核后的表现”。
§13.1已记录普通PyTorch连续布局与该helper的区别，本节进一步区分保存策略、物理布局和执行实现。

| 层次 | 当前结论 | 证据状态 |
|---|---|---|
| 保留策略 | KVzap按自身最终选择和native post-hook生效；官方FastKVzip fixed-budget不进入本项目首版合同 | Verified：已有选择/生命周期证据；统一兼容边界为Proposed合同 |
| 数据布局 | 连续逐head segment与当前cold-pages＋有界tail是两种组织，不能直接互换 | Verified：连续参考与NativeBatchPagedKV源码 |
| 追加执行 | FastKVzip helper接收旧flatten cache、新行、head长度和累计偏移，不接收score、threshold或budget | Verified：CUDA wrapper及调用代码 |
| 复用判断 | KVzap可以研究复用这个数据追加执行器，不要求同时采用FastKVzip fixed-budget或等待derived精度验证 | Proposed：源码支持接口可分离，实际适配/收益Unknown |

**Verified（源码）：** [CUDA wrapper](../../../FastKVzip/csrc/csrc/cuda_api.cu#L68)以
`cache[sum(Lh), D]`、`state[H*t, D]`、int32 `headlens[H]`及`cu_headlens[H+1]`为输入，
[分配新Tensor](../../../FastKVzip/csrc/csrc/cuda_api.cu#L87)，每head复制全部旧segment并插入t条新记录。
[EvictCache.update](../../../FastKVzip/math/method/kvcache.py#L104)对K和V分别调用，再更新长度和偏移。
因此它能合并连续布局中的复制/追加工作，但仍每步分配并复制全部保留历史，不是原地追加、Paged写入或完整裁剪执行器。
本次仅引用具体函数；邻近FastKVzip仓库含其他研究改动，不将整个当前仓库等同于原论文官方实现。

**Proposed（独立GPU候选，尚未实施）：** “原KVzap选择＋Head-contiguous布局＋已有CUDA追加helper”。
先在正确生效边界处理前驱post的成熟DROP，保持身份/原位置并生成正确长度，再由helper追加新KV，交给对应Attention Consumer。
DROP筛选、长度/位置维护、索引上传、新Tensor分配、历史复制、Consumer准备及同步均须计费；不能只测helper并称完整Decode成本。
该候选不依赖FastKVzip-derived算法Adapter。它与Paged路径的布局及Consumer不同，只能先比较完整候选路径；
若要归因专用硬件增益，还需固定相同任务、软件策略、布局与Consumer，不能把布局切换收益全部归于硬件。

**Verified（接口限制）/Unknown（实际复用）：** helper没有block table、目标page地址或cold/tail写回接口，不能直接替换NativeBatchPagedKV。
其launch没有显式使用PyTorch当前stream，继续沿用§5.7风险；实际dtype/contiguity、长度/位置和Reader→更新→Attention顺序需要验证。
本次未检查目标环境中已编译扩展的可用性，不预判必须重新编译；未接入、编译、改环境或测量该候选。

**Proposed（收敛判断）：** 当前已建立声明合同内公平的GPU基线，并定位了B实现的碎片化执行、多轮整理及同步；
还没有建立融合GPU性能下界，也没有证明专用硬件优于合理GPU实现。
下一步值得讨论的是一项有边界的执行证据：复用已有连续追加helper，或针对原Paged同任务减少碎片化操作；
二者回答不同问题，不自动同时开展。局部融合、避免无效重写等收益GPU也可能获得。
专用引擎仍须支付保留软件/Attention、提交/完成/可见性与共享内存服务成本；§24的r/h/Beff仍是条件参数。
本次仅整理现有结论，停在讨论交接点，不启动新的GPU优化、实验或RTL。

**Verified（Drive同步，2026-11-23）：** 已将§23—§25.8的B/C结果、完整分项、FastKVzip helper复用边界与未决问题，
增量写入原[KVZap Phase 2讨论文档](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)第十四节，并更新首页当前判断。
回读确认新增正文、标题及三张结果表，原十三节正文和十张表保留。本地为正式记录，Drive仍仅作讨论中介；本次没有运行新测试或实验。

## 26. 合格GPU基线的有界补证：连续布局接入FastKVzip helper

### 26.1 本轮决定与研究范围

**Verified（讨论来源，2026-11-23）：** 完整读取原Drive文档第十五节，用户随后要求更新本地报告并参考FastKVzip项目的文档、结果和代码考虑接入。
五Gate、两种公平性与Phase 2停止条件已落实到§7.6；既有§18、A/B/C和§25证据原样保留。
用户给出的`~/AI/FastKVZip`在本机对应实际目录`/home/wz/AI/FastKVzip`，大小写不同；本轮只读该项目，不修改其代码、环境或结果。

**Proposed（优先候选）：** 只规划“KVzap原选择＋紧凑Head-contiguous＋现有`update_flatten_view`”。
目标是补当前成熟GPU追加机制的执行对照，不复制FastKVzip整套模型、Gate、预算或周期裁剪机制。
暂不引入其buffered/reserved Consumer、新Paged融合、额外模型、16k/32k输入或RTL。
一次合格候选可以慢于Full；是否满足Gate 3要由完整成本和主要瓶颈决定，不能仅因使用CUDA就通过。
§26.1—§26.7记录实现前的设计与调查，§26.8记录环境核查；后续代码接入与CPU检查见§26.9。
**上述为最初规划状态；后续真实GPU执行与取回结论见§26.10—§26.11，历史证据范围不变。**

### 26.2 FastKVzip源码和结果可提供的依据

| 对象 | Verified证据与可复用内容 | 不可据此推出的结论 |
|---|---|---|
| [CUDA helper](../../../FastKVzip/csrc/csrc/cuda_api.cu#L16)与[类型分派](../../../FastKVzip/csrc/csrc/static_switch.h) | 对各head旧段复制并追加等量新行；wrapper分配新输出，FP16/BF16分派，head长度/偏移为int32 | 不处理score、DROP或Paged地址；不是原地追加，不证明KVzap适配或收益 |
| [EvictCache.update/prepare](../../../FastKVzip/math/method/kvcache.py#L88) | K/V分别调用helper，随后更新head长度/累计偏移；flatten数据供varlen Attention | 不整体导入EvictCache及compressor：它们绑定模型配置和FastKVzip算法调用；不能替代KVzap native时序 |
| [FastKVzip压紧代码](../../../FastKVzip/math/method/compression/fastkvzip.py#L116) | 算法先形成最终bool集合，K/V分别整体筛选并同步长度；helper和裁剪是独立工作 | 不照搬阈值、first_tokens、activation或周期裁剪；本项目每步成熟规则不随之改变 |
| [本项目连续参考](../../kvpress/research/sparse_kv_persistent.py) | PackedKV、初始packing、位置/身份参考、旧Tensor/direct/concat及复制账可复用 | 原逐head再flatten路径不等于helper实现；旧结果不改名或当作新候选通过 |
| [共同测量入口](../../tools/run_kvzap_incremental_reference.py)与[Attention封装](../../kvpress/research/sparse_kv_gather.py) | prepare_layer、原始同集合oracle、生命周期验证、隔离峰值、轮换计时及现有varlen消费可复用 | 不预编未来任务，不以Profiler代替普通时间，不将不同Consumer差异全归于helper |

**Verified（已有结果，本次读取本地报告/JSON）：** FastKVzip
[6.21长Decode记录](../../../FastKVzip/docs/threshold_policy_and_validation.md#L2347)及
[本地复核JSON](../../../FastKVzip/research/experiments/fastkvzip_long_decode_20261120_r2/analysis_details.json)
记录两条短prompt＋8192步整模型回放：threshold legacy合计约307.08/306.93秒，Full约288.65/288.48秒，慢约6.39%，
有效KV少约71%，已测前缀无回本。它的保留策略、成熟批次、输入和整模型分母与KVzap不同。
[6.23消融](../../../FastKVzip/docs/threshold_policy_and_validation.md#L2699)及
[结果JSON](../../../FastKVzip/research/experiments/fastkvzip_threshold_ablation_20261120_r1/analysis_details.json)
记录在同分数策略下，buffered相对连续追加的全程中位时延下降约1.76%/0.54%，后4096步下降约3.06%/2.40%；
全程source11重复范围重叠，该轮没有Full。逻辑复制减少不能直接换算时间或硬件收益。
本次没有重读远程逐轮原件或复跑模型，只引用已存复核记录；这些结果支持研究执行组织，不替代本项目的同输入对照。

**Verified（本地环境，远程后续核查见§26.8）：** 在kvpress现有`.venv/bin/python -B`下用标准库
`importlib.util.find_spec`未找到`tiny_api_cuda`或`flash_attn`，未加载CUDA或更改环境。
最初规划时未访问远程；随后§26.8已验证既有远程解释器能导入helper和FA原生扩展，当前复用不要求重新编译。
这不等于KVzap GPU运行验证；实际调用失败时明确报告，不静默fallback或自动安装/编译。

### 26.3 接口与最小状态

**Proposed（本次固定的有界profile）：** 单请求、单层Hkv=8/Hq=32、D=128、BF16、每步新增1条/head，
W128及原native post-hook，Q/K已按原位置完成RoPE。保留当前initial post0与4k/257真实轨迹。

| 项目 | 建议表示/接口 | 责任与费用 |
|---|---|---|
| 存储 | 持久K/V为head-major、各head内部原位置递增的紧凑Tensor；复用PackedKV的`[sum(Lh),1,128]`表示 | 旧历史只取上一packed状态，不回取dense oracle；分配/筛选/复制计费 |
| helper输入 | K或V view为`[sum(Lpre),128]`；new为连续`[8,128]`；`headlens[8]`及`cu_headlens[9]`为同device int32 | Lpre指落实前驱DROP之后、加入本次new之前的长度；K/V两次调用必须用同一份未更新元数据 |
| helper输出 | K/V各`[sum(Lpre)+8,128]`，view回`[sum(Lnew),1,128]` | 不能只把new行当写出；helper复制所有Lpre历史记录 |
| 长度与任务状态 | CPU当前8个长度、总extent/call、前驱post版本；GPU有效长度/累计偏移；cu_q可初始化一次 | 从当前决定增量更新，初始化/本步计算和上传计入；不从GPU max.item回读已在CPU确定的长度 |
| 身份/位置 | 沿用显式逐head CPU int64位置Tensor，作用域仍含request/sequence/layer/head | 按同一筛选和追加维护并计费；Compact Rank不替代Original Position；可用独立oracle复核每条K/V |
| Consumer | 复用`flash_attention_prepared`：Q `[8,4,128]`，K/V `[sum(Lnew),1,128]`，cu_q `[0..8]`、cu_k为新长度累计和 | 单query、causal=True、无window、不再应用RoPE；Q组织/FA/输出view全部计费 |

**Verified（源码限制）：** helper没有完整dtype/device/stride检查，BF16分支不意味着支持任意其他dtype；
调用方需保持上述profile、连续Tensor、同device、int32且自洽的长度/偏移，不拷入FastKVzip的`except: pass`导入行为。
K/V与位置/长度均就绪后才可交给Consumer；旧backing的释放必须覆盖helper的实际异步读取。

**Proposed（stream）：** 首轮所有候选和相关event明确运行于所选GPU的默认stream，保持设备上下文一致。
这是适配`kernel<<<grid, block, 0>>>`的有界选择，不宣称非默认stream已安全。
预加载数据须在开始前ready，旧Reader→筛选→K helper→V helper→metadata发布→新Attention遵循同一实际stream顺序；
不能只在另一个current stream上记录event便声称helper完成。若实际环境不能保证此条件，先报告并限定最小stream适配，
不加每步全设备同步掩盖问题、不修改外部源码或编译新扩展。源码中的固定launch配置本轮保留，不进行调参。

### 26.4 一次更新怎样执行

**Proposed（源于§23已验证的native任务规则，非新实现）：**

1. 从**当前已生效**canonical Snapshot及前驱版本编译本步任务，复用`compile_native_batch_task`的边界/KEEP提取规则。
   U1没有成熟删除，仅追加；U(t≥2)成熟原位置为`old_extent−129`。不在prepare_layer生成未来selectors/任务。
2. 对紧凑head，成熟项的旧compact rank为`Lold_h−129`，用位置Tensor该项核对原位置。
   这是完整head长度的rank，不是Paged tail局部rank；两者不要共用不同含义的count。
   `Lpre_h=Lold_h−int(DROP_h)`，`Lnew_h=Lpre_h+1`；成熟KEEP无需重扫历史选择或重新评分。
3. 所有head KEEP时直接复用旧K/V作helper源。存在DROP时，从各head旧全局段偏移构造**一条共享的有序行索引**，
   仅排除本步已生效的成熟DROP，上传一次，复用现有`index_gather`对K/V各作一次全局筛选，得到紧凑helper源。
   首版使用CPU整数Tensor生成已知长度的索引，不增加GPU动态nonzero回读；CPU构造、H2D及筛选全部付费。
   无DROP的head仍可能随整体筛选被复制，这是当前连续源接口/实现的代价，不声称最小必要流量。
4. 准备Lpre/累计偏移；K/V各调用helper一次，new为当前真实新增KV。
   **不得先做旧逐head cat→flatten，再额外调用helper**；helper应直接替代追加写出，不在既有完整追加结果上重复追加。
5. 按同一DROP与new更新位置、Lnew/偏移及CPU已知max长度，复用cu_q；不每步上传完整S/P再做mask归约生成已知长度。
   小metadata的计算/上传/分配仍计费。K/V两次helper结束使用Lpre后才能修改其设备存储。
6. 释放不再需要的旧/筛选临时引用，按实际stream所有权规则保证异步源读取安全；执行当前Attention，之后提交post(t)版本。
   不提前处理post(t)的DROP，也不在轨迹结束后做N+1次压紧。

**Proposed（代价必须说明）：** 有DROP时存在“旧KV→筛选紧凑源→helper新目标”的两次历史组织，
all-KEEP仍有helper整段历史复制。前者来自现有helper只接收紧凑源、不能同时接收删除索引的接口及本次接入选择；
不等于KVzap必需两次复制，也不通过忽略筛选或提前删除来消除。若其主导成本，报告为该连续候选的限制并停止，
不能自动改写helper为通用融合裁剪kernel。位置Tensor更新和Host处理若仍主导，也须在Gate 3中据实判断，不因kernel已接入便通过。

### 26.5 最小修改范围与对照关系

以下为最初的 **Proposed 实现范围**；实际落地情况及证据状态见§26.9：

| 现有文件 | 最小建议修改 |
|---|---|
| `kvpress/research/sparse_kv_persistent.py` | 增加有界native连续更新分支及延迟加载helper；复用PackedKV/初始packing；共享筛选、位置和metadata处理，追加执行可选Torch/helper；旧update_packed默认/历史路径保持 |
| `tools/run_kvzap_incremental_reference.py` | 复用prepare_layer、真实任务规则、验证/生命周期/峰值/计时器；新增独立helper动作和结果路径；不更改旧五路径与B模式的默认合同 |
| `kvpress/research/sparse_kv_gather.py` | 首选直接复用index_gather与flash_attention_prepared，不重写Attention或新增Consumer |
| 现有persistent/incremental测试文件 | 只补native rank/前驱、DROP筛选、两次helper元数据顺序、身份和回收、配对计费等必要检查；CPU替身明确不等于CUDA通过 |

不复制整套FastKVzip模型/Cache类，不建设新调度框架，也不修改FastKVzip工作树或依赖环境。

**Proposed（系统对照）：** 同轮四路径为Full、Index、当前Batch Paged、新连续helper，复用B的8组轮换/反向及固定257容量、
4/128/130/257前缀。Full/Batch保留capacity-bound kvcache，Index/helper用varlen；不同Consumer与布局明确记录。
普通同步wall是主结果，event仍可能包含Host提交空隙。旧五路径不加入为新的同轮六路径排名，原B结果不覆盖。

**Proposed（追加机制控制）：** 另设小范围Torch/helper配对，两者使用**完全相同的新连续候选**的任务、筛选、身份、长度与Consumer，
仅把最后追加操作切换为已有PyTorch逐head cat＋flatten或helper；两种复制工作均如实计账，交替先后且各自独立初始化。
该控制回答helper替换追加实现的效果；它不是历史Tensor＋concat整条路径的原样重测，不能据此将局部收益宣称为对旧结果的同轮加速。
这也不是同Paged机制对照。若未来硬件以Paged为目标，再根据主张决定是否需要一次同任务GPU融合挑战。

### 26.6 验证、计费和拟议入口

**Proposed（先正确性）：** 先复用4步检查，再完整257步。K/V、ID/原位置、长度与独立raw参考精确一致；
Attention继续finite及`E_FA≤2E_PT`原门槛，不放宽层17既有最紧边界。
覆盖U1追加、U2首个成熟处理、U129逻辑成熟/U130后继生效读取、KEEP/DROP、head长度偏斜及完整3072条目标链。
少量合成数据补原六head缺真实新生KEEP的分支，但不冒充真实算法覆盖；非默认stream不列为首版已支持。
新proof明确helper二进制来源、实际Consumer/路径和输入范围，不借用旧B proof直接批准新实现计时。

**Proposed（总账）：** 沿用§7.6 Gate 2起止点，计初始化、当前任务与CPU索引/位置、筛选、helper两次分配和复制、
metadata、Attention准备/计算、提交/同步及中途释放；common输入驻留与候选私有峰值分开。
峰值必须包含旧源、筛选源、新目标、metadata、位置和暂存，不只看helper返回Tensor。
普通/插桩/Profiler分别记录且配对说明扰动；分项至少分CPU任务/位置、索引上传、DROP筛选、helper追加、metadata/Consumer及同步。
如采设备trace，须实际捕获完整所报范围并单列初始化漏捕；Host span/Runtime/kernel不相加，逻辑payload不冒充HBM事务。

**Verified（CLI已在§26.9实现）/Proposed（待执行流程）：** 扩展现有入口，不新增实验框架。
动作名为`helper-validate`、`helper-bench`，默认`--helper-comparison system`；机制控制使用`--helper-comparison append`，有独立验证结果。
真实输入沿用历史远程
`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261117_incremental_pages_r2/257/capture/attention_inputs.pt`；
§26.8随后已通过文件stat确认输入仍存在，未重新加载或验证其内容；不重新采集或用旧fake-key输入替代。
解释器复用`/home/myserver/san/zsy/zsy_2/FastKVZip/.venv/bin/python`，当前导入检查已通过，不在本地安装缺失包。

```bash
# 仅为待执行命令模板；当前未执行，<...>须替换为独立新路径。
<既有远程python> -m tools.run_kvzap_incremental_reference helper-validate \
  --input <原4k257输入> --steps 4 --layers 0 17 35 --output <新目录/small/validation>
<既有远程python> -m tools.run_kvzap_incremental_reference helper-validate \
  --input <原4k257输入> --steps 257 --layers 0 17 35 --output <新目录/257/validation>
<既有远程python> -m tools.run_kvzap_incremental_reference helper-bench \
  --input <原4k257输入> --steps 257 --layers 0 17 35 --prefixes 4 128 130 257 \
  --warmup 1 --trials 8 --validated <新目录/257/validation/summary.json> --output <新目录/257/benchmark>
```

实际执行时先完成本地必要CPU检查及远程小GPU检查；小样本未通过不继续完整矩阵。
长任务使用新的独立tmux窗口，启动后报告窗口/输出并等待，不反复轮询。全部旧输入、结果和环境保留。

### 26.7 交付和停止条件

**Proposed：** 交付一版正确的连续候选、同轮总时间/峰值/前缀回本与主要费用解释，并逐项填写§7.6五Gate。
可接受结论包括“合格但慢于Full”“连续全历史复制限制明显”“stream/ABI/数值未通过，尚不能验收”。
不要求正收益，不自动扩到buffered、Paged融合、16k/32k或RTL；不能用单个helper kernel时间宣称系统改善。
对可能直接改变硬件贡献的一个主要缺口给最小后续建议，而不是重新开启全面GPU优化。

**Unknown（§26.8核查后仍未解决）：** 现有二进制的完整构建溯源、KVzap下实际GPU调用/stream/数值/生命周期；
连续筛选＋helper的成本、是否达到Gate 3、能否回本；同Paged合理GPU执行及未来引擎r/h/共享内存平台。
FastKVzip-derived的外部精度与后置Adapter不构成本轮启动条件，但本次复用helper不构成跨算法Adapter验证。

**Verified（最初规划的完成范围）：** 更新本报告和阅读入口；只读现有FastKVzip源码、文档及本地结果JSON，检查本地模块可发现性。
未修改执行代码或FastKVzip项目，未访问远程、调用GPU/模型、编译、安装依赖、运行测试/实验或开发RTL。

### 26.8 远程既有helper环境核查与接入决定（2026-11-23）

**Verified（本次远程现场读取）：** 用户所称`alrorithm_new`对应现有SSH别名`algorithm_new`，主机为node01。
`fastkvzip`原有5个窗口均保留；其中0—3的工作目录为下表项目目录，活动窗口4在`/home/myserver`。
tmux会话名和窗口当前目录不能代替解释器证据；本次显式指定项目Python，在新增窗口
`fastkvzip:kvzap-helper-env-1123`（pane `%124`）执行禁用GPU的导入检查，完成后该窗口为空闲shell，输出保留。
没有向原有窗口发送命令或中断其工作。

| 对象 | 实际核查结果 | 证据范围 |
|---|---|---|
| 项目/解释器 | `/home/myserver/san/zsy/zsy_2/FastKVZip`；其`.venv/bin/python`，Python 3.12.15 | 显式解释器输出；不依赖当前shell是否activate |
| Torch/工具链 | Torch `2.7.0+cu128`、`torch.version.cuda=12.8`、CXX11 ABI=True；项目shell配置给出`CUDA_HOME=/usr/local/cuda-12.8` | import/属性读取；未执行nvcc编译 |
| Attention | FlashAttention `2.8.3.post2`；`flash_attn`和`flash_attn_2_cuda`均导入成功 | 原生扩展可加载，不等于此次运行了Attention |
| helper | `tiny_pkg 0.0.0`；`tiny_api_cuda`导入成功，`update_flatten_view`为callable | 当前Python/Torch下导入链接通过，不等于已执行helper kernel |
| 安装来源 | `.venv/lib/python3.12/site-packages/tiny_pkg-0.0.0-py3.12-linux-x86_64.egg` | 通过egg加载，不能因site-packages根目录没有同名so判为缺失 |
| 实际加载文件 | `/home/myserver/.cache/Python-Eggs/tiny_pkg-0.0.0-py3.12-linux-x86_64.egg-tmp/tiny_api_cuda.cpython-312-x86_64-linux-gnu.so` | 导入返回的`__file__`；与项目`csrc/build/lib.linux-x86_64-cpython-312/`中的同名so逐字节相同 |
| 设备代码 | 对实际加载so执行`cuobjdump --list-elf`，包含`cuda_api.sm_80.cubin`、`cuda_api.sm_90.cubin` | 已有A100对应sm_80机器码；没有启动GPU执行验证 |
| 源码对应 | 本地FastKVzip、远程项目及`Cache/FastKVzip_F4/code/threshold_ablation_20261120_r1`三处`csrc/csrc/cuda_api.cu`内容相同 | 支持当前接口/stream分析；源码相同与二进制相同分别核对，未由此证明完整历史构建来源 |
| 原输入 | §26.6的`attention_inputs.pt`仍存在，stat大小1,029,028,109 bytes | 仅文件存在性；未重新加载Tensor或重验旧proof |

导入使用现有`/home/myserver/san/zsy/zsy_2/zsy_2.sh`提供项目shell配置，并设置
`CUDA_VISIBLE_DEVICES=''`、`PYTHONDONTWRITEBYTECODE=1`，用上述绝对路径Python加`-B`执行。
结束时`torch.cuda.is_initialized()`为False、退出码0；未分配CUDA Tensor、执行helper/FA kernel、安装或编译。
远程项目checkout显示`main...origin/main`，不能将其等同于其他实验的冻结代码；后续KVzap仍使用独立代码/结果目录。

**Proposed（最小接入决定）：** 在KVzap独立代码目录编写§26.3—§26.6的Python适配，运行时借用上述现有解释器及安装扩展。
只延迟导入`from tiny_api_cuda import update_flatten_view`，不复制整个FastKVzip项目、不将so直接搬入本地不同venv，
也不更改远程FastKVzip checkout/环境。按照原KVzap前驱生效边界先筛选成熟DROP，再用同一份Lpre/偏移分别追加K/V，
最后更新长度/位置并交给现有varlen Consumer；helper仍承担完整连续历史复制，非Paged原地写回。

**Verified（现有扩展可加载）/Proposed（无需重新编译的接入方式）：** 目前只改变Python调用方，沿用现有Python/Torch、A100和helper接口，
没有重新编译CUDA的必要条件。改动CUDA源码（例如显式绑定PyTorch current stream）、更换导致ABI不兼容的Python/Torch，
或转到现有二进制不支持的设备时，再判断是否必须构建；这些不属于当前计划。首版仍按§26.3限定同device/default stream。
小规模GPU正确性必须先于完整计时；导入成功不能替代BF16搬运、长度/位置、stream及Reader回收验证。

**Verified（本次资源快照）/Unknown（执行条件）：** 8张A100-PCIE-40GB均有其他进程，显存占用约20.7—28.9GiB（nvidia-smi约21,155—29,603MiB），
部分采样利用率为0也不表示空闲。驱动为550.107.02。本次未占用GPU、终止进程或启动实验；后续正确性/公平计时的可用GPU需另行确认。
实际GPU运行与驱动兼容性、KVzap适配数值/生命周期、性能及Gate 3仍为Unknown。
本轮仅增加环境实证与接入建议，未实现新路径、改动算法、运行测试/模型/Benchmark或开发RTL。

### 26.9 连续helper代码接入与本地验收（2026-11-23）

**Verified（代码与CPU检查）：** 用户授权先实现，再检查远程空闲GPU。本轮仅修改KVzap本地代码、现有测试与报告；
没有修改FastKVzip源码/环境，没有安装、编译、同步新代码到远程或执行新GPU实验。

| 实现位置 | 已落地内容 | 当前证据边界 |
|---|---|---|
| `kvpress/research/sparse_kv_persistent.py::update_native_packed` | W128当前成熟任务；完整head的rank=`Lold−129`与原位置交叉检查；一次共享CPU索引上传、K/V各一次整体index_select；KEEP时跳过筛选；Torch/helper两种追加 | CPU合成数据验证通过；真实CUDA搬运未运行 |
| 同文件`_check_helper_device`、`_append_flatten_cuda` | 延迟导入既有扩展；CUDA BF16/Hkv8/D128/单新增及同device/default stream要求；K/V使用同一份追加前长度/偏移；无fallback/JIT编译 | CPU替身核对ABI调用顺序；非默认stream/错误device拒绝逻辑有检查，不代表真实异步安全已实测 |
| `tools/run_kvzap_incremental_reference.py::run_helper_sequence` | 新runtime维护extent、call、前驱post、持久PackedKV与cu_q/cu_k；任务在当前步编译；更新→Attention→post commit；旧状态不被局部引用跨步保留 | 两种追加分支的当前集合、post延迟和CPU引用释放检查通过；原B任务编译/执行函数保持 |
| 同入口`helper-validate`/`helper-bench` | system四路径：Full/Index/Batch Paged/contiguous_helper；append两路径：contiguous_torch/contiguous_helper；复用已有raw数值验证、生命周期、轮换wall/event与独立峰值窗口 | CLI与匹配验证规则通过本地检查；尚无该候选的GPU PASS或时间/峰值结果 |

两种连续分支共用筛选、位置和metadata准备，只有最后追加实现不同；Torch分支是新的同布局控制，
不是历史`tensor_concat`原样重测，也不是Direct或Paged融合对照。前者每head cat后flatten，后者调用既有CUDA helper，
都分配新目标、复制历史。存在DROP时的整体筛选＋追加双重组织如实保留。
元数据由已知CPU长度生成并上传，不重新上传完整S/P做GPU长度归约或max.item；cu_q在初始化时创建。
新增逻辑复制账区分old_filter、helper_append、head_concat、flatten_concat；上传账与KV写账分开，不冒充HBM事务。

**Verified（实际本地验证）：** 先完成123项针对性检查；复核后执行以下相关检查，共**193 passed**（包含此前123项，不累加）。
另有依赖的SWIG类型弃用警告；没有测试失败。CLI `--help`及`git diff --check`通过。

```bash
.venv/bin/python -B -m pytest -q \
  tests/test_sparse_kv_persistent.py tests/test_kvzap_incremental_reference.py \
  tests/test_kvzap_incremental_timing.py tests/test_sparse_kv_persistent_timing.py \
  tests/test_sparse_kv_paged.py tests/test_sparse_kv_gather.py \
  tests/test_sparse_kv_gather_timing.py tests/test_sparse_kv_software.py
```

新增检查覆盖两条连续分支的257步合成KEEP/DROP、新生记录成熟与后继读取、不同head长度、原始K/V/位置精确对应，
U1不删/U2首次落实前驱DROP、与B任务边界一致、K/V共用未变更的追加前元数据、旧backing引用释放、
非默认stream/错误device拒绝，以及验证结果的扩展来源/stream/比较模式匹配。
helper在CPU测试中被明确替换为ABI功能替身，Attention runner测试也使用替身；**不计入真实CUDA或FlashAttention数值证据**。
真实GPU验收仍使用既有raw K/V精确对照及finite、`E_FA≤2E_PT`门槛，没有放宽数值条件。

**Verified（实现后远程资源检查，2026-11-23 16:26 +08:00）：** 通过`algorithm_new`读取node01的nvidia-smi和tmux，
8张A100均有计算进程；`fastkvzip`原窗口和§26.8检查窗口均保留。本轮未创建实验窗口或向既有pane发送任务。

| GPU | 已用/空闲显存 MiB | 瞬时GPU利用率 | 判断 |
|---|---:|---:|---|
| 0 | 21285 / 19042 | 33% | 有其他进程 |
| 1 | 22401 / 17926 | 0% | 有其他进程，非独占空闲 |
| 2 | 21869 / 18458 | 0% | 同上 |
| 3 | 21613 / 18714 | 0% | 同上 |
| 4 | 29607 / 10721 | 97% | 多个进程，正在计算 |
| 5 | 21445 / 18882 | 31% | 有其他进程 |
| 6 | 21445 / 18882 | 0% | 有其他进程，非独占空闲 |
| 7 | 21155 / 19172 | 33% | 有其他进程 |

**Unknown/下一步：** 当前没有完全空闲GPU；仍有剩余显存不代表不能做有界正确性检查，但不把共享进程下的计时视为无干扰证据。
本轮止于代码与CPU验收、资源检查。后续在独立代码/结果目录、既有环境中先做4步真实GPU检查，再做257步两种比较模式的正确性，
各自通过后才允许其Benchmark。真实helper/FA数值、GPU stream/生命周期、峰值、性能和Gate 3仍待验证。
不因CPU PASS或已有so可加载而宣称该候选GPU基线已验收，不自动优化Paged、修改CUDA源码或进入RTL。

### 26.10 GPU6启动连续helper对照（2026-11-24，启动记录；完成复核见§26.11）

**Verified（环境检查）：** 现有FastKVZip解释器仍为Python 3.12.15、Torch 2.7.0+cu128、FlashAttention 2.8.3.post2；
FA原生扩展与`tiny_api_cuda.update_flatten_view`导入/接口检查通过。已有Triton 3.3.0，其CUDA backend接受sm80目标，
自带ptxas 12.4可执行；系统nvcc 12.8可执行。环境检查在`fastkvzip:6`（`kvzap-env-1124`）完成，CUDA未初始化。
这只验证已有依赖与工具可用性，没有编译或运行新的Triton kernel，也没有更改依赖或重新构建helper。

**Verified（启动前资源）：** 北京时间10:41—10:48的检查中，GPU6仅占17MiB、空闲40,310MiB且无计算进程；
GPU7仍有其他进程占约21GiB。用户明确授权在GPU6启动原暂停的连续Tensor/helper实验。
本轮锁定物理GPU6 UUID `GPU-0103534b-8fd9-157d-3e21-9d1bf18d21f4`，程序内为逻辑cuda:0/default stream。

| 对象 | 位置/范围 |
|---|---|
| 独立tmux | `algorithm_new`上的`kvzap-helper-1124:0`，窗口`gpu6`，pane `%126` |
| 远程结果与代码快照 | `/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261124_contiguous_helper_r1/`；代码在`code/` |
| 本地启动材料 | `analysis/experiments/co_design_kvzap_contiguous_helper_20261124_r1/run_remote.sh`及`code_bundle.tar.gz` |
| 输入与解释器 | 沿用§26.6的4k/257 `attention_inputs.pt`及FastKVZip `.venv`，没有重新采集/加载模型 |
| 系统比较 | `system`：Full、Index、原Batch Paged、连续helper |
| 追加机制比较 | `append`：同一新连续实现的Torch追加与helper追加；不是旧tensor_concat的原样重测 |
| 顺序 | 两种比较各4步验证→两种比较各257步验证→两种比较各完整Benchmark；任一命令失败即停止后续阶段 |
| 测量 | layers 0/17/35；前缀4/128/130/257；warmup 1、trials 8；复用轮换/反向、配对wall/event及独立峰值窗口 |
| 日志 | `launch.log`、`stages.tsv`、`gpu_state.csv`、`gpu_processes.log`、各阶段log及结束时的`pipeline_exit_code` |
| 结果 | `small/{system,append}/validation/summary.json`；`257/{system,append}/{validation,benchmark}/summary.json` |

**Verified（启动，不是完成）：** 10:50:43开始`SMALL_system_VALIDATE_BEGIN`；10:50:51的一次启动检查确认
GPU6上的Python PID 2198641、约414MiB进程显存，尚无流水线退出码。状态记为**RUNNING／结果未验收**，
不由此认定4步或257步已通过。长任务独立运行，启动后不反复轮询。
脚本复用既有空闲GPU检查、逐阶段停止和GPU状态记录，未覆盖旧结果、修改FastKVzip工作树或改变KVzap选择/生效边界。
§27新增标量规则随代码快照保存，但没有接入任何实测路径；本轮没有实施Paged局部GPU更新。

**Unknown／待完成后复核：** 实际helper/FA数值与生命周期、两个比较各自完整计时/峰值、运行期间干扰、是否回本及竞争性基线验收。
启动材料的`bash -n`已通过；本轮没有为启动而重复运行此前已通过的CPU测试。

**Verified（后续资源检查，不是结果验收）：** §27第二步启动前，读取到该helper流水线`pipeline_exit_code=0`且GPU6已释放。
这更新了运行状态；其完整计时、峰值、公平性和数值结果尚未取回复核，不与下述Triton功能验证合并验收。

### 26.11 连续Tensor／FastKVzip CUDA helper完整结果复核（2026-11-24）

**Verified（执行与取回）：** GPU6原流水线于北京时间10:50:43—10:54:56完成两组4步验证、两组257步验证及两组计时/峰值，退出码0。
本次取回全部六份summary、阶段日志、GPU记录、启动脚本及代码包，保存在
`analysis/experiments/co_design_kvzap_contiguous_helper_20261124_r1/received/`。
当前远程`kvzap-helper-1124`会话已不存在；任务完成以保存的终态和结果为依据，不重建会话或重新运行。
取回脚本/代码包与本地启动材料逐字节一致。当前工作树后来新增了Local入口/验证，不能视为helper运行时源码；
helper运行函数和共同测量函数与启动版本一致，persistent/gather文件一致，原代码包保留作准确复现依据。
本轮只读取、离线复算和更新文档，没有修改生产代码、调用GPU、重编译扩展或修改环境。

主要依据：[system验证](../experiments/co_design_kvzap_contiguous_helper_20261124_r1/received/257/system/validation/summary.json)、
[system计时/峰值](../experiments/co_design_kvzap_contiguous_helper_20261124_r1/received/257/system/benchmark/summary.json)、
[append验证](../experiments/co_design_kvzap_contiguous_helper_20261124_r1/received/257/append/validation/summary.json)、
[append计时/峰值](../experiments/co_design_kvzap_contiguous_helper_20261124_r1/received/257/append/benchmark/summary.json)。

#### 26.11.1 正确性与合同检查

**Verified（原始记录复核）：**

- system四路径4步/257步分别48/3,084项raw检查；append两路径分别24/1,542项，共72项小验证及4,626项完整验证。
  已核对逐call覆盖、finite、K/V精确对应、原数值门槛、head长度；源验证还检查原位置/offset、前驱post和成熟KEEP提取。
- helper三层最大数值门槛占比分别0.8/1.0/0.5，未放宽；Torch/helper的逐步检查记录一致，helper在system/append的检查与最终账本一致。
  这是记录及独立raw验证的一致性，不另宣称两次运行输出Tensor之间做过新的逐元素比较。
- 两组共享的3,072条唯一新生记录链闭合，不重复算成6,144条；U129逻辑成熟、U130首次按决策消费；终态post版本515，不做N+1整理。
  原六个head缺真实新生KEEP样本的覆盖限制不变。4步仅小规模验证，不能称完整生命周期通过。
- 两组各层8个轮换/反向trial；system各路径每个位置2次，append各路径每个位置4次。逐组wall/event、初始化和四个递增前缀均核对。
  从原trial复算384个配对关系（system三Sparse/Full共288个、append helper/Torch共96个）；全部样本保留。
- 72个独立显存窗口峰值增量/终态/allocated释放自洽；257步计时和显存终态账本与各自验证一致。
  输入文件路径/尺寸/mtime、环境、二进制登记、stream、Consumer及profile与对应验证匹配。

#### 26.11.2 两种对照的耗时与回本

**Verified（system，初始化＋257步单层累计中位数，ms）：** 每格为wall / event；event包含Host提交空隙，不是设备忙时。

| 层 | Full | Index Gather | 原Batch Paged | 连续helper | helper/Full配对wall比 |
|---|---:|---:|---:|---:|---:|
| 0 | 23.616 / 23.613 | 116.772 / 116.770 | 163.906 / 163.904 | 165.572 / 165.571 | 6.763× |
| 17 | 23.646 / 23.639 | 127.219 / 127.219 | 160.986 / 160.982 | 168.952 / 168.949 | 7.161× |
| 35 | 23.402 / 23.401 | 112.346 / 112.346 | 161.077 / 161.075 | 147.252 / 147.251 | 6.327× |

**Verified（append，只有最后追加机制不同，单位ms）：** 两边共享当前连续布局、DROP筛选、CPU位置、长度/上传及varlen Consumer。
它不是旧`tensor_concat`整条历史路径的原样重测，也不是只计helper kernel的microbenchmark。

| 层 | Torch追加 wall / event | helper追加 wall / event | helper/Torch配对wall比 | 累计wall减少 |
|---|---:|---:|---:|---:|
| 0 | 216.037 / 216.033 | 154.426 / 154.424 | 0.7155× | 28.45% |
| 17 | 229.610 / 229.605 | 168.918 / 168.911 | 0.7352× | 26.48% |
| 35 | 211.075 / 211.072 | 148.117 / 148.115 | 0.7064× | 29.36% |

配对比为逐组ratio中位数，不用独立中位数相除替代。system和append分进程运行，各有自己的配对控制；
例如层0 helper分别165.572/154.426ms，不混用两组结果拼接新的Full/Torch对照，更不与GPU7的Local约61ms计算同轮加速。

**Verified（所有前缀）：** helper对Torch在4/128/130/257共96/96配对更快；helper对Full为0/96回本，原Batch也为0/96。
Index对Full仅层0第2号trial的4步一个例外（3.753ms对3.993ms），总计1/96；所有Sparse在257步均慢于Full，不能写成所有前缀零例外。
system的helper四个前缀wall中位数：层0为4.526/83.332/84.616/165.572ms，层17为4.423/84.826/86.177/168.952ms，
层35为3.696/74.243/75.411/147.252ms。130→257后段helper约624/650/566µs每步，同轮Full约88/86/85µs；
差距持续存在，不能仅靠摊薄一次初始packing解释回本。未测更长输出，不对所有长度下结论。

**Verified（长尾）：** system层0 Full的257步范围23.131—29.251ms，helper155.898—177.950ms；
append层35 helper145.881—170.191ms。system最大wall/event差约0.275ms，append约0.265ms，原样保留。
环境/Host调度等具体原因未隔离，不把全部区间解释为纯GPU执行。

#### 26.11.3 显存、复制工作与解释边界

**Verified（单候选私有allocated增量，MiB）：** 不含共同输入或模型。helper两组的峰值/终态相同；Torch来自append，其他来自system，
此表用于列明各自内存结果，不将两组时间合并。

| 层 | Full峰值 | Index峰值 | Batch峰值 | 连续Torch峰值 | 连续helper峰值 | 连续两路径终态 |
|---|---:|---:|---:|---:|---:|---:|
| 0 | 17.296 | 18.464 | 6.348 | 5.119 | 3.842 | 1.283 |
| 17 | 17.296 | 27.166 | 14.646 | 39.921 | 30.039 | 9.891 |
| 35 | 17.296 | 17.938 | 5.643 | 3.078 | 2.311 | 0.775 |

helper相对Torch减少临时逐head拼接产生的峰值，但两者最终保留集合/持久容量相同。
层17 helper终态虽小于Full，峰值30.039MiB仍高于Full17.296MiB：旧历史、DROP筛选源和新目标会同时驻留。
没有整模型显存、SM占用、HBM事务或能量收益结论。

**Verified（源码和逻辑复制账，不是时间分项）：** helper直接用K/V各一次`update_flatten_view`完成连续追加，
替代Torch逐head cat再整体flatten，避免一轮显式中间拼接写出；它仍把全部保留历史复制到新Tensor。
本步有DROP时，先用共享CPU行索引对历史K/V筛选，再将该紧凑源交给helper；索引、位置维护、长度上传和Attention均在完整计时内。
三层helper累计逻辑写出约640.729/4,914.318/388.509MiB，分别含初始化、历史筛选和helper追加。
层17中历史筛选约2,442.645MiB，helper写出约2,462.398MiB；Torch另有同样2,462.398MiB的flatten写出。
层17累计索引上传约38.166MiB；两边相同。这些数字说明历史搬运仍随保留量增长，不能当实测HBM流量或带宽瓶颈证据。

**Unknown（时间归因）：** 本流水线只运行validate/bench，没有执行该连续候选的分项插桩或设备Profiler。
因此已知helper替换使完整路径改善26.5%—29.4%，但不知道CPU位置/索引、上传、筛选、helper、varlen准备/Attention各占多少时间。
不能借用Paged的分项作为helper分项，也不能把全部改善归为少一次复制或某个CUDA kernel。

#### 26.11.4 公平性、环境与停止结论

**Verified（合同内）：** append控制支持“相同连续策略下替换追加实现”的结论；helper具有额外device/default-stream检查，费用也计入，未省略正确性保护。
system比较完整候选系统：Full/Batch用capacity kvcache，Index/helper用varlen，故不同Consumer/布局的差值不能全归helper。
沿用保存的原KVzap轨迹、预驻留共同输入及共同Adapter排除项；不是独立Full模型生成、原生Cache接管或完整LLM性能。
所有路径显式使用同device/default stream，实际helper与FA数值已通过，跨stream安全和完整历史构建溯源仍未验证。
复用Python 3.12.15、Torch 2.7.0+cu128、FA 2.8.3.post2和既有sm_80 helper；没有安装/重新编译。
正式计时前各路径完整预热一次；未独立测helper首次加载/冷启动，不混同§27的Triton首次JIT实验。

**Verified（监测范围）/Unknown（未采到的干扰）：** 253条约1秒GPU状态采样完整保留；system计时包络采到SM频率765—1050MHz、33°C，
append包络采到765MHz、33—34°C，未锁频。阶段前idle guard及阶段边界进程记录均为空，原记录未持续采样进程身份，
不能像§27.9那样声称每次运行中进程采样只有一个PID；短时竞争或共享Host负载不能排除。

**阶段结论：** 现有FastKVzip追加helper已在KVzap原选择/生效边界下完成有界接入验证，并有同布局机制改善与完整系统负结果。
它证明CUDA追加复用有效，但没有解决紧凑布局的历史筛选/搬运和外围管理；未快过Full，连续高保留层的峰值亦不占优。
本候选的瓶颈分项与整体竞争性归因仍不完整，不因“用了CUDA”自动完成其全部Gate，也不阻碍§27.10冻结已具备分项证据的Local基线。
本轮完成取回和记录后暂停，不新增helper分项实验、继续优化、自动替换基线或推进架构/RTL。

## 27. Paged有界调整：局部规则、Triton实现与状态交接（2026-11-24）

### 27.1 目的、实施范围与原基线关系

**Verified（源码审查）：** §25.6指出的整tail重写、固定385行scratch、多轮筛选和动态nonzero属于当前实现选择。
Batch已利用完整cold页不移动及有界tail，但KEEP仍重写历史，DROP仍搬动删除点之前的成熟KEEP。
本轮按用户授权只完成“把局部更新规则写清，并复用现有参考验证”，没有执行后续GPU kernel开发或Benchmark。

**Verified（新增代码）：** 在现有`kvpress/research/sparse_kv_paged.py`增加纯标量函数
`plan_native_local_update(cold_count, tail_count, keep, first_update=False)`；它仅计算一个head的逻辑行范围及新计数。
原`PagedKV.update`、`NativeBatchPagedKV.update_native`、Task compiler、Consumer和测量入口的执行逻辑没有改动。
在现有`tests/test_sparse_kv_paged.py`增加测试专用CPU搬运函数，复用原页池初始化及独立原始K/V比较；
未增加调度器、候选CLI或新的报告文件。这不是已经接通的局部GPU执行路径。

### 27.2 首版规则与字段含义

**Verified（当前native代码边界）/Proposed（后续GPU执行合同）：** 仅覆盖单请求、单流、单token Decode、P256/W128、
原位置顺序与无洞有效前缀；成熟KEEP不撤销、DROP不复活。每head固定预留区域，已有完整cold页不可修改。
输入`keep`必须是前端给出的最终bool决定，规则不接收score、重新选择或限制保留数量。

令`C`为完整cold记录数（256的倍数），`T`为旧tail长度，`L=C+T`为旧有效长度。
`M`为tail内尚未凑满一页的成熟KEEP数，`0≤M≤255`。

| 时点 | 输入状态 | 本次执行 |
|---|---|---|
| U1 | 初始post-hook之后的实体cache，`T=M+128` | 没有本步可落实的成熟决定，只追加；`keep=False`拒绝 |
| U≥2 | 上次Attention读取过的实体cache，`T=M+129`；前驱post-hook决定尚待本次实体更新落实 | 本次成熟记录原位置为`old_extent−129`；先落实决定，再追加新KV |

初始post-hook选择已经体现在初次packing里。后续post-hook决定不能用于更早的Attention，
也不能把已经删除过的post集合误当成仍包含该记录的更新源，再删一次。
新KV原位置为`old_extent`。U1出生的记录在post129成熟，由U130落实并提供给Attention130。

下面的offset均为**该head预留区内的Compact Rank**；不是Original Position，也不是HBM地址。
本profile的创建序号与原位置一致，完整Record ID仍由请求/layer/head命名空间限定。
CPU参考使用独立位置sidecar核对成熟记录身份；访问实际页池时才加上该head的物理row base。

| 输出字段 | U≥2定义 | U1/KEEP特殊情况 |
|---|---|---|
| `mature_offset` | `L−129` | U1为None；KEEP仍可核对成熟身份，但不搬旧数据 |
| `shift_source` / `shift_destination` / `shift_count` | DROP：从`L−128`起读128行，写到`L−129`起的128行 | KEEP和U1为None/None/0 |
| `append_offset` | `L−d`，`d=1`表示DROP，否则0 | U1追加到L |
| `length_after` | `L−d+1` | 同式 |
| `promoted_count` | `256×floor((T−d+1−129)/256)` | U1为0；单token范围内只可能0或256 |
| `cold_after` / `tail_after` | `C+promoted_count` / `T−d+1−promoted_count` | 输出tail始终为129—384行 |

**Proposed（执行器必须保持）：** KEEP不读取/重写旧KV；DROP只移动成熟记录后面的128条旧记录，前缀不动；
所有head各追加一条新KV。封页只改变边界，不额外搬页。K/V和身份sidecar保持同一映射。
DROP源/目标有重叠，必须先保存受影响源数据，再写回；CPU参考通过clone落实这一点，不能把其顺序安全直接等同于CUDA并行安全。
规则只检查本profile的计数形状和最终bool；Task ID/前驱版本、原位置、容量与新KV格式继续由既有compiler/执行器负责。
后续实际kernel也必须保持旧Reader→更新完成→Attention顺序，不能先公布可供其他stream读取的未完成结果。

### 27.3 CPU验证及证据范围

**Verified（本次执行）：** 先运行Paged专项35项检查，再运行以下相关CPU回归，**150 passed**；35项包含在150项中，不累加。
运行时隐藏CUDA设备，沿用原`.venv`，没有安装依赖或改变环境。

```bash
CUDA_VISIBLE_DEVICES='' .venv/bin/python -B -m pytest -q \
  tests/test_sparse_kv_paged.py tests/test_sparse_kv_paged_profile.py \
  tests/test_kvzap_incremental_reference.py tests/test_kvzap_incremental_timing.py
```

| 检查 | 实际覆盖 | 结论范围 |
|---|---|---|
| 全部成熟余量 | M=0—255，C=0/256/768；U1 KEEP及后续KEEP/DROP，共2304种标量组合 | 与按cold/成熟/保护记录类别构造的独立有序集合一致，封页/长度正确 |
| 多步K/V和身份 | 复用128-token/4步、640-token/258步合成轨迹，8个不同保留历史的head；同时对照原Batch、完整Snapshot参考及原始K/V | 实际局部搬运后的有效K/V和原位置逐项精确匹配，cold/tail计数一致 |
| 实际写入范围 | 拦截局部参考对K/V及身份pool的copy目标，逐步核对范围和次数 | KEEP只追加；DROP仅左移128行并追加；未重写cold或未受影响前缀，seal无额外copy |
| 生命周期边界 | U1无成熟删除、U2第一次落实决定、U130首次Decode出生记录生效；258步覆盖KEEP/DROP、封页及跨页左移 | 原生生效边界在合成轨迹中保持；不是重新运行真实模型 |
| 非法规则输入 | 非整页cold、越界tail、U1 DROP及非bool决定拒绝 | 防止将本profile规则误用于其他输入，不新增全局防御框架 |
| 原入口回归 | 既有任务前驱、Consumer参数、计时/显存隔离和诊断检查 | CPU测试/替身层面的回归，不是新GPU/FlashAttention验收 |

**Verified（本地制品可用性）/Unknown（真实输入复验）：** 本地
`analysis/experiments/co_design_kvzap_incremental_pages_20261117_r2/received/257/capture/`
只有`capture.json`，没有对应`attention_inputs.pt`。已有真实GPU结果仍按§23/§25的原范围保留；
本轮没有访问远程或补取输入，没有把合成K/V称为真实模型输出，也没有对新规则运行真实Q/K/V或FA数值检查。

### 27.4 验收与停止点

**Verified（第一步完成）：** 已有可执行的局部更新规格及有界CPU数据证据，可以作为下一步GPU实现的对照。
本轮不改变原Batch的实际搬运、耗时或显存；§25.6的写出量估计仍是有条件的逻辑量，不升级为实测性能或HBM收益。

**Proposed（后续范围，尚未执行）：** 用少量固定GPU操作实现同一局部规则，保留页池、任务输入、身份检查和现有Consumer；
先小规模正确性，再在获准且有资源时复用原4k/257输入比较Full、原Batch与局部更新。
不扩展hot ring、多段Consumer、动态页分配、多流、CUDA Graph或跨层融合。

**Unknown：** 实际GPU实现方式与安全并行左移、状态提交可见性、真实输入/FA正确性、新kernel和提交数量、
临时区/身份开销、完整wall与显存峰值、是否回本及剩余硬件空间。
第一步CPU通过不代表Competitive Baseline验收完成；本轮止于规则、参考检查与记录，不进入第二步kernel开发或新实验。

### 27.5 第二步：三个Triton kernel与有界运行接口（2026-11-24）

**Verified（代码实现）：** 用户随后授权开发三个Triton kernel并验证功能。本轮增加
`kvpress/research/sparse_kv_paged_triton.py`，只包含三个kernel及其薄调用函数；现有
`sparse_kv_paged.py::NativeLocalPagedKV`复用B的初始化、页池、Block Table、GPU计数及身份sidecar，
只替换显式选择的新路径的更新操作。Triton延迟加载，原CPU/PyTorch路径不新增Triton依赖。
没有修改原B更新函数、FastKVzip代码或其已启动的代码快照，没有增加新的Benchmark动作。

| 顺序 | kernel | 实际职责与不变量 |
|---|---|---|
| 1 | `_stage_drop` | DROP head将后续128条K/V及原位置读入预分配scratch；KEEP跳过历史payload；不修改页池或计数 |
| 2 | `_write_append` | DROP仅从scratch写回受影响后缀；每head追加新K/V及原位置；K/V/位置目标不交叠，页池之外的输入不得与可写pool/scratch别名；不修改计数 |
| 3 | `_commit_counts` | 数据阶段完成后更新有效长度、cold/tail及本次seal量；seal不搬页 |

三个launch使用创建state时绑定的同一current stream；旧计数直到第三阶段才修改，避免其他数据处理块读到新旧混合状态。
不在阶段之间调用CPU等待或全设备同步，不把同时跨stream读取列为支持范围。
这三个kernel只覆盖Paged局部更新，不表示整个Decode步骤只有三个kernel；任务处理、KEEP上传、Consumer准备和Attention仍需分别计费。
新KV必须在该stream上ready；错误call/原位置/maturity、容量耗尽、错误device/stream和源目标别名在提交前拒绝。
KEEP来自当前CPU bool任务，仍有一次8字节H2D；更新内无GPU `.item/.cpu/.tolist/nonzero` 回读。

**Verified（实现范围）：** Hkv8/D128/BF16、P256/W128、单token新增、固定head预留区；数据kernel采用固定BLOCK256/4 warps，
无autotune。新原位置是runtime参数且禁止按值specialize，长度/KEEP来自设备输入，不能按未来轨迹预编任务。
scratch为K/V各`[8,128,128]`及位置`[8,128]`，共**532,480 B（520 KiB）**，初始化分配并跨步复用；
还保留一次8-byte KEEP buffer。继承的少量初始化metadata仍计入，包括未用于新kernel的旧rank向量，未借此扩展初始化优化。
复制账改为stage、shift、append及对应位置写入；stage和写回分别计费，不能只报最终目标写出或当成HBM事务。

**Verified（集成）：** 在现有`tools/run_kvzap_incremental_reference.py`增加`local-validate`，
复用当前任务compiler、前驱提交顺序、capacity-bound kvcache Consumer、独立raw K/V与Attention gate、cold witness及生命周期核对。
新路径名`local_paged`，未加入原五路径/B/helper的默认测量集合，旧Benchmark结果不被替换。

### 27.6 第二步功能验证与边界

**Verified（本地实际执行）：** 当前`.venv`，Torch 2.11.0/Triton 3.6.0；RTX 3060 Laptop上实际编译并执行了三个kernel。
相关CPU回归**151 passed**；新增GPU检查**10 passed**。先通过分阶段小检查，再运行完整GPU功能检查；各子集不累加。
修正了首次测试收集时的测试包导入路径问题，未改依赖。CLI `--help`、启动脚本`bash -n`及`git diff --check`通过。

```bash
CUDA_VISIBLE_DEVICES='' .venv/bin/python -B -m pytest -q \
  tests/test_sparse_kv_paged.py tests/test_sparse_kv_paged_profile.py \
  tests/test_kvzap_incremental_reference.py tests/test_kvzap_incremental_timing.py
CUDA_VISIBLE_DEVICES=0 .venv/bin/python -B -m pytest -q tests/test_sparse_kv_paged_triton.py
```

| 检查 | 实际证据 |
|---|---|
| 三阶段隔离 | stage后全部页池字节不变；KEEP scratch保持NaN/sentinel；write后全部有效数据对应CPU计划且计数仍旧；commit后长度/seal正确 |
| 持续生命周期 | 原有128-token/4步和640-token/258步合成轨迹；8head混合KEEP/DROP、跨页移动、封页和U130新生记录生效 |
| 数据/身份 | GPU整个页池（含cold、前缀和无效区）的字节与独立CPU搬运对照；有效K/V及位置再与原始合成记录对照；new输入不被修改 |
| 地址/内存 | 页池、长度、Block Table、scratch及KEEP buffer地址稳定；逻辑stage/shift/append账与实际任务数一致，scratch全部计入 |
| stream | 默认stream长序列，以及绑定非默认stream的4步检查；换stream更新拒绝，不推导多stream共享/并发安全 |
| 错误与回读 | U1 DROP、错误maturity/call、容量耗尽、pool/scratch别名及错误stream拒绝且无部分写；实际update中禁止GPU回读调用仍通过 |
| Task集成 | 新旧runner都只编译当前任务，post版本链及U1/U2语义不变；属于CPU替身检查，不冒充FA数值验证 |

**Verified（远程首次启动受阻）：** `20261124_local_triton_r1`在运行GPU测试入口前发现FastKVZip `.venv`没有pytest，
退出码1；没有由该次运行获得A100 kernel结果。失败log及独立目录保留，没有安装pytest或静默跳过测试并报告PASS。
本地10项实际GPU检查保持其RTX/Triton 3.6范围；A100使用既有、不依赖pytest的真实输入验证入口单独验证。

**Verified（A100真实输入执行与取回复核）：** 原helper流水线已退出且GPU6释放后，
在`algorithm_new`的`kvzap-triton-1124:1`（窗口`gpu6-r2`，pane `%128`）运行同代码的r2。
远程目录为`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261124_local_triton_r2/`，
本地材料及取回结果为`analysis/experiments/co_design_kvzap_local_triton_20261124_r2/`及其`received/`。
使用A100-PCIE-40GB及既有Torch 2.7.0+cu128/Triton 3.3.0/FA 2.8.3.post2，JIT cache单列在任务目录，未修改安装环境。
北京时间11:08:05—11:08:52依次完成原4k输入、layers 0/17/35的4步raw验证和257步raw验证，终态退出码0。
取回并逐项复核[4步结果](../experiments/co_design_kvzap_local_triton_20261124_r2/received/small/validation/summary.json)、
[257步结果](../experiments/co_design_kvzap_local_triton_20261124_r2/received/257/validation/summary.json)及`stages.tsv`，不是仅凭流水线退出码验收。

| 实际检查 | 结果与证据范围 |
|---|---|
| 小规模raw gate | 3层×4步，共12项通过；尚未覆盖Decode新生记录成熟，不冒充完整生命周期证据 |
| 完整raw gate | 3层×257步，共771项通过；逐步K/V与原始同集合数据精确一致，原位置/长度一致，输出有限；冷区不可变检查通过 |
| Attention数值 | 沿用原有`E_FA <= 2 E_PT`门槛；三层最大门槛占比分别0.8、1.0、0.5，没有放宽阈值；属于同集合BF16数值验证，不是重新运行全模型质量评测 |
| Decode生命周期 | 每层128个目标birth×8head，共3,072条链通过；birth/mature/首次消费与期望一致，首个Decode新生记录在U130首次按成熟决策消费 |
| 分支覆盖 | 每层整体均覆盖KEEP/DROP；层0的head 2/4/7、层35的head 0/1/3在该真实目标子集中没有KEEP，保留覆盖缺口；混合/极端分支另有本地合成检查 |
| 最后生效边界 | 三层post版本均为515、逻辑post集合计数与算法输出一致；物理cache仍是最后一次Attention集合，没有额外执行N+1整理 |
| 持久分配/逻辑账 | 三层scratch均532,480 B，257次新增及DROP的stage/shift/append分别记账；这不是实测显存峰值，也不是HBM事务统计 |

**Unknown（性能与推广范围）：** 本轮只有功能验证，没有新的计时、峰值或Profiler结果，不据此报告kernel延迟、HBM流量、回本或硬件收益。
真实验证范围为保存的单请求三层轨迹、固定H8/D128/BF16/P256/W128及单stream；没有替换在线模型Cache，
没有验证任意head数/维度、任意页映射、多请求并发或跨stream消费。

**Proposed／下一验收边界：** 三kernel路径已通过上述有界功能验收，具备讨论后续同口径GPU测量的功能基础；
仍需另行测量初始化/任务/H2D/三个kernel/Attention/同步及私有峰值。此处不自动启动性能比较或继续融合优化。

### 27.7 第三步：必要状态、回读与Attention交接的有界收口（2026-11-24）

**Verified（源码检查与局部修改）：** 本轮只处理`NativeLocalPagedKV`继承来的旧重建辅助状态及交接验证，
不改三个kernel、原`NativeBatchPagedKV.update_native`、选择策略、生效边界或Attention实现。
共享初始化通过类内部固定的`_uses_tail_rebuild`区别两种实现，不增加调用方配置开关。

| 状态/操作 | 处理及依据 |
|---|---|
| `ranks_cuda`，385项int64 | Local不再分配；仅旧Batch的通用源/目标索引重建使用，三个kernel直接计算局部offset |
| `capacity_rows_cuda`，8项int64 | Local不再分配；原用途是限制旧固定Gather的无效读取。Local仍检查`max_append`，沿用按最坏新增量预留的head区域，不取消容量保护 |
| `_last_written_records` / `_total_written_records` | Local不再创建/维护；原Batch保留。Local已由实际DROP数和追加步数分别记录stage/shift/append，旧计数没有消费者 |
| K/V页池、固定Block Table、row bases、GPU cold/tail及有效长度 | 保留；更新和现有Consumer直接使用，正常执行不回读后重建 |
| 原位置sidecar及seal结果 | 保留；身份与封页检查仍需要，实际移动随K/V一致执行。不能为了减少状态而取消正确性证据 |
| Host extent、call、前驱post版本及最终KEEP | 保留；保障本步任务合法及原生生效顺序，不改成提前编译未来任务 |
| 位置/长度回读、materialize、accounting及cold witness | 保留为显式验证/统计接口；不加入无observer的更新→Consumer执行路径 |

**Verified（分配/计费修正）：** 相比§27.5第二步Local，新路径每个state少分配`385×8＋8×8＝3,144 B`的GPU辅助Tensor，
初始化metadata上传payload计数减少64 B；固定520 KiB scratch与8-byte KEEP buffer不变。
这些是Tensor尺寸及逻辑payload账，不是实测allocator峰值、HBM流量或运行加速。
原Batch仍分配并使用两项索引辅助状态，原有复制账保持；Local按实际保留的Tensor记账，未先分配再删除。

**Verified（调用顺序与回读边界）：** `run_local_sequence`复用`batch_candidate_step`：
当前CPU Snapshot编译本步最终KEEP → 8-byte KEEP上传 → 三kernel按同一owner stream执行 →
`flash_capacity_cache_attention`直接接收同一页池、`lengths_cuda`和Block Table → 提交本步逻辑post引用/版本。
本次post选择仍由下一次更新落实，末步不额外执行N+1。GPU长度在第三kernel完成后才被同stream Attention读取；
旧Reader与下一次写入按stream串行顺序交接，没有新增跨stream或异步回收合同。
Python更新/Consumer包装路径没有显式GPU `.cpu/.item/.tolist/nonzero`回读；KEEP上传仍为阻塞式copy，
不把“取消通用重建回读”表述成整个系统没有同步，也未用Profiler证明FA内部全部活动。

**Verified（本地功能检查）：** 相关CPU回归**151 passed**，本地实际GPU检查**12 passed**。
新增检查核对全部自有GPU Tensor尺寸与账本一致、旧Batch仍有其辅助状态、Local容量/身份保持；
另在非默认owner stream上执行真实三kernel＋现有Consumer包装器，用异步GPU reader替身核对设备长度/位置读取和post交接顺序。
期间禁止调用检查接口及GPU回读方法，连续4步后才核对结果。reader替身不是FlashAttention数值证据。
首次新增测试因替身参数`k/v`与FA的追加参数同名而失败；修正测试签名后12项全部通过，未改生产接口或放宽检查。

**Verified（验证入口增强与远程取回复核）：** `local-validate`保留逐步raw gate与cold witness，
每层再独立执行一次无observer/无checkpoint的完整序列，仅结束后检查原始同集合K/V、原位置、Attention数值，
并与逐步验证路径核对最终状态、复制账及post版本。它检验正常运行不依赖逐步验证回读；原KEEP上传仍存在。
在`algorithm_new`的`kvzap-triton-1124:2`（`gpu2-r3`，pane `%129`）完成4步→257步功能复验，退出码0。
GPU6被其他任务占用，使用启动前空闲的GPU2；原输入、既有Torch/Triton/FA环境均未改变。
远程结果为`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261124_local_triton_r3/`，
本地材料为`analysis/experiments/co_design_kvzap_local_triton_20261124_r3/`，取回结果在`received/`。
服务端日志记录北京时间11:29:44—11:30:23完成；该流水线时间不是GPU延迟测量。
已读取[4步结果](../experiments/co_design_kvzap_local_triton_20261124_r3/received/small/validation/summary.json)和
[257步结果](../experiments/co_design_kvzap_local_triton_20261124_r3/received/257/validation/summary.json)，核对逐项结果及原r2账本，未只依据退出码判断。

| 检查 | 本轮结果 |
|---|---|
| 逐步raw K/V、位置、长度、FA与cold witness | 4步3层共12项、257步3层共771项通过，原数值门槛不变 |
| 完整生命周期 | 3,072条birth→mature→首次生效链通过；真实分支覆盖限制与§27.6相同 |
| 无逐步验证回读的连续执行 | 4步及257步各3层，共6次序列终态检查通过；最终raw同集合K/V、位置和FA正确，状态/复制账/post版本与逐步检查路径一致。不是另783项逐步检查 |
| 相对r2的账本差异 | 三层两种长度均仅`gpu_metadata_bytes`减少3,144 B、`metadata_upload_payload_bytes`减少64 B；页池、有效记录、scratch、逻辑复制及post账不变 |

**Verified（第三步有界完成）：** 必要状态、显式回读和串行Attention交接已核对，确认无用的Local旧索引状态已清理，
功能复验通过；原Batch执行与历史结果保留。没有启动计时、峰值测量或Profiler。

**Proposed（验收边界）：** 此步收口后应以同口径性能证据判断收益，不继续凭推测扩大优化范围。
后续仍需单列首次JIT与稳定执行、初始化/任务/上传/局部更新/Consumer/同步及私有峰值；本轮不接入Benchmark入口或开展测量。
**Unknown：** 新路径的完整wall/event、实际kernel/copy/sync活动、显存峰值、回本及剩余专用硬件机会仍未测。
单请求、固定profile、单owner stream及保存轨迹的范围保持；无验证回读运行不等于在线模型Cache已替换，也不证明跨stream或多请求安全。

### 27.8 三路径性能入口、统一合同与远程启动（2026-11-24）

**Verified（实现及本地检查）：** 用户随后授权测量。新增`tools/run_kvzap_local_comparison.py`，
提供独立`jit / validate / bench / profile`动作；直接委派既有`run_batch_sequence`和`run_local_sequence`，
复用`measure_sequences`、`memory_sequence`及B的Host分项/设备trace解析。
`profile_kvzap_batch_b.py`只增加Local初始化、标签和可选路径/对照runner，旧默认B比较保持。
检查r3代码快照确认`Sparse KV`执行类、三个kernel、Attention模块及原重放runner逐文件未变；不实施新的GPU优化。
相关CPU回归**155 passed**，包括三路径实际runner选择、同组配对差值、峰值窗口与六种诊断变体轮换；
CLI、`bash -n`和`git diff --check`通过。这不是本轮远程GPU验收。

| 比较/测量项 | 本轮合同 |
|---|---|
| Full-KV | 同一保存轨迹下全保留、预留连续cache、原位追加；作为执行对照，不是重新生成的独立Full模型轨迹 |
| 原Batch | 既有`NativeBatchPagedKV`通用tail重建，最终KEEP/DROP及生效边界不变 |
| 新Triton | §27.7收口后的`NativeLocalPagedKV`，相同页布局、CPU task及Consumer；保留固定520 KiB scratch和8-byte KEEP上传 |
| 共同输入 | 原4k/257 delta文件，layers 0/17/35；相同原始Q、新K/V、canonical CPU Snapshot与post链；公共Adapter及输入staging在三个候选计费之外 |
| 主计时 | 每样本独立新建backing、cold allocator；计入初始化/首次packing、CPU任务/校验、上传、更新、身份/长度维护、Consumer、post交接与同步；不插入逐步raw验证 |
| 配对方式 | 三路径12组轮换及反向，使用同组差值和比值；固定257步容量，在init、4/128/130/257步记录累计同步wall及CUDA event区间；后续前缀包含此前checkpoint费用 |
| Consumer | 三者均为capacity-bound `flash_attn_with_kvcache`，相同准备方式；Full无Block Table，两个Sparse用固定表和GPU实际长度；GQA/原位置/生效语义不改 |
| 正确性门槛 | 先4步再257步；每层每路径独立raw同集合K/V/原位置/长度/FA gate、cold witness及生命周期检查；再核对Host hook与对应普通执行的K/V、输出、位置和账本精确一致 |
| 首次JIT | 新进程＋空的任务专用Triton cache，单列三个首次调用；包含JIT、代码载入、dispatch及首次执行，CUDA context/输入/分配/event准备在外。不是纯编译时间；不清空驱动缓存 |
| 稳定执行 | 独立进程复用该任务cache，每层全轨迹预热后才计时；测量期间若增加Triton编译项则拒绝稳定计时结果。event包含Host提交空隙，不解释为GPU纯忙时 |
| 分项 | 主计时结束后另一个进程运行六种control/instrumented变体、12组轮换；记录CPU任务、校验、KEEP上传、Batch整理/Local三kernel、Consumer准备/Attention、checkpoint等待及Host剩余费用；另存三路径完整CPU/CUDA trace |
| 插桩影响 | 单列同路径instrumented−control的配对wall差；Host scope、CUDA Runtime API和设备活动重叠，不能直接相加。Local未单列的计数记账仍在Host剩余项中，没有从总费用删除 |
| 显存 | 与计时分开的单候选峰值窗口，每层3路径×4前缀；记录allocated/reserved基线、峰值、带cache终态和释放后占用；不含模型，逻辑metadata字节不冒充allocator峰值 |

**Verified（资源检查与启动）：** 启动前两次检查GPU7均无计算进程，约17 MiB已用、40,310 MiB空闲，其他卡有任务。
锁定物理GPU7 UUID `GPU-d2181103-fab0-e425-69d4-5529ada5f932`，进程内逻辑cuda:0/default stream。
沿用FastKVZip的既有解释器与Torch/Triton/FA；不安装依赖，不修改系统CUDA或其他项目代码。
启动脚本在每个阶段前重查目标GPU；按秒记录GPU时钟/温度/功率/利用率/显存，并记录进程占用，以供结果复核识别干扰。

| 位置/状态 | 内容 |
|---|---|
| tmux | `algorithm_new`上的`kvzap-localcmp-1124:0`，窗口`gpu7`，pane `%130`；不是本地tmux |
| 远程独立目录 | `/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261124_local_comparison_r1/`；代码快照在`code/` |
| 本地启动材料 | `analysis/experiments/co_design_kvzap_local_comparison_20261124_r1/`，保存脚本和本次代码包 |
| 流水线 | 空cache首次JIT → 4步三路径验证 → 257步三路径验证 → 正常配对计时/独立峰值 → Host分项/CPU-CUDA trace；任一步失败停止 |
| 主要输出 | `jit/summary.json`、`small/validation/summary.json`、`257/{validation,benchmark,profile}/summary.json`；逐路径trace在`257/profile/` |
| 日志 | `stages.tsv`、各阶段log、`gpu_state.csv`、`gpu_process_samples.log`；结束后写`pipeline_exit_code` |

**Verified（一次启动检查，非完整验收）：** 服务端日志显示北京时间12:18:39开始首次JIT，12:18:48报告PASS；
4步三路径普通/插桩验证在12:18:58报告PASS，12:18:59进入257步验证。检查时层0已完成，尚无流水线终态。
环境输出确认Torch 2.7.0+cu128、Triton 3.3.0、FA 2.8.3.post2和A100-PCIE-40GB；阶段前空闲检查均通过。
启动检查只读日志，不把尚未取回复核的最终性能、峰值或trace当成已验收结果。

**Unknown／待结果复核：** 当前只确认入口实现、本地回归与独立流水线启动，不宣称新基线性能、回本或峰值收益。
后续必须复核全部gate、成组event/wall、私有显存释放、JIT隔离和干扰记录，才能判断新路径相对Full/Batch的效果。
本轮不继续融合、修改保留策略或Consumer、开发RTL；长任务启动后不反复轮询。

### 27.9 4k/257步三路径完整结果与验收复核（2026-11-24）

**Verified（执行完成与制品取回）：** 服务端日志记录北京时间12:18:39—12:22:27，首次JIT、4步/257步验证、
正常计时/峰值、完整分项及trace依次完成，流水线退出码0。本轮取回`jit/`、`small/`、`257/`全部结果（包括9份原始trace）、
GPU状态/进程记录、阶段日志及实际启动脚本/代码包，保存在
`analysis/experiments/co_design_kvzap_local_comparison_20261124_r1/received/`。
取回脚本和代码包与本地启动材料逐字节一致；本轮只读结果和源码、离线复算统计并更新文档，没有运行模型、重测GPU或修改执行/解析器代码。

主要依据：[验证](../experiments/co_design_kvzap_local_comparison_20261124_r1/received/257/validation/summary.json)、
[正常计时与峰值](../experiments/co_design_kvzap_local_comparison_20261124_r1/received/257/benchmark/summary.json)、
[分项与trace摘要](../experiments/co_design_kvzap_local_comparison_20261124_r1/received/257/profile/summary.json)、
[首次JIT](../experiments/co_design_kvzap_local_comparison_20261124_r1/received/jit/summary.json)。
以下结论使用本轮同组比较，不拼接旧GPU或其他轮次的Full结果。

#### 27.9.1 正确性、计费与配对检查

**Verified（逐项复核，不只读取PASS）：**

- 4步三层三路径：普通/插桩各36项raw检查，共72项通过；257步各2,313项，共4,626项通过。
  已核对call覆盖、K/V精确对应、finite、原数值gate及普通/插桩账本一致；3,072条唯一生命周期链闭合，不按路径/插桩重复累加。
- hook与对应普通路径在4步/257步分别36/2,313项精确一致；新旧Sparse保持原选择及post生效边界，末步post版本515，不做N+1实体更新。
- 三层主计时各12组，三个候选在每个顺序位置各出现4次；init、4/128/130/257 event/wall完整且累计递增。
  432个成组比较（3层×4前缀×12组×3对照关系）的差值、比值及胜负数均从原样本复算一致。
- 36个独立显存窗口的峰值增量、终态与allocated释放自洽，最终账本与验证一致；reserved保留属于allocator缓存，不要求回到零。
- 六种control/instrumented变体各层12组，每个位置各出现2次；每个原样本的Host分项＋checkpoint等待＋剩余项与该样本总wall闭合。

#### 27.9.2 正常耗时与时间回本

**Verified（单层初始化＋257步累计中位数，ms）：** event是含Host提交空隙的CUDA区间，不是设备kernel总忙时。
配对倍率取同组ratio中位数，不能用表中两个独立中位数相除替代。

| 层 | Full wall / event | 原Batch wall / event | Local Triton wall / event | Local/Full配对wall倍率 | Batch/Local配对加速比 |
|---|---:|---:|---:|---:|---:|
| 0 | 23.249 / 23.249 | 162.626 / 162.624 | 60.969 / 60.968 | 2.600× | 2.680× |
| 17 | 23.555 / 23.554 | 163.444 / 163.443 | 61.267 / 61.265 | 2.604× | 2.664× |
| 35 | 23.382 / 23.381 | 163.336 / 163.333 | 60.947 / 60.946 | 2.602× | 2.687× |

**Verified（各前缀wall中位数，ms；容量始终按257步预留）：**

| 层 | 步数 | Full | 原Batch | Local |
|---|---:|---:|---:|---:|
| 0 | 4 / 128 / 130 | 1.346 / 12.100 / 12.327 | 7.233 / 83.364 / 84.626 | 4.643 / 32.662 / 33.138 |
| 17 | 4 / 128 / 130 | 1.544 / 12.305 / 12.533 | 7.535 / 83.972 / 85.232 | 5.252 / 32.737 / 33.210 |
| 35 | 4 / 128 / 130 | 1.345 / 12.091 / 12.319 | 7.334 / 83.805 / 85.062 | 4.778 / 32.413 / 32.888 |

Local在257步相对Batch的wall减少约62.5%—62.8%，36/36同组更快；所有前缀合计143/144更快，
层35的4步有一个反例。相对Full，Local和Batch分别均为**0/144**时间回本，不以是否胜Full决定测量是否有效。

**Verified（初始化与后段）：** Full初始化wall中位约0.833—1.044ms，Local约3.395—4.035ms。
扣掉每个样本自己的初始化后，257步平均每步Full约87.1—87.9µs、Local约222.5—223.3µs；
独立取每个样本130→257的后127步差值，Full约86.1—87.3µs/步、Local约219.8—220.5µs/步。
因此当前差距并非仅来自一次Packing：后续每步仍更贵，已测范围内多输出不能自动均摊到回本。
未测更长输出，不据此给出所有上下文/长度的永久否决结论。

**Verified（长尾保留）：** 12组原始样本全部保留，无裁剪异常值。层35 Batch的4步wall为6.686—37.938ms，
257步为162.468—194.133ms；同层Local的257步为60.535—62.849ms。
层0 Local有一组wall比event高约0.243ms，其余多为微秒级差异。Host调度/运行环境等具体原因未确证；
不能因为event接近wall就认定这些区间全为GPU计算。

#### 27.9.3 设备工作与剩余分项瓶颈

**Verified（原始trace复核及解析限制）：** 旧解析器处理`cuda_runtime`，没有纳入Triton的`cuda_driver::cuLaunchKernel`。
因此原profile JSON中Local的771个更新kernel被列为unassigned，`by_phase.decode`仅含514个Attention kernel，
不能把该字段直接称为Local全部设备工作，也不能把旧字段中的771次Runtime launch/copy当成全部提交。
本轮对每层771个Driver launch，以同CPU线程scope及correlation ID关联对应GPU kernel，
逐call确认`stage_drop/write_append/commit_counts`各一次，再按原始kernel名称复算设备时长。
这只是离线复核，原始JSON/trace及解析器保持不变。

| Decode设备项目（257步） | Full | 原Batch | Local |
|---|---:|---:|---:|
| kernel数 | 1,285＝5/步 | 10,794＝42/步 | 1,285＝5/步：更新3＋Attention2 |
| GPU copy数 | 0 | 514＝2/步 | 257＝1/步 |
| kernel总时长ms，层0/17/35 | 13.620 / 14.396 / 15.031 | 66.397 / 65.853 / 65.140 | 10.737 / 12.436 / 9.972 |
| Attention kernel时长ms，层0/17/35 | 10.029 / 10.605 / 11.072 | 6.896 / 8.369 / 6.246 | 6.919 / 8.593 / 6.146 |

Local三更新kernel合计每层约3.818/3.843/3.826ms；层17分别为stage 1.434ms、write/append 1.665ms、commit 0.744ms。
Local仍有257次8-byte HtoD，总payload2,056B、设备copy约0.531—0.533ms；
原Batch另有257次动态nonzero回读。Decode同步API计数由Batch的518变成Local的261（KEEP上传257＋checkpoint4），Full为4。
加上Driver API后Local的Decode launch/copy调用共1,542次，Full 1,285次，Batch 11,308次。
仅Driver launch API时长Local约6.24—6.32ms；这些API、Host scope和GPU时长互相重叠，不能相加。

**Verified（Host分项诊断，以层17的257步插桩中位数为例，ms）：**

| 分项 | Full | 原Batch | Local |
|---|---:|---:|---:|
| 单列的Sparse CPU任务＋执行前检查 | 0（无Sparse任务） | 6.550 | 11.049 |
| KV更新调用组 | 14.307 | 173.527 | 30.879 |
| KEEP上传调用 | 0 | 6.981 | 5.482 |
| Consumer输入/输出准备 | 3.862 | 5.296 | 5.242 |
| Attention调用 | 11.139 | 12.779 | 12.721 |
| 初始化wall | 1.136 | 3.961 | 3.967 |

Local任务编译约4.847ms、包含device/stream/别名检查的执行前校验约6.200ms；三kernel的Host调用分别约12.609/11.259/6.984ms。
Full追加过程中的容量和连续原位置检查计入其KV更新调用组，不能将上表的0理解为Full没有正确性检查。
这些包含Python/Triton封装、参数与提交等费用，不是三个kernel分别在GPU上跑了这些时间。
Local本轮保留更强的显式检查；不能把检查条件必要性等同于逐步按当前Python方式执行的不可避免成本。
Local另有约5.851ms Host剩余项（循环、记录、未单列的计数记账等），checkpoint等待约0.045ms；
KEEP内隐同步已包含在其调用费用中，不在checkpoint项重复加算。各项中位数不要求相加等于总中位数，原始单次账本已核对闭合。

**Verified（分项扰动）/Unknown（跨轮慢因）：** 插桩−control的配对wall中位差，Local约5.13—5.61ms、Batch约9.83—11.93ms、Full约2.75—3.35ms。
此外诊断进程的普通control在层17/35也比主计时慢：Full/Batch约1.30—1.32倍，Local约1.15倍；层0接近主计时。
具体原因尚未隔离，不能从这些分项直接重构主计时的61ms或把不同轮次时间相减作为硬件预算。
设备初始化trace还存在捕获不全：Full初始化kernel为3/2/0，Batch20/19/18，Local18/17/16；
因此设备归因限定到每call计数闭合的完整Decode，初始化仍使用正常wall实测。

**Proposed（基于上述证据的解释）：** 原Batch大量通用索引/重建已被消除，设备kernel忙时显著下降；
新路径已不是“每步40多个kernel”的旧实现。当前可见主要问题转到任务/安全检查、Triton调用、Host提交及上传/同步的细粒度执行开销，
同时仍有真实的128条局部移动和Attention工作。仅提高KV拷贝带宽不能解释或解决全部wall差距。
专用硬件不能无条件认领全部Host开销；共享合理软件策略后，提交/完成/内存可见性及保留软件费用仍须计入。

#### 27.9.4 显存、首次JIT与公平性结论

**Verified（单候选私有allocated增量，MiB；单层257步，不含共同输入或模型）：**

| 层 | Full峰值 / 终态 | Batch峰值 / 终态 | Local峰值 / 终态 | Local峰值较Full降低 |
|---|---:|---:|---:|---:|
| 0 | 17.296 / 17.012 | 6.348 / 2.808 | 3.501 / 3.312 | 79.76% |
| 17 | 17.296 / 17.012 | 14.646 / 10.933 | 11.674 / 11.437 | 32.51% |
| 35 | 17.296 / 17.012 | 5.643 / 2.173 | 2.772 / 2.677 | 83.97% |

Local峰值比Batch低2.85—2.97MiB，但终态高约0.504MiB：固定520KiB scratch继续驻留，旧索引辅助状态已去掉。
因此准确结论是减少瞬时中间Tensor和峰值，并非所有内存指标都更低。
reserved峰值增量Full均20MiB，Batch为4/24/4MiB，Local为0/20/0MiB；0代表复用既有allocator预留空间，不代表Local不占显存。
末次Attention有效记录占Full的约7.49%/58.12%/4.51%，但元数据、尾页空槽、最坏追加预留和scratch均计入上述私有峰值。
这些私有backing及峰值收益已实测；没有HBM事务、动态能量或整模型VRAM收益证据。

**Verified（首次JIT隔离）：** 空任务cache中的三个首次调用同步wall分别937.826、442.010、390.608ms，合计约1.770s。
这是JIT/载入/首次执行范围，不是纯编译时间，也不是完整冷启动时间。其输出与正常测量分文件、分进程；
每层正式计时前完整轨迹预热，三层编译项均保持`[3,3]`，诊断末尾也通过无新编译项检查。
因此该首次JIT费用未混入约61ms的稳定执行结果；部署冷启动仍需要承担它，不能解释为免费。

**Verified（声明合同内公平比较通过）：** 相同输入与native边界、同Consumer准备、独立backing及固定容量、
轮换/反向配对、完整候选费用、独立峰值、JIT隔离及所有实际账本均满足§27.8。
GPU进程采样共105次，每次最多一个进程，五个阶段各对应一个PID；监测范围内未见GPU7同卡竞争。
正式计时各层采样SM频率约765—855MHz、温度32°C；未锁频，进程采样约2秒，不能排除更短干扰或共享Host负载。
公平性只适用于当前单请求、单层逐项评测、三个代表层、4k/257、BF16/P256/W128、单stream和预先驻留共同输入合同，
不是最优GPU实现、在线Serving或完整LLM端到端公平性证明。

**阶段结论：** Local已形成经过有界正确性与同口径实测的GPU候选，证明成熟KEEP/DROP性质与小范围更新能大幅减少旧实现开销。
容量收益保留，速度较原Batch明显改善，但仍未快过Full；不能仅凭高裁剪率或设备忙时较少宣称系统加速。
剩余软件/提交费用的可降低部分、同合理GPU策略下专用引擎的净预算、共享HBM集成及系统能耗仍为**Unknown**。
本轮完成结果复核并停止，不自动继续优化、扩展实验或进入RTL。

### 27.10 当前GPU基线冻结与暂停（2026-11-24）

**Verified（用户决定与冻结范围）：** 按用户要求，冻结§27.9的Full-KV／原Batch Paged／Local Triton三路径基线。
以`co_design_kvzap_local_comparison_20261124_r1/`已有启动材料、取回代码包、原始结果及测量合同为复现依据，
不新增复制代码树、哈希清单或改写旧结果。冻结范围为单请求、真实4k/257步、layers 0/17/35、
BF16/H8/D128/P256/W128、native post-hook、相同capacity kvcache Consumer及单stream；首次JIT单列。
Local相对Batch约快2.66—2.69倍，仍耗时约为Full的2.60倍；容量收益成立，已测前缀没有时间回本。

**Verified／Proposed边界：** 已消除本轮明确的通用tail重建、KEEP历史重写、动态nonzero往返及无用索引辅助状态，
不等于所有可降低的软件费用均已消除。声明合同内公平比较已通过；“最优GPU”“完整系统收益”及专用硬件净收益仍未证明。
后续如恢复研究，CPU任务/检查首先按共同软件职责处理；细粒度提交和KEEP上传/同步可作为系统设计问题，
但GPU与硬件应享有相同合理软件策略和决策就绪边界。局部128条移动是当前布局的费用，不是算法必要下界。
不得把全部Host时间或Full与Local的wall差额直接计为专用引擎收益，也不以GPU必须胜Full作为继续冻结的条件。

**Verified（现有时间细节）：** §27.9.3的层17分项来自独立插桩诊断；普通主测量Local为61.267ms，
诊断进程control中位为70.168ms、instrumented为75.265ms。CPU任务4.847ms、执行前检查6.200ms、
KEEP上传5.482ms；三个更新调用分别12.609/11.259/6.984ms，设备更新kernel合计3.843ms。
Consumer CPU输入准备0.972ms、Query布局调用3.714ms、输出准备0.554ms、Attention调用12.721ms、post提交0.133ms。
上述为257步累计Host范围；调用包含包装/提交/可能等待，设备时长与之不相加，各项中位数也不拼成主测量61.267ms。
跨进程变慢原因仍Unknown，原始单样本账本闭合证据不变。

**暂停边界：** 暂停新的GPU优化、性能实验和后续架构/RTL推进，等待用户讨论后的明确任务。
本轮仅另行取回、复核此前已完成的连续Tensor／FastKVzip CUDA helper实验，补入§26；
该实验不自动替换本冻结基线，也不与GPU7本轮结果拼接为同轮排名。

### 27.11 两种改进的跨项目解释与Drive同步（2026-11-24）

**Verified（现有结果与源码）：** §26.11的连续helper替换逐head拼接后的追加机制，
同布局Torch对照的完整wall减少约26%—29%，但仍分配新连续Tensor并复制全部保留历史；
DROP还要先筛选旧KV。§27.9的Local Triton利用成熟KEEP不撤销、DROP不复活，
KEEP不搬历史、DROP只移动其后128条，主要改变了存储更新方式。
两者的CPU位置/元数据管理和Attention入口也不同，分别在GPU6/GPU7独立测量，
不能将时间直接拼成同轮消融，或把差异归为Triton语言优于C++ CUDA。
helper没有分项Profiler；当前不能量化其全历史复制、CPU处理和Attention分别贡献多少慢因。

**Verified（FastKVZip本地报告与保存的结果摘要）：** 核对
`/home/wz/AI/FastKVzip/docs/threshold_policy_and_validation.md`的§6.18、§6.19、§6.21、§6.23
及对应`analysis_details.json`，当前证据应作如下区分：

| 场景与计量范围 | 已有结果 | 结论边界 |
|---|---|---|
| 约4K上下文、256步、整模型 | Full约34.9ms/token，threshold legacy约38ms/token | 包含所有层投影、MLP等共同费用，不能与本项目单层后端倍率直接比较 |
| 短prompt、8,192步持续Decode、整模型 | source9/11 Full为288.652/288.479s，legacy为307.084/306.925s | legacy慢约6.39%；1K—8K检查点均未回本，官方预算路径也未胜Full |
| 64K输入、128步续读、官方ratio0.3对native Full | Prefill 10.5966对12.9752s；Decode 5.3114对4.5012s；合计15.9080对17.4797s | 合计耗时少8.99%，来源主要是Prefill；Decode反而多18.00%，不能称为长输出回本 |
| A/B/C缓存组织消融的后4,096步 | buffered C相对只删历史分数的B少2.40%—3.06%时延 | 该轮没有Full对照，只证明对旧Sparse实现改善 |

表中合计按每轮两段相加后取中位数，不要求两个阶段中位数相加恰等于合计中位数。
64K若改与官方Full比较，Decode也更快，但官方Full仍有flatten历史复制等框架费用，
不能换用这一分母解释相对native Full的收益；128K官方Full曾OOM，没有完整速度对照。
来源实验分别为`fastkvzip_f5a_compare_20261118_r1`、`fastkvzip_long_decode_20261120_r2`、
`fastkvzip_official_speed_20261119_r1`、`fastkvzip_threshold_ablation_20261120_r1`。
本次仅核对本地已保存报告/摘要，未重新访问FastKVZip远程逐轮原件。

**Verified（执行边界）／Proposed（解释）：** FastKVZip math研究路径以128 token周期评分/裁剪，
官方长输入路径按16K块裁剪且Prefill后关闭Gate；原EvictCache在GPU上增量维护长度/偏移。
本项目保持KVzap逐步成熟的native边界，当前由CPU提供KEEP、执行检查和阻塞上传，不能免费延后决策。
本项目扣初始化后Full约87—88µs/步、Local约223µs/步，是单层KV管理＋Attention；
FastKVZip整模型只慢约6%—9%，不代表其KV管理只慢这个比例。
工作频率、状态归属、Consumer和分母范围共同影响观察，不能只按复制量解释全部时差。
新Local尚未接入整模型，其端到端倍率、剩余Host费用的可降低程度和专用硬件净收益仍为**Unknown**。

**Verified（文档同步）：** 已将上述解释及§26.11、§27.9—§27.10的两种改进、时间/显存、
剩余瓶颈和暂停范围更新到既有[KVZap Phase 2 Drive讨论文档](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)
第十六节，并更新首页状态；回读核对六张结果表，第一至十五节内容保留。
本地报告与原始结果仍为正式依据，Drive供讨论；本次不新增实验或优化，也不解除§27.10暂停。

## 28. 冻结基线后的执行职责与KEEP交接审查（2026-11-24）

### 28.1 第十七节讨论同步：研究假设与授权范围

**Verified（用户决定与讨论来源）：** 本节承接既有
[Drive讨论文档第十七节](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)
及随后用户确认：先完成执行职责、KEEP生产/交接审查和最小Device-resident KV Update合同，
形成后续对照方案；本轮只改文档，不修改执行代码、不启动模型/GPU实验、环境变更或RTL。
§27.10的冻结基线及历史结果完整保留。新设计与预期改善均为Proposed，不能升级为实测结果。

**Proposed（研究重心）：** 研究Low-overhead Predictor-driven Sparse KV Management，
在最终选择、生效边界和Reader安全条件下，降低持续KV更新的任务、局部状态维护、提交及交接费用。
保留已有Local的KEEP追加、DROP局部保序移动和现有Attention，不在本轮新建布局或完整Serving系统。
局部状态驻留不意味着采用常驻GPU kernel，也不代表已经选定Stateful Sparse KV Management Engine。

| 研究假设 | 要回答的问题 | 证据与否决边界 |
|---|---|---|
| S：系统执行组织 | 相同选择、布局和Reader依赖下，复用合法任务、减少Host逐步参与及改善KEEP交接能否降低完整费用？ | 先做职责审查，再经授权进行一次有界GPU对照；不把预载未来决定当在线收益 |
| H：专用执行器增量 | GPU与引擎共享合理软件策略后，必要局部执行、控制和交接是否仍有净改善空间？ | 使用Local及后续S约束预算，保留非零软件/提交/可见性/Consumer成本；S成立不代表H成立 |

**Verified（沿用§27.9，非本轮新测量）：** 当前主测层17 Full/Local为23.555/61.267ms；
独立Decode trace中kernel活动为14.396/12.436ms，Local三个更新kernel共3.843ms。
设备活动累计更少但完整wall更高，支持调查执行组织；不证明CPU算力不足、GPU固有瓶颈或全部Host费用可删除。
独立诊断control/instrumented为70.168/75.265ms，跨进程漂移及计量重叠限制不变。

**Proposed（推进顺序与停止条件）：** 本节先明确职责和合法任务合同；后续S只选择一版合理执行组织，
正确性、完整配对计时和成本归因后停止。再用同任务、同策略的GPU评估H，不能沿用旧Batch费用作为新硬件收益。
只有职责/预算提示上下文增长可能改变结论时，再考虑少量受支持的长上下文；输入长度与输出长度分别判断。
允许缩小或否决延迟收益，不因4K亏损否定所有场景，也不以必须胜Full为理由持续优化。

### 28.2 现有执行职责、依赖与费用归属

**Verified（本轮只读源码及已保存制品）：** 主要入口如下，以下表格的“当前”仅指这些实现：

- [前端与Snapshot参考](../../kvpress/research/sparse_kv.py#L49)：`NativeKVzapAdapter`，49—128行；完整前驱、F不撤销和DROP不复活检查。
- [重放/任务/执行](../../tools/run_kvzap_incremental_reference.py#L280)：`prepare_layer` 280—322行、`compile_native_batch_task` 887—903行、`batch_candidate_step` 912—933行、`run_local_sequence` 960—978行；Full的`DenseSource.append`为52—62行。
- [固定资源与Local更新](../../kvpress/research/sparse_kv_paged.py#L653)：`PagedKV.create` 116—218行、`NativeBatchPagedKV.create` 420—460行、`NativeLocalPagedKV.create/update_native` 666—725行。
- [三个设备kernel](../../kvpress/research/sparse_kv_paged_triton.py#L13)：`_stage_drop`、`_write_append`、`_commit_counts`及72—90行提交包装。
- [Consumer](../../kvpress/research/sparse_kv_attention.py#L231)：`flash_capacity_cache_attention` 231—256行；[诊断](../../tools/profile_kvzap_batch_b.py#L61)的`run_hooked/trial`给出Host计量边界。

**Verified（旧制品离线复核，不是新实验）：** 本轮从§27.9同一
`co_design_kvzap_local_comparison_20261124_r1/received/257/profile/summary.json`重算层17分项中位数，
并只读`layer_17_local_paged_trace.json`：257个CPU `keep_upload` scope分别包含一次
`cudaMemcpyAsync`和一次`cudaStreamSynchronize`；三个更新kernel各257次，共3.842859ms。
这些与§27.9一致，未改写原summary/trace或修复解析器。

| 工作及源码入口 | 当前输入→输出、所有者与依赖 | 已有计量（层17，257步） | 审查结论及候选归属 |
|---|---|---|---|
| `prepare_layer`/Adapter | 保存的原生mask/帧→CPU完整S/P及已驻留Q、新K/V；独立参考负责选择一致性 | 共同准备排除于冻结计时 | Verified：已在计时外，不能再次认领为新收益；Proposed：保留完整oracle，生产后端可接收等价有界成熟决定，不能把逐步工作偷偷移入准备 |
| `compile_native_batch_task` | 当前CPU Snapshot、extent、前驱version→8个KEEP、call/new/mature位置；Host负责当前合法任务 | Host 4.847ms | Verified：每步只取一个成熟列，无全历史GPU扫描；Proposed：固定字段复用、动态字段由有序生产者提供，完整Snapshot不必成为每步设备执行输入 |
| Local `validate` | KEEP及新K/V、所属设备/stream、容量、别名和顺序→允许提交；Host负责入口条件 | Host 6.200ms | Proposed：按§28.3拆开一次保证、逐步义务和纯记账；不能把6.200ms整体作为可删除费用 |
| `keep_cuda.copy_` | CPU bool[8]→GPU bool[8]，先于三个kernel | Host 5.482ms；设备copy约0.53ms | Verified：阻塞上传确实存在；Proposed：设备生产/交接或有条件异步可研究，依赖及缓冲区生存期不能删除 |
| stage→write→commit | GPU长度/边界/KEEP、新K/V→局部数据及位置写入→新长度；设备执行 | Host调用12.609/11.258/6.984ms；设备1.434/1.665/0.744ms | Verified：长度与地址计算已在GPU；Proposed：复用提交上下文，首轮不改变移动算法、网格或kernel拆分 |
| Consumer准备和计算 | 本步Q、页池、GPU长度、固定Block Table→本步输出；后于commit | Host准备0.972、Q布局3.714、输出0.554、FA调用12.721ms；FA设备8.593ms | Proposed：固定shape/import可绑定，实际Q适配和FA仍计费；`.contiguous()`调用不等于必然有数据复制，不能将整个Q布局span当搬运 |
| post元数据和局部计数 | Python赋值version/post Snapshot，推进appended/extent及复制统计 | post Host 0.133ms；其他记账部分在residual | Verified：不是GPU Completion，也没有真实运行predictor；Proposed：语义进度与设备完成分别定义，复制统计独立诊断 |
| Reader结束/检查点/回收 | 同stream排序保护覆盖；测量在指定前缀等event；终态销毁另于计时外 | §27.9的初始化＋前缀计费合同不变 | Verified：没有每步全量数值回读进入正常测量；Proposed：保留依赖，减少Host等待须给出等价设备顺序；终态释放验证不冒充已测请求退出延迟 |

**计量限制：** Host调用包含包装、提交和可能等待；各项中位数不要求相加等于总中位数，
也不能与GPU活动相加。上传中的stream同步要等同stream此前工作及该次复制完成，
并不表示每次都主要等前一次Attention；各等待来源的占比尚Unknown。设备copy实际小于1ms不代表整个交接免费。

### 28.3 检查分类：初始化保证、每步义务与独立验证

**Proposed（以下为替代条件，不是已删除的检查）：** “初始化保证”仅适用于生命周期内不变、
由Runtime独占的固定上下文/注册输入槽。当前逐帧独立Tensor的调用方式不能原样套用这一结论。
每步必须成立的条件不等于必须逐步由Python读取GPU值；可由有序执行和有界状态转移保证，
但证明与计费必须保留。对未注册的外部Tensor、stream变更或资源重绑定仍要重新验收。

| 当前条件/操作 | 能否初始化保证 | 每步保留什么，或移出执行的依据 |
|---|---|---|
| 单请求、layer/profile、H8/D128/BF16/P256/W128、GQA group、scale/Consumer配置 | 可以，绑定上下文且不变 | 不能跨请求/层复用错误上下文；配置改变进入重新绑定，不在快速路径静默接受 |
| 页池/Block Table合法、各head独占范围、scratch大小、初始S/P与128保护项 | 可以，初始packing和验证仍计费 | 不支持运行中扩容/重映射；固定页表不需每步重建，真实有效长度仍每步更新 |
| 新K/V及Q的shape、dtype、stride/device，K/V与可写pool/scratch不别名 | 只对固定注册槽可以；任意新Tensor不可以 | producer保证按约定填槽，覆盖槽前等待前次使用完成；若为稳定地址额外复制输入，复制时间/空间计入 |
| owner device/stream | 在封装强制使用唯一owner执行通道时可以 | 每次实际提交仍须在该通道或有显式依赖；单独缓存一次`current_stream`检查不足以保证以后不变 |
| `keep_cpu`必须CPU bool[8] | 这是旧重放接口条件，不是算法要求 | 新接口需保证最终决定为8个有效布尔值、对应正确成熟记录，首轮仍用bool[8]，不顺带bit packing或重算score |
| call单调、new_position、前驱post、成熟位置 | 不可作为一次值检查后永远省略 | 由每步有序提交及计数推进保证；拒绝重复/跳步/过期决定，更新前必须属于本次合法epoch；不得依赖未来mask计算地址 |
| U1全KEEP且无额外成熟DROP | 初始化/首步专门保证一次 | 初始prefill post已packing；U1只追加。U2起消费前驱post决定，不能把首步规则套到全部步 |
| `appended < max_append`及head容量 | 最坏容量可以初始化证明，当前进度不能消失 | 已知最多N步时保证只提交N次，或入口保留有界计数检查。`L_h(t)≤L_h(0)+t`且预留`ceil((L_h(0)+N)/256)`页证明容量，不允许超N继续写 |
| KEEP已就绪、新K/V已就绪、旧Reader结束 | 不可以一次完成 | 每步由同stream生产/消费顺序或明确event保证；Host函数返回不代表GPU已完成 |
| 数据/位置写完再发布长度，Attention读完再覆盖/回收 | 不可以一次完成 | 保留stage→write→commit→Attention依赖；不能只把三个launch合成一个而忽略跨block数据/计数发布屏障 |
| `keep_cpu.tolist().count(False)`、逻辑复制统计、`last_promoted`观察 | 当前计数仅供账本，非执行决策 | 可在独立正确性/诊断轨迹计算并核对；不能改为正常路径每步GPU回读。首轮保留GPU position sidecar/scratch及已有kernel状态写入，不顺带删数据通路 |
| 全量S/P、record ID/位置、cold页未变、K/V与same-set FA比较 | 独立验收，不需进入正常性能区 | 已有正常路径没有这些逐步observer，不能宣称再次移出带来收益；候选必须另跑完整验证及无逐步回读的终态检查 |

**Verified／Proposed边界：** 当前`compile_native_batch_task`与Local入口都检查部分call/new_position；
前驱`post_version`被记录，完整数值/生命周期验证中另检查其对应关系，设备执行函数不校验这个version。
固定有序Runtime可以集中承担同一不变量，但不能把“独立验证过轨迹”当作生产环境永不输入错误决定的保障。
现有Full也有位置/容量检查（`DenseSource.append`），后续Full应获得同样可证明的固定资源保证。

### 28.4 KEEP生产、成熟与安全交接

**Verified（前端源码）：** [KVzapPress.score](../../kvpress/presses/kvzap_press.py#L95)在hidden所在设备计算分数；
[DMSPress.forward_hook](../../kvpress/presses/dms_press.py#L95)维护score buffer，在Attention之后对离开W128的记录形成
`matured_drop_mask`，再更新累计masked indices。CUDA模型路径的成熟mask留在CUDA设备上产生。
若配置了`drop_mask_transform`，应消费其后的最终mask；新接口只映射`KEEP = ~final_matured_drop_mask`，
不改比较符号、阈值或保护规则，也不使用新生记录尚未成熟的预测值提前DROP。

**Verified（重放与在线的区别）：** 当前Adapter将mask转CPU并构造完整Snapshot，`prepare_layer`在共同准备阶段完成这部分，
每步任务再取CPU成熟列上传。原生DMS还执行`torch.where`和累计mask拼接，trace callback路径含`.item()`等取值；
这些不是当前后端计时中的已测费用。设备mask存在不等于原生hook已无Host同步，
也不等于已接通替代原生Cache。真实在线生产者接入、异常路径及其费用仍Unknown。

**Proposed（生效合同，源于已验证native轨迹）：** 设prefill原始长度为N，Decode调用从t=1开始；
初始pool已经反映prefill post的完整cache state。后端使用原始extent，不按压缩后长度推导原位置。

| 边界 | 合法动作/决定 | 生命周期含义 |
|---|---|---|
| U1 | 追加原位置N，KEEP[8]全true，无成熟记录 | prefill post已应用，不能重复删除或提前应用post1 |
| U(t)，t≥2 | old_extent=N+t−1，new_position=old_extent，成熟位置m=old_extent−129；消费post(t−1)对m的最终决定 | KEEP不搬历史；DROP从当前位置删除m，并保序左移其后128条，再追加新KV |
| Attention(t) | 读取commit完成后的有效KV及长度 | 可见集合等于前驱post集合加本次新记录；本次post(t)尚未生效 |
| post(t) | 形成供U(t+1)使用的成熟决定；首版每head至多一个成熟记录 | 最后一调用仍记录post语义，但计时终点不虚构U(Nsteps+1)物理整理 |

真实4k轨迹因此U2处理位置3968；U129处理4095；post129决定首个Decode新生位置4096，
U130首次按该决定消费。此处是已知profile的索引推导，不是本轮重跑数值实验。
Record ID仍绑定`(sequence_instance, layer, head, serial)`；本profile serial与original position数值相同，
不将二者概念合并，也不把compact rank或物理地址用作原始位置。

**Proposed（一个决定槽即可表达的串行交接）：** 同owner stream下，producer在合法post边界填入本次决定槽；
后继update消费它，随后才能覆盖该槽。KEEP在stage、write、commit三者中都会读取，至少保持到commit完成；
新K/V保持到write完成，最小实现可统一保持到update完成；Q保持到Attention完成。
如后续采用不同producer stream，必须由producer-ready与consumer-done依赖衔接，不能用CPU提交顺序替代。
首轮不实现多stream；共享HBM独立引擎需另给fence/完成/可见性机制，现有CUDA stream不能自动延伸过去。

**Verified（当前同步）／Proposed（替代）：** `copy_`未传`non_blocking`，上述trace确认逐步stream同步。
固定CPU/pinned缓冲区加异步上传只有在输入不可过早覆盖、设备按序使用时才合法；仅改一个参数不构成正确交接方案。
设备producer可省CPU往返的路径仍须承担最终mask映射/写入及依赖，不能只删除上传行。
同步规定参考[PyTorch 2.7 CUDA语义](https://docs.pytorch.org/docs/2.7/notes/cuda.html#cuda-streams)，
并以本项目保存的trace为已测依据；没有访问远程重新运行或检查平台。

### 28.5 最小Device-resident KV Update逻辑合同v0

**Proposed；尚无该新入口实现或运行验收。** 本合同是共同Sparse KV State在已验收native单成熟profile下的执行特化，
不替换完整Snapshot语义接口、不支持任意REPLACE，也不授权后端判断重要性。
以下是逻辑字段，允许固定上下文/队列顺序隐含字段，不要求每步序列化一个大descriptor或增加独立状态机。

| 对象 | 最小内容及所有者 | 有效期/用途 |
|---|---|---|
| `UpdateContext` | Host/Runtime绑定request instance、layer、native profile、N、最大Nsteps；H8/D128/BF16/P256/W128；独占pool、Block Table、scratch、位置sidecar、owner stream/设备及已验证输入格式 | 一次初始化及packing，存活到全部在途update/Attention结束；无全局页分配、扩容或跨请求复用 |
| `LocalState` | GPU已有的row bases、cold/tail counts、有效lengths；语义进度call/extent及已消费epoch由Runtime拥有，若迁到设备须明确唯一写者；不保留两份互不核对的权威进度 | 跨步驻留；现有前三项已实现，设备进度槽为候选，不能把Host赋值当设备完成 |
| `ReadyUpdate` | `(context, call_index)`作为task identity；predecessor post/decision epoch；成熟位置或U1无成熟标识；最终KEEP[8]设备视图及ready依赖；新K/V视图、原位置和ready依赖 | 一个合法层内8-head批任务，不能合并未来t+1决定；数据地址属于Runtime backing/task，不进入算法选择对象 |
| `UpdateDone` | 本task的数据/位置写入与counts提交已对Consumer可见；本版本有效长度，完成依赖；不要求Host每步读取长度 | 单stream可用已有顺序表达，无需额外Host等待；独立引擎必须给真实Completion和可见性协议 |
| `ReadPlan`绑定 | context、当前Attention snapshot/call、pool/完整预留Block Table、GPU lengths、Q及scale、等待UpdateDone | 首版单query、已有原位置RoPE的Q/K；按H个伪batch及各自GQA group消费，`k=None/v=None`，不再次追加或旋转 |
| `ReaderDone`与回收 | 当前Attention完成依赖；Runtime停止接收新任务后，排空所有producer/update/reader再释放其引用资源 | 输入槽复用等前次使用结束，pool覆盖等旧Reader结束；请求结束的整体销毁与每步槽复用不是同一事件 |

执行偏序固定为：

```text
DecisionReady(t−1) + NewKVReady(t) + ReaderDone(t−1)
    → stage_drop → write_append → commit_counts / UpdateDone(t)
    → QueryReady(t)已满足后的Attention(t) → ReaderDone(t)
    → native post(t)最终决定就绪 → 下一合法U(t+1)
```

该图表达必须满足的依赖，不声称所有producer只能在最后一个箭头之后开始计算；
已有Score提前得到也不能提前使成熟DROP生效。GPU同stream排序可实现依赖，Host返回/版本推进不等于完成。
Pool和scratch由同一context独占；kernel间必须保留全体相关写入完成后的可见性，避免跨block读取未提交数据。

**Proposed（最小作用域与失败处理）：** 保持现有单请求、逐层评测、单stream、预留257步容量、固定Consumer和位置sidecar。
只接受按序一个新record/head；输入未就绪须等待合法依赖，不能抢跑；若资源已耗尽、epoch不合法或契约改变，拒绝执行/进入显式慢路径，
首版不静默裁剪KEEP、不原地扩容、不重试已部分写入任务或推断成功。若某次设备执行失败，
该context不得继续发布新ReadPlan，保留错误并排空/结束；不在首版增加回滚Journal。

**Proposed（首轮实现边界）：** 复用原三kernel及局部移动规则，优先新增能绑定GPU KEEP和固定上下文的薄执行入口；
固定资源校验可按§28.3提升，call/epoch/容量义务仍保留。最小eager提交可继续传动态Host `new_position`，
因此“部分状态设备驻留”不意味着已消除全部Host调用。此方案具备源码层可行依据，性能改善仍Unknown。

**Unknown（Graph可行性，不能直接包一层capture）：** 现有Q/新K/V来自逐步不同Tensor地址，
`_write_append`的`new_position`是Host标量；`do_not_specialize`只防止逐值JIT特化，不会令Graph中的标量自动变化。
按[PyTorch 2.7 Graph约束](https://docs.pytorch.org/docs/2.7/notes/cuda.html#cuda-graphs)，普通回放复用固定地址/参数，
Python计数/检查不会随之执行。若选Graph，需要先确定固定输入槽、当前位置的合法动态传递、owner stream、
FA捕获及输出复用，并计入staging/Graph私有内存、构建和每步准备。可能需要最小参数ABI适配，但不得改变选择/移动规则。
本轮不选定Graph；后续实施前只选择一个提交方案，不能同时展开eager、Graph、常驻kernel等多套优化。

### 28.6 后续有界对照方案与完整计费

**Proposed（须另行授权，未启动）：** 只新增一个满足§28.5的Local候选；冻结Full/Batch/Local和helper材料原样保留。
首轮维持真实4k/257步、layers 0/17/35、相同Q/K/V/选择、P256/W128及capacity kvcache。
首轮建议采用最小eager固定上下文入口，先回答任务/检查及KEEP交接的S子问题；如果后续授权直接针对提交成本，
则须先完成Graph适配设计，再明确改用Graph及其输入ABI，不把多种提交方式联合搜索作为本工作包内容。
eager负结果可保留，但不能据此宣称launch费用是GPU不可消除成本；若H主张独占减少launch，仍需给GPU相应通用机制的有限挑战。

#### 28.6.1 先区分两个输入合同，避免把生产者变化误计为执行器收益

| 合同 | 生产/交接方式 | 有效比较与不得声称的结论 |
|---|---|---|
| C：CPU-origin真实重放合同 | canonical CPU Snapshot已就绪，当前步取KEEP；所有候选任务提取/上传、缓冲区维护与必要等待计费 | 同轮冻结Local与新候选保持相同生产者，Full保持同一Q/K/V就绪边界。验证任务复用/校验提升/合法交接的系统效果；不把CPU准备移到计时外 |
| D：device-origin条件诊断 | GPU最终KEEP槽在合法post边界就绪；可用保存决定模拟，但显式标为模拟生产者，不能称真实predictor接入 | 设置同设备输入的普通Local三kernel提交控制与新候选，Full获得同样通用输入/Consumer/提交组织。D与C的差额包含输入合同变化，不用于纯机制加速比 |

这两个合同是同一候选的归因控制，不是两种新布局。C用于与冻结执行总账衔接；D用于判断设备交接假设是否值得在线接入。
若当次授权只覆盖其一，只报告该合同结论；不能缺少D同输入控制却宣称独立提交/硬件收益。
D的普通Local控制只做接收设备KEEP所必需的薄适配，不回传GPU KEEP给CPU、不得人为增加同步；
保留普通三kernel提交和与新候选相同的必要安全义务，记录具体差异。

**Proposed（D的重放限制）：** 优先把前驱post决定在其合法边界交到当前槽。
若必须使用预载GPU决定表模拟producer，登记每层实际8×257个bool（U1占一行时2,056B）及附加存储，
准备/映射/上传费用和一次性驻留空间均单列并纳入相应总账；生产predictor仍未执行，明确排除。
只准按当前已生效epoch读取对应决定，不预编译未来mask相关地址/任务或跨层抢跑。
普通Local控制和候选使用相同模拟生产者、相同就绪顺序和费用归属；初始化预载不代表这些决定可以提前用于Attention。
不能把一次capture整条257步已知轨迹的结果当逐步在线提交改善。

**Proposed（公平Full）：** 保留冻结Full作为历史参照；同轮Full应获得固定输入槽、静态检查提升、
共同Consumer准备及所选通用提交机制的同等机会，同时计其新增staging/初始化费用。
Full不必承担Sparse特有KEEP生产或传输；“相同合同”不等于强加Sparse工作给Full。
若Full无法采用某机制，给出具体技术原因并限制系统竞争结论，不能只让Sparse享受Graph等共同改善。
原Batch/helper不要求全部重跑；它们保持历史机制/系统证据，不拼接不同轮次排名。

#### 28.6.2 验收、计费和停止条件

**Proposed（先正确性）：** 复用已有独立Snapshot/raw-KV oracle，逐步核对最终KEEP、前驱epoch、
U1/U2、U129/U130、新生记录链、封页、cold不变、K/V/位置对应及原FA数值门槛；
再运行无逐步回读的完整序列终态检查，排除observer同步替候选补足依赖。
对新增输入槽/就绪合同至少验证不允许未就绪或过期决定被消费、旧Reader未结束不覆盖、资源耗尽不继续写。
复用已有错误检查而不新建复杂验证框架。沿用真实轨迹中六个head缺少新生成熟KEEP覆盖的既有限制；
必要定向功能例标为synthetic，不能混作真实选择或性能输入。

**Proposed（后测量）：** 各合同内先验证再同轮交替/配对；保留原前缀4/128/130/257、257步容量及所有样本。
计费仍从共同post-prefill输入就绪开始，包括初始化packing/资源绑定、实际任务准备、输入交接、更新、
Consumer/Attention、必要提交/同步和中途回收。终态cache/最后输出仍驻留，最终销毁在独立释放检查中，不扩充原结束点。
Graph构建或首次JIT如有，独立冷启动账并同时报告完整生命周期与预热后结果；不能以“初始化提升”名义把费用删掉。
额外固定Q/K/V槽、KEEP槽、事件/Graph内存、决定表及scratch进入候选私有峰值/终态账，公共输入排除范围保持明确。

分开报告普通配对event/wall、初始化、CPU任务/检查、输入上传与等待、更新调用/设备活动、Consumer准备、Attention及峰值；
设备归因纳入Triton Driver launch，沿用已知旧解析器限制时必须重新关联原始trace，不能只读漏项的`by_phase.decode`。
诊断与普通测量分进程，说明扰动；不把Host/API/GPU跨度相加。没有实际HBM事务/SM竞争/能量证据时仍写Unknown。

**Proposed（停止与H预算）：** 一版执行组织、完整正确性、两种输入合同中获授权范围的配对总账及主要归因完成后即停。
若S主要被普通GPU机制解决，应缩小相应硬件独占贡献；若仍有必要局部工作，再评估
纯数据执行、有限状态＋地址/更新、以及提交/完成交接三个层次，未必都实现。
使用新合同下的初始化＋共同软件＋任务准备＋提交＋执行＋完成/可见性＋Consumer/Attention＋范围内回收总成本，
依赖上的重叠按关键路径计算，不沿用旧Batch预算或将3.843ms直接当wall节省上限。
共享地址域/带宽/fence不可兑现时，计入额外搬移同步或否决部署。更长上下文、整模型、RTL均需另行安排。

### 28.7 审查结论与未决项

| 项目 | 当前状态 | 对下一步的影响 |
|---|---|---|
| 既有职责、每步检查分类、KEEP阻塞位置 | Verified（源码/旧trace）；替代方式Proposed | 已明确固定上下文、动态依赖和纯统计的边界；不是所有检查/Host span都可删 |
| GPU成熟mask生产与原生生效时点 | Verified（前端源码＋既有轨迹）；直接接入Unknown | 新后端不必以CPU Snapshot为生产接口；必须先遵守post→后继update，在线路径未运行 |
| 最小Device-resident合同与C/D对照 | Proposed，设计审查完成 | 有明确输入、所有权、进度、Completion/Reader与计费边界，可以供下一轮实施决策；没有新入口PASS或性能承诺 |
| 固定槽/静态检查提升实际收益、跨进程漂移来源 | Unknown | 不用既有分项相减预测新wall，也不提前给硬件收益比例 |
| Graph对动态位置、FA及owner stream的兼容 | Unknown | 保守eager入口可作为最小候选；选Graph需先解决参数/槽/可见性并记录额外成本，不能直接capture原循环 |
| 独立引擎共享HBM与完成协议、SM/流量/能量及整模型结果 | Unknown | 尚不具备硬件收益或PPA验收，允许最终缩小/否决延迟主张 |

**本轮验收：** 第十七节讨论已同步；源码/已保存trace审查、检查分类、KEEP交接、最小合同和后续对照方案完成。
只改本报告及入口状态说明，未修改代码、依赖、冻结制品或原始数据；未运行CPU/GPU功能测试、模型、Benchmark或RTL。
基线仍为Qualified GPU Baseline — Frozen（限定范围）；S/H未验证，完整Phase 2与Phase 3入口未验收。
后续若获实施授权，建议按上述eager单一候选先完成C控制、再完成D条件诊断；提交机制升级另按具体硬件主张安排。
本轮停止于审查与设计，不自动启动。

## 29. 固定上下文与设备KEEP的有界验证（2026-11-24）

### 29.1 本轮授权、实现与比较范围

**Verified（用户授权及当前源码）：** 用户随后确认“开始执行下一步验证”。本轮依据§28只实施一版
eager固定上下文入口，先C同CPU输入控制，再D设备决定条件重放；§27.10冻结代码包/结果不改写。
未修改算法、三段Triton kernel、Paged布局、W128/native post-hook生效时点或现有依赖。
没有实现Graph、常驻kernel、在线predictor接入、FastKVzip迁移或RTL。

新增入口如下，原Local/Batch/Full函数保留：

- [固定上下文执行](../../kvpress/research/sparse_kv_resident.py)：初始化绑定已就绪且保持不变的Q/新K/V视图、
  格式、地址不别名、位置和版本序列；每步保留call/前驱post/容量/owner device/stream以及update→Attention→post顺序。
  稀疏更新仍为stage_drop、write_append、commit_counts。GPU lengths直接交给原capacity kvcache Consumer。
- [独立比较入口](../../tools/run_kvzap_resident_comparison.py)：`validate / bench / profile --contract C|D`，
  复用既有raw-KV/完整Snapshot/Attention数值门槛、cold witness、独立计时和显存测量；不改冻结测量入口。
- [定向功能检查](../../tests/test_sparse_kv_resident.py)：新增13项，包括三种Sparse入口及通用Full入口、
  130步无设备回读、异步Reader顺序、前驱/重复/缺失post、stream、容量及输入别名/登记错误。

| 合同 | 同轮路径 | 解释边界 |
|---|---|---|
| C CPU-origin | `full`、`full_bound`、`local_paged`、`resident_cpu` | 冻结Full/Local作为衔接；Full与Sparse均可登记静态输入及绑定Consumer。Sparse仍逐步提取真实CPU Snapshot中的KEEP，并阻塞上传原8字节槽；不把这项准备移出计时 |
| D 条件device-origin | `full_bound`、`device_eager`、`resident_device` | 两条Sparse使用相同GPU决定表与逐步D2D槽交接；普通控制保留逐次输入格式/地址检查，候选将固定检查提升到初始化；两者均保留动态安全义务与原三kernel提交 |

**Verified（实现边界）／Unknown（在线等价成本）：** D初始化从保存的真实决定建立每层257×8的bool表，
准备、映射、上传和2,056B payload均计入初始化/私有峰值；每次只在合法前驱post后选当前行，
复制到三个kernel共同使用的KEEP槽。同owner stream保证该槽直到commit之后才可被下一步覆盖，
也保证旧Attention读取先于后继pool写入。没有新增逐步Host长度回读；复制账的纯统计在结束点后从实际state计算。
保存决定重放不是在线predictor，初始化预载不赋予未来决定提前生效的权利。D相对C的差值包含生产/交接合同改变，
不作为纯执行器加速比，更不能直接当专用硬件收益。

登记的是公共输入中已有的不可变GPU视图，没有另复制257步Q/K/V或扩充公共输入排除项；
登记扫描本身计费。动态模型输入的槽复用、跨stream就绪和真实生产延迟仍Unknown。
`post_version`是Host语义进度，不是GPU完成通知；本轮只依靠明确的单stream顺序，未声称实现独立引擎完成协议。

### 29.2 正确性与测量协议

**Verified（本地实际执行）：** 现有`.venv`下相关回归180项通过，其中新增13项；
命令覆盖`test_sparse_kv_resident`、`test_sparse_kv_paged_triton`、`test_sparse_kv_paged`、
`test_kvzap_incremental_reference`、`test_kvzap_incremental_timing`及`test_sparse_kv_paged_profile`。
新增和既有Triton功能检查实际运行于本地CUDA；新增Reader使用异步GPU替身，不能称真实FA数值通过。
CLI帮助与启动脚本语法检查通过。远程Python环境无pytest，未安装或修改环境；远程改用原有独立验证入口，
而非把本地pytest结果冒充远程验证。

**Verified（本轮流程已执行，结果复核见§29.4—§29.8）：** 先单独记录空任务cache下原三kernel首次JIT，再分别完成C/D真实4步小验证；
全部通过后分别运行257步逐步raw/同集合FA检查、cold不变/身份/前驱检查和无逐步observer的整序列终态检查。
诊断hook也经过相同raw数值门槛和复制账检查。任何失败停止流水线，不进入后续计时。
随后每合同24组平衡轮转/反向顺序测量，初始化与前缀4/128/130/257保留配对event/wall；
各路径/前缀独立峰值及释放检查，所有候选共同预留257步容量。
分项在另一进程执行，每合同48组普通/插桩交替对照；另保存完整CPU/CUDA trace，后续归因必须包含cuda_driver launch关联。
Host分项、CUDA活动和同步跨度不相加；未提取硬件HBM计数、SM竞争或能量。

### 29.3 启动记录、一次失败修复与停止点

**Verified（r1失败，不是通过记录）：** 首次JIT阶段通过，随后C的4步小验证在逐步/无observer账本比较时停止，
退出码1，尚未进入性能测量。本地复现发现新增执行说明的`scope`覆盖原存储账的同名字段，差异为说明字符串，
并非K/V数值报错。已改名为`execution_scope`，保留原存储账字段并加入扩展账与原验证器兼容性检查；
修复后上述180项回归再次通过（69.48s，功能测试墙钟不作为性能结论）。
失败输出、原代码包及首次JIT保留在[r1目录](../experiments/co_design_kvzap_resident_comparison_20261124_r1/received/)，
修复后的重跑使用独立r2目录和新的空Triton cache，不覆盖失败记录。

**Verified（环境预检）：** `algorithm_new`现有FastKVZip虚拟环境为PyTorch 2.7.0+cu128、
Triton 3.3.0、FlashAttention 2.8.3.post2；原真实4k/257步输入存在。启动前GPU7为17MiB占用、
40,310MiB空闲、0%利用率且无compute PID；每阶段另设空闲检查，并保存连续GPU状态/进程采样。

- 服务器：`algorithm_new`；GPU7 UUID：`GPU-d2181103-fab0-e425-69d4-5529ada5f932`。
- 独立tmux：`kvzap-resident-1124`，当前窗口`resident-r2`（原失败窗口`resident`保留）。
- 远程输出：`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261124_resident_comparison_r2/`；
  `launch.log`、`stages.tsv`及`C|D/{small,257}/`保存分阶段结果，`pipeline_exit_code`由退出时写入。
- 输入复用`20261117_incremental_pages_r2/257/capture/attention_inputs.pt`，不覆盖原始输入和历史结果。
- 本地启动脚本及代码包：[r2实验目录](../experiments/co_design_kvzap_resident_comparison_20261124_r2/)。

**启动时状态：** 本地有界功能检查通过；r2启动检查确认首次JIT阶段返回PASS，已进入C的小规模真实输入验证。
这不是整轮验收：真实FA正确性、计时、峰值、首次JIT隔离及公平性仍待完整结果复核。
§27.10冻结基线继续有效；本轮没有新的性能收益结论。任务启动后等待取回，不反复轮询、不自动扩展优化或进入硬件实现。

### 29.4 r2完整结果取回与正确性复核

**Verified（保存制品及离线复算）：** 远程流水线于北京时间16:07:43—16:19:21完成，退出码0，
首次JIT、C/D小验证、完整验证、普通计时/峰值和独立诊断全部结束。
本轮取回9份summary、21份原始trace、阶段/进程/GPU状态日志、启动脚本及代码包至
`analysis/experiments/co_design_kvzap_resident_comparison_20261124_r2/received/`。
脚本/代码包与本地启动材料逐字节一致；打包源码与当前对应文件一致，原Local/Batch数据结构、三kernel、Attention及冻结入口
与§27.9代码包一致。没有修改执行代码、环境或历史结果，没有新跑模型/GPU实验。

主要依据：
[C正确性](../experiments/co_design_kvzap_resident_comparison_20261124_r2/received/C/257/validation/summary.json)、
[C计时/峰值](../experiments/co_design_kvzap_resident_comparison_20261124_r2/received/C/257/benchmark/summary.json)、
[C诊断](../experiments/co_design_kvzap_resident_comparison_20261124_r2/received/C/257/profile/summary.json)、
[D正确性](../experiments/co_design_kvzap_resident_comparison_20261124_r2/received/D/257/validation/summary.json)、
[D计时/峰值](../experiments/co_design_kvzap_resident_comparison_20261124_r2/received/D/257/benchmark/summary.json)、
[D诊断](../experiments/co_design_kvzap_resident_comparison_20261124_r2/received/D/257/profile/summary.json)。

- 4步两合同合计168项逐步raw/FA检查，257步合计10,794项；包含各路径普通和插桩执行，不作为独立算法样本数。
  call覆盖完整，K/V精确对应、finite和原数值门槛均通过；另有小/完整序列各21次无逐步observer终态检查通过。
- 两合同各层的3,072条唯一新生记录链相同，不按合同/路径重复加总。U1/U2、U129/U130、前驱post及cold witness检查通过；
  最终post版本515，物理cache仍为第257次Attention可见集合，不执行N+1压缩。原六个head缺少新生成熟KEEP覆盖的限制保留。
- 原Local、CPU固定上下文、两条设备KEEP路径的逐步数值检查记录及最终选择/逻辑复制账一致。
  普通、插桩、计时和显存运行的对应账本一致；这不等于整模型生成质量或在线producer已验收。
- 每合同每层24组普通测量顺序平衡；init与4/128/130/257 event/wall齐全且累计递增。
  从原样本复算所有已保存统计、1,440个配对比较的比值/差值/胜负数，均一致；保留全部长尾样本。
- 84个独立峰值窗口均完成allocated释放检查；peak/end/baseline算术自洽，reserved缓存不要求释放到零。
  48组诊断各control/instrumented位置平衡，每项Decode scope均257次；各单次Host分项、checkpoint等待及剩余项闭合。

### 29.5 正常耗时：固定上下文改善有限，尚无稳定时间回本

**Verified（初始化＋257步，单层累计中位数，ms）：** 以下C/D分别来自独立同组比较。
event包含Host提交间隙，不是纯kernel忙时；配对倍率由同组样本计算，不用独立中位数相除替代。

| C合同层 | 原Full wall/event | Full固定上下文 wall/event | 原Local wall/event | CPU KEEP固定上下文 wall/event | 新Sparse/原Local配对wall比 | 新Sparse/原Full配对wall比 |
|---|---:|---:|---:|---:|---:|---:|
| 0 | 23.717 / 23.717 | 27.000 / 26.999 | 61.104 / 61.105 | 57.762 / 57.761 | 0.9419× | 2.4305× |
| 17 | 23.908 / 23.907 | 27.161 / 27.159 | 61.564 / 61.563 | 58.065 / 58.062 | 0.9424× | 2.4254× |
| 35 | 23.804 / 23.800 | 26.959 / 26.958 | 61.224 / 61.226 | 57.608 / 57.607 | 0.9403× | 2.4212× |

C的固定上下文在257步相对原Local减少约5.76%—5.97%，67/72同组更快；
4步配对中位反而慢约34%—39%，128/130步只改善约3%。
三层初始化中位数分别增加约2.07/1.97/1.64ms，后续每步检查/组织节省要先补偿登记成本，不能认为把工作移到初始化就没有成本。

| D合同层 | Full固定上下文 wall/event | 设备KEEP普通控制 wall/event | 设备KEEP固定上下文 wall/event | 固定/普通配对wall比 | 固定/同组Full配对wall比 |
|---|---:|---:|---:|---:|---:|
| 0 | 26.595 / 26.597 | 54.274 / 54.274 | 52.363 / 52.362 | 0.9641× | 1.9648× |
| 17 | 26.973 / 26.975 | 55.310 / 55.309 | 53.473 / 53.473 | 0.9676× | 1.9912× |
| 35 | 26.815 / 26.816 | 54.675 / 54.675 | 52.784 / 52.783 | 0.9652× | 1.9692× |

D同设备输入下，固定上下文相对普通控制减少约3.24%—3.59%，68/72同组更快；
两条Sparse各自在全部288个Full配对中均未回本。D相对C看起来更快，但其中包含决定预载、生产/交接合同改变及独立进程差异，
**不能把C到D的差值称为纯执行器收益或真实predictor接入加速。**

**Verified（必须保留更快的原Full）：** C的`full_bound`反而比原Full慢约13.2%—13.7%，
登记及额外ready/epoch检查对Full没有形成净收益。因此不能丢弃约24ms的原Full，只用约27ms的新Full作为最强GPU对照。
D没有把原Full纳入同一组，表中的约1.97—1.99倍只能相对D的`full_bound`解释；
不拼接C的原Full计算D的“精确加速比”。这一限制不改变D仍亏损的观察，但限制系统竞争性主张。

**Verified（层17各前缀，ms）：**

| 合同/路径 | 4步 | 128步 | 130步 | 257步 | 初始化中位数 | 每样本130→257的平均每步中位数µs |
|---|---:|---:|---:|---:|---:|---:|
| C 原Full | 1.678 | 12.592 | 12.823 | 23.908 | 1.122 | 87.21 |
| C Full固定 | 3.277 | 14.956 | 15.196 | 27.161 | 2.738 | 93.82 |
| C 原Local | 4.972 | 32.890 | 33.379 | 61.564 | 3.815 | 221.58 |
| C CPU KEEP固定 | 6.903 | 32.041 | 32.481 | 58.065 | 5.789 | 201.84 |
| D Full固定 | 3.147 | 14.866 | 15.111 | 26.973 | 2.623 | 93.64 |
| D 设备KEEP普通 | 8.344 | 31.362 | 31.777 | 55.310 | 7.443 | 185.56 |
| D 设备KEEP固定 | 8.299 | 30.547 | 30.941 | 53.473 | 7.404 | 177.51 |

差距不只来自初始Packing：已测后127步Sparse每步仍更贵，不能只增加输出长度就假定能回本。
长上下文可能改变Attention节省与管理成本的相对关系，本轮未验证，不外推永久否决。

**Verified（长尾与胜负数限制）：** C原Full在层0某组初始化45.479ms，257步累计82.224ms；层35另有初始化26.897ms、
累计49.565ms。层0因此出现新Sparse快于原Full的孤立257步配对；不能写成“所有配对都慢”，也不能称稳定回本。
新Sparse相对原Full的257步胜数为1/72，典型配对仍约2.42—2.43倍。
D层17固定Sparse最大69.088ms，层35一组wall/event相差约0.266ms；异常值未删除，具体Host长尾原因Unknown。

### 29.6 分项与设备活动：减少检查和阻塞，未减少核心搬运或提交次数

**Verified（层17，257步插桩Host跨度中位数，ms）：** 下表用于归因，不能逐项相加重建主计时，
也不能与另一条trace的GPU忙时相减推算“可省CPU时间”。各项中位数之和不必等于总中位数。

| Host调用分项 | C 原Local | C CPU KEEP固定 | D 设备KEEP普通 | D 设备KEEP固定 |
|---|---:|---:|---:|---:|
| 任务/ready/输入检查（有KEEP提取时含提取） | 11.001 | 7.474 | 4.697 | 2.997 |
| KEEP上传或设备槽交接 | 5.280 | 5.157 | 4.283 | 4.212 |
| 三个更新kernel的调用组 | 30.334 | 30.147 | 29.163 | 29.009 |
| Consumer输入/输出准备 | 5.305 | 4.311 | 4.455 | 4.427 |
| Attention调用 | 12.688 | 12.584 | 12.163 | 12.087 |

C原任务编译/检查分别4.896/6.105ms；新入口ready/KEEP提取分别3.086/4.388ms。
D固定入口相对普通控制的ready检查减少约1.700ms，与减少逐次格式/地址检查的实现一致。
更新调用组、Attention及KEEP交接仍明显存在；新入口不是常驻kernel或Graph，也没有消除Host逐步提交。

**Verified（设备trace逐call核对）：** 本轮离线同时关联`cuda_runtime`与`cuda_driver`的correlation及CPU scope，
所有12份Sparse trace的257步均完整：每步3个更新kernel＋2个Attention kernel＋一次8B copy。
C copy为HtoD，另有每步一次`cudaStreamSynchronize`；D为DtoD，Decode scope内没有该逐步同步API。
因此设备KEEP确实移除了这条阻塞上传链，但没有减少更新kernel数或改写局部移动策略。
D仍有257次D2D交接，准备/上传决定表也已计入初始化；KEEP在三个kernel中的有效期未缩短。

**Verified（捕获限制，非新增重测）：** 9份Full trace中5份缺失开头一两步的部分GPU活动：
C层17的原/固定Full各缺U1的一次source kernel；C层35的两者各缺U1全部及U2一次source kernel；
D层35 Full缺U1四个kernel。相应CPU launch记录存在，当前不能将缺失活动算作零耗时。
初始化GPU活动也有捕获不全，具体原因Unknown；原始trace不补写、不修饰。
**全部21份trace的U3—U257共255步均计数闭合**，以下只用这个共同窗口比较设备活动；
普通event/wall由独立进程测得，不受该trace截取缺失影响。

| 层17共同U3—U257设备累计ms | C 原Full | C 原Local | C CPU KEEP固定 | D Full固定 | D 设备KEEP固定 |
|---|---:|---:|---:|---:|---:|
| kernel合计（每列1,275个） | 14.750 | 12.213 | 12.123 | 14.753 | 12.177 |
| Attention kernel | 10.886 | 8.439 | 8.438 | 10.886 | 8.483 |
| 更新kernel | 3.864 | 3.773 | 3.685 | 3.867 | 3.694 |
| copy设备活动（Sparse各255次） | 0 | 0.508 | 0.508 | 0 | 0.743 |

Full更新指新K/V写入及长度更新，与Sparse三kernel职责不同。数据核验表明各Sparse的KV逻辑复制量一致，
上述小幅设备时长差异不能解释为搬运量减少或新kernel优化。D全257步的三更新kernel约3.721ms，
Host调用组约29.009ms；两者来自独立诊断口径，不能直接相减，但清楚说明调用跨度不等于纯数据处理时长。
设备侧KEEP本身也不是零成本：D层17全257步copy约0.748ms，C约0.512ms，不能说D只是“copy更快”。

**Verified（诊断扰动）／Unknown（漂移原因）：** 层17 C普通诊断/插桩为原Local69.404/75.029ms、
固定CPU65.635/70.361ms；D固定设备61.929/65.984ms，配对插桩增量约4.099ms。
诊断普通control也慢于主计时（例如D固定设备主计时53.473ms）；各层/路径保留全部原样本。
Host分项只用于定位工作类别，不能无条件拿它们重构53ms、58ms或专用引擎预算。

### 29.7 显存、冷启动和运行环境

**Verified（257步私有allocated峰值/终态增量，MiB；公共源输入仍驻留）：**

| 层 | Full（原/固定） | 原Local或CPU KEEP固定 | 设备KEEP普通或固定 |
|---|---:|---:|---:|
| 0 | 17.296 / 17.012 | 3.501 / 3.312 | 3.504 / 3.314 |
| 17 | 17.296 / 17.012 | 11.674 / 11.437 | 11.676 / 11.439 |
| 35 | 17.296 / 17.012 | 2.772 / 2.677 | 2.775 / 2.680 |

固定上下文本身未增添私有Q/K/V staging；D决定表payload2,056B，allocator增量2,560B。
相同Sparse布局/容量/scratch保留，已有私有显存优势基本不变；reserved峰值增量为Full20MiB、Sparse三层0/20/0MiB，
0表示复用公共allocator的已预留空间，不表示无需显存。未验证整模型显存、HBM事务或能耗收益。

**Verified（JIT隔离）：** [独立冷启动记录](../experiments/co_design_kvzap_resident_comparison_20261124_r2/received/jit/summary.json)
的三个首次调用同步wall合计1.973s，含编译、加载、首次执行，非纯编译时间。
后续普通计时/诊断均先完整预热，所有层编译条目均为3→3，没有测量中新增特化；首次JIT不混入正常表格。
首次部署若需本地编译仍必须另加此冷启动成本，不能称完整冷启动已快于Full。

**Verified（采样范围）：** 696条GPU状态、各阶段进程采样及空闲检查已取回。
GPU7记录中仅见9个分阶段进程、无同时占用的第二个compute PID；整轮显存占用17—713MiB，未见OOM。
C/D主计时覆盖的47/34条每秒采样中SM时钟均765MHz，显存535—557MiB量级。
这支持本轮无明显GPU显存竞争，不排除采样间隙或其他GPU作业带来的Host竞争；长尾/跨进程漂移仍Unknown。
采样功耗不作为动态能量测量，未据此提出硬件能效收益。

### 29.8 有界验收结论及后续边界

| 问题 | 状态与本轮结论 |
|---|---|
| 固定登记后能否保持原选择、生命周期和Attention计算？ | Verified，C/D实际数据路径与无逐步回读序列通过；单请求、逐层、固定容量、单stream及不可变输入视图限制不变 |
| 初始化提升能否改善执行？ | Verified，有小幅净收益：C相对原Local约5.8%，D同设备输入约3.2%—3.6%；短输出不保证有利 |
| GPU KEEP能否避免本实现中的逐步阻塞上传？ | Verified于条件重放，HtoD＋同步变为D2D有序交接；在线predictor生产、动态输入槽和依赖成本仍Unknown |
| 是否公平比较？ | C声明合同内通过，保留更快原Full；D同设备输入的机制对照通过，但仅条件诊断，缺少同轮原Full，不能作为最强Full竞争性定论 |
| 是否实现时间回本？ | 未建立稳定回本；C对原Full典型仍约2.42—2.43倍，D对同组Full约1.96—1.99倍；孤立长尾胜例保留，不冒充稳定收益 |
| 是否找到硬件独占价值？ | Unknown。软件复用确有收益，剩余Host调用/提交、真正局部移动与Consumer成本仍需共同计费；eager残余不能当GPU下界 |

**Proposed（研究含义）：** 本轮支持系统执行组织S的有限收益，不能证明S已经解决主要差距，更不能证明专用执行器H成立。
研究焦点可以继续围绕必要的有界更新、合法KEEP/Reader交接和提交/完成成本讨论；
若硬件主张主要来自减少launch，GPU的Graph等通用机制仍是未验证的挑战项，不能直接把约29ms Host更新调用归给硬件。
若主要主张数据搬运，则应面对约3.7ms实际更新kernel活动及更快原Full，而不是旧Batch或原Paged的冗余费用。
上述为指导后续取舍的证据，不构成新优化、在线集成、长输入实验或RTL授权。

**当前停止点：** 本轮一版eager入口的正确性、两输入合同对照、完整计费及主要归因已完成有界验收，
§27.10冻结基线保留，r1失败也保留。只更新本报告、README和总览；不继续优化，不自动进入硬件实现。

## 30. 单步CUDA Graph提交机制的有界验证（2026-11-24）

### 30.1 问题、范围与对照

**Verified（用户授权与既有证据）：** §29已减少固定检查和阻塞KEEP上传，但设备状态驻留不等于执行控制脱离Host。
用户授权一版单步Graph验证，检验相同局部工作能否通过减少逐次提交转化为整体改善；不要求Sparse必须胜Full才算实验完成。
§27/§29历史结果、失败制品和冻结入口不覆盖，不把任何旧Host跨度直接视为硬件可省时间。

**Proposed（本轮唯一机制）：** 固定Q/K/V输入槽、设备位置状态和预绑定Consumer，捕获一个
`stage_drop → write_append → commit_counts → Attention`步骤并逐步回放。Full获得相同Graph机会，
其动态追加位置也必须正确推进。输入staging及KEEP交接仍在图外逐步执行并计费；不取消KEEP copy，
不融合三个Sparse kernel、不改窗口/页布局、不捕获257步未来轨迹、不建立逐位置Graph。

| 路径 | 作用 |
|---|---|
| `full` | 保留同轮原Full，避免新增接口拖慢分母 |
| `resident_device` | §29设备KEEP固定入口，检查新增输入/位置接口的净代价 |
| `full_slot_eager` / `full_slot_graph` | 同一固定输入/设备位置接口和设备操作，仅普通提交/单步Graph不同 |
| `sparse_slot_eager` / `sparse_slot_graph` | 同一局部布局、更新工作和KEEP copy，仅普通提交/单步Graph不同 |

输入采用§29 D的设备决定条件重放，复用真实4k/257步、layers 0/17/35、BF16/H8/D128/P256/W128。
决定表准备与上传计费，只消费当前合法前驱post的KEEP；仍未接在线predictor，不属于整模型Decode性能。
GPU输入来自每步不同的既有视图，不能假设producer已直接写固定槽。Full不承担Sparse特有KEEP工作。

### 30.2 正确性、计费与停止条件

**Proposed（先功能）：** 先层17小规模捕获/多次回放，再完整三层257步；复用独立raw-KV/Snapshot数值oracle、
原位置及成熟边界检查、cold witness和无逐步observer的终态检查。额外核对设备位置随回放推进，
预热/捕获对pool和计数的变异恢复至相同初态，输出槽复用不覆盖未完成Reader；Python检查不因capture被静默删除。
本地捕获替身只验证数据/顺序，实际FlashAttention捕获和动态长度必须在既有远程环境验证。

**Proposed（后测量）：** 同轮六路径交替配对，沿用4/128/130/257前缀、24组普通event/wall及独立私有峰值窗口；
诊断与正常测量分进程。总账包括初始化packing、固定槽与决定准备、Graph预热/构建/状态复位、
所有输入staging、KEEP交接、提交/执行和必要同步；另外从每样本初始化checkpoint提取稳定Decode费用。
首次JIT单列且稳态不允许新特化；Graph私有池、临时复位快照、输入槽计入实际显存峰值。
输入就绪后的执行链只作分项诊断，不能代替包含staging的总时间；event不是纯GPU忙时。

**Proposed（有限停止）：** 一版正确性、同接口机制对照、总费用和主要归因完成即停。
若需改Attention内核、改变算法/布局、逐步重建Graph才能工作，登记具体限制，不自动扩大研究范围。
Sparse普通→Graph衡量机制收益，Full普通→Graph给出通用机制收益，Sparse Graph与同轮Full各路径衡量净竞争性。
减少提交若已由GPU机制解决，不归为硬件独占贡献；残余交接、更新与Consumer仍须逐项核算。

### 30.3 实施与资源状态

**Verified（实现与本地功能）：** 新增`kvpress/research/sparse_kv_graph.py`及
`tools/run_kvzap_graph_comparison.py`。前者复用Resident登记/协议，新增固定Q/K/V槽、int64设备位置、
单步Graph和同接口普通提交；原Triton write/commit仅新增默认关闭的设备位置分支，
旧包装签名/调用形式保留，新接口使用独立device包装。Full新增K/V两次写入和一次长度/位置发布，
不把融合工作与Graph收益混为一谈。KEEP仍每步从设备决定表复制8B至原槽；Q/K/V实际staging计费。
Graph构建暂存K/V池、位置sidecar、有效长度/cold/tail/promotion及设备位置，三次U1预热各复位，捕获后再复位。
临时快照在初始化内分配、释放，其峰值和四次恢复复制计费；scratch的实际DROP读取前必由stage写好。

**Verified（本地检查边界）：** 新增`tests/test_sparse_kv_graph.py`的16项功能检查，
与原`test_sparse_kv_paged_triton.py`/`test_sparse_kv_resident.py`合并后41项通过（6.95s）。
使用本地既有Torch 2.11.0+cu130、Triton和RTX3060 Laptop；没有本地FlashAttention，
使用可捕获的GPU reader替身读取动态Q/K/V/长度，不能冒充实际FA捕获或性能证据。
覆盖四模式130步、动态位置/KEEP、捕获初态恢复、无逐步GPU回读、旧Reader顺序、冷页及原KV/位置、
非法call/post/stream拒绝和私有显存释放。首轮10项测试失败源于辅助函数不支持零维int64字节视图，
仅修正测试flatten后重跑，失败日志保留，未据此改执行算法。CLI/语法和steady统计差分检查也通过。
日志位于`analysis/experiments/co_design_kvzap_graph_comparison_20261124_r1/local_graph_regression.log`。

**Verified（远程小规模实际FA）：** 已取回并复核`received/small/validation/summary.json`：
层17、4步、六路径普通/插桩共48次raw数值检查及6次无逐步observer终态通过，K/V精确复制、
原位置、每步设备位置和前驱post对应；四步最终post为9，两个Graph各回放4次。
同集合Full三路径及Sparse三路径的各步数值统计一致，仍按原误差门槛验收，不宣称与Full选择相同。
新增固定槽每步Q/K/V合计12,288B，四步staging合计49,152B，已进入接口复制账。
实际环境为Python3.12.15/Torch2.7.0+cu128/FA2.8.3.post2/A100；未修改依赖。
`received/first_jit/summary.json`记录257步容量的首context：编译entry从0→2（Full设备接口）→5（Sparse设备接口）→7（旧Sparse标量接口），
其余入口复用；这是共享负载下的冷启动隔离/可行性记录，不能据其wall宣称无干扰编译性能。

**Verified（完整功能结果，迁移时取回复核）：** 远程功能流水线于2026-11-24 10:34 UTC结束，退出码0。
三层257步、六路径普通/插桩共9,252次raw数值检查通过，另18次无逐步observer终态通过；
各路径连续call 1—257及最终post 515一致，Full三路径/Sparse三路径各自逐步数值统计一致。
原始完整summary已取回本地`received/257/validation/`；上述复核只读已有输出，没有重跑实验。
**Unknown（性能）：** 正式bench/profile及其独立显存窗口均未启动，Graph净收益未验证。
2026-11-24 10:17 UTC前后的远程只读检查确认`algorithm_new`可访问、原4k输入仍在，
既有FastKVZip环境和FlashAttention接口可读取。8张A100均有其他计算进程，GPU6/7高负载，
当前不启动正式性能测量；共享负载下若做功能检查，结果仅作正确性，不提供时间结论。

**Verified（任务已启动，非结果）：** `algorithm_new`的独立tmux
`kvzap-graph-1124:validate-r1`在GPU0运行功能流水线；远程根目录
`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2/20261124_graph_comparison_r1/`。
复用FastKVZip的既有`.venv`，未安装依赖/重编译FA或修改环境。先独立进程记录257步容量下首个context/JIT，
再层17四步正确性，通过后运行三层257步；首次启动在共享负载下，仅隔离冷编译和核实可行性，不作为无干扰冷启动性能。
`validate_run/`保存启动、阶段、环境和GPU状态，`small/validation`及`257/validation`保存结果。
正式`bench/profile`是另一个显式启动的`measure`模式，启动前检查目标GPU无其他计算进程，
不自动等待/抢占资源、不反复轮询、不用共享负载数值填写性能结论。

### 30.4 远程项目目录迁移与缓存边界（2026-11-24）

**Verified（用户要求与实际迁移）：** 用户明确`zsy_2/Cache`用于HF/UV等缓存，
实验代码和结果不应置于该目录。确认KVzap任务已结束后，将约5.8GiB、1,387个文件的
`/home/myserver/san/zsy/zsy_2/Cache/KVzap_Phase2`整体同文件系统rename至
`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2`。
迁移前后文件数相同，真实4k输入的device/inode/size/mtime均不变；旧目录已消失，未留Cache兼容软链。
历史目录、失败结果、代码快照、输入和JIT缓存均保留，没有覆盖原始结果。

当前源码工作副本同步到`/home/myserver/san/zsy/zsy_2/kvpress/`，对应本地现存源码/测试/文档，
不含`.git`、`.venv`、`.local`、本地实验数据和生成RTL档案；远程实验数据由上述迁移保留。
现有FastKVZip解释器继续复用，未安装依赖。`kvzap-graph-1124:validate-r1`空闲窗口已切到新项目根，
两个Resident空闲窗口切到迁后的原实验目录，其他项目窗口未改动。

**Verified（路径兼容处理）：** 原报告中的绝对地址是当时的证据位置，保留其历史含义，不批量改写原日志/JSON/归档脚本。
当前Graph测量使用`20261124_graph_comparison_r1/run_relocated.sh`，从新项目根运行，
TASK_ROOT、INPUT、Triton cache及输出均采用新路径；原`run_remote.sh`保留不变。
因原验证guard严格比较输入绝对路径，在保留原`257/validation/summary.json`的同时，
派生`summary.relocated.json`，仅更新顶层input并增加明确的迁移来源/同文件身份说明。
逐项核对其余字段与原JSON相同；它不是新一次验证，原数值、环境和验收结果没有修改。
后续测量仍经原有size/mtime/环境/容量等严格gate，不为迁移放松校验，也未启动新实验。

**Verified（FastKVzip目录与清理范围）：** `Cache/FastKVzip_F2`约191MiB，保存官方prefill/decode生命周期trace；
`FastKVzip_F3`约1.2MiB，保存三种保存策略及mask重放；`FastKVzip_F4`约326MiB，保存校准、精度、
功能、长Decode/消融结果及代码。FastKVzip现有文档说明部分原始数据仅在远程，这三者属于另一个项目的必要研究档案，
本轮不删除、不并入kvpress。仅清理确认有对应`.py`源码的3个再生`.pyc`（90,142B）及两个随后为空的`__pycache__`。
真正的`Cache/HF_Cache`、`Cache/UV_Cache`、模型权重和FastKVZip环境保持原样。

### 30.5 双服务器环境候选与选卡规则（2026-11-24）

**Verified（用户要求与实际检查）：** 后续启动新GPU任务前同时检查`algorithm`和`algorithm_new`，
不因node01忙而默认等待。本轮只核查现有环境和设备元数据，不安装依赖、不编译自定义CUDA，
不执行Attention/Triton kernel、不运行性能或模型实验。

| 项目 | `algorithm` | `algorithm_new`既有实验环境 |
|---|---|---|
| 主机 | `guest-AS-4124GS-TNR` | `node01` |
| 解释器 | `/home/myserver/workplace1/zsy/zsy_2/kvpress/.venv/bin/python` | `/home/myserver/san/zsy/zsy_2/FastKVZip/.venv/bin/python` |
| Python/Torch | 3.12.12 / 2.10.0+cu128 | 3.12.15 / 2.7.0+cu128 |
| Triton/FA | 3.6.0 / 2.8.3.post1 | 3.3.0 / 2.8.3.post2 |
| 本轮候选GPU | GPU6/7，A100-SXM4-40GB | A100-PCIE-40GB |
| 当次资源状态 | GPU6/7各14MiB占用、40,313MiB空闲、0%利用率，无compute PID | 八卡均有其他计算进程；瞬时0%利用率也不当作独占空闲 |

`algorithm`检查在独立`kvzap-env-1124:inspect`中执行，退出码0；
`torch`、`triton`、`flash_attn`、`flash_attn_2_cuda`实际导入通过，原生`fwd_kvcache`为callable，
接口包含`cache_seqlens`、`block_table`和现有causal/window参数；Graph/Stream/Event/profiler API存在。
GPU6实际capability为(8,0)，BF16支持、CUDA可用；Torch CUDA runtime12.8，CXX11 ABI=True。
既有gcc及Triton自带ptxas可执行（12.8.93），未据此宣称本项目kernel已在新环境JIT或运行。
导入/API记录位于本地`analysis/experiments/co_design_kvzap_graph_comparison_20261124_r1/algorithm_preflight/`，
远程位于该服务器kvpress的`analysis/experiments/graph_environment_preflight_20261124_r1/`。

**Verified（依赖边界）／Unknown（新平台实际执行）：** 本轮Graph/Paged六路径不依赖FastKVzip的
`tiny_api_cuda` helper或模型代码，已有kvpress环境具备所需软件接口；完整capture/replay、
动态长度和三Triton更新在新环境下仍须实际验证。该次环境检查结束时尚未同步当前Graph源码及原4k/257输入；后续同步与启动见§30.6。

**Proposed（后续执行规则）：** 同时查两台服务器并在启动前复查目标GPU，使用明确解释器和GPU UUID；
若换到SXM，先同步相同代码/输入、独立记录新环境首次JIT，再完成短/257步正确性及六路径同卡配对。
不复制旧编译缓存充当冷启动，不用node01的Full时间拼接SXM的Sparse时间，不将旧proof环境字段改成新环境。
软件版本/卡型差异保留为实验边界；跨机只比较各自同轮内部结果，不将绝对时间差全归于代码或Graph。

### 30.6 algorithm SXM上的同输入复验与六路径比较（2026-11-24）

**Verified（用户授权与范围）：** 用户授权同步当前代码和原4k/257输入到`algorithm`，
先重新验证正确性，再六路径同卡比较。此工作是相同任务在另一软硬件环境的复验，
不是恢复/改写node01旧结果；两台机器独立保留结果。代码、KVzap选择、生效边界和依赖安装不变，
不接FastKVzip helper，不加载模型，不继续优化GPU实现。

**Verified（启动准备）：** 同时检查两台服务器。`algorithm`的GPU0—3报告为A100-SXM-64GB，
GPU4—7为A100-SXM4-40GB；GPU6/7当次各有40,313MiB空闲、0%利用率且无计算进程。
本轮固定物理GPU6，UUID `GPU-e5ad0498-3fcf-09c3-043d-2cb5aebb5e70`，
程序内`cuda:0`只是可见设备重编号，绝不跨卡拼接六路径样本。node01仍有其他计算进程，未启动第二份实验。

| 对象 | 新位置/约定 |
|---|---|
| 当前源码工作副本 | `/home/myserver/workplace1/zsy/zsy_2/kvpress/`，保留既有`.git`和`.venv`，不删除服务器旧文件 |
| 本轮独立实验根 | 上述项目内`analysis/experiments/phase2/20261124_graph_sxm_r1/` |
| 运行代码 | 本轮根下`code/`，本地当前源码快照；与node01 Graph包共有的134个Python文件内容逐字节相同 |
| 原始输入副本 | 项目内`analysis/experiments/phase2/inputs/kvzap_native_4k_257/attention_inputs.pt`；来源仍为node01原采集文件，不重新生成选择/数据 |
| 解释器 | 项目现有`.venv/bin/python`，Torch2.10.0+cu128/Triton3.6.0/FA2.8.3.post1 |
| 本地启动材料/后续取回目录 | `analysis/experiments/co_design_kvzap_graph_sxm_20261124_r1/` |

**Proposed（显存判断与实际gate）：** 这次是逐层Q/K/V重放，不加载模型权重。
node01已核对的Full池为17,829,888B，Graph初始化快照为17,829,928B，另有输入/框架/FA临时内存；
这些是布局字节账，不能冒充新服务器总显存实测峰值。约1.03GB输入文件主要在CPU加载，
不按文件大小直接推算GPU占用。40GB预计足够，但新平台仍以实际分配及独立峰值检查为准。

**Proposed（已准备的顺序与停止条件）：** 固定UUID并在每阶段检查无其他计算进程且空闲显存≥35,000MiB；
先在本轮独立空Triton cache记录257步容量的首context/JIT，再层17四步正确性，再三层257步完整正确性。
通过后复用现有`memory_sequence`对三层六路径各执行一个无observer的257步峰值窗口，共18个，
检查释放回到allocated基线、字节账与本轮新PASS相同；之后才运行24组交替配对event/wall和原有72个正式峰值窗口，
最后独立进程运行24组profile诊断及原始trace。该显存预检仅复用测量函数，未修改候选数据路径或优化kernel。
任一步错误或阶段启动前检测到目标GPU不再空闲即停止，不自动换卡/降规格/静默回退，不使用node01的旧proof。
测量期间另有GPU状态/进程采样，最终需复核是否出现并发干扰；启动时空闲不能保证整个运行期间独占。
保留GPU型号、实际容量、UUID、驱动、频率和并发进程记录；首次JIT、初始化、staging、Graph构建及同步全部按既有合同记录。

**Verified（同步与启动，非结果）：** 当前源码、独立代码快照和启动器均已同步。
原始输入通过服务器间SCP成功传输（退出码0），落盘大小1,029,028,109B；只清理本轮产生的未完成传输临时文件，源输入及旧结果未改动。
2026-11-24 13:06:49 UTC（北京时间21:06:49）在`algorithm`独立tmux
`kvzap-graph-sxm-1124:gpu6`启动，13:06:55 UTC进入`FIRST_JIT_BEGIN`。
启动记录确认使用上述现有解释器及固定A100-SXM4-40GB；没有安装/升级依赖。
`run/stages.tsv`记录各阶段，`run/launch.log`及各阶段日志记录过程，
`run/pipeline_exit_code`仅在流水线结束时写出；首次JIT、验证、显存预检、bench及profile分别写入独立输出目录。
六路径为`full`、`resident_device`、`full_slot_eager`、`full_slot_graph`、`sparse_slot_eager`、`sparse_slot_graph`。

**启动时状态／后续验收：** 上述启动回执仅确认启动成功，不代表正确性、显存或性能通过；完成后取回复核见§30.7。
两台服务器结果分别保存，任何跨机比较均须保留GPU型号和软件版本差异。

### 30.7 SXM六路径完整结果复核（2026-11-24）

**Verified（执行完成与证据位置）：** 用户通知完成后，只读取回本轮全部输出，未启动新实验、修改候选代码或依赖。
远程流水线于13:15:16 UTC（北京时间21:15:16）结束、退出码0；first_jit、small/full validate、
memory_preflight、bench、profile均完整结束。原始summary、日志、18份Chrome trace已保存到
`analysis/experiments/co_design_kvzap_graph_sxm_20261124_r1/received/`，不覆盖node01档案。
下述计时全部来自这次SXM同卡测量，不与旧PCIe结果拼接。

#### 30.7.1 正确性、环境与计费复核

**Verified（实际数值与生命周期）：** 短验证48次逐步检查及6次无observer终态通过；完整验证9,252次逐步检查及18次无observer终态通过。
各路径call 1—257连续，K/V精确复制、原位置及Attention误差满足原门槛，最终post为515。
三层共3,072条birth→maturity→first-consumed链符合既有边界；KEEP/DROP分别为55/969、616/408、18/1006。
与本地已有node01完整validation逐字段比较，18组路径的逐步checks、完整accounting、无observer终态及三层events均相同。
新服务器独立登记input路径/mtime及环境，没有改写旧proof冒充复验。

**Verified（正式测量）：** 每层24组×6路径，每条路径在每个顺序位置出现4次，4/128/130/257前缀齐全。
从原始样本重新计算总中位数及同一样本减checkpoint 0后的steady中位数，与summary一致。
首次context/JIT在独立进程和空cache内记录，entry为0→2→5→7；后续验证/预热产生第8项，
正式bench/profile三层均8→8，没有计时中新Triton特化。
Full Graph、Sparse Graph和旧Resident首次context＋一步分别约1.808/1.095/0.729s，
包含初始化、必要编译/加载、构图及一步执行，不能解释为纯编译时间。

**Verified（资源边界）：** 493个GPU状态点、228个进程快照均对应固定GPU6 UUID。
每阶段只见本次对应计算PID，未观察到外来计算进程；原有Xorg约4MiB仍在。
全流程采样最高占用741MiB、最低空闲39,586MiB，本次40GB容量充分。
SM频率未锁定，记录中有210/225及1095MHz，memory clock为1215MHz。
采样不能排除极短并发，也没有CPU系统调度记录，不能将后述长尾直接归因于某一种竞争。

**Verified（比较合同）／Unknown（推广）：** 本轮可支持声明合同内的六路径公平比较：单请求、三层、真实4k/257重放、
同卡同环境、同前缀同步、相同KVzap选择/生效边界、同接口Eager/Graph配对。
总账包括初始packing/登记、决定准备、槽分配与staging、Graph预热/capture/reset、KEEP交接、更新、Attention及同步。
共同排除模型、在线predictor、Adapter及原始Q/K/V驻留准备；Device决定来自保存的真实结果，仍是有条件重放。
因此不是完整模型端到端加速，也不能证明在线生产者已接入。event覆盖设备时间线和主机供给造成的空档，不是kernel忙时。

#### 30.7.2 六路径时间与回本

**Verified：** 下表是257步完整账的24组中位数，单位ms，每格为wall/event，包含本样本初始化。

| 路径 | 层0 | 层17 | 层35 |
|---|---:|---:|---:|
| 原Full | 21.790 / 21.792 | 22.250 / 22.251 | 21.944 / 21.945 |
| 旧Resident Device | 42.599 / 42.601 | 44.140 / 44.142 | 42.920 / 42.920 |
| Full固定槽Eager | 34.665 / 34.665 | 35.102 / 35.081 | 34.911 / 34.911 |
| Full固定槽Graph | 16.671 / 16.673 | 16.568 / 16.569 | 16.589 / 16.591 |
| Sparse固定槽Eager | 47.121 / 47.123 | 48.093 / 48.094 | 47.080 / 47.081 |
| Sparse固定槽Graph | 20.906 / 20.908 | 22.367 / 22.369 | 20.556 / 20.557 |

**Verified：** 构建后的steady Decode wall如下，单位ms；逐样本用累计时间减其初始化checkpoint后再统计，
不是两个中位数相减。仍计入Q/K/V staging、KEEP、检查、提交、Attention和公共前缀同步，不是纯replay费用。

| 路径 | 层0 | 层17 | 层35 |
|---|---:|---:|---:|
| 原Full | 21.010 | 21.270 | 21.072 |
| 旧Resident Device | 35.618 | 35.857 | 35.698 |
| Full固定槽Eager | 32.474 | 32.683 | 32.516 |
| Full固定槽Graph | 12.087 | 12.034 | 12.035 |
| Sparse固定槽Eager | 39.960 | 40.230 | 40.032 |
| Sparse固定槽Graph | 10.827 | 12.126 | 10.767 |

**Verified（配对结论）：** 以下比率均先逐组配对再取中位数，三列按层0/17/35排列；小于1代表分子更快。

| 比较 | 257步总wall比率 | 总wall更快配对数 | steady wall比率 | steady更快配对数 |
|---|---|---|---|---|
| Sparse Graph / Sparse同接口Eager | 0.440 / 0.465 / 0.435 | 20/24、21/24、22/24 | 0.271 / 0.301 / 0.269 | 24/24、24/24、24/24 |
| Sparse Graph / 旧Resident Device | 0.487 / 0.509 / 0.479 | 20/24、21/24、22/24 | 0.304 / 0.338 / 0.301 | 24/24、24/24、24/24 |
| Sparse Graph / 原Full | 0.954 / 1.011 / 0.941 | 15/24、7/24、18/24 | 0.516 / 0.572 / 0.508 | 22/24、23/24、24/24 |
| Sparse Graph / Full Graph | 1.238 / 1.344 / 1.231 | 5/24、0/24、6/24 | 0.894 / 1.008 / 0.896 | 22/24、0/24、24/24 |

Graph使Sparse steady相对同接口Eager降低约70%—73%，相对旧Resident降低约66%—70%。
但Full也显著受益，不能把通用Graph收益算成稀疏独有或专用硬件独占贡献。
Sparse Graph相对原Full的257步总中位数在层0/35略快、层17略慢；配对和长尾不支持稳定全面回本。
与同样使用Graph的Full比较，三个层257步总费用均较高；steady只有层0/35约快10.5%，层17基本持平且略慢。

**Verified（初始化与长尾）：** 原Full初始化wall中位数为0.765/0.955/0.836ms；
Full Graph为4.512/4.538/4.555ms，Sparse Graph为10.096/10.229/9.716ms。
Graph构建本身中位数约2.2—2.7ms，Sparse整体初始化还含初始packing/登记等，不能全部称为构图费用。
所有长尾样本保留：例如层0 Full Graph总最大564.727ms，其中初始化530.266ms；
Sparse Graph总最大328.130ms，其中初始化306.191ms。
层17 Full/Sparse Graph总最大389.761/411.200ms，其中初始化371.290/388.870ms；
层35 Sparse Graph总最大180.805ms，其中初始化170.148ms。
非Graph路径也有长尾，例如层0原Full总97.883ms、初始化76.862ms。
构建内部记录显示snapshot/初始输入、预热复位及capture等段均可能变长；目前只能定位长尾主要落在初始化，
不能据此认定是CPU竞争、分配器或驱动中的某一种原因。中位数反映本轮典型费用，不代表尾延迟保证。

**Unknown（更长输出）：** 层0/35有steady优势，提示初始化存在进一步摊薄的可能；层17没有这种每步优势证据。
本轮只实测至257步，容量也按257步声明，不据线性外推宣布更长输出必然回本。

#### 30.7.3 显存与剩余开销

**Verified：** 18个预检及72个正式显存窗口均释放allocated回各自基线，257步accounting与新验证一致。
下表为257步私有allocated峰值／最终私有allocated，单位MiB；排除共同输入驻留，不是完整模型显存。

| 路径 | 层0 | 层17 | 层35 |
|---|---:|---:|---:|
| 原Full | 17.296 / 17.012 | 17.296 / 17.012 | 17.296 / 17.012 |
| 旧Resident Device | 3.504 / 3.314 | 11.676 / 11.439 | 2.775 / 2.680 |
| Full固定槽Eager | 17.309 / 17.024 | 17.309 / 17.024 | 17.309 / 17.024 |
| Full固定槽Graph | 34.321 / 17.025 | 34.321 / 17.025 | 34.321 / 17.025 |
| Sparse固定槽Eager | 3.516 / 3.327 | 11.688 / 11.452 | 2.787 / 2.692 |
| Sparse固定槽Graph | 6.319 / 3.328 | 22.617 / 11.453 | 5.768 / 2.693 |

Sparse Graph最终驻留三层均低于Full；同Graph机制下峰值也均低于Full Graph。
但Graph初始化快照提高峰值，层17 Sparse Graph的22.617MiB高于原Full的17.296MiB，不能笼统称其峰值更省。
正式窗口最大allocated绝对值53.333MiB、reserved绝对值68MiB；reserved是allocator保留，
不等于KV有效数据，也不要求释放allocated后reserved立即归零。上述口径与nvidia-smi全进程占用不同。

**Verified（独立trace观察）：** 三层两个Graph路径各有257次`cudaGraphLaunch`；
每次launch correlation均对应预期的5个GPU kernel：3个局部更新/发布kernel及2个FA kernel，
可与初始化的3次预热区分。Graph降低Host逐kernel提交，不是把5个设备kernel融合成1个。
Full Graph每步另有3次Q/K/V D2D staging，Sparse Graph另有第4次8B KEEP D2D，均在Graph外且计费。
例如层17，257次Graph回放的设备活动时长合计如下，单位ms，仅为该次profiler trace的诊断值：

| 路径 | 更新kernel合计 | FA kernel合计 | Graph外D2D合计 |
|---|---:|---:|---:|
| Full Graph | 1.441 | 7.380 | 2.089 |
| Sparse Graph | 2.448 | 5.652 | 2.572 |

Sparse的FA工作已有减少，但额外局部更新和KEEP交接吃掉部分收益。
同层独立插桩的Sparse Graph Host范围中位数为：Q/K/V staging 7.604ms、ready检查2.283ms、
KEEP提交2.394ms、Graph replay调用2.539ms、post登记0.183ms（各项覆盖257步）。
这些范围包含Python/PyTorch/API提交及可能等待；插桩会改变费用，不能与主计时或GPU活动时长相加，
也不能把Host范围全部当作硬件可消除时间。当前每步staging、KEEP提交、合法顺序检查和初始化仍有明确费用。

**Verified（阶段结论）／Proposed（研究解释）：** 本轮验证了现有GPU机制能大幅缩短相同稀疏任务的执行链，
此前较大的差距确实包含提交和执行组织费用，不能全部归因于必要KV搬运。
经过同机制Full对照后，剩下的是初始化/构建摊销、Graph外输入与KEEP交接、局部更新及Consumer共同决定的较小差距。
这支持继续围绕低开销持续执行分析系统边界；尚不足以确认专用硬件的净性能或成本优势。
本轮复核到此结束，不继续优化、不启动更长Decode、在线模型或RTL实验。

### 30.8 4k输入＋4096步真实Decode：实现与启动（2026-11-24）

**Verified（新授权与目的）：** 用户随后授权实现并在远端执行长输出验证。
本轮固定4096-token原prompt，将真实单token Decode由257步扩到4096步，总历史长度8192。
研究初始化/准备费用的摊销、每步维护与Attention差异是否随输出变化；不是几十万token长上下文实验，
也不预设Sparse必然回本。保留§30.7冻结结果，不继续优化候选GPU路径、改变选择或开发RTL。

**Verified（代码范围）：** `tools/run_kvzap_graph_comparison.py`支持`--steps 4096`，
原4/257行为保留；选点为4/128/130/257/512/1024/2048/4096。
新增`decode_intervals`，对每个原始样本先作相邻同步checkpoint差分，再计算区间wall/event、
真实区间步数分母和同组配对；原累计总账、扣初始化后的steady、构建分项与显存检查保留。
4096步验证还覆盖全部3967个可实际完成成熟并被下一Attention消费的新增位置/head，三层合计95,208条链。
末128条仍受保护，另外1条只完成末post成熟而尚无下一Attention，不虚构N+1以凑完整链。

`tools/run_kvzap_software_loop.py`仍沿用原始真实模型、predictor及DMS post-hook采集，只增加
每256步进度日志和覆盖模型加载/采集的CUDA allocated/reserved峰值记录。
EOS仍只登记、不停止固定步数采集；这是执行轨迹，不是自然长答案或精度测量。
与§30.6源码快照直接比较，DMS/KVzap选择代码、Resident、Graph、Paged及Triton实现共6个文件内容相同。

**Verified（本地检查）：** 功能/采集检查56项通过，其中Graph替身检查新增513步，验证超过旧257范围后的
动态位置、旧Reader顺序、K/V/位置对应及容量边界；使用本地真实Triton和GPU reader替身，不是实际FA性能证据。
另65项CPU计时统计检查通过，覆盖原选点、4096终点、同样本差分、配对及末2048步分母。
已有SXM三层257样本重新计算的steady结果与旧summary逐字段相同；CLI、Python/启动器语法及diff检查通过。
日志在`analysis/experiments/co_design_kvzap_graph_long_decode_20261124_r1/local_regression.log`及`local_timing.log`。

**Verified（材料、环境与资源）：** 已同时检查`algorithm`与`algorithm_new`。
algorithm GPU6/7无计算进程且各40,313MiB空闲，node01八卡均有其他计算进程；本轮仍固定algorithm GPU6，
UUID `GPU-e5ad0498-3fcf-09c3-043d-2cb5aebb5e70`。
模型使用该机已有同一Qwen3-8B snapshot `b968826d9c46dd6066d109eabc6255188de91218`；
原`cached_book__row000000`请求与旧实验predictor原文件通过服务器间SCP复制到本轮`inputs/`，不重新选题/校准。
复用现有kvpress环境：Torch2.10.0+cu128、Transformers5.0.0、Triton3.6.0、FA2.8.3.post1；未安装或升级依赖。
旧node01采集使用Torch2.11.0+cu128/Transformers5.2.0，因此本轮是真实重新采集，
不默认新续写与旧257轨迹逐字节相同。各候选始终共享本轮同一份新输入。

**Proposed（容量与启动gate）：** 8192位置的36层BF16完整KV为1.125GiB，另有约15—16GiB权重、predictor及工作空间；
后端逐层Full池约32MiB，Graph快照另约32MiB。40GB预计足够，模型采集峰值与后端私有峰值分别记录。
原compact格式仍保存逐步累计masked indices，4096步文件可能达20—30GB量级；不为缩小记录改变算法或证据格式。
检查时CPU MemAvailable约102GiB、磁盘空闲约123GB；启动器要求至少70GiB可用RAM、60GiB磁盘，
每阶段启动前确认固定GPU无其他计算进程且空闲至少35,000MiB。运行中保留GPU状态和进程采样，结果仍需事后复核干扰。

**Proposed（流水线与计费）：**

1. 新环境真实4k/4步模型采集；核对原4096-token prompt、request及策略参数，再验证三层六路径实际FA正确性。
2. 通过后采集4096步原始Q/K/V、mask和post-hook；新环境两次采集的前4步tokens/全部frames严格比较。
3. 使用独立空Triton cache记录4096容量首次context/JIT；smoke使用另一cache，不污染首次记录。
4. 对三层六路径完成4096步逐步oracle、sealed cold witness、插桩一致性及无observer终态检查，生成新proof。
5. 18个完整4096步显存预检窗口通过后，再做24组平衡顺序的同卡event/wall测量及144个独立峰值窗口。

所有前缀统一`max_append=4096`，不利用未来mask缩减预留容量；本轮257前缀不能当作旧257容量结果的直接复现。
现有严格proof检查拒绝旧257证明。首次JIT单列，正常样本初始化/packing/登记、决定表准备、Graph构建/复位、
每步staging、KEEP、更新、Attention及同步仍收费。共同模型/predictor/Adapter和输入驻留准备仍不计入后端时间，
采集本身的时间不当作系统加速。只进行bench与已有分项/账本统计，不额外启动4096步全量Profiler。

**Unknown（解释约束）：** 长序列的输入登记、Device replay决定表及容量/快照都会增长，
初始化不是固定约10ms；这些是当前重放准备合同，不能直接视为在线系统必需的O(N)前置成本。
比较将同时报告累计回本、区间每步差异、构建费用、逻辑存储/复制账和长尾，不依据一次交叉点或中位数外推作结论。

**Verified（已启动，非结果）：** 2026-11-24 13:58:01 UTC（北京时间21:58:01）在algorithm独立tmux
`kvzap-graph-long-1124:gpu6`启动。远端根为
`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261124_graph_long_decode_r1/`，
`code/`为本轮运行快照，`inputs/`为原请求/predictor副本，`run/`保存日志/资源/阶段/退出码，
`smoke/`保存短检查，`4096/capture`、`4096/validation`、`4096/benchmark`保存长输入与结果。
任一步失败即停，保留输出，不自动换卡/改选择/放宽数值门槛；启动后等待完成，不反复轮询。
**Verified（启动后的短gate）：** 实际模型4步采集于13:58:35 UTC通过，原prompt及策略核对通过，
三层六路径4步实际FA验证于13:58:57 UTC通过，随后进入`CAPTURE_4096_BEGIN`。
取回摘要核对为144次逐步数值检查及18次无observer终态通过；短模型采集峰值allocated约16.399GiB、
reserved约16.570GiB，这是4步真实采集的峰值，不代替4096步显存验收。
启动检查时长采集已记录到512步；这不是完整长轨迹或性能通过。
短gate摘要取回本地同名实验目录的`received/smoke/`。以上为启动时状态；完整4096步结果随后取回复核，见§30.9。

### 30.9 4k输入＋4096步长Decode完整结果复核（2026-11-25）

**Verified（完成与证据）：** 用户要求查看远程结果后，仅取回并分析已有输出，未启动新实验、修改候选代码或依赖。
algorithm GPU6流水线于2026-11-24 15:22:01 UTC（北京时间23:22:01）退出0；短采集/验证、长采集、首次JIT、
完整验证、显存预检和正式bench均完成。日志、capture摘要、validation、first_jit、memory_preflight和benchmark
已保存在`analysis/experiments/co_design_kvzap_graph_long_decode_20261124_r1/received/`。
约23.94GB的真实`attention_inputs.pt`保留在§30.8远端`4096/capture/`，本轮未重复下载；
完整validation摘要已取回，不只依据PASS字样验收。以下均来自同轮SXM测量，不与旧257步或node01数值拼接。

#### 30.9.1 输入、正确性与测量合同

**Verified（真实输入与边界）：** 原4096-token prompt、请求及threshold=-4/window=128核对通过。
4096步真实贪心续写得到12,291个三层frame；新长采集前4步tokens及全部frame与同环境短采集严格对应。
未遇EOS，但采集策略本身仍是固定长度执行，不代表自然回答长度或质量结果。
Full和Sparse共享原生KVzap轨迹中的Q/K/V；Full读取完整历史，Sparse读取相同真实保留集合，
各自对相应Dense reference检查，不声称两种集合的Attention输出相等，也不是独立Full模型生成轨迹对照。

**Verified（逐项检查）：** 三层六路径普通/插桩共147,456次逐步数值检查及18次无observer终态通过；
call 1—4096连续，K/V精确复制、位置及原始post→下一Attention边界保持，最终post version为8193。
普通/插桩逐项数值检查一致，canonical accounting一致；计时和终点显存账本与正确性proof相同。
95,208条完整birth→maturity→first-consumed链通过；每层均覆盖KEEP/DROP，但并非每个head都有KEEP分支。
最后128条保护记录及1条尚无下一Attention的成熟记录不计入完整链。
Attention仍用既有BF16数值门槛（FA误差不超过同输入PyTorch舍入误差的2倍）；本轮最大绝对误差0.125、
最大error/allowed为1.0。没有放宽门槛，也不能表述为Attention逐位一致或所有误差小于1e-3。

**Verified（计时/首次JIT）：** 每层24组六路径，各路径在每个顺序位置出现4次；
8个前缀为4/128/130/257/512/1024/2048/4096。由原始样本重算累计、初始化、steady、相邻区间与配对统计，均与summary一致。
首次候选构建＋一步在独立空Triton cache内记录：Full Graph约1.775s、Sparse Graph约1.375s、Resident约0.766s，
包含必要JIT/代码加载及构建，不是纯编译时间。cache条目0→2→5→7，正式bench三层均7→7，未发生新特化。
正常样本仍收费新实例初始化、Graph预热/capture/reset；首次JIT并未混入常规计时。

**Verified（公平范围）／Unknown（在线推广）：** 单请求、三层、同卡同环境、相同输入与选择/生效边界、
同容量4096预留及共同前缀同步；Full/Sparse均有相同固定槽接口的Eager/Graph对照，声明合同内比较成立。
完整费用含初始packing/登记、保存决定表的准备、staging、KEEP交接、局部更新、Attention和同步；
共同模型/predictor/Adapter及输入驻留准备不计入。Device决定仍为保存真实选择的条件重放，不是在线predictor。
本轮各前缀都预留/登记4096步，257前缀不是旧257容量实验复现。event含主机供给造成的设备时间线空档，不是纯kernel忙时。

#### 30.9.2 六路径总时间、初始化与回本

**Verified：** 4096步完整账24组中位数，单位ms，每格wall/event，已计本样本初始化。

| 路径 | 层0 | 层17 | 层35 |
|---|---:|---:|---:|
| 原Full | 331.184 / 331.181 | 333.203 / 333.201 | 335.235 / 335.231 |
| 旧Resident Device | 632.073 / 632.063 | 631.019 / 631.012 | 633.409 / 633.398 |
| Full固定槽Eager | 540.160 / 540.156 | 538.140 / 538.132 | 540.897 / 540.894 |
| Full固定槽Graph | 231.717 / 231.715 | 234.971 / 234.972 | 231.878 / 231.877 |
| Sparse固定槽Eager | 699.857 / 699.848 | 694.319 / 694.315 | 701.276 / 701.271 |
| Sparse固定槽Graph | 272.415 / 272.413 | 282.810 / 282.809 | 270.289 / 270.287 |

以下为先同组配对再取中位数的wall比率；小于1表示Sparse Graph更快。

| 对照 | 总费用比率：层0 / 17 / 35 | 更快配对数：层0 / 17 / 35 |
|---|---|---|
| 原Full | 0.8119 / 0.8363 / 0.8054 | 21/24、20/24、19/24 |
| Full Graph | 1.1562 / 1.2070 / 1.1798 | 6/24、5/24、5/24 |
| Sparse同接口Eager | 0.3747 / 0.4082 / 0.3725 | 23/24、24/24、24/24 |

Sparse Graph相对原Full典型总费用降低约16%—19%，但相对同Graph机制的Full仍高约16%—21%，
三层均未达到典型总费用回本；不能把通用Graph收益算成稀疏独有收益。

**Verified（初始化不是常数）：** 原Full初始化wall中位数1.194/1.223/1.311ms；
Full Graph为25.379/24.999/25.461ms，Sparse Graph为64.048/62.656/63.308ms。
Graph构建内部总计中位数只约2.78—3.08ms；逐样本扣除此段后，Full初始化其余约21.9—22.6ms，
Sparse约58.5—61.2ms。源码`ResidentKVExecution.__init__`遍历登记4096组输入视图，Sparse另逐步提取/堆叠/上传
保存的KEEP决定；还包括初始state创建与packing。上述费用已计入，但本轮未对其余项逐项计时，不能把全部归为
Graph、CPU调度或在线系统必需成本。旧257实验约10ms的Sparse初始化不能作为长实验固定常数外推。

**Verified（扣初始化后的配对）：** 对每个样本减其自身checkpoint 0，再做Sparse Graph/Full Graph配对，
4096步steady比率为0.9875/1.1053/0.9938，更快13/24、7/24、13/24。
低保留层0/35接近持平，层17仍慢约10.5%。各路径单独中位数相除会给出更乐观结果，
例如层35为187.890/203.766≈0.922，却不是配对比率0.9938；本报告以配对结论判断相对收益，二者不能混用。

#### 30.9.3 长输出的趋势究竟是什么

**Verified：** Sparse Graph/Full Graph累计总wall配对中位比率如下；三层均未跨到1以下。

| Decode前缀（统一4096容量） | 层0 | 层17 | 层35 |
|---|---:|---:|---:|
| 257 | 1.9744 | 2.0191 | 1.9937 |
| 512 | 1.7320 | 1.7965 | 1.7373 |
| 1024 | 1.4869 | 1.5432 | 1.5175 |
| 2048 | 1.2969 | 1.3538 | 1.3044 |
| 4096 | 1.1562 | 1.2070 | 1.1798 |

**Verified：** 相对差距确实被摊薄，但绝对额外时间没有同步消失。
257→4096前缀的配对差额中位数分别约37.784→37.894ms、37.808→48.328ms、37.538→38.587ms。
不能把比率逐渐靠近1解释为已经存在稳定的每步优势或必然即将回本。

每个原始样本先作相邻checkpoint差分，再同组配对，得到以下Sparse−Full Graph每步wall差，单位µs。
负数表示Sparse更快；不包含初始化，仍包括staging、KEEP、更新、Attention及区间末共同同步。

| Decode区间 | 层0 | 层17 | 层35 |
|---|---:|---:|---:|
| 258—512 | −0.813 | +6.283 | −0.625 |
| 513—1024 | +0.075 | +5.633 | −0.927 |
| 1025—2048 | +0.225 | +5.624 | −1.192 |
| 2049—4096 | −0.148 | +3.521 | −0.416 |

最后2048步的配对比率为0.9965/1.0785/0.9918，仅12/24、8/24、13/24组更快。
在1024/2048/4096三个总费用选点均更快的组数只有3/24、4/24、2/24。
没有观察到跨层、稳定、随输出长度单调扩大的稀疏执行优势；也不据此否定其他输入长度、层、算法或平台的机会。

**Verified（保留长尾）／Unknown（成因）：** 所有样本保留。层0 Full/Sparse Graph最大总wall为508.928/769.424ms，
对应初始化301.091/556.561ms；Sparse该极端样本Graph构建495.250ms，典型构建却只有约2.85ms。
层17 Full/Sparse最大507.268/477.611ms，层35为532.075/468.159ms。
层17另有Sparse Graph样本终点wall比event长3.089ms；多数样本event/wall接近不能掩盖此例。
尚无CPU调度/驱动分项证据解释这些尾部；不能删除长尾、归因外来负载或将其全部当成硬件可消除时间。

#### 30.9.4 显存、资源及剩余问题

**Verified：** 18个完整预检及144个正式显存窗口allocated都释放回公共基线。
4096终点私有allocated峰值／最终私有allocated如下，单位MiB，排除共同输入驻留，不是完整模型显存。

| 路径 | 层0 | 层17 | 层35 |
|---|---:|---:|---:|
| 原Full | 32.355 / 32.008 | 32.355 / 32.008 | 32.355 / 32.008 |
| 旧Resident Device | 18.910 / 18.578 | 27.019 / 26.703 | 18.228 / 17.943 |
| Full固定槽Eager | 32.368 / 32.021 | 32.368 / 32.021 | 32.368 / 32.021 |
| Full固定槽Graph | 64.376 / 32.021 | 64.376 / 32.021 | 64.376 / 32.021 |
| Sparse固定槽Eager | 18.922 / 18.590 | 27.031 / 26.715 | 18.240 / 17.956 |
| Sparse固定槽Graph | 36.959 / 18.591 | 53.193 / 26.716 | 35.643 / 17.957 |

Sparse Graph相对Full Graph峰值和最终驻留都更少，但三个层峰值均高于原Full。
终次Attention的有效记录保留比例约6.78%/36.04%/2.65%；物理pool为未来4096次可能KEEP预留，
不能把逻辑保留比例直接当作物理显存比例。Graph初始化快照另提高峰值。
正式显存窗口最大绝对allocated/reserved为128.376/138MiB（含64MiB公共输入）；reserved不是有效KV容量。

**Verified（40GB卡足够本轮）：** 完整真实模型/predictor采集峰值allocated约16.590GiB、reserved约16.670GiB；
这是模型采集口径，不能与后端私有峰值混算。4,967个GPU状态点和2,287次计算进程采样对应固定GPU6，
观察到的计算PID依次对应本流水线各阶段，未见并行外来计算PID；bench期间采样最高占用671MiB、最低空闲39,656MiB。
SM频率未锁定，全流程210—1410MHz；采样不能排除极短干扰，也没有CPU系统调度trace。
资源充足不等于小幅差异具有跨运行稳定性。完整23.94GB输入及较大CPU内存占用仍属于离线证据成本，不能忽略。

**Verified（工作量）／Unknown（瓶颈分摊）：** 4096次Graph replay计数、每步Q/K/V staging及Sparse的8B KEEP交接均有账本。
既有3个局部更新kernel没有改；DROP仍通过固定128-row/head scratch移动受保护tail。
三层tail stage与tail shift各累计约2.020/1.845/2.134GB逻辑K/V写入，另有原位置及新KV写入；
KEEP不重搬成熟历史。它是有界局部更新，仍然有持续工作，不能将“只读少量保留KV”视为全部费用。
这些是逻辑字节账，不是实测HBM流量或能量。本轮没有4096步Profiler，不能把既有257分项直接代替长序列分项，
也不能由这些字节账断言当前瓶颈已经转成带宽。Graph外staging/KEEP提交、每步检查、局部更新和Consumer
仍共同影响费用，尚不能唯一归因于Host或硬件执行。

**阶段结论：Verified（有界验证完成），Unknown（专用硬件净收益）。** 长输出下，相对普通Full入口已出现典型后端总时间收益；
给Full同样的Graph机制后，Sparse仍未回本，低保留层steady接近持平，高保留层仍有额外每步费用。
本轮证明了相对初始化负担可摊薄，没有证明仅靠继续延长输出即可获得稀疏独有收益。
**Proposed（后续决策依据，不自动执行）：** 先区分随重放长度增长的输入登记/决定表准备与真实在线初始化，
并判断现存输入/KEEP交接、局部维护和Attention之间的净余量；不把条件重放的前置成本全部指派给专用硬件，
也不以重复扩长作为必然回本方案。在线producer、跨请求/上下文推广、HBM/能量及专用引擎成本仍为Unknown。
本轮只完成取回、离线复核与本地记录更新，不继续优化、重跑或进入RTL。

### 30.10 初始化、流式交接与Page管理审查及有界方案（2026-11-25）

**Verified（授权与证据范围）：** 用户要求审查初始化/每步路径，区分重放特有准备、在线必要工作与可避免冗余，
并讨论未知实际输出长度下的输入/KEEP交接及Page管理。本轮只读当前源码、§30.7/30.9结果与原始benchmark摘要，
补充本文设计记录；不修改代码、实验结果或依赖，不启动测试/实验，不替换冻结基线。以下候选均为Proposed，
不把代码审查等同于性能验证。新的审查承接§28，不重新引入已经去除的整tail Tensor重建及旧索引状态。

#### 30.10.1 当前初始化和逐步执行的费用归属

**Verified（源码）：** 主执行入口为`tools/run_kvzap_graph_comparison.py:43–91`，
`ResidentKVExecution`为`kvpress/research/sparse_kv_resident.py:13–148`，
固定槽/构图/执行为`kvpress/research/sparse_kv_graph.py:30–178`。
下表“必要”指必须满足的数据/顺序义务，不表示当前Python调用、复制或kernel划分已经最优。

| 工作 | 当前实际实现与证据 | 分类及审查结论 |
|---|---|---|
| 真实轨迹、完整Snapshot及独立数值oracle | 共同输入准备和observer验证；不是正式逐步热路径 | Verified：离线证据准备，继续保留；已在计时外的工作不能再次算作可省时间 |
| 登记全部未来Q/K/V、检查所有frames | `resident.py:29–46`，要求`len(inputs)==max_append` | Verified：重放特有的长度依赖；在线context不应要求提供全部未来Tensor |
| 提取、stack、上传全部未来KEEP | `resident.py:50–54`，初始化逐call调用`cpu_keep` | Verified：重放生产者准备；真实设备producer尚未接入，不能将其费用简单删去后声称在线加速 |
| 初始最终集合、Packing及pool/scratch分配 | `paged.py:116–218,420–460,666–683` | Verified：建立当前布局的真实费用；容量可依赖资源上限，实际EOS不必预知；初始索引/CPU中间状态的重复准备可另行评估，不能将整个初始化称为冗余 |
| 读取第一步真实输入并构图 | `graph.py:40–42,77–127`，使用U1三次预热、capture及复位 | Verified：当前策略需要第一份输入已就绪；构造context不等于Graph已经可执行 |
| 整池快照及4次恢复 | `graph.py:86–126`，包括cold历史和未使用预留区域 | Verified：当前Graph恢复方式，不是算法必需搬运；Proposed：首轮保持并单列，不同时缩小恢复写集或做跨请求Graph复用 |
| 当前Q/K/V进入稳定槽、KEEP进入8B槽 | `graph.py:51–55,145–147` | Verified：数据ready和epoch正确是必要义务；3次QKV copy及第4次KEEP copy是当前交接方式，未证明可免费消除 |
| call/post、容量及owner stream检查 | `graph.py:132–139`，`resident.py:124–127` | Verified：顺序/归属/资源安全必须保持；固定形状/已注册槽约束可初始化保证，实际当前步与前驱就绪必须逐步满足 |
| DROP局部移动、新KV追加、长度发布 | `paged_triton.py:13–80`，固定三个kernel | Verified：当前局部算法；新数据与一致长度是必要输出，移动128行是连续tail布局选择，不是KVzap必须规定的实现 |
| Attention及输入/输出槽复用 | `graph.py:71–75,143–158` | Verified：既有Consumer读取一致状态；输出仍被下一replay复用，真实下游Reader必须在覆盖前读完 |
| 每步post及完整CPU集合引用 | `graph_comparison.py:76–79` | Verified：目前更新version和Tensor引用，没有每步复制完整Snapshot；不能将该引用赋值描述为大规模数据冗余 |
| 位置/KEEP回读、cold witness、终点账本 | observer分支`graph_comparison.py:81–91`；`resident.py:129–142`；`measure_sequences`终点accounting | Verified：检查/计时外操作，当前正常执行没有这些逐步GPU回读，不能再次认领“取消回读”的收益 |

**Verified（解释）：** 当前约63ms的Sparse初始化混合重放登记、决定准备、真实初始Packing/分配与Graph建立。
其中Graph内部典型约3ms，其他项尚未逐项计时；不宣称其余约60ms都可消除。将全部决定预提取改成逐步CPU提取/H2D，
可能只把初始化搬到每步，并改变原D合同的生产者位置；将`copy_`移到driver也不会自动减少工作。
§30.9未做长序列Profiler，因此本审查不重新分配4096步的实际耗时占比。

#### 30.10.2 未知实际输出长度下的最小输入与KEEP合同

**Proposed（唯一主调整）：** 解除执行器对完整未来轨迹的依赖，形成单请求、单owner stream的流式后端入口。
保持KVzap最终选择和native post-hook边界、P256/W128、现有三个更新kernel、固定页布局及FA Consumer。
本轮方案不以新的保留数量预算替代KVzap，也不增加任意REPLACE语义。

明确区分三个量：初始上下文长度`L`、声明的最大Decode步数/资源预算`B`、实际结束长度`N≤B`。
**B可以预先知道，N可以未知；B不是稀疏保留数量预算。** 当前`max_append`同时绑定输入数、执行上限和页预留；
候选应解除输入数绑定，首轮仍按初始集合＋B的最坏KEEP情况预留容量。初始化资源/快照可以随B增长，
但不再扫描N份未来输入或要求提前获得未来KEEP。达到B仍需继续时明确返回容量边界，不覆盖旧数据、改变选择或静默扩容。

| 接口对象 | 最小内容与职责 |
|---|---|
| 请求context | 初始post状态/Backing、L、B、H/D/dtype/Q布局/scale、owner stream；稳定输入槽与cache状态；不接收`layer["steps"]`或完整决定表 |
| 当前步输入 | 当前Q、新K/V的ready视图或已填稳定槽；call index、前驱post版本、当前可生效的最终KEEP bool[H]；无需每步完整历史Snapshot |
| KEEP生产者 | 原算法前端提供最终成熟决定；后端不接收score、不重新阈值化。保存轨迹的feeder只是测试生产者，真实predictor接入仍Unknown |
| 完成/停止 | 同stream提交顺序保证数据、计数和Attention依赖；Host的post version更新不是GPU完成；EOS/结束由调用方逐步通知，Reader排空后回收 |

**Verified（原边界）／Proposed（流式保持）：** 初始pool已经落实prefill后的post选择。
U1只追加原位置L，KEEP为全true，没有前驱Decode成熟删除；U(t≥2)追加位置`L+t−1`，
落实post(t−1)对原位置`L+t−130`的成熟最终决定。Attention(t)随后读取该集合，post(t)只提供给U(t+1)。
依据为`resident.py:65–72,129–133`、`paged.py:35–74`及`dms_press.py:95–122`；有前端transform时必须使用其后的最终决定。
不得把新生预测或本次post提前用于本次Attention；不得在末步后虚构N+1整理。

**Proposed（首版时序）：**

1. 依据prefill初态和固定输入规格建立资源context，不读取未来帧。
2. 第一次当前输入真正ready后，才使用真实U1建立Graph并恢复初态，再正式执行U1。零步结束无需构图；
   延迟构图仍计入首次执行和完整总账，不能因从“初始化”挪到“首步”就宣布省掉费用。
3. 之后每次只交接当前Q/K/V及前驱post的KEEP；写槽→局部更新→发布长度→Attention→post登记保持现有顺序。
4. 同一stream下输入可在旧读者之后排队覆盖，不要求每步Host同步；其他stream或异步生产者暂不支持。
   KEEP须保持到更新读完，Q须保持到Attention读完，输出须供下游读完后才能复用。
5. 结束时保留末post逻辑状态，排空已提交设备工作与输入/输出Reader后回收；退出排空单列，不冒充此前已测请求退出成本。

**Proposed（有意保留的变量）：** 第一版继续实际执行Q/K/V staging和当前KEEP交接，不同时取消copy、改变tail、融合kernel、
改Attention或实现动态页池。稳定后端槽的shape/dtype/owner/非别名关系一次登记；feeder若接收任意外部Tensor，
仍需保证当前来源合法，不能凭原轨迹通过而无条件省略检查。producer直接写入稳定槽仅登记为条件能力；
是否可由真实Q/K/V或predictor生产者完成、是否增加同步或输出布局成本，均为Unknown。
这次调整首先验证“后端不依赖未来输出”，不预设它会让每步更快或让Sparse回本。

#### 30.10.3 当前Page管理与PagedAttention的关系

**Verified（外部原始说明）：** PagedAttention用block table将逻辑KV块映射到可不连续的物理块；
vLLM在此基础上按需分配物理块并管理共享/回收。分页读取机制与完整系统页分配职责需要区分。
来源为[作者项目说明](https://vllm-project.github.io/2023/06/20/vllm.html)和
[原论文](https://arxiv.org/abs/2309.06180)。本项目借鉴按页组织、逻辑/物理映射及页式Consumer思想，
实际消费端为FlashAttention kvcache Paged接口，没有复用vLLM的完整Page Manager或PagedAttention kernel。

**Verified（本地代码）：** 当前以KV head作为伪序列，每个head拥有独立长度；K/V池为`[num_pages,256,1,D]`。
`paged.py:135–140`按`ceil((initial_selected_count[h]+B)/256)`一次性为每head预留连续区域，
`paged.py:164–192`一次生成全部预留页ID的block table。
Attention通过该表读KV（`graph.py:71–74`），writer却用`row_bases_cuda + compact_rank`访问
（`paged.py:439`，`paged_triton.py:18–24,37–55`），没有查询页表。
因此当前是**每head连续预留、用分页接口消费的有界布局**；不能只改block table就接任意物理页池，否则读写地址会不一致。

**Verified（每步管理）：** 已封cold页不撤销、不搬移；KEEP只追加，DROP只移动其后128条再追加。
封页只调整cold/tail/length计数，没有申请新页、全页复制或全表重建；页早已预留。
初始tail为128—383条，后续稳态为129—384条；多出的1条来自native post下一步才物理生效的边界，
不是把W128改成W129。两个搬运kernel的网格固定，commit只更新每head的少量计数。
于是当前逐步页控制为O(H)、DROP数据工作有O(H·128·D)上界，不随历史页数作O(P)全表扫描；
这是源码工作量结论，不是保证实测时间完全不变。

| 长度增长涉及的费用 | 当前趋势与证据范围 |
|---|---|
| 逐步cold/tail计数、封页 | Verified：固定head数量下局部有界，不遍历所有历史页 |
| 已分配页池、position sidecar、初始表、Graph快照 | Verified：随声明预算B和初始保留数增长，当前没有按需共享预留页 |
| 整段输入登记和KEEP表 | Verified：当前随重放长度增长；属于拟解除的未来轨迹依赖，不是页分配操作 |
| Attention页访问 | Verified：成熟KEEP可以累积，有效读页可能增多；属于消费工作，不应全部叫软件Page管理 |
| 动态分配、补页、跨head余量共享、释放 | Unknown：当前没有实现/测量，不能据静态预留结果宣布这些费用很小 |

**Verified（4096末次Attention的页利用率，§30.9原accounting）：**

| 层 | 已分配页 | 活跃页 | 有效记录 | 有效记录/全部预留槽 | 有效记录/活跃页槽 |
|---|---:|---:|---:|---:|---:|
| 0 | 142 | 20 | 4444 | 12.22% | 86.80% |
| 17 | 206 | 95 | 23618 | 44.79% | 97.11% |
| 35 | 137 | 11 | 1739 | 4.96% | 61.75% |

这是“最坏KEEP预留”与实际有效集合的差距，另有每head末页碎片；不是发现了每步扫描很多页。
例如层35有效KV约0.849MiB，KV池仍为17.125MiB。
**Proposed（判断）：** 当前管理适合单请求、有明确容量上限的功能/性能对照，热路径局部性合理；
尚不能代表成熟的在线容量管理，稀疏率没有全部兑现为物理容量收益。

#### 30.10.4 一次有界调整的对照、计费与验收

**Proposed（实现范围，尚未授权执行）：** 后续只调整Resident/Graph的context绑定及当前步接口，
现有测量入口增加对应流式feeder和费用分栏；尽量复用现有函数，不新增完整调度器。
冻结类/模式和历史结果保持，首轮不动`dms_press.py`、`kvzap_press.py`、页布局、三个Triton kernel及FA入口。
最小同轮对照为Frozen Full Graph、Frozen Sparse Graph、Streaming Full Graph、Streaming Sparse Graph四条；
旧六路径原结果继续保留，不强制重做所有旧Eager机制探索。

**Proposed（不能通过转移费用制造收益）：**

- 单列离线轨迹解析/oracle与feeder的KEEP提取、组织、上传。当前ready输入之后的后端费用和包含feeder交接的完整重放费用同时报告。
- 原路径收费而新路径搬到feeder的工作，仍进入完整可比账；若输入供给合同不一致，标记为条件性诊断，不宣布同合同加速。
  首轮保留现有设备决定重放作为feeder可行方式；该表可由测试driver持有，但后端不得绑定整表，表准备费用仍登记。
  它不证明在线producer免费；若改成逐步CPU提取/H2D，应独立标记输入合同变化。
- Full/Sparse使用相同B、QKV交接和提交条件；Full无需承担稀疏特有KEEP，也不能只给Sparse免费预填槽。
- 初始Packing/分配、首次输入后的Graph构建/恢复、每步copy/提交/更新/Attention及共同前缀同步均保留。
  首次JIT单列；退出Reader排空单列；不把其从steady移动到其他阶段当净收益。
- 初始化按资源建立、输入登记、KEEP准备、Graph快照/预热/capture/reset分项；正常wall/event与诊断分开，
  原始配对样本、长尾、峰值与释放检查保留，Host/API/device跨度不相加冒充总时间。

**Proposed（验收清单）：**

1. 固定B而由调用方在不同实际N提前停止，context构造不访问未来frames/完整决定表，输入交接状态不随已生成步数保存整段历史；
   初始资源与Graph快照仍允许依赖B。测试driver知道完整轨迹不等于runtime知道未来。
2. U1、U2、128/129/130边界、KEEP/DROP、封页、cold不变、同mask K/V/位置及FA数值都符合原oracle；
   保留无observer终态，验证回读不进入热路径。
3. 过期/跳步决定、非法槽复用或超容量不能形成错误可见状态；当前数据ready和前驱epoch合法，末post不提前消费；
   覆盖零步/早停/恰达B及拒绝B+1，回收前排空Reader。不扩为多stream、取消和多请求测试框架。
4. 构图仍使用合法当前首步并恢复初态；延迟构图与退出排空收费明确，输入/输出槽覆盖符合下游消费顺序。
5. 先完成小规模正确性再考虑复用现有257/4096真实输入测量，不需要新模型采集；固定B比较各N，
   若单独改变B，要标明容量因素。所有旧收费工作保留或能在新费用栏找到。
6. 一版功能及同轮比较完成即停止，允许结果无加速。验收目标是流式合同与成本归属闭合，不以Sparse必须胜Full为通过条件。

#### 30.10.5 Page管理后续边界与关键Unknown

**Proposed（后置系统任务）：** 如需兑现容量收益，后续再单独研究按需补页及共享物理页池。
新增分配应围绕可用页耗尽/页边界事件处理，避免每token扫描全部页；这只是设计目标，不能当作已测O(1)延迟。
当前writer必须改为与Consumer一致的页表寻址，同时处理页表发布、容量不足、固定Graph地址/形状及Reader排空后的回收。
扩容导致pool地址改变可能要求重建Graph；只增加allocator或只改block table都不足以完成接入。
成熟KEEP不撤销可避免成熟记录重打包，但不会自动解决资源分配和跨请求共享。
这项工作不并入本次输入/KEEP接口调整，也不恢复旧Route-A全局Journal/生命周期硬件体系。

**Unknown：** 真实producer将Q/K/V和最终KEEP写入稳定槽的可行性与成本；跨stream可见性；
在线前端成熟状态的计费；减少整池Graph恢复是否安全且有实益；动态页分配/回收及地址稳定性；
未来长度/并发下的Attention访问效率；去掉重放特有依赖后是否存在足够净时间余量。
这些Unknown不改变已验证的选择和局部更新规则，也不构成已确认的专用硬件收益。

**后续记录入口（2026-11-25）：** 用户随后授权实现上述流式入口并做小规模正确性验证。
后续工作转入[流式执行与系统协同后续研究](02_streaming_execution_and_system_followup.md)，
本报告保留原设计、审查与冻结结果，不继续堆叠实现日志。
