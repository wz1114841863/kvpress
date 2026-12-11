# KVzap 系统层研究收敛与统一时间线审查

更新：2026-12-10；最初完整请求观测于2026-12-01执行。

**r33已完成复核，首批四配置按r32+r33补齐（2026-12-10），见§22.18。** 18:33:45退出0，9阶段、14次新请求及监视器正常，无新增数值差异。36层16K采用r32前五组+r33第六组，Sparse Decode慢13.820%、完整请求慢15.074%，均0/6回本；独立显存测得总allocated减少1315.675MiB，KV池减少63.084%。原失败组仍保留并排除；不同来源明确登记，不扩展配置或启动新实验。

**r32已审查，属于部分完成（2026-12-10），见§22.16。** GPU1前三个配置的普通O和显存测量完整；3层4K、36层4K、3层16K完整请求分别慢2.209%、17.781%、1.437%。36层16K六组计时已落盘，但末组请求外终态检查期间出现资源观测缺口，17:10:19退出1，独立显存及最终汇总未执行；末组不改判通过。没有新数值差异类型，8组同路径reset终态彼此及r31对应无oracle结果exact。已分配显存减少不等于延迟收益；不追加实验。

**r31扩展矩阵已完成并复核（2026-12-10），见§22.13。** 六个新配置、12次validate和24次无oracle重置均执行完成，监视器正常。三层4K、三层16K、36层16K全部原检查通过；18/36层短Full终态差异、36层4K的旧Full Attention样本超限及Sparse生成分歧按授权记录。没有新性能结果，根因仍未普遍归因于库。

**最新结果：r30九层Y参考与完整重置通过，18层首次Full无oracle请求出现第72个生成token分歧，14:30:25退出1，见§22.11。** 监视器正常，扩展矩阵尚未完成；36层及本轮长输入阶段未执行。原X/Y记录和门槛保留，未启动新实验。

**最新结果：r29第一阶段诊断于2026-12-10 13:08:35正常收尾，四次请求仍被r28原终态门槛拒绝，见§22.9。** A1/A2带oracle与B1/B2无oracle实际终态全部相同，且与r28失败请求、r26 GPU3已通过的九层Full参考逐值一致；本轮没有复现A/B彼此不同。因A未匹配r28参考，局部观测按预设条件未启动，没有首算子或历史行时间序列。监视器正常STOPPED；原门槛与失败记录保持，不启动新实验。

**最新结果：r28于2026-12-10 11:43:12在GPU4因新的无oracle终态一致性失败停止，扩展功能验证未完成，见§22.7。** 三层短配置全部通过；九层短Full/fixed数值验证通过，但第一次Full无oracle请求的终态logits/KV/Attention不再与自身参考逐值一致。监视器正常STOPPED、无采样冲突或gap。36层4K尚未运行，r27已登记例外触发0次；不能称该例外的完整模型验证已通过。原门槛和失败证据保留，未启动新实验。

**最新结果：r27 GPU4异卡复现与保存输入诊断已完成，详见§22.4。** 模型仍在原数值门槛下拒绝；已捕获Layer34/U251的实际张量。默认直接FA、Attention-only Graph与varlen逐位复现失败输出，num_splits=1单点对照通过；未修复生产路径、未放宽门槛或启动新实验。

**后续离线定位见§22.5：** 源码与已安装二进制Host分派表明本次Full的num_splits=1会切换Kernel家族；默认分片路径的BF16中间权重转换能在CPU数学重建中产生跨舍入边界的误差。但CPU重建尚未解释单分片CUDA输出，指令级原因仍未闭合；研究验证受阻，生成质量影响未测。

当前研究推进收敛为：在已完成旧制品审查的基础上，建立Full与fixed post完整请求的O/Trace观测，再重建执行依赖与生命周期期限，形成资源和延迟双账本，据此判断哪些系统机制值得继续研究。

**下一阶段工作目的、研究内容与预期成果统一见§9，观测代码实现与验证见§10，远端启动记录见§11，本轮完成审查与分析见§12。** §8保留旧制品审查。当前已取得一次完整请求O/Trace观测并核对原始制品；功能和运行制品一致，Trace扰动及Host条件差异显著，普通请求的完整因果成本账本尚未闭合。

本记录承接 Drive [《KVZap 系统层面研究收敛与 Codex 下一步工作说明（2026-12-01）》](https://docs.google.com/document/d/1V86YGGNZumNaSdBhCiIKNBIppaz1w62b4JV39kpyxWk/edit)，并结合本地[算法抽象与系统需求](01_algorithm_abstraction_and_system_requirements.md)和[流式执行与系统协同报告](02_streaming_execution_and_system_followup.md)记录研究方向及下一项审查合同。实验事实仍以本地原始制品、运行源码和对应正式报告为准。

**当前完成范围：旧制品可行性审查、观测代码及局部验证、新采集及§12结果审查已完成。四份连续Trace的模型范围与Graph内部活动已有证据；两份bench时钟校验通过，一份Full check全局偏移校验未通过。不能将活动完整关联等同绝对无丢失，也不能将阶段差额或Trace资源时长当作普通请求因果归因。**

## 1. 系统层面的研究问题

针对一次性最终裁剪、逐 KV head 独立变长的预测驱动稀疏 KV，怎样协同组织选择、存储、增量更新、生产者交接与 Attention 消费，以较低的必要管理成本，将逻辑压缩转化为真实系统收益？

需要分别识别四件事：算法和正确执行必须完成的工作量、当前软件实现为此付出的成本、这些成本实际暴露在请求关键路径上的时间，以及稀疏 Attention 在相同条件下减少的消费工作。一个 Host 窗口较大，既不证明它全部可以删除，也不证明等量时间都阻塞后续模型。

系统软件和有限专用硬件都是候选手段。硬件贡献须相对合理、公平的 GPU 对照证明独立增量；GPU 当前未回本也不能直接推出专用硬件必要。研究范围仍不扩展为完整 LLM Serving、HBM 控制器或全套 Attention 硬件。

Phase I 的 Route-A、R1—R6、H1—H4保留为历史证据。旧接口承担的目录、状态和控制成本不成为当前设计的必然下界，旧离线周期模型也不能直接给出当前真实 GPU 路径的回本点。

## 2. 算法范围与共同职责

共同保存合同继续限定为：记录可以处于保护或待决状态；首次成熟后形成最终 KEEP/DROP；成熟 KEEP 不撤销，DROP 不复活。保护项首次成熟 DROP 可以使可见集合减少。后端接收实际选择，不重新执行阈值、排序或预算裁剪。

KVzap 是先行验证实例。当前 MLP、阈值−4、W128、BF16、Hkv8、D128均为实例参数，不是系统抽象的固定常数。FastKVzip-derived 复用官方 Gate、采用共同保存策略，官方 fixed-budget 仍只作对照；derived 的质量与实际 Adapter 接管分别需要其自身证据，不能由 KVzap 运行通过或保留更多 KV 推出。

Phase 1 的四个逻辑对象继续作为 **Proposed** 职责划分：

| 对象 | 负责表达什么 |
| --- | --- |
| `SparseKVStateDescriptor` | 最终选择集合、保护状态、身份、原位置与生效语义 |
| `KVBackingView` | 数据绑定、物理表示、就绪依赖和存活责任 |
| `PackingTask` | 按已经确定的选择组织或搬运数据 |
| `AttentionReadPlan` | 当前 query 实际读取的集合、来源、长度与依赖 |

它们不要求每步建立四套目录，也不是冻结硬件 ABI。记录身份、原始位置、压缩后 rank 和物理槽位继续分开；算法专属的评分、tie、保护策略及决策批次不由共同 Runtime 重新解释。

## 3. 生命周期分析已经回答什么

Drive 说明中的 Phase A/B 是本次讨论的分析划分，与历史 Phase I、新 Phase 1/2，以及 A 固定出口、C 槽复用的实现名称分别理解。

### 3.1 语义依赖与物理安全依赖

**Verified（当前 KVzap 合同与源码）：** 当前分数为 `s_t=f(H_t)`；W128 下本步成熟决定读取 `s_(t−128)`。本步 `post(t)` 只影响下一步 `U(t+1)`，当前 Attention 不消费本步新分数或尚未发布的成熟决定。

算法数据依赖之外还要保留物理约束：分数环旧槽先读后覆盖，DROP 缓冲须在前驱消费后才能复用，当前 QKV 写入先于本次 Attention，Graph 输出及源 Tensor 在 Reader 完成前保持有效。逻辑独立不能直接换成零成本拆分、任意并行或已隐藏的执行时间。

### 3.2 Phase B 的证据状态

| 分析项 | 已有认识 | 仍未建立 |
| --- | --- | --- |
| B1：必要工作 | Predictor、分数状态、成熟决定、发布、当前 KV 生产/写入和 Reader 安全等义务已识别 | 绝对 GPU 时间下界；必要工作量不能直接换算为微秒 |
| B2：消费收益 | 指定运行中已有逻辑 KV 减少、Attention/Graph 活动减少和长输出重放的稳态收益 | 完整 DRAM/L2 计数、当前真实生产者长输出回本及跨平台统一比例 |
| B3.1：共同执行合同 | 算法选择与 Runtime 职责已分析，合同仍为 Proposed | FastKVzip-derived 通用 Adapter 的运行验收 |
| B3.2：执行结构 | 当前 Host/GPU/Graph/Attention 链及语义、安全依赖已梳理 | 完整在线请求的非重叠定量关键路径归因 |
| B3.3：计时证据 | 已认识父子窗口、event 跨度、活动漏记与插桩扰动的限制；本次原始制品审查见§8 | 历史片段可对齐，但当前完整请求的连续关键路径仍不能恢复 |

因此，“已有证据的解释已经收束”与“完整关键路径因果归因已经闭合”是两个不同状态，后者继续为 **Unknown**。

## 4. 当前应讨论的三个系统问题

| 问题 | 需要判别的关系 | 当前不能预设的结论 |
| --- | --- | --- |
| 时间尺度与回本 | 初始化、逐步暴露增量、Attention 毛收益和完整请求累计费用之间的关系 | 输出变长就一定回本，或当前耗时已经是算法下界 |
| 生命周期执行约束 | 评分产生、成熟决定、生效消费与物理复用是否可以低成本解耦 | 增加 stream 即可隐藏评分，或单 Host 线程必然使 GPU 串行 |
| 自适应保留与物理容量 | 逐 head 变长需求与静态预留之间的错配，以及动态管理的完整成本 | 动态 Page Pool 已经存在、已是当前延迟差距原因或未来没有开销 |

仍需研究者决定主贡献优先聚焦时间回本还是容量兑现。延迟、物理字节、焦耳、吞吐分别保留，不能未经验证合成单一收益。另一个待检验判断是：一次最终裁剪的生命周期性质能否支持低成本增量执行组织；它需要可证伪的执行和收益条件。

## 5. 既有结果对系统判断的约束

以下为正式报告已有结果的摘录，不新增测量，不跨轮拼接预算：

| 证据位置 | Verified 结果及适用范围 | 解释限制 |
| --- | --- | --- |
| 后续报告§26.7 | 当轮选择相关已测组件合计平均减少145.050ms | 仍含当时原生 mask 支撑和影子执行合同，不是当前单路完整请求加速 |
| §31.6—31.10 | 三层原生 Prefill 历史引用释放48MiB；Decode allocated 峰值约下降51MiB | 释放发生在 Prefill 后，该所有权变更未降低此前已经形成的请求峰值 |
| §32.11 | 对称外层诊断的前端 Host 平均减少58.250µs/层/后续步，6/6组下降 | 属于该轮诊断窗口，不能累计当成普通请求关键路径节省 |
| §32.13 | H 模式前端201.004→140.586µs；普通新 Sparse 请求相对旧版均值少93.631ms，但仅3/6组更快、区间跨零 | 该轮 Host 差为60.418µs，与§32.11来自不同运行；普通稳定净改善未确认 |
| §33.7 | Full/fixed/pre_serial/pre_aux请求均值8483.872/8649.649/8669.962/8717.724ms；三种Sparse均0/6组回本 | 常驻模型、预热后的4K/257步、三层接管合同；不与旧冷进程混算 |

当前真实 GPU QKV与评分、三层 Attention 输出接管及后端持有历史均已有有界证据，其余33层仍为原生 Full。旧128行后缀搬移、40余个通用 Tensor 更新 kernel、未来 QKV/KEEP 预登记和三层完整原生历史副本不能继续作为当前主要未解决工作。

保留 fixed post 作为当前 Sparse 对照。辅助评分功能已接通，但当前方案未取得普通净收益。事件跨度交叠、评分在 post 前完成及额外资源驻留，尚不能独立回答有效隐藏比例或精确竞争原因。Full/Sparse 自由生成轨迹不同，同输入数值门槛通过不能扩展为任务质量等价。

## 6. 现有 trace 统一时间线可行性审查合同

### 6.1 审查目标与输入

本次只读审查回答：现有原始 trace 能否支持判断“前端必要工作有多少实际暴露在关键路径上，Attention 收益有多少被管理和交接抵消”？先确定可恢复的证据范围；不足时指出具体断点，再提出必要的最小补测。

入口为后续报告§16、§22—§28、§30—§33及对应原始制品。优先关注§24/§26前端归因、§31 Cache 所有权、§32.8/§32.11/§32.13普通及O/E/H比较、§33四路评分比较。原始 trace、summary、`stages.tsv`、日志、源码快照、入口和复核脚本共同确定运行合同，报告摘要只用于导航。

每份记录须识别来源轮次、机器、GPU UUID及SXM/PCIe型号、软件版本、执行路径、普通/诊断/Profile模式、选点与采样覆盖。来自不同进程、轮次、设备、环境或计费合同的数字，不能拼成一条实测时间线。

### 6.2 需要查明的字段与覆盖

逐份检查 CPU 线程及调用范围、CUDA Runtime/Driver API、context、stream ID、correlation ID、GPU kernel/memcpy活动、CUDA event、NVTX或其他范围标记、同步/等待，以及时间戳的单位、时钟来源和对齐条件。字段存在不等于关联完整；缺少时钟映射时，只能做可支持的局部相对分析。

逐阶段覆盖 QKV、供给、Graph replay、KV update、Attention、Predictor、Mature/DROP、post/commit和Reader drain。正式报告已登记的历史缺口应作为核查重点：

- §16.9：部分post kernel、短copy及D2D活动未完整捕获；代码提交了操作，缺失不能按零计算。
- §26.5：新版U257的MLP trace缺少首层GEMV，部分短fill和库内复制也有发射数与捕获数不一致。
- §33.7：评分诊断记录的是事件跨度，不能直接替代kernel activity或普通路径的并发证据。

这些限制分别属于原有运行，不能未经逐份核对就推广为所有新trace都有同样缺失或已经补齐。

### 6.3 既有制品审查的六项交付

| 交付物 | 需要给出的结果 |
| --- | --- |
| 原始制品清单 | 路径、来源、硬件/环境、执行合同、覆盖、字段、缺失及可信范围 |
| Schema与时间戳对齐结论 | Host/GPU能否共用时间轴；不满足时列明仍可做的相对分析 |
| 统一时间线图 | 展示选定层单步及跨步活动；普通执行无法支持时，明确仅为诊断/Profile时间线，不伪造普通路径 |
| 关键路径归因表 | 各工作对应的Host span、GPU活动、等待、前驱、重叠机会、消费者阻塞与缺失；无法归属者保留Unknown |
| 缺口与最小补测建议 | 每项仅针对改变研究判断所需的缺口，说明问题、工具/字段、必要性及是否需新实验 |
| 给研究者的结论 | 现有记录能否回答暴露时间与收益抵消问题；不能时指出精确证据断点 |

六项审查结果集中在§8。没有足够原始观测时，明确报告不能恢复普通时间线；不以诊断图替代该项缺失。

### 6.4 时间线分析与计费规则

Host API与GPU活动应依原始进程/线程、context、stream和correlation等关联，不凭kernel名称或摘要均值猜配。时间线须区分Host调用、设备排队、kernel执行、event跨度、stream wait、同步和末端drain。

将活动映射到生命周期依赖，区分必须满足的前驱、当前实现顺序和物理复用保护。是否阻塞下一Attention或请求结束须有依赖和时间依据，不能仅凭活动重叠、同stream顺序或Host窗口大小确定。

父子窗口和嵌套范围先确定包含关系，再在同一可对齐时间域中分析不重叠区间或区间并集。Host wall、CUDA event和kernel activity不能简单相加，`wall−event`不能当作纯CPU时间；活动缺失继续标为Unknown，不能用汇总平均数补出未经观测的起止点。

每个结论均标注Verified/Proposed/Unknown，并关联原始文件及事件索引或已有复核代码位置。诊断/Profile只支持其自身运行条件，不能把插桩下的收益、并发或空隙直接写成普通执行结果。普通O总账仍是系统净收益依据。

## 7. 审查之后的决策门

若现有记录足够，先提交离线时间线和关键路径账本，不补实验。若只缺少关键字段，先提出最小、对称、可复核的补测合同，说明将消除哪个Unknown以及为什么会改变研究判断，再由用户决定是否执行。

若Host/GPU时钟无法对齐或关键活动不可恢复，就明确记录无法恢复的部分，保留可成立的局部结论。完整关键路径仍为Unknown，不用不同轮次摘要拼出因果归因。

只有证据明确指出某项工作实际阻塞关键消费者后，再讨论对应系统机制。当前不继续无明确系统假设的kernel、hook、stream或Page局部优化，不运行新模型/GPU/RTL，不开展长度扫描或切换验证平台；生产代码、计时入口、依赖、冻结基线与历史制品保持原状。

2026-12-01用户随后授权开展上述审查；本地离线结果见下节。补测尚未执行。

## 8. 原始制品与统一时间线可行性审查结果

### 8.1 结论与覆盖范围

**Verified：现有证据可以恢复历史诊断运行中的局部 Host/GPU 时间线，以及当前普通请求的阶段费用账本。不能恢复当前 fixed post 路径从模型生产、增量更新、Attention、选择发布到后续网络的完整连续活动时间线，也不能定量关闭其普通执行关键路径归因。**

问题不只是文档分散。保存的数据粒度有两处实际断点：历史活动 trace 按服务片段反复启停，覆盖不连续，部分活动漏记；后来的真实单路诊断仅保存时长，起止时间戳在摘要生成前被丢弃，且未导出相应活动 trace。把旧片段补进新账本也不可行，因为执行合同已改变。

本次读取后续报告§16、§22—§28、§30—§33指向的18个本地目录，解析539份请求摘要和1737份原始 Chrome/Kineto trace，未改写原始文件。其中1710份trace来自Profile、27份来自validate；没有来自普通bench的活动trace。这些数量是制品数，不是独立请求或独立性能样本数。

输出位于[离线审查目录](../experiments/co_design_kvzap_timeline_review_20261201_r1/)：

- [逐份trace清单](../experiments/co_design_kvzap_timeline_review_20261201_r1/trace_inventory.csv)：1737行，包含原文件、所属summary、运行模式、轮次/层/call、trace ID、PID、context/stream、GPU UUID、软件与执行合同、时钟、活动数及关联覆盖。
- [结构化审查结果](../experiments/co_design_kvzap_timeline_review_20261201_r1/review_summary.json)：各目录的摘要清单、覆盖计数、当前普通阶段账和选定原始事件索引。
- [离线解析与绘图入口](../experiments/co_design_kvzap_timeline_review_20261201_r1/review_existing_traces.py)：只读取已有JSON/CSV，不导入项目模块、Torch、模型或测试入口。

### 8.2 原始制品盘点与运行身份

下表路径均位于`analysis/experiments/`；摘要数包含功能、首次JIT、预热、普通、诊断和显存等不同入口，不能按`action=bench`一项直接计算普通样本数。

| 报告位置 | 实验目录 | 摘要数 | 原始活动trace数 | 可恢复的时间信息 |
| --- | --- | ---: | ---: | --- |
| §16 | `co_design_kvzap_live_comparison_algorithm_20261126_r1` | 9 | 174 | 双后端影子服务的initialize/step/post片段与同步服务时长 |
| §22—23 | `co_design_kvzap_fixed_producer_perf_20261126_r1` | 34 | 528 | 动态/固定出口控制，各自独立的后端片段 |
| §24 | `co_design_kvzap_frontend_attribution_20261127_r1` | 25 | 363 | 264份后端片段、99份前端片段；其中27份前端来自validate |
| §25 | `co_design_kvzap_same_stream_frontend_check_20261127_r1` | 6 | 0 | 功能验证，不提供连续活动时间线 |
| §26 | `co_design_kvzap_same_stream_frontend_perf_20261127_r1` | 30 | 672 | 528份后端及144份前端片段，含旧/新前端 |
| §27 | `co_design_kvzap_sparse_takeover_check_20261127_r1` | 6 | 0 | 有界接管功能验证 |
| §28 | `co_design_kvzap_takeover_diagnosis_20261127_r1` | 3 | 0 | 同输入数值/轨迹归因，不是活动trace |
| §30原入口 | `co_design_kvzap_single_path_20261127_r1` | 39 | 0 | 单路普通阶段账及功能结果；原失败诊断不据此补成成功 |
| §30补测 | `co_design_kvzap_single_path_diagnostics_20261127_r1` | 18 | 0 | 1665条嵌套Host/event时长，未保存绝对端点 |
| §31 | `co_design_kvzap_cache_ownership_20261127_r1` | 68 | 0 | 所有权对照、普通阶段账及2412条嵌套诊断 |
| §32本地功能 | `co_design_kvzap_fixed_selection_20261130_r1` | 0 | 0 | 本地功能/准备记录，无请求summary不是制品丢失结论 |
| §32.5环境 | `co_design_kvzap_node01_environment_20261130_r1` | 0 | 0 | 环境/CUDA接口验收记录，非请求活动采集 |
| §32.6 | `co_design_kvzap_fixed_selection_node01_20261130_r1` | 6 | 0 | 同机generic/fixed功能对照 |
| §32.8 | `co_design_kvzap_fixed_selection_perf_node01_20261130_r1` | 36 | 0 | 普通阶段账及1950条嵌套诊断 |
| §32.11 | `co_design_kvzap_outer_diagnostics_node01_20261130_r1` | 42 | 0 | 普通账、逐call前端Host时长、一个连续Decode event跨度 |
| §32.13 | `co_design_kvzap_paired_measurement_node01_20261130_r1` | 102 | 0 | O/E/H配对账；42个请求含outer/boundary数据 |
| §33.5 | `co_design_kvzap_score_branch_20261130_r1` | 9 | 0 | 分支功能结果；一份选点评分事件诊断 |
| §33.7 | `co_design_kvzap_score_perf_node01_20261130_r1` | 106 | 0 | 普通阶段账、1062条嵌套诊断、六份评分选点诊断 |

**Verified（身份与版本）：** 四组原始活动trace均来自`algorithm`物理GPU4，A100-SXM4-40GB，UUID为`GPU-607c36f4-adec-9aa7-4d7e-76350597f445`。其运行合同为Torch2.10.0+cu128、Triton3.6.0、Transformers5.0.0、FA2.8.3.post1；来源由各自`received/run/gpu_state.csv`、summary合同、trace内deviceProperties及`stages.tsv`交叉定位。trace内device0是进程可见逻辑编号，不能当作物理GPU0；全机`server_gpu_before.txt`中的第一张卡也不能代替目标卡。

§30—31仍在algorithm SXM4上；§32.6及以后的当前配对/评分结果来自algorithm_new/node01物理GPU1，A100-PCIE-40GB，UUID为`GPU-1e39b4bf-5d45-c1da-67ac-996f3c63d552`。核心依赖版本相同不使两种GPU或两种计费合同成为同一时间线。

原始trace的选点也不连续：§16包含小样本U4以及正式U0/1/2/128/130/257；§22、§24、§26主要为U0/1/2/128/130/257。当前嵌套/评分诊断另有U256，但那是另一轮的时长/事件数据，不能填入历史trace的U256空白。

### 8.3 Schema、时钟与关联能力

**Verified：1737份原始trace均为schemaVersion1，包含同一形式的`baseTimeNanoseconds`和`ts/dur`。** 此批base值为`1790857026000000000`，`ts/dur`按µs解释，base按ns解释；`displayTimeUnit=ms`不改变原始时长的计量。可以在单份trace内使用同一坐标分析CPU/GPU事件；同一进程的相邻捕获文件也能保留相对位置。

例如§26的`prepared_profile_g0`、PID2716011、层17/U128前端片段的最早完整事件可映射到北京时间2026-11-27 11:12:06.518957，位于`run/stages.tsv`中11:11:46—11:12:16的该Profile阶段内。该检查支持导出时钟/单位的一致性，不提供额外的物理时钟校准误差上限，也不授权合并不同进程或不同运行的因果链。

| 字段/观测 | 历史原始trace | 当前单路摘要的限制 |
| --- | --- | --- |
| CPU线程、算子、调用范围 | 有PID/TID、cpu_op和user_annotation | 主要为层/call/stage及耗时；Host端点未保留 |
| CUDA Runtime/Driver API | 有55098条Runtime、1884条Driver事件 | 无逐API事件，`profile`名称不表示有这些记录 |
| GPU kernel/memcpy | 捕获11574条kernel、6612条memcpy | Graph/前端event跨度无法拆成逐kernel活动 |
| context/stream/correlation | 已捕获GPU活动有context/stream及correlation；本批context为1 | score事件没有保存可串接全请求的context/stream/event对象标识 |
| 提交到活动关联 | 18186/18186条已捕获GPU活动能找到同文件提交API；Graph一对多关联保留 | 不能由此反推未捕获活动齐全；当前摘要没有对应原始关联 |
| 范围标记 | 有`record_function`产生的user_annotation，含阶段名称 | 不能视为已记录全模型NVTX或跨步依赖标记 |
| event/wait/sync | 历史有record、wait、synchronize等API调用 | API correlation不自动给出完整event对象依赖；摘要只留耗时或局部offset |
| 设备排队时点 | kernel的`queued`字段为0，无有效排队起始时间 | 不能将0解释为没有排队，或把API末端到首个已捕获活动间隔全称为排队 |
| DRAM/L2计数 | 无完整硬件流量计数 | 无法以payload、kernel时长或静态资源参数补出 |

当前起止信息丢弃的直接源码依据为各轮快照中的`AsyncDiagnostics.end/finish`：Host起点以`row.pop('start')`取出后只保留差值，event对象最后只转成`elapsed_time`；`OuterDiagnostics`保存每call的Host时长及一对Decode event时长。旧`ServiceRecorder.end`同样删除`start_ns`。这些数据可按层/call归组，但不能还原绝对排队顺序或做跨层区间并集。

### 8.4 可恢复的历史时间线与计费去重

下图全部来自§26同一`prepared_profile_g0`进程。它是**历史双后端影子Profile**，不是当前真实单路、普通O执行或完整请求关键路径。

![历史Profile局部时间线](../experiments/co_design_kvzap_timeline_review_20261201_r1/historical_profile_timeline.png)

A图把层17的相邻U1/U2捕获窗口放在同一时钟上，U1仍含首次Graph准备；空白可能包含其他模型工作、profiler启停/导出及未观测活动，不能涂成GPU空闲。历史`_service`逐次进入/退出profiler并即时导出，`ServiceRecorder`还在服务边界同步，所以即使时间位置可以连接，也不代表普通模型执行节奏。

B图来自[`r0_l17_u128_frontend.json`](../experiments/co_design_kvzap_same_stream_frontend_perf_20261127_r1/received/prepared_profile_g0/frontend_traces/r0_l17_u128_frontend.json)，trace ID为`1B0BBF38829642109A122DBBD1D5887D`。以下事件索引均为`traceEvents`数组的零基索引：

- MLP父范围为事件2，Host跨度490.621µs；CUDA提交API为76/80/84/88/92/96。
- 捕获的GPU活动为78/82/86/90/94，四个MLP kernel共16.928µs、一次memcpy1.728µs；都落在上述Host范围内。
- 父范围与已捕获GPU活动的区间并集仍为490.621µs，不是相加后的509.277µs；差值也不能称作纯CPU时间或可删除预算。
- 事件76的copy提交没有对应memcpy活动，不能将这次复制成本记零。所有已捕获活动关联成功，并不等于捕获完整。

C图来自[`r0_l17_u128_sparse_step.json`](../experiments/co_design_kvzap_same_stream_frontend_perf_20261127_r1/received/prepared_profile_g0/traces/r0_l17_u128_sparse_step.json)，trace ID为`B23BADDDC2D4443C9499B73A05E2C8E7`。事件17为一次`cudaGraphLaunch`，correlation4179510，对应kernel事件9/11/13/15，即write、publish、FA forward和FA combine。父Graph Host范围374.520µs，捕获GPU活动29.055µs，其并集约395.478µs；不能把嵌套的launch API再次相加。

该Graph源码还执行供给fill，选定片段却没有它的活动记录，故不能把四个kernel之和写成完整Graph设备成本。运行快照的`sparse_kv_live.py:147—152`和`sparse_kv_live_triton.py:44—61`给出了实际供给提交。

**Verified（另两项覆盖复核）：** §16正式目录30份Sparse post trace中仅6份有kernel活动；§26新版U2/128/130的36份MLP片段均捕获4个kernel，而U257的12份均只捕获3个，缺首层GEMV。原数值验证通过与这些漏记限制分别保留，不能用其中一项替代另一项。

### 8.5 当前完整请求能恢复到哪一级

**Verified（普通阶段账，非连续活动时间线）：** 从§33.7六个进程组的48次正式普通请求重新读取，以下每列为该路径12次请求均值，单位ms。四阶段在入口中顺序、互不嵌套；未划入四阶段的请求内残差另列，不强行分摊。

| 阶段 | Full | fixed post | pre_serial | pre_aux |
| --- | ---: | ---: | ---: | ---: |
| setup | 6.477 | 66.857 | 69.128 | 68.786 |
| Prefill/初始整理/交接 | 413.569 | 418.236 | 418.884 | 419.717 |
| Decode257，含首次Graph | 8063.585 | 8163.893 | 8181.291 | 8228.550 |
| finish/排空及统计 | 0.170 | 0.579 | 0.570 | 0.588 |
| 请求内未定位残差 | 0.072 | 0.084 | 0.089 | 0.083 |
| 完整请求 | 8483.872 | 8649.649 | 8669.962 | 8717.724 |

fixed−Full的165.777ms差额中，setup为60.380ms、Prefill4.667ms、Decode100.308ms、finish0.410ms，余约0.012ms来自上述残差。这是同轮可去重的阶段差额，支持“差距不只在初始化”，但不是CPU/GPU原因分解或算法必要费用下界。加载、预热、独立首次JIT、绑定恢复与显式GC仍沿用原账本，不挪入或扣出这些数字。

从当前源码可以确认fixed post的提交/生效链：hidden→QKV/norm/原位置RoPE→逻辑Cache更新→Graph供给/C更新/Attention→o_proj→原hidden评分/W128融合/发布post(t)→后续网络；post(t)在U(t+1)消费。该链是语义和实现顺序，不是带实测起止点的时间轴。当前选点摘要没有独立的Decode输出投影活动，未接管33层及残差/FFN/最终logits等也只在完整Decode账内。

**Verified（当前仅局部event轴）：** [`diagnostic_g0_pre_aux/summary.json`](../experiments/co_design_kvzap_score_perf_node01_20261130_r1/received/diagnostic_g0_pre_aux/summary.json)内U128的offset如下，单位µs；每行以该层该call自己的ready为0：

| 层 | score起点 | score终点 | main起点 | main终点 | join完成 | post完成 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 6.144 | 46.080 | 2.048 | 228.352 | 239.616 | 280.576 |
| 17 | 3.072 | 53.248 | 63.488 | 625.664 | 635.904 | 676.864 |

层0有事件跨度交叠，层17的score在main起点前已完成；但两行没有共同的全请求ready时间，不能相互拼接。这些event跨度包括提交空隙，既不证明实际kernel并发比例，也不能证明普通O中评分被完全隐藏。

### 8.6 关键路径归因表

| 工作与必要前驱 | 现有观测 | 能否定量判定当前普通路径暴露时间 |
| --- | --- | --- |
| setup、predictor/出口准备 | 普通setup wall；部分加载子项 | 阶段费用Verified，内部Host/GPU重叠及准备下界Unknown |
| Prefill、初始选择/Packing、Cache所有权交接 | 普通Prefill wall、显存/交接字段 | 阶段费用与所有权变化Verified，内部连续活动Unknown |
| 当前hidden与QKV/norm/RoPE | 选点QKV Host/event，源码生产次序 | 缺当前逐kernel活动及绝对端点；纯生产与排队暴露Unknown |
| Cache逻辑长度、未接管层历史更新 | 所有权/长度检查；选点cache_update窗口 | 不能由旧native_shadow标签推断仍有三层完整副本；当前暴露Unknown |
| 供给→C写入/长度发布→Attention | 当前Graph跨度；历史局部kernel及提交关联 | 当前Graph内部各项边际费用、等待与Attention毛收益不能完整分离 |
| Attention输出→o_proj→后续残差/FFN/层 | 真实接管源码与完整Decode账 | 当前没有连续全模型活动覆盖；哪些Host提交空隙被其他模型工作隐藏Unknown |
| score s_t=f(H_t) | 当前MLP Host/event；分支有局部offset | 可确认输入依赖及诊断局部先后；普通有效隐藏比例Unknown |
| 旧score→成熟DROP，先读环槽后覆盖 | 融合窗口源码、逐步选择/环状态验证、选点窗口 | 功能边界Verified；融合kernel纯活动及关键路径贡献Unknown |
| U(t)读前驱DROP→post(t)覆盖/发布→U(t+1) | 版本/phase检查；源码stream顺序与局部event | 物理安全依赖Verified；当前跨步实际等待和暴露微秒数Unknown |
| Reader排空、finish、请求间恢复/GC | 普通finish与reset账，关闭和对象释放检查 | 总费用可记录；细分何时阻塞最后消费者/下一请求仍无完整端点 |

依赖图可以由源码建立，关键路径上的定量区间不能由时长数组倒推。尤其不能把普通Decode总时间减去跨轮Profile活动和嵌套Host均值，将剩余量命名为Host提交空隙、冗余或硬件预算。

### 8.7 最小补测合同建议，尚未执行

**Proposed：** 如果后续继续判别当前关键路径问题，先补一项对称、连续、有原始关联的有界诊断合同。先不做长度扫描、参数搜索、动态页池、评分实现调整或RTL。

范围优先固定为当前同框架Full与fixed post、同机同卡同环境、相同4K请求和257次Decode，保留各自冻结轨迹、原选择、生效边界、Cache所有权与完整计费。pre_aux负结果继续保留，暂不为它单独扩展测量矩阵。两路自由生成仍不是同hidden/同质量对照；对跨路径消费节省的因果主张须保留此限制。

需要新增的观测只有两类，服务于同一个问题：

1. **全请求Host端点。** 保存请求、setup、Prefill、每次Decode及finish的原始起止时间，而非仅差值；将Host时钟与活动trace时钟的映射或共同锚点一并保存。只加端点仍不能代替GPU活动，但可连接阶段、层/call和终态drain。
2. **一个有界、连续的全层活动区间。** 例如U127—U130连续四次forward，覆盖W128附近跨步消费；从hidden/QKV之前开始，到最后reader/post及后续消费者结束，包含全部36层。期间不按阶段反复启停profiler或即时导出。保留CPU线程、Runtime/Driver API、kernel/memcpy、context/stream、correlation、必要的event record/wait关联，以及Graph关联；以层/call/stage和post版本标记实际依赖，不引入逐步GPU读回。

优先检验既有采集工具能否完整保留实际提交的fill、两个线性层、更新及FA活动。工具名称本身不构成验收，已有漏采若复现就保留失败；是否需要该机已可用的其他CUPTI/Nsight采集入口，先只读确认能力和缺失字段，不更换运行依赖或平台来回避问题。

诊断须配同轮同条件的普通O控制，完整费用照记；一对有界诊断只能回答可观测性与机制问题，不用于新增稳定加速百分比。它可恢复所选连续区间的层间/跨步时间线并连接到请求阶段账，不会自动关闭整个257步请求的逐kernel归因。是否确有必要扩展捕获，须根据这个结果另行讨论。若插桩明显改变提交/排空行为，只对该诊断时间线下结论，不能将它自动当成普通关键路径。现有普通六组结果继续冻结，不被新诊断替代。

这项建议必要的原因是原起止点和未捕获活动已无法由摘要逆推；目标是识别当前管理/交接是否实际阻塞消费者，而非重新证明数值正确或制造优化候选。DRAM/L2、能耗、全层Sparse质量和多请求容量不由这项最小补测一并解决。

### 8.8 本轮完成项与研究判断

六项交付分别由§8.2及CSV提供清单，§8.3给出schema/时钟结论，§8.4提供有明确历史Profile标记的局部时间线，§8.5—8.6给出当前完整阶段账与归因表，§8.7给出缺口和未执行的最小补测建议。

**对研究者的问题，当前答案为：能够证明部分管理义务及局部消费收益、能够定位普通请求差额所在的粗阶段；不能定量回答当前普通执行中前端有多少真正暴露在关键路径、Attention收益有多少具体被交接抵消。** 因果断点是当前活动记录与绝对端点缺失、历史片段及其采集行为不代表当前执行合同，部分历史设备活动又不完整。

因此本轮完成的是证据可恢复性审查，完整关键路径继续为Unknown。没有依据将全部剩余差额归为Python、评分、KV搬运、容量不足或硬件必需，也没有自动启动补测或新优化。

实际执行了离线JSON/CSV解析、已有时长的阶段汇总、原始事件关联与区间并集计算、静态图生成和图像回读；未运行测试、模型、性能实验或RTL。生产代码、依赖、原报告、原始制品及冻结基线未改写。

## 9. 下一阶段工作目的、研究内容与预期成果

### 9.1 工作目的

在当前真实模型路径上建立完整请求的观测、因果依赖图与资源/延迟双账本，解释现有选择、存储、增量更新、生产者交接和Attention消费机制如何共同决定成本与收益。最终需要回答：系统实际增加了哪些工作，哪些属于算法或正确执行义务，哪些来自当前实现，哪些真正阻塞请求完成，哪些具有消除或移出关键路径的可能。

已有系统挑战、候选机制、局部正结果和完整请求负结果继续有效；它们尚未构成完整因果解释。§8已经完成旧制品可恢复性审查，下一阶段从已确认的观测缺口出发，不重复把旧资料盘点当作尚未开始的工作。

本阶段以解释和形成可证伪的研究判断为目标，不以取得新加速百分比为验收条件。暂不开发新的局部优化，不预设必须采用专用硬件，也不把当前GPU实现成本视作算法下界。

### 9.2 研究范围与公平对照

主对照限定为当前同框架Full与fixed post Sparse。沿用Qwen3-8B、BF16、A100、层0/17/35真实接管、其余33层原生Full、当前4K请求及257次Decode的工作负载定义；Sparse保持官方predictor、阈值−4、W128、成熟KEEP不撤销、DROP不复活及post(t)在U(t+1)消费。保留A固定出口、C槽复用和选定层后端Cache所有权。

两路采用相同适用的通用优化、请求起止定义、环境和计费方式。Full不承担不存在的评分/选择工作；Sparse新增的predictor准备、窗口、发布、更新和资源费用全部保留。pre_aux继续作为已有功能及负结果证据，暂不重新加入主要测量。

Full与Sparse仍可能沿各自自由生成轨迹运行，因此这是同输入请求和工作负载定义下的费用比较，不是同hidden或同质量证明。局部同输入消费证据与完整请求费用分别保留，不互相代替。

模型加载、预热和独立首次JIT另列；请求本身包含setup、Prefill/初始整理、全部Decode、首次Graph、终态post和finish/drain。请求间绑定恢复和显式回收另列，并保留扩展总账，避免通过移动边界隐藏成本。

### 9.3 研究内容一：完整请求O与Trace观测

| 执行方式 | 提供什么证据 | 使用边界 |
| --- | --- | --- |
| 普通O | 真实完整请求wall及同合同阶段费用 | 不增加用于解释机制的逐步trace插桩；作为系统时间结果 |
| 连续Trace | 从请求初始化到最终Decode和finish/drain的活动、提交与依赖关系 | 解释自身观测条件下的机制；不能替代O时间或要求与O耗时完全一致 |

完整请求连续覆盖是正式目标，包含全部36层的实际运行，三层接管的比较范围不变。可以先用小窗口验证采集能力、时钟关联、Graph内部活动和工具扰动；该预验通过不等于完整请求观测通过。正式Trace不按单个模块反复启停和即时导出，也不以选点片段拼接成未实际观测的完整请求。

完整观测至少需要以下内容：

| 对象 | 需要覆盖的内容 |
| --- | --- |
| Host | 承担实际职责的Python函数/Hook边界、CUDA Runtime/Driver提交、状态发布、请求及各阶段原始起止点 |
| GPU活动 | QKV/norm/RoPE、供给、KV更新、Predictor、Mature/DROP、Attention及后续模型计算 |
| Memory | H2D/D2H/D2D、临时分配及存活、KV写入与backing复用；区分逻辑字节、实际复制活动和DRAM事务 |
| Stream/Event | context、stream ID、record/wait/synchronize、可追踪的事件身份或工具关联 |
| Graph | replay提交、内部节点/活动及其关联；仅观察到Replay API不能认定内部活动完整 |
| 模型阶段 | setup、Prefill、每步/每层Decode、输出投影、后续网络、终态消费者与finish/drain |

先验证工具实际提供的CPU/GPU时钟映射、校准或关联机制，再建立共同时间轴。保留时间单位、时钟来源、映射/关联元数据和验证依据；时间戳数值接近、base相同或阶段日期吻合，不足以单独证明跨时钟校准成立。§8.3的历史导出坐标检查不自动成为新完整观测的校准验收。

对每个阶段/区间明确标记：已观测到活动、已确认等待或同步、存在未观测区间、活动可能丢失、无法确定。一个阶段可以同时有已观测活动和覆盖缺口，不能因局部有kernel就将整个阶段标为完整；没有捕获到活动不能填成GPU空闲或零成本。

Trace必须附扰动与覆盖记录，分别说明kernel提交顺序是否变化、Graph replay方式/次数是否变化、是否引入额外同步、Host开销是否增加，以及是否有活动丢失、缓冲溢出或采集警告。无法确认的项保留Unknown。若O没有足够细节直接比较提交顺序，需要源码和采集行为检查支持，不能默认顺序未变。

先采用满足这些字段的最小观测方式，不预先开启所有Python调用栈或重型计数。轻量Trace若不提供DRAM/L2计数，资源账相应项继续Unknown，另列必要的独立计数需求；不能用逻辑KV裁剪率补出流量。计数若需要重放或改变并发，也必须单独记录其合同和扰动。

### 9.4 研究内容二：执行依赖与资源竞争

节点覆盖Host操作、GPU kernel、memcpy以及同步/就绪事件。按源码、实际API、stream/event关联及Reader/Writer关系建立执行图，不能只根据时间排序连边。

| 关系类型 | 要表达的约束 | 需要避免的误判 |
| --- | --- | --- |
| Algorithm dependency | score、成熟决定、更新和消费之间的算法数据依赖及生效期限 | 把当前函数调用位置当成算法唯一允许的位置 |
| Data/resource dependency | 输入就绪、缓冲存活、读写冲突、槽位覆盖及Reader安全 | 忽略隐藏状态或缓冲保持的存储代价，任意提前覆盖 |
| Execution-order dependency | 当前程序顺序、stream顺序、提交和同步形成的约束 | 将实现选择造成的串行全部宣称算法必须串行 |
| Resource contention | SM、带宽、cache等共享资源的竞争与服务约束 | 由存在并行分支或时间重叠直接推出有效并行或净收益 |

前三类有向依赖构成因果DAG；第四类作为资源关联/约束叠加并标注证据，不能在没有先后依据时强行画成固定有向边或引入伪串行。Trace能够证明的实际重叠、资源竞争的独立证据，以及重叠后是否缩短完成时间分别报告。

对每条重要依赖记录来源、生产者、消费者、层/call、相关状态版本及证据等级。对等待定位其对象和前驱，判断是否阻塞下一次Attention、后续模型或最终完成；不要将同步API的整个Host跨度直接当作额外GPU等待。

关键路径分析先处理父子范围和同步join的包含关系，避免将一次等待与它等待的kernel重复串加。部分依赖或活动不可恢复时，只给出可支持的局部图和条件结论，不补画未经观测的确定边。

### 9.5 研究内容三：逐层生命周期期限与调度松弛

围绕`s_(l,t) → D_(l,t+128) → U_(l,t+129)`，为每层、每条相关score建立释放时间、最晚完成期限和状态存活关系。逐项回答：

1. 本层hidden及必要输入何时就绪，评分最早何时能够开始？
2. 评分最晚何时必须完成，才能在原生效边界生成对应成熟DROP？
3. hidden、score环槽及相关历史状态何时允许覆盖或释放？
4. DROP何时必须完成并发布，发布缓冲何时可安全复用？
5. U及下一次Attention何时实际读取该决定和相应KV？
6. 若推迟执行，会增加哪些状态保持、内存、队列或资源约束，是否阻塞其他层/步？

分别列出算法允许的期限和当前物理实现施加的期限，不能将执行顺序形成的即时要求直接宣布为算法下界。层间hidden就绪时间、模型依赖和跨步消费均须进入分析；不能用统一的128步距离乘平均TPOT作为可用松弛。

在释放时间`r_(l,t)`、有效完成期限`d_(l,t)`及给定资源条件下的执行需求`p_(l,t)`得到支持后，才讨论条件性的调度余量`d−r−p`。执行需求受竞争、排队和组织方式影响；原始kernel活动时长不能直接替代它。观测到的提前完成余量也不等于采用新调度后必然获得等量收益。

如果需要延长hidden或缓冲的存活才能利用松弛，相应存储和管理成本计入候选机制。请求结束后未再消费的状态单独记录，不利用事后已知的最终长度倒推在线执行可以无代价省略工作。本阶段只分析可行期限，不实施延迟评分、重新批处理或提前发布决定。

### 9.6 研究内容四：资源与延迟双账本

| 账本 | 记录内容 | 解释边界 |
| --- | --- | --- |
| 资源账本 | CPU实际操作/提交、GPU kernel工作、memcpy、分配及显存存活、逻辑KV和可测的DRAM/L2活动 | 消耗资源不必然增加本次请求完成时间；不同资源的工作时长不合成单一延迟 |
| 延迟账本 | 同一时间轴中影响消费者就绪和请求完成的暴露时间、等待及阶段差额 | 依据依赖和实际重叠去重；不能由资源时长直接换算 |

两本账均按setup、Prefill、Decode、finish/drain组织，保留O与Trace各自的运行身份。资源与延迟条目可以多对多关联，不要求一一对应。普通O的阶段差额先独立成立，Trace内的因果解释再标明能否推广到普通执行；不能直接把Profile微秒数缩放填入O账本。

每项归因保留三档：**已确认归因、可能归因、未归属差额**，分别给出证据、假设和Unknown。允许保留残差，不要求把现有165.777ms或未来新测差额解释到零；也不能通过删长尾、改计费边界或将差额统一命名为Host开销来闭合账本。

不相加Host span、CUDA event和kernel activity；不将`wall−event`当纯CPU时间。相同时间域先做父子去重、区间并集和同步关系检查；若关键路径在两条路径之间改变，需显式解释，不能假定所有模块都有唯一、可直接相加的边际延迟。

`ΔT = ΔT_initialization + ΔT_management − ΔT_attention saving`保留为研究解释目标，其中各项必须体现实际暴露和重叠；Prefill、终态、其他模型工作变化及未归属残差不能被强行塞进management。逻辑KV减少、实际HBM/DRAM流量、Attention活动时间、完整请求时间以及容量/能量继续分别呈现。

### 9.7 预期四项核心成果

| 成果 | 必须回答的问题与验收要点 |
| --- | --- |
| 完整请求时间线 | 系统实际执行了什么？覆盖请求初始化到最终Decode和finish/drain；Host/GPU、stream、memcpy、同步与Graph内部活动可关联；附O时间、工具扰动和缺口状态 |
| 因果依赖DAG | 为什么形成这些执行约束？算法、数据/资源安全、实现顺序分别标记，叠加竞争关系；给出逐层score/DROP/U期限与消费者阻塞证据 |
| 资源与延迟双账本 | 实际承担多少工作，多少暴露在关键路径？按四阶段去重归因，普通/Trace分开，保留已确认、可能和未归属项及资源指标缺失 |
| 系统机制候选与证据缺口 | 哪些工作值得消除、融合、调度或改变所有权？每项有证据、预期影响指标、语义/安全条件、附加资源成本、反证条件及最小后续验证需求 |

原始清单、schema/时钟说明、图、归因表和缺口记录作为四项成果的支撑，不再分别增加一套重复报告。继续更新本记录，必要原始制品按独立运行保存，不覆盖冻结结果。

### 9.8 分析如何改变研究决策

下表全部是条件判断，**不是当前实验发现或已批准的优化任务**。

| 若证据支持的发现成立 | 可能改变的研究判断 |
| --- | --- |
| Predictor工作已被其他模型计算覆盖，且未推迟成熟决定/消费者完成 | 降低Predictor并行的研究优先级，同时保留其资源成本 |
| DROP发布或其就绪等待实际阻塞下一次Attention | 讨论生命周期发布与生产者—消费者交接机制 |
| Sparse Attention消费工作减少，但交接暴露抵消节省 | 优先判别交接组织，而非继续提高搬运kernel峰值速度 |
| 额外费用主要集中在setup，且阶段内归因成立 | 讨论初始化、状态准备和资源所有权 |
| DRAM流量实减但时间收益有限 | 检查cache、计算、调度或竞争的证据，不由流量下降单独指定瓶颈 |
| 静态预留浪费明确，延迟收益仍不成立 | 将容量兑现作为独立研究问题，完整计入未来动态管理成本 |

候选必须说明保持最终选择、生效边界及Reader安全的条件。当前阻塞的观测、机制可行性推断和实施后的收益分别标注Verified/Proposed/Unknown；观察到热点或松弛不等于已验证某项工作可删除。

### 9.9 推进顺序与当前停止点

技术顺序为：沿用已完成的旧制品审查结论→确定最小字段及采集能力→取得同合同的完整O/Trace观测→验证时钟与覆盖/扰动→重建依赖和期限→建立双账本→提交机制候选与证据缺口。工具或数据不支持时，明确未完成项和下一项最小需求，不静默填零，也不自动扩大实验或改变平台。

只有观测和依赖证据足以支持对应判断后，才讨论实施哪项机制。本节为实现前整理的研究合同；随后用户已授权实现代码和再次审查，执行范围与验证边界见§10，不由本节自动启动模型测量、优化或RTL。

## 10. 完整请求观测代码实现与局部验证（2026-12-01）

### 10.1 本次实现范围

用户授权根据§9实现代码并再次代码审查。本次复用现有单路执行器、fixed前端插桩入口和成对测量组织，不修改Predictor、成熟决定、KV更新kernel、Attention算法、CUDA Graph设备步骤、依赖环境或冻结实验。未运行远端任务、真实Qwen请求或正式性能测量。

| 文件 | 改动职责 |
| --- | --- |
| `kvpress/research/sparse_kv_timeline.py` | 一个请求只启动/停止一次的CPU/CUDA连续采集；Host范围四个原始时钟端点、状态标量、模型层及Attention/o_proj/FFN观察Hook；安全清理与导出 |
| `tools/run_kvzap_single_path.py` | check/bench的`--request-trace`入口；覆盖setup、Prefill、全部Decode和finish；保留普通O执行分支、既有阶段Event及计费边界 |
| `tools/run_kvzap_paired_measurement.py` | `request-trace`模式；Full/fixed post各自Trace正确性check，然后O/Trace bench；每次独立子进程、私有编译缓存、保留原生stdout/stderr |
| `tools/analyze_kvzap_request_trace.py` | 纯标准库离线分析；覆盖/时钟检查、API到GPU关联、部分依赖图、逐层生命周期端点、资源与阶段延迟分账及未归属项 |
| `tests/test_kvzap_request_trace.py`、`tests/test_kvzap_request_trace_analysis.py`及原有单路测试 | 采集异常、Hook输出和恢复、Graph关联、时钟与覆盖缺失、DAG边和O/Trace合同验收 |

原始`request_trace.json`保留工具提供的Host/GPU、stream、同步、memcpy、分配和Graph活动；`request_trace_capture.json`保存采集配置、范围、请求窗口、警告及工具费用。不重写Graph内部步骤，不在其中捕获逐次变化的Host标签。动态范围位于Graph构建或Replay外侧。

观察器本身不增加CUDA Event、Wait、Synchronize或Tensor读回；这不保证Kineto/CUPTI内部没有同步或扰动。原有请求阶段的Event/Fence仍保留。Hook返回None，不替换模型输出；全部模型层均安装相同类型的观察Hook，真实接管层仍为0/17/35。

### 10.2 执行合同与使用入口

单路入口仍使用原有参数与本路径匹配的`--proof`和`--jit-proof`，另外增加`--request-trace`。只接受check/bench、Full/backend或fixed post Sparse/backend；不能与旧nested profile、boundary/Host诊断或评分分支诊断混用。无此参数的O不安装新Hook或Profiler，仅增加请求/阶段原始时钟及设备身份的结果字段。

成对入口如下；路径为模板，**未执行此命令**：

```bash
python -B tools/run_kvzap_paired_measurement.py request-trace \
  --task-root /new/task \
  --evidence-root /matching/frozen/evidence \
  --model /model/Qwen3-8B --predictor /official/predictor \
  --input-jsonl /frozen/input.jsonl --selected-cache backend \
  --context-tokens 4096 --steps 257 --capacity 257 \
  --layers 0 17 35 --threshold -4 --device cuda:1
```

evidence目录须已有同合同的`full_validate`、`fixed_validate`、`full_first_jit`、`fixed_first_jit`及对应`triton_full`、`triton_fixed`。执行器复制编译缓存到新的输出目录，不改写冻结缓存。所有传给子进程的输入、proof及输出路径转为绝对路径。已有输出不覆盖。

**当前成对入口采用独立冷进程、无请求预热。** 每路模型加载另计，编译缓存来自对应首次JIT证明，首次Graph仍在请求内。这是明确的新观测条件，不能与§7/§8引用的常驻模型、预热后普通计时直接混算，也不用于重新解释165.777ms旧差额。单路`run(..., resident=...)`仍可被已有驻留驱动调用，但新成对模式尚未编排驻留预热后的Trace正式流程；这项条件应在正式实验执行前确定，不能省略记录。

每个子进程的原生输出写入相邻`.log`。成对验收检查冻结合同、各自轨迹、编译计数、Cache所有权、前端与Reader生命周期、设备UUID、请求时钟及sidecar一致性；Trace check另按原有逻辑比较终态。O/Trace不得携带数值oracle工作。功能验收成功仅给`FUNCTIONAL_PASS_TRACE_REVIEW_REQUIRED`，单次T−O差额不成为稳定工具开销估计。

离线分析入口为：

```bash
python -B tools/analyze_kvzap_request_trace.py /task/trace_run \
  --ordinary /task/ordinary_run/summary.json --output /task/new_analysis
```

分析器自动尝试读取相邻`.log`，也可用`--native-log`指定。输出`analysis.json`及`dag.dot`；后者是生命周期语义概览，完整的部分API/GPU图和原始事件索引保存在JSON。原始Chrome文件仍是活动时间线主档，不另造一套经过筛选的替代时间线。

### 10.3 自动分析的证据边界

**Verified（实现及局部测试范围）**：Host用record_function进入/退出两侧的四端点建立时钟偏移区间；不通过数值接近猜测映射。GPU按同次CUPTI correlation及可用context/device/process身份关联到提交API，支持一次Graph Launch对应多个Kernel，歧义保留。资源统计使用各CPU线程API区间并集、各设备GPU活动并集及独立kernel工作量；阶段wall账单保留未分阶段残差，不把它们相加为关键路径。

源码生命周期边分开记录：算法score(t)到成熟D(t+128)、D(t)到U(t+1)；当前融合窗口还消费新score，因此保留同次score(t)到D(t)的实现顺序；DROP缓冲读取后才允许覆盖属于物理安全约束。资源竞争保留为overlay，不作为普通precedence边。理论独立、实际活动交叠和缩短完成时间不互相替代。

**Unknown**：全量活动覆盖、工具内部同步、O与Trace的提交顺序变化、GPU物理时钟校准误差界、真实hidden就绪及缓冲覆盖期限、可用调度松弛、DRAM/L2计数、资源竞争和完整关键路径。Host发布/函数入口不等于设备ready；未出现的未来消费者不补造。`scheduling_slack`只提供已捕获的候选端点，`usable_slack_us`保持null。

即使观察到所有预期Graph kernel family，覆盖结论仍为`INCOMPLETE_OR_UNVERIFIED`。缺少供给/更新/Attention family、无关联Launch、原生日志中的丢失/溢出信号分别记录。当前不恢复缺乏身份的Event等待目标，也不输出完整DAG关键路径数字。缺GPU活动不解释成GPU空闲。

输出同时保留普通O和Trace的阶段账本，普通请求的已确认因果归因与未归属因果差额暂不填数。成对汇总另列新O的Sparse−Full请求/阶段差额及未分阶段差额；这些属于计费结果，不是模块原因。四项研究成果仍需要真实制品审查后形成，当前代码不自动给机制候选排序或启动优化。

### 10.4 代码审查与实际验证

生成后进行了独立代码审查并回修：异常路径遮蔽原请求错误、调用者已在except中时Hook错误识别、清理不完整、输出覆盖、子进程相对路径、空生命周期记录被接受、设备/驻留状态不匹配，以及离线分析器误接受带oracle或串错sidecar的输入。失败不静默降级为无GPU采集或PASS。

CPU回归使用本地`.venv`、隐藏CUDA、关闭pytest缓存与Python字节码，覆盖新采集/分析测试及原有single_path、live_comparison、DMS observer测试。合并过程中一次检查碰到新增验收字段而测试夹具尚未同步，修正后统一重跑：**129 passed、44 skipped，5.37s**；44项因本次隐藏CUDA而跳过，另有两条既有SWIG弃用警告。`git diff --check`通过。

两个小型CUDA验证在独立`tmux kvzap:request-trace-checks`中完成，制品保存在`/tmp/kvzap-trace-code-check-6_yu8_0e/`（临时本地测试目录，不是正式实验档案）：

1. `test_real_cuda_graph_trace_capability`：1 passed，2.71s。256个FP32元素、两个操作，验证首次捕获和三次Replay；17条捕获GPU活动均唯一关联，10个Host范围的20个时钟端点区间有交集。GPU物理时钟校准精度仍Unknown，不由此宣布完整覆盖。
2. 原有`test_fixed_selection_matches_generic_single_reader[post-none-False]`：1 passed，9.43s。实际小MLP、融合窗口、供给/更新kernel和Graph的258步一致性回归；Reader仍为测试替身，不能作为真实FlashAttention/Qwen验证。

局部环境为本地Torch2.11+cu130、Transformers5.2，不替代algorithm_new已匹配的Torch2.10+cu128、Transformers5.0等正式环境。**尚未验证**远端Profiler能力、真实Qwen三层路径完整O/Trace、普通完整请求收益和系统成本归因。未安装依赖、修改远程环境、运行正式性能实验或提交Git。

## 11. node01完整请求O/Trace流水线启动（2026-12-01）

用户在再次资源与依赖检查后授权“现在满足的话请先启动”。本次采用§10.2现有的独立冷进程、无请求预热合同；模型加载单列、首次Graph仍计入请求，不与旧常驻预热计时合并，不重新解释旧165.777ms差额。

启动前同时复查两台服务器：algorithm八张GPU均有计算进程；algorithm_new/node01的GPU1/2/3/4空闲。选择与最近PCIe基线相同的GPU1，UUID `GPU-1e39b4bf-5d45-c1da-67ac-996f3c63d552`，40310MiB可用、0%利用率、无计算PID。先前NFS/RPC长等待未在最近依赖导入检查中复现；Torch2.10.0+cu128、Triton3.6.0、Transformers5.0.0、FA2.8.3.post1均实际导入成功，Kineto和同步事件配置接口可用。底层NFS短时阻塞的服务端/网络/客户端原因仍Unknown，当前恢复不等于永久消除。

**Verified（同步与启动回执）：**

- 首次远端任务根：`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261201_request_trace_node01_r1/`；该次仅预检失败，当前重启位置见§11.1。
- 首次窗口：`algorithm_new`的`kvzap:request-trace-1201-gpu1`，window `@148`、pane `%148`；启动回执为`launch_receipt.json`，仅标记`LAUNCHED_UNVERIFIED`。
- 本地入口和实际源码归档：[本轮目录](../experiments/co_design_kvzap_request_trace_node01_20261201_r1/)。`code.tar.gz`包含当前工作树的227个源码/测试文件，766200B；远端展开到本轮`code/`，不替换任何历史代码、依赖、输入或结果。分支仍为`research/kvzap-latest`、HEAD `1fd540c6dff2`，未提交的观测实现也包含在归档中。
- 使用既有kvpress `.venv`，冻结证据根为`20261130_fixed_selection_perf_node01_r1`，Full/fixed各自validate终态、first-JIT及编译缓存保持原位；请求、模型和predictor仍使用原始路径。

本轮仅新增实验启动脚本和轻量资源监视器；生产执行代码未在本次启动准备中继续更改。独立复审后补充了流水线Bash根PID预登记，避免成对执行器的模型子进程先出现GPU活动、后完成stage登记时被误报。监视器同时校验PID启动时间，拒绝PID复用；每两秒保留GPU、进程关系、Host load和I/O压力。冲突或监视器失败写入`run/resource_conflict`，不终止他人进程；这种采样不证明全程零竞争或零Host抖动。

自动推进范围限定为：

1. 版本、实际GPU UUID、可用内存/磁盘、模型分片、冻结token/proof/terminal/JIT缓存预检。
2. 独立进程的小Tensor CUDA Graph采集能力验证；JUnit必须实际通过且未skip，核对内部Kernel关联和Host时钟锚点。
3. Full与fixed post各一次4K/257步Trace正确性check；随后两路各一次普通O及一次Trace bench，共六次真实Qwen请求。各次使用私有编译缓存和独立进程，原生stdout/stderr保留。
4. 对两路bench Trace分别读取同路径O对照，运行现有离线分析器；覆盖、时钟、Graph活动、DAG和双账本仍需审查，不自动给出优化或回本结论。

主日志为各次远端任务根的`run/launch.log`，逐阶段日志位于`run/`，六请求的摘要、Trace及原生日志位于`request_trace_comparison/`；结束时写`run/exit_code`。不以窗口创建或exit=0宣布实验通过，不自动扩大长度、接管层或候选机制。

### 11.1 UUID格式修正与r2初始运行状态

首次r1在预检阶段退出1，未启动真实模型。实际错误为Torch2.10设备属性返回裸UUID `1e39b4bf-5d45-c1da-67ac-996f3c63d552`，而SMI/启动配置使用`GPU-1e39b4bf-5d45-c1da-67ac-996f3c63d552`，脚本直接比较而误拒绝。失败的预检日志、启动回执及监视样本原位保留，本地[失败日志](../experiments/co_design_kvzap_request_trace_node01_20261201_r1/preflight_failure.log)和初始状态已取回。

修正仅发生在实验启动脚本：比较时双方去掉可选`GPU-`前缀，并在预检报告同时保留SMI UUID和Torch原始UUID。算法、生产执行代码、环境、工作负载和计费合同未改。两种格式匹配及不同UUID拒绝的CPU检查、bash语法检查通过。为保留失败制品，新建同轮r2目录，不清理或覆盖r1。

**Verified（重启与初始核对）：**

- 当前远端根：`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261201_request_trace_node01_r2/`，仍固定物理GPU1及相同UUID。
- 当前窗口：`kvzap:request-trace-1201-r2-gpu1`，window `@149`、pane `%149`。
- 本地[r2目录](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/)保存修正后的脚本、相同源码归档、启动回执和`initial_status.json`。
- `preflight.json`为`PREFLIGHT_PASS`：同模型/请求/predictor路径和冻结Prefill token，Full/fixed proof通过既有检查，对应编译缓存JSON数为6/8；实际GPU UUID匹配，内存/磁盘门槛满足，`force_cudagraph_gc=False`。
- 独立Graph能力用例实际执行且未skip，`graph_capture_gate.json`为`LOCAL_GRAPH_CAPABILITY_PASS`。三次Replay内部Kernel关联检查通过，10个Host范围的20个原始端点可形成时钟偏移交集；GPU物理校准精度和真实模型覆盖仍Unknown。
- 唯一一次初始状态核对时，`current_stage=request_trace`，内部驱动已发布`index=0, action=check, variant=full, mode=T`；未写结束码，监视器为RUNNING，已记录32个样本且无`resource_conflict`。这些事实证明已进入真实Qwen流水线，不证明本次check已经完成。

**当时停止点：已确认r2启动并进入Full Trace正确性检查，让tmux流水线继续。** 用户随后告知完成并要求审查；完成情况及分析见§12。

## 12. r2完成制品审查与系统结果分析（2026-12-01）

### 12.1 审查结论与事实来源

**Verified：** 本轮六个真实模型请求全部完成，功能/生命周期/轨迹门槛一致，原始制品齐全，实际运行源码与归档一致。主bench两份Trace可关联全部已捕获GPU活动，三接管层的每次Replay均捕获内部Kernel。**尚未完成：** 无扰动的执行依赖/完整关键路径及普通请求的因果成本归因。Trace相对O的变化很大，单次O又处在不同Host I/O压力背景下，不能把本轮单次15.52%差额推广成稳定性能结论。

远端r2主流水线的服务器日志时间为21:39:53—22:14:33，结束码0；本次结论另外核对了制品、源码和数值，不以该退出码代替验收。审查仅CPU解析和比较既有制品，没有重跑模型、GPU、性能或RTL实验，也未修改生产执行代码、环境、冻结结果或原分析输出。

主要本地证据集中在[本轮目录](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/)：

- [完整取回制品](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/received/)：归档810597793B，完整解包80个成员、约9GiB；六份summary、四份原始Trace/sidecar、两份Trace-check终态、两份大型分析/DOT、运行日志和原始冻结参考均在本地。
- [摘要及资源审查](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/summary_resource_review.json)：逐请求合同/计数、1039个资源样本、阶段和工具账单。
- [终态与源码审查](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/review_terminal_and_source.json)：26个Tensor及227个源码文件的独立核对。
- [四份逐事件审查及分析摘录](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/received/artifact_review/)：原始Trace流式解析，保留覆盖缺口和原始分析结论。
- [时钟与模型范围补充](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/review_clock_and_scopes.json)、[capture与真实Replay补充](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/review_capture_enqueues.json)：解决同名范围计数和capture定义调用的解释问题，没有改写原制品。

### 12.2 合同、正确性与生命周期完整性

本轮仍是Qwen3-8B、BF16、4K输入、257次Decode、阈值−4/W128、层0/17/35真实接管、其余33层原生Full。官方predictor、最终KEEP/DROP和post(t)到U(t+1)生效边界未改，所有路径均使用当前真实GPU生产者；原生三层完整历史在Prefill后交给后端。

六份summary、六份进程回执与原生日志齐全；同路径check/O/Trace生成token完全一致、JIT数稳定（Full6、Sparse8），没有测量中新增编译。每路三个backend均完成257次调用，终态closed/call257/post_version515；原生Prefill各1次、原生Decode为0、Reader各1。Sparse三前端各257次融合成熟更新、cursor1、selector_posts774；Full无选择前端/选择post。未来输入视图、未来score表、decision tape以及测量内数值oracle计数均为0。

36层逻辑长度均为4353；三接管层原生backing仅1行，其余33层维持4353行。两路均释放50331648B（48MiB）原生历史副本，不能继续描述为被接管三层仍持有完整双Cache。

两份Trace-check终态与各自冻结参考经独立CPU读取：Full10个Tensor、Sparse16个Tensor，完整key树、shape、dtype和数值全部精确相等，actual/reference非有限值均为0；CPU审查未初始化CUDA上下文。Sparse层0/17/35的实际KV记录数为2602/20205/1560，Full各34824。需要说明：Sparse终态文件中的selected由冻结参考mask复制，其文件相等本身不是一次独立重算选择；实际state.positions和recent-slot map另由`inspect_reuse_state`在终态导出时核对，KV、Attention、score ring及logits来自本次执行。

实际运行的227个源码文件与远端源码归档逐字节相同，远端归档与本地原归档也相同。Full/Sparse彼此自由生成仍从第3个token分歧；本轮证明各自路径与参考的一致性，不证明跨路径质量等价、所有中间激活逐步等价或全层Sparse正确性。

### 12.3 连续活动覆盖、Graph和时钟

四份raw JSON均完成逐事件解析，无非法活动时间戳/负duration。Full check/bench分别有5420935/5420966条事件，Sparse check/bench均5473093条。每份Trace的`path=model`下，decoder_layer、attention、o_proj、FFN四类范围分别均为36×258=9288，无缺失或重复，包含Prefill与257步Decode。

同名attention总数多出3项，来自三接管层call0的原生Prefill API包装，历史path标签名仍为`native_shadow`。这是嵌套观察范围；它不表示当前Decode是影子Attention，也不表示重复执行了三次模型Decode。

| Trace | GPU活动数／唯一关联数 | 实际Graph Replay | 每次Replay Kernel | Host偏移校验 |
| --- | --- | --- | --- | --- |
| Full check | 555236／555236 | 771 | 6 | Unknown，见下文 |
| Sparse check | 560063／560063 | 771 | 5 | Verified |
| Sparse bench | 560063／560063 | 771 | 5 | Verified |
| Full bench | 555236／555236 | 771 | 6 | Verified |

每路三层各257次Replay、首次构图各一次。Full每次有fill×1、append×2、commit×1、FA main×1、FA combine×1；Sparse有fill×1、write×1、publish×1、main×1、combine×1。没有只有Replay API而缺内部Kernel的情况。

原分析器标记的Full18条/Sparse15条“有launch API、无GPU活动”，独立核对后全部落在同PID/TID的BeginCapture返回后、EndCapture进入前，且属于各层U1首次构图。数量和源码定义体分别为三层×6/5；没有其他此类无活动launch。这组应解释为Graph定义调用，不能当作实际Kernel丢失证据；CUDA capture记录操作而暂不执行的语义见[NVIDIA官方说明](https://docs.nvidia.com/cuda/cuda-programming-guide/04-special-topics/cuda-graphs.html#stream-capture)。API记录没有stream/context参数，字段级捕获流关联仍Unknown，结论依赖已观测线程范围和对应源码。

两份bench分别匹配43882/47926个Host范围，四端点对应的全局常量偏移区间有交集。**Full check的43882个范围虽然全部唯一匹配，但全局交集确实为空：精确Decimal计算缺口8.908µs，不是浮点误差。** 每个范围自身和各call内部均自洽，跨call的全局恒定偏移假设未验证；具体原因Unknown。不放宽容差、不用时间戳接近替代校准，也不据此否定两个bench自己的通过结果。

未见明确的CUPTI丢失/溢出日志；唯一Python采集警告说明多cycle清除事件的默认行为，本轮仅一cycle。无警告和100%关联均不证明绝对无丢失。原分析的`INCOMPLETE_OR_UNVERIFIED`保留；静态Graph node id/完整节点拓扑未从这些GPU活动字段恢复，GPU物理时钟校准精度也仍Unknown。

### 12.4 普通O账单与请求内非重叠范围

本轮每路仅一份O，均为独立进程、无请求预热；没有清空或统一OS文件页缓存。下表仅为本次已观测账单，单位ms。

| 普通O | Full | Sparse | Sparse−Full |
| --- | ---: | ---: | ---: |
| Setup | 17.170 | 245.894 | +228.724 |
| Prefill | 832.741 | 921.747 | +89.007 |
| Decode | 8911.597 | 10093.453 | +1181.856 |
| Finish | 0.311 | 15.559 | +15.248 |
| 完整请求 | 9761.967 | 11276.806 | **+1514.839（+15.52%）** |

两份O各自四阶段与完整请求的未分阶段残差为147.94/152.77µs，时间账单自洽；不能把残差小当作因果解释已经完整。

首次Graph的现有Host范围位于Decode内，三个层的范围不重叠，可将Decode再拆成首图范围及其余部分，不与父Decode重复相加：

| 非重叠请求范围 | Full ms | Sparse ms | 差额ms |
| --- | ---: | ---: | ---: |
| Setup | 17.170 | 245.894 | +228.724 |
| Prefill | 832.741 | 921.747 | +89.007 |
| Decode内首次Graph范围 | 475.422 | 1388.444 | +913.022 |
| Decode减上述范围 | 8436.175 | 8705.008 | +268.833 |
| Finish | 0.311 | 15.559 | +15.248 |
| 未分阶段差额 | — | — | +0.005 |

首图范围差额913.022ms在数值上占本次请求差额约60.27%。其中`warmup_with_three_resets`分别464.256/1373.977ms。源码包含可变池快照、三次真实device-step预热及恢复、capture、最终恢复和同步；这些是当前实现的准备工作，不是稀疏算法必然要求三次额外Attention，也不是旧接口的硬件下界。

但是，**不能将913.022ms直接命名为可删除成本或纯GPU构图时间**。范围内混合Host提交、库/驱动准备、同步和GPU活动；单次条件差异也会影响它。其余Decode差额268.833ms同样没有被证明全部来自Predictor或交接。阶段/范围账单定位了差额所在位置，尚未完成模块因果归因。

### 12.5 Trace扰动、扩展账单与运行条件

| 本次请求 | Full ms | Sparse ms |
| --- | ---: | ---: |
| 普通O wall | 9761.967 | 11276.806 |
| Trace wall | 22223.478 | 20626.684 |
| Trace−O | +12461.511 | +9349.878 |
| Trace／O | 2.277 | 1.829 |

两路快慢顺序反转。当前观察并未达到“轻量、行为近似”的状态；这些单次差异包含观察器和运行条件变化，不能全部严格归到Profiler开销，但足以禁止用Trace wall替代O或按比例缩放Trace模块时间来填O账本。Full/Sparse在Trace内的首图Host范围为3682.038/1858.058ms，差额方向也与O相反。

扰动大不使整轮数据失效。由源码与正确性交叉支持的执行关系、实际调用、容量和捕获资源活动仍可用于机制分析及候选筛选；受限制的是将插桩耗时定量外推为普通请求瓶颈或优化收益。普通O自身未插桩，它的单次实测仍成立，但稳定性另受样本数和Host背景不对称限制。

每份bench约有186万/188万个CPU算子事件，另有约120万条分配/释放记录。Trace Decode捕获GPU活动并集为Full5723.797ms、Sparse5791.538ms，后者稍多，却仍在Trace wall中更快。GPU活动工作量和请求完成时间不是同一个指标；wall与已捕获活动并集的差不能统一称为纯CPU成本或GPU空闲。

工具费用单列：bench Full start/stop/export约0.057/26.808/48.424秒，Sparse约0.041/26.917/56.821秒；这些在Trace请求wall之外，仍属于诊断总费用。首个Full check的模型/分词器准备为937.981秒，其余五次约5.5—7.1秒，同样另计。独立冷进程不等于相同冷文件缓存，不能省略扩展账单，也不能把938秒全部定量归到NFS而无进一步证据。

1039个连续资源样本覆盖六请求窗口，无外来/未登记GPU PID；间隔中位2.001秒、最大2.987秒。它支持“采样未见同卡计算竞争”，不证明Host完全隔离。特别是普通Full窗口内PSI full avg10为0.90%—1.18%，Sparse为14.22%—20.89%；这是主机全局、带历史平滑的压力信号，不能解释为本请求阻塞比例，但说明两次O的背景条件不对称。GPU频率/利用率采样也不同，Trace时频率及利用率总体较低；当前不能把差异精确分配给Profiler、NFS、CPU提交或资源竞争。

### 12.6 三层后端资源收益与新增工作

以下严格只数三层各257次真实Replay，共771次，排除首次Graph三轮warmup和capture定义；单位为被捕获Kernel活动总时长ms，不是普通请求关键路径成本。

| Replay工作 | Full | Sparse |
| --- | ---: | ---: |
| 当前QKV供给fill | 1.857425 | 2.703189 |
| KV增量更新/提交 | 4.658595 | 4.188913 |
| Attention main | 17.654775 | 9.443286 |
| Attention combine | 8.076778 | 6.534705 |
| 合计 | 32.247573 | 22.870093 |

Attention活动累计减少9.753562ms，Replay整体减少9.377480ms。Sparse同时在Graph之外增加771次Predictor（3084个Kernel）约17.146532ms、771次融合成熟窗口约2.022326ms。仅把这些不重叠的Kernel资源工作放在一起，本次Trace内约为Full32.247573ms、Sparse42.038951ms，后者多9.791378ms；另有memcpy、分配、Host操作和初始化资源未包含在这个小表中。

这说明三层consumer已经减少实际被观测的设备执行工作，但新增评分/成熟工作的量级不能忽略。**它不等于“算法必然多耗9.791ms”，更不能解释O的1514.839ms差额。** 17.147ms是当前GPU/库实现下的活动时长，算法需要评分结果，不要求固定数量的CUDA库调用、同样的缓冲组织或同样的时长。两路自由生成轨迹和运行频率也不同，不能把此资源差额直接作为另一实现的收益上限。

当前仅三层接管，余下33层以及模型投影/FFN仍执行。Trace Decode全GPU Kernel工作约Full5693.830ms、Sparse5756.670ms，三层consumer节省量在整模型设备工作的量级中很小；这支持保持三层结论的适用边界，不能推算全层Sparse或长输出是否回本。

Memory活动也有不同维度：Decode中显式memcpy记录为Full60次/267448920B、Sparse1632次/84126280B，呈现复制字节减少与操作数增加并存。该阶段包含首次Graph快照/恢复；Attention读取KV及更新Kernel内的写入不等同于这些memcpy API字节。因此这些数不是实际HBM/DRAM事务账本，也不能将所有小复制直接归为算法必要交接。

容量指标分开记录：三层后端KV池Full53489664B、Sparse16384000B，减少69.37%；终态live KV payload分别53489664/12475904B，减少76.68%。这些是具体Tensor/池的容量证据，不是整模型显存峰值、共享页池兑现、DRAM/L2事务或能耗收益。两秒NVML样本不能代替精确峰值或分项流量；当前Page仍按head预留并使用固定block table。

### 12.7 依赖、生命周期松弛与因果残差

本轮Sparse实际运行链仍为：本层hidden→真实QKV/RoPE→供给与后端Graph→消费前一post进行KV更新和Attention→真实o_proj→fixed post评分、成熟及Host状态发布→本层后续残差/FFN及后续层；post(t)只在U(t+1)消费。三层输出真正进入后续网络，历史由后端持有，没有未来KEEP/QKV来源。

现有DAG包含约110万节点和166万—168万条边，主要为CUDA API关联、同线程/stream顺序及源码生命周期语义。体量大不代表因果图完整：它尚未补齐所有模型hidden数据依赖、Reader/Writer安全关系和Event等待目标，也没有完整关键路径数字。记录内未观察到跨stream GPU活动区间交叠；这不证明所有活动均被覆盖或不存在共享资源竞争。

Sparse记录了771个Decode score，387个在本请求中有对应D(t+128)，384个有U(t+129)；请求尾端没有未来消费者的部分不补造。算法成熟距离128步不是空闲128步。当前融合成熟kernel读取旧score产生DROP，同时写入新score，因此新score完成也约束同次融合launch，这是当前实现耦合；拆开它仍必须证明旧槽读写安全、hidden存活、DROP发布及下一Reader期限。

本轮未确定GPU hidden最早就绪、最晚评分完成、状态可覆盖的设备时间和有效资源约束，可用slack仍为Unknown。Host函数入口或发布范围不能冒充设备ready。

延迟账本继续分为：已确认的阶段/不重叠范围差额；有证据支持但尚未定量因果化的首图、Host提交及准备机制；未归属的普通请求因果差额。**当前1514.839ms尚未形成模块因果闭合。** 不能用资源表的9.791ms相减后把剩余统一叫Host成本，也不能因为阶段残差仅数百微秒就宣布全部解释。

### 12.8 四项成果的实际完成程度与后续决策

| 研究成果 | 当前可交付 | 尚未得到的结论 |
| --- | --- | --- |
| 完整请求时间线 | 四套连续原始活动、36层/全部call范围、主bench时钟与Graph内部Kernel证据 | 绝对无活动丢失、无扰动普通执行的细粒度时间线 |
| 因果DAG | 部分API/stream图、算法/物理安全/实现顺序的源码关系 | 完整事件/Reader/Writer图和普通关键路径 |
| 资源与延迟双账本 | 池/有效载荷、捕获活动、普通阶段及首图范围、扩展工具/加载账单 | DRAM/L2/能耗、普通请求模块因果分摊 |
| 系统机制候选与证据缺口 | 首图准备、评分/成熟耦合、交接/所有权、静态预留的条件性问题 | 任一新机制实施后的净收益或专用硬件必要性 |

**Proposed（供讨论，不自动执行）：** 先明确下一次需要解释冷进程首请求，还是此前常驻预热请求；两者的首图/准备成本意义不同。然后缩减当前几百万CPU/分配事件的观察负担，并取得Host背景更可比、可重复的O/Trace证据，再完善事件和设备读写依赖。不能用新的冷进程单次结果替代旧165.777ms平均差额。

若后续证据仍显示首图准备主导额外暴露，可讨论状态所有权、准备/复用和安全恢复组织；若评分/成熟设备工作确实抵消consumer节省，可讨论结果产生与消费期限、实现融合及调度。容量兑现可作为独立收益目标，需保留静态页池的资源限制。以上均须保持算法选择和生效边界，先证明可消除/可移走的工作及附加存活成本，再决定软件或硬件机制。本次未自动开发优化、重测或恢复旧计划。

### 12.9 Drive写回与Git保存范围（2026-12-02）

按用户授权，已在[系统研究收敛文档](https://docs.google.com/document/d/1V86YGGNZumNaSdBhCiIKNBIppaz1w62b4JV39kpyxWk)新增§10，并在[Phase 2总记录](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)新增第二十五节及更新首页状态。两处均通过revision guard写入并回读，核对关键数值、证据/Unknown、原生表格和历史内容；特别保留扰动不使整轮结果失效、只限制定量外推的解释。Drive仍是讨论记录，本地报告与原始结果仍为事实主档。

本地保存范围包括观测实现/测试、研究入口、报告、r1失败及r2运行/CPU审查脚本、小型请求与审查摘要和资源样本。`analysis/experiments/*`默认忽略，对选定的小型文件显式纳入Git；不递归强制添加整个实验目录。

约9GiB解包数据仍在本轮r2的`received/`，同级`review_artifacts.tar.gz`为810597793B（约774MiB）；远端原始制品继续保留。四份1.6GB原始Trace、两份大型analysis、`.pt`、压缩归档和代码打包文件不进入Git，也未上传为Drive大文件。提交/push回执以Git日志和远端分支核对为准，不因此修改冻结实验或启动新任务。

## 13. 有界post辅助分支：保守候选实现与验证（2026-12-02）

### 13.1 本轮授权与研究问题

用户明确授权实现讨论后的保守候选并查看效果。目标是在保持原Predictor输入、成熟KEEP/DROP和`post(t) → U(t+1)`的条件下，让后续模型工作继续推进，到真实消费者前完成交接。当前分支基于`research/kvzap-latest`的`22c7b9494087df2b8ceaa3caf7c4ff3aee6edd8b`；本轮修改尚未提交，旧结果和fixed post基线保留。本节不把源码可行性、小测试或启动成功当作真实模型/性能通过。

Verified：旧pre_aux只把MLP放到同层pre-hook，在原post汇合；此前30个后续选点全部评分未晚于post，22个评分跨度早于main起点结束。其负结果不能证明所有生命周期流水无效，也不能把post等待评分认定为已证实瓶颈。当前成熟融合同时读旧分数并写新分数；当前评分完成约束同次成熟launch属于实现耦合，不是算法数据依赖。

### 13.2 实现与安全边

复用`sparse_kv_producer.py`的固定前端，新增`PostAuxKVzapFrontend`；不修改原MLP、融合W128 kernel、KV布局或后端Graph。请求内三个接管层共享一条辅助Stream，每层各有一个固定hidden输入槽、原W128环和原DROP单槽。新KV不增加额外环槽，也不恢复DROP后的KV后缀搬移。

主Stream在本层真实o_proj之后复制原hidden到固定输入槽并记录fork；辅助Stream等待fork，执行原MLP、融合成熟/写环并记录ready。`post_aux_join`在当前post立即提交主Stream等待；`post_aux_deferred`让后续FFN/层继续，在下一同层真实QKV已经产生、backend Graph之前等待前驱ready。两路执行相同的复制、事件和前端工作，改变汇合位置；Host发布标量表示已提交，设备可读由对应代次的事件依赖保证。

安全边为：当前Graph的fill读完旧DROP → post fork → 辅助Stream写新DROP → 下一Graph前等待。上一代ready等待也排在固定hidden槽下一次覆盖之前。保守fork等待整个当前o_proj结束，不宣称已经使用fill之后的全部最早松弛。事件按调用代次匹配，旧模式不改变。

Finish显式等待最后一代分支，再结束后端和释放资源；没有虚构`U(N+1)`。固定输入存储每层8KiB，三层24KiB；MLP临时量、Stream/workspace及allocator保留另由独立memory执行观察，不能仅凭一个pending标量宣布所有资源有界。

### 13.3 对照与计费

在`run_kvzap_single_path.py`接入两新模式及消费者前等待；`run_kvzap_paired_measurement.py --post-aux-comparison`复用既有六组常驻预热的对称组织，四路为Full、fixed post、post_aux_join、post_aux_deferred。每路12次正式普通请求，共48次，另保留24次请求预热、8次resident重置检查、模型加载与显式回收账单；初始化及首次Graph仍在请求内。

新增`decode_finish`指标，和Decode、完整请求、请求加回收分别报告，防止末代排空移账。独立选点诊断只记录fork、分支完成、消费者到达/等待及尾部排空，不进入普通均值；事件跨度不证明Kernel并发。完整请求大Trace的既有入口边界不放宽，本轮不再默认记录数百万算子/分配事件。

### 13.4 已完成的本地验证与代码复审

Verified：本地执行`tests/test_kvzap_single_path.py`、`tests/test_kvzap_request_trace.py`、`tests/test_kvzap_request_trace_analysis.py`、`tests/test_dms_device_observer.py`，144项通过；新增`tests/test_kvzap_post_aux.py`的15项CPU协议检查通过，合计159项。CUDA可用，包含两新模式的258步真实小MLP/Triton/Graph测试，两次环回、固定hidden在调用方改写后的保护、实际窗口/DROP和KV/输出对照均执行；Consumer使用数据敏感测试Reader，不替代真实Qwen3/FA验证，也没有性能结论。

源码及集成经过作者自审、主代理审查和交叉只读复审；AST解析、`git diff --check`与远端脚本`bash -n`通过。复审发现启动脚本未生成配对分析必读的`resource_gate.json`，已修复并以合成监控输入实际验证制品生成。普通执行禁止验证oracle和额外验证等待，proof与paired gate核对真实launch/join、消费代次、复制、terminal drain、closed状态及既有数值证据；不以exit=0作为充分证据。

### 13.5 远端流水线与启动时证据边界

已同时只读检查algorithm和algorithm_new；node01的A100-PCIE 40GB GPU1在检查时空闲，algorithm均有占用。沿用node01独立kvpress环境，正式启动前及各阶段仍检查所选UUID和进程，不修改依赖或远端项目主工作树。

本地运行脚本和快照位于`analysis/experiments/co_design_kvzap_post_aux_node01_20261202_r1/`；远端独立根为`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261202_post_aux_node01_r1/`，源码在`code/`，226个源文件快照包含新增测试。流水线先执行GPU单元，再进行192-token/130步真实三层模型验证和无oracle复核，随后重新生成同机4K/257步四路proof/check，核对冻结Full/fixed及新分支精确一致，再进入六组普通计时；诊断和显存单独执行。任一门槛失败停止并保留结果，不自动追加块或优化。

启动时Unknown：真实模型的新分支正确性、普通净收益、实际并发及竞争、可用调度余量，以及是否超过Full。运行状态以本目录启动回执和远端阶段/退出制品为准；完成后需要逐项复核，不提前宣布机制成功。

已于北京时间14:39:14在`algorithm_new` GPU1、`kvzap:post-aux-1202-gpu1`（`@154/%154`）启动。14:39:47首次检查仍在`preflight`，没有终态exit文件；这只证明流水线启动，不证明模型或性能通过。`launch_receipt.json`保留具体位置。NFS不允许保留本地group属性，传输改为内容/时间戳；服务器无rg，启动只读检查使用grep，未安装软件或改权限，模型流水线没有重复启动。

### 13.6 完成制品与独立功能复核

Verified：流水线于北京时间15:07:32退出0，末阶段为accounting_gate。已将111份summary、23份terminal、运行日志/资源样本及226个实际源码文件取回本地`analysis/experiments/co_design_kvzap_post_aux_node01_20261202_r1/received/`，共440199949B（约420MiB），没有大型全量Trace；原始远端结果保留。三个本地复核记录为同级`review_functional.json`、`review_stats.json`、`review_diagnostics.json`。本轮仅检查制品和CPU复算，没有新模型/GPU任务。

111份摘要包含26份正式独立进程制品、80份resident请求（8次reset check、24次预热、48次普通正式）和5份192-token/130步smoke。远端80项单元测试全部通过，无skip/error/failure。累计4254次Attention/KV检查、4254次QKV exact、4254次投影输入exact及各3501次score/window exact均满足冻结门槛。两条新Sparse的实际逐步DROP、窗口/记录检查及token轨迹与fixed一致；Full/fixed与旧冻结proof的合同及轨迹一致。

23份terminal共344个Tensor、407808127B，全部以CPU map_location逐值检查finite、shape/dtype及自身/fixed/旧冻结对照，32组比较全exact。部分无oracle终态selected字段借用参考，其一致性不单独算独立选择验证；实际DROP/window和Record identity由验证路径检查。226个运行源码与本地归档及当前工作源码逐字节一致。

Full首次JIT为0→6，三种Sparse为0→8；普通、诊断和memory无新增Triton条目。smoke/fixed_validate首次使用独立smoke缓存的编译属于预定小验证，不进入普通均值。所有交接、复制、事件/等待、消费代次及closed/drained计数与各自steps一致，延后路末代只有terminal join，没有虚构后继Attention；普通执行无oracle和验证额外等待。

### 13.7 普通O结果：当前保守候选未获得净收益

以下为六个独立进程块、每路12次正式普通请求的均值，单位ms。保持常驻模型、请求预热后的合同，初始化、首次Graph和Finish仍在请求内；模型加载、24次预热和显式回收另保留账单，不与§12冷进程结果或旧轮绝对耗时混算。

| 普通均值 | Full | fixed post | post_aux_join | post_aux_deferred |
| --- | ---: | ---: | ---: | ---: |
| Decode | 8283.537 | 8370.608 | 8388.266 | 8416.353 |
| Decode＋Finish | 8283.711 | 8371.219 | 8388.906 | 8417.022 |
| 完整请求 | 8700.884 | 8868.236 | 8882.354 | 8913.298 |
| 请求＋回收 | 8828.420 | 9005.356 | 9014.765 | 9048.580 |

从48份逐请求原始摘要独立重算，五项指标的全部配对差值/区间与远端分析最大误差3.98e−13ms。以下为六块名义95%配对t区间（df=5、小样本条件，不以token充当重复）：

| 比较 | Decode＋Finish差额 | 完整请求差额 | 完整请求更快块数 |
| --- | ---: | ---: | ---: |
| 延后 − 立即 | +28.116 [2.860,53.371] | +30.944 [1.147,60.741] | 1/6 |
| 延后 − fixed | +45.803 [−27.868,119.475] | +45.062 [−32.628,122.752] | 1/6 |
| 延后 − Full | +133.311 [84.470,182.153] | +212.414 [164.159,260.669] | 0/6 |

延后相对立即汇合的普通净结果更慢；相对fixed没有改善证据，区间跨零，不能称已确认稳定退化。三种Sparse均0/6完整请求回本，相对Full分别慢1.923%／2.086%／2.441%。保留fixed post为主要Sparse基线，新两路保留功能和负结果，不替换基线。

Finish均值Full/fixed/立即/延后为0.173/0.610/0.640/0.669ms，延后比立即仅多0.0288ms；本次负结果不是大量费用移到末代排空。三层首次Graph Host范围均值12.743/10.648/10.076/12.800ms，延后比立即多2.725ms且区间跨零，不能作为+28.087ms Decode差额的完整解释。普通重复仍存在百毫秒波动，所有样本保留；未因结果追加块或删除离群值。资源与延迟账不强行闭合。

### 13.8 期限、选点诊断与容量

Verified：每条新路两组×三层×六calls，共36个选点；call257明确没有下一消费者。两路各30个有后继消费者的选点均未观察到评分/成熟计算晚到。延后路排除首步后的24个有后继选点，branch_done早于consumer_arrival 31.728—34.622ms，均值32.640ms。这是当前执行中的已观测计算完成余量，不是保证可获得的隐藏时间或算法绝对slack。

更关键的是，立即汇合路全部36点的branch_done也早于post_join_arrival，非首步平均早11.878µs。选点没有显示评分/成熟计算尚未完成而使post明显迟到；不等于功能事件或等待本身零费用。分支完成标记、功能ready和主Stream等待处理也不能混为同一事件。

非首步branch_start→branch_done事件跨度为立即122.914µs、延后115.917µs；post提交Host跨度208.054/193.117µs，consumer提交12.015/15.657µs。Host计时从_check_decode之后才开始，立即路选点还在post内多记录两个诊断事件，因此不能把约15µs差值当普通Host节省。事件跨度不是Kernel活动，未采集真实kernel并发或后续模型活动窗口，不能据此确认有效重叠、竞争或普通关键路径归因。

源码可确认：两路MLP和融合成熟的Host提交仍在同一Python forward hook内，提交完才返回后续网络；延后的是设备汇合，并未把Host提交工作移出该调用链。这个事实与“立即汇合前分支计算已经完成”的选点观察相容，但不能据此给普通差额分配纯Host成本或宣布Host为唯一瓶颈。

独立memory记录中两条新路完全一致：相对fixed，afterPrefill allocated增加24KiB，对应三个固定输入槽；afterDecode allocated及Decode峰值增加8.1484375MiB，reserved增加22MiB。扣除输入后的8.125MiB未直接定位分配来源，不命名为workspace。三层KV池仍16384000B，Full为53489664B；三层原生历史释放仍48MiB，全请求峰值仍由Prefill主导。单次独立memory不证明更长输出的所有临时资源有界。

848次资源样本覆盖运行，间隔中位2.003s、最大2.651s，无foreign/unresolved GPU PID；每次普通请求覆盖4—5个样本。各路普通样本SM频率中位均1410MHz，最低1125—1155MHz；可用显存至少22628MiB，无容量不足证据。Host全局I/O PSI full avg10均值约0.076%—0.119%，仍是滚动背景指标，不是请求stall比例。采样不排除Host抖动、未采样干扰或精确频率/竞争效应。

### 13.9 当前研究判断与停止点

Verified：保守分支在真实三层路径保持了选择和生效边界，末代完整计费；选点期限能够满足，但延后汇合没有转化为普通净收益，相对立即汇合反而更慢。本次并非功能错误、尾部漏账或制品缺失造成的“假负结果”。

Unknown：当前Host提交空隙、真实GPU活动交叠、共享资源竞争和频率变化各自贡献；既有表不能解释完整普通差额。完成得早不等于工作被其他模型计算隐藏，合法生命周期窗口也不等于该候选能够利用它。

Proposed：若继续讨论，先决定是否研究Host提交组织，或取得少量真正kernel活动来区分分支已在提交期间完成与竞争效应。它们不是本轮自动执行任务。按预定停止条件结束当前候选，不继续堆叠Stream、拆窗口或追加长输出/全层实验。Full与Sparse仍首次第3个生成token分歧；功能保持不等于质量等价。本轮不提交/push或更新Drive，等待用户决定下一步。

## 14. 并行负结果的定向原因调查（2026-12-02）

### 14.1 新授权与需要区分的解释

用户在§13完成后明确授权查明为何多轮并行未获收益。本轮进行必要的观测实现和真实模型诊断，不把旧停止点当成禁止当前新授权，也不新增调度优化、改变算法或重新选择旧普通样本。

调查区分三类解释：Host在原hook内提交评分/成熟，使后继模型Kernel尚未进入队列；后继工作已提交却受显式或隐式依赖阻塞；实际发生重叠，但GPU资源竞争使主模型变慢。三者可能并存。另保留观察工具、首次Graph、尾部排空及普通波动等解释边界；不把等待API跨度当GPU stall，也不把“分支已完成”当“已经被模型隐藏”。

Verified：当前Host仍依次提交固定hidden复制、MLP各算子、融合成熟及ready后才返回后续模型，切换CUDA Stream没有创建并行Host提交线程。现有制品不能量化它在普通差额中的贡献，也不能确认资源竞争为根因。

### 14.2 工具能力、最小插桩与对照

node01已有Nsight Systems 2024.6.2，无需安装。已在GPU1运行独立小能力检查：实际捕获一个Graph replay的两个内部Kernel、辅助Stream两个Kernel及主流额外Kernel，五个GPU活动均关联到CUDA API；主/辅助stream ID不同。能力结果仅证明工具可见性，不推广为真实模型覆盖或无扰动。

复用`sparse_kv_timeline.py`和单路执行器，新增`--launch-observation none/nvtx/nsys`及`--launch-window`，默认none。NVTX标记覆盖decode step、被接管三层attention/o_proj/FFN、整个post、Predictor、Mature、backend及consumer/join；保留Host perf端点括号供Nsight时钟关联校验。CUDA API、真实Kernel、Graph节点、内存活动及Event关系由Nsight提供，不再记录百万级Torch算子/分配事件。

捕获第124—132步，重点分析128—130步，避免直接以窗口启停点作为稳态选点。Nsight模式在窗口结束一次全设备drain再stop，显式记录工具时间和同步计数；NVTX-only不增加捕获API或同步。原算法、MLP、融合W128和三种Sparse调度保持不变。新的观察模式在旧普通配对及完整请求Trace入口被拒绝，避免污染O。

本地150项相关回归通过，另补两项普通入口防污染检查；新增CPU观测测试文件21项通过，无实际CUDA初始化。源码经过自审、交叉审查及AST/diff检查；Nsight SQLite分析以整数纳秒校验Host括号、API/Kernel/Graph关联与Event代次，未知覆盖和普通因果成本保留Unknown。

### 14.3 执行合同与启动位置

已同时检查algorithm和algorithm_new；前者GPU均有占用，node01 GPU1空闲。继续使用同一A100-PCIE 40GB、既有Torch2.10/cu128、Transformers5.0.0、Triton3.6、FA2.8.3.post1独立环境。

对fixed、post_aux_join、post_aux_deferred进行两组顺序对称的观察对照，每组每路各有一个无标记O、一个仅NVTX的M和一个Nsight短窗口T，共6个O、6个M、6个T；每个worker先有一个普通请求预热，模型在该worker内常驻，预测器/窗口/Cache/Graph仍按请求重建。它们用于检查工具扰动和机制，不能代替§13的六块48次正式O性能结果，不据此追加显著性样本。

本地目录`analysis/experiments/co_design_kvzap_launch_diagnosis_node01_20261202_r1/`；远端`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261202_launch_diagnosis_node01_r1/`，228个实际源码文件快照位于`code/`。北京时间15:55:01在`kvzap:launch-diagnosis-1202-gpu1`（`@156/%156`）启动；能力检查独立窗口为`launch-cap-1202-gpu1`（`@155/%155`）。当前实际Kernel关联、局部扰动及根因判断待制品审查，不提前宣布查明。

### 14.4 完成情况、功能复核与证据位置

Verified：主观察于16:04:29结束，补充完成顺序探针于16:18:32在`kvzap:launch-events-1202-gpu1`启动、16:22:14结束，两条流水线均退出0。主观察30个请求包括12个预热、6个O、6个M、6个T；补充16个请求包括4个预热、4个O、4个ready_query和4个event_order。两组均反转候选顺序；补充组内同时反转观察模式顺序。未运行新的调度候选或改动算法。

46份摘要逐项核对冻结合同、token、无oracle、JIT、post代次、launch/join、末代排空与closed状态，全部吻合。46份终态共736个Tensor、594341022B，CPU逐值核对finite、shape/dtype及各自冻结参考，全部精确一致。借用参考的selected终态字段不独立计作选择验证；这些检查也不证明Sparse与Full质量等价。主运行86项远端单元无失败/skip，补充探针31项CPU单元通过。两份228文件的实际远端源码树分别与各自启动归档逐字节一致；补充归档与当前工作源码一致。

主运行284个、补充111个两秒资源样本均未见foreign/unresolved GPU PID；这不排除Host抖动或未采样干扰。主/补充采样间隔中位约2.001/2.003秒。环境及GPU身份保持，未安装依赖。`received/`共637102008B（约608MiB），包括原始`.nsys-rep`、SQLite、46份终态及两份执行源码树，远端原件继续保留。

复核入口为同级`review_functional.json`、`review_nsys.json`、`review_group0.json`、`review_completion_probe.json`。各T目录的`analysis.json`可由`tools/analyze_kvzap_launch_trace.py`从原始SQLite复算；逐点活动见`review_group0.json`及各请求`launch_observation.json`，完成探针复核保留汇总及请求索引。§13普通六块结果仍为性能主档，不能把本轮少量工具对照追加到它的统计中。

### 14.5 真实活动：当前分支在后继模型提交前已完成

Verified（以下限定在T捕获窗口）：六份Trace的Host perf端点与NVTX括号交集校验通过，GPU活动沿Nsight提供的CUDA API关联进入同一工具时间轴，未通过时间戳数值相近自行对齐。每份fixed/aux捕获19530/19557条GPU活动，均有API关联；162次backend Graph replay均看到5个内部Kernel，重点54次replay共270个Kernel。覆盖与关联成功不等于已证明全局绝对零丢失，设备物理时钟关联精度仍Unknown。

重点分析两组×三路×三层×call128—130，共54个前端实例，每次均有原MLP四个Kernel及融合成熟一个Kernel。aux的36次前端确实在stream33，后续模型在stream7，排除“实际仍在同一Stream”的实现错误。**全部54点前端最后一个Kernel结束早于后继模型第一个CUDA launch的Host提交；从前端首Kernel到末Kernel的整个跨度内，未见其他主Stream Kernel，和后继残差/FFN的实际Kernel重叠为0。**

下表只汇总T内已捕获活动，单位µs，不能填入普通O成本账本：

| 选点均值 | fixed | 立即汇合 | 延后汇合 |
| --- | ---: | ---: | ---: |
| 前端5个Kernel累计活动 | 24.663 | 28.713 | 27.648 |
| 前端首Kernel开始至末Kernel结束 | 151.353 | 146.481 | 138.958 |
| 前端结束至后继模型Host提交开始 | 27.643 | 56.364 | 36.415 |

151/146/139µs的跨度不是GPU计算工作量，其中包含小复制、提交间隔及排队等；不能用跨度减Kernel累计就统一命名为CPU时间或GPU空闲。未捕获活动的区间也不默认设备无工作。

一个实际例子是g0延后路layer17/call128，以post入口为0：Predictor Host在76.839—220.519µs，四个评分Kernel在139.478—219.831µs；Mature Host在234.039—273.519µs，成熟Kernel在271.608—275.480µs；post到289.979µs才返回，后继残差直到308.439µs才开始Host提交、319.032µs才在GPU执行。分支已经结束，后继模型尚未被提交，因此不能与这段分支重叠。FFN的Host范围更晚，在490.059—661.119µs。相应原始活动图见[选点时间线](../experiments/co_design_kvzap_launch_diagnosis_node01_20261202_r1/timeline_l17_u128.png)，图中未画D2D/Event的空白不解释为GPU空闲。

源码与活动吻合：`PostAuxKVzapFrontend.forward_hook`仍在同一Python post-hook内依次提交hidden复制、事件、四个评分Kernel、成熟Kernel及ready，之后后续模型Python代码才能继续。CUDA提交是异步的，但小Kernel可在Host继续提交其余工作时完成。**更换GPU Stream和推迟设备join，没有移走阻挡后继模型提交的Host调用链。** 单Host线程可以提交有效并发；本轮缺少的是此实现中及时进入另一队列的后继工作，不能推广为单线程必然串行。

### 14.6 工具扰动与补充完成顺序证据

Verified：Nsight并非轻量到可以忽略。本轮T请求约15.8—16秒，O约8.8—8.95秒；捕获start约1.8—1.9秒、stop约3.85秒，均单列记录。中心步Host范围T/M为1.443—1.593，Predictor Host为1.389—1.556。即使避开启停点，仍有明显局部扰动。不能只凭T内零重叠，宣布普通O所有步绝对零重叠，或把这些µs乘以771解释普通差额。

为检查是否只是重型捕获改变顺序，增加两种互补的小探针，仅选call128—130及三层，不启用Nsight/NVTX/模型模块Hook；各模式两组×两路×九点，共36点：

| 探针 | 实际结果 | 自身负担和结论边界 |
| --- | --- | --- |
| ready_query | 原post返回后查询既有功能ready，36/36为True | 返回后2.10—15.81µs才开始query；query中位4.28µs、范围3.78—30.05µs，不能等同于返回瞬间已完成 |
| event_order | 原成熟后aux done标记均早于原post返回后的owner post_exit标记，36/36为正；间隔15.36—25.60µs，中位19.456µs | 两次record的Host中位6.640/4.755µs，仍可能掩盖很小的普通重叠 |

ready_query不增加GPU Event；event_order每请求在Setup预建并记录18个事件、做一次owner Stream同步，窗口内18次record，没有新增wait/synchronize/query。两者均未改原功能事件等待；probe计数和额外费用保留在sidecar。新增的CPU伪设备单元检查覆盖这些行为，31项通过。

event_order还需区分两路：立即路原有owner等待功能ready，本来就保证aux done先于owner post_exit，不能将其18点独立当作Host提交限制证据。**延后路当代post没有该owner等待，其18/18正间隔才提供额外的完成顺序支持（15.360—23.552µs，中位17.408µs）。** ready_query查询是否已经完成，不因立即路提交了设备wait而自动为True。

**这组较小观察与T和源码共同支持“分支在Host尚未放行后继模型时已接近或已经完成”，而不是只由Nsight一个重型工具得出的结论。** 它仍不是无观察器的零扰动证明，无法排除普通请求几µs级重叠，也未取得所有token/所有层的逐Kernel证据。

### 14.7 为什么可以更慢：新增工作没有换来已观测的隐藏

Verified：相对fixed，每份aux Trace的27个接管层/步（含消费者入口）多出27份8192B hidden D2D复制、54次EventRecord、54次StreamWaitEvent、108次StreamIsCapturing，即每个接管层/步多一次8KiB复制和九个CUDA API操作。原有每次1024B及16B的两个小D2D也迁到aux，没有H2D/D2H。立即与延后两路总工作相同，只改变join位置，因此这些额外操作可以解释“辅助机制需要支付新费用”，**不能单独解释延后比立即多30.944ms**。

活动关联、源码及完成探针没有发现错误Stream或错误Event代次；T捕获的稳态CUDA API中未见新增Host等待GPU完成的同步API或cudaMalloc/cudaFree，不据此排除框架/驱动锁及缓存分配器行为。T内唯一的DeviceSynchronize是观察器规定的捕获尾drain。等待API有Host执行费用，但其跨度不是GPU等待长度。g0中最后QKV至Graph首节点的选点均值fixed63.076/立即89.199/延后79.041µs，也不支持“延后把大量等待搬到了QKV后”这一具体解释。

当前三个待检验机制的判断为：

| 机制 | 本轮判断 |
| --- | --- |
| Host先提交完整前端，后继模型迟到队列 | Verified：源码确定，T54点及两种较小探针支持；当前并行未兑现的主要解释 |
| 前端实际尚未完成，join/隐式依赖大量阻塞后继模型 | 当前中心选点不支持；不能据此排除首步或其他未观测位置 |
| 前端与模型同时执行，资源争用抵消收益 | 中心T窗口未出现实际重叠，不能作为这些选点的主解释；其他时段及普通请求精确竞争仍Unknown |

“下一消费者还有约32ms”只给出了完成期限余量，不能创造已经错过的当前FFN重叠；而且该32ms来自含原post的实际路径，不是可直接全部用掉的空闲。需要分别分析Host最早可提交、设备数据ready、物理槽覆盖、DROP发布和下一Reader期限。当前候选确实延后了消费者等待，却未使后继模型提前到能与前端形成所期望重叠的位置，也没有减少原评分/成熟的Host提交工作。

### 14.8 普通差额残差与研究判断

Verified：§13六块普通结果保留，延后−立即的Decode＋Finish为+28.116ms、请求为+30.944ms。本轮没有得到其全部因果分摊。对旧原始阶段复算，Decode差额约28.087ms，已记录首次Graph差约2.725ms；分块也不共同变化，例如某块Decode多62.349ms而首次Graph只多0.331ms。不能把整个差额归到首次Graph，或把“剩余差额”自动算成CPU。

独立worker首个post可达16—29ms，后续约0.2ms，但两组首post差方向不一致，不能将其当作稳定30.944ms来源。当前Setup未预执行aux MLP，首次CUDA模块/库准备可能进入Decode；普通数据缺少首步前端分项，具体贡献Unknown。§13新增8.125MiB存储与[PyTorch 2.10 cuBLAS默认workspace实现](https://raw.githubusercontent.com/pytorch/pytorch/v2.10.0/aten/src/ATen/cuda/CublasHandlePool.cpp)相容，是有源码支持的来源推断，未追踪到实际allocation，不能据此命名全部费用，更不证明每个常驻请求重复支付冷准备成本。

补充探针worker中的少量O反而出现延后−立即请求−19.153/−75.733ms。它们用于工具对照、两路分属不同worker，与旧四路混排常驻块组织不同，既不能与旧六块合并，也不能推翻旧统计。这说明30.944ms不是已经被证明的固定机制税；需保留已确认实现机制、可能费用来源、未归属普通差额三层。

**研究结论：** 已从“可能有提交负担”推进到具体的源码—CUDA API—真实Kernel—较小完成探针证据链。当前候选让GPU前端换了队列，但Host仍先提交完前端，后继模型来不及与它形成有效重叠；新增复制、事件及状态检查没有换来已观测的隐藏。因此算法上允许并行与当前实现收益失败可以同时成立。这是当前候选的实现组织问题，不是算法成熟期限无用、GPU不能并行或需要专用硬件的证明。

**Proposed（讨论项，未实施）：** 下一候选若获授权，应首先改变可并行工作何时进入GPU队列，例如先使后继模型工作入队，再提交有界分支，或减少前端的逐算子Host提交。需保持原hidden、环覆盖安全、DROP生效边界及尾部完整计费；后续真实Kernel应出现有效重叠，普通O才可判断收益。暂不继续堆叠Stream、扩槽、拆算法或开发新的Kernel。本轮仅新增观察/分析代码和研究记录，未提交、push或写回Drive。

## 15. Host提交组织候选：迟提交与原MLP Graph（2026-12-02）

### 15.1 本轮授权与对照目的

用户明确授权尝试解决§14查明的提交组织限制，并判断哪些机制有效。当前仅证明了选点的提交限制，尚未把全部普通差额归给CPU，也不能据此宣称GPU计算或资源竞争已无影响。本轮不改变算法选择、评分输入或成熟生效时机，实施两个正交开关，分别检查后继工作入队时机和前端提交次数。

六路为Full、冻结fixed post、原post_aux_deferred、新post_aux_after_ffn、新post_aux_graph和两者组合post_aux_after_ffn_graph。原立即汇合负结果保留，不额外加入本轮主矩阵。所有新Sparse仍接管层0/17/35，其他33层原生Full；真实Qwen3-8B/BF16、官方Predictor、阈值−4、W128及4K/257步不变。

### 15.2 实现与安全边界

复用`PostAuxKVzapFrontend`和单路执行器。after_ffn路径在原attention post-hook检查本代状态、把原hidden复制到固定输入槽并记录fork；此时只标记prepared，不推进post_call、不发布新DROP。当前decoder的block forward-hook在本层残差/FFN已被Host提交后，才提交原MLP、融合成熟和ready，最后发布本代post。下一同层QKV后的真实consumer入口仍等待本代ready；Finish完整排空末代，不虚构下一消费者。

缺失block hook时，下一消费者或Finish拒绝继续，不能将上一代ready视为本代完成。固定hidden下一次覆盖受上代ready约束；prepare之后不在普通路径保留native hidden引用。验证路径先检查输入副本与原hidden exact，再用副本做官方评分对照；Prefill仍走原完整长度MLP及窗口初始化。

Graph路径只捕获原`Linear → GELU → Linear`，每层持有独立静态输入、输出及Graph。三次MLP预热、capture、库准备及同步均在每请求Setup内计费；之后在辅助Stream replay，Mature仍按动态cursor单独提交。没有把W128更新捕获成固定cursor的错误Graph。原MLP及数学运算未更换，aux FIFO保证静态score输出先被成熟读取再被下代覆盖。

`LaunchTrace`将after_ffn的prepare与实际post提交分开，并包围实际`_predict_scores`，兼容MLP Graph。分析器按NVTX关联分别检查原后端Graph五Kernel和Predictor Graph四Kernel，保留其他主Stream活动的实际重叠并集。旧ready_query/event_order探针暂拒绝新模式，避免在prepared阶段误读上一代ready。

### 15.3 普通执行、工具对照与完整计费

复用配对执行器的常驻模型合同，每个请求仍重建前端、Cache及Graph，Setup、Prefill、Decode、Finish均在请求内；模型加载、预热和显式回收分别保留。六个独立进程块轮转顺序，各块每路一次请求预热后执行正/逆两次正式普通O：共72次O、36次预热，另12次resident reset check。主指标为Decode、Decode＋Finish、完整请求、请求＋回收；保留候选相对原deferred/fixed/Full的配对差值与两个开关的2×2对比，不把token充当统计重复。

完整性能之前先执行GPU小验证、192-token/130步真实模型smoke、每路首次JIT、4K/257步validate及无oracle check，再逐值核对冻结参考。六路私有memory测量独立执行。首次JIT与普通稳定JIT分别检查；不会将Graph准备从Setup移到账外，也不会只用Decode改善宣布请求回本。

普通O完成后，四条分支各执行一组独立O/M/T：普通、NVTX-only与第124—132步Nsight窗口，中心128—130步分析。每个控制/Trace worker先有普通预热；这些额外O只检查工具扰动，不并入72次正式样本。Graph内部Kernel、时钟关联、活动缺口及工具启停/同步费用继续单列。捕获重叠不自动证明普通收益，普通收益也不自动证明并行机制成立。

### 15.4 本地验证与运行位置

Verified：本地`test_kvzap_single_path.py`和`test_kvzap_post_aux.py`共120项通过，包含四个新GPU小验证组合，检查258步两次环回、原hidden改NaN后的保护、逐步窗口/成熟/DROP与实际Reader输出、终态KV/position和完整排空。其中一个组合启用真实输入复制及官方score验证。GPU小验证不是完整Qwen3或性能证据。

观测及完整请求分析相关104项回归通过；配对执行器旧/新协议、平衡顺序和2×2统计亦在CPU测试中通过。分析器以合成双Graph/复制/late-post案例核对17µs已知重叠，并重算六套旧真实capture的54点，旧关系不变。源码和运行脚本经作者、主代理与交叉审查，228文件AST、`git diff --check`及`bash -n`通过。

已同时检查algorithm和algorithm_new，前者均有占用，node01 GPU1为空闲A100-PCIE 40GB（UUID `GPU-1e39b4bf-5d45-c1da-67ac-996f3c63d552`），可用显存40310MiB，Host可用约693GiB、目标文件系统剩余5.4TiB。复用已有独立Torch2.10/cu128、Transformers5.0.0、Triton3.6、FA2.8.3.post1环境，未安装或修改依赖。

本地实验根`analysis/experiments/co_design_kvzap_host_submit_node01_20261202_r1/`；远端根`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261202_host_submit_node01_r1/`，228文件执行快照独立位于`code/`，与当前源码逐字节一致。此前Full/fixed/原deferred proof保留作冻结功能对照，旧实验目录不改写。启动及完成状态以同级`launch_receipt.json`、远端阶段及终态制品为准；新三路真实模型正确性、普通收益与实际并发在制品复核之前均为Unknown。

已于北京时间17:12:54在`kvzap:host-submit-1202-gpu1`（`@158/%158`）启动独立流水线；这只证明已启动。按项目长任务约定，不反复轮询或追加候选，完成后须读取实际报告、原始终态、普通配对结果和Trace issues再判断哪些机制生效。

启动后单次检查：preflight于17:13:16通过，确认实际目标版本、GPU UUID及冻结输入；当前在unit_checks，尚无终态exit文件，不能称真实模型或性能已通过。

### 15.5 r1因中途外来GPU活动停止，r2独立重跑

Verified：用户报告运行报错后，读取实际`exit_code=1`、阶段日志和资源原始采样。r1于17:20:32停止在`post_aux_deferred_validate`阶段结束后的resource gate；该模型进程PID3834417的summary/log为PASS，异常来自资源保护，不是模型数值断言、Graph执行或OOM错误。资源采样自17:20:01.452至17:20:31.382共16次持续看到GPU1上的另一PID3835059，其显存逐渐增加到约3GiB。后续实际`ps`及`/proc/stat/status/cmdline`确认它于17:19:51启动，是PPID3786976下的FSC147独立训练进程，不是已注册pipeline的后代。监控按PID、启动时间及祖先关系分类，此次门槛正确拦停，不放宽或删除冲突记录，也不终止外来任务。

r1原始目录和全部失败账单保留；已取回15份摘要、阶段/异常日志、158项无失败/skip的单元XML及228个资源样本，复核入口为本地实验根`failure_review.json`。7份smoke均生成PASS摘要；Full/fixed的4K validate/check完成，原deferred的4K validate模型本身完成但资源门槛失败。新三候选的4K验证、reset、72次正式O、显存和Trace尚未执行，没有可用的正式性能结果。本轮错误审查没有重新取回终态Tensor做独立数值复核，不将summary PASS扩展成整轮验收。

已重新同时检查两台服务器：algorithm仍有占用；node01 GPU3为同型号A100-PCIE 40GB，40310MiB空闲且无计算PID。r2使用独立根`analysis/experiments/phase2/20261202_host_submit_node01_r2/`、UUID `GPU-6f7880e3-9b75-81cb-3abb-98e950db4989`，本地根相应为`analysis/experiments/co_design_kvzap_host_submit_node01_20261202_r2/`。仅修改新运行脚本的输出根和物理UUID，以及`measure.py`的本轮proof/JIT根；复用同一份228文件代码归档，模型、Predictor、请求、阈值、算法和资源门槛均保持。语法与路径差异已经复核，不存在需要修补的模型代码错误。

r2全部单元、smoke、各路first-JIT/validate/check、reset、预热、72次O、memory和工具对照从头独立执行，不将r1通过阶段复制成r2执行，不拼接不同GPU或失败尝试的计时。旧Full/fixed/原deferred仅继续作为同型号环境的冻结功能参考。r2启动和终态仍以新的回执和实际制品为准；本轮候选性能与实际并发仍Unknown。

r2已于北京时间17:25:47在`kvzap:host-submit-1202-r2-gpu3`（`@159/%159`）启动。独立metadata复核另确认r1 smoke实际原score/window各1572次、Attention/QKV/投影各1560次检查及本轮参考路径一致；本地本轮未取回PT，此结论仍限定metadata。r1残留`resource_gate.json`的PASS只截至冲突前sample202，不覆盖sample213—228的冲突和最终失败。

r2启动后单次核对：实际GPU3/匹配环境预检、unit_checks/unit_gate、fixed及after_ffn smoke validate/check已完成，正在smoke_post_aux_graph_validate；未见exit或resource_conflict文件。此时普通O仍未开始，不据此提前宣布实验通过。

### 15.6 r2结果审查：监视查询超时，正式计时未开始（2026-12-03）

Verified：按用户要求检查远端结果，r2实际于2026-12-02北京时间17:33:39以exit1结束，最后阶段为`post_aux_deferred_check`。不是仍在运行或已经完成72次普通测量。该模型进程生成PASS摘要及终态，但没有阶段`_PASS`；完整correctness_gate、reset和普通性能均未进入。

直接失效链为：资源监视器的全卡`nvidia-smi --query-compute-apps=gpu_uuid,pid,used_gpu_memory`超过7秒，`TimeoutExpired`逃出采样循环；监视器写入`FAILED`及`resource_conflict`（reason为`resource monitor failed`）并退出。模型检查独立完成后，`run_child`调用资源门控，首句`kill -0`发现监视PID已不存在，shell因此停止。此次不是r1已经证实的外来训练冲突，也没有模型数值断言或OOM错误。造成查询延迟的具体Host/驱动原因仍Unknown，不把它归为候选并行化的性能负结果。

221个有效采样覆盖17:25:49.733—17:33:13.035，间隔中位2.002874秒、最大4.702049秒，未见foreign/unresolved PID；之后没有成功样本。以同节点已记录的perf_counter_ns核对，最后一次check请求在末采样后15.032681秒才开始，持续9.974606秒，整个请求均处于资源观测缺口。不能把缺口当GPU空闲或无竞争；也不能把该check耗时当普通O结果。监视器精确失败时间未记录，不从文件mtime反推。残留`resource_gate.json`的PASS仅截至sample220，不覆盖最终失败。

核心制品已完整取回本地r2的`received/`：16份summary、13份terminal、228文件实际执行源码以及四个运行脚本和日志，合计195705898B（约186.6MiB）；Triton缓存二进制和原归档仍保留远端，本地启动归档亦保留。三个独立CPU复核入口为`review_protocol.json`、`review_tensors.json`及`review_resource.json`。实际执行源码、启动归档和当前工作源码逐文件bytes一致，没有重新计算哈希或运行模型/测试。

| 项目 | 已核对结果 | 边界 |
| --- | --- | --- |
| 远端单元 | 158项，零failure/error/skip | 不替代完整Qwen3性能 |
| 三新候选smoke | 192-token/130步，validate及无oracle check与fixed的合同、token、逐步DROP/check记录一致 | 未完成新候选4K/257步验证 |
| 原三路4K功能 | Full、fixed、原deferred的validate/check均生成，冻结合同/轨迹及终态数值一致 | 最后deferred check未通过阶段资源门槛 |
| 累计实际验证 | Attention、QKV、投影各3873次，score/window各3120次 | 不计无oracle请求的借用字段为独立选择验证 |
| 终态独立数值复核 | 13份PT/175612685B/196个Tensor，17组共260次Tensor比较全部finite、shape/dtype及数值exact；CUDA未初始化 | Full只对自身冻结轨迹；selected借用字段单独不构成选择证据 |
| 新候选4K及完整功能gate | 未执行 | 不能宣称六路功能验收完成 |
| 正式O／预热／reset | 0/72、0/36、0/12 | 无新性能统计，不能补入旧六块结果 |
| memory／O-M-T工具对照 | 均未执行 | 无新增容量、实际重叠或工具扰动结果 |

16份摘要具体为7份validate、6份check、3份first-JIT。三个新候选的smoke中，prepare/copy/launch/join每层130次；late两路decoder提交130次，graph两路build1/warmup3/replay130，consumer129＋terminal1，closed/drained成立，无oracle check未增加验证等待。这证明已执行小规模路径保持了功能，不能回答其普通请求是否比fixed、原deferred或Full更快。

**Unknown：** 新三候选完整4K功能、普通净收益和实际Kernel重叠，仍须完成原实验；现有数据没有证明新候选有效，也没有证明其负优化。已完成数值证据继续保留，不因监视失败统一丢弃。

**Proposed（未实施）：** 后续先修正资源观测的单次查询失败处理，区分真实外来PID与观察器不可用，明确记录查询失败、未观测区间并采用有限恢复预算。在重新接纳计时请求前必须恢复新鲜观测；若缺口覆盖正式请求/块，则保持无效状态，不能用重试成功回填期间无干扰。全卡查询是否可安全缩小到目标GPU、以及超时的底层原因仍需单独核对。不能简单关闭资源门槛或无限延长等待。本轮仅取回、CPU复核及更新研究记录，未修改实现/环境、启动新实验、提交/push或写回Drive。

### 15.7 GPU4独立r3与资源监视恢复（2026-12-03）

用户明确授权在GPU4重跑，并调整7秒监测期限避免单次查询抖动使监视器失效。本轮仅修改新r3的实验监测/启动/计费检查，不改模型、Predictor、成熟逻辑、三候选或72次普通O的定义；228文件模型执行归档与当前源码逐字节一致。r1、r2原始失败目录及账单保留，不恢复覆盖或拼接样本。

已同时检查两台服务器，按用户指定选择algorithm_new/node01物理GPU4：A100-PCIE 40GB，UUID `GPU-e8df4311-a158-0d38-d2de-0c096b18fd47`，重查时40310MiB空闲、无计算PID。目标GPU的`-i UUID --query-compute-apps`在本机实际执行成功，约0.146秒；状态查询约0.154秒。[NVIDIA nvidia-smi文档](https://docs.nvidia.com/deploy/nvidia-smi/)支持按指定GPU身份查询，但缩小查询不保证消除全部驱动延迟，r2超时底层原因仍Unknown。

监测改为每次查询30秒期限、每轮采样最多两次尝试，第一次失败后记录RECOVERING和一次可中断退避，再重做该轮目标GPU采样；恢复后回到RUNNING。连续两次失败仍为FAILED。观察器故障与真实外来PID分别记录，外来PID仍写sticky conflict并拦停。30秒是本轮容忍短时查询延迟的运行参数，不是已经验证的最优值或根因修复。

失败查询、耗时超过6秒的成功查询/采样及超过6秒的成功采样间隔，均记录明确的未观测区间。区间从上次可靠采样开始覆盖至恢复后的成功采样结束，不将中间视作空闲；重复原因可有重叠，不能相加当延迟成本。正常采样周期仍约2秒，6秒为本轮资源覆盖判据，三候选与Full/fixed/原deferred一致适用。

阶段边界允许最多150秒等待恢复，覆盖两个查询、两次尝试的有界预算；仍要求RUNNING且成功样本新鲜。阶段结束后必须取得该结束时点之后才开始的新成功采样。六个正式`block_0`—`block_5`还按完整进程块的`[start,end)`拒绝任何相交缺口；恢复不能抹去历史缺口，不能静默补块或挑选请求。跨文件可见性检查要求gap完整行数覆盖status声明，不能因NFS旧快照或半行记录误放行。完整块门槛比仅检查逐请求更保守，亦可能拒绝仅影响预热/加载的失观块；本轮不据此改变样本合同。

这些等待在模型请求之外，单列`resource_gate_history.jsonl`和`resource_stage_gates.jsonl`；源请求的Setup/Prefill/Decode/Finish、加载、预热与回收账单不变。阶段前idle检查亦缩小到目标GPU、30秒期限/有限重试；初末完整GPU快照加有限期限，避免相同工具在其他启动位置无限阻塞。最后accounting重新核对六块边界、成功采样及历史gap，不能只凭最后RUNNING状态接受整轮。

Verified：最新24项stdlib CPU故障注入测试全部通过，覆盖一次超时恢复、两次失败、慢成功查询、PID重用/外来PID、历史缺口、after采样起点、半行/NFS可见性及SIGTERM不再提交下一查询。另以真实Python监视进程/实际shell函数配合fake nvidia-smi做两项无GPU衔接检查：健康块正常放行，注入相交缺口的块拒绝且不产生阶段PASS。作者/主代理/独立交叉审查、AST、`bash -n`及`git diff --check`通过。没有重复运行未改动的模型测试；远端流水线仍会从单元、smoke和各路完整验证重新执行。

新本地根`analysis/experiments/co_design_kvzap_host_submit_node01_20261203_r3/`；远端根`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261203_host_submit_node01_r3/`。新监视器设置只能避免单次短暂查询失败立即终止监视，不能保证持续失观或真实争卡时仍完成实验。候选净收益与实际Kernel重叠仍须完整普通O和Trace制品复核，启动不视为成功。

r3已于北京时间2026-12-03 10:32:53在`kvzap:host-submit-1203-r3-gpu4`（`@160/%160`）启动；这是启动回执，未预先认定模型/性能通过。完整执行及制品复核仍待完成。

r3启动后单次检查：monitor_unit、匹配环境/GPU4身份preflight、模型unit_checks及unit_gate均完成；当前smoke_fixed_validate，监视器RUNNING，32个样本、query_failures=0、gap_count=0，未见exit/resource_conflict。后续不反复轮询或重复启动，完整性能及Trace仍待完成后取回复核。

### 15.8 GPU4 r3结果审查：监视正常，原deferred冻结token门槛失败（2026-12-03）

Verified：按用户要求先审完整性及监视，再判断收益。r3于北京时间10:41:39以exit1结束，最后阶段是原`post_aux_deferred_validate`。六路验证未完成，完整correctness_gate、reset、72次普通O及36次请求预热、memory和O/M/T均未执行；没有`paired_analysis.json`或Nsight制品。此轮没有可独立复算的普通Decode/请求统计，不能用validate/check的冷进程或oracle耗时填补性能表。

**监视器在本轮正常运行。** 263个成功样本覆盖10:32:55.145—10:41:39.318，526次查询均指定GPU4 UUID且首次尝试成功。query_failures、retry/recovery、gap和foreign/unresolved均为0；状态/进程查询最大约0.358/0.409秒。成功样本end间隔中位2.000秒、最大2.249秒，38次gate均满足新样本START晚于after边界及15秒新鲜度要求。18个成功阶段有after-gate记录；失败阶段因模型`wait`返回非零未再执行after-gate，不伪造该阶段资源PASS。最终状态`STOPPED`来自退出trap的正常SIGTERM，不是监视器FAILED。

失败阶段有20个连续标记样本（244—263），其中17个采样只见本run验证PID603617，无外来GPU PID。没有该失败请求的summary/request_clock，不能捏造精确请求perf区间；采样也不能排除两次查询之间短暂干扰或共享Host竞争。本轮没有真实查询故障，不能宣称实际运行已触发并验证了retry恢复；恢复证据仍来自§15.7 CPU故障注入。

**直接模型失败是最终生成token列表与同轮fixed参考不相同。** 执行源码`tools/run_kvzap_single_path.py:879`的条件为`reference_tokens is not None and token_ids != reference_tokens`，异常文本为`score scheduling changed the frozen fixed selection trajectory`。它比较的是完整生成token数组，不直接比较DROP。抛错点在请求/Finish结束及若干运行内检查之后、terminal和summary保存之前；远端失败目录确实为空，不是传输遗漏。实际失败token、首分歧位置、对应logits margin和终态因此无法离线恢复。不能将该断言直接解释为DROP规则、MLP数学或某个新优化已经被证明错误。

执行脚本的selection-reference实际指向本轮`r3/fixed_validate/summary.json`；输入前缀、seed42、capacity257、context4096及first-JIT合同一致，没有误指旧proof或不同工作负载的证据。Full和fixed的4K validate/check不仅257个token与r2/r1及原post_aux冻结记录一致，终态KV、logits和相关字段也逐Tensor exact，没有发现参考基线自身漂移。这将问题限定为本次原deferred路径未满足冻结轨迹门槛，尚未确定它属于数值路径差异、执行组织问题或其他原因；不猜测为某个GPU硬件/库原因。

已取回14份成功summary、11份PT及228文件实际执行源码、五份实验根脚本/测试和原始日志，`received/`共165814094B（约158.1MiB）；缓存及原件继续保留远端。三个独立审查入口为本轮`review_protocol.json`、`review_tensors.json`、`review_resource.json`。执行模型代码与启动归档、当前工作源码逐bytes一致。没有新GPU、模型、测试或性能实验。

| 核查项目 | 已有证据 | 未完成或限制 |
| --- | --- | --- |
| 单元与监控注入 | 158项模型/协议单元及24项监控CPU测试通过 | 不替代完整候选性能 |
| 成功验证制品 | 14份summary＝6 validate＋5 check＋3 first-JIT；Attention/QKV/投影各3102次、score/window各2346次实际检查 | 这些计数只统计保存成功制品，不虚构失败请求的验证清单 |
| 终态数值 | 11份PT/149771771B/164个Tensor全部finite，13组196次Tensor比较全部shape/dtype/value exact | 不包括未保存的失败deferred终态；selected借用字段不独立算选择验证 |
| Full/fixed 4K | own validate/check及旧冻结对照exact | 无本轮普通O性能 |
| 原deferred 4K | 最终token对照失败 | 验证不通过，不进入计时 |
| after_ffn／MLP Graph／组合 | 三路192-token/130步validate及无oracle check与fixed一致 | 三路4K/257步尚未执行 |
| 普通Decode及完整请求收益 | 正式样本0/72 | 三种候选收益均Unknown，不能说已加速或负优化 |
| 实际Kernel重叠／memory | 没有执行 | 无新增并发或容量结果 |

本轮监视器的38次gate等待记录仍在独立运行账本，不能计成模型Decode费用或候选优化；不同GPU/失败尝试和旧普通均值不混算。当前冻结fixed仍保留，不能放宽token门槛后把本轮继续称为同一验证通过的实验。

**Proposed（未实施）：** 下一步优先为冻结轨迹失败保存actual/reference token、首差位置及对应必要数值证据，再定位原deferred控制路径的分歧；先区分选择/生效错误与同输入数值差异，验证完成后再恢复三候选的普通比较。当前没有依据跳过原deferred、用小规模PASS替代完整门槛或直接宣称候选无效。本轮只审查并更新现有记录，未修模型代码、放宽门槛、重启任务、提交/push或写回Drive。

## 16. 原deferred冻结分歧的留档与定位（2026-12-03）

### 16.1 授权、GPU选择及无逐步插桩复现

用户明确要求补齐失败记录，定位原deferred/fixed首次分歧、修复并通过完整验证后再继续性能，不放宽任何门槛。GPU4检查时被外来PID619360占用，约12GiB、98%利用率；未干预该任务。用户随后明确允许使用GPU3，目标为同机A100-PCIE 40GB、UUID `GPU-6f7880e3-9b75-81cb-3abb-98e950db4989`，检查时40310MiB空闲。

在单路执行器新增异常路径留档：完整actual/reference token列表、1-based首差、请求/阶段计时和合同、既有逐层完整results（含逐步DROP/posts/checks）、前后端计数及实际/参考终态。Sparse失败快照独立按实际position重建集合及排序KV，不借用reference selected。原token及terminal exact断言继续原样抛出，失败不能生成PASS summary/terminal；留档自身失败只附加snapshot_error及异常note，不遮盖原错误。所有新增GPU拷贝/文件操作仅在请求与Finish完成后的异常路径，正常成功请求不增加逐步观测。

新增9项CPU例与3项既有terminal精确比较检查共12项通过，覆盖首差索引/长度、token及terminal失败留档、实际集合不借用参考、快照失败保留原错误、成功不触发记录。AST、`bash -n`及`git diff --check`通过。没有基于静态猜测添加同步、修改算法、容差、阈值或生成协议。

第一轮在本地`analysis/experiments/co_design_kvzap_deferred_divergence_node01_20261203_r4/`、远端`analysis/experiments/phase2/20261203_deferred_divergence_node01_r4/`独立执行：先重新生成fixed的4K/257 validate/check和各自first-JIT，再做三次独立原deferred validate，参考同轮fixed。每次若模型失败，保留非零exit及完整failure制品，显式标记MODEL_FAILED_RECORDED；诊断脚本完成不等于模型验证通过。整轮不进入性能测量，不用复现中偶然PASS充当修复。沿用r3有限恢复、明确gap的资源监测。

流水线于北京时间11:08:53在`kvzap:deferred-diag-1203-r4-gpu3`（`@161/%161`）启动。第一条原deferred复现模型返回PASS；这仅是一次无新增逐步插桩的诊断观察，GPU4失败根因仍Unknown，后续复现及首差定位未完成前不恢复性能。

### 16.2 GPU3复现及同前缀诊断结果：未复现，不等于修复

**Verified：** r4于11:13:57退出0。重新生成的fixed validate/check与旧冻结token/终态保持一致；三次独立原deferred validate的257个token、逐步posts/DROP/checks和终态均与同轮fixed exact。五份终态共80个Tensor均finite并逐值相同。模型/协议单元129项、监测CPU测试24项通过；152个资源样本、304次首次成功查询，无gap或foreign，23次gate的after/fresh均满足。复核见本轮`review_l0.json`。

r5继续在GPU3独立根`analysis/experiments/co_design_kvzap_deferred_same_prefix_node01_20261203_r5/`运行，11:30:02启动、11:33:14退出0。先做三次独立原deferred无oracle check，沿用r4同轮fixed参考和原deferred证明；三次完整token和终态均exact。它们是自由生成检查，不能与后面的teacher-forced观察混为六次普通请求。两轮至此共有三次validate和三次check未复现GPU4错误；没有运行正式性能O。

同前缀诊断分别执行fixed和原deferred，以fixed生成token强制下一步输入，在call 0/1/128/129/130/257观察36层block输入输出、三接管层QKV/Attention、窗口及后端状态和logits。两路各645个Tensor，字段、shape、dtype及值全部exact。这里只在选点增加Hook/clone，并明确标记`DIAGNOSTIC_ONLY`、独立命名诊断summary/terminal；它既非普通执行性能，也不能证明未选点无差异或插桩未掩盖错误。原summary中的历史free-generation scope文字不能覆盖外层teacher-prefix合同。执行器、比较器及清理均无异常；本地CPU fake检查3项通过。

r5的96个资源样本、192次查询均首次成功，gap/foreign/query_fail均0；17次gate满足after/fresh，五个请求有前后采样括住。监视器STOPPED为正常收尾。原始制品及独立协议、Tensor、资源复核在本轮`received/`与`review_*.json`。另在本地实际GPU执行四种前端组合的258步结束快照检查，4项通过，验证异常快照中的实际selected/KV/窗口/成熟/DROP来自运行状态而非参考借用；这只验证留档机制。

**Unknown：** r3失败的实际token与数值未保存，无法补造其首分歧；GPU3未复现不能推出GPU4硬件、cuBLAS或某个同步错误是根因。没有基于猜测修改Predictor、成熟规则、Stream/Event或任何数值门槛。本轮已修复“失败前不保存证据”的记录缺陷，尚未修复或解释原模型轨迹失败，完整六路验证和性能仍暂停。

### 16.3 回到原失败GPU4的独立复现

GPU4原占用任务自行结束后，重新确认无计算PID、40310MiB空闲；两台服务器资源均已检查，不干预其他任务。新根`analysis/experiments/co_design_kvzap_deferred_gpu4_repro_node01_20261203_r6/`、远端`analysis/experiments/phase2/20261203_deferred_gpu4_repro_node01_r6/`于北京时间11:37:38在`kvzap:deferred-gpu4-1203-r6`（`@163/%163`）启动。

此轮复用r3的unit→三候选短smoke→Full/fixed/原deferred首次JIT及4K validate/check的进程顺序和合同，仅执行到原deferred诊断；如原顺序通过，再做两次独立原deferred validate。生产路径只增加§16.1失败后留档，成功请求没有新增逐步观测；沿用原exact门槛与资源监测。失败立即保留原异常并停止，不进入正式O、memory或Trace。启动后单次核对preflight通过、当前unit_checks，15个样本无query失败/gap/foreign；这是运行回执，复现结果和根因仍待完成核对。

### 16.4 r6复核：Graph短验证终态失败，原deferred阶段未到

**Verified：** r6于11:40:21退出1，最后阶段`smoke_post_aux_graph_validate`。此前monitor CPU24项、项目单元167项均通过且无skip，fixed短validate及after_ffn短validate/check形成三份成功summary/terminal；组合smoke、全部4K/原deferred以及性能均未到。因此r6没有复现或排除r3的原deferred 4K token分歧，它捕获的是另一条Graph候选短路径的终态exact失败。实际228文件执行源码与归档及当前工作源码逐bytes相同，失败不是传输错版本。

这次异常为`frozen selection terminal logits differs`，在192-token Prefill、130步Decode、Finish/drain之后抛出。130个生成token全与同轮fixed一致；它们由call0至129的logits产生，最终call130的logits没有采样进该列表，两项观察不矛盾。`failure.json`、`failure_terminal.pt`均已保存，没有伪造普通PASS制品。actual与正常比较器所用compared_actual的共同字段一致，排除失败快照本身制造这些差异。

| 核查对象 | 实际观察 | 能支持的判断 |
| --- | --- | --- |
| 三层131个post及130步lengths | DROP位、成熟位置、post版本、长度全与fixed一致，三层最终selected也相同 | 没有选择/生效集合改变证据；不能把终态数值失败直接叫DROP错误 |
| 层0/17 | 终态所有共同字段及全部逐步检查统计exact | 这些已存观察未发现差异，不代表保存了每步全部activation |
| 层35 | 逐步误差统计从call1起不同；保留KV最早差异pos193＝Decode call2 | 差异并非仅在call130产生；pos192/call1已被终态DROP移除，不能从终态排除call1 |
| 层35 KV/Attention | 八个head各129行pos193—321均有差，keys maxabs0.25、values1.125、末Attention0.15625 | 存在跨路径数值差异，尚未直接观测首个不同算子 |
| 层35分数环 | 349/1024值不同，maxabs0.0625；全环`score < -4`符号仍相同 | 数值差异未在本段改变这些阈值决定；各自输入上的原MLP/窗口检查仍全部通过 |
| 最终logits | 111427/151936值不同，maxabs0.125；top1同为9131、top2同为4752，margin1.125 | token一致不等于终态数值exact；本次仍按原门槛失败，不放宽容差 |

**监视器正常收尾。** 81个完整资源样本、163条首次成功query，无query_fail/retry/gap/foreign；样本end间隔中位2.003790秒、最大2.130694秒，16次gate的after/fresh均满足。第163条是sample82的GPU状态查询，正常SIGTERM发生于后续进程查询前，故它是已留档半样本，不当完整PID观察或故障。失败请求内有6个完整采样相交，末完整样本结束晚于request end约88.3ms，但其PID查询早于request end约53.9ms；没有请求结束后才开始的完整样本，不虚构失败阶段after-gate或持续无干扰保证。直接退出来自模型exact断言，非监视器失效。

本轮`received/`及`review_protocol.json`、`review_tensors.json`、`review_resource.json`为复核入口。**Unknown：** Graph短失败与r3原deferred长失败是否同源，以及首个不同的模型输入/算子。算法上新Decode score尚未在U1成熟；这限制了算法归因，不能排除物理实现影响。没有证据将原因定为CPU、GPU硬件、cuBLAS、FlashAttention或某个Stream同步问题；未据此添加同步或改算法。

### 16.5 r7定点因果诊断：保持模型路径和exact门槛

用户再次明确要求核对r6、继续定位，修复和完整验证前不启动性能。独立r7仍只诊断：短192/130固定对照与两次Graph自由validate；fixed/Graph在相同输入前缀的call0/1/2/128/129/130观察；然后独立4K fixed validate/check与三次原deferred validate。每个context/路径独立cache，所有reference指本轮对应fixed，不借用失败Graph证明。模型失败保留为`MODEL_FAILED_RECORDED`，观察器失败为`DIAGNOSTIC_FAILED_RECORDED`，不能因诊断流水线完成而升级为PASS；资源/清理异常仍硬停。

只扩展实验根中的现有观察器，增加全部36层norm、Attention、MLP输出与native Q/K/V/o_proj模块输出，以定位第一处不同算子。接管三层的实际V投影使用`aten.linear.out`、验证又重复Q/K模块调用，因此不以这些模块钩子冒充实际QKV；继续从原producer slots保存实际QKV。快照仍在owner上clone、只作用选点，不增加逐步Host读回或新的owner wait，明确保留扰动标签；teacher forcing既非自由生成证明，也非性能O。

观察器3项CPU tiny-model检查、AST、脚本`bash -n`、5段内嵌Python AST及四种诊断状态/清理失败拒绝注入通过，独立代码审查未见启动阻断。生产源码、算法、依赖和原exact门槛不变；没有加入任何猜测性模型修复。

r7于北京时间12:32:50在GPU4、`kvzap:deferred-causal-1203-r7-gpu4`（`@164/%164`）启动，远端根`analysis/experiments/phase2/20261203_deferred_causal_node01_r7/`，本地根`analysis/experiments/co_design_kvzap_deferred_causal_node01_20261203_r7/`。这是诊断启动回执，根因、修复及完整验证仍未完成；脚本没有性能O、memory或Trace阶段。

### 16.6 r7复核：复现原deferred token失败，数值差先于token反馈

**Verified：** r7于12:41:24退出0，含义为诊断脚本完成，**不代表全部模型通过**。短Graph两次自由validate通过，fixed/Graph两次teacher-prefix观察标为DIAGNOSTIC_ONLY；长原deferred三次validate分别为PASS、MODEL_FAILED_RECORDED、PASS。完整原始制品已取回本轮`received/`，约156MiB；协议、失败Tensor、短路径及资源复核分别为`review_failure_protocol.json`、`review_failure_tensors.json`、`review_short*.json`、`review_resource.json`。

长失败实际为`selection_trajectory`，与r3同一门槛。首次生成分歧是第187个token：actual323，fixed11，对应U186输出；U187才第一次消费分歧后的token。失败保存了全部257个actual/reference token、258个post/层及实际终态，没有正常PASS summary/terminal。它证明原deferred在GPU4会间歇违反冻结轨迹门槛，但不能从同类断言推出r3、r6与本轮具有相同根因。

| 观测对象 | 本轮直接证据 | 因果边界 |
| --- | --- | --- |
| 输入与合同 | 4096 Prefill IDs及合同除预期score_execution差异外全同 | 未见输入、参考路径或seed误配 |
| 选择与生效 | 三层258个完整post字典、257步lengths、最终actual selected全与fixed一致 | 包括U186消费的post185，全程没有DROP/长度首差 |
| 原算法oracle | 三层score/window各258次exact，分支最终drained/closed | 当前各自输入上的MLP/窗口逻辑通过，不等于跨路径hidden相同 |
| 层0/17保留KV | Prefill及同输入前缀U1—186逐值相同，首次差为pos4282/U187 | 这些差异从生成token反馈之后才出现，不能拿它们解释最初token分歧 |
| 层35保留KV | 最早差异pos4277/U182；八个head在U182—186已有5行同输入差异，K maxabs0.125、V0.2421875 | 数值差异早于token分歧；尚未保存所有native activation，U182是最早已观察差而非已证明的首个不同算子 |
| 每步误差统计 | 层35首差U182，层0/17首差U187 | 与KV观察相符，统计差不能代替逐Tensor首差 |

目前将定位重点收窄到U182附近、层17 QKV之后至层35 QKV的执行链；这仍是基于已保留KV与统计的范围，不排除更早未保存的瞬态差异。新评分的W128成熟距离和实际全部DROP相同，不能将这些数值差直接归为算法成熟边界改变，也不能将此失败当作并行净收益结果。

本轮短路径没有重现r6异常：六份短终态96个Tensor均与r6稳定fixed逐值相同，fixed/Graph六个选点的2499个Tensor/路（包括新增36层子算子）也全部exact。另以r2/r3同合同八份smoke终态加r6 fixed/after_ffn共十份稳定终态交叉比较，全部同类，只有r6失败Graph为另一类；见r6`review_cross_run.json`。由此排除“r6 fixed单独漂移使Graph被误拒”的解释，不把r7的偶然PASS叫作修复。

资源监视完整收尾：257个完整样本、514条首次成功查询，无declared gap、foreign、query_fail或retry；37次gate满足after/fresh。失败P请求有14个相交完整样本，均仅本轮PID734754，前后样本及child结束后的新采样均存在。没有资源门槛放宽或失观后补PASS。采样仍不排除样本间短暂干扰和共享Host竞争。

**已确认的调度解释边界：** R3 P_validate及R6 Graph_validate在post内加入owner.wait_event(score_ready)，随后非空/非别名torch.equal返回CPU bool，等待对应比较及前驱aux MLP/Mature完成，才返回hook并提交后续FFN。这不是全设备同步保证，但不能用这些validate失败直接证明“Predictor和后继模型kernel并发资源竞争致错”；普通check/O没有这些验证等待，不能反向外推其调度。R3/R6已有GPU快照也无ECC/Remap新增报错，快照没有Xid字段，不能据此归硬件或排除硬件。

**Unknown：** U182第一个不同的实际算子、相同输入是否已经在某个kernel得到不同输出，以及是否存在具体buffer/执行错误。尚无模型修复，完整六路验证未完成，性能仍关闭。

进一步用fixed post0的DROP与保护尾128独立初始化，按源码129-entry map重演257步KEEP追加/DROP复用；未借actual的初始positions，亦未应用终态post257虚构U258。24个head共24367个最终物理位置与失败actual逐项exact，最终集合亦同fixed。由此未发现“selected相同但最终物理顺序不同”的证据；中间瞬态仍须直接观测。R7归档228文件与取回实际源码、五个实验helper逐bytes相同，见`review_source.json`。

### 16.7 r8连续六调用的首张量定位：启动与范围

依据r7的实际首差，将同前缀观察从早期/环绕选点移到连续U181—186，包含U182附近及产生第187个token的U186。GPU4资源再次确认空闲并同时检查两台服务器后，于12:51:09在`kvzap:deferred-first-tensor-1203-r8-gpu4`（`@165/%165`）启动。远端根`analysis/experiments/phase2/20261203_deferred_first_tensor_node01_r8/`，本地根`analysis/experiments/co_design_kvzap_deferred_first_tensor_node01_20261203_r8/`。

复用r7已审查的观察器与未改动生产归档，执行fixed一次、原deferred三次，各自独立模型进程，全部teacher-prefix指向r7长fixed冻结记录。fixed用原`--proof`校验其token与终态，原deferred用原`--selection-reference`，均保留原exact门槛；这些是DIAGNOSTIC_ONLY或明确的诊断失败，不能晋升自由生成完整验证。复用r7对应4K暖缓存，明确不构成新的首次JIT或普通计时。脚本`bash -n`、五段Python AST、诊断状态分类和清理失败拒绝检查通过；没有改变生产API以迁就参考参数。

本轮只为查首个不同Tensor/算子，原始失败与冻结对照保留。尚未实施模型修复、完成六路完整验证或启动性能；r8结果待完成后核对，不能预先称为修复。

### 16.8 r8复核：连续六调用未捕获差异，不能宣布修复

**Verified：** r8于12:55:19退出0，四个子执行均完整做了258次model forward、Finish和清理；monitor CPU24项、observer CPU3项实际通过。四个子执行全为teacher-prefix `DIAGNOSTIC_ONLY`，无runner/cleanup异常，没有正常PASS summary/terminal遗留，不能当作四次普通自由生成验证。执行228个源码文件与归档、当前工作树逐bytes相同，五个实验helper亦一致。

fixed与三次原deferred各保存2502个Tensor，U181—186每call417个；三个候选的7506次shape/dtype/value对照全部exact，无非有限的有效快照。四路生成token均同R7长fixed，U186的logits argmax均为11，没有重现R7失败的323。四份终态各16个Tensor直接或经R7 P_validate_0传递对照长fixed全部exact。审查见本轮`review_protocol.json`、`review_tensors.json`。

监视器正常STOPPED：125个完整样本、250条首次成功query，无declared gap、foreign、query_fail、retry或recovery。15次gate的after/fresh均满足，四个请求前后各有完整采样，期间分别14/14/17/17个，结束后新样本gate均完成。采样end间隔中位1.996175秒、最大2.357759秒。原始制品已取回`received/`，资源核查见`review_resource.json`。

**Unknown：** 本轮没有U181—186的首个不同Tensor或算子。teacher-prefix、额外Host hook、GPU clone/提交和分配变化同时存在，不能仅凭本轮PASS证明其中哪种因素抑制了间歇失败，也不能据此称R7原deferred失败已修复。r3/r6/r7失败及冻结fixed继续保留，完整六路验证和性能仍关闭。

下一定位将减少差异出现前的GPU干预，而非继续重复同一批定点克隆：利用validate已产生的CPU checks检测首次偏离，只在偏离之后复制实际缓存/执行状态，再以同调用同层同阶段的fixed快照对照。该观察器仍会增加Host工作，触发后的复制也可能影响后续轨迹；它是待审查的诊断方案，不是模型修复或无扰动执行。

### 16.9 r9触发后快照：自然输入与相同执行边界

r8连全部三层258个post、257个checks和initial_checks也与R7长fixed一致；JIT均8→8、selector_posts均774。因此现有证据不能区分teacher-prefix、Host hooks、GPU clone/提交/分配以及本身间歇性对复现的影响，不能把未捕获差异写作工具已证明抑制了错误。

按当前授权实现独立r9观察器，不改生产源码或依赖。触发前只比较validate已经产生的CPU check字典，保留live DynamicCache根对象别名，并在原selected Attention调用内临时借用当前hidden/RoPE参数引用、post时清除；不保留Prefill旧层/旧keys引用，不延长参数到原调用之外，也不增加Tensor clone/copy或CUDA wait。相同checks走Python字典相等快路径。冻结checks只用于观测触发，不向模型供给score、KV、token或选择。

首次check偏离后，在该层`before_attention`原验证返回、实际backend输出已产生而o_proj/post尚未执行的边界复制快照。包括全部36层实际Cache（33层native完整历史、三层backend-owned当前出口）、三层验证原有的独立raw历史、实际物理KV池及有效行元数据、当前QKV、Graph输出/slot、KEEP、窗口和成熟状态。当前触发层还保存原hidden/RoPE，P已有hidden_input单独按post代保存；fixed无该缓冲，不把模式专有字段缺失当模型首差。普通路径仍保持backend所有权；raw完整历史是validate本有的oracle，不是恢复生产路径双Cache。

快照明确区分earlier层已post(t)、trigger层刚U(t)未post、later层仍t−1；U1尚未产生的Graph输出标NOT_YET_PRODUCED，物理池padding和未用占位允许非有限，不当有效KV错误。原请求继续自由生成及Finish、原exact门槛，不主动截断；触发后的复制可能改变后续token，所以触发与原模型最终结果独立记录。`capture_complete`、snapshot/cleanup错误单列，部分捕获不能作为有效触发继续。

候选最多三次独立自然生成validate，无teacher forcing；首个触发后只补一次fixed，在相同(call,layer,phase)强制快照并结束批复现。fixed不自动提前触发，只记录此前stats偏离；自然和control输入前缀、代数、阶段及控制自身strict结果均须核对。不匹配保留CONTROL_UNMATCHED；三次未触发则NO_TRIGGER，均不称修复。stats偏离本身可能来自验证参考算术，必须另比实际Tensor才可归因。

观察器8项CPU fake检查、AST与独立审查通过，覆盖live Cache替换、U1未产生Graph、部分捕获、强制坐标、padding及原模型异常优先保留；脚本语法、内嵌Python及最终字段/控制状态CPU分类检查通过。没有运行新的性能或改变任何数值门槛。

r9于北京时间13:34:27在GPU4、`kvzap:triggered-capture-1203-r9-gpu4`（`@166/%166`）启动。远端根`analysis/experiments/phase2/20261203_triggered_capture_node01_r9/`，本地根`analysis/experiments/co_design_kvzap_triggered_capture_node01_20261203_r9/`。触发后完整native历史快照约0.55GiB/请求，若产生大制品，原件保留远端并先取回日志/元数据、远端CPU比较，明确登记位置。该额外诊断存储不计作算法原有内存成本。启动不视为捕获成功，修复及六路完整验证前性能保持关闭。

### 16.10 r9复核：捕获实际上游漂移，但fixed也失败

**Verified：** r9于13:38:21退出0，表示有界诊断完成，模型子进程为`[0,0,1,1]`。第三次自然P在U182/L17首次检查偏离，快照完整，输入token前182个与R7长fixed相同；随后fixed精确在同call/层/phase强制快照，但其自身早在U136/L35已有统计偏离，最终也违反原冻结token门槛。两者均完整执行Prefill、257步Decode与Finish后抛错，实际全部257个token序列彼此相同，均在第187个token首次与R7fixed不同（323/11）。因此全请求控制严格保留`CONTROL_UNMATCHED`，不能把这一组升级为P机制的干净因果对照。

捕获时相正确：两边native层0—17为U182、18—35仍U181；selected L0已post182/ready，L17刚U182、post181/await_post，L35仍U181、post181/ready。CPU posts/checks已冻结，没有被后续append污染。四个请求的全部258份post字典、257步长度及initial_checks均与R7fixed一致，三层score/window各258检查通过；没有DROP/生效集合首差。

远端CPU实际Tensor比较及与R7冻结终态共同保留位置的桥接得到：

| 范围 | 已观测证据 | 判断边界 |
| --- | --- | --- |
| 层0 | 两边完整raw历史、当前QKV及Graph输出全exact | 当前最早已存上游边界仍一致 |
| native层1 | U182新写入K有27个值不同，maxabs0.015625；V有83个不同，maxabs0.00048828125 | 已捕获真实Tensor差异，尚未捕获此前残差/FFN/归一化中间量 |
| native层1—16 | 所有差异仅在当前U182，Prefill及U181以前历史exact | 局部比较可收窄，不能将后层control漂移直接叫P根因 |
| 当前层17 | hidden有3512/4096值不同、maxabs0.0625，RoPE cos/sin相同；Q/K/V及Graph也不同 | L17 Attention已接收不同输入，其输出差不是证明内部首因 |
| P对R7共同KV位置 | L0全部exact；L17仅新U182 K/V不同；L35至U181历史exact | P新漂移与早期输入反馈分开 |
| control对R7共同KV位置 | L0/L17至U182均exact；L35从U136开始不同（8head×46行至U181），Prefill相同 | 确认control本身存在独立后层历史漂移，不只最终token问题 |
| 实际物理KV | 两边24head有效位置/物理顺序相同；各自有效pool与独立raw历史逐值一致且finite | 本边界未发现DROP、槽序或KV写入拷贝错误；padding不参与根因判定 |

当前最早**已观测**边界为“L0 QKV/Graph一致，L1新KV已不同”。固定对照后层漂移在没有token反馈前不会通过模型数据依赖直接流回早层，但完整请求仍不合格，不能据局部比较宣称通过验证或排除底层共同原因。L0原始残差及中间激活未直接成对保存，因此尚未唯一锁定L0 o_proj/FFN、残差/归一化或L1投影中的某个算子。

监视正常STOPPED：117完整样本、234条首次成功查询，0 gap/foreign/query failure；15次gate全部满足after/fresh。P及fixed失败请求分别有13、12个内部完整采样，均只见各自注册PID且前后有成功样本。无采样资源故障证据；未采样干扰及共享Host抖动仍Unknown。

两份完整快照共**1,295,185,687字节**，分别为远端本轮`post_aux_deferred_natural_2/diagnostic_snapshots.pt`和`fixed_control/diagnostic_snapshots.pt`，实际结构、字段/字节数及Tensor读取均核验，保留远端。P有141字段、fixed138字段，差额为P专有hidden_input，不当模型首差。前两NO_TRIGGER无Tensor。日志/元数据/源码已取回本地`received/`，大PT按既定策略不下载、不标为丢失；审查见`review_protocol.json`、`review_tensors.json`、`review_resource.json`。执行228源码及五个实验helper与冻结副本一致。

**Unknown：** 该区间首个不同的算子及其具体机制。尚无模型修复或六路完整验证，性能保持关闭。后续只针对已收窄的block0/1保留当前调用中间Tensor引用、触发后再复制，不继续做全网络定点克隆。

### 16.11 r10：只观察block0/1的当前调用组件

在独立实验根复制r9已审查的观察器，仅增加block0/1的48个白名单端点：block输入输出、input/post Attention norm、Attention最终输出、o_proj、MLP及gate/up/SiLU/down输入输出；原生layer1还含Q/K/V投影及Q/K norm。selected layer0的Q/K/V/norm模块因实际生产与oracle重复/绕过模块而排除，继续使用实际producer QKV。

只保存原有Tensor对象引用，不在触发前view/detach/clone或新增GPU算子。Prefill不保留整段激活；每次model pre-hook清除上次引用和回调顺序。新分配激活后续无正常in-place写，Graph0 o_proj输入虽然可借用Graph storage，但只在同一model调用内使用，下一次replay前已清除。引用保留到下一model pre-hook，包括两调用间argmax间隙，会延长生命期并改变allocator复用；不能将“无新增GPU提交”说成无扰动。

原r9首次CPU check触发后才复制这些引用，同时保留完整缓存/物理状态。保存实际Host模块回调顺序、尚未执行端点及原Tensor shape/dtype/device/stride/storage_offset/address alignment；回调顺序不是GPU kernel时间线，未执行端点不回填旧调用值，P专有状态不充当首差。对触发层>1的分析还须检查block0/1端点覆盖完整，再区分第一个输入已经不同的位置与同输入输出不同的组件。

新helper/test的10项CPU fake及AST通过，独立源码审查无阻断；原生产228文件、算法、依赖、引用gate均不变。脚本只改独立TASK/tmux信号及scope，仍最多三次自然P、首触发后一次同点fixed，部分捕获/资源/清理失败硬停，CONTROL_UNMATCHED不升级。没有新的Kernel优化或性能任务。

r10于北京时间13:59:30在`kvzap:block01-capture-1203-r10-gpu4`（`@167/%167`）启动；远端根`analysis/experiments/phase2/20261203_block01_capture_node01_r10/`，本地根`analysis/experiments/co_design_kvzap_block01_capture_node01_20261203_r10/`。结果待核，尚未实现模型修复。

### 16.12 r10复核：三次NO_TRIGGER，没有取得组件首差

**Verified：** r10于14:02:44退出0，三次自然P均返回0/NO_TRIGGER，没有启动fixed控制。三次257个token、三层全部258个post/initial_checks及257个checks（包括全部误差统计）均与R7长fixed一致，score/window各258次检查、分支drain/close均齐。远端CPU逐字段比较每路16个终态Tensor也全部exact。snapshot文件实际存在、每个1403B且0 storage/tensors={}，不是未传输的失败快照。

新观察器源码有48个白名单端点，但未触发时没有导出逐call引用计数、组件值或source_layouts；因此本轮没有新的首个不同组件，不能把源码端点数冒充已捕获48×257份激活。三路JIT仍8→8、generation checks各258；228生产源码与归档/当前源码、五个外置helper与冻结副本均一致。普通生产代码及门槛没有改动，不能将三次未复现称修复或证明allocator就是根因。

监视正常STOPPED：97完整样本、194次成功查询、13次after/fresh gate，无gap/foreign。三请求分别有14/17/14个内部完整样本，均仅授权PID且前后有有效覆盖。日志和元数据取回本地`received/`；PT原件留远端并已CPU实际读取，不以本地排除PT当缺失。详见本轮`review_protocol.json`、`review_resource.json`。

原r9实际Tensor边界仍是L0 QKV/Graph一致而L1新KV已不同，具体算子Unknown。下一步改用已保存且两边相同的Graph0与真实权重做有校准门槛的隔离片段，减少对完整模型的新增捕获；不替代完整验证。

### 16.13 r11隔离片段重放：数据、算子与解释范围

现有R9数据足以给出当前token182=572、L0 Sparse Graph输出、P实际norm0输入与post182分数（cursor54的slot53）、共享当前RoPE及两份真实L1 K/V目标。仅读取checkpoint首shard内embedding单行和L0/L1子集权重，使用Transformers5.0原RMSNorm/MLP/apply_rotary，保持BF16残差、原Norm的FP32归一化及返回BF16后乘权重的次序；不加载完整8B模型，不重建KV管理或Attention1。

重放次序为o_proj0→残差→postnorm0→原MLP gate/SiLU/up/mul/down→残差→inputNorm1→q_proj/q_norm→k_proj/k_norm→v_proj→完整Q/K RoPE。三个独立worker分别在o_proj0之后、第一条残差之前不加评分、owner两次评分、aux拷贝/评分+owner oracle/equal；这些省略Mature/窗口/callback，只是“评分/stream状态隔离变体”，不叫完整post重放。每worker都有共同owner score校准，因此none只指该插入点不额外评分，不代表没有任何先前predictor GEMM。

先严格校准norm0(embed572)、predictor8分数、未插评分完整链的联合K/V。输出必须逐值/shape/dtype命中任一真实观察类，否则保存CALIBRATION_FAILED并停止该worker，不找最近值或改精度凑解。A明确为R9失败P的局部目标，B为CONTROL_UNMATCHED fixed的局部目标，二者都不是gold或模型验证PASS。校准后每mode做32次同输入功能重放，分别记录联合/单独K/V匹配与混合对、重复一致性和首个组件差，不报告性能。

不设置精度或确定性flag，记录与R9相同的只读math flags。中间引用、CPU读回和新进程allocator/handle/workspace状态均不能恢复原完整请求，所以任何隔离结果仍不能直接证明原故障根因；校准成功更不替代六路完整验证。新脚本5项CPU测试、AST及独立源码审查通过，启动脚本语法/内嵌Python和状态分类检查通过，生产源码不变。

### 16.14 r11复核：三个隔离变体均命中B，未复现A

**Verified：** r11于北京时间14:32:03在node01 GPU4的`kvzap`窗口`@168/%168`启动，14:33:19退出0。远端根为`analysis/experiments/phase2/20261203_block01_replay_node01_r11/`，本地根为`analysis/experiments/co_design_kvzap_block01_replay_node01_20261203_r11/`。none、owner、aux分别由独立Python进程执行，三路norm0、predictor分数及未插评分完整链校准均通过，各完成32次重放；联合K/V均为B（各32次），A、混合对和neither均0，worker内重复exact一致。exit0表示三路诊断执行完成，不是完整模型验证PASS。

三个763125B的`replay_snapshots.pt`均已取回并CPU读取。每路有12份输入，以及`calibration_none`、`repeat_000`各39个端点Tensor；已保存输入和端点的621项独立CPU逐值对照均exact，norm0实际值与R9 P输入、分数与post182/slot53一致，三mode首重复及各自校准/首重复的39个值均相同。其余31次/路由原worker的在线exact比较和32行结果支持，没有分别保存完整39端点快照，不能把621项对照说成96次完整中间轨迹都已独立留档。

监视正常STOPPED：38完整样本、76次首次成功查询、13次after/fresh gate，0 gap/foreign/query failure。三worker的child窗口内分别有6/5/5个完整样本，各只在1个采样点观察到其注册GPU PID，且前后均有成功样本。因此资源门槛正常，但2秒采样不能定位各次重放或校准子阶段；本轮没有模型请求的`request_clock`，不把child时长当模型延迟。228生产源码及外置helper与冻结归档一致。

**Verified的判断范围：** 在这一简化隔离合同下，插入owner或aux评分没有复现R9的A类局部K/V。B仍只是`CONTROL_UNMATCHED` fixed捕获的局部值，不是gold，更不是原完整请求验证通过；none也已经经过共同owner分数校准，不是未受任何predictor GEMM影响的CUDA状态。原完整模型的allocator/handle/workspace历史、其他省略工作及观察器生命期变化是否解释未复现，仍为**Unknown**。不能据此称修复、排除完整模型中的评分/stream影响、归因cuBLAS，或报告速度、能耗、容量收益。

原始结果在本轮`received/replay_{none,owner,aux}/`及`received/run/`；输入、协议、Tensor和资源复核分别见`review_inputs.json`、`review_protocol.json`、`review_tensors.json`、`review_resource.json`。下一步回到完整真实模型观察block0/1的首个实际Tensor差异，仍不继续局部性能优化。

### 16.15 r12方案：立即同流D2H，保留完整block0/1值轨迹

**Proposed（本段登记时尚未启动）：** 本地独立根`analysis/experiments/co_design_kvzap_block01_d2h_node01_20261203_r12/`已准备helper和launcher，拟在node01 GPU4沿用4K/257步、层0/17/35接管的真实模型配置。区别于r10延长GPU激活生命期，r12在block0/1的48个原回调端点立即向预分配pinned CPU缓冲提交同owner Stream的BF16 D2H；Trace只留CPU缓冲和标量元数据，不保留端点GPU对象，不做GPU clone或逐点同步。Prefill只准备Host缓冲，不复制整段激活；CPU值只在请求及诊断尾部排空后读取。新增Memcpy、Host回调和提交空隙仍会扰动执行，不能把“不保留GPU激活”写成无扰动。

无论是否触发，均须输出`operator_trace.pt`及完整性元数据，覆盖48×257＝12336个端点记录，保存实际shape/stride/offset/alignment及owner Stream、Host回调顺序；该顺序不是GPU Kernel时间线。首次检查触发时，先保存`operator_trace_entries_before_snapshot`，再做原完整状态快照；`event_index`不小于该cutoff的条目已处在核心snapshot干预之后。cutoff以前也已经有D2H和Host观察负担，不能当作普通无插桩轨迹。

先执行真实小CUDA pinned-D2H smoke，必须实际PASS后才允许8B请求：验证copy操作的PyTorch device allocator峰值增量为0、source弱引用已释放，以及后续同流分配/写入没有破坏已提交的CPU值；source地址是否复用只记录、不强制。该门槛不代表驱动内部零分配、零传输或性能收益；目前尚无本轮GPU smoke或模型结果。

请求仍为最多三次自然P，首次触发后仅一次同call/层/phase的forced fixed并结束；若三次P均无触发，也补一次无`capture-at`的fixed自然请求，以`--proof R7fixed`保留原exact门槛并取得完整CPU轨迹。后者是自然fulltrace参考，不伪造触发或`CONTROL_MATCHED`。真实模型失败必须保留原failure/error；Trace覆盖/传输不完整、捕获部分完成、清理或资源门槛失败均硬停，fixed不合格不能升级控制。大Trace和snapshot保留远端，本地取回日志/元数据后再做CPU值比较；结果用于定位首个实际不同端点，不替代完整模型门槛或普通性能结果。

### 16.16 r12部署导入失败：尚未进入smoke主体或模型

**Verified：** r12于15:20:59.937896在`kvzap:block01-d2h-1203-r12-gpu4`（`@169/%169`）启动，15:21:16退出1。monitor的24项CPU测试已完成，随后`gpu_smoke.py`在导入观察器时，观察器的`from tools import run_kvzap_single_path`抛出`ModuleNotFoundError: No module named 'tools'`。归档本身含228个`code/`前缀文件及`code/tools/run_kvzap_single_path.py`；部署将它再次解包到`code/`下形成`code/code/`，而launcher的PYTHONPATH指向外层`code/`，因此导入路径不成立。

smoke脚本子进程已经启动，但其main及D2H功能体未进入，没有`gpu_smoke/result.json`或smoke gate；数据preflight和8B模型请求均未运行，也没有operator trace。这是部署解包路径导致的导入失败，不能登记为模型失败或D2H复制失败，原功能门槛仍待真实执行。

资源监视正常STOPPED：8个完整样本、16条首次成功查询、4个已执行的after/fresh gate，0 gap/foreign/query failure；smoke阶段4个样本均未观察到GPU PID。子进程wait非0直接进入退出trap，因此没有smoke成功后的end gate，不能补造该覆盖或把STOPPED当实验PASS。明确的导入异常来自原日志，不依赖“没有采到GPU活动”推断。失败原件和启动时receipt副本保留在本轮`received/`；本地`launch_receipt.json`已更新失败状态，资源复核见`review_resource.json`。恢复只在独立r13根修正解包目录，沿用相同helper及门槛，结果另行核对登记。

### 16.17 r13资源冲突中断：首路Trace完整，整轮未完成

**Verified：** r13仅在独立根修正r12的解包目录，沿用相同helper、228文件生产归档及exact门槛；15:24:15.568493在node01 GPU4的`kvzap:block01-d2h-1203-r13-gpu4`（`@170/%170`）启动，15:25:44退出1。真实小CUDA smoke实际PASS：copy-only PyTorch device allocator峰值增量0，source弱引用释放、地址复用及后续同流写入后的CPU值均符合门槛。这只验证小D2H原语，不表示驱动内部零资源成本或延迟收益。

首个自然P完成257步，原runner记录PASS，观察器输出`DIAGNOSTIC_ONLY/NO_TRIGGER`，snapshot/cleanup错误均无。其全部token、三层posts/checks/initial_checks及generation checks与R7长fixed一致；独立CPU读取16个终态Tensor也全部exact。完整Trace实际有48×257＝12336份BF16 finite端点值，coverage、回调顺序及layout核对一致；20种零算子直传/reshape关系×257＝5140项CPU比较全部exact。无核心snapshot触发，cutoff为None，`diagnostic_snapshots.pt`为1403B空捕获；D2H和Host观测仍贯穿请求，cutoff为None不代表普通无插桩执行。

远端`post_aux_deferred_natural_0/operator_trace.pt`实际**142862017字节**，其中有效Tensor载荷**136847360字节**，预分配pinned Host缓冲**303169536字节**。三者分别是磁盘制品、有效数值与Host预分配，不能互替或当作GPU容量收益。U182/L1的`v_proj`输出仅经零算子view/transpose映射后与R9 B的当前V exact；对A有83值不同、maxabs0.00048828125。这是V-only比较，不是联合K/V分类；B仍来自`CONTROL_UNMATCHED`的局部值，不是gold。本轮没有fixed配对Trace，尚未取得原故障的首个不同算子。

资源监视器正常执行冲突策略，最终为`STOPPED_WITH_CONFLICT`，不是monitor FAILED。44个完整样本、88条首次成功查询、0 query failure/gap；sample44首次报告外来PID891934，同一时刻仍报告本轮PID890879，外来PID不在注册root或授权进程祖先中。随后15:28:21已有进程实查确认该PID为`ubuntu`的`main_vis.py`／`LOLv1_GB_HSVFormer_vis`训练任务、PPID1946988，GPU4占12432MiB；sample44当时为420MiB，不能把后来的显存值倒填到首次观察。

精确Host `request_clock`为`[16918344735574606, 16918372692318683]`；内部14个完整样本29—42均仅观察到授权模型PID。sample43的进程查询仍只有890879，位于request结束后0.607—0.745秒；首次foreign样本开始于request结束后2.323545秒，其进程查询位于结束后2.645167—2.798000秒。因此只能说“请求结束后才首次采到foreign”。外来进程的PS启动时间15:25:37不等于GPU活动起点，采样间隙仍未知；child精确end perf未落盘，也不能声称冲突只在child退出后出现。

原after-resource gate读取sticky冲突后拒绝继续，正常成功的`resource_gate.json`仅留此前sample22，失败观察文件为空且`diagnostic_attempts.jsonl`未追加。不得将旧gate当请求结束证明，或放宽门槛把首模型成功升级成整轮通过。后两次P和fixed均未运行，整轮资源合同不完整，不拼批、不称修复或性能结果。日志/元数据在本地本轮`received/`，大Trace留远端；复核见`review_resource.json`、`review_tensors.json`。保留原失败证据，不再启动新的GPU诊断或性能任务。

### 16.18 最小交错对照：实现完成，尚未启动模型

用户授权先实现“可重复失败、参考自身通过”的最小对照。新增`tools/run_kvzap_minimal_control.py`，复用原`run_kvzap_single_path.validate`、r7长fixed冻结summary/terminal及两路已有暖缓存，资源观察复用显式指定的r13 `resource_monitor.py`（30秒查询期限、最多两次尝试）。生产执行代码、算法、数值门槛及环境均未因本轮实现而修改。

**Proposed（模型实验尚未执行）：** 只运行F=`fixed post`、P=`post_aux_deferred`，顺序固定为`F0 → F1 → P0 → F2 → P1 → F3 → P2 → F4`，最多八个独立进程。每次保持4096/257、层0/17/35、BF16、阈值−4、W128、seed42和自然生成；F使用`--proof`、P使用`--selection-reference`，都指向同一r7冻结fixed。F另与本批F0终态直接做CPU逐值对照，不选取新的gold、不丢弃失败后重来。既有validate的oracle及等待仍存在；不加入teacher forcing、Trace、额外模型Hook、逐步clone/D2H或同步，不把本批请求时间当普通O性能。

原runner外只有异常/返回包装，在其finally完成后保存退出记录，不插入模型执行过程。CPU审查实际token、终态Tensor、posts/lengths、原数值检查、生命周期完成及异常制品；成功退出或PASS字符串不足以通过。每个子进程的PID、起止perf时间及退出码先落盘，再做after-resource gate；该gate同时要求结束后的新采样和整个child区间无声明观察缺口，资源失败不丢失已完成child的边界。清理异常、缺失/不完整快照、不同异常、进程中断和资源问题都停止，不能算作已复现的完整数值失败。

P的失败必须等待后面的F通过，才形成前后F包围的有效对照。至少两次P在失败类型、首个不同token、逐层选择/长度比较、首次检查统计偏离位置及不同终态字段上具有相同记录，状态才为`REPEATED_CANDIDATE_FAILURE`；这只是重复观察特征，不是同一根因证明。任一F失败立即`REFERENCE_FAILED`；正常结束却posts/lengths变化单列并停止。三次P均通过为`NOT_REPRODUCED`；只有一次失败或不同特征的失败为`INCONCLUSIVE_FAILURES`；基础设施、资源或制品不完整为`INCOMPLETE`。统计变化单独记录，不冒充实际Tensor首差；有限F通过也不是确定性证明。

输出为独立根下的F/P原始制品、`run/<stage>.log`、`run/<stage>_return.json`、原资源监视文件及持续更新的`run/control.json`。既有输出根拒绝覆盖或续跑。退出码0仅对应本批未复现；1对应已记录的数值失败或选择漂移；2对应不完整，均须结合实际制品解读。模型未修复、六路完整验证未通过，性能继续关闭。

后续获准启动时，先确认两台服务器资源，将本轮源码放入独立冻结目录，在`tmux kvzap`中从该代码根运行以下入口。`--gpu`使用当时确认空闲的GPU UUID；本段没有登记新的GPU可用性或启动回执：

```bash
<algorithm_new独立环境的python> -B -u -m tools.run_kvzap_minimal_control \
  --base-root <远端20261203_deferred_causal_node01_r7根> \
  --monitor <远端20261203_block01_d2h_node01_r13根>/resource_monitor.py \
  --gpu <已确认空闲的GPU-UUID> \
  --output <尚不存在的独立结果根>
```

**Verified（本地代码验证）：** 新增39项CPU检查通过，包含原check_gate与实际CPU Tensor审查、完整调度的模拟worker集成、后置F失败否决、不同失败不合并、清理/快照错误、资源冲突和观察缺口注入，以及子进程结束记录先于失败gate落盘。CLI导入/帮助与差异格式检查通过。另用r7真实已存制品离线核对新比较器：保存的reference终态全同冻结fixed，失败终态有13个不同字段，全部posts/lengths相同，三层首个检查统计差异分别U187/U187/U182，与既有记录一致；CUDA未初始化。上述不构成新的模型通过或故障修复。

**Unknown：** 本批条件下fixed是否稳定、原deferred是否重复失败、是否能取得干净的候选相关对照及具体根因。本轮没有启动远程任务、GPU测试或模型实验。

### 16.19 失败日志归档、r14启动检查修正与r15启动

用户授权清理前期失败日志、同步并启动最小对照。两台服务器资源均已检查；node01 GPU4再次空闲（A100-PCIE-40GB，UUID `GPU-e8df4311-a158-0d38-d2de-0c096b18fd47`，启动前17MiB占用、40310MiB空闲、0%利用率且无compute PID），因此继续使用此前复现失败的同卡；algorithm没有合适空闲资源。

**Verified（清理）：** node01的host-submit r1/r2/r3、GPU4复现r6、触发快照r9及D2H r12/r13共七个已结束根目录中，99份`run/*.log`已分别归档到各自根下`failed_run_logs_20261203.tar.gz`，逐文件核对归档内容与原件完全相同后移除散落副本。原日志189701字节，压缩后共32555字节；这是整理日志，不是释放大Tensor/Trace的存储。r7冻结参考、所有Tensor/Trace、JSON/JSONL资源证据和其他原始制品均保留。本地清理明细在`analysis/experiments/co_design_kvzap_minimal_control_node01_20261203_r14/cleanup.json`，既有本地received日志未删除；后续查远端旧日志应从对应归档读取。

**Verified（r14启动前失败）：** r14在node01 `kvzap:minimal-control-1203-r14-gpu4`（@171/%171）于16:29:27启动，远程39项CPU测试通过，16:29:35以2退出，`results/run/control.json`为`INCOMPLETE`、requests为空。新增preflight误把wheel元数据Torch `2.10.0`与原runner冻结的运行时`2.10.0+cu128`直接比较。这是新增检查代码口径错误，不是模型数值失败或环境漂移；模型和资源监视器均未启动。实际导入版本为Torch2.10.0+cu128、Transformers5.0.0、Triton3.6.0、FA2.8.3.post1，全部匹配冻结合同，CPU核对时CUDA未初始化。

只修正新运行器preflight，改为与原runner完全相同的模块`__version__`字段，仍逐字比较CUDA后缀。新增三项CPU回归覆盖元数据缺少后缀但运行时正确、运行时缺少CUDA后缀、Transformers版本不符；本地共42项通过。原有228个文件在打包时与r7归档逐bytes一致；本轮归档为这228个文件加最小对照脚本及测试共230个文件，没有修改生产执行、算法或依赖。r14原件保留，本地`received/`已取回实际失败日志、退出码及control，未在r14根覆盖重跑。

**Verified（r15启动回执）：** 修正后在独立远端根`analysis/experiments/phase2/20261203_minimal_control_node01_r15/`重新部署，解包后230文件逐bytes对照归档一致，并确认入口位于`code/tools/`、没有`code/code/`嵌套。16:34:04在同卡的`kvzap:minimal-control-1203-r15-gpu4`（@172/%172）启动。模型结果将写入该根的`results/`，进度/退出/监视记录在`results/run/`，外层启动日志为`launch.log`。本地回执与代码包在`analysis/experiments/co_design_kvzap_minimal_control_node01_20261203_r15/`。启动本身不是验证完成；最多八次F/P、后置F确认和原门槛保持，未加入性能阶段。

16:35:08的单次启动核对确认：远程42项CPU测试通过；F0已实际执行并退出0，运行器对原数值门槛、token、终态及posts/lengths的CPU审查为PASS，三层checks与冻结参考也一致；F1已经开始。monitor为RUNNING，26个完整样本、52次查询，0 query failure/gap，已见两个本轮授权模型PID，无外来进程报告。该时点快照保存为本轮`startup_observation.json`；这是启动确认，不是整批结果或固定参考永久稳定的证明。按约定启动后等待用户下一次结果检查，不反复轮询，不启动性能任务。

### 16.20 r15结果：fixed自身失去逐值重复性，deferred尚未运行

**Verified（执行与制品）：** r15于2026-12-03 16:35:41正常按参考失败规则停止，外层及control退出码均为1，状态`REFERENCE_FAILED`。实际只运行F0、F1，两个独立模型进程均完成Prefill、257步Decode、Finish和清理；F0通过，F1在请求结束后的原冻结token门槛抛出`own_trajectory`。P0尚未启动，后续六个计划请求均未执行，不能声称完成F/P配对或三种新候选验证。全部本轮结果、日志、监视记录及代码包已取回本地`analysis/experiments/co_design_kvzap_minimal_control_node01_20261203_r15/received/`，共48773422字节；独立CPU复核见同根`local_review.json`，无缺失的已执行请求终态。

F0原check_gate在本地重新核对通过，16个终态Tensor与r7冻结fixed逐值一致，token、三层posts/checks均一致。F1的实际failure Tensor已读取，不只依赖control状态：首个不同生成token为第119个，actual=12600、reference=1030；其来自U118的logits，U119才开始消费不同输入。失败文件保存的reference终态也与本地r7逐值一致；F1有15个不同终态字段，只有层35的selected仍相同。原异常与退出记录匹配，没有snapshot/cleanup错误，失败目录未留下正常PASS summary/terminal。

F0与F1合同完全相同，均为`fixed post`、相同4096输入IDs、seed42、真实BF16三层接管。每次三层各258次score/window检查、257次QKV/投影输入/Attention检查均完成，逐步copy与数值容差检查未失败，最终后端phase均closed。没有启用评分辅助Stream、FFN后提交或Predictor MLP Graph。实际远端五个关键源码文件与执行归档一致，取回归档与本地启动包一致。报错文本沿用了`execution without oracles ...`字样，但此次action实际为validate、oracle均已执行；该文案不能改变运行类型的解释。

按原始selected位置对齐两侧共同保留的K/V后，得到以下边界。终态不包含已经DROP的行，因此“最早保留KV差异”不能等同于全部实际活动的首差，更不能直接指定出错算子。

| 层 | 首个检查统计差异 | 最早保留K/V差异 | 首个DROP/post差异 | 首个长度差异 |
| --- | --- | --- | --- | --- |
| 0 | U119 | U129；U118及以前共同保留行全同 | post247，成熟位置4214，head0 | U248 |
| 17 | U62 | U62；输入分歧前有246个head-row的K及V不同 | post198，成熟位置4165，head2 | U199 |
| 35 | U62 | U66；输入分歧前有2个head-row的K及V不同 | 全程无 | 全程无 |

三层post0—118与U1—118长度均相同，首次DROP变化直到post198。因此真实模型数值差异先于token反馈，也先于选择/长度变化；后来的DROP差异不能解释U62已存在的漂移。层17在U62已有不同保留KV，只能说明差异已到达该层，尚不能判断起因是本层投影、先前native层、层0的残差/FFN或其他共同执行因素。这里没有额外中间Tensor观察器，不能补造第一个输入相同而输出不同的算子。

**Verified（监视）：** 原始42个连续完整样本及84次查询逐项复核，全部首次查询成功；monitor正常STOPPED，0 gap/foreign/query failure。两个child内部各有19个完整样本，完整请求内部各12个，均只观察到各自授权GPU PID。四个before/after gate与原采样对应，after样本21/42均晚于相应child结束，且要求覆盖整个child区间；最大相邻采样结束间隔2.564秒。没有监视器故障或采到争卡的证据，采样间隙及共享Host影响仍不能完全排除。

**研究判断：** 本轮完成了“检查参考自身是否稳定”这一步，并得到明确否定结果；没有获得“参考稳定、deferred重复失败”的对照。评分辅助分支不是此次故障出现的必要条件，不能继续将这些失败默认归因于并行实现。**Unknown：** fixed共同路径中的实现错误、缓冲/执行问题或底层算子的跨进程数值重复性，哪一项是实际原因；也不能把r15的U62/第119个token与旧U182/第187个token直接合并为同一根因。**Proposed：** 下一步应先讨论fixed对fixed的共同路径定位，再决定如何观察首个算子；本轮没有修改生产代码、放宽门槛或启动任何新实验，性能仍关闭。

### 16.21 fixed共同路径审查与最小定位实现（2026-12-07）

用户授权审查fixed共同路径、据此实现最小定位实验、完成后再次代码审查。本轮只进行了源码/现有记录审查、实现和本地CPU验证，没有检查远端资源、部署或启动模型/性能任务。没有改动生产QKV、评分/成熟、KV更新或Attention计算。

**Verified（静态执行关系）：** 审查覆盖`sparse_kv_producer.py`、`sparse_kv_live.py`及其供给kernel、`sparse_kv_slot_reuse.py`及其更新kernel、初始化Paged布局、原single-path/LivePair验证和收尾路径。以下是源码支持的关系，不是新的GPU实测结论。

| 检查对象 | 已核对关系 | 结论与边界 |
| --- | --- | --- |
| Graph状态恢复 | 三次预热及capture后的恢复均包含KV池、lengths、device position、position_pool和recent_slots；进入构建流前等待owner，最后回到owner恢复并等待完成 | 未发现遗漏会跨步累积的已知写状态；构建体不改变Python call/appended计数。实际CUDA/库内部行为仍需运行证据 |
| 未列入恢复的QKV槽和KEEP | captured supply每次完整写入Q/K/V与八头KEEP，再进入write/publish/Attention；U1以device position屏蔽DROP读取 | 这些是先写后读的临时槽，未恢复本身不是错误；不能仅看到`torch.empty`就认定读了未初始化数据 |
| 129项recent-slot映射 | U(c)的新位置为L+c−1，消费post(c−1)的成熟位置L+c−130，两者相差129、模129索引相同；U1强制KEEP，不读未填的第129项 | DROP复用旧成熟槽，KEEP追加并保留旧行；未发现off-by-one或必须先搬移128行的问题 |
| KV写入和发布 | 各head拥有独立预留区；KEEP最多增加capacity行；write先写KV/位置/recent映射，后续publish更新长度和position，Attention再读取 | 当前源码顺序和边界一致。池的未使用部分仍未初始化；不能据此证明FA实际读错了长度之外的数据，库内部读掩码不在本轮静态证明范围 |
| 固定出口及输出复用 | QKV由当前真实hidden生成并发布；Graph消费后才执行o_proj和后续网络；同一owner stream上，下次覆盖晚于此前消费者提交；post在旧DROP读完之后覆盖它 | 未发现fixed跨stream缺少交接或同stream提前覆盖。`.ready`等Host状态不是设备完成信号，安全性来自实际stream顺序 |
| Cache所有权与验证 | Prefill后释放接管层native历史，逻辑长度继续增加；validate另有独立raw历史/oracle，逐步验证当前QKV、供给、选择/槽位及KV复制 | oracle不供应生成输入。单次请求内检查通过，不等于两个进程的hidden或所有算子输出逐值重复 |

**审查判断：** 尚未发现可确认解释r15的生产实现错误，因此没有根据猜测增加同步、清零池、关闭Graph或改变算子/精度。r15最早可见的保留KV差异是定位上界，不等于已知首个算子；原生层、接管层输出及其后续传播都不能提前排除。BF16、库重复性、缓冲生命周期或资源因素仍为Unknown。

**Verified（最小实现）：** 在现有`tools/run_kvzap_minimal_control.py`上增加`--fixed-localization`，复用原worker、资源监视、失败终态审查和before/after gate。该模式只需要fixed的预热缓存，最多运行F0/F1/F2三个独立进程；不运行P或性能阶段。所有请求仍是4096/257、capacity257、seed42、−4、W128、0/17/35接管、backend-owned、原fixed post和自由生成，并直接对照原r7 proof。F0若失败可继续寻找通过冻结门槛的F，绝不把失败F重新定义成参考。一旦取得通过与失败样本，即保存两者比较并停止追加请求。

新增`tools/run_kvzap_fixed_localization.py`仅提供请求外包装和边界观察。复用r13的同owner、预分配pinned CPU、异步直接D2H方式，减少为以下13个Decode边界，覆盖U1—257，不锁定U62或旧U181—186：输入token；层0的hidden、Q/K/V、实际Attention输出、o_proj输出、整块输出；层17的hidden、Q/K/V、实际Attention输出。Prefill另保存完整输入IDs及四个last-token边界，**没有观察完整Prefill隐藏状态或全部历史KV**。记录实际Tensor值及shape/stride/地址/stream等标量元数据，不以统计误差或摘要值代替Tensor比较。

完整请求为3346次诊断复制，payload和pinned缓冲各19015688字节（约18.135MiB），另有结束后的CPU制品副本及元数据。Decode不保留额外GPU Tensor对象、不做GPU clone、不开辅助stream或新Graph、不新增逐步event/synchronize；请求结束并完成原清理后增加一次owner drain，之后才能读取Host缓冲。D2H、hook及提交开销仍会改变运行组织，可能抑制或改变分歧，不能称为无扰动观察，更不能用于性能计时。

**Verified（门槛与结果语义）：** 原runner的数值、选择、token、终态和生命周期门槛保持。观察摘要/失败记录标记`fixed_localization`；普通`check_gate`拒绝它作为普通proof，批次审查仅在明确诊断模式下调用完全相同的数值检查。失败仍保留原异常和failed Tensor，不构造PASS。trace缺失、顺序/覆盖不全、NaN、dtype错误、token与实际请求不符或收尾失败均拒绝；资源冲突及间隙仍使批次INCOMPLETE。

结果可能是`PAIRED_FIXED_FAILURE`（已有通过冻结参考与失败的可比较样本，仍是失败结果）、`NOT_REPRODUCED`（三次未触发原门槛，不代表修复/确定性）、`NO_PASSING_REFERENCE`（三次都失败，不能形成有效参考）、`SELECTION_DRIFT`或`INCOMPLETE`。CPU比较给出最早**已观察**差异、首次不同输入call及反馈之前的差异；同一call开始消费不同token后，后续Tensor差异不当作原始故障起点。对失败之间的比较也明确标记各自原门槛状态，不将比较锚点冒充正确参考。相邻观察点之间、未观察的历史状态及库内部算子仍保留Unknown。

**Verified（代码复审）：** 再次核对真实Module hook调用顺序和返回值、原runner异常传播、非连续源拒绝、GPU源引用不被观察器保留、Host缓冲在drain后才读、缺失制品中止和三请求上限。摘要写入异常也会继续尝试移除hook并排空；诊断清理错误附着到原模型异常，不掩盖原失败。额外CPU测试调用实际`SlotReuseExecution._build_graph`控制流程，用CPU设备步替身检查四个恢复点；它不替代Triton、CUDA Graph或FA运行验证。

本地使用现有`.venv`，没有安装/替换依赖；本地Torch2.11.0+cu130不同于远端冻结2.10.0+cu128。实际测试命令为：

```bash
.venv/bin/python -B -m pytest -q tests/test_kvzap_minimal_control.py tests/test_kvzap_fixed_localization.py tests/test_kvzap_single_path.py -k 'not single_reader_without_per_step_oracle_or_drop_for_full and not fixed_selection_matches_generic_single_reader and not score_branch_rejects_missing_pre_and_drains_pending_on_abort and not post_aux_matches_serial_reader_without_per_step_host_wait'
```

最终结果为**140 passed、24 deselected，9.64秒**，新增缺失trace的整批中止用例也通过；CLI帮助及`git diff --check`通过。测试覆盖CPU制品审查、编排、hook和错误处理；24个CUDA用例明确未运行。真实Qwen3、实际异步D2H兼容性、观察器下的失败复现及首差均为Unknown。本轮没有产生新的模型结果或修复证明。后续启动入口是原最小对照命令增加`--fixed-localization`，仍须先确认空闲GPU UUID、远端冻结环境和新独立输出根，再使用`tmux kvzap`；这里仅记录入口，不构成自动启动安排。

### 16.22 r16部署与启动（2026-12-07，GPU3）

用户明确授权检查空闲GPU、同步并在`tmux kvzap`启动上述fixed最小定位，性能阶段继续关闭。两台服务器均已检查：node01 GPU4被外来PID1060586占用，GPU3为空闲A100-PCIE-40GB；algorithm各卡均有计算任务。采用node01 GPU3（UUID `GPU-6f7880e3-9b75-81cb-3abb-98e950db4989`），启动前再次确认17MiB占用、40310MiB可用、利用率0%、无compute PID。**这是换卡诊断；即使本轮通过，也不能证明GPU4上的r15失败已消失。** 未停止或移动任何现有任务。

远端独立环境实际导入版本仍为Torch2.10.0+cu128、Transformers5.0.0、Triton3.6.0、FA2.8.3.post1；只读核对时CUDA未初始化。r7原summary/terminal、fixed first-JIT证明及缓存存在，SAN约5.2TiB可用。初次SSH因跳板机新地址缺少known-host记录失败；实时主机密钥与本地已信任旧地址一致，本次连接使用严格HostKeyAlias核对，没有修改SSH配置/known_hosts或关闭密钥校验。

新远端根：`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261207_fixed_localization_node01_r16/`；本地代码包、launch脚本、两台服务器资源快照、环境核对和回执：`analysis/experiments/co_design_kvzap_fixed_localization_node01_20261207_r16/`。相对r15的230文件包，只有`tools/run_kvzap_single_path.py`、`tools/run_kvzap_minimal_control.py`变化，新增定位脚本及测试，共232文件；其余生产代码逐bytes相同。远端解包后逐文件与包核对一致，入口在`code/tools/`，无`code/code/`嵌套，原结果目录均保留。

原r13监视器已与本地原件逐bytes核对一致，继续30秒单次查询、两次尝试、原间隙判断和before/after gate；没有放宽资源或数值门槛。启动脚本先用隐藏CUDA设备运行相同CPU检查，再调用`run_kvzap_minimal_control --fixed-localization`，仅F0/F1/F2上限、原r7 proof及fixed warm cache，不含deferred或性能阶段。

10:41:03（node01北京时间）启动命令已提交到`kvzap:fixed-localization-1207-r16-gpu3`（@173/%173，保留退出窗口）。模型/trace制品位于`results/F*/`，批次状态和监视记录在`results/run/`，外层日志为`launch.log`；启动回执本身不代表模型或诊断通过。

**Verified（单次启动核对，10:42:20）：** 启动脚本于10:41:04开始；远端CPU检查140 passed、24 deselected，13.82秒。批次`RUNNING`，实际schedule仅F0/F1/F2、`fixed_localization=true`、reference为原r7 fixed summary，首个F0 worker正在运行。监视器RUNNING，28个完整样本/56次查询，0 gap/query failure/conflict，观察到的GPU PID1106505属于本次已登记进程；tmux pane仍存活，尚无退出码或完成的模型制品审查。原始启动快照保存为本地`startup_observation.json`。这不是完整请求完成或首差捕获的证明；按约定不继续轮询，等待用户要求查看结果。

### 16.23 r16结果复核：三次fixed通过，未获得失败对照或Tensor首差

**Verified（完整执行）：** GPU3的r16于2026-12-07 10:41:04开始、10:44:23结束，外层及批次退出码均为0，tmux窗口正常退出。实际执行F0/F1/F2三个独立fixed进程，每次完成Prefill、257步Decode、Finish和清理，控制器结果为`NOT_REPRODUCED`。这是按计划完成三次诊断而未复现故障，不是修复证明；未运行deferred或性能阶段。

远端`results/`全部28份文件及代码包、外层日志、退出记录已取回本地`analysis/experiments/co_design_kvzap_fixed_localization_node01_20261207_r16/received/`，取回文件共114601847字节。232份执行源码与执行归档一致，归档与本地启动包一致，各源码也与本轮本地文件一致。独立CPU审查结果保存在同根`local_review.json`，启动回执已补充最终状态，原启动快照保留。此次复核没有运行模型、CUDA或测试；检查结束时CUDA未初始化。

**Verified（原参考与实际Tensor）：** 直接复用原门槛复核，F0/F1/F2均通过冻结r7参考，257个生成token、三层各258次posts、257次checks及initial checks一致。每次16个终态Tensor与r7实际Tensor逐值相同，共48个；不是仅凭PASS或误差摘要判断。三次都没有失败终态或模型异常。

每次观察均包含3346个实际Tensor，payload为19015688字节：Prefill的5项和257次Decode各13项。shape、dtype、有限值、顺序、覆盖、输入token关联及最终drain记录均通过审查。F0/F1、F0/F2各比较3346个实际Tensor，差异数均为0；首次输入分歧、最早已观察Tensor分歧和反馈前分歧均为空，包括此前关注的U62、U118—119及U181—186。观察点限于§16.21列出的边界，未覆盖所有算子、完整Prefill隐藏状态或全部历史KV，不能将“已观察Tensor一致”扩展成全内部状态证明。

**Verified（资源监视）：** 监视器正常`STOPPED`，原始89个连续完整样本、178次查询全部首次成功，0 gap/query failure/recovery/foreign；`resource_gaps.jsonl`为空，无`resource_conflict`。观察到的GPU PID仅1106505、1108898、1110360，均匹配本轮登记进程及start_ticks。F0/F1/F2的child区间分别包含40/20/19个完整样本，每个请求区间均有12个；六个before/after gate与原采样一致，after样本43/65/88分别晚于child结束约1.666/0.099/1.730秒，且检查覆盖整个child区间。最大相邻采样结束间隔2.307秒。没有监视失效或采到争卡的证据，但这些采样不能排除间隙内的短暂活动或共享Host影响。

**研究判断：** 本轮拿到了三个通过冻结参考的fixed样本，实际观察器覆盖完整，说明没有因制品缺失或运行中断而丢失一个已报告的失败；但没有失败fixed，因而未获得通过＋失败对照，也没有捕获首个不同Tensor或定位具体错误算子。r15已有的fixed自身失败证据继续有效，不能据r16三次通过宣布确定性恢复，更不能据此解除候选完整验证或性能限制。

**Unknown（未复现原因）：** 相对r15，本轮同时由GPU4换到GPU3，并加入了同owner stream的pinned-D2H边界观察。新增复制和Host提交可能改变执行组织，即使没有新增逐步同步也不是无扰动；换卡后的运行条件及故障间歇性也未排除。这些因素没有被分别控制，因此尚不能归因为CPU、BF16、某个kernel、GPU硬件问题或已经修复的缓冲错误，也不能证明观察器确实抑制了故障。

**Proposed：** 若继续，应优先在同一GPU、同一fixed validate合同下只切换新增观察器，尽可能回到r15的GPU4条件，先区分未加观察时的失败复现与观察后未复现。未加新增观察器的validate仍包含原数值oracle，不是普通O性能请求。此处仅提出讨论方向，本轮未启动新模型或性能任务，也未修改生产实现或放宽门槛。

### 16.24 r17：在GPU3复跑r15原版最小交错对照

用户询问CPU提交优化是否已有结论，并授权在GPU3尝试之前的代码。当前三种新CPU提交候选的普通性能结果仍为Unknown：r3没有通过完整验证，正式普通样本为0/72；此前原辅助分支的普通负结果继续有效，不能与三个新候选混称。此次先复跑阻塞候选验证的r15原版fixed/deferred最小对照，未自动恢复六路性能计划。

**Verified（准备和启动）：** 2026-12-07检查两台服务器资源，node01 GPU4仍由PID1060586占用，algorithm各卡有计算进程。node01 GPU3（UUID `GPU-6f7880e3-9b75-81cb-3abb-98e950db4989`）启动前空闲，17MiB已用、40310MiB可用、0%利用率、无compute PID。复用该机原独立环境，原preflight实际核对Torch2.10.0+cu128、Transformers5.0.0、Triton3.6.0、FA2.8.3.post1、r7冻结参考及F/P原warm cache，未安装依赖；准备检查未初始化CUDA。

远端新根`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261207_minimal_control_node01_r17/`直接复用r15归档，230份源码与归档逐文件一致，包含原候选实现及原最小控制器，不含r16新增观察器。启动脚本仅改GPU UUID、新结果根和tmux完成信号；没有改动生产计算或门槛。原r13资源监视器继续30秒查询、两次尝试、原间隙及before/after检查。所有旧根和本地已有改动保留。

11:15:44（node01北京时间）提交到`kvzap:minimal-control-1207-r17-gpu3`（@174/%174）。先执行原42项CPU检查，再运行最多八次`F0,F1,P0,F2,P1,F3,P2,F4`；F为fixed post，P为原post_aux_deferred。仍使用4K/257、BF16、seed42、−4、W128、三层接管和自由生成，对照原r7参考。F失败即停止，P失败须有前后通过的F方可计入候选失败复现。无新增Tensor观察，但保留原validate oracle；不是普通性能测量。

本地回执、资源检查和启动文件在`analysis/experiments/co_design_kvzap_minimal_control_node01_20261207_r17/`；远端模型制品为`results/F*/`、`results/P*/`，控制器和监视记录为`results/run/`，外层日志`launch.log`。**Unknown：** 原无新增观察器的fixed在GPU3是否仍失败，原deferred能否在通过的fixed前后对照中重复失败。有限次数通过不证明GPU4问题已修复，也不直接证明CPU优化收益。启动后只做单次状态确认，不自动追加或启动性能。

**Verified（单次启动确认，11:16:41）：** 远端42项CPU检查通过（4.35秒），控制器RUNNING，F0已退出0并由原审查器确认PASS，token/终态、三层posts/lengths/initial checks及checks统计与冻结参考一致；当前阶段已进入F1。监视器RUNNING，24个完整样本/48次查询，0 gap/query failure/conflict，观察到F0 PID1149267属于本轮登记进程。tmux pane存活，尚无整批退出码。本地`startup_observation.json`保存原始快照；这只是启动检查，尚未独立复核整批制品，不追加轮询或性能任务。

### 16.25 r17结果：八次对照通过，可继续GPU3功能验证

**Verified（完整执行与原始制品）：** r17于2026-12-07 11:15:44开始、11:21:38正常结束，外层、控制器及tmux退出码均为0，最终状态`NOT_REPRODUCED`。计划的`F0,F1,P0,F2,P1,F3,P2,F4`八个独立进程全部执行，各自完成Prefill、257步Decode、Finish和清理；没有模型异常、提前停止或未执行的计划请求。这里F为fixed post、P为原post_aux_deferred，三种CPU提交新候选不在本批执行范围。

本轮`results/`全部42份文件及外层日志、归档、部署与退出记录已取回`analysis/experiments/co_design_kvzap_minimal_control_node01_20261207_r17/received/`，结果文件139386390字节，全部取回文件140190942字节。230份实际远端源码与归档一致，收到的归档与本地启动包及r15原包一致。使用归档内原`check_gate`、`audit_request`及`decision`在CPU重新审查实际制品，而不是仅接受远端PASS；完整结果为同根`local_review.json`。审查时仅将审查器的源码根标识映射到真实远端执行根，以核对原worker回执；没有修改任何数值门槛或结果。CUDA未初始化，本轮未运行新的测试、模型或性能任务。

**Verified（fixed与deferred数值）：** 五次fixed和三次原deferred均通过原r7冻结参考。每次257个生成token、三层各258次posts、257次checks、initial checks与参考一致；每次16个实际终态Tensor逐值相同，共128个，包含logits、各层K/V、selected、Attention输出及score ring。F1—F4还直接与本批F0终态比较，全同；P0/P1/P2分别与前后fixed终态直接比较，全同。原deferred每层257次launch/join、256次consumer join、1次terminal join及排空/closed状态均通过原门槛，未遗漏最后一次交接。

| 对照 | 本轮结果 | 解释 |
| --- | --- | --- |
| F0—F4 | 5/5通过原冻结参考，终态80个Tensor全同 | 未观察到r15式fixed自身数值分歧；有限重复不证明永远确定 |
| F1 → P0 → F2 | 三路通过，终态及token一致 | P0没有失败 |
| F2 → P1 → F3 | 三路通过，终态及token一致 | P1没有失败 |
| F3 → P2 → F4 | 三路通过，终态及token一致 | P2没有失败，未形成重复候选失败 |

本轮没有新增Tensor观察器、teacher forcing或逐步诊断复制，仍保留原validate的oracle及同步。已有逐步检查记录及实际终态没有差异，不等于观察了全部中间Tensor或排除了所有短暂内部差异；没有首个不同Tensor/算子可供继续定位。请求内含oracle，不能拿这些请求的时长判断CPU优化、普通Decode或完整请求收益。

**Verified（监视器）：** 原始172个连续完整样本、344次查询全部首次成功，最终正常`STOPPED`，0 gap/query failure/sample failure/recovery/foreign；gap文件为空，无冲突标记。样本中仅出现八个已登记模型PID，均匹配各自start_ticks。16个before/after gate全部与原采样对应，after均使用child结束之后开始的新样本，并覆盖整个child区间；每个请求内部有12或13个完整样本，每个child有18—20个。最大相邻采样结束间隔2.492秒，after样本开始晚于child结束约0.135—1.720秒。没有监视器失效或采到争卡的证据，采样间隙内的短暂活动和共享Host影响仍不能完全排除。

**研究判断：** GPU3在不加r16观察器、未修改生产计算的条件下，已有五次fixed及三次原deferred完整通过，且三组P都有前后通过的F。可以继续在GPU3开展三种CPU提交候选的功能验证，不需要把“必须先在占用中的GPU4复现”作为继续收集GPU3证据的前提。该判断不将r17升级成模型修复，也不将旧GPU4失败作废。r16和r17共同说明：新增D2H观察器不是GPU3通过的必要条件；尚不能据此断言观察器没有扰动，或GPU4存在硬件问题。

**Proposed（下一步范围）：** 继续验证`post_aux_after_ffn`、`post_aux_graph`、`post_aux_after_ffn_graph`时，应固定同一GPU3和冻结工作负载，保留fixed对照及原r7精确参考；复用既有短验证、4K/257 validate、无oracle check与状态重置检查，任何数值或资源门槛失败都停止并保存原始证据。需使用仅验证流程，在功能检查后明确结束；不能直接恢复会自动进入普通计时的旧r3整套脚本。本轮只作可继续验证的判断，未启动这些候选或性能实验。

**Unknown：** r15等历史GPU4数值失败的首算子和根因、当前路径更广泛的重复性、三种新候选的完整功能验收及性能收益。GPU3的有限通过不能证明“故障已经解决”，也不能单凭换卡结果归因CPU、BF16、GPU硬件或某个库算子。

### 16.26 r18：三种CPU提交候选的GPU3功能验证启动

用户明确授权在GPU3继续验证FFN先入队、Predictor MLP Graph及两者结合。此次只推进功能证据，不以r17通过宣称历史问题已修复，不启动普通性能实验。两台服务器资源已检查：node01 GPU4仍被占用，algorithm各卡有任务；GPU3启动前仍为A100-PCIE-40GB、17MiB已用、40310MiB可用、0%利用率、无compute PID，UUID保持`GPU-6f7880e3-9b75-81cb-3abb-98e950db4989`。

**Verified（实现及准备）：** 生产代码直接复用r17/r15原归档，230文件在远端逐文件一致，没有修改Predictor、Mature、KV、Attention、Stream/Event或验证门槛。独立环境仍为Torch2.10.0+cu128、Transformers5.0.0、Triton3.6.0、FA2.8.3.post1。CPU准备检查确认r7的192/130与4096/257 fixed冻结参考完整，旧Full/fixed/deferred基线存在；旧fixed/deferred终态与r7长fixed实际Tensor一致。没有安装依赖或改变精度、确定性环境设置。

仅在新实验根中从r3脚本复用功能段，生成`run_validation.sh`，保留原`check_results.py`的完整correctness检查；新增`validation_review.py`补查所有fixed对照、首次JIT及12次常驻reset的实际终态。顺序为原监视器注入检查、环境/输入检查、现有GPU单元检查、192/130的fixed与三候选validate/check、六路首次JIT和4K/257 validate/check、原四路事件诊断兼容性check、原correctness gate、六路正反序共12次resident reset check、最终功能制品审查。Full和原deferred是复用现有六路重置检查所需的对照，不是新增优化目标；事件诊断check仅保留原功能兼容性要求，不用于性能归因。

短/长fixed直接对照原r7 proof，所有分支直接对照相应r7 fixed selection reference；Full对照其原冻结Full轨迹。每个短候选通过validate/check后追加一次相同短fixed，每个长分支通过后追加一次长fixed，共新增七个后置fixed。包含六次1步first-JIT，完整成功路径最多48次模型请求；任何失败会提前停止。原参考和失败制品均保留，不将新成功样本重新定义为gold。完整普通计时、独立memory测量、统计分析和Nsight段已从启动脚本移除，reset检查结束后不会自动进入性能。

原r13监视器保持30秒查询、两次尝试和原gap规则。编排保存每个child的PID、起止时间和退出码，再执行after-gate；包括失败child在内，所有阶段都要求结束后的新样本及整个child区间覆盖。after-gate失败不会抹掉原child退出记录。监视器收尾必须退出0且状态STOPPED，否则整批退出码改为2；不再静默忽略监视器收尾异常。

**Verified（本地复审）：** `bash -n`、七段内嵌Python及辅助脚本AST检查通过；执行真实shell wrapper的成功、模型退出7、after-gate失败三种CPU故障注入，均确认先保留child结束证据、再做资源检查、失败后不继续下一阶段。命令干跑确认preflight之后41阶段、36个单路模型进程及12次resident请求，均为first_jit/validate/check，没有性能动作。原监视器24项CPU故障注入通过。检查了固定参考传递、单一output参数、cold JIT缓存分离、候选后fixed检查及失败传播；这些是编排检查，不替代远端模型结果。

**Verified（启动回执）：** 2026-12-07 11:38:05（node01北京时间）提交到`kvzap:cpu-validate-1207-r18-gpu3`（@175/%175）。远端新根`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261207_cpu_candidates_validate_node01_r18/`；模型制品分别位于`smoke/`、`controls/`、各`*_validate/`及`*_check/`、`reset_check/`，日志/监视/退出码位于`run/`。本地同轮文件和回执在`analysis/experiments/co_design_kvzap_cpu_candidates_validate_node01_20261207_r18/`。启动不是验收完成；原故障根因、三候选功能通过及收益仍Unknown，后续只做单次启动核对，不自动轮询或追加任务。

**Verified（单次启动核对，11:39:17）：** tmux仍在运行，monitor_unit、preflight、unit_checks及unit_gate均正常完成；远端单元检查167 passed、2条弃用warning，24.16秒，XML验收确认没有skip/error。当前已进入真实Qwen3的`smoke_fixed_validate`，PID1186884已登记。监视器RUNNING，36个完整样本、72次查询，0 gap/query failure/conflict，观察到的单元GPU检查及模型PID均归属本轮。没有整批退出码或完成验收；本地`startup_observation.json`保留该快照，后续等待用户要求复核结果。

### 16.27 r18结果：三候选完整功能通过，性能条件成立

**Verified（完整性）：** r18于2026-12-07 11:38:05开始、12:00:17正常结束，tmux及整批退出码为0。全部43个child阶段完成，48次模型请求包括六次1步first-JIT、10次短请求、20次独立4K请求和12次resident请求；没有失败记录或未执行的计划阶段。48份请求summary完整，其中42份validate/check保存了实际终态，六份first-JIT按原协议不保存terminal。167项原单元检查无skip/error，原监视器24项故障注入通过；没有ordinary性能block、memory或Nsight阶段。

本地`analysis/experiments/co_design_kvzap_cpu_candidates_validate_node01_20261207_r18/received/`已取回全部183份结果/日志/脚本/归档，共657184124字节。执行代码的230文件与归档一致，取回包及五份实验脚本与本地启动版本一致；编译缓存和解包源码继续保留远端。复核主档为同根`local_review.json`，原gate复核输出为`local_gate_review.log`。独立CPU复核在临时目录中运行原correctness及validation检查，只将reset记录里的远端文件路径映射到本地副本；未改变数值/JIT/reset/资源门槛，未覆盖原始gate制品，CUDA未初始化。本轮没有新模型、测试或性能运行。

**Verified（三候选验收）：** 下表中的“通过”既包括原实际运行门槛，也包括本轮对实际Tensor、合同和计数的独立复核。无oracle检查确实关闭generation及逐步数值oracle，前端score/window exact计数为0，没有把validate计时冒充无oracle运行。

| 候选 | 192/130 validate与无oracle check | 4K/257 validate与无oracle check | 短/长后置fixed | 事件诊断兼容性check | 常驻状态重置 |
| --- | --- | --- | --- | --- | --- |
| FFN先入队 `post_aux_after_ffn` | 通过 | 通过 | 均通过 | 通过 | 正、反序各一次通过 |
| Predictor MLP Graph `post_aux_graph` | 通过 | 通过 | 均通过 | 通过 | 正、反序各一次通过 |
| 两者结合 `post_aux_after_ffn_graph` | 通过 | 通过 | 均通过 | 通过 | 正、反序各一次通过 |

候选确实执行了对应机制：长请求三层中，FFN候选各有257次decoder提交、0次MLP Graph replay；Graph候选各有0次decoder延后提交、257次replay；组合各为257/257。Graph每层每请求build一次、预热三次，Setup留在请求内。各辅助分支每层256次consumer join、1次terminal join并完整排空；没有用旧post或省略最终交接得到通过。计数证明对应路径已启用，不证明有效重叠或性能收益。

**Verified（冻结对照与终态）：** 四次短fixed validate、五次长fixed validate共九个对照，与对应r7冻结参考的token、posts、checks和initial checks一致。其余fixed无oracle及resident请求也与冻结终态一致。所有Sparse的对应终态均与相应短/长r7 fixed逐值一致；Full与自身冻结Full一致，并非宣称Full与Sparse生成轨迹相同。42份终态共648个Tensor均复核shape、dtype、有限值和逐值相等，包括KV、选择、score ring、Attention输出及logits等实际字段。未观察到本批fixed自身或候选数值分歧，原deferred也通过；没有可报告的首个不同Tensor。

**Verified（首次JIT与状态重置）：** 六路first-JIT均从空路径缓存开始，Full形成6项、各Sparse形成8项；后续长validate/check和resident检查保持相应缓存项数，没有运行中补JIT。常驻正反序12次请求全部通过原reset门槛，第一次加载模型，其后11次复用且模型加载费用为0；请求绑定恢复，所追踪对象在清理后全部回收（Full每次22个，Sparse每次30个），各请求实际终态仍与对应proof一致。序列的formal_requests和warmup_requests均为0，这12次是正确性检查，不是正式配对性能样本。

**Verified（监视）：** 原始666个连续完整样本、1332次查询全部首次成功，监视器正常`STOPPED`，0 gap/query failure/sample failure/recovery/foreign，gap文件为空且无冲突标记。观察到38个GPU进程，分别为37个模型进程和一个GPU单元检查进程，均匹配本轮登记的PID/start_ticks。87份gate记录包含启动gate及43个child的86份前后检查；每个after使用child结束之后开始的新样本，且覆盖完整child区间。最大相邻采样结束间隔2.609秒；48次请求的clock均位于对应child内部，各请求内有1—13个完整资源样本，reset整个child有66个。采样未发现争卡或监视失效，不能排除采样间隙内短暂活动或共享Host影响。

**研究判断：** 此前缺失的三种CPU提交候选完整功能验收已在GPU3补齐。具备进入**同GPU3、相同冻结模型/输入/配置、相同计费合同**下受监视性能实验的功能条件，不需要继续把历史GPU4根因未定位当作当前GPU3功能数据不可用的理由。该判断不是历史bug修复证明，也不将一次完整通过推广为所有设备、负载和运行条件下的确定性。

**Proposed（性能阶段边界，未启动）：** 后续获授权启动时先重查GPU资源；沿用Full、fixed、原deferred和三候选六路普通配对协议，保留每请求Setup/Graph准备、Prefill、Decode、Finish和独立回收账本，保持原数值及资源检查。使用r18通过的同版本proof和匹配缓存，不能将本轮validate/check/事件诊断时间加入正式普通统计，或与旧GPU4结果拼组。若正式执行再出现轨迹、终态、reset、JIT或资源失败，保留失败并停止，不以本轮PASS豁免。此处仅确认功能就绪；本轮没有启动性能实验。

**Unknown：** 三种候选是否缩短普通Decode及完整请求、实际并发/Host提交/资源竞争如何变化、历史GPU4数值分歧的首算子与根因。r18回答“在这套合同下功能是否通过”，尚未回答“CPU优化是否产生净收益”。

### 16.28 r19六路普通配对性能启动（2026-12-07，GPU3）

**Verified（授权与启动）：** 用户在r18完整功能通过后授权六路普通配对性能实验。2026-12-07 13:19:57在`algorithm_new/node01`的GPU3启动，UUID为`GPU-6f7880e3-9b75-81cb-3abb-98e950db4989`；紧邻启动的资源检查为17 MiB占用、40310 MiB空闲、0%利用率，没有计算进程。窗口为`kvzap:cpu-perf-1207-r19-gpu3`（`@176/%176`），设置remain-on-exit，完成或失败后保留窗口与日志。没有停止其他用户进程。

本地记录：`analysis/experiments/co_design_kvzap_cpu_candidates_perf_node01_20261207_r19/`；远端独立结果根：`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261207_cpu_candidates_perf_node01_r19/`。使用r18同目录层级下的`code.tar.gz`解包运行，沿用其六路validate/first-JIT proof；六路Triton缓存复制到r19，Full为6项、各Sparse为8项，r18参考和缓存保持原位。没有部署当前工作树中后来加入的定位观测代码，也没有改变生产代码、依赖或数值门槛。

**执行合同：** 真实Qwen3-8B/BF16、4K输入、257步、seed42、阈值−4、W128，三层0/17/35接管、其余层原生Full，后端持有选定层历史。六路为Full、fixed、`post_aux_deferred`、`post_aux_after_ffn`、`post_aux_graph`、`post_aux_after_ffn_graph`。先运行正反序12次无oracle resident/reset检查（保留实际终态比较），通过后运行原`--host-submit-comparison`六block轮转/正反序协议：每block六次预热及12次正式普通O，每路合计12个正式请求，总计72正式/36预热。统计单位是六个block均值，不将token或同block内请求伪作独立重复，不混入旧GPU4批次。

**计费与停止规则：** 使用原paired runner和普通O配置，保持token轨迹、生命周期、选择摘要、JIT稳定、resident重置和机制计数检查；正式O不加入逐步数值oracle或额外诊断。每请求Setup、首次Graph准备、Prefill、Decode、Finish均计入，模型加载、预热和显式回收有独立账本，并同时统计Decode、Decode＋Finish、完整请求及含回收请求。原监视器、child登记、前后新采样及完整child区间gap检查保持；数值或资源门槛失败时整批停止、保留证据，不替换样本。结束时还要验证监视器正常收尾；没有自动Nsight、内存实验或追加block。

**Verified（启动脚本审查）：** 本地`bash -n`、七段内嵌Python语法检查、仅展开命令的dry-run通过；原monitor和child包装函数逐字相同，计划为12次check＋六block＋原统计入口。新增的启动前检查确认r18完成制品、源码归档、GPU/环境/输入与私有缓存一致；末尾区间复核在统计前要求全部八个预检/模型child成功且资源区间完整。这里只是启动流程检查，不能替代运行完成后的实际制品审查。

**Verified（单次启动观察，13:20:50）：** 预检于13:20:17通过：230文件执行源码与r18归档一致、六路缓存项数相符、Torch2.10.0+cu128/Transformers5.0.0/Triton3.6.0/FlashAttention2.8.3.post1与冻结配置一致，实际GPU UUID及4096个输入token一致。13:20:19进入reset_check，首次Full已通过原检查及对象回收，fixed开始；此刻仍处于验证阶段，尚无正式性能block。监视器RUNNING，26样本/52次查询，0 gap/query failure/recovery、无冲突标记；窗口存活，没有exit_code或finished_at。快照保存在本地及远端`startup_observation.json`。此后不反复轮询，等待任务结束后再审查完整制品。

**Unknown：** r19是否完整完成、全程资源是否有效、三候选是否改善Decode及完整请求，以及改善幅度能否超过配对波动。r18通过不豁免本批失败，也不构成历史GPU4故障修复结论。

### 16.29 r19结果：Graph改善原deferred，尚未取得相对Full的净收益

**Verified（实验完整性）：** GPU3上的r19于2026-12-07 13:19:57开始、13:41:51正常结束，tmux `%176`与整批退出码均为0。全部10个child阶段完成，包括预检、12次resident/reset检查、六个普通性能block、资源区间复核及原配对统计。120份请求summary和120份清理记录完整，角色为12次check、36次warmup、72次formal；每路12个正式请求，每block各两次。没有失败制品、补样、漏跑block或额外诊断任务。执行目录230文件与r18同一归档逐字一致；本轮只审查已完成制品，没有新模型、测试或性能实验。

本地`analysis/experiments/co_design_kvzap_cpu_candidates_perf_node01_20261207_r19/received/`已完整取回308份结果/日志/脚本/归档，共248866645字节；私有编译缓存与解包执行源码仍在远端原根。`local_review.json`为独立CPU复核结果，`local_review.log`保留复核过程，原始配对统计为`received/paired_analysis.json`。取回的启动脚本和监视器与本地启动版本一致，代码包与r18包一致，没有覆盖原始结果。

**Verified（数值与状态门槛）：** 12次正反序check保存了实际终态，共180个Tensor；形状、dtype、有限值及逐值相等均已在CPU复核，Sparse同时与共同fixed冻结终态一致，Full与自己的冻结终态一致。120次请求通过执行归档中原`_validate_sample`门槛：冻结合同与token、cache handoff/state、selector posts、257步生命周期、selected-cache所有权、无未来输入、无逐步oracle、JIT条目稳定及resident reset。每进程只首次加载模型，其余请求复用；所有请求的绑定恢复及追踪对象回收成立，Full为22个、Sparse为30个。

这里的数值证据有明确边界：**108次warmup/formal普通运行没有保存逐步Tensor或实际terminal.pt**，其数值约束是原协议的冻结token/选择摘要等检查，加上前置12次实际终态检查；不能将其写成“120次逐步Tensor exact”。本轮没有观察到fixed自身、原deferred或候选分歧，也没有捕获历史GPU4故障的首算子，不能宣称该历史bug已修复。Full与Sparse仍各循自己的冻结生成轨迹，不代表跨路径质量等价。

三候选实际机制计数通过：每层每请求FFN路decoder提交257次，Graph路MLP replay257次，组合两者各257次；Graph build1次、预热3次，费用留在请求内。所有辅助分支每层consumer join256次、terminal join1次，均closed/drained。原deferred的decoder延后提交和MLP Graph计数均为0，仍是原版对照，没有因路径回退产生假改善。

**Verified（资源监视与时钟）：** 监视器正常STOPPED；657个连续样本、1314次查询均首次成功，0 gap/query failure/sample failure/recovery/foreign，gap文件为空，无冲突标记。观察到的7个GPU进程正好对应reset及六个block，PID/start_ticks均与登记一致。21份gate包含启动及10个child前后gate；after均使用child结束之后开始的新样本，并严格覆盖整个child区间。最大相邻采样结束间隔2.611秒；每次请求时钟位于对应child内，每请求有3—5个完整资源样本。全部Setup/Prefill/Decode/Finish的perf时钟与wall时长自洽、顺序不重叠、包含于请求时钟内。监视采样未发现目标GPU争用，但不排除采样间隙内短活动或共享Host影响；全批load1观察范围9.81—11.60不能作具体延迟归因。

原统计入口在CPU按执行源码重算，所有统计与远端结果完全一致。复核时保留一个记录时点差异：`paired_analysis.json`引用统计开始前的656样本gate，而最终`run/resource_gate.json`是统计结束后的657样本gate；二者分别与gate历史倒数第二/第一项一致。初次复核直接使用最终gate导致整份JSON相等断言失败，日志保留；按原历史gate时点复算后完全相同。这是复核取快照时点的纠正，不是远端实验、数值或资源失败，也没有改变统计数据或门槛。

**Verified（普通结果，毫秒）：** 下表为六个block均值的平均，每block每路两个正式O请求。请求包含Setup/首次Graph准备、Prefill、Decode和Finish；模型加载、预热与回收另有账本，并额外报告含回收请求。Decode为整模型Decode wall span，包含前端、管理、提交及等待，不是稀疏Attention kernel时间。

| 路径 | Decode | Decode＋Finish | 完整请求 | 请求＋回收 | 请求相对Full |
| --- | ---: | ---: | ---: | ---: | ---: |
| Full | 8367.120 | 8367.324 | 8783.372 | 8928.368 | 基线 |
| fixed post | 8485.693 | 8486.292 | 8980.588 | 9123.615 | +2.245% |
| 原deferred | 8573.576 | 8574.692 | 9067.623 | 9223.113 | +3.236% |
| FFN先入队 | 8541.396 | 8542.503 | 9038.603 | 9181.008 | +2.906% |
| Predictor MLP Graph | 8435.465 | 8436.647 | 8948.521 | 9098.702 | +1.880% |
| FFN＋Graph | 8526.968 | 8528.169 | 9046.083 | 9198.393 | +2.991% |

所有Sparse相对Full的完整请求均为0/6组回本；含回收仍为0/6。fixed请求多197.216ms，名义95%配对区间[75.926,318.507]；原deferred多284.251ms，[217.698,350.803]；FFN多255.231ms，[188.514,321.948]；Graph多165.149ms，[91.741,238.558]；组合多262.712ms，[195.108,330.315]。因此本批没有相对Full的完整净加速。

**Verified（三候选相对原deferred）：** 以下“差额”均为候选减原deferred，负值更快；方括号为六个block配对Student-t、df5的名义95%区间。

| 候选 | Decode差额与区间（ms） | 完整请求差额与区间（ms） | 请求改善组数 |
| --- | --- | --- | ---: |
| FFN先入队 | −32.180 [−102.264,37.904] | −29.020 [−95.176,37.136] | 4/6 |
| Predictor MLP Graph | −138.111 [−221.036,−55.185] | −119.102 [−202.178,−36.026] | 6/6 |
| FFN＋Graph | −46.608 [−171.557,78.341] | −21.539 [−148.093,105.014] | 4/6 |

Graph的Decode＋Finish仍改善138.045ms，含回收请求改善124.411ms，区间[−224.656,−24.166]，各为6/6组改善；收益没有通过把费用移到Finish或回收来获得。它是本批最清楚的候选改善证据，但比较对象是**原deferred**。

相对fixed，Graph的Decode差−50.228ms，区间[−138.298,37.842]；完整请求差−32.067ms，区间[−123.565,59.431]，均4/6更快、区间跨零，尚不能确认稳定优于fixed。原deferred、FFN和组合相对fixed的完整请求均值分别为+87.034/+58.015/+65.495ms，区间也均跨零。组合并未表现出叠加收益：相对Graph请求多97.562ms，但区间[−31.360,226.484]仍跨零；2×2交互差额+126.582ms，[−28.764,281.929]，不能据此确认机制干扰的因果关系。

**Verified（计费能够解释到的阶段差额）：** Graph相对原deferred的Decode节省138.111ms，被Setup增加16.783ms、Prefill增加2.175ms、Finish增加0.066ms部分抵消，阶段间未归属间隙差−0.014ms，最终请求改善119.102ms。Graph每请求三层MLP构图准备的嵌套Host记录均值13.149ms，已包含在Setup中，不能再次相加；Setup增量也不能全部等同于这一个字段。

Graph相对Full仍有Decode多68.345ms、Setup多85.820ms、Prefill多9.991ms、Finish多0.979ms及未归属阶段间隙差0.014ms，共165.149ms。Graph的Decode差区间[−5.268,141.958]、1/6组更快；Decode＋Finish差69.324ms，区间[−4.315,142.962]。因此不仅完整请求尚未回本，也没有证据证明当前整模型单步Decode已稳定快于Full。不能用更长输出必然摊薄Setup来预测净收益，因为平均Decode差仍为正，而且未验证新的长输出负载。

阶段wall差额是非重叠的计费观察，不是Predictor、Mature、Attention、Host及GPU模块的因果成本分摊。正式请求内阶段间未归属间隙均值仍保留为Full/fixed/deferred/FFN/Graph/组合的0.084/0.089/0.112/0.112/0.098/0.099ms，没有强行归给某模块。普通同一路第二次减第一次仍可相差数百毫秒，例如deferred某block为+408.187ms、组合某block为−385.856ms；保留这些请求，没有删异常点或追加样本。区间只对应六个block，小样本假设及多项对比边界保留，未作多重比较校正。

**研究判断：** 本轮是有效的普通性能负/正结果组合：Graph相对原deferred有可重复的本批改进；FFN先入队及组合尚无可靠改善证据；Graph尚不能替换fixed为已证实更快的基线，所有Sparse仍无相对Full净收益。不能再笼统称“三种CPU尝试全无效果”，也不能把“改善了较慢的deferred”写成“Sparse已经获得端到端加速”。

**Unknown：** Graph改善中减少Host提交、GPU Graph执行及实际重叠各贡献多少；FFN为何没有形成稳定收益、组合是否存在资源竞争；普通关键路径的逐模块成本；更长输出及全层Sparse表现、HBM/能耗和质量等价性。本批没有Trace，不能用这组wall time证明kernel并发或断言138.111ms全是CPU节省。历史GPU4数值故障根因仍未知。后续机制研究应由用户决定，本轮未启动新实验。


### 16.30 r20最小O/M/T观测：同stream Graph对照与跨步消费者关联（2026-12-07）

**目的与边界（Proposed）：** 解释原deferred、FFN先入队、辅助MLP Graph及组合的Host提交、真实Kernel重叠和下一次同层消费者交接；新增fixed同stream＋MLP Graph以区分Graph集成本身与辅助stream组织。保留r19普通性能、fixed基线及所有失败证据。本批不是新的六block性能统计，不根据两组观测认定稳定净收益，也不自动追加完成探针、长输出或局部优化。

**Verified（代码与复审）：** 新增`FixedGraphKVzapFrontend`和`--score-execution post_graph`，复用原fixed完整post；仅捕获一token的原MLP，Mature仍由当前动态cursor单独提交。三次warmup、临时捕获stream和构图同步计入Setup；Decode的原hidden→固定8KiB槽复制、owner stream Replay和成熟全部计费，不增加运行时辅助Event/Wait。原fixed、early-score及post_aux类与r19冻结实现逐段相同。复用`LaunchTrace`和原配对验证器，增加小型`run_kvzap_launch_observation.py`常驻驱动；普通O继续拒绝观测字段，M/T只能显式进入独立观测门槛。静态hidden、Graph及输出加入请求回收弱引用检查。

分析器关联`(layer, post t)`到`U(t+1)`，Event必须对应同层、同结果代次的最后一次已捕获record。分别检查FFN与post的Host顺序、Predictor Graph四个Kernel、后端Graph五个Kernel及真实活动区间交集。消费者输出包含已捕获依赖、到达边界及Unknown等待；不把Host WaitEvent API、同步span或Kernel首尾跨度当成实际GPU阻塞/并发。M/T的Host scope顺序可以比较，O没有记录CUDA API，O与T的完整Kernel提交顺序是否相同仍Unknown。缺失记录、Graph内部节点或时钟关联失败会阻止后续观测；无工具丢失告警也不等于已证明零活动丢失。

**Verified（本地检查）：** 239项相关检查与24项监视器故障测试通过，包含真实CUDA下258步的评分、两次W128环绕、DROP、KV读写/终态及无逐步Host同步检查；新增普通/观测隔离、Graph计费和跨步Event代次测试。首轮扩展测试因同stream对象被调用辅助专用`close()`而失败，修正测试收尾分支后通过，未放宽数值检查。已有fixed/deferred Nsight原始SQLite在新分析器下通过中心点覆盖和跨步关联复查。脚本语法与差异检查通过；本地环境不同，不能替代远端Qwen/A100功能验证。

**实验合同（Proposed，流水线已启动）：** 仍为Qwen3-8B/BF16、4096输入、257 Decode、层0/17/35、−4/W128、真实GPU生产者与backend cache所有权。七路先执行原短/长exact、无oracle、first-JIT、fixed自身对照和14次正反序resident重置检查，共56次模型验证请求（含7次first-JIT）。通过后，六条Sparse各进行两组反向O/M/T，共36次测量；另有两个Full O锚点和26次warmup，总计64次观测阶段请求。O/M进程不挂Nsight，T独立进程预热后捕获U124—132，关注post128—130及同层U129—131；T的预热不冒充普通O。Setup、Prefill、Decode、Finish均在request内，加载、预热与回收另记。保留Trace末尾一次device drain及其扰动记录，不添加逐步同步。每次O/M/T在计时后执行原exact终态检查。

**Verified（部署与启动）：** 14:43检查GPU3无计算PID、0%利用率、40310MiB空闲；Host可用688GiB、磁盘可用5.2TiB，Nsight为2024.6.2。14:45:28在`tmux kvzap`窗口`launch-observe-1207-r20-gpu3`（`@177/%177`）启动。远端独立目录：`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261207_minimal_observation_node01_r20/`；本地准备与记录目录：`analysis/experiments/co_design_kvzap_minimal_observation_node01_20261207_r20/`。执行归档231文件已核对解包内容；其中未被本批调用的旧minimal-control工具保留r19归档版本，没有带入无关localization修改。原资源监视器和24项故障测试直接复用，逐child空闲检查、150秒有界新样本等待及严格区间gap检查保留；失败不换目录自动重试。

**Unknown：** 远端全部门槛、Trace完整性、实际Kernel重叠、普通收益与消费者等待尚待运行后原始制品复核；历史GPU4数值故障未定位或修复。启动不是实验通过。最终计时和资源账本允许未归属差额，不从Trace扰动中推导普通关键路径成本。


**r20启动后失败复核（Verified，14:46:30停止）：** 远端预检和监视器24项测试通过；239项单元测试中238通过，唯一失败为旧`test_real_cuda_graph_trace_capability`在`CUDAGraph.capture_begin`报`Inplace update to inference tensor outside InferenceMode`。批次退出1，模型请求为0，Nsight观测尚未开始。监视器正常STOPPED，31样本/62查询，0 gap/query failure/recovery/foreign；三个child退出和严格资源区间一致。原始run、XML、退出码、启动快照和`failure_review.json`已取回，r20不覆盖、不清理。

**测试修正与r21继续（Verified/Proposed）：** 失败的旧捕获测试此前不在inference模式，前面的GPU测试及实际模型Setup/Decode则使用inference模式。仅给该测试增加`@torch.inference_mode()`，保持三次Replay、精确输出、CUDA API/内部Graph节点和活动关联断言；模型和候选执行代码未改。修正后同一239项本地检查再次通过。r21先在独立进程比较normal→normal、inference→inference、inference→normal的小型Graph捕获，记录模式切换是否复现该异常；该检查不载入模型、不产生性能结论。随后重新执行全部原门槛和相同O/M/T计划。GPU3重新确认40310MiB空闲、无计算PID，r21于14:51:30启动于`tmux kvzap`的`launch-observe-1207-r21-gpu3`（`@178/%178`），远端目录后缀为`20261207_minimal_observation_node01_r21`，本地目录为`analysis/experiments/co_design_kvzap_minimal_observation_node01_20261207_r21/`。r20只说明旧测试的执行模式错误，尚不能据此认定框架内部触发机制，或宣称历史GPU4数值故障得到解释。


**r21单次启动核对（Verified，14:54:18）：** tmux `%178`存活，无整批exit/finished_at；远端239项检查全部通过、无skip，原Graph活动断言保留。Nsight能力检查捕获2个Graph内部Kernel、2条Event记录和4条同步记录，提交关联无缺失、工具日志无丢失/错误告警；这不证明后续模型Trace零丢失。fixed与fixed_graph的192/130短validate已通过，后续no-oracle及长验证仍待完成。监视器RUNNING，83样本/166查询，0 gap/query failure/recovery/foreign。启动快照和已结束阶段制品取回本地；此后等待整批结束，不反复轮询。

**r20触发条件的限制（Unknown）：** r21三个独立小型序列normal→normal、inference→inference、inference→normal均通过，最后一种没有复现r20异常。故只能确认旧测试栈报inference Tensor原地更新错误，统一测试上下文后完整239项序列通过；不能把“单纯切换inference模式”认定为充分根因，也不能将此与历史模型数值分歧等同。更深层测试顺序、内部状态或Profiler参与条件尚未归因，本批模型执行代码没有围绕它作修改。

**已完成启动制品的本地复核（Verified）：** 远端unit XML确认239项全部通过；取回fixed和fixed_graph短validate的实际summary与terminal，在CPU重跑原check_gate并逐值比较，两路token与终态一致，每层各131次score/window精确检查完整。没有本地运行Qwen或替代远端后续门槛；`local_startup_review.json`仅覆盖这两个已完成请求。


### 16.31 r21完成复核：Graph提交收益与真实重叠的分离

**结论（Verified与推断分开）：** r21完成原数值和资源门槛。FFN先入队及组合在Trace中形成了真实Kernel活动交叠，原deferred和辅助Graph在中心选点仍无交叠；普通O中收益方向较好的却是Graph。新增同stream Graph在完全串行的执行组织中也呈改善方向。证据支持Graph减少提交负担、使执行更紧凑是重要因素；不能再把Graph改善归功于已证实的并发隐藏，也不能说所有候选都没有实现并行。普通请求的完整差额仍未按因果贡献闭合。

**1. 完成、原始制品和数值复核（Verified）。** 2026-12-07 14:51:30启动，15:43:03结束，tmux `%178`及整批退出码0。103个child阶段全部完成；120份summary包含23次validate、7次first-JIT、90次check。按角色分为56次功能/重置请求及64次观测阶段请求；后者为26次warmup、14次O（含2个Full锚点）、12次M、12次T。T进程的12次预热不作为普通O。239项GPU/CPU检查和24项监视器测试通过，无skip。

取回467份原始制品、1766235902字节（约1.77GB），位于`analysis/experiments/co_design_kvzap_minimal_observation_node01_20261207_r21/received/`；231文件执行归档与部署快照一致。以归档中的原check_gate、no-oracle和resident验证器在CPU复核，并直接加载113份实际terminal，与r7固定参考或r18 Full参考逐值比较：1760个Tensor全exact，全部Sparse轨迹、逐步score/window/选择及fixed自身对照一致，14次正反序重置通过。Full只与其自己的冻结轨迹比较，不作跨Full/Sparse质量等价宣称。没有沿用PASS字段或退出码替代实际终态核对。

监视器正常STOPPED：1546样本、3092次查询，0 gap/query failure/recovery/foreign；103个child区间与207次前后资源gate逐项对应。监视为两秒离散采样，不能证明未采样瞬间零干扰或Host无抖动。本地复核初版误要求每个child内至少一次采样，遇到166ms的monitor_unit等短CPU阶段而停止；14个不足一采样周期的CPU阶段实际均有约1.91—2.11秒前后样本及原严格gate。复核改为检查原合同的前后边界和gap，保留初版日志，没有修改远端门槛或把它当成实验失败。r21本身无运行、数值或资源失败；r20旧捕获测试失败继续单独保留，简单模式切换未复现其深层触发条件。

**2. O/M/T扰动与捕获范围（Verified）。** 每路两个O、两个M、两个T；O/M同常驻进程，T独立挂Nsight进程，第二组反转路径、O/M及control/Trace顺序。请求都完整计入Setup、Prefill、Decode、Finish，加载、预热与回收另记。M−O完整请求差范围−164.287至+173.404ms（−1.804%至+1.947%），既有正值也有负值，不能把它当成纯NVTX成本。T−O为+6594.308至+7346.982ms（+72.527%至+82.208%），T不能作为普通延迟结果。

T内明确记录的capture_start/drain/stop合计5554.679—6068.233ms，已包含在Decode内；其中start约1.687—2.126秒、stop约3.865—3.963秒，末尾drain约0.815—0.832ms。即使只为核账从T−O差额中扣去这些不重叠工具span，仍有1039.629—1456.550ms未归属差额，包含其他工具影响、执行变化与O请求波动，不能重命名为算法成本或“修正后的O”。U124—132的Host Decode窗口，T比M长44.521%—50.385%，说明扰动不止工具启停。上述局部窗口没有对应的O逐步时间，不能用O总Decode/257代替。

12份SQLite用执行版分析器重新计算，108个中心选点（post128—130×3层×2组×6路）结果与远端逐项一致；Host perf_counter与NVTX端点关联全部通过，GPU活动通过Nsight API correlation关联。整个捕获窗口共324次后端Replay、162次Predictor Replay，后端每次5个Kernel，Predictor每次4个Kernel及1024B、16B两次D2D复制均捕获。Graph没有把四个MLP Kernel变成一个融合Kernel；每步评分/成熟仍在执行，固定hidden的8KiB复制也计费。没有丢失/overflow错误日志、GPU提交关联未解项或中心Graph节点缺失；这仍不是零活动丢失或物理时钟无限精确的证明。M/T Host scope顺序一致，O未捕获CUDA提交，不能证明O与T所有Kernel顺序及重叠量完全相同。

**3. 普通O结果（毫秒，仅两个请求/路，非新六block统计）。** Full两个请求是本批首尾锚点，不是每个候选的同期配对Full。其请求分别8599.002、8948.967ms，相差349.965ms，必须保留时间漂移/波动边界。

| 路径 | O Decode均值 | O Decode＋Finish | O完整请求 | O请求＋回收 | T与当前FFN交叠选点 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Full锚点 | 8358.964 | 8359.175 | 8773.985 | 8944.383 | 未采T |
| fixed | 8516.246 | 8517.066 | 9021.606 | 9213.923 | 0/18 |
| fixed同stream＋Graph | 8455.419 | 8456.194 | 8974.657 | 9156.658 | 0/18 |
| 原deferred | 8488.471 | 8489.503 | 8986.207 | 9160.655 | 0/18 |
| FFN先入队 | 8546.522 | 8547.445 | 9039.016 | 9180.364 | 8/18 |
| 辅助MLP Graph | 8393.244 | 8394.110 | 8900.602 | 9043.350 | 0/18 |
| FFN＋辅助Graph | 8531.743 | 8532.653 | 9042.665 | 9210.367 | 16/18 |

fixed_graph−fixed的两组请求差为−81.050、−12.849ms，均值−46.949ms；Decode差均值−60.827ms，Setup增加16.590ms，Prefill差−2.660ms、Finish差−0.046ms和阶段间残差−0.007ms均保留。辅助Graph−deferred请求差−51.850、−119.359ms，均值−85.604ms；Decode差−95.227ms，被Setup增加13.131ms部分抵消。FFN−deferred请求均值+52.809ms；组合−辅助Graph为+142.062ms。辅助Graph−同stream Graph的两组符号相反（+47.347、−195.457ms），均值−74.055ms不能证明辅助stream有稳定附加收益。

这些是两个O的方向性观察，不给新置信区间，不与r19合并。r19六block中辅助Graph相对deferred请求改善119.102ms、名义95%区间[−202.178,−36.026]仍是此前较强性能证据；r21用于解释机制。不能用本表宣布Sparse稳定快于Full或输出增长必然回本。

**4. Host顺序与Graph的作用（Verified，成本解释为推断）。** 108个中心点顺序都符合源码：fixed、fixed_graph、deferred和aux_graph先在attention退出处提交post，再进入FFN；after_ffn两路先完成post_prepare及固定hidden复制，然后提交当前FFN，最后在decoder hook提交评分/成熟。后一类确实将FFN提前入队，但主Host仍需执行这个post之后才能继续后续网络。

M中的Predictor提交窗口中位数：fixed98.265µs→同stream Graph11.774µs；deferred100.780µs→辅助Graph12.590µs；FFN先入队102.800µs→组合12.810µs。Graph使这段Host调用显著缩短，四个Kernel与两次小D2D工作仍存在。T中评分＋成熟Kernel首尾跨度均值，fixed142.051µs→fixed_graph54.424µs；这表明提交组织更紧凑，但跨度包含Kernel之间的复制/间隔，不能当GPU工作量或可消除延迟。

M完整前端Host段均值：deferred215.275µs、FFN拆分两段合计239.189µs；aux_graph120.612µs、组合拆分两段合计141.815µs。源码上的额外decoder hook、再次_decode状态检查及分段发布仍需要Host工作；原辅助事件与消费者join也保留。fixed/fixed_graph的M成熟窗口含718.049/472.780µs个别长span，未删除；报告同时保留均值、中位数及全样本，长span内部归因Unknown。M的Host段、T的Kernel活动和O请求来自不同观察，不能相加相减成净收益账本，更不能把约142ms的O组合差额全部归给某一个Hook。

**5. 实际交叠与消费者（Verified/Unknown）。** 统计使用真实Kernel活动区间并集交集，不用Event首尾跨度代替并发。fixed、fixed_graph、deferred、aux_graph的18个中心点均无与主stream其他Kernel交叠；四路均在前端Kernel结束后才提交后续主stream工作。FFN先入队在8/18点与FFN交叠，平均3.724µs，占其评分＋成熟Kernel时间总和约14.43%；组合在16/18点与FFN交叠，平均21.499µs，占约73.04%，与任意主stream Kernel交叠为17/18点。它们实现了实际交叠，不能再统一描述为“辅助stream没有并行”。这些比例仅描述T的中心选点，不是普通执行的隐藏比例或关键路径节省。

四条辅助路径全部72/72个下一次同层消费者关联到正确层、post结果代次和最新Event record；评分＋成熟Kernel在消费者到达下界前47.242—53.980ms结束。故选点没有观察到消费者等待仍在执行的评分/成熟计算。消费者到达下界至backend首Kernel的宽松上界56.961—97.188µs，含提交、排队与其他间隔，不能写成GPU等待；实际Event完成时刻、GPU stall、普通O的消费者等待仍Unknown。所有108个中心点的前端Kernel均早于Host post返回结束，这与“Host还在完成提交/返回，GPU计算已经完成”一致；不是CPU显式等待GPU的证明。

**研究判断。** 先前关于Host提交组织的重要性得到支持，但“取出辅助stream即可隐藏前端成本”并未被证实。Graph可以在同stream中压缩提交及Kernel间隔；其收益并不要求与FFN重叠。FFN先入队让已有GPU工作可以被交叠，但保留并增加了分段Host提交，当前Host链仍可能控制后续网络入队；组合重叠更大仍未形成O收益，说明重叠量不能代替净收益。SM/带宽/Cache竞争可能影响结果，但本批没有相应counter或隔离证据，不能确定它是组合变慢主因。普通请求的剩余成本与CPU/GPU关键路径贡献尚未闭合，不能笼统宣称“已证明全部是CPU问题”。

**Proposed（仅研究判断，未执行）：** 后续优先讨论减少实际Host提交/交接工作及其关键路径暴露，而非仅增大辅助分支的时间窗口；同stream Graph应继续作为区分提交收益和并发收益的对照。是否补较低扰动的消费者证据或其他测量由用户决定。本轮未启动新实验、未改运行代码、未提交或推送。

主要复核入口：`local_integrity_review.json`（实际终态/合同/资源）、`local_trace_review.json`（SQLite复算）、`mechanism_analysis.json`（全部O/M/T和Host/Kernel统计）及对应脚本，均在r21本地根目录。单个中间选点的实际活动图见[时间线示例](../experiments/co_design_kvzap_minimal_observation_node01_20261207_r21/observed_timeline.png)，选取group1/layer17/post129；图中未显示的区间可能有其他活动，不能视作空闲。

### 16.32 当前尝试的作用与讨论交接（2026-12-07）

**当前判断：** Graph已有减少Host提交负担及改善原deferred普通请求的证据；FFN先入队已形成真实Kernel交叠，但当前实现没有取得可靠普通净收益。两种改动解决的是不同问题，不能把“有并行机会”“已发生交叠”“完整请求更快”视为同一结论。r21没有实验或数值失败；其大幅Trace变慢主要说明观测改变了执行，不能据此判定普通实现比过去退化。

**Verified（尝试有效到什么程度）：** r19六block中辅助MLP Graph相对原deferred完整请求改善119.102ms、六组均改善，名义95%区间不跨零；但相对fixed的差异区间跨零，相对Full仍慢1.880%。r21仅两个O/路，同stream Graph相对fixed请求均值减少46.949ms，辅助Graph相对deferred减少85.604ms；FFN相对deferred增加52.809ms，组合相对辅助Graph增加142.062ms。这些r21差额只作方向性证据，不替代r19统计，也不合并跨轮样本。

**支持的机制解释（推断）：** CPU在原post内逐项提交评分/成熟后才继续提交后续网络；仅换辅助stream并未消除这段Host执行链。M中Graph把Predictor提交窗口中位数从约100µs压到12µs，同stream Graph也呈O改善方向，支持提交成本及执行排列是Graph收益的重要来源。Graph仍执行原MLP，未消除算法评分工作。FFN先入队使已有模型工作更早进入GPU队列，在T中确实与评分/成熟交叠；但Host仍需完成评分提交、状态检查和发布才继续后续网络，并增加拆分Hook及交接。组合的M完整前端Host段平均141.815µs，高于辅助Graph的120.612µs。新增Host工作可能抵消被交叠的GPU费用，但不能把M Host段与T Kernel时间相减，或把O的142.062ms全部归给Hook。

**Unknown与不能外推的结论：** 72个辅助消费者选点均在评分/成熟Kernel结束后到达，未观察到仍在执行的评分阻塞消费者；这不证明Event免费或普通执行完全无等待。普通关键路径各项贡献、组合变慢的完整归因、SM/带宽/Cache竞争仍未闭合。历史fixed自身及deferred数值分歧没有定位到已证实的首个错误算子，GPU3后来通过不能写成bug修复。长输出、全层接管、HBM流量与能耗收益均不能从本轮推得。

**Proposed与停止点：** 保留fixed冻结基线、同stream Graph对照、原deferred及所有正负结果；下一步讨论应区分减少实际Host工作、改变提交时序及降低交接费用，各自需要什么因果证据。这里没有选定或授权新的实现、补测、长度扫描或RTL。用户将与GPT讨论后决定下一步；本轮只更新本地记录、保存当前改动并同步到原Drive文档。请求继续完整计入Setup、Prefill、Decode与Finish，模型加载、预热和回收单列；失败和未归属差额保持原样。

**记录保存与同步（Verified）：** 原[系统收敛文档](https://docs.google.com/document/d/1V86YGGNZumNaSdBhCiIKNBIppaz1w62b4JV39kpyxWk)已新增第12节，原[Phase 2总记录](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)已新增第二十七节，两处首页状态一并更新。通过revision guard写入并回读，新增正文、两张原生数据表及旧正文/表格均核对一致，保留失败、扰动、归因Unknown及等待讨论的边界。Git保存范围为现有候选/观测/定位代码和测试、三份研究入口/报告、r19/r21的小型结果摘要与r21复核/绘图脚本及PNG；原始SQLite、nsys-rep、Tensor、模型和打包归档留在原目录，不纳入Git或上传Drive。提交前14个Python文件AST通过，其中11个与r21执行归档一致，另外3个定位文件与r16归档一致；本地禁用GPU后执行控制/定位检查69项全部通过，差异空白检查通过。本轮未改运行算法、依赖或验证门槛，未启动新模型/性能实验。


### 16.33 r21事件级离线补齐：局部完成提前、Host推进及消费者边界（2026-12-08）

**范围与结论：** 按用户授权，仅使用本地已有原始制品及执行源码补齐事件证据，没有修改生产执行、运行模型或启动补测。新增证据使判断更具体：FFN先入队及组合在T中不仅发生交叠，在定义一致的局部GPU完成端点上也通常更早；但对应M的Host提交区间通常更长。故不能说并行完全无效，也不能把完整O未改善的全部差额归给CPU。下一消费者的评分ready依赖已能给出更强的完成上界，精确Event执行时间及普通O关键路径仍未知。

**1. 原件、源码与可复核输出（Verified）。** 本地`received/`的467文件、1766235902字节与取回清单逐项路径/大小一致，包含12份模型实验SQLite和1份能力探针SQLite；探针不作为模型样本。相关9个分析/执行源码文件直接与原`received/code.tar.gz`逐字比较一致。旧`audit_source_path.txt`指向的临时解包目录已不存在，本次直接读取仍完整保留的归档，不依赖该临时目录，不访问远端或替换原件。既有113份终态/1760 Tensor检查由§16.31保留，本轮未重新运行模型数值验证。

新分析复用原`read_activity`、Host时钟关联、API活动关联和Event代次解析；12份时钟关联、108个中心点及原交叠/下一消费者结果一致。导出14688个Host API/GPU活动、1224个Host scope、1800个按中心点展开的阶段记录、79对实际Kernel交叠、2796项Event/同步/Graph元数据。API和活动均有原SQLite表名及真实rowid，可逐项查回原始起止与correlation；CSV和JSON保留整数纳秒，不以浮点秒对齐。

本地输出在[offline_events_20261208](../experiments/co_design_kvzap_minimal_observation_node01_20261207_r21/offline_events_20261208/)：

| 文件 | 用途与边界 |
| --- | --- |
| `events.csv` / `events.jsonl`、`host.csv` / `host.jsonl`、`stages.csv`、`cases.json` | 108点当前层及下一次同层消费者的API、Stream、Kernel、Memcpy、Graph节点、Host范围和来源；不是完整O时间线 |
| `event_dependencies.json`、`consumer_ready_bounds.csv` / `.json` | Event record/wait代次及新的设备完成上界；精确时间仍为null |
| `dag.json`、`edges.csv`、`relations.csv`、`overlaps.csv` | 16344个节点、17052条有类型的依赖边，以及单独的API关联/实际交叠；DAG无环，但未展开全部模型依赖，不计算伪完整关键路径 |
| `resource_ledger.csv` | 1386条按当前中心点、互斥最内层角色记录的Kernel活动、API区间并集、Memcpy/Memset；复制字节不等于实测HBM流量，Host区间不等于CPU忙时 |
| `request_ledger.csv` / `.json` | 14 O、12 M、12 T，共38个测量请求，分别保留Setup/Prefill/Decode/Finish及阶段间残差；工具费用已在T的Decode内，不重复相加 |
| `local_windows.csv`、`local_window_comparisons.csv`、`marker_local_windows.csv`及对应摘要 | 新的局部共同端点比较；M/T分别计算，不与O相加减或外推257步 |
| `inventory.json`、`validation.json`、`pipeline_check.json` | 原件清单、时钟/源码对应、14688项SQLite端点回查、交叠复算、DAG及整套离线导出复现检查 |

复核脚本为本轮实验根的`offline_event_review.py`；绘图为`plot_offline_events.py`。两组代表性选点均固定为L17/post129，并展示全部六路，未根据结果另选点：[group0时间线](../experiments/co_design_kvzap_minimal_observation_node01_20261207_r21/offline_events_20261208/timeline_group0_L17_post129.png)、[group1时间线](../experiments/co_design_kvzap_minimal_observation_node01_20261207_r21/offline_events_20261208/timeline_group1_L17_post129.png)。原始时间数字见`representative_events.csv`。group1同stream Graph的长FFN Host区间原样保留，不删除长span；其内部原因Unknown。

**2. CPU提交与GPU活动补齐到了哪里（Verified/Unknown）。** 当前和下一次同层Attention范围内的API、Kernel及复制均可关联；后端Replay进一步区分`_fill_current → _write → _publish → Attention main → combine`。后端首Kernel和实际Attention开始分别保存。MLP Graph的四个Kernel及两次小D2D保留，不能将Replay当作一个融合Kernel。

Host逻辑发布只给出合法边界：辅助路径在`score_ready.record`对应API返回之后、post退出之前；fixed在成熟提交完成之后、post退出之前。实际Python字段赋值没有单独端点，不能伪造精确发布时间。GPU层的`_publish`是KV metadata发布，与上述Host逻辑发布分别命名。Attention scope内QKV/Norm/RoPE活动有原始Kernel名和时间，但没有每个Python子算子的唯一标签，无法仅凭通用elementwise/GEMM名称确认全部算子角色。

DAG分别保存算法数据依赖、实现耦合、模型数据依赖、提交/Stream顺序、Event同步和Reader/Writer安全。API入口可以先于其GPU活动，API返回却可能晚于GPU开始；因此边明确使用entry或return端点，不能把API整段时长作为GPU前置延迟。资源竞争单列Unknown约束，不把时间交叠画成必须串行的因果边。简化关系如下，实际节点ID与证据见导出：

```mermaid
flowchart LR
    H[本层真实hidden] --> Q[当前QKV]
    Q --> U[当前后端读取前驱DROP及Attention]
    U --> P[Output Projection]
    P --> F[FFN]
    F --> R[后续层与下一token模型链 未完全展开]
    R --> N[下一次同层QKV]
    N --> C[下一后端供给及KV更新]
    C --> A[下一次Attention]
    H --> S[原Predictor]
    OLD[历史score t-128] --> M[融合Mature及写环]
    S -. 当前实现的新score写环依赖 .-> M
    U -. 单一DROP槽先读后写 .-> M
    M --> E[ready Event设备点 有上下界无精确时间]
    E --> C
```

图中`S→M`不是“成熟DROP算法依赖当前score”：DROP来自旧环槽；当前融合Kernel需要新score以完成写环。该实现边与历史score算法边分别处理。辅助Event顺序不套用到fixed的同stream路径。

**3. 交叠确实改善了一个局部完成端点，但Host区间通常增长（Verified，限各自观测模式）。** 统一定义T局部GPU跨度为：当前`o_proj`最后Kernel结束，到`max(当前FFN最后Kernel结束, 当前Mature结束)`。它衡量两部分GPU工作完成的局部边界，包含其中间隔，不等于整个decoder或请求时长。M单独定义Host跨度：`o_proj` Host范围退出，到post与FFN两个Host范围均退出；同样不是纯CPU执行费用。 **2026-12-08补测设计时修正解释：这个旧Host终点跨路径并不等价。after-FFN的post位于decoder forward hook、在最后残差之后；早提交路径的FFN标记位于最后残差之前。因此表中的+44.834µs/+28.369µs只能作为原定义跨度差，不能直接解释为额外Host工作。原数值与原件保留，新M0/M1改用后继norm的共同端点。**

| 候选减对应对照 | T局部GPU跨度均值差 | T跨度缩短点数 | M局部Host跨度均值差 | M跨度增长点数 |
| --- | ---: | ---: | ---: | ---: |
| 同stream Graph − fixed | −43.717µs | 17/18 | −95.997µs | 1/18 |
| 辅助Graph − 原deferred | −96.892µs | 17/18 | −77.723µs | 1/18 |
| FFN先入队 − 原deferred | −105.114µs | 18/18 | +44.834µs | 18/18 |
| FFN＋Graph − 辅助Graph | −118.206µs | 17/18 | +28.369µs | 16/18 |

均为匹配group/layer/post的不同请求观测点，不是18个独立请求或新置信区间；全部点及长span保留。两种跨度来自不同模式，不能相减得到净成本，也不能乘以771外推普通请求差额。

FFN先入队的10/18点，评分首Kernel实际到FFN结束后才开始；成熟结束在18/18点晚于FFN结束。组合的评分首Kernel仅2/18点晚于FFN结束，成熟在14/18点晚于FFN结束，故组合确实提高了交叠机会。原8/18与16/18真实交叠结果保持。所有六路108点的前端Kernel均在post Host返回之前结束，接下来的主stream活动API均在前端Kernel结束后才开始提交。对于FFN两路，主CPU仍在评分Hook返回之后才推进后续模型；这与“局部GPU工作提前完成、Host推进却未同比提前”相容，但不是普通O全部差额已被CPU解释的证明。

**4. 下一消费者：新增了ready Event的完成上界（Verified，限T）。** 原CUDA Event表没有设备时间戳，精确ready时刻仍无法直接读取。但可以利用已捕获的Stream顺序：在正确`score_ready.record`返回后提交到同一辅助Stream的后续GPU活动，只有在该Event之前的工作完成后才会执行。因此设备ready点不晚于该后续活动开始。事件ID、层、post代次、同一Host提交线程、同一device/context/stream以及API先后均逐项核对。

72/72个辅助消费者点满足：`Mature结束 ≤ ready设备点 ≤ 后续同stream活动开始 < 消费者到达下界`。按这个保守上界，ready至少提前24.105—47.891ms，均值32.457ms。例：`g0_post_aux_after_ffn_graph_trace/L0/post128`的Event 42，record为`RUNTIME/8791`；Mature结束408384524ns，后续同stream见证`MEMCPY/40`于431794865ns开始，消费者到达下界460065867ns，至少提前28.271002ms。全部出处在`consumer_ready_bounds.*`，可查原表/rowid。

这排除了这些T选点因“评分ready尚未满足”而被迫等待的情况，比只比较Mature最后Kernel更强。它不测量Wait指令本身的开销，不排除更早的Host提交延误、后端更新或其他排队，更不证明普通O也有相同等待特征。旧47—54ms只是Mature完成相对到达下界的提前量；新的24—48ms是Event完成保守上界的保证提前量，二者不是同一指标，都不是可自由利用的调度松弛。

**5. 缺口与是否值得补测。** 以下不是自动执行计划；现有制品能够支持的内容已先离线补齐。

| 缺失内容 | 现有边界 | 对下一步的影响 |
| --- | --- | --- |
| 普通O逐事件Host/GPU时间与完整关键路径 | O只有请求及阶段时钟；T局部扰动仍约45%—50%，无法从T回填 | 核心缺口。若要定量解释普通净收益，应讨论小窗口观测与同期O/M的合同，先验证扰动及提交顺序，不能扣工具时间伪造O |
| Host为何增加、哪些字段/Hook造成推进延迟 | M局部Host增长有证据；Python状态赋值只有边界，API间空隙包含CPU执行、调度和工具影响 | 最值得定向补齐：少量点记录prepare、两次检查、提交、发布、Hook退出及后继提交的必要Host端点；保持原验证检查，先测再决定是否合并或消除重复工作 |
| 精确Event完成与Wait指令设备成本 | T已有72/72 ready先于到达的顺序上界；精确设备端点缺失 | 当前不必为证明“评分是否迟到”再专门重测；只有研究Event/交接固定成本时才需要新的证据 |
| QKV子算子标签、hidden最早GPU就绪、Tensor实际读写指令时间 | 当前可见模块范围与Kernel，参数地址/逐指令访存未捕获；旧score生产及同环槽128步后的覆盖在窗口外 | 算法/安全依赖可由执行源码建立，具体就绪/覆盖时刻仍Unknown；若提出改变这些依赖的机制，才补对应端点 |
| SM、带宽、Cache竞争及实际HBM流量 | 有Kernel配置、活动和Memcpy字节，没有资源竞争counter或隔离对照 | 不能将组合变慢归因于竞争；目前没有必要先开展全量counter扫描 |
| 普通完整请求的剩余因果差额 | r19六block与r21两个O继续分开；阶段账本闭合，模块因果账本未闭合 | 保留未归属差额，不将局部微秒乘步数解释全部毫秒差，也不据此预测长输出回本 |

**6. 对实现方向的有界判断（Proposed）。** 现有证据支持优先审查`PostAuxKVzapFrontend.forward_hook → after_decoder_hook → _submit_post`中的两段Host处理：哪些检查仅依赖请求内不变绑定、哪些必须在第二阶段重新确认、哪些提交和发布能减少Host工作同时保留代次与Reader/Writer安全。改变目标应是缩短“后继模型工作被提交”的链条，而不只提高交叠比例。不能直接删除第二次检查、移除消费者依赖或改变原hidden/成熟语义；历史数值故障也没有因此被修复。Mature与新score的融合耦合属于可讨论的实现关系，但目前没有消费者因评分迟到而等待的T证据，不能仅凭128步成熟距离认定值得拆分。

本轮仅新增离线分析/绘图脚本、派生表与图，并更新现有研究记录。原SQLite、Trace、Tensor、归档、冻结基线与数值门槛保持不变；未执行GPU测试、模型/性能实验、远端任务、提交/push或Drive写回。是否补测及选择哪种机制，等待用户依据以上缺口决定。


### 16.34 第一阶段Host O/M0/M1实现与本地复审（2026-12-08）

**状态：Verified仅限代码与本地检查；真实模型兼容性、观测扰动和净收益Unknown。** 用户授权实现第一阶段，未授权远端启动或新优化候选。本轮未连接服务器、查询GPU、部署、运行Qwen/性能实验、提交或push。原`FixedSingleKVzapFrontend`、`FixedGraphKVzapFrontend`、`PostAuxKVzapFrontend`及后端执行文件未改。

**范围与共同端点。** 三路为`fixed_graph`、`post_aux_graph`、`post_aux_after_ffn_graph`。O仍使用原函数绑定；M0记录共同Host边界，M1补第一次/第二次`_check_decode`、输入代次检查、hidden复制、input-ready、辅助wait、stream范围、Predictor/Mature提交、ready记录、状态发布与消费者检查/join。窗口为128—131：中心post128—130，下一消费者129—131。当前`o_proj`返回到下一层`input_layernorm`入口/返回作为共同区间；层35使用模型final norm。包含最后残差和decoder Hook，避免旧FFN终点跨路径不一致。Python算子边界不是精确CUDA API时间。

**实现与复用。** `sparse_kv_timeline.py`新增Host-only观察器，复用LaunchTrace的Hook、步窗口和逆序恢复；不调用NVTX、Profiler、额外CUDA Event/Wait/Query/Synchronize。记录空间在Setup预分配，外围记录perf及线程CPU时钟。M1在Setup根据原函数生成插入计时范围的诊断副本，移除插桩后的AST必须与原函数一致，源位置改变或歧义即报错；Prefill和未选调用仍委托原函数。两模式的inactive包装也可能产生Host扰动，不能视为零成本。函数AST等价与CPU模拟不能替代原真实模型精确门槛。

`run_kvzap_single_path.py`仅显式观测模式启用上述逻辑，观察器分配/构造计入Setup；导出在请求外单列。`run_kvzap_paired_measurement.py`只增加M0/M1的独立opt-in校验，普通配对入口继续拒绝观测，原数值、no-oracle、JIT、生命周期、状态重置与完整计费检查未降低。

`run_kvzap_launch_observation.py`提供两组反序调度：第一组O/M0/M1/O，第二组O/M1/M0/O，三路共24测量请求，加首尾Full/fixed四个普通锚点，共28测量请求及10预热。Full/fixed锚点不是正式配对性能证据。`--prepare-host-study`从r21本地原启动/监视模板生成独立目录，只准备文件、不执行；保留监视器源码、超时/恢复/gap检查、PID登记、child前后新采样和退出收尾。Full、fixed及三条Graph路径按原适用范围完成短/4K精确验证、no-oracle、前后fixed、first-JIT及10次正反序reset检查。省略不属于本轮的两条非Graph候选和Nsight捕获阶段，不新增性能或优化任务。未来运行仍需另行授权，并设置新的TASK_ROOT及已获准空闲GPU_UUID。

`analyze_kvzap_launch_trace.py`复用既有区间并集计算，增加Host-only覆盖/顺序/嵌套审查、9个共同中心点、两次检查分别编号、互斥最内层账本与未观测Host间隔。整组review逐请求复用原门槛、加载实际terminal与proof精确比较，并核对request时钟在监视child区间内。输出每次请求的Setup/Prefill/Decode/Finish、残差、Decode+Finish、请求及含reset总时间；模型加载、导出和离线分析另记。输出M0/M1相对两侧O的差、M1−M0局部扰动及同模式路径差，不扣除插桩费用伪造O，不计算两个组的性能置信区间。GPU等待、Kernel顺序等价和普通关键路径贡献保持null/Unknown。

**实际本地检查。** 禁用GPU后运行`tests/test_kvzap_single_path.py`、`test_kvzap_post_aux.py`、`test_kvzap_launch_observation.py`、新增`test_kvzap_host_observation.py`、`test_kvzap_request_trace.py`、`test_kvzap_request_trace_analysis.py`：236通过、31项CUDA依赖检查跳过，未当作通过。复用监视器的24项CPU故障注入全部通过，没有实际nvidia-smi/监视进程。生成脚本`bash -n`、8个修改/生成Python文件AST解析和`git diff --check`通过。准备命令仅在`/tmp/kvzap-host-stage1-review-20261208`生成可复查脚本及辅助文件，没有执行脚本。

首轮测试曾发现新增的额外reverse与已有逆序恢复叠加，使M1包装残留；已删除重复恢复逻辑，成功及失败路径的恢复检查均通过。三路O/M0/M1在CPU假设备上原调用顺序、原检查失败、状态推进和输出一致；覆盖缺失、错误终点、少一次检查、额外查询、记录数异常均会被拒绝。最终复审未发现新的生产执行改动。真实GPU、Qwen数值门槛和M0/M1扰动仍待获授权后验证；历史GPU4数值问题未被修复。


### 16.35 r22在GPU3启动第一阶段O/M0/M1补测（2026-12-08）

**状态：LAUNCHED_NOT_COMPLETED；启动不代表验证或实验通过。** 用户明确授权检查GPU3、空闲后同步并在`tmux kvzap`启动。本轮仅启动既定第一阶段，不新增优化候选、Nsight、性能block或后续实验。12:45:23启动前再次确认`algorithm_new/node01`物理GPU3为A100-PCIE-40GB，UUID `GPU-6f7880e3-9b75-81cb-3abb-98e950db4989`，使用17MiB、空闲40310MiB、利用率0%，没有计算PID；旧实验窗口及其他GPU任务未改动。

**运行与快照：** 12:45:24在`kvzap:host-stage1-1208-r22-gpu3`（`@179/%179`）启动。远端独立根为`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261208_host_submission_node01_r22/`；本地登记在`analysis/experiments/co_design_kvzap_host_submission_node01_20261208_r22/`。使用HEAD `77dbee2`上的当前工作树快照，238文件、3666136字节，代码包845083字节；包含新增Host测试及其依赖的四份r21小型模板/监视文件。封包时与本地文件逐字比较，远端解包后与归档逐字比较，通过脚本语法检查。仅写入本轮独立目录，未覆盖远端工作树、旧结果、参考、权重或环境。

**原合同与阶段：** 原监视器及启动/child前后新采样、gap、进程身份与最终收尾检查保留。先监视器单元、环境/冻结输入预检、单元检查，再按原适用范围执行短/4K精确验证、no-oracle、前后fixed、first-JIT及五路正反序10次resident/reset；独立validation gate通过后才进入三Graph路径两组反序O/M0/M1/O和四个Full/fixed锚点，共28测量请求、10预热。每请求Setup、首次Graph、Prefill、Decode、Finish保持完整计费，加载/预热/reset及观测导出另列。数值或资源失败停止并保留证据，不自动补样或重启。

**单次启动核对（12:46:05，Verified）：** tmux窗口存活、没有exit_code或finished_at，目前`unit_checks`进行中。监视器24项故障注入阶段和preflight已通过；实际导入版本为Torch2.10.0+cu128、Triton3.6.0、Transformers5.0.0、FlashAttention2.8.3.post1，GPU UUID与冻结Prefill token核对成立，`force_cudagraph_gc=False`。监视器RUNNING，20完整样本/40查询，0 gap/query failure/sample failure/recovery，无冲突标记，gap文件为空。单元结果、真实模型验证、O/M0/M1及最终监视收尾均Pending；不以启动状态代替终态核对。

部署前的包元数据读取曾因Torch distribution省略CUDA后缀、`flash_attn`名称下划线而误触发预检断言；已记录于`deployment_precheck_notes.json`，通过安装版本文件及上述流水线实际导入核对纠正，没有安装/替换依赖，也不是模型数值或资源失败。启动收据、资源预检、源码部署核对及`startup_observation.json`已保存。启动后不反复轮询，等待用户通知完成后再审查完整制品。


### 16.36 r22完整复核：额外检查可定位，普通请求因果贡献尚未闭合（2026-12-08）

**结论：Verified——实验完整完成、原数值及资源门槛通过；Unknown——Host各项工作对普通请求的因果延迟。** 本轮只取回制品并进行CPU离线复核，没有修改生产执行、启动新模型/性能/Trace或调整验证门槛。原始制品在[本地received](../experiments/co_design_kvzap_host_submission_node01_20261208_r22/received/)，264文件、1190764816字节（约1.19GB）；其中terminal约1.139GB，无本轮Nsight制品。远端独立根保留不动。

**完整性与门槛（Verified）。** r22于12:45:24启动、13:13:02正常结束，tmux `%179`退出0；45个child全部完成。76份summary包含15 validate、56 check、5 first-JIT；五路适用短/4K门槛、前后fixed、no-oracle及10次正反序reset成立。71份实际terminal在CPU直接与r7短/长fixed及r18 Full参考比较，1088个Tensor形状、dtype、有限值及逐值一致，Full只与自身轨迹比较。38次观测序列请求为10预热、28测量，其中16 O、6 M0、6 M1；reset的10请求另列，不进入普通均值。远端267项单元检查全部通过且无skip，监视器24项故障注入通过。238执行文件与本地封包及当前对应源码逐字一致，原件路径/大小完整。

**资源（Verified，保留采样边界）。** 监视器正常STOPPED，829样本/1658查询均首次成功，0 gap/query failure/sample failure/recovery/foreign，无冲突标记；45个child区间及91个gate逐项对应，40个GPU PID均匹配登记身份。最大相邻完整样本结束间隔2.231秒；两个短CPU child由相邻有效样本及原gate覆盖，不要求强行存在区间内样本。原`host_study_analysis.json`的`final_monitor_shutdown=Pending`是最后review尚未退出时写入的历史状态；本次用实际最终STOPPED及exit核对收尾，不改写原JSON。采样没有排除Host抖动或未采样瞬间干扰。

离线审查脚本及输出：[local_review.py](../experiments/co_design_kvzap_host_submission_node01_20261208_r22/local_review.py)、[local_integrity_review.json](../experiments/co_design_kvzap_host_submission_node01_20261208_r22/local_integrity_review.json)；Host独立分项复算：[local_host_review.py](../experiments/co_design_kvzap_host_submission_node01_20261208_r22/local_host_review.py)、[local_host_review.json](../experiments/co_design_kvzap_host_submission_node01_20261208_r22/local_host_review.json)。12份观测、1524个Host范围、108个中心点的原分析重算完全一致；另外按直接子范围扣除法独立重算互斥账本，与原边界扫描方法一致。所有请求阶段时钟、阶段间残差及含reset计费闭合，没有以PASS字段代替实际终态或原始端点。

**普通O结果（描述性，不是六block正式性能结论）。** Full/fixed各2个首尾锚点，三Graph路径各4个O（两组、每组前后各一次），不能把两组或18个局部点当作充分独立重复，也不与r19拼组。

| 路径 | O请求数 | Decode均值ms | 完整请求均值ms | 含reset均值ms |
| --- | ---: | ---: | ---: | ---: |
| Full锚点 | 2 | 8083.372 | 8495.450 | 8646.209 |
| fixed锚点 | 2 | 8384.697 | 8878.511 | 9047.367 |
| fixed同stream Graph | 4 | 8398.353 | 8922.414 | 9067.724 |
| 辅助Graph | 4 | 8504.094 | 9036.567 | 9214.303 |
| FFN先入队＋Graph | 4 | 8351.599 | 8871.028 | 9036.372 |

三Sparse Graph均值仍高于Full锚点，本轮没有显示完整请求净收益。组合相对辅助Graph在group0的Decode/请求为+83.379/+56.488ms，在group1却为−388.368/−387.566ms；辅助Graph相对同stream Graph的请求差也从−51.454ms变为+279.760ms。故不能因组合总体均值较低宣称新优化获益，也不能继续把“组合必然较慢”当作稳定事实。同一路同组前后O的请求变化可达241.280ms，所有样本保留。

**共同Host终点与扰动（Verified，限观测模式）。** 以下统一从当前o_proj Host退出到后继norm Host进入，均包含最后残差和decoder Hook。单位µs，每格9个中心点均值：

| 模式/组 | fixed Graph | 辅助Graph | FFN＋Graph | 组合减辅助Graph |
| --- | ---: | ---: | ---: | ---: |
| M0/group0 | 375.358 | 416.588 | 440.620 | +24.032 |
| M0/group1 | 367.469 | 539.804 | 427.359 | −112.445 |
| M1/group0 | 417.941 | 488.375 | 510.616 | +22.241 |
| M1/group1 | 406.362 | 514.728 | 519.143 | +4.415 |

统一终点后，没有稳定复现组合M0区间更长。group1辅助Graph的M0变长分布在post、FFN和未标记间隔，不能借另一请求的M1分项补填其原因。M1−M0按匹配点计算：同stream Graph均值+40.738µs（18/18变长），组合+80.890µs（18/18变长）；辅助Graph均值+23.355µs、12/18变长，中位+69.375µs，含负值与长点，不剔除。消费者Host范围也被插桩放大：辅助Graph M0/M1均值28.566/78.631µs，组合23.800/63.568µs。因此M1不能作为未插桩费用账本。

完整请求相对同组两侧O均值的差，M0为−0.984%至+2.002%，M1为−1.253%至+2.650%；这些是模式差、顺序与请求波动的混合观察，不是纯工具开销估计。M1构造诊断副本等Setup差额为+15.099至+89.031ms，已计入请求；导出与离线分析单列。不能因为请求百分比小就忽略局部明显扰动，也不能扣除M1−M0伪造普通时长。

**具体定位所得（Verified与Unknown分开）。** M1三路第一次`_check_decode`均值约14.7—15.0µs；组合独有的第二次检查均值17.255µs、范围16.830—17.590µs，18/18实际执行，位置在FFN后decoder Hook内、后继norm之前。代码与记录证明这段Host工作位于后续模型调用之前，但其未插桩成本、可安全消除比例及完整请求贡献仍Unknown。辅助路径stream上下文的互斥剩余范围约24.8—27.0µs，包含进入/退出和观测/解释器开销，不能称为精确CUDA切换成本；Host逻辑发布均值仅约2.7—3.4µs。消费者owner检查约14.5—14.7µs、wait_event Host调用约5.6—5.7µs；后者是提交侧范围，不是GPU等待时间。所有这些数值均来自M1，不能直接累加或乘771归因O差额。

最长消费者点为group0辅助Graph、L0/U131：before_consumer跨度247.700µs，线程CPU跨度245.731µs；其中194.170µs在第一个owner_check范围开始之前，而wait_event Host调用仅5.290µs。源码该处首个原操作就是owner检查，故长前缀包含包装/观测/Python运行时处理，不能全部归给检查或GPU同步；是否GC等具体原因未捕获，保留Unknown。各共同区间线程CPU时间与wall接近；CPU采样时刻被perf端点夹住，部分线程跨度略大于更窄wall区间是端点包络差，不能产生负等待或直接解释为线程调度时间。

**研究判断。** 第一阶段完成了“统一端点、指出额外检查与交接位置、明确扰动和残差”，未完成“证明普通请求关键路径的因果成本”。本轮没有GPU活动捕获，不能新增Kernel并行/ready迟到/消费者GPU stall结论；r21的T证据继续仅适用于其捕获执行。也没有证据说明删除第二次检查就能回本，不能放宽原代次/读写安全门槛。若继续，应先讨论一个保持语义和安全检查的单因素普通O对照；本轮不实现或启动该步骤，历史GPU4数值故障仍未定位。

**归档与Drive同步（2026-12-08）。** 已原位更新[系统研究文档§14](https://docs.google.com/document/d/1V86YGGNZumNaSdBhCiIKNBIppaz1w62b4JV39kpyxWk)和[Phase 2第二十九节](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)，并更新两份文档首页状态；回读确认原历史正文和31张原生表格保留，新增普通O结果表逐格核对。同步涵盖r21端点修正、r22完成与监视证据、普通O、M0/M1扰动和Unknown，不作为后续执行授权。

本次本地提交范围为O/M0/M1观测实现、测试、r21离线分析与r22复核脚本、必要的小型结果摘要及现有研究文档。准备器及测试依赖的r21启动器、review、监视器和监视器测试模板一并纳入，避免新检出缺失；大型Tensor、SQLite/Trace和源码压缩包留在原结果目录，不进入Git。238个部署源码文件与r22归档逐字节一致，沿用已完成的267项远端测试及24项监视器测试；本轮仅做语法、差异、提交范围及文档回读检查，没有重跑模型或性能实验，也不执行git push。

## 17. 三层Attention与完整36层执行：原始Trace离线研究（2026-12-08）

### 17.1 研究问题、原件与可复跑入口

按用户授权，接续Drive系统文档§15及Phase 2第三十节，仅用本地完整模型Trace研究：L0/L17/L35的Attention节省在36层中占多少、能否推动模型完成，以及Predictor/Mature在依赖图中的作用。**没有扩大接管层、修改生产执行、启动GPU/模型/性能实验或新增Trace。** 以下活动与依赖观察来自2026-12-01 r2的原fixed同stream路径，不是r19/r22的MLP Graph成本，也不替代r21辅助分支交叠证据。

重新流式读取`co_design_kvzap_request_trace_node01_20261201_r2/received/request_trace_comparison/`中的两份bench原件：

| 原始请求目录 | request_trace.json字节数 | 原始事件数 | GPU活动／唯一API关联 |
| --- | ---: | ---: | ---: |
| `05_bench_full_T` | 1,621,318,864 | 5,420,966 | 555,236 / 555,236 |
| `04_bench_fixed_T` | 1,635,609,482 | 5,473,093 | 560,063 / 560,063 |

两份sidecar、summary、原资源审查、执行源码归档及旧逐事件审查均存在。解析复用`review_trace_stream.StreamJSON`及现有`analyze_kvzap_request_trace.py`的时钟、scope和CUPTI关联逻辑；新增实验内[离线脚本](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/review_model_layers.py)，schema为`kvzap-model-layers-1`。文件大小、mtime、解析器及关联覆盖写入`full/sparse_extraction.json`；没有为此增加原件哈希清单。两份bench的Host四端点偏移交集均通过；GPU使用同次CUPTI关联时钟，物理校准精度及绝对无活动丢失仍Unknown。

输出在[offline_model_20261208](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/offline_model_20261208/)，原始Trace及旧分析未覆盖。重新解析原件需指定一个不存在的新输出目录：

```bash
python3 -B analysis/experiments/co_design_kvzap_request_trace_node01_20261201_r2/review_model_layers.py --output /tmp/kvzap_model_layers_new
```

已生成目录可使用`--reuse-extract`重新计算表格和图；会先检查原件size/mtime与提取记录一致，不再重新读取巨型JSON。运行只用CPU；本轮完整解析放在本地`tmux kvzap:offline-model-1208`，没有远程任务。

### 17.2 分类、覆盖与比较合同

**Verified：** 每路四类模型范围均完整覆盖36×258；每路有9,252个实际Decode层调用、各9,252个Attention Main及Combine。三接管层各257次Replay，Full每次6个Kernel、Sparse每次5个。首次Graph准备中另有每路9个Main＋9个Combine预热活动，全部单列到`decode_graph_setup`，没有混入257次实际Attention；Prefill call0也单列。

GPU活动先通过唯一correlation关联CUDA API，再沿同线程Host scope找layer/call，**不按GPU时间落入某个Host范围来猜层号**。QKV投影根据Attention范围内的`aten::linear`提交归属识别，每层每call恰好三次，36×258检查全部通过；o_proj、FFN及模型末端投影分别归属。Flash/FMHA实际Kernel按Main/Combine识别；后端fill/update与评分/成熟按源码、范围和Kernel共同识别。Attention范围内剩余的norm/RoPE/原生Cache等活动保留粗分类，未把它们全部归为KV搬运；未分类模型/runtime活动另列。分类为互斥Kernel活动，不相加父子Host跨度。

**比较限制：** Full/Sparse提示、逻辑长度与Q/new-KV形状合同相同，但自由生成从第3个token分歧，Sparse历史KV集合不同；Trace关闭了逐算子shape/Tensor记录，也未保存逐步各head的真实可见KV长度。本轮逐call表采用“同层、同call索引的描述性对照”，不称为相同hidden/QKV输入的配对反事实。即使前两个输入token相同，也没有逐层激活相等的证据。Sparse可见长度缺项为Unknown，不能用4096+call逻辑长度冒充实际Sparse读取量。

### 17.3 36层活动分布与三层收益规模

**Verified，严格为捕获的Kernel活动累计。** 257步实际Decode中，Full全部36层Attention Main＋Combine为**316.961096ms**；其中三接管层25.731553ms，占全部Attention活动的**8.118%**，其余33层291.229543ms。三层在全部Full Decode Kernel活动5693.829515ms中只占**0.452%**。这不是根据3/36推算，也不是普通wall占比。

三层局部账本如下，单位ms，均只计257次实际调用：

| 层 | Full Main / Combine | Sparse Main / Combine | Attention活动减少 | Sparse Predictor | Sparse Mature |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0 | 5.828 / 2.681 | 2.655 / 2.210 | 3.644 | 5.678 | 0.688 |
| 17 | 5.920 / 2.704 | 4.290 / 2.523 | 1.811 | 5.732 | 0.645 |
| 35 | 5.907 / 2.691 | 2.498 / 1.801 | 4.299 | 5.736 | 0.690 |
| 合计 | 17.655 / 8.077 | 9.443 / 6.535 | **9.754** | **17.147** | **2.022** |

三层Attention活动下降37.905%，但9.753562ms只相当于全部Full Decode Kernel活动的**0.1713%**，平均每个完整Decode步37.952µs、每个接管层调用12.650µs。这里的“每步”是257步Kernel活动差的算术平均，**不是普通单步wall加速**。L0/L17/L35的Full Attention每call均值分别33.109/33.557/33.457µs，Sparse为18.932/26.512/16.728µs；完整中位数、P05/P95及逐call原数据见CSV/JSON。

三层QKV供给Full/Sparse为1.857425/2.703189ms，KV更新为4.658595/4.188913ms；后端Replay整体减少9.377480ms。Sparse另加Predictor/Mature 19.168858ms，因而这个有限设备活动账本净增9.791378ms。它说明当前实现增加的活动量不可忽略，**不等于算法必然开销、普通请求额外延迟或CPU成本**。

![36层Attention分布及完整模型活动构成](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/offline_model_20261208/model_activity.png)

### 17.4 完整模型工作构成与未归属项

下表为全部36层**实际Decode**的互斥Kernel活动，首次Graph准备单列，单位ms：

| 类别 | Full | Sparse | Full活动占比 |
| --- | ---: | ---: | ---: |
| FFN | 2370.373 | 2378.299 | 41.635% |
| QKV投影 | 533.767 | 537.380 | 9.375% |
| Attention输出投影o_proj | 371.519 | 372.772 | 6.526% |
| 模型末端LM head投影 | 220.142 | 220.229 | 3.867% |
| 全部Attention Main＋Combine | 316.961 | 313.002 | 5.567% |
| norm/残差/RoPE/原生Cache等粗分类 | 1853.586 | 1887.664 | 32.557% |
| 三层供给与KV更新 | 6.516 | 6.892 | 0.114% |
| 三层Predictor/Mature | 0 | 19.169 | 0 |
| 其他模型/runtime未细分 | 20.420 | 20.878 | 0.359% |
| 合计 | **5693.284** | **5756.286** | 100% |

另有首次Graph准备Kernel活动Full/Sparse 0.545509/0.384319ms，加入后与旧§12账本5693.829515/5756.669864ms一致。Memcpy/Memset在机器可读账本中单列，不混入上表Kernel分母；Kernel内访存并未计为实际HBM事务。Prefill Attention活动41.289598/40.888076ms单独保留，不能混入Decode。

未接管33层的Attention活动在两份Trace间也相差+5.794170ms，所以全部Attention的观察差为−3.959392ms，而非三层的−9.753562ms。它提示跨进程轨迹、频率和执行条件差异需要保留，**不能把未接管层的变化也归因于Sparse机制**。完整Kernel活动差也不能填入普通O的模块成本账本；较大的norm/RoPE/Cache粗分类仍不能精确分配到每种机制。

### 17.5 依赖图、后继提交与关键路径边界

导出完整CUDA API节点、GPU节点、同线程/stream顺序及CUPTI提交边，并补充来源于冻结源码/模型合同的hidden、投影、Attention、残差/FFN、层间和跨步生成依赖；稀疏部分另含W128成熟、post(t)→U(t+1)、DROP复用与KV Reader/Writer关系。每条边保留类型、依据及原始event index。资源竞争单独为Unknown，没有凭重叠建立竞争依赖。未恢复的Event目标、静态Graph内部拓扑及全部Tensor地址读写关系仍为空。

**Verified：** 两份历史Trace的实际Decode捕获GPU活动均在stream7，跨stream活动交叠为0；三层Attention、Predictor/Mature因此确实位于这条观察到的stream执行链。**这不否定r21 FFN候选已有的交叠，也不证明它们都位于完整Host/GPU最长关键路径。** 当前图是有类型、已检查时间一致性的部分DAG，普通O以及完整Trace的可解释关键路径长度均保留null。

进一步逐点检查后继API，得到以下Trace内边界，单位µs；每项均771个点：

| 前驱GPU完成→后继Kernel启动API开始 | 均值 | 中位数 | P05—P95 | 正间隔点 |
| --- | ---: | ---: | ---: | ---: |
| Full Attention Combine→o_proj | 78.305 | 72.726 | 68.960—87.552 | 771/771 |
| Sparse Attention Combine→o_proj | 91.971 | 89.729 | 79.543—103.817 | 771/771 |
| Sparse Mature→残差/post-attention norm首活动 | 74.269 | 72.226 | 69.583—80.261 | 771/771 |
| Sparse Mature→FFN首活动 | 356.174 | 341.274 | 332.726—403.076 | 771/771 |

全量GPU流记录另外确认：三层Attention Combine的下一条捕获活动确实都是o_proj；Sparse Mature的下一条确实都是残差/post-attention norm，未在两者间观测到另一个GPU活动。Mature→FFN范围中包含残差、norm及其提交等必要工作，不能把341µs全部称为Host空等。上述全部是**实际GPU完成到实际launch API开始**，不是Host函数跨度，也不是Event等待时长；没有观测活动仍不构成绝对GPU空闲证明。

**Inference（条件判断）：** 若保持这份Trace中的Host提交时序不变，仅让Attention更早结束，不能使尚未提交的o_proj提前执行；仅缩短Mature也不自动让残差/norm提前提交。这为“局部Kernel变快不一定推动模型完成”提供了具体边界，但不证明普通O收益为零，也不确定是否存在可通过改变提交组织消除的间隔。Profiler/Hook自身、Python运行时、库准备及真实同步各占多少仍Unknown，不能把这些间隔都算成可消除CPU成本。

三层U129代表性图使用实际活动端点（相对本层Attention Main开始），节点同时标活动累计和首尾范围，二者不混算：

![L0 U129部分执行DAG](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/offline_model_20261208/dag_L0_U129.png)

![L17 U129部分执行DAG](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/offline_model_20261208/dag_L17_U129.png)

![L35 U129部分执行DAG](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/offline_model_20261208/dag_L35_U129.png)

### 17.6 Predictor与Mature在图中的职责

Predictor读本层Attention输入hidden，不依赖当前Attention输出；`Attention/o_proj→Predictor`是当前fixed执行顺序，不是评分算法的数据依赖。当前评分`s_t`到`D(t+128)`的关系来自算法；当前融合Mature同时读旧环槽、产生DROP并写入新评分，因此`Predictor(t)→Mature(t)`也是现有融合实现的输入耦合，不能只挪调用而忽视环槽/hidden/DROP所有权。

本次成熟决定`D_t`由下一步`U(t+1)`消费；它不直接作为本步FFN的数据输入，但在fixed同stream中先执行，Host也先完成post再推进后续模型。768个请求内存在下一消费者的点，Mature完成至下一同层后端Graph启动API的间隔最小64.818ms、中位65.897ms；最后三次post没有下一消费者，不补造。该结果只证明这些Trace选点的成熟工作已经提前完成，**不是65ms空闲资源、可任意延期的slack或消费者GPU stall测量**。

因此前端有两种不同作用：提供算法必需的未来选择结果；在当前实现中增加GPU活动及Host提交/状态交接关系。19.169ms的设备活动、与其他活动的执行顺序、暴露在普通关键路径上的延迟，是三个不同结果。不能由“评分分支理论独立”推出“移到辅助stream一定有收益”。

### 17.7 条件收益边界、普通O与研究判断

| 情景 | 活动量/ms | 相对Full完整Decode Kernel活动 | 能否作为普通wall收益上限 |
| --- | ---: | ---: | --- |
| 本次三层Attention活动差 | 9.754 | 0.1713% | 不能；描述性Trace差 |
| 假设三层Main/Combine全部消除 | 25.732 | 0.4519% | 不能；仅可消除活动量上限 |
| 假设36层都具有三层加权37.905%的活动降低率 | 120.144 | 2.1101% | 不能；纯情景，未计新增前端，未验证全层质量/实现 |

禁止将这些比例代入Amdahl公式制造普通wall上限。Trace本身对原O的扰动为Full2.277倍、Sparse1.829倍，且快慢顺序反转。普通O必须独立看：[ordinary_cohorts.csv](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/offline_model_20261208/ordinary_cohorts.csv)保留r2、r19、r21、r22各自样本和合同，不合并、不以Trace活动回填O。r19仍是六block普通配对依据：fixed/辅助Graph相对Full请求分别多197.216/165.149ms，所有Sparse 0/6组请求回本；r21只有每路2次O，r22有组间方向反转及前后O波动，不能用它们验证0.1713%的普通收益或关闭关键路径归因。

**Verified：** 三层局部Attention活动降低，且它们的结果进入真实36层模型依赖；这项节省只覆盖本工作负载很小的全模型Kernel活动。当前fixed Trace中前端确实串入执行链，但在下一消费者之前很早完成。后继提交存在已观测间隔，完整普通请求尚无稳定净收益。

**Inference：** 当前4K/257步、仅三层接管配置的收益预算很小，是局部优化难以产生可见模型增益的重要背景；仅增加并行机会不足以保证收益。后续研究应先决定该覆盖范围/工作负载是否适合验证目标效应，以及需要怎样的因果对照，再决定是否改机制。

**Unknown：** 普通O中Attention的真实边际收益及可信wall上限，Host间隔的可消除部分，Predictor/Mature的关键路径暴露比例，真实资源竞争、HBM/L2和能耗，长输入/输出与全层Sparse的质量及系统表现。现有原件不缺失；缺的是这些原采集未记录或无法低扰动外推的字段。若要继续，只应另行讨论能隔离三层Attention变化的普通O对照，以及少量完成/提交边界是否能低扰动观察；本轮没有实现或启动补测。

### 17.8 制品、复核与本轮修改范围

| 制品 | 内容 |
| --- | --- |
| `attention_36_layers.csv/json`、`full/sparse_layer_distribution.csv` | Prefill/Decode分离的36层分布、样本数、均值、中位数与分位数；仅三层提供Sparse接管对照 |
| `full/sparse_layer_calls.csv`、`selected_call_comparison.csv` | 两路各9,288个层调用，合同形状/逻辑长度、未知Sparse可见长度和同序号描述性对照 |
| `selected_layer_ledger.csv`、`full/sparse_activity_composition.csv` | 三层Main/Combine、供给/更新、Predictor/Mature及全模型互斥活动账本 |
| `full/sparse_gpu_nodes.csv.gz`、`*_api_nodes.csv.gz`、`*_observed_edges.csv.gz`、`*_semantic_edges.csv.gz` | 可追溯原始event index的节点、提交/顺序及源码语义边；完整Host/GPU关键路径仍未知 |
| `full/sparse_handoffs.csv`、`*_representative_endpoints.json`及四张PNG | 实际后继提交边界、三层代表性部分DAG和整体活动图 |
| `summary.json`、`conditional_scenarios.csv`、`ordinary_cohorts.csv`、`evidence_boundaries.json` | 收益规模、条件情景、分轮O对照及缺失字段/边界 |
| `validation.json`、`full/sparse_extraction.json` | 覆盖、关联、时钟、排除预热、数值复算与DAG核验 |

**已执行的CPU复核：** 两原件完整解析到EOF；各阶段Kernel累计与原分析器独立结果一致；全部逐层调用、QKV三投影、771次Replay及被排除的预热数量符合源码；提交API开始不晚于对应GPU开始；来源明确的依赖边时间顺序一致，并通过严格前进时间排序证明导出图无环。无环只证明该部分图自洽，不证明所有真实依赖已捕获。图像已查看，CSV/JSON与报告数值相互核对。

离线脚本首次汇总将`token_ids`的`[batch,tokens]`误按一维读取，汇总阶段退出；已修正为显式batch=1及257-token检查，原日志/退出码保留。两份原始提取不受影响，复用已通过提取重新完成汇总与复核；这是本地分析脚本问题，不是新的模型失败或原Trace损坏。

本轮新增的仅为实验内离线分析脚本和派生制品，并更新本报告、总览及README；生产代码、环境、原始结果及冻结门槛不变。没有git提交/push或Drive写入。

## 18. Attention局部节省能否推进后继模型：提交关系与端点离线审查（2026-12-08）

### 18.1 范围与证据合同

把问题A（Attention→o_proj提交）和问题B（三层节省向后传递）合并为同一个问题：**局部Attention更早完成，是否会使后继模型更早执行，直至改变完整Decode完成时间？** 本轮仍只审查原r2完整Full/fixed Trace和冻结源码，未启动新的模型、GPU、性能或Profile实验，未实现优化候选。r2的fixed为原同stream路径，不把结果直接套到后来的MLP Graph或辅助stream候选。

复用§17的GPU/API关联与时钟结果，再完整流式读取两份原件中的CPU算子，专门保留每个接管层`cudaGraphLaunch`返回至o_proj启动API之间的活动；每路771个窗口。入口为[review_model_successors.py](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/review_model_successors.py)，派生结果独立保存在[offline_successors_20261208](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/offline_successors_20261208/)，未覆盖§17结果。可复跑命令如下，输出目录必须不存在：

```bash
python3 -B analysis/experiments/co_design_kvzap_request_trace_node01_20261201_r2/review_model_successors.py --output /tmp/kvzap_successors_new
```

Full/Sparse是两个受扰动的独立请求，自由生成轨迹不同。跨路径比较只能对齐相同layer/call的**相对时间偏移**；没有共同GPU时钟原点，也没有“只改变该Attention、其余相同”的干预。以下所有端点差均为描述性观察，不叫因果传递量。§17的72.7/89.7µs仍是Trace中位间隔，不是普通O已确认的可消除延迟。

### 18.2 A：源码没有要求CPU等Attention完成才能提交o_proj

已对照r2的`code.tar.gz`与当前源码。以下7个方法的AST相同：`_FixedProducerConsumer.execute_fixed`，`Qwen3ProducerAdapter.backend_attention/forward`，`RequestTrace.begin/end/_module_hooks`，`FixedSingleKVzapFrontend.forward_hook`；具体旧/新行号在`source_and_endpoint_review.json`。

当前热路径是：

1. [execute_fixed](../../kvpress/research/sparse_kv_live.py#L154)提交后端Graph；更新Host的token/call/phase计数，返回持有的`graph_output`。Graph包含供给、KV更新、Attention Main/Combine。
2. 经pair服务包装返回到[backend_attention](../../kvpress/research/sparse_kv_producer.py#L920)，检查输出对象、shape/dtype/device、phase及owner，保存借用引用，作transpose。
3. [adapter.forward](../../kvpress/research/sparse_kv_producer.py#L944)作reshape/contiguous，确认当前输出存在，然后调用`m.o_proj(output)`。bench的`validate=False`，数值oracle、`torch.equal`及finite检查不在这个热路径中。
4. Trace的o_proj pre-hook先建立记录范围；Linear内部再作视图/转置/矩阵乘法分派，最终提交投影Kernel。

**Verified（源码合同）：** Python顺序要求先走完前面的Host调用，再走到o_proj；它不要求前面的GPU Kernel已结束。`graph_output`地址在Graph构建后已存在，shape和视图也不需要把结果读回CPU。当前稳态Replay不再逐步调用FlashAttention Python/C++前端；FlashAttention调用已在首次准备/捕获阶段形成Graph节点。首次构建的同步仍完整计入U1，不能拿它解释之后每步的间隔。

官方[PyTorch 2.10 CUDA语义](https://docs.pytorch.org/docs/2.10/notes/cuda.html#asynchronous-execution)说明CUDA操作通常异步排队，同stream执行顺序负责依赖；[2.10的CUDAGraph实现](https://github.com/pytorch/pytorch/blob/v2.10.0/aten/src/ATen/cuda/CUDAGraph.cpp#L184-L208)在当前stream调用`cudaGraphLaunch`，只有旧于CUDA 11.4的driver分支另有同步。当前cu128路径及实测API均不支持“Replay必须等Attention执行完”的解释。这里是接口允许提前提交，不是保证每次API一定在GPU完成前返回，也不是保证提前提交有净收益。

### 18.3 A：全量Trace把“接口等待”与“Host尚未走到提交”区分开了

**Verified：** Full/Sparse各771次Graph启动API都在对应Attention完成前返回；但o_proj启动API均在Attention完成后才开始。两路每个窗口只捕获到一次`cudaDriverGetVersion`；没有捕获到`Synchronize`、Event Wait、Memcpy、Malloc或Free API。CPU算子只有transpose/as_strided/reshape/view、Linear/t/matmul/mm；没有捕获到输出clone/copy活动。这与返回同一Graph结果视图、随后同stream投影的源码吻合。

从Graph启动API返回至o_proj启动API，按Host端点切成不重叠区间，均值如下，单位µs：

| 端点区间 | Full | Sparse | 可以说明什么 |
| --- | ---: | ---: | --- |
| Graph API返回→Graph记录范围结束 | 15.524 | 13.172 | Replay尾部、driver版本查询及记录范围收尾 |
| Graph范围结束→后端step范围结束 | 13.179 | 13.616 | Host状态更新、包装及记录器收尾所在区间 |
| step结束→o_proj记录范围开始 | 53.737 | 57.106 | pair/adapter返回、元数据检查、视图与模块pre-hook所在区间 |
| o_proj记录范围开始→aten::linear开始 | 9.873 | 9.879 | 记录器/Hook返回至Linear入口 |
| aten::linear开始→启动API开始 | 32.378 | 32.275 | PyTorch/库分派准备所在区间 |
| 总计 | **124.691** | **126.047** | 每个样本的区间和均已核对 |

这些是边界之间的经过时间，**不是各函数独占CPU工作，也不是普通O可删除费用**。总区间与Attention执行有部分重叠，所以不能再把它加到Attention Kernel时间或72.7/89.7µs上。CPU算子区间去重后的覆盖中位数约36.6/36.4µs，其余未落在CPU算子范围中的中位数约82.4/85.7µs；后者仍混有Python、Hook、Profiler、库/系统调度等，不能全部标成Python执行或空等。

**Inference：** 在这份Trace里，短Attention已经执行完，Host仍在后继提交路径上。它解释了为何缩短Attention并不自动让o_proj同比提前；没有发现需要解除的显式GPU→CPU同步屏障。具体哪段普通Host路径值得缩短及其收益仍Unknown。

### 18.4 B：逐层跟踪实际开始/完成端点

两路各771行`*_successor_endpoints.csv`保留原始事件关联，以及Attention、o_proj、残差/norm、FFN、层输出、下一消费者、LM head、当前call最后GPU活动、Host模型返回的起止时间。所有“前驱完成≤后继实际执行开始”的检查通过。**L35之后是final norm和LM head，没有同一步的Layer 36；下一token的Layer 0另列，未冒充相邻层。** final norm按源码顺序及8个算子Kernel归属识别，没有声称捕获了Tensor地址。

下表以每路每call自己的Attention Main开始为零，对相同call计算`Sparse偏移−Full偏移`，然后取257个差的中位数；单位µs。负数仅表示该相对偏移更短，正数表示更长，**不是跨请求共享时钟下的提前/延后，更不是因果效应**。

| 层 | Attention结束 | o_proj开始 | FFN开始 | 下一消费者开始 | 同一步LM head结束 |
| --- | ---: | ---: | ---: | ---: | ---: |
| L0 | −14.048 | +3.552 | +335.618 | +340.450（L1） | +956.314 |
| L17 | −6.977 | +2.879 | +347.043 | +347.938（L18） | +665.489 |
| L35 | −16.703 | +2.465 | +342.467 | +346.818（final norm） | +346.788 |

这里Attention用的是实际Main首开始到Combine末完成的跨度，包含两Kernel之间间隔，故不等于§17的Kernel活动累计。完整CSV还包含o_proj、FFN、下一消费者的结束端点，以及以层首GPU活动、Host模型调用开始为锚的另外两组对齐，避免只选择一个有利原点。

**Verified（描述性）：** 三层Attention跨度都更短，但o_proj的相对开始没有显示相同幅度的缩短；相对FFN开始的偏移反而更大。Sparse的o_proj→FFN之间确实执行了fixed Predictor/Mature、Host检查和发布，另有残差/norm。约335—347µs的偏移差混合了这些活动、提交和观测扰动，不能称作Predictor/Mature纯成本，不能证明将它们并行就能回收该数值。

![U129实际后继端点范围](../experiments/co_design_kvzap_request_trace_node01_20261201_r2/offline_successors_20261208/successor_ranges_U129.png)

图中横条是实际首尾端点范围而非Kernel活动累计；每条路径独立以其Attention开始对齐，只展示U129代表调用，结论统计仍使用全部257次。

### 18.5 FFN之后不是同一种提交现象；模型返回也不是GPU完成

从FFN最后Kernel结束到下一消费者首Kernel开始，中位数为：

| 层／下一消费者 | Full | Sparse | 下一消费者启动API开始早于本层最后残差完成的次数（Full / Sparse） |
| --- | ---: | ---: | ---: |
| L0→L1 input norm | 6.784µs | 10.496µs | 223/257 / 192/257 |
| L17→L18 input norm | 6.881µs | 7.488µs | 217/257 / 222/257 |
| L35→final norm | 6.656µs | 6.816µs | 249/257 / 246/257 |

这段还包含必需的层末残差，不能全部叫等待。表中统计的是API**开始**，不是API返回或内部enqueue时刻；此前“多数后继已提前提交”的表述过强。§19进一步区分API开始/返回：部分调用确有API返回早于前驱完成的证据，证明Python模型能够提前提交有数据依赖的后继计算，但不能将原表所有调用称作提交已完成。Attention边界的“晚提交”不能推广到所有模型边界。当前同stream Trace未提供这里存在跨stream资源竞争的证据；未恢复完整地址依赖、资源计数器，竞争归因仍Unknown。

两路全部257次Host模型调用返回都早于该call最后捕获GPU活动（本轮为LM head）完成。因此不能用Python `model(...)`返回时刻当作单步GPU完成，更不能把这些Host跨度与GPU跨度相加。完整Decode采用原阶段末Event同步后的wall time。

还需要解释为何这份Trace的Sparse完整Decode反而更短：

| 观测范围 | Full | Sparse | 解释边界 |
| --- | ---: | ---: | --- |
| U1的Host模型调用跨度 | 3852.950ms | 2201.942ms | 含首次Graph准备等；不是Attention服务时间 |
| U2—U257的Host模型调用跨度之和 | 16911.563ms | 17205.720ms | Sparse多约294.157ms；仍是Trace，不是普通O |
| 全部Decode阶段wall，含U1及末端同步 | 20770.595ms | 19413.988ms | Sparse少约1356.606ms，不能归因于三层Attention |

首次调用的Host跨度差约1651.008ms在算术上主导了两份Trace的整体方向；没有证明这1651ms均是Graph成本，也没有证明Sparse机制导致它下降。U1没有从正式计费中删除，单列只是解释为何“Trace总时间更短”与局部后继偏移更长可以同时出现。对应普通O的完整Decode仍为Full8911.597ms、Sparse10093.453ms，且是不同于后续常驻配对的r2冷进程合同，不混入r19/r22均值。

### 18.6 可改变什么：只列机制假设，不实现候选

**Proposed，接口上可行但收益未验证：** 可以让CPU在Attention仍执行时，将读取其结果的o_proj排到同一个owner stream。设备执行仍必须遵守Attention写完→o_proj读取；提前的是提交，不是让o_proj抢读未完成结果。当前context持续持有Graph输出，模型也持续持有o_proj权重；代码支持请求内地址稳定的组织方式，但Trace没有逐调用指针证据，扩展Graph仍需显式确认权重和输出地址合同，详见§19。

值得讨论的具体执行关系是**后端Graph的提交与o_proj提交之间的Host路径**：能否准备固定输出视图、缩短返回/分派路径，或者把o_proj放进同一个Graph，使依赖在设备端保留而减少中间Host提交边界。必须保留状态/owner校验的语义、o_proj数值合同、原成熟及post边界；不能仅删除检查来制造收益。扩展Graph还必须重新核对首次捕获造成的KV状态变更、恢复、输出所有权和Setup计费，两路Full/Sparse均应用适用的通用改动。

缓冲区安全要求是：Attention写`graph_output`完成后o_proj才能读；下一次Replay覆盖该输出前，上一o_proj必须读完。同stream顺序加持有引用可以满足当前单请求路径。若换stream，则必须同时建立产出就绪和复用安全两条依赖，并保留缓冲区生命周期；仅记录allocator生命周期或只等待“输出就绪”都不足以防止下一次覆盖。扩展到后继FFN时，还需保留残差输入和当前评分hidden的所有权，不能把现有W128未来消费合同误移到本步Attention之前。

这些只是源码支持的组织可能性，不是本轮性能结论，也不自动授权实现或实验。需要普通O因果对照才能回答“是否推动完成”；现有受扰动Trace只能帮助选择要隔离的执行关系。

### 18.7 本轮问题表与未闭合项

| 研究问题 | 本轮回答 | 证据状态 |
| --- | --- | --- |
| Attention→o_proj是否存在可改变的Host提交延迟？ | 接口允许提前排队；源码和Trace都未发现此处必须等待Attention的CPU同步。当前Host返回/分派路径存在可讨论的组织空间；普通O可消除多少未知。 | 合同/活动Verified；收益Unknown |
| o_proj→FFN是否传递局部提前？ | 相对Attention开始对齐，三层o_proj没有同比提前，FFN开始偏移更长；fixed前端位于中间。无法把差额全归给前端或观测器。 | Trace端点Verified；因果归因Unknown |
| FFN→下一层是否有新等待/竞争？ | 多数后继启动API在前驱残差完成前开始，其中提前返回的子集详见§19；局部GPU间隔较短，且含必要残差。无资源计数器，不能宣称无竞争或给等待分配成本。 | API/端点Verified；竞争Unknown |
| 三层哪些节省进入关键路径？ | 它们位于真实模型数据依赖链，但没有证据量化普通完成关键路径上的边际贡献。 | 数据依赖Verified；贡献Unknown |
| 完整Decode是否真正受益？ | r2 Trace整体方向受U1差异主导，普通O方向相反。现有结果不能给出三层Attention导致的完成时间变化。 | 各自总时间Verified；局部因果收益Unknown |

离线脚本完成两原件EOF复读，771窗口/Linear入口匹配、所有后继执行顺序、Host互斥分段求和与CPU算子区间去重检查通过；源代码7处方法AST对照一致。输出保留逐call端点、CPU/API原event index、相对偏移表、代表图及`validation.json`，没有把PASS当作模型数值验证。本轮仅新增离线研究制品和更新本地记录，未改生产代码、环境、验证门槛，未提交/push或写Drive。

## 19. Attention至o_proj的源码审查：Host路径与Graph边界分开判断（2026-12-08）

### 19.1 范围、版本与结论

按用户要求先审查七项源码问题，不实现候选A（缩短Host路径）或B（扩展Graph），不修改Python Hook。本轮复用§17—18的原始Trace关联和逐调用CSV，只进行源码阅读、现成CPU数据复算与文档修订；未运行模型、GPU、Profile或测试，未访问远程资源。

当前分支`research/kvzap-latest`、HEAD `bf9ab06`；进入本轮时README、总览和本报告已有未提交内容，均保留。项目热路径采用§18已与r2存档AST核对一致的方法。第三方源码按实验冻结的Transformers **5.0.0**、Torch **2.10.0**官方标签核对；本地`.venv`为Transformers5.2.0、Torch2.11.0+cu130，不能代替远程版本的事实。FlashAttention上游v2.8.3接口仅作辅助阅读，不声称与远程2.8.3.post1二进制逐字相同。

**Verified：** 现有源码没有要求稳态CPU等Attention设备完成后才调用o_proj；原Trace也未捕获这个窗口的同步或输出复制。普通O没有Trace添加的o_proj观察Hook。context持有Graph结果，同owner stream负责读完后再覆盖。未在本次审查范围找到确定的KV/输出覆盖错误。

**Unknown：** 这不是证明所有实现无bug，也没有确定普通O中可消除的Host费用。72.7/89.7µs仍只是受扰动Trace的间隔。A、B均未实现或验证收益。此外发现一个Setup静态计数字段把捕获调用计入执行次数，见§19.7；不能将它解释成实测GPU工作量。

### 19.2 完整调用链与评分所在位置

官方[Qwen3 v5.0.0](https://github.com/huggingface/transformers/blob/v5.0.0/src/transformers/models/qwen3/modeling_qwen3.py)的Decoder顺序为input norm→self_attn→残差→post-attention norm→MLP→残差。原Attention执行QKV、Q/K norm、RoPE、Cache.update、attention interface，再reshape/contiguous和o_proj。

项目在[adapter初始化](../../kvpress/research/sparse_kv_producer.py#L847)替换选中模块的实例forward。因此接管Decode执行以下路径，**不是先执行完整原forward，再运行adapter**；Prefill才调用保存的`self.original`：

```text
Decoder input norm
  → self_attn Module调用／实例wrapped forward
  → Qwen3ProducerAdapter.forward
      → begin_current、project_fixed(QKV/Norm/RoPE)、publish_current
      → Cache.update及attention registry observer
      → pair.before_attention／后端service
      → execute_fixed: ready → [仅U1 build] → graph.replay
          → Host token/call/phase更新 → 返回context.graph_output
      → backend_attention: 身份/元数据/owner检查、借用、transpose
      → reshape、contiguous、确认当前借用输出
      → m.o_proj(output)
      → 清借用标志、finally恢复cache.update、返回
  → self_attn功能post hook
      → fixed Sparse: 检查 → Predictor → Mature → post发布
      → Full: 对应post/commit
  → Decoder残差 → norm → FFN → 残差 → 后继层
```

关键实现为[execute_fixed](../../kvpress/research/sparse_kv_live.py#L154)、[backend_attention与forward](../../kvpress/research/sparse_kv_producer.py#L920)、[registry observer](../../tools/run_kvzap_single_path.py#L885)与[fixed frontend post hook](../../kvpress/research/sparse_kv_producer.py#L231)。Predictor读取Attention的输入hidden；功能post hook在o_proj之后才运行，**不能用Predictor/Mature解释前面的Graph返回→o_proj提交间隔**。它们仍可能影响随后残差、norm和FFN的提交。

临时`cache.update`包装在Graph之前建立，finally恢复在o_proj之后；不能把这两项完整成本都放进候选A所针对的窗口。后端更新Host计数不是设备完成确认；`publish_current`源码也明确只表示写入已经排队。

### 19.3 输出Tensor、视图和o_proj分派

| 对象／操作 | 当前合同与观察 | 安全或证据边界 |
| --- | --- | --- |
| 固定生产者Q/K/V、DROP | slots与context共同持有；绑定检查owner、shape/dtype/device及与可写状态不别名；Graph捕获固定输入地址 | U(t)只读取当前QKV与上一post，下一次覆盖仍须排在当前读者之后 |
| Attention输出 | 后端结果reshape为`[1,32,1,128]`，context强引用为`graph_output`；`backend_attention`要求对象身份相同 | 不是每步新借一个不受控结果；未捕获每次stride/data_ptr，地址稳定来自代码合同 |
| adapter输出视图 | transpose至`[1,1,32,128]`，reshape为`[1,1,4096]`后contiguous | 当前Q=1，Trace中reshape对应view、没有clone/copy；不能推广到任意形状/布局 |
| o_proj输入与输出 | Linear读上述视图，生成投影输出供残差使用 | 当前投影输出不是原Graph结果；无cudaMalloc API不等于没有缓存分配器分配 |
| `takeover_output=None` | o_proj的Host调用返回后清借用标志，context仍持有底层Tensor | 不是GPU读完或可以跨stream覆盖的证明；同owner stream顺序保证本次读在下次Replay写之前 |

[PyTorch 2.10 transpose/reshape源码](https://github.com/pytorch/pytorch/blob/v2.10.0/aten/src/ATen/native/TensorShape.cpp)中，普通dense transpose调整元数据；reshape在stride可兼容时生成view，否则可能复制。[contiguous实现](https://github.com/pytorch/pytorch/blob/v2.10.0/aten/src/ATen/native/TensorProperties.cpp)在已经连续时直接返回，否则clone。因此这里的“没有额外设备复制”由**当前形状、实现与Trace共同支持**，并非根据函数名推断。Python视图对象和算子分派仍有Host开销。

[Module调用实现](https://github.com/pytorch/pytorch/blob/v2.10.0/torch/nn/modules/module.py)有无Hook时路径不同。普通O未安装o_proj功能Hook；Trace则由[RequestTrace.install_model](../../kvpress/research/sparse_kv_timeline.py#L195)给decoder/self_attn/o_proj/MLP安装pre/post观察Hook，包含state字典、计时与record_function。它们不直接安装在norm上。不能把删除Trace观察Hook称为普通O优化。

当前无bias的[o_proj Linear分派](https://github.com/pytorch/pytorch/blob/v2.10.0/aten/src/ATen/native/Linear.cpp)进入matmul(input, weight.t())；[matmul实现](https://github.com/pytorch/pytorch/blob/v2.10.0/aten/src/ATen/native/LinearAlgebra.cpp)在此形状把输入展为二维执行mm。每个Trace窗口的两次transpose分别包括adapter输出与权重转置，两次reshape包括输出变形和matmul展平；不能把它们全部算作KV搬运或Attention输出复制。

### 19.4 哪些检查或同步需要保留

| 位置 | 审查结果 |
| --- | --- |
| ready／owner／call／phase／post／借用状态 | 保证当前输入、成熟代次、禁止重入和复用顺序；主要读取Host元数据，不读取GPU数值。动态语义必须保留 |
| shape/dtype/device及对象身份 | 当前每步检查；若讨论绑定阶段核验，先证明请求内不变，不能仅删检查制造“收益” |
| `torch.equal`与finite转bool、位置/oracle检查 | 可能读回或同步，但在validate路径；普通bench的`validate=False`，不是其稳态间隔来源 |
| Graph构建、phase末Event.synchronize、finish/close reader drain | 存在实际同步，分别在首次准备、阶段完成与收尾；全部保留完整计费，不搬到计时外 |
| Graph返回→o_proj启动API | 原Trace各771个窗口只有cudaDriverGetVersion，无捕获到sync/wait/memcpy/malloc/free；未找到此处必须等待设备结果的实现 |

没有捕获到同步API不等于完整排除运行时调度或驱动开销；Host范围未覆盖部分也不能直接标成纯Python成本。A需要针对普通路径的实际工作，B需要针对设备依赖和缓冲区合同，二者不能由这段Trace间隔直接获得收益预算。

### 19.5 为什么后继norm较常能提前提交

复用`offline_model_20261208/*_gpu_nodes.csv.gz`与`offline_successors_20261208/*_successor_endpoints.csv`，逐调用关联最后FFN GEMM的启动API。三层每路257次，最后GEMM按源码对应down_proj。下表均为中位数，单位µs：

| 路径／层 | down_proj设备执行 | 其API返回→FFN设备完成 | 同一API返回→后继norm API开始 | 层末残差完成→norm设备开始 |
| --- | ---: | ---: | ---: | ---: |
| Full L0 | 83.328 | 135.238 | 127.910 | 1.696 |
| Full L17 | 83.649 | 135.011 | 128.851 | 1.761 |
| Full L35 | 83.265 | 134.330 | 105.648 | 1.664 |
| Sparse L0 | 83.937 | 134.802 | 133.181 | 5.504 |
| Sparse L17 | 83.969 | 135.319 | 130.101 | 2.176 |
| Sparse L35 | 83.457 | 135.427 | 106.210 | 1.728 |

down_proj启动API返回至实际Kernel开始约51µs，随后执行约83—84µs的GEMM；返回至设备完成的剩余跨度约134—135µs。前面的51µs不能全部归为已确认GPU活动，仍可能包含排队、调度与空隙。Host经过后继路径，约106—133µs后开始norm API，因此经常赶得上。Attention Graph API返回至Attention完成的剩余跨度仅Full约45.8—46.2µs、Sparse约29.7—39.6µs，而走到o_proj API约119—123µs。**区别是Host与GPU推进的相对进度；并非norm具有越过依赖的特殊接口，也不是其Host路径必然短于o_proj。**

Trace的Hook位置也不同：o_proj有自身pre-hook；下一层input norm没有自身Hook，但须经过下一decoder pre-hook。L35后是final norm，没有下一decoder Hook。约106µs与128—133µs的差异与此结构一致，不能把整段差额都归给Hook。

同时修正§18的措辞：原表用的是**启动API开始**，不能等同于提交已经完成。补充API返回统计如下，所有分母均为257：

| 路径／层 | norm API开始早于FFN完成 | norm API返回早于FFN完成 | norm API开始早于层末残差完成 | norm API返回早于层末残差完成 |
| --- | ---: | ---: | ---: | ---: |
| Full L0 | 210 | 63 | 223 | 183 |
| Full L17 | 194 | 45 | 217 | 157 |
| Full L35 | 247 | 243 | 249 | 246 |
| Sparse L0 | 152 | 20 | 192 | 86 |
| Sparse L17 | 195 | 29 | 222 | 129 |
| Sparse L35 | 243 | 233 | 246 | 241 |

API返回早于前驱完成是更强的提前提交证据；Sparse L0只有86/257次在最后残差完成前返回，不能叫“多数已完成提交”。实际enqueue发生在API内部，当前未记录，因此返回较晚也不证明enqueue一定晚。所有norm实际设备开始均晚于残差完成，设备数据依赖没有被越过。上述统计只解释原Trace，普通O是否有同样队列关系仍Unknown。

### 19.6 候选A与B：不同的改动及成立条件

| 项目 | A：缩短Graph返回到o_proj提交的Host路径 | B：Attention与o_proj放入同一Graph |
| --- | --- | --- |
| 改变什么 | 返回、单路径路由、视图准备、模块调用前的Host组织 | 捕获范围、Graph输出、后继消费方式及观测边界 |
| 设备依赖 | 仍是Graph写输出→同stream Linear读输出 | Attention节点→投影节点由Graph内部顺序表达；并不是融合成一个Kernel |
| 可讨论位置 | 固定路径dict/service包装、预绑定模块/输出视图、已证明不变的检查 | 把投影设备计算纳入捕获，adapter返回已投影结果，避免再做一次o_proj |
| 必须保留 | 动态owner/call/phase/post/borrow语义、模块调用合同、成熟边界 | 原始Attention输出验证、投影与完整模型验证、逐步Host状态更新及post边界 |
| 输出复用 | 保持context引用，同stream排在投影读完后再Replay | 原始Attention输出和投影输出分开持有；投影输出必须等残差读完才能被下一次Replay覆盖 |
| Setup | 若预构造视图/绑定或检查，仍计入请求 | 新的投影预热、capture/instantiate、库工作区、Graph pool及恢复费用全部计入请求 |
| 可能的限制 | 普通O可缩短多少尚未测得，未必能赶上短Attention | 可能把Host晚提交转移到“投影输出→残差”；不自动消除post hook及后续Host路径 |

**A，Proposed：** 当前同owner stream已能保证设备依赖，不需要让CPU等待输出数值；可研究Host路径是否有冗余。但直接将`m.o_proj`换成F.linear会绕过Module Hook/调用约定，不能未经确认称为等价修改。仅移除普通O本来没有的Trace Hook也不能证明优化。

**B，Proposed：** 当前adapter主要核验QKV合同；新增捕获需要显式确认o_proj权重、输入/输出的地址、形状、dtype/device、别名和请求内不变性。context必须继续保留原Attention输出供已有验证及终态制品使用；新增BF16 `[1,1,4096]`投影输出每层逻辑8KiB，实际Graph pool/工作区增长Unknown。现有`final_tensors`的`attention`含义不能悄悄变成投影结果。

不能直接把整个adapter、`execute_fixed`或post hook放进Graph：Python状态与Hook只在warmup/capture调用时执行，Replay不重放Python，call/phase和W128成熟发布仍须每步运行。若捕获`m.o_proj`，原观察Hook也只随Python调用运行，现有“一次Replay对应一次Host o_proj范围”的分析合同将失效，需要重新设计映射。跨stream还须同时保证产出就绪、读者完成和覆盖安全；当前同stream引用关系不能直接外推。

两种候选若以后实施，Full与Sparse必须使用相同适用的通用改动；普通O、原验证门槛和完整计费保持。当前证据没有授权或支持直接选B，也没有证明A一定足以取得净收益。

### 19.7 首次Graph完整费用与发现的计数问题

当前首次Graph在真实Decode U1中建立，不是已经移出请求的预热。Full的[_build_graph](../../kvpress/research/sparse_kv_streaming.py#L95)与Sparse的[_build_graph](../../kvpress/research/sparse_kv_slot_reuse.py#L161)均依次执行：

1. 快照全部可变KV/计数状态，owner同步，准备capture stream依赖。
2. **3次实际设备warmup**，每次后提交restore。
3. **1次Python `_device_step()`捕获调用**，记录Graph节点；不能计作第4次设备warmup执行。
4. capture结束后再做一次restore，合计4次实际restore；完成同步并释放快照。
5. 随后首次正式Replay执行U1，不混入warmup次数。

[PyTorch 2.10 graph上下文](https://github.com/pytorch/pytorch/blob/v2.10.0/torch/cuda/graphs.py)在进入捕获时还会同步、按配置执行GC并调用empty_cache。这是首次准备的一部分，不能解释每步稳态间隔。B若按现有结构扩展，会增加3次实际投影预热与投影节点捕获/实例化、工作区等费用；不能把1次Python捕获再算成1次真实投影执行。

**Verified（账本问题，未修代码）：** [sparse_kv_live.py的固定计费字段](../../kvpress/research/sparse_kv_live.py#L178)写死`graph_setup_fill_kernel_count=4`，以及按4次计算的`graph_setup_input_staging_bytes`。前者不能当作实际GPU供给Kernel次数，后者不能当作实测流量；捕获调用与执行混计。`graph_setup_keep_copy_bytes=32`也属于静态报告字段，不能据此宣称发生相应实测复制。实际活动以原Trace的3次warmup及后续正式Replay为准。这不改变wall/event计时，也不是模型数值失败证据；原始制品保留，当前仅标明解释问题，未改生产实现或历史输出。

本轮修订已有报告、总览与README，并纠正“API已开始”被写成“提交已完成”的过强措辞；未新增研究附件或生产代码。源码审查与现有CPU制品复算不能替代新的模型验证。下一步先由用户选择研究方向，A/B均保持Proposed，普通O可回收延迟和完整Decode收益保持Unknown。

## 20. 候选A逐项审查：哪些Host操作能够移出Graph返回至o_proj提交区间（2026-12-08）

### 20.1 判定范围与方法

本轮只审查候选A，不实现优化、不改Hook、不修§19计数字段，也不启动模型、测试、GPU或性能实验。保持`research/kvzap-latest / bf9ab06`及进入本轮已有文档修改。审查对象为当前单请求、单路径、BF16/Q=1、Full或fixed post的普通O与对应Trace；不把结论推广到原生Attention、多路径比较、并发请求、其他评分模式或任意第三方Hook。

沿[execute_fixed](../../kvpress/research/sparse_kv_live.py#L154)→[SingleFull/SingleSparse与LivePair](../../tools/run_kvzap_single_path.py#L321)→registry→[backend_attention/forward](../../kvpress/research/sparse_kv_producer.py#L920)逐项检查：值由谁建立和修改、何时可知、之后谁读取、异常与收尾如何处理。除文本检索外，以Python标准库AST枚举相关文件的属性赋值位置；这是源码定位，不是运行时不可变性证明，也不覆盖任意外部动态修改。第三方沿用并复读官方Torch2.10.0源码，没有导入本地不同版本的Torch执行验证。

**审查结论：** 可建立移位安全条件的主要是固定引用/分支准备、绑定期元数据核验和固定输出视图。当前call/phase、owner、借用与复用协议不属于可删除工作。把一个检查在另一处检查过，或把它的耗时测出来，都不足以证明冗余。**地址相同也不能证明本步Replay已提交，或输出属于当前call。**

### 20.2 不变性必须限定到实际生命周期

| 状态 | 写入与变化证据 | 能支持什么，不能支持什么 |
| --- | --- | --- |
| `backend_takeover`、`sparse_takeover`、module/pair/slots引用 | adapter构造时建立；当前入口未在请求中切换 | 路径选择与固定对象引用可请求内绑定；不能据此缓存call、phase或owner检查结果 |
| `pair.contexts[path]` | Full在Prefill post建立；Sparse在LivePair的Prefill post建立；所审查Decode无替换路径 | context引用最早在Prefill结束后绑定；不能在adapter构造时假设它已经存在 |
| `current_only` | Prefill后handoff才设为True | 不是从请求最初就恒定；本轮不改变Cache更新及其当前输入检查 |
| `context.graph_output` | 初始化为None；U1的`_build_graph`捕获时赋值；正常Decode只Replay，不重建 | 原始输出和派生视图最早在U1捕获完成后绑定；请求重建、Graph替换必须使旧绑定失效 |
| QKV槽及输出布局 | slots在构造时建立；Graph写数值；审查路径未发现对这些Tensor作resize_/set_/元数据原地变更 | 在同一Graph/slots生命周期内可建立布局不变量；仅保存对象引用不足以防止外部原地改布局 |
| owner对象、`closed`、当前CUDA stream | owner引用建立后稳定；closed在close时改变；当前stream属于执行上下文，构建阶段也进入过其他stream | “owner对象不变”不能推出“当前执行仍在owner上”；这些动态检查不能绑定成常量 |
| `masked_key_indices` | 当前接管层禁用原生mask；DMS其他路径和诊断源码仍有写入者 | 当前路径没有合法的新增mask操作，但不能当作普遍不可变字段；保留逐call无mask约束 |
| o_proj模块及Hook | 当前入口无Decode中替换o_proj的代码；Trace安装观察Hook，finally移除 | 缓存模块对象仍可使用正常Module调用；缓存forward或直接F.linear则会改变Hook语义 |

来源包括[Prefill context建立](../../tools/run_kvzap_single_path.py#L400)、[Sparse初始化](../../tools/run_kvzap_live_comparison.py#L485)、[handoff](../../kvpress/research/sparse_kv_producer.py#L50)、[Graph建立](../../kvpress/research/sparse_kv_slot_reuse.py#L161)和[mask维护](../../kvpress/presses/dms_press.py#L237)。现有`model_bindings`只检查forward/Hook/mask等身份，不证明权重存储、全部Tensor元数据或全局Hook不可变，不能直接拿它作为绕过Linear调用的充分证据。

### 20.3 七类操作的处理判定

| 用户要求的类别 | 当前具体操作 | 位置与安全判定 | 候选状态 |
| --- | --- | --- | --- |
| 不依赖Attention数值的准备 | 计算takeover/path，取得context、slots、o_proj模块引用 | 可在构造、Prefill绑定或本步Replay前完成；缓存对象，不缓存本步正确性判断 | **有条件可提前** |
| 不依赖Attention数值的状态提交 | `state.tokens/appended/total_tokens += 1`，`c.call=call`，`phase=await_post` | 表示Replay成功提交后的逻辑进度；需保留在Replay成功返回后，不因“不读输出”而提前写入 | **保留提交位置** |
| 请求内稳定的对象/元数据 | 输出shape/dtype/device与固定QKV槽匹配、固定路径合法性 | 分别在对象真正建立后核验；输出还要核验布局/存储别名。逐call仍确认返回对象对应绑定context与输出 | **有条件可绑定** |
| 当前call/phase | `self.call>0`、无未结束借用、ready条件、`phase=await_post`、当前输出存在 | call合法性和无旧借用可研究提前检查；ready在Replay前、await_post在成功Replay后，各自证明不同状态，不能互相替代 | **保留动态检查，位置分开** |
| owner和Reader/Writer | begin_current读者检查、execute owner/代次检查、backend owner_check | 本轮没有证明可以删除或合并；必须覆盖当前stream、closed、当前输入/上一post及后继读完后再覆盖 | **最小候选原样保留** |
| Tensor视图 | backend transpose，adapter reshape/contiguous | U1捕获后可一次建立两级别名视图；只有确认同存储、正确索引映射、连续布局且不复制，才可重复使用 | **最明确的条件性移位对象** |
| Linear分派 | `m.o_proj(output)`→Module→forward→F.linear | 可提前取得模块引用并仍调用Module；直接forward/F.linear绕过Hook，mm/out进一步改变算子或缓冲合同 | **模块引用可提前；直接接口暂不纳入** |
| 输出生命周期 | `takeover_output`检查/赋值/清理，context持有raw输出，finish/close排空 | 借用在接受本步实际输出后建立，投影提交后解除临时标志；context及缓存视图一直存活到读者排空 | **完整保留** |

这里把第一类中的“准备”和“提交”单列，避免把无数值依赖误写成无执行依赖。`execute_fixed`前移token/call/phase会使Replay失败时也显示已经推进；后移到o_proj之后则会破坏现有backend检查、验证与Trace状态观察。两种改法都超出简单Host准备移位，最小候选不做。

### 20.4 每个关键检查应该在哪里，而不是是否耗时

| 检查／维护 | 可讨论的位置 | 必须维持的判据 |
| --- | --- | --- |
| path是否合法、takeover是否启用 | adapter构造时 | 模式不得在请求中切换；Prefill仍走原路径 |
| context/producer是否配对 | Prefill context建立后 | 同一个producer、单路径、owner/capacity一致；不能用旧请求绑定 |
| 输出shape/dtype/device/layout | U1 Graph建立后、首次正式Replay前 | 只核对元数据；输出对象/布局不允许再变；每步仍检查真正返回的是绑定输出 |
| `self.call>0`、`takeover_output is None` | 可研究本步adapter入口或Replay前 | 必须逐call检查；从检查到建立本次借用之间不能有重入或修改该状态的回调；当前接口下先保留原位置也完全成立 |
| ready、上一post、当前QKV代次 | Replay前，保持现状 | 尚未执行本步，不能借未来post；这一条件不证明Replay随后成功 |
| `phase == await_post`及输出身份 | Replay返回后、接受输出时 | 必须确认成功提交的本步状态；仅凭同一个地址不证明本步已执行 |
| owner/closed/读者顺序 | 保留生产者覆盖前、Replay前和交给投影前的现有检查 | context的owner检查与producer的owner/closed检查并非完全同一命题；中间的构建、观测和调用边界不能直接忽略 |
| 无native mask | 当前逐call边界；如移位也只能移到本步Replay前 | 需确认中间无写者；不能仅凭构造时为None永久取消检查 |
| forward中的`expected is not None` | 接收attention返回之后、投影之前 | 确认真正经过本步backend接管；不能因为有缓存视图就绕过失败或错误路由 |

借用标志与call检查有机会前移，但“提前检查”不等于“提前标记已完成”。最早可检查时刻、最后可能写入者和实际消费者之间若有回调，须重新审查。普通O、Trace、验证路径不能靠偷偷取消某一条门槛得到表面一致。

Reader/Writer安全同时依赖逻辑协议与物理顺序：Host的ready/await_post只是提交进度，不是GPU完成证据；设备必须维持`Replay(t)写R → o_proj(t)读R → Replay(t+1)写R`，且同一owner stream上没有绕过该序列的读写者。context对Graph及R的强引用防止释放，finish/close继续同步排空；缓存视图不能替代任一条件，也不能据此删除owner检查。这里没有引入跨stream复用或新的投影输出缓冲区。

### 20.5 固定视图的安全证明与限制

令原始结果为`R[1,32,1,128]`。当前转换应满足`V[0,0,128*h+d] = R[0,h,0,d]`。当D方向stride=1、H方向stride=128，且其余单元素维符合该view布局时，这条映射可以只改变元数据，不读本步数值。官方[Torch2.10 reshape/transpose实现](https://github.com/pytorch/pytorch/blob/v2.10.0/aten/src/ATen/native/TensorShape.cpp)支持此分析；[contiguous](https://github.com/pytorch/pytorch/blob/v2.10.0/aten/src/ATen/native/TensorProperties.cpp)若不连续则会clone，所以不能凭方法名保证别名。

可考虑在**U1 Graph构建完成后、首次正式Replay前**建立并持有`[1,1,32,128]`返回视图与`[1,1,4096]`投影输入视图。条件必须全部满足：

1. 基于本context的真实Graph输出，而不是另分配或复制的结果；检查dtype/device/形状、storage、offset和索引布局。可以用不允许复制的view并核验连续性，不在不兼容时静默复制兜底。
2. Graph、原输出、两个视图在该请求内持续持有且不重建、不改布局；异常、close和下一请求必须失效，不能缓存到常驻模型的跨请求状态中。
3. Replay仍成功提交当前call；输出身份、phase、owner、借用和原有数值检查保留。若registry返回的不是约定视图，应报错，不能直接丢弃实际返回值而盲用缓存。
4. 当前raw输出仅被Graph写、被投影读；下一次Replay仍排在上次投影读取之后。视图在Replay前存在不等于允许提前读取其内容。
5. 首次创建和核验的Host费用仍计入U1完整请求；绑定不得引入GPU数值读回、额外设备副本或同步。

最重要的失败情形是：首次reshape/contiguous产生了一个独立副本，然后复用这个副本；后续Replay只更新原Graph输出，投影将读到旧数据。当前Trace没有copy只提供支持证据，候选在真实对象上的别名核验仍是必要条件。缓存视图只减少外层transpose/reshape/contiguous的重复Host分派，**不消除F.linear内部的权重转置、matmul分派或GEMM**。

### 20.6 Linear、服务包装和计数：不与视图候选混在一起

[PyTorch2.10 Linear.forward](https://github.com/pytorch/pytorch/blob/v2.10.0/torch/nn/modules/linear.py)本来就是调用F.linear；[Module](https://github.com/pytorch/pytorch/blob/v2.10.0/torch/nn/modules/module.py)还处理compiled路径、本地/全局Hook和tracing。由此可以区分：

| 接口 | 能省掉什么 | 尚未证明的条件／代价 |
| --- | --- | --- |
| 预存o_proj模块引用，仍调用模块 | 关键区间的属性查找 | 当前请求无模块替换；保留正常Hook和分派，安全条件最小，但费用很可能有限且未测 |
| 直接调用forward或F.linear | 部分Module调用层 | 必须确认未编译、无需要保留的本地/全局Hook、无forward替换/参数化语义；Trace明确有观察Hook，当前合同不满足通用替换 |
| 改为二维mm、预转置权重或linear.out | 可能改变更多分派/分配 | 需另证数值、库选择和权重别名；out还引入投影输出复用与残差读者合同，不属于单纯提前准备 |

直接F.linear仍进入原[ATen Linear](https://github.com/pytorch/pytorch/blob/v2.10.0/aten/src/ATen/native/Linear.cpp)，不能把§18的整个Linear→启动API区间当作可省费用。故最小候选保持`m.o_proj`正常调用，不把直接接口加入。

Sparse的`arm_order`在单路径时直接返回原paths；outputs字典和execute闭包在Replay前建立，只有结果写入、`.get`、函数返回和`nullcontext.__exit__`等位于返回后的窗口。固定单路径直接返回具有源码上的精简空间，但它属于另一个结构候选，须保留验证、Trace与错误传播；不能将全部路由准备费用都算进当前窗口。Full本来已有更直接的服务路径，比较时要按各自实际工作计算。

`backend_attention_calls/sparse_attention_calls`不参与GPU依赖，但记录的是本步backend输出已被接受。移到Replay前会把失败算成功；移到投影成功之后又改变“backend成功、投影失败”的记录。若要后置，必须保留异常口径；本轮不为几个计数引入新的提交/回滚机制，保持原位置。

### 20.7 是否已有最小候选的依据

**Verified（源码）：** 固定引用和布局有明确的建立点与所审查路径内的写入边界；Graph返回后的多数正确性检查维护动态协议，并非可直接删除。当前准备步骤的一部分原本就在Replay之前，不是A窗口的新收益来源。

**Proposed：** 若下一步决定实现，最小范围可限定为“固定路径/对象引用绑定＋U1后建立两级输出别名视图”，继续保留当前动态检查、状态提交、正常o_proj Module调用、功能/观察Hook和输出借用时序。第一版甚至可以保留逐步shape/dtype/device检查，先单独判断视图重复分派是否有实际影响，再决定是否按本节证明把静态核验移到绑定期。这样无需同时改变检查位置、Linear接口或Graph边界。这里仅说明可评估的最小范围，不代表已经实现或授权执行。

**Unknown：** 普通O中上述操作的独占费用、移到Replay前是否挤占其他提交、增加绑定成本后的完整请求净变化，以及是否足以让o_proj赶在Attention结束前提交。本轮不以Trace的72.7/89.7µs或任何Host跨度给候选分配可回收预算。判断是否值得实验仍需用户决定，不能从“可安全组织”跳到“必有加速”。

本轮只更新本报告和总览。已完成源码赋值/调用链复核、官方版本接口阅读及文档检查；未执行数值、模型或性能验证，未修改生产代码、测试、环境、原始制品、Git提交或Drive。

## 21. 候选A第一版：仅固定引用与输出别名视图（2026-12-09）

按用户收敛范围实现可选`--output-views cached`；默认`original`保留原转换方式，原有未提交文档内容不覆盖。本轮只完成实现、复查和本地CPU验证，未同步远程、启动模型或性能实验。

实现修改三个文件：`sparse_kv_producer.py`中的adapter绑定本请求后端context；`sparse_kv_live.py`仅在首次Graph构建完成后、首次正式Replay前调用视图绑定；`run_kvzap_single_path.py`增加候选开关、匹配合同和原路径参考门槛。Graph捕获节点、成熟发布、KV更新、动态call/phase、owner与Reader/Writer检查保持原逻辑，逐步shape/dtype/device检查没有移走，投影仍直接执行原`m.o_proj(output)`。

候选缓存真实Graph结果的`[1,1,32,128]`及`[1,1,4096]`视图。使用view并核对共享storage、offset及连续性；不支持需要复制的布局，不作clone/contiguous回退。每步确认实际返回对象属于绑定context和Graph输出，forward确认registry返回约定视图后才使用投影视图。仅绑定后端context引用，没有缓存forward函数、绕过Linear或调整功能/观察Hook。

绑定发生在U1，因此`view_binding_host_us`单列为Decode首次准备费用，仍包含在Decode和完整请求wall内，不能再次相加。该字段包含context准备与视图创建；不声称它是相对基线的Setup增量，增量须经配对比较。原Graph准备子区间不包含其后的新视图绑定，分析时必须同时保留该字段及完整U1费用。adapter在读者排空成功后清理缓存引用和绑定回调；排空异常时保留引用。原始context仍持有Attention输出供终态检查。

候选限定Full或fixed post Sparse/backend；不组合其他评分候选。validate/check使用已有`--selection-reference`读取相同路径的original验证，复用生成轨迹及完整终态exact比较。自身proof/JIT必须匹配`output_views=cached_alias_v1`合同；候选proof还要求原路径参考PASS、每层一次实际绑定和有限非负绑定计费。没有放宽已有数值、无oracle或状态重置门槛。

**本地Verified：** 对相关两个测试文件执行`CUDA_VISIBLE_DEVICES='' .venv/bin/python -m pytest tests/test_kvzap_live_comparison.py tests/test_kvzap_single_path.py -q`，最终**98 passed / 42 skipped**。覆盖原路径与缓存路径的真实CPU Linear数值和Hook、别名随存储更新、旧借用/错误phase/mask/owner/错误输出拒绝、非连续副本拒绝、首次绑定在Replay之前且仅一次、绑定失败不提交Replay、投影异常恢复Cache包装、排空异常不释放引用及候选proof门槛。新增proof测试首次因测试样本缺少Full的`frontends=[]`字段失败；补齐测试样本后通过，未修改或放宽对应生产检查。代码复查及`git diff --check`通过。

**Pending：** 42个CUDA相关测试本轮明确禁用，包含新增真实CUDAGraph多次Replay后视图读取最新值的检查。CPU原地更新只能证明别名行为，不能代替真实Replay。远程冻结环境下的GPU检查、Qwen3短/4K数值、无oracle与跨请求回收均未运行。只有这些通过后才进入普通O配对；现有配对驱动尚未增加本候选专用调度，本轮没有性能结果。

后续比较保持Full original/cached与fixed original/cached各自配对，分别报告请求Setup、U1 Graph/绑定准备、完整Decode与完整请求，不把绑定子区间重复计费；监视和异常停止沿用原合同。是否启动及具体调度待后续决定。如果改善很小或普通O没有收益，记录结果并停止扩展本候选，不追加Linear绕行、检查迁移或Graph扩边来延长搜索。

### 21.1 GPU3候选A真实验证启动（2026-12-09）

用户授权检查GPU3并同步启动真实Replay、短/4K验证、无oracle与跨请求重置。两台服务器资源已只读查询，最终使用algorithm_new/node01的物理GPU3，UUID `GPU-6f7880e3-9b75-81cb-3abb-98e950db4989`。紧邻启动再次检查：A100-PCIE-40GB、17MiB已用、40310MiB空闲、0%利用率、无compute PID。没有终止其他任务或改动环境。

北京时间10:28:18在`kvzap:views-validate-1209-r23-gpu3`（`@180/%180`，remain-on-exit）启动。新远端根为`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261209_output_views_node01_r23/`；本地启动记录在`analysis/experiments/co_design_kvzap_output_views_node01_20261209_r23/`。258份源码、3895136字节来自当前未提交工作树；本地与封包、远端解包与封包均逐文件比较，保留全部旧根。启动器复用r22原资源监视/登记/前后gate及异常停止流程；shell、Python脚本与嵌入Python语法检查通过。

范围：两份相关测试文件的全部真实GPU/CPU检查（包括新增CUDA Graph Replay），要求无skip/error；Full/fixed各自original与cached的192-token Prefill/130步及4096-token Prefill/257步validate/check，并在候选后重复original check；长请求按Full original、Full cached、fixed original、fixed cached正反序共8次resident check，复用原弱引用回收、模型绑定恢复、无oracle/JIT/完整计费门槛。共20次独立模型请求＋8次resident请求；最后独立读取28份终态比较。原fixed短/长及Full长参考保留。没有bench、观测、配对性能或追加实验阶段。

**启动快照Verified：** tmux存活，没有整批退出码；monitor_unit已通过，preflight进行中。监视器RUNNING，9次样本、18次查询，0 gap/query failure/recovery，尚未观察到GPU计算PID。**Pending：** 环境实际导入预检终态、GPU检查、全部模型门槛、reset及最终monitor STOPPED。启动不代表验证通过；后续按用户要求复核终态，不自动重复轮询或启动性能。

### 21.2 r23完成复核：候选A功能门槛通过，性能收益仍Unknown（2026-12-09）

**结论：Verified——本轮计划完整执行，实验与监视器正常结束，候选A通过真实Replay、短/4K数值、无oracle及跨请求重置检查。** 没有本轮失败、补样或追加实验；历史其他GPU数值问题不能据此宣称修复。具备进入性能评估的功能条件；r23未提供候选专用first-JIT计费凭据或普通O配对结果，正式测量前仍须准备匹配凭据和调度，不能直接拿这批check/validate时间当净收益。

**完整性与制品。** node01 GPU3于10:28:18开始、10:40:42结束；tmux `%180` dead=1/status=0，整批exit=0。26个child阶段完整且均退出0：监视器测试、环境预检、单元检查及门槛、20次独立模型请求、8次resident请求所在reset阶段、终态审查。28份summary对应8次validate和20次check，全部保存terminal；无bench/first-JIT/Trace阶段。117份结果制品、653318629字节（约653MB）已取回[received](../experiments/co_design_kvzap_output_views_node01_20261209_r23/received/)，远端原根保留。远端258份源码与归档逐字相同，本地归档与当前对应源码逐字相同；脚本/监视器与启动时副本一致。

**监视器。** 最终STOPPED，372次完整样本、744次查询全部首次成功；0 gap/query failure/sample failure/recovery，gap文件为空，无resource_conflict。原始样本没有foreign/unresolved PID；22个GPU PID均匹配登记身份和start_ticks。26个child区间及53次资源gate与原样本对应，最大相邻完整采样结束间隔2.179秒。两个短CPU阶段由前后有效样本覆盖，未人为要求其内部必须落入一个采样点。监视器24项故障注入测试通过。离散采样仍不能排除采样间短暂活动或Host扰动。

**环境。** 实际导入Torch2.10.0+cu128、Transformers5.0.0、Triton3.6.0、FlashAttention2.8.3.post1，GPU UUID保持GPU3冻结身份，原模型路径、请求和Prefill token一致；force_cudagraph_gc=False。没有安装或替换依赖。

| 验证项目 | 实际完成与复核 | 边界 |
| --- | --- | --- |
| 真实CUDA Replay | 140项远端单元检查全部通过，无skip/error；新增CUDAGraph测试连续3次更新输入并Replay，View均读到新值 | 该单测用确定性copy Graph；真实BF16 Attention另由模型验证覆盖，不混称同一实验 |
| 短验证 | 192-token Prefill、130步；Full/fixed的original与cached均validate/check通过，候选后original check再通过 | 覆盖首次成熟和环绕；不外推所有负载 |
| 4K验证 | 4096-token Prefill、257步；上述四路及候选后original check通过 | 三层真实接管合同不变；不是全层Sparse验收 |
| 无oracle | 20次check的generation/QKV/projection/Attention及score/window数值oracle均关闭，仍通过轨迹与实际终态门槛 | 请求后的终态比较保留，不将外部核验称为请求内oracle |
| 状态重置 | Full original/cached、fixed original/cached正序再逆序共8次；模型仅首次加载，各请求重新建立状态，绑定恢复、无新增JIT、弱引用回收通过 | 208次追踪引用全部失活，Full每次22、Sparse每次30；保留reset完整费用 |
| 独立数值复核 | 本地CPU逐一读取28份terminal，364个Tensor的形状、dtype、有限值及逐值比较成立；所有生成token一致 | Full与自身original比较，Sparse与自身original比较；没有声称Full与Sparse质量等价 |

原fixed短/长终态还与r7冻结参考直接比较；Full长终态与r18 Full历史参考直接比较，均exact。Full短采用本轮original作对照，不虚构历史短参考。每次候选请求三层各绑定一次，原路径绑定计数为0；共36次候选绑定记录均有限非负，仍计入U1 Decode/整请求。绑定Host记录范围13.010—56.051µs，中位18.7795µs，仅用于检查完整计费，**不是相对original的Setup增量，也不是普通O可回收费用**。

本地审查入口为[local_review.py](../experiments/co_design_kvzap_output_views_node01_20261209_r23/local_review.py)，结果为[local_review.json](../experiments/co_design_kvzap_output_views_node01_20261209_r23/local_review.json)及原始[remote_completion.json](../experiments/co_design_kvzap_output_views_node01_20261209_r23/remote_completion.json)。审查复用原no-oracle/reset判据，并独立检查制品清单、源码、原始监视、时钟区间及实际Tensor；本地运行明确禁用CUDA，没有重跑测试、模型或性能。远端validation_review在终态之前写明monitor shutdown尚待复核，本轮以实际最终STOPPED和退出记录补齐，不覆盖历史JSON。

**下一阶段判断。** 数值与生命周期门槛已通过，不需要为进入普通O评估降低任何标准。但现有bench入口要求匹配候选合同的first-JIT凭据，本批未生成；专用配对调度亦尚未实现。后续若获授权，应先完成这些计时准备并再次检查资源，再比较Full original/cached与fixed original/cached的完整Setup/U1、Decode和请求费用；明确original为同一快照关闭候选的控制路径，不能冒称完全未改动的旧源码版本。现在只能确认功能可行，收益Unknown。本轮没有启动任何新实验、修改生产代码、提交或写Drive。

### 21.3 r24四路first-JIT与普通O配对启动（2026-12-09）

用户授权补齐计费凭据和配对调度，并检查GPU3后启动。两台服务器均已查询；紧邻启动的node01 GPU3为A100-PCIE-40GB、UUID `GPU-6f7880e3-9b75-81cb-3abb-98e950db4989`，17MiB已用、40310MiB空闲、利用率0%、无compute PID。北京时间10:57:56在`kvzap:views-perf-1209-r24-gpu3`（`@181/%181`，remain-on-exit）启动，未干预其他进程或环境。

远端新根：`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261209_output_views_perf_node01_r24/`。本地调度和启动凭据：[r24目录](../experiments/co_design_kvzap_output_views_perf_node01_20261209_r24/)。直接复用r23代码包，258份文件与r23执行快照及本地生产源码逐字相同；四路长验证summary/terminal复制到新根，原根不改动。新增`paired_views.py`仅负责调度、门槛调用及统计，生产代码没有再改；资源监视器及其故障测试逐字复用r23。

四路为Full-original、Full-cached、fixed-original、fixed-cached，保持Qwen3-8B/BF16、阈值−4、W128、层0/17/35、4K Prefill与257步Decode。顺序如下：

1. 四个独立空Triton缓存分别执行1步first-JIT，保存完整原始summary、模型加载及各请求阶段费用；门槛核对与各自r23 proof合同一致、初始缓存为空、生命周期完成、视图绑定计费及首token一致。这是冷Triton凭据，不声称所有其他缓存均为空。
2. 同一常驻模型中四路正反序共8次check，继续调用原数值终态、无oracle、模型绑定恢复、弱引用回收和JIT门槛；cached仍须匹配各自original参考。全部通过才进入性能块。
3. 六个独立进程块，各复用一次模型权重但每请求重新创建状态、Predictor及Graph。每块四路各一次预热，再按原四路对称调度每路两次正式普通O：总计24预热＋48正式，每路12次正式。每次仍检查冻结生成轨迹、选择摘要、生命周期、无新增JIT和跨请求回收；不把数值oracle放入普通请求。
4. 配对统计使用六个块均值，不按token扩充样本数。主要比较cached−original在Full/fixed各自的变化，同时保留fixed−Full、fixed-cached−Full-cached及fixed-cached−Full-original。输出Setup、Prefill、Decode、Finish、完整请求及含reset请求，并保留六组差值与名义95%区间，不替换样本或剔除慢请求。

Graph首次准备和视图绑定均仍在U1/Decode及完整请求中；`graph_setup_host_subset`与`view_binding_host_subset`单列解释，禁止与请求费用再次相加。模型加载、首次JIT、预热和显式reset另存账本，不静默扣除请求内Setup/Finish。完整请求的Setup与U1首次准备不是同一阶段，不能以绑定Host字段直接宣称Setup增量。

**实现复查Verified：** 本地与远端各完成23组CPU断言，覆盖配对位置平衡、实际r23视图/账本读取、错误绑定和NaN拒绝、以真实proof为输入的合成first-JIT检查，以及80份合成调度记录的分析器/错误顺序拒绝。这些合成记录只存在临时目录，不是新性能数据。复查发现并修正新分析器将`graph_setup_host_us`分项字典误作数值的问题，现读取`total`；生产代码未受影响。shell/Python语法及`git diff --check`通过。未安装依赖或提交Git。

**启动快照Verified：** `%181`存活，monitor_unit退出0，preflight进行中；监视器RUNNING，9样本/18查询，0 gap/query failure/sample failure/recovery，无resource_conflict，尚无整批退出码。沿用原进程登记、每阶段前后资源gate和异常停止机制；任何数值/JIT/重置或资源异常停止并保留原目录，不自动补样、重启或追加实验。

**Pending / Unknown：** r24四路实际first-JIT、8次check、普通配对与最终monitor STOPPED均待运行完成后复核。已启动不代表实验通过，更不代表候选A获得Setup、Decode或完整请求净收益。本轮仅做一次启动状态核对，等待用户通知完成后再审查结果。

### 21.4 r24资源冲突中止复核（2026-12-09）

**Verified：本次失败原因为运行中出现外部GPU进程，未发现数值门槛失败或监视器超时。** tmux `%181`最终dead=1/status=2，流水线11:12:31退出，停止于`block_5/00_warmup_full_O`，即第六个配对块的首次Full预热。

原始采样434（11:12:26.889）仅有本块登记PID1141116；435（11:12:28.733）和436均同时发现PID1141735，首次占418MiB，写入`resource_conflict`。随后只读`ps`及`/proc/stat`确认该PID属于用户ubuntu、PPID2893167、11:12:23启动、start_ticks1742157620，命令名pt_main_thread；不属于本实验登记进程树。读取其exe/cwd无权限，不推测具体项目，也未终止或干预该任务。检查时它仍在GPU3上，占900MiB。

本块首个请求的运行器保存了summary，但随后`paired_views.py:107`检测到冲突文件而退出，未执行该请求后续回收验收；因此该summary中的PASS不能当作样本被接纳。请求区间17421572792661127—17421582708240394ns覆盖首次冲突采样，不能保留为普通有效预热。child退出1后，资源后gate再次报告同一冲突；收尾对正常STOPPED的断言遇到STOPPED_WITH_CONFLICT，最终退出2。这几段Traceback是同一资源异常的传播，不是多次独立数值错误。

**监视器核对：** 原始436样本、872次查询均首次成功，0 gap/query failure/sample failure/recovery，gap文件为空；仅435—436标记外部PID。最后状态STOPPED_WITH_CONFLICT符合此次冲突，不是监视器失效。前13个完成阶段的child与严格区间资源gate对应；第14个child（block_5）未获通过的后gate。

**已完成与未完成：** 四路first-JIT及其总gate通过；8次resident check、前五个完整配对块均保存sequence_summary。离线复用原摘要门槛检查8次check、20次预热、40次正式请求，合同、轨迹、选择/生命周期、JIT及回收摘要通过。第六块只有受污染的首次预热summary，没有sequence_summary，后续请求及paired_analysis均未执行。本轮终态Tensor仍保留远端，未重新下载并做逐值独立复核；摘要通过不冒充这一步已完成。六组冻结统计尚不完整，不把前五组或受影响预热当作完整正式结果，也不自动补跑第六组拼接。

日志、监视器原始样本及请求摘要已取回[r24 received](../experiments/co_design_kvzap_output_views_perf_node01_20261209_r24/received/)，本轮复核记录为[failure_review.json](../experiments/co_design_kvzap_output_views_perf_node01_20261209_r24/failure_review.json)。远端全部原件保留；未改生产代码、实验门槛或环境，未启动新实验。候选A性能收益仍待完整且资源有效的配对实验回答。

### 21.5 r25按用户授权续跑第六块（2026-12-09）

用户明确表示GPU3已空闲并授权“重启后续实验”。本轮因此只续跑受资源冲突影响的第六块，不重复前五块，不覆盖失败现场。两台服务器均已只读查询；紧邻启动再次核对node01 GPU3：UUID仍为`GPU-6f7880e3-9b75-81cb-3abb-98e950db4989`，17MiB已用、40310MiB空闲、0%利用率、无compute PID。

北京时间14:05:19在`kvzap:views-perf-resume-1209-r25-gpu3`（`@182/%182`，remain-on-exit）启动。远端新根为`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261209_output_views_perf_resume_node01_r25/`；本地记录在[r25目录](../experiments/co_design_kvzap_output_views_perf_resume_node01_20261209_r25/)。

258份执行源码逐字复用r23；`paired_views.py`、资源监视器及其测试逐字复用r24，只缩小启动器阶段范围。复制四路已完成的first-JIT、原验证proof/terminal及私有Triton缓存，核对缓存记录数量与first-JIT凭据一致。r25重新运行监视器故障测试、环境预检和first-JIT凭据gate，但不重新执行冷JIT模型请求；之后是8次新的resident check及第六块的4次预热、8次正式请求。数值、无oracle、状态回收、JIT和资源门槛保持原样，任何异常停止，不自动重试。shell/Python语法、启动范围与驱动/监视器一致性检查通过，未安装依赖或修改生产实现。

**跨运行边界：** `continuation.json`逐项登记r24前五块、原first-JIT来源、被拒绝的原第六块预热及r25续跑范围。部署前重核r24前五块完成记录、各自严格资源gate及冲突出现时间，原前五块均在冲突前完成；r24整体仍为RESOURCE_CONFLICT_INCOMPLETE。r25不复制或冒充前五块是本轮执行，也不自动生成混合来源统计。完成后联合复核时须明确第六块来自间隔近三小时后的r25续跑，报告每块结果与运行间隔；原reset、失败请求及冷启动成本继续留在各自账本，不因续跑删除。

**启动快照Verified：** `%182`存活；监视器测试、环境预检、first-JIT凭据gate均退出0，正在执行reset_check。监视器RUNNING，21样本/42查询，0 gap/query failure/sample failure/recovery，无resource_conflict，本次GPU PID已登记。**Pending：** 8次check、第六块计时和最终监视器收尾需完成后复核。启动不代表通过，候选性能结论仍未形成；本轮不追加其他模型、观测或优化实验。


### 21.6 r25完成与r24前五块联合复核：候选A尚无稳定净收益（2026-12-09）

**结论：Verified——r25验证、性能续跑和监视器正常完成；联合六个有效配对块未证明候选A获得实际净收益。** Full cached相对original接近零且方向不一致；fixed cached的完整请求均值看似降低，但受原fixed一次长Setup/Prefill明显影响，Decode六块中五块更慢。当前证据不足以替换original基线，不据此扩展检查迁移、Linear绕行或Graph边界。本轮没有启动新实验、修改执行代码或环境。

**完成与来源。** r25于14:05:20开始、14:09:34结束，tmux `%182` dead=1/status=0，五个child阶段均退出0：监视器测试、环境预检、继承first-JIT凭据检查、8次resident check、第六块4预热＋8正式。没有重复执行冷JIT模型请求。258份执行源码与r23/r24封包、远端运行文件及本地对应源码逐字相同；驱动/监视器保持r24原件。103份制品共415192048字节已取回，包括实际终态；补取r24八份reset终态进行独立复核。

正式统计严格采用r24的block_0—4（40正式）＋r25的block_5（8正式），每路12次，六个块均值为配对单位。第六块约间隔三小时后续跑，不能表述成连续完整的一轮。r24整体仍为资源冲突中止，原block_5受污染的首次预热完整保留并排除；不删除其他慢请求，不补选样本。数据来源逐请求写入`paired_analysis.json`，其状态为VERIFIED_AUTHORIZED_CONTINUATION。

**监视器复核。** r25最终STOPPED，127样本/254查询，0 gap/query failure/sample failure/recovery及foreign PID，最大完整采样间隔2.158秒；5个阶段区间和11个前后gate与原始记录对应，两名GPU PID均匹配登记身份。r24的436样本/872查询无查询失败或gap，最大间隔4.712秒（小于原6秒门槛）；仅435—436检出外部PID1141735，前五块均在其出现前完成并有完整区间gate。其最终STOPPED_WITH_CONFLICT不能改写为正常退出。离散GPU采样不能排除Host抖动、其他共享资源干扰或采样间短暂活动。

**数值与生命周期。** r24/r25各8次reset check的实际终态，在本地CPU逐值比较自身proof及各自original参考，分别104个Tensor、合计208个均有限且exact。两轮reset分别208个追踪引用全部失活；模型绑定恢复、无oracle、相同JIT记录数、三层接管与成熟生命周期通过。72次有效bench请求（24预热＋48正式）的原合同、生成轨迹、选择状态、无oracle、JIT及回收摘要全部复核通过；没有声称每次普通bench都保存并逐值比较终态Tensor。Full与Sparse自由生成轨迹不同，仍不宣称跨路径质量等价。

**普通O均值，单位ms。** Setup为请求Setup阶段；U1 Graph和视图绑定仍计入Decode及完整请求。表中Graph/绑定子项不能再次相加。

| 路径 | Setup | Prefill | Decode | Finish | 完整请求 | 含reset请求 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Full original | 9.739 | 403.334 | 8243.294 | 0.193 | 8656.651 | 8797.516 |
| Full cached | 9.937 | 403.802 | 8247.592 | 0.192 | 8661.609 | 8792.269 |
| fixed original | 110.850 | 495.645 | 8310.545 | 0.601 | 8917.741 | 9055.380 |
| fixed cached | 76.951 | 411.816 | 8377.152 | 0.664 | 8866.680 | 9015.721 |

**cached−original配对差值，负数表示cached较快。** 区间为六个进程块差值的名义95% Student-t区间（df=5），小样本且含续跑时间间隔；不是逐token置信区间，不作连续无扰动运行或多指标校正后的强推断。

| 对照 | 指标 | 均值差ms | 名义95%区间ms | cached较快块数 | 配对差中位数ms |
| --- | --- | ---: | --- | ---: | ---: |
| Full | Setup | +0.198 | [-0.187, 0.583] | 2/6 | +0.179 |
| Full | Decode | +4.298 | [-71.849, 80.444] | 3/6 | +0.844 |
| Full | 完整请求 | +4.958 | [-70.403, 80.319] | 3/6 | +2.320 |
| Full | 含reset请求 | -5.247 | [-85.865, 75.371] | 3/6 | -3.401 |
| fixed | Setup | -33.900 | [-112.544, 44.745] | 6/6 | -3.266 |
| fixed | Decode | +66.607 | [-68.244, 201.458] | 1/6 | +22.880 |
| fixed | 完整请求 | -51.061 | [-395.298, 293.176] | 3/6 | +6.548 |
| fixed | 含reset请求 | -39.659 | [-377.392, 298.073] | 2/6 | +19.027 |

**每块结果与续跑来源，单位ms。** 保留全部差值，避免总体均值隐藏方向与长尾。

| 来源/块 | Full cached−original Decode | Full cached−original 请求 | fixed cached−original Decode | fixed cached−original 请求 |
| --- | ---: | ---: | ---: | ---: |
| r24 / block_0 | +134.005 | +133.129 | +327.492 | +327.575 |
| r24 / block_1 | -8.317 | -8.180 | +5.580 | -2.499 |
| r24 / block_2 | -77.626 | -76.237 | +19.381 | -667.310 |
| r24 / block_3 | -45.819 | -44.699 | +27.848 | +27.028 |
| r24 / block_4 | +10.005 | +12.820 | -7.035 | -6.754 |
| r25续跑 / block_5 | +13.540 | +12.912 | +26.379 | +15.595 |

Full cached完整请求均值+4.958ms（+0.057%），3/6较快，区间跨零；Decode+4.298ms，同样未证明收益。fixed cached完整请求均值−51.061ms（−0.573%），但只有3/6较快，配对差中位数为+6.548ms，区间[−395.298,+293.176]ms。Decode均值+66.607ms（+0.801%），5/6更慢，中位差+22.880ms；区间也跨零，所以不能把观察到的较慢方向宣称成已定位的因果性回退。

**Setup与长尾不能误归因。** fixed cached的Setup六块均较短，中位差−3.266ms，但−33.900ms总体均值被block_2明显拉大。该块原fixed的`10_formal_fixed_O`实测Setup453.445ms、Prefill1405.414ms、Decode8327.397ms、完整请求10187.274ms；同块另一条原fixed为Setup85.603ms、Prefill415.865ms。该慢请求的Predictor加载Host仅53.655ms，与同块另一条55.982ms相近，不能将增加的Setup直接归为Predictor加载。block_2内cached−original的Setup差−186.725ms、Prefill差−500.023ms、Decode差+19.381ms，共同造成完整请求差−667.310ms。候选的引用/别名视图建立主要发生在U1，不能把Prefill长尾消失解释成已证实的视图优化收益。原始长尾样本未违反数值或监视门槛，完整保留；其精确Host、设备或共享资源原因仍Unknown，不强行分配残差。

r24 block_0还出现cached侧较长Decode：两次fixed cached为8678.139/8660.966ms，对应original为8342.533/8341.587ms；Graph准备子项不足以解释约327ms块差，普通O没有足够活动证据定位原因。它与block_2原fixed长尾都保留，不只讨论有利于候选的一侧。

**续跑单块与Full基准。** r25 block_5中，Full cached的Setup/Decode/请求差为+0.276/+13.540/+12.912ms；fixed cached为−9.282/+26.379/+15.595ms。续跑本身没有观察到请求改善。公平地比较两路都采用cached时，fixed cached比Full cached的Decode慢129.560ms（1.571%，区间[37.705,221.415]），完整请求慢205.071ms（2.368%，区间[112.811,297.331]），两项均0/6回本。original的fixed相对Full也在六块Decode和请求中均未回本。含reset计费没有改变候选缺乏可靠净收益的判断。

**首次准备与冷账本。** 正式请求三层Graph准备Host子项均值依次8.890/10.179/9.797/11.506ms；cached三层视图绑定Host合计约45.004µs（Full）/46.716µs（fixed），均已经计入U1/Decode。绑定字段是实际执行费用，不是相对原路径的Setup增量；本轮未捕获Graph返回至o_proj的普通Host窗口，不能由它推导回收了多少关键路径时间。

四路冷first-JIT实际于r24完成，r25仅复核继承，不能重复记成8次冷执行。每路私有Triton缓存从0到Full的6项/Sparse的8项，合同与proof一致：

| 路径 | 模型/Tokenizer加载ms（单列） | 1步冷请求ms | 其中Graph准备Host ms | Triton记录前→后 |
| --- | ---: | ---: | ---: | --- |
| Full original | 5382.574 | 2973.408 | 1990.062 | 0→6 |
| Full cached | 5363.872 | 2838.487 | 1882.264 | 0→6 |
| fixed original | 5372.644 | 3704.701 | 2175.273 | 0→8 |
| fixed cached | 5307.741 | 3609.427 | 2068.169 | 0→8 |

这些是各一次冷请求的计费凭据，Graph准备包含捕获/预热/JIT等工作，不能称为纯编译时间或当作配对性能结论。模型加载、两轮reset、所有预热、显式回收和原受污染请求均在原摘要/联合账本保留；不会从请求内Setup、Prefill、Decode或Finish扣除。

**研究判断：** Verified是功能保持、计费完整和上述观测差值；Proposed是继续保留original为对照、不将候选A默认启用，也不继续围绕这一小候选自动扩展优化；Unknown是普通关键路径Host窗口究竟缩短多少、长尾的精确来源及其他输入/输出长度上的效果。当前结果不支持“缓存视图能让三层局部收益转化为完整Decode净加速”，也不证明所有更广的Host/Graph组织研究无效。

独立CPU复核脚本与日志：[local_review.py](../experiments/co_design_kvzap_output_views_perf_resume_node01_20261209_r25/local_review.py)、[local_review.log](../experiments/co_design_kvzap_output_views_perf_resume_node01_20261209_r25/local_review.log)；逐请求来源、完整阶段账本、六块统计及资源复核：[paired_analysis.json](../experiments/co_design_kvzap_output_views_perf_resume_node01_20261209_r25/paired_analysis.json)。本地分析初次对original恒为0的绑定子项计算相对百分比发生除零，已改为百分比null、保留绝对值后完整重跑CPU复核通过；不涉及远端实验或门槛变化。生产代码、环境、Git提交及Drive均未改动；只更新本地研究记录，不启动新实验。

### 21.7 候选A Host路径讨论与Drive同步（2026-12-09）

用户要求解释“减少Host操作却五组Decode更慢”，随后授权将结果和讨论写回Drive。源码复查纠正前提：已确认省掉部分Tensor视图接口调用，但没有证明Host总工作或Graph返回→o_proj区间的净耗时减少。`sparse_kv_producer.py:955—986`的cached路径仍分别用`contexts.get(path)`与`contexts[path]`两次核对绑定context，current original仅取一次；1032—1035行另加返回视图身份/存在检查。动态call/phase、owner、shape/dtype/device检查均保留。固定布局下原transpose/reshape/contiguous无需实际数据复制，候选没有删除一段GPU搬运，也未改变Predictor/Mature调度或原o_proj。

新增逐步检查可能抵消节省，但其净耗时未测，不能将66.607ms全部归给检查；一次绑定约0.047ms、Graph准备子项均值差约1.709ms也解释不了全部差额。是否可合并检查仍须证明安全条件，不直接删除。“节省没进入关键路径”可以解释不加速，单独解释不了变慢；r24/r25普通O缺少对应Host提交与Kernel起止时刻，不能确认提交是否实际推动或延误后继计算。五组更慢是应保留的负向信号，既不能宣布稳定因果性回退，也不能全部抹成随机噪声；r25同块两次fixed cached Decode相差76.718ms，说明运行差异确实存在，但没有定量分离其贡献。旧Trace的72.7/89.7µs仍不是普通O已确认可消除预算。

按本轮授权，已原位更新[系统研究文档第16节](https://docs.google.com/document/d/1V86YGGNZumNaSdBhCiIKNBIppaz1w62b4JV39kpyxWk)与[Phase 2第三十一节](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)，两处首页状态一并更新。内容包括离线研究承接、候选范围、r23功能门槛、r24实际资源冲突、r25授权续跑来源、四路普通计时与六块差值、first-JIT/重置完整计费、长尾和上述源码讨论。使用revision guard写入并回读，新增四张原生表逐格一致，32张原有表及历史正文保留；未上传大型原始数据。

停止边界明确写入两份Drive：本节仅同步结果和讨论，不作为新执行授权；用户与GPT讨论后决定下一步。未改生产代码、验证门槛或环境，未提交/push或启动新实验。

## 22. 多层接管与上下文扩展：r26功能验证（2026-12-09）

**最新核查状态：PARTIAL_VALIDATION_NUMERICAL_FAILURE，详见§22.1。** 以下启动记录保留历史状态；本轮未完成全部配置，不能进入性能测量。

**状态：LAUNCHED_NOT_COMPLETED。** 用户先授权扩展可行性审查，再授权最小修改、本地复查及远端验证。范围为original Full/fixed post、BF16、阈值−4、W128、capacity=257；先在192-token/130步下验证3/9/18/36层，再验证3/36层×4096/16384-token、257步四个配置。9/18层只用于短验证，不新增性能点。36层为0—35；9层为0/4/9/13/17/22/26/31/35；18层为0/2/4/6/9/10/13/14/17/18/20/22/24/26/28/31/32/35，集合预先固定且嵌套。

**可行性检查（Verified与估算边界）：** 只读核对远端模型config的36层、Hkv8/D128、max_position_embeddings=40960；Predictor配置4096→512→8，权重文件头确有0—35层全部144项权重/偏置。既有输入凭据为57721 tokens。BF16密集KV每token/层4096字节；36层16K/32K、含257追加容量分别约2.285/4.535GiB。Prefill统一交接前原生历史和后端共存，验证另留独立raw参考；36层16K/32K三份KV的估算分别约6.785/13.535GiB，未含约15.256GiB模型权重、激活、临时工作区及分配器保留，不是峰值显存承诺。首次Graph逐层复制全池并四次恢复，费用仍计入U1；未改变交接或构图机制。

**实现与复查（Verified）：** 新增`tools/run_kvzap_expansion_validation.py`复用single-path的数值、独立KV、生命周期和精确终态门槛；每配置Full/fixed各一份数值验证，再在常驻模型内Full/fixed/Full/fixed执行无oracle检查，要求绑定恢复、弱引用全释放及终态逐Tensor精确一致，随后独立复核finite/exact。三层短/4K继续匹配r23原始参考；新配置建立自己的参考，不冒用三层PASS。`_validate_sample`增加显式execution_shape入口，仅允许原Full/fixed路径；历史调用默认保持三层4K/257。新增漏层、重复层、成熟计数、oracle、JIT、回收和计费拒绝检查，现有缓存所有权测试增加36层全接管。普通计算路径仅修正摘要中的固定“三层”描述；Producer、后端及Kernel与r23归档逐字节相同。

本地检查129项通过、42项CUDA相关跳过；跳过项交远端GPU执行并要求无skip/error。监视器沿用r23原件，24项故障测试通过；Shell、内嵌Python语法及diff空白检查通过。显式新验收亦已回查r23 Full/fixed真实receipt通过。验证入口在请求外记录整个验证/无oracle检查的显存峰值，包含参考/终态检查，不冒充普通O显存。未运行性能block、冷first-JIT计费或新增观测候选。

**部署与启动（Verified）：** 两台服务器资源均只读核对，沿用node01 GPU3（GPU-6f7880e3-9b75-81cb-3abb-98e950db4989）。启动前40310MiB空闲、0%利用率、无compute PID；独立环境未改。首次tmux创建因默认窗口编号5已占用而失败，未产生run目录或模型进程；改用明确空闲编号17，未覆盖旧窗口。北京时间16:07:42启动于`kvzap:expansion-validate-1209-r26-gpu3`（@183/%183）。启动快照为unit_checks阶段、监视器RUNNING、16样本/32查询、0失败/0gap、无resource_conflict；不是实验完成或数值通过结论。每stage保留原资源区间门槛和失败停止行为。

本地制品根：`analysis/experiments/co_design_kvzap_expansion_validation_node01_20261209_r26/`；远端根：`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261209_expansion_validation_node01_r26/`。源码260文件在独立code目录，未覆盖远端项目工作树。等待运行结束后核对数值、精确终态、资源监视及完整退出；不据启动或单一PASS自动进入性能实验。

### 22.1 运行结束与独立制品复核：36层4K Full数值门槛失败

**Verified：** r26于北京时间16:23:26以exit=1停止，tmux %183 dead=1/status=1。唯一失败child为`l36_c4096_full_validate`；此前24个child成功退出，全部25个stage均有对应资源区间门槛。监视器正常STOPPED，472个样本、944次成功查询，0查询失败、0gap、0未登记/外来GPU PID、无resource_conflict；原始样本相邻观测区间最大空隙1.543秒。171项远端检查全部通过、无skip/error。本次退出由数值断言触发，不是监视器失效、资源冲突或OOM异常。

| 配置 | Full数值验证 | fixed数值验证 | 无oracle与跨请求重置 |
|---|---|---|---|
| 192输入/130步，3层 | 通过 | 通过 | 通过 |
| 192输入/130步，9层 | 通过 | 通过 | 通过 |
| 192输入/130步，18层 | 通过 | 通过 | 通过 |
| 192输入/130步，36层 | 通过 | 通过 | 通过 |
| 4096输入/257步，3层 | 通过 | 通过 | 通过 |
| 4096输入/257步，36层 | 数值门槛失败 | 未执行 | 未执行 |
| 16384输入/257步，3层或36层 | 未执行 | 未执行 | 未执行 |

**独立CPU复核：** 不是仅接受PASS标签。对已完成五组逐份检查冻结合同、层集合、每步检查序号、初始KV、生命周期及无oracle计数；重新加载30份terminal.pt，检查finite及20次无oracle终态与各自数值参考逐Tensor精确一致，并回比三层短/4K的r23原始参考。共18702次Attention数值检查、1686个终态Tensor有限值检查、2248个请求对象弱引用释放检查通过。该复核隐藏CUDA，在独立`kvzap:cpu-review-r26`窗口运行，未加载模型或重跑GPU实验。

**失败具体含义（Verified及推导）：** 同集合Attention误差断言报告`finite=True`、`copied_kv_exact=True`，8个head历史长度均4347；结合初始4096与Full逐步追加源码，可推得是Decode U251。最大绝对误差0.25，原PyTorch BF16基线误差0.0546875，原冻结上限2×基线=0.109375，故拒绝。最大误差落在KV head 5对应的query-head组；均值误差约0.000215不构成放宽最大误差门槛的理由。失败阶段采样显存占用最大18839MiB，最小空闲21488MiB；这些是监视器采样值，不是精确峰值。报错路径是Full后端输出对独立FP32/BF16参考的数值验证，不是Full/Sparse生成token不同，也不是已完成的fixed无oracle复验分歧。

Full在此代表接管层通过Full后端Graph/FlashAttention消费全部KV，不是36层继续原生SDPA。该路径不运行Predictor/Mature/DROP，因而不能把此次失败归给稀疏评分或成熟管理；短36层通过只证明该短配置，不能代替36层4K验证。

**Unknown与记录缺口：** 日志未包含失败层号，失败目录没有summary或Tensor转储；当前数值断言发生在request完成前，现有失败转储只覆盖生成轨迹/终态比较错误，未覆盖这一逐Attention误差分支。现有证据只能确定失败类别和推得U251，不能确认是浮点误差特性、Graph/读写实现问题或其他原因，亦不能宣称与旧GPU4故障相同或已修复。后续最小定位应先保留层号、call、Q/K/V、Graph输出及两个参考结果，再在原门槛下判断；本轮未实施该修改、未重试或启动性能实验。

原始日志/JSON/监视器/XML已取回`received/`；30份终态Tensor共620034864字节保留远端原目录，并已在CPU上逐份复核。核查脚本与结果见[postrun_review.py](../experiments/co_design_kvzap_expansion_validation_node01_20261209_r26/postrun_review.py)、[postrun_review.json](../experiments/co_design_kvzap_expansion_validation_node01_20261209_r26/postrun_review.json)；失败原文见[验证日志](../experiments/co_design_kvzap_expansion_validation_node01_20261209_r26/received/run/l36_c4096_full_validate.log)。不从本轮验证耗时推导Decode或请求加速。

### 22.2 r27失败捕获与同输入诊断准备：等待GPU3（2026-12-09）

**后续状态：2026-12-10用户授权改用同型号空闲卡，已在GPU4启动；见§22.3。** 以下保留此前等待GPU3的历史记录。

**状态：READY_WAITING_FOR_GPU；未启动模型。** 用户授权复现并保存失败证据、排查原因。`validate_attention`保留原参考计算和`e_fa > 2*e_pt`门槛，仅在失败时使用AssertionError子类携带当时实际输入/输出及两份参考。single-path新增仅限original Full/backend validate的失败捕获开关，保存layer/call、输入token前缀、Q/K/V、物化KV、完整后端池、长度、当前槽、Graph输出、FP32/舍入BF16参考和原BF16基线；保存后仍抛出原错误，不继续生成，保存失败亦不掩盖原错误。诊断合同有独立标记，不能作为普通bench的匹配proof。

新`tools/replay_kvzap_attention_failure.py`只消费保存输入，比较直接FA默认num_splits=0、诊断性num_splits=1、Attention-only Graph三次Replay、varlen消费者及FP64参考；记录槽/池身份、重复输出、原门槛结果和最差坐标。新地址重放不等于重放原模型Graph的全部供给/更新，解释时必须结合槽/池一致性；这些是诊断对照，不是优化候选或性能测量。

本地完整相关检查132项通过、43项CUDA相关跳过；新增测试覆盖原异常重抛、失败原始数据不可被后续修改污染、保存异常不掩盖原失败，真实CUDA重放测试留给远端。初次一个测试使用了另一动态加载实例的异常类身份，已改为SingleFull自身模块的类型后重跑通过；未调整数值门槛。Python、内嵌脚本、shell语法及diff检查通过；资源监视器沿用r26原件。与r26归档相比，已有源码只改变数值异常载体及single-path失败捕获，新增重放工具和相应测试；Kernel、Producer、KV更新未改。

本地根`analysis/experiments/co_design_kvzap_attention_failure_node01_20261209_r27/`，远端根`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261209_attention_failure_node01_r27/`。262文件源码和独立调度已上传。计划仅做原Full三层短锚点及无oracle检查，然后一次36层4K/257复现；如果完整捕获数值拒绝，再做保存输入诊断。如果没有复现或出现其他异常，保留证据后停止，不自动重试或扩展矩阵。模型exit=1与诊断包装器的成功状态分开记录，不能把捕获成功当作数值验证通过。

两台服务器均已检查。node01 GPU3先前空闲，但紧邻启动时出现用户ubuntu的PID2876368（pt_main_thread，约1458MiB显存、34%—37%利用率），资源门槛在创建tmux窗口前拒绝启动；远端没有r27/run目录，没有r27模型进程。用户随后明确选择等待GPU3释放、保持与r26同卡复现；不换卡、不干预占用进程，当前尚无复现或诊断结论。

### 22.3 r27授权异卡复现启动（2026-12-10）

**状态：LAUNCHED_NOT_COMPLETED。** 用户明确授权选择空闲的同型号A100 PCIe 40GB，替代持续占用的GPU3。已核查algorithm与algorithm_new；node01 GPU4/GPU7空闲，选择GPU4（`GPU-e8df4311-a158-0d38-d2de-0c096b18fd47`），与r26 GPU3（`GPU-6f7880e3-9b75-81cb-3abb-98e950db4989`）不同。启动前GPU4空闲40310MiB、利用率0%、无compute PID。结果必须标为异卡复现；若未复现，不能证明原问题修复。

仅调整r27调度脚本的设备绑定前置检查与deployment记录：明确核对选定UUID、r26来源UUID及相同型号，移除不再适用的“必须与r26同UUID”条件；输入、环境、原数值门槛、精确锚点检查及资源监视不变。捕获元数据记录实际UUID，保存输入重放仍检查与捕获卡一致，所有子进程继承同一CUDA_VISIBLE_DEVICES。未修改生产代码或重放算法。Shell及全部8段内嵌Python语法检查通过；绑定正例和三类错误设备拒绝检查通过；远端262个源码文件与原r27归档逐字节一致，监视器及其测试与r26原件一致。辅助本地检查最初误写内嵌块数量为10，修正为核对全部实际8块后通过，不涉及实验代码或验证门槛。

北京时间2026-12-10 11:07:24，在`kvzap:attention-failure-1210-r27-gpu4`（窗口19，@185/%185）启动。仍使用尚未产生run结果的独立r27根：`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261209_attention_failure_node01_r27/`；目录名20261209为准备日期，实际启动日期及异卡来源以`launch_receipt.json`、`deployment.json`和运行preflight为准，不与r26结果拼接。

顺序保持：监视器/环境/GPU单元验证、三层Full短锚点与无oracle检查、一次36层4K/257失败捕获尝试；只有完整捕获原数值拒绝才进行同卡保存输入重放。资源或其他异常停止并保留证据；原数值拒绝仍记录模型exit=1，不将诊断流程成功称为数值通过。未安排性能实验、自动重试或扩展矩阵。等待结束后再核对结果。

一次启动检查确认窗口存活、monitor_unit与preflight已通过，进入unit_checks；监视器RUNNING，16样本/32次查询，0查询失败/0gap、无resource_conflict。运行preflight确认冻结版本、输入前缀、环境配置及GPU4身份。此快照只证明启动正常，不是实验完成或功能通过结论。

### 22.4 r27完成复核：异卡复现相同数值拒绝，定位到Attention数值路径（2026-12-10）

**Verified：诊断完整完成，模型验证仍失败。** 北京时间11:11:48流水线exit=0、tmux dead=1/status=0；9个调度阶段均正常收尾。复现子模型明确exit=1、`CAPTURED_REJECTION`、`validation_pass=false`，包装器成功仅表示捕获完整、允许进行保存输入诊断，不代表模型数值通过。175项单元检查无skip/error，24项监视器测试通过；三层192/130 Full锚点数值及无oracle检查通过。本地CPU复核逐项检查390条锚点Attention数值记录，并重新加载两个实际terminal，确认finite、终态精确一致及合同/生成/缓存状态一致。

**监视器正常结束。** STOPPED，132样本/264成功查询，0查询失败、0gap、0外来或未解析GPU PID，无resource_conflict；9阶段均有匹配起止时间的严格资源区间门槛。原始样本间未观测间隔最大1.517秒，采样显存占用最大18839MiB。该检查证明采样范围内未见资源异常，不宣称连续零干扰。捕获和重放继承GPU4唯一可见UUID，重放工具实际检查捕获UUID；未换卡重放。

**r26与r27的证据边界。** r26为GPU3，原日志只能推得U251、KV head5误差最大，未保存失败层号或Tensor。r27为GPU4（同服务器/同型号/同环境），明确捕获零基Layer34、U251、长度4347；原日志的完整stats字典（包括每head误差）与r26逐项相同。因此已获得相同失败特征的异卡复现，不能据此冒称已证明GPU3也在Layer34或两卡失败Q/K/V逐位相同。r27失败发生在Full路径，不涉及Predictor/Mature/DROP。

**失败制品完整并已取回。** `capture/attention_failure.pt`共53542934字节、17个Tensor，覆盖原始Q/K/V、selected、物化KV、失败输出、FP32/BF16参考、BF16基线、当前槽、完整池、长度及next-position；JSON含layer/call、实际输入token前缀、设备身份、状态与布局。CPU加载核对所有键、shape/dtype与有效内容finite；Q槽、当前K/V槽、有效池前缀和物化KV均与原始来源逐位一致，长度均4347。`position_cuda=4347`与源码full_commit在Attention前递增NextPosition一致。未使用的池容量不要求finite。`replay/outputs.pt`含17份输出/参考，185712字节；失败原件、重放输出、锚点终态及完整run日志均在本地`received/`，远端原件保留。

| GPU4保存输入诊断路径 | 重复次数 | 与原失败输出逐位相同 | 对原舍入BF16参考最大误差 | 原门槛0.109375 |
|---|---:|---|---:|---|
| 原模型Graph输出 | 1 | 自身 | 0.25 | 拒绝 |
| 直接FA，num_splits=0 | 3 | 全部相同 | 0.25 | 拒绝 |
| 新地址Attention-only Graph，默认参数 | 3 | 全部相同 | 0.25 | 拒绝 |
| varlen消费者 | 1 | 相同 | 0.25 | 拒绝 |
| 直接FA，num_splits=1 | 3 | 不同；三次自身相同 | 0.03125 | 该单点通过 |

CPU独立重算上述全部误差、finite、重复一致性和门槛结果，与诊断JSON相符。重放后池/长度未改变；重算FP32参考与捕获FP32参考逐位一致，重算BF16基线亦逐位一致。FP32与FP64参考最大差约5.936e-6。两参考转为BF16后另有一个极小值坐标相差5.96046e-8，不能声称整个舍入参考逐位相同；但最大失败坐标两者舍入完全一致。

**失败的具体数值机制。** 4096个输出元素中只有一个超过原0.109375门槛：query head21（KV head5）、channel43。FP64=38.37142393535288，FP32=38.37141799926758，两者舍入BF16均为38.25；原默认FA、直接默认重放、Graph及varlen均为38.5，num_splits=1和BF16基线为38.25。相邻BF16值38.25/38.5的中点是38.375，FP64位于中点下方约0.003576。当前门槛比较的是两个BF16输出，故这里出现0.25差；不是FP32参考偏离FP64约0.25。默认FA相对FP64的最大绝对误差约0.128576，舍入参考及num_splits=1相对FP64最大误差约0.121424，仍不能改变原门槛拒绝事实。全张量max_output_ulps=244并非此坐标的ULP距离；此最大绝对误差坐标跨一个BF16间隔，不能混为一谈。

**研究判断：** 已将这次失败缩小到保存输入下可重复的Attention数值计算路径：无需原生产者/更新Graph即可逐位重现，且有效输入、池与槽均一致，不支持把本次现象优先归为GPU3独有故障、错KV或模型Graph复用覆盖。改变num_splits参数会改变结果；远端安装版本接口注明0由启发式决定、1不拆分，但本次没有记录默认实际split数量及内部Kernel分派，不能直接归咎于split合并或某条具体指令。最差坐标跨舍入边界已经明确，内部softmax/累加/低精度转换哪个环节造成偏移仍Unknown。新地址Attention-only重放不是原供给/更新Graph的完整再现，也不为所有生命周期实现提供全局无错证明。

**停止边界：** num_splits=1只是当前失败输入的有效诊断对照，不是36层完整生成、无oracle、跨请求重置或性能通过的证明；尚未采用为生产修复。原阈值保持，不将失败改判为PASS，不延伸到旧deferred/fixed偶发问题。后续若讨论该参数或其他消费者修复，仍需完整验证后才能谈性能。本轮只下载、CPU复核及更新本地记录，没有启动新GPU任务、改生产代码或更新Drive。

复核脚本与结果：[local_review.py](../experiments/co_design_kvzap_attention_failure_node01_20261209_r27/local_review.py)、[local_review.json](../experiments/co_design_kvzap_attention_failure_node01_20261209_r27/local_review.json)；原始诊断：[analysis.json](../experiments/co_design_kvzap_attention_failure_node01_20261209_r27/received/replay/analysis.json)。本地复核初稿有两处过强预期：把已递增NextPosition误认成当前写入下标，以及要求FP32/FP64舍入后全Tensor相同；已按实际源码/保存数据修正并保留初次日志，最终CPU复核通过，没有修改任何实验结果或数值门槛。

### 22.5 保存样本的分派源码与CPU数值分解（2026-12-10）

**本轮范围：** 用户授权先分析源码/已有制品，判断数值精度特性还是实现错误并解释影响；未启动任何新模型、CUDA重放、Profiler或性能实验，未改生产代码、环境或验证门槛。只读远端安装信息、nm/objdump，下载公开版本源码，在本地CPU上分析已保存Tensor。

**源码对应与边界。** 取用[PyPI官方2.8.3.post1源码包](https://pypi.org/project/flash-attn/2.8.3.post1/)，而非直接用最新版。node01安装来自algorithm安装副本；后者direct_url指向`flash_attn-2.8.3.post1+cu12torch2.10cxx11abiTRUE-cp312-cp312-linux_x86_64.whl`。已安装Python接口与源码包逐字节相同；已安装ELF导出BF16/D128两种分派符号，Host反汇编确认SM80无dropout标准路径选择traits<128,128,64,4>。原构建完整C++提交/编译记录缺失，不宣称整个wheel与源码逐字节可重建。r21原SQLite的TARGET_INFO_GPU包含同GPU4 UUID、108SM、compute8.0，作为静态分派参数凭据；不是新资源检测。

**按保存形状重建分派。** 原query[1,32,1,128]交给后端时变为[8,1,4,128]，池[8,4353,1,128]，有效长度4347，BF16。Full调用k/v=None、block_table=None、cache_batch_idx=None、无ALiBi/dropout/窗口限制。接口把单query的causal等价改为false，再把GQA组换到query维，内部b=8、h=1、seqlen_q=4；未强制Split-KV。相关源文件保存在`source_review/csrc/flash_attn/`。

| 入口 | 源码重建的有效split数 | 主Kernel及块M×N | 后续合并 |
|---|---:|---|---|
| 默认with_kvcache，num_splits=0 | 18 | splitkv，64×128，4warps | FP32 partial output/LSE，再combine |
| 显式num_splits=1，当前Full合同 | 1 | 标准forward，128×64，4warps | 无跨split合并 |
| 已有varlen诊断 | 17 | splitkv，64×128，4warps | FP32 partial output/LSE，再combine |

默认启发式按池容量4353计算ceil(4353/128)=35个块；8个独立工作组、108SM×2的调度模型，选择达到最佳效率85%的最小可用split数18，每split最多2块。有效4347只有34块，故17个非空split，最后一个为空。varlen按实际max_seqlen_k4347得到34块/17split，非空分段相同；这解释了varlen并非完全独立计算路径，以及它与默认输出相同为何合理。源码空split分支明确写O=0、LSE=-inf，合并时零权重；没有发现“额外空split必然读未初始化数据”的错误。r27没有Kernel trace或实际num_splits日志，上表属于保存参数＋源码重建，不能写成直接捕获到的运行Kernel清单。

**重要纠正：** 此处`num_splits=1`改变Kernel家族、N块大小、在线softmax分组、求和顺序及临时缓冲，不是只移除一个combine。并且当前Sparse paged路径因block_table非空会force_split_kernel，即使num_splits=1仍使用splitkv家族；不能把本次Full的分派推论直接套到Sparse。

**计算精度差异。** 两路径QK/PV使用BF16输入与FP32累加；softmax在线max/sum和缩放为FP32。主Kernel在PV之前把尚未最终归一化的exp权重转换成BF16（`convert_type<Element>(acc_s)`）；分母仍来自转换前的FP32权重。分片路径把每片归一化输出及LSE以FP32写出，combine按LSE权重FP32合并，最后转BF16；标准路径在同一CTA中遍历全序列并最终转BF16。实数运算下两种分解等价；BF16中间转换不与局部缩放/分组交换，故可产生不同舍入结果。源码本身没有给出“任意输入都必满足2×PyTorch最大误差门槛”的保证，原项目门槛仍保留。

**CPU分解支持数值路径解释，但尚未闭合根因。** 新`source_review/analyze_saved_math.py`只读取失败Q/K/V，重建query head21全部128通道的倒序分块、在线max、未量化分母、PV前BF16转换、局部归一化及LSE合并。它不是CUDA MMA/warp归约/exp2f逐指令仿真。CPU直接FP64参考与已存GPU FP64对应head误差在1e-12内。

| 默认分片的CPU数学重建 | 最差坐标最终转换前数值 | 转BF16 |
|---|---:|---:|
| FP64，不做PV前BF16权重转换 | 38.371423935353 | 38.25 |
| FP64，加入PV前BF16权重转换 | 38.375604166905 | 38.5 |
| FP32，源码形式exp2参数/FMA近似及BF16转换 | 38.375602722168 | 38.5 |

仅加入源码已有的中间BF16转换，在该分组下即可产生约+0.00418偏移，超过参考到38.375舍入中点的0.003576距离；这是默认错误输出的具体数值解释，不需要假设KV错位或合并数学公式错误。但这些数值是CPU重建值，**不是已观测到的CUDA最终转换前值**。

必须同时保留反证边界：同一CPU近似用于标准128×64单split路径时，得到约38.3764—38.3766，仍舍入38.5，未重现真实CUDA的38.25。即使采用源码exp2/FMA表达形式也未消除差异；不能宣称已精确找到唯一致因，或声称某一指令必有bug。真实QK的MMA累加、exp2f、BF16转换临界点及归约细节尚未分离。现有证据**更支持输入相关的低精度计算/舍入敏感性，而非应用层缓存实现错误**；FlashAttention内部实现缺陷仍不能被严格排除。

**影响范围。** 当前失败Attention输出4096元素中439个与舍入BF16参考不同，但仅1个超过原误差门槛；不能误说其余4095个全部exact。相对保存FP64参考，整个输出相对L2误差约0.2129%、RMS绝对误差0.002665；最差坐标绝对误差0.128576、相对该参考值约0.3351%。这些仅是Layer34/U251这一次Attention的局部误差，既不是最终logits/任务精度损失，也不是全模型误差上界。验证在该Attention后停止，现有制品没有后继o_proj、最终logits或生成质量结果可用于因果评估。

因此：对研究推进影响明确且大——36层4K Full尚未通过冻结正确性门槛，阻断后续完整验证与性能结论；对实际模型质量影响仍Unknown，不能凭0.25就称严重失真，也不能凭局部相对误差小就称可忽略。此前通过配置的证据不因此自动失效，本结果亦不自动解释历史deferred/fixed问题。

**可讨论但未执行的下一步：** 若需要闭合“精度特性/实现错误”，只需围绕这一保存输入获取实际Kernel分派，以及split FP32局部输出/LSE、combine转BF16前值与标准路径对应中间值；将差额定位到QK、权重转换、PV或合并。无需先重跑整个模型或性能矩阵。当前不启用num_splits=1、不改门槛；其单点通过仍不能替代完整修复验证。

离线结果：[saved_math_analysis.json](../experiments/co_design_kvzap_attention_failure_node01_20261209_r27/source_review/saved_math_analysis.json)；源码来源、安装对应及分派证据边界：[provenance.json](../experiments/co_design_kvzap_attention_failure_node01_20261209_r27/source_review/provenance.json)。所有CPU控制项及未拟合成功的单split结果完整保留，不选择性汇报。

### 22.6 r27数值例外登记与r28扩展功能验证启动（2026-12-10）

**研究决定与历史边界。** 用户在讨论后明确授权接受这次已审查数值偏差，继续默认FlashAttention并推进扩展功能验证。这是有依据的研究取舍，不是“已严格证明第三方实现无bug”的新结论。r26/GPU3与r27/GPU4原数值拒绝、原始失败Tensor和所有诊断结果保留，不改写为PASS；不修改底层`e_fa > 2*e_pt`判据，不采用num_splits=1。

**显式例外`r27-full-l34-u251-exact-v1`。** 仅限original Full/backend、36层、4096输入/257步、Layer34/U251，模型/输入前缀/版本等执行合同必须与r27捕获合同一致。失败时先保存当前原始失败快照，然后逐位比较实际Q/K/V、selected、物化KV、失败输出、FP32/BF16参考和BF16基线、当前Q/K/V槽、有效KV池、长度及next-position；整个stats字典亦须与r27相同，动态phase/call/tokens/scale须匹配。任一不符继续抛出原异常，保存失败也不允许继续。仅未使用池容量不比较。比较只在原门槛已拒绝后执行，不给模型提供任何未来QKV/KEEP或生成token。

原`max_abs_error=0.25`、`allowed_max_abs_error=0.109375`原样进入逐步记录，附`original_gate_pass=false`及样本匹配来源。数值验证摘要明确使用`PASS_WITH_REVIEWED_EXCEPTION`，并登记例外次数；默认check_gate仍拒绝此证明，只有显式功能验收入口可接受一次已登记例外。新的超限、重复例外、NaN/Inf、KV不一致及原adapter/owner/reader/生命周期门槛仍拒绝。

无oracle/常驻模型重置仍运行真实默认路径，对本轮独立数值参考逐Tensor精确比较；check模式不加载r27失败样本、不执行例外Tensor匹配。例外合同带独立标记，单路径bench/profile/memory及配对性能验收不能自动使用它。请求内原Setup/Prefill/Decode/Finish计费不删减；本批只用于功能，不将含验证或样本匹配的时间作为普通O结果。

**修改与复查。** 相对r27源码仅修改single-path验证入口、expansion调度、paired验收的功能/性能边界，以及两份对应测试；底层Attention、Producer、Graph、KV更新和Kernel源码保持r27原件。新增测试覆盖精确样本、单Tensor变化、signed-zero位差、层/步/状态变化、其他超限、重复标记、finite/KV/adapter/生命周期拒绝，以及例外只路由到36层4K Full。首轮新增proof测试fixture漏写原必需frontends字段，修正fixture后完整复跑；未削弱检查。最终本地152通过、43项CUDA相关跳过，远端须无skip/error。另用实际r27失败Tensor执行CPU匹配并改动一个Q值，分别接受/拒绝；原stats不变。shell、8段内嵌Python、全部部署Python语法及diff检查通过。监视器和测试逐字节沿用r26/r27原件。

**部署与启动（LAUNCHED_NOT_COMPLETED）。** 同时只读检查两台服务器，选择node01空闲GPU4（`GPU-e8df4311-a158-0d38-d2de-0c096b18fd47`，A100-PCIE-40GB），与r27同卡、与r26/GPU3不同。紧邻启动核对无compute PID、40310MiB空闲、0%利用率。北京时间11:38:50于`kvzap:expansion-exception-1210-r28-gpu4`（20，@186/%186）启动；262源码文件归档在独立code目录，不覆盖远端工作树或旧结果。

新根：`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261210_expansion_exception_node01_r28/`；本地根：`analysis/experiments/co_design_kvzap_expansion_exception_node01_20261210_r28/`。完整重跑原最小矩阵：192/130的3/9/18/36层短验证，再3/36层×4096/16384输入、257步；每配置Full/fixed数值验证及Full/fixed/Full/fixed无oracle常驻重置、终态独立复核。三层短/4K继续比对原r23锚点，不拼接r26已完成结果冒充本轮通过。原资源监视、阶段区间门槛、异常停止及证据保留机制继续生效。未安排性能阶段或自动重试，等待完成后再审查。

一次启动检查：窗口存活，monitor_unit/preflight通过，进入unit_checks；监视器RUNNING、25样本/50查询、0失败/0gap、无resource_conflict。此为启动快照，尚非模型功能或矩阵完成结论。


### 22.7 r28结果复核：九层短Full无oracle终态分歧，扩展验证未完成（2026-12-10）

**Verified：失败停止正常，实验没有全部通过。** GPU4（与r27同卡、不同于r26 GPU3）流水线11:38:50启动、11:43:12退出1，tmux dead=1/status=1。11个子阶段中前10个通过，`short_9_reset`退出1；最终全矩阵validation_review不存在。远端195项单元检查无skip/error，24项监视器测试通过。监视器STOPPED，131样本/262成功查询，0 gap/query failure/foreign或未解析PID，无resource_conflict；11个child区间严格资源门槛完整。采样间最大未观测间隔1.507秒，采样最大显存16437MiB；仅能排除已采样资源异常，不能证明连续零干扰。

| 配置 | Full/fixed数值验证 | 无oracle及Full/fixed/Full/fixed重置 | 本轮结论 |
|---|---|---|---|
| 3层，192输入/130步 | 均通过 | 四次全部通过，52个实际终态Tensor有限且exact | 完整功能通过 |
| 9层，192输入/130步 | 均通过 | 第一次Full终态比较失败，其余三次未执行 | 未通过 |
| 18/36层短配置、3/36层4K与16K | 未执行 | 未执行 | Unknown |

本地CPU重新执行原验收器，核对四份数值证明的3120条Attention记录及adapter、评分、窗口和生命周期门槛；三层四次check的原样本门槛、实际terminal及对象释放检查通过。九层失败请求已完成130次Decode与Finish，但随后精确终态比较拒绝，不能将“Decode完成”改写为“无oracle或跨请求重置通过”。本轮reset函数在新进程中从空resident开始，失败的是第一项Full；还没有前一项常驻请求，因此没有证据把它归为前一请求残留状态。

**已审查例外的边界。** 四份已执行证明合同均无reviewed_attention_exception，3120条记录无例外标记；本次失败也不走例外匹配。调度源码仅对`l36_c4096/full`传递例外目录，而该配置尚未执行。因此触发次数为0，既没有观察到范围外触发，也尚未验证指定样本能在本轮完整模型中被准确接受并继续完成。默认FlashAttention与所有原门槛保持；不将此新失败追加为例外。

**新的失败类型及实际Tensor证据。** `short_9/reset_check/00_full/failure.json`为`own_terminal`，报错`no-oracle terminal logits differs`；比较对象是本轮同卡`short_9/full_validate/terminal.pt`，不是Sparse或外部原生Full。130个生成token完全一致，全部保存值finite；最后一次Decode logits不在这130个采样token中，虽然其argmax也同为9131，仍不能替代逐值一致性。

| 终态字段 | 不同元素/总元素 | 最大绝对差 |
|---|---:|---:|
| logits | 107891/151936 | 0.125 |
| Layer31 K / V | 20696 / 31292，各329728元素 | 0.0625 / 0.125 |
| Layer31 Attention | 2117/4096 | 0.03125 |
| Layer35 K / V | 43398 / 56077，各329728元素 | 0.140625 / 0.375 |
| Layer35 Attention | 2802/4096 | 0.0625 |

logits平均绝对差0.013038、RMS0.018050。其余七个接管层0/4/9/13/17/22/26的终态K、V、Attention全部exact。所有保存KV的192行Prefill前缀一致；Layer31/35的KV最早不同位置均为零基绝对位置251，即192输入后的U60，**不是r27的U251**。Layer31 K/V各涉及70个Decode位置，Layer35各涉及71个；两者最后不同位置均321。Full源码只向当前位置追加KV，无DROP槽复用，终态保留了历史位置差异；但本次没有逐步中间Tensor，不能把终态最早不同层31或位置251直接宣称为第一个错误算子/发生时刻。尤其只保存接管层最终一次Attention，不知道早期各步Attention与未接管层27—30的中间结果。

**原因判断与Unknown。** 本次Full不运行Predictor/Mature/DROP，因此这些工作不是本次失败的必要条件。已确认同一执行合同下带oracle验证与无oracle请求失去逐值重复性；它与r27固定输入对数值误差包络的拒绝属于不同门槛，不能凭同用默认FA就套用前次舍入解释。当前证据无法区分算子数值非确定性、验证带来的执行/分派差异、缓冲生命周期或其他实现问题；也不能据此宣称GPU4硬件异常或复现了旧deferred/fixed的同一根因。r26 GPU3曾通过九层短重置是历史事实，不替代本轮同卡失败。具体最初Tensor/算子和根因仍Unknown，性能条件不成立。

**制品完整性与本轮范围。** run、short_3、short_9共55份原件84905383字节已取回，逐文件大小与远端一致；其中failure_terminal.pt为36668722字节，包含reference、原比较用compared_actual及失败后actual。CPU核对保存reference与原验证terminal一致、两份actual的共同字段一致，全部finite；因此不是只有错误字符串，也没有以失败后重新捕获替换原比较对象。262文件执行归档保留，三个相关入口及live实现与当前审查源码逐字节一致。原远端目录、失败记录和门槛不改；本轮只下载、CPU制品复核及更新本地记录，未运行模型、CUDA重放或性能实验。

复核脚本：[local_review.py](../experiments/co_design_kvzap_expansion_exception_node01_20261210_r28/local_review.py)；量化结果：[local_review.json](../experiments/co_design_kvzap_expansion_exception_node01_20261210_r28/local_review.json)；原失败：[failure.json](../experiments/co_design_kvzap_expansion_exception_node01_20261210_r28/received/short_9/reset_check/00_full/failure.json)。CPU审查PASS只表示证据核对一致，r28实验状态仍FAIL。


### 22.8 r29九层Full重复性对照与有界定位实现（2026-12-10）

**授权与目标。** 用户授权按前述规划实现并运行诊断，区分带oracle与无oracle执行差异、数值非确定性和KV读写/生命周期问题。不推进扩展性能、不扩大r27例外。冻结r28同GPU4九层Full、192输入/130步、capacity257、original输出视图、默认FA、原输入和seed；所有新请求仍比较r28原Full数值证明与实际terminal，不挑选成功重跑替换参考。

**最小执行序列。** A1/A2为未插桩validate，B1/B2为未插桩check，每个独立进程；B使用空resident开始，等同r28失败的第一次reset请求，不是多请求重置实验。普通对照保留原请求Setup/Prefill/Decode/Finish计费，但这是功能诊断，不能当作普通O性能样本。四次完成后比较A自身、B自身及A/B。仅在A1/A2均通过原参考、B出现完整保存的own_terminal失败时，进入三次有界观测TA1/TA2/TB1；未复现或参考自身失败均不自动扩展观察/重试。其他数值门槛、轨迹变化、非finite、缺失制品、异常退出或资源异常直接停止。

**观测范围。** 复用既有Pinned D2H复制方法，记录所有实际模型输入token，重点捕获U56—64的Layer26—31及35：block输入、norm后hidden、实际Q/K/V、接管Attention输出及有效KV池、o_proj输入/输出、MLP输入/输出、block输出。原生Layer27—30实际使用SDPA，保存其完整有效K/V，不假设所有层都是FA。Layer31/35另外记录当前写入行，以及U60—130中历史位置251的内容，用于区分写入源差异、写入结果不符和后续覆盖。共3402个Tensor、70146576字节Pinned Host缓冲；非连续源显式按连续切片复制，不用GPU contiguous/clone。保持原owner stream，不新增stream、逐步Event或逐步同步，不持有GPU源对象；结束后仅一次诊断排空。观测会增加Host提交与D2H流量，可能改变或抑制失败，不能替代未插桩对照或直接证明第一错误算子。

**实现及失败语义。** 新`tools/run_kvzap_full_repro.py`复用single-path runner、原失败快照、原check_gate和无oracle样本门槛、对象释放检查；不修改模型、后端、Predictor或CUDA Kernel。已有single-path/paired入口仅增加Full诊断标记隔离，普通proof和性能样本拒绝带观察标记的结果。每个worker仍抛出原异常并保留真实非零退出码。调度器仅在原始终态失败、参考/实际Tensor齐全、全部此前数值及生命周期检查完整、无资源缺口时登记MODEL_FAILED_RECORDED，允许预定诊断序列继续；不是PASS或静默回退。最终只要普通对照出现失败，流水线仍退出1；study_result单独说明诊断是否完成。监视器逐字节复用r28，不更改期限或资源门槛。

**复审与本地验证。** 166项通过、44项真实CUDA检查跳过待远端；覆盖拒绝错误合同/性能入口/例外、显式strided复制不改源、写后捕获、区分坏写入与后续覆盖、缺失/乱序/非finite/未完成Trace拒绝、原异常和registry恢复。新增真实CUDA Graph＋Pinned快照测试必须在远端无skip通过。另在CPU上使用r28实际失败Tensor验证审核器，仍判MODEL_FAILED_RECORDED；对不完整调用、混入oracle、快照错误和token变化四种篡改样本均拒绝，原件未动。已核对安装Transformers5.0 Qwen3/SDPA调用源码与Hook顺序；shell及9段内嵌Python、diff检查通过。本地两项SWIG弃用警告保留，不是模型执行结果。

独立本地根`analysis/experiments/co_design_kvzap_full_repro_node01_20261210_r29/`；远端根`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261210_full_repro_node01_r29/`。源码归档264文件，相对r28仅四个文件不同（诊断入口、对应测试、两个诊断隔离门槛）；保留原工作树改动和旧结果，不更新环境、不提交。北京时间13:05:29在同GPU4启动，tmux `kvzap:full-repro-1210-r29-gpu4`（window1，@187/%187）。紧邻启动无计算PID、空闲40310MiB、利用率0%；两台服务器资源已查，未移动到异卡。部署后264文件与归档逐字节一致，未覆盖远端工作树。

**一次启动检查：** pane存活；monitor_unit和preflight通过，正在unit_checks。监视器RUNNING，15样本/30查询，0gap/query failure，无resource_conflict。这不是模型验证或诊断完成结论，后续需核对study_result、每个worker原退出码、原始Tensor和最终监视器状态。已通知用户等待，未反复轮询或追加任务。


### 22.9 r29完成复核：A/B彼此一致，r28原参考属于不同数值结果（2026-12-10）

**Verified：第一阶段诊断及监视正常完成，模型原门槛仍失败。** GPU4、同r28 UUID，13:05:29开始、13:08:35结束，tmux dead=1/status=1。9个子阶段完整：monitor_unit、preflight、unit_checks、unit_gate及plain_review退出0；A1/A2/B1/B2分别保留真实退出1、MODEL_FAILED_RECORDED。四请求均完成130次Decode和Finish，之后在原精确终态门槛停止；包装器没有吞掉错误或改成模型PASS。study_result为FAILURE_RECORDED、model_validation_pass=false。210项远端单元检查无skip/error，24项监视器测试通过。

监视器STOPPED，93样本/186成功查询，0gap/query failure/sample recovery，无外来或未解析GPU PID、无resource_conflict；9个child区间严格门槛及19次前后gate完整。采样间最大未观测间隔1.504秒，采样显存最大16437MiB。采样正常不证明绝对零干扰或无Host抖动。本次停止不是资源不足、监视器失效或观察器崩溃。

**四次实际终态的比较改变了问题描述。** CPU逐Tensor重算：四次实际terminal各28个Tensor全部finite；以A1为基准对其余三次执行84项逐值比较，全相同；四份保存reference均与r28原参考相同，失败前compared_actual与失败后actual共同字段也相同。130个生成token四路与r28参考均一致。

| 对照 | 实际终态结果 |
|---|---|
| A1与A2，均带oracle | 完全一致 |
| B1与B2，均无oracle | 完全一致 |
| A与B | 完全一致 |
| r29四次与r28无oracle失败请求 | 完全一致 |
| r29四次与r28最初Full验证参考 | 不一致，原门槛全部拒绝 |
| r29与r26 GPU3已通过的九层Full参考 | 完全一致；跨卡历史证据，非本轮新请求 |

另取回r26九层Full实际terminal（12256497字节）并检查原summary门槛：执行合同、输入/生成token与r29一致；1170条逐Attention数值统计与r29 A1也全部相同。r26设备为GPU3，r28/r29为GPU4，不能把历史对照混称同卡复现或替换本轮r28证明。当前已查看样本中，r28最初Full参考是不同的那组结果，不能称“A1/A2自身不稳定”，也不能仅因为多数结果一致就把r28参考认定为文件损坏或数学错误。

A1/A2虽然日志也写`no-oracle terminal logits differs`，实际action明确为validate、存在完整逐步oracle。这个错误文字来自single runner复用的终态比较标签，并不表示A被错误调度成了无oracle。本次A1/A2各1170次Attention误差包络/有效KV精确检查通过，QKV生产和投影输入检查也完整；B1/B2确实不执行这些oracle检查。四次失败均是最终与r28参考的exact比较，既不是新的Attention误差超限，也不是r27例外触发。

**局部观测没有执行，需明确承认实验边界。** 调度条件是“A1/A2各自通过r28原参考”才运行TA1/TA2/TB1，而不是“A1/A2彼此一致”。这次前一条件不成立，所以远端确无这三个目录和full_trace制品。该分支符合已实现/登记的停止规则，但也意味着即使A1/A2自身稳定，仍没有获得原计划的局部Tensor对照；不能汇报“局部观察未发现差异”或“已排除历史行覆盖”。本轮没有修改触发条件、重跑或把r26另行设为新参考。

**已有记录仍把差异限制到U60附近。** A1/A2相对r28参考的全部Attention统计中，最早不同为零基Layer31、U60，Layer35同一步也不同；两层各U60—130共71条统计不同，其余七个接管层0/4/9/13/17/22/26的130条统计全部一致。U60/Layer31两边的最大Attention误差均0.015625、允许值均0.125，均通过；不同的是均值、部分head误差和FP32对照统计等，不能把它解释为新超限或用统计相同证明输出Tensor相同。

终态KV差异与r28失败完全相同：Layer31/35最早不同位置均为绝对位置251（192输入后的U60），Prefill前缀一致；Layer31 K/V各70个位置不同、Layer35各71个，最后位置321。其余七层终态K/V/Attention exact。最终logits107891/151936元素不同，最大差0.125、平均差0.013038；Layer31 K/V最大差0.0625/0.125、Attention0.03125，Layer35 K/V为0.140625/0.375、Attention0.0625。这些是最终保存内容/逐步统计的最早差异证据，不是已捕获到的第一个不同算子。

**KV覆盖的判断。** A1/A2在每一步均把后端有效池物化结果与独立保留的原始历史K/V逐值比较，全部通过；对应源码先clone/cat保存raw，再执行后端，再比较全部有效历史，并核对当前Q/K/V槽。因此在这两次带oracle执行的检查点，没有发现有效历史被持续写坏或写入内容不同于生产者；最终B与A相同，也不支持“只有无oracle才持续破坏KV”的直接解释。但未运行row251时间序列捕获，仍不能排除两检查点之间的短暂覆盖、非接管缓存问题或其他生命周期条件；不能把此次证据写成所有路径的全局无覆盖证明。

**研究判断。** 原先“oracle开关导致两种输出”的解释已不受本轮支持：A与B一致，故去掉oracle不是产生r28失败结果的必要条件。新优先问题是：为什么r28最初一次Full验证产生了与r26、r28后续请求及r29四次不同的内部数值结果？可能涉及某次执行的算子计算/分派、初始化/内存状态或时序条件，具体原因Unknown。r28原参考在空Triton缓存下生成，r29复用warm缓存且预先读取proof；但r26也从空缓存生成并与r29一致，不能把冷/热JIT或proof读取直接定为原因。源码proof读取只在模型加载前检查JSON，终态参考在Decode完成后加载，无未来输入注入。当前没有哪个保存算子的“相同输入→不同输出”证据，仍不能归因FlashAttention、SDPA、Linear或具体缓存Kernel，也不能由此复用r27单样本例外。

**后续讨论方向（未执行）。** 若继续，定位对象应是两组数值结果的产生条件及U60附近Layer26输出到Layer31 QKV之间的传播，而不是反复证明带/不带oracle必然不同。还需讨论诊断参考的资格与局部观测触发条件：是否允许保留r28原门槛失败，同时以与已通过r26一致的当前结果作为额外诊断对照；不能静默替换正式参考。没有不同轨迹被同时观测时，同样无法通过只抓当前稳定结果闭合首算子因果。

**制品与本轮工作。** run及四请求共53份原件152567640字节完整取回并逐文件大小核对，另保留study_result/部署/启动/脚本；四份failure_terminal.pt包含原比较Tensor及参考。远端264执行源码与其归档仍逐字节一致，相关入口/后端与当前本地审查文件一致。CPU复用原审核器重新检查四个失败与全部数值/生命周期门槛，重算实际终态、r28/r26对照及统计。第一次CPU审查在r26文件传输结束前读取该文件，因ZIP尾尚未到齐报错；日志单独保留，传输完成并核对原尺寸后重跑成功，这是本地取回时序问题，不是远端实验或原制品损坏。本轮只读远端、取回、CPU分析和更新本地记录，未改生产代码/环境/门槛、未启动新实验。

复核脚本：[local_review.py](../experiments/co_design_kvzap_full_repro_node01_20261210_r29/local_review.py)；量化结果：[local_review.json](../experiments/co_design_kvzap_full_repro_node01_20261210_r29/local_review.json)；原始调度结论：[study_result.json](../experiments/co_design_kvzap_full_repro_node01_20261210_r29/received/study_result.json)。CPU审查PASS不改变模型原exact门槛FAIL。


### 22.10 接受Y为后续功能参考并准备r30继续扩展（2026-12-10）

**新的研究决定。** 用户在了解X/Y关系和r29证据后明确授权继续推进，不再以解释r28最初X的产生原因为本轮前提。接受Y作为九层Full后续功能参考，保留X及r28/r29全部原FAIL记录；这是研究风险取舍，不是已经证明数值差异必由第三方库引起、或项目实现无错。原因仍Unknown，不把失败摘要修改成PASS，不修改数值容差。

**选择真实已通过证明而非拼装证明。** 使用r26 GPU3的`short_9/full_validate/summary.json`及其实际terminal作为Y来源；此前CPU复核确认其与r29 GPU4 A1/A2/B1/B2实际终态完全相同，且1170条数值检查与A1/A2一致。r30在同GPU4重新进行真实Full validate，要求原独立数值、QKV、有效KV、adapter及生命周期检查通过，同时生成token和实际终态精确匹配Y；通过后才生成本轮新的证明。之后无oracle和Full/fixed/Full/fixed常驻重置只读取r30自身证明，不借用r26的重置结果。

**最小实现。** 仅修改expansion调度器与其测试，增加显式`--short-nine-full-reference`，只作用于short_9/Full的validate。其他配置、fixed、三层r23锚点和check阶段的本轮proof选择不变。新的Full summary记录reference_selection及原Y来源。底层模型/生产者/KV/Graph/Attention不改，仍默认FA；此前授权的r27 36层4K Layer34/U251精确样本例外继续按原范围生效，不扩大到其他样本。新异常仍停止并保留证据。

**执行范围与已有证据复用。** r30在独立目录运行七配置：九层短→18层短→36层短→3/36层4K→3/36层16K，每配置Full/fixed数值验证及四次无oracle常驻重置、实际终态复核。已完整通过的三层短配置明确沿用r28，不假装本轮重跑；preflight重新核对对应证明和四份实际terminal，最终报告以reused_cases单列来源。九层Full从r29复制已暖Triton缓存，fixed从r28复制自身缓存，其余按原流程准备；没有把编译、模型加载或验证费用当成普通性能收益。

**复审与检查。** 本地154通过、43项CUDA待远端，覆盖Y选择只路由到九层Full validate、其他锚点及本轮reset参考不变、终态差异仍拒绝。shell、8段内嵌Python、AST及diff检查通过。264文件执行归档相对r29仅两文件变化；监视器和测试沿用r28原件。远端preflight将重新核对Y与r29四份失败实际terminal、保留FAIL状态及X来源，再启动功能请求。两台服务器资源已查，选择与r28/r29相同GPU4；启动前还需即时资源核对。

本地根`analysis/experiments/co_design_kvzap_expansion_y_node01_20261210_r30/`；远端根`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261210_expansion_y_node01_r30/`。本轮只推进扩展功能验证，不安排普通性能测量；性能/显存研究待功能结果审查后确定。未改环境、提交Git或覆盖旧制品。


**r30部署启动记录。** 264执行文件与归档逐字节一致，启动前GPU4无计算PID、空闲40310MiB、利用率0%。北京时间14:25:15于`kvzap:expansion-y-1210-r30-gpu4`启动（window2，@188/%188）。这是功能续跑已启动，非功能通过或性能收益结论；完成后需核对Y引用、本轮新证明、各case的实际terminal、重置和最终监视器状态。

一次启动检查：pane存活，monitor_unit/preflight通过（包括Y实际制品与复用三层证据检查），正在unit_checks；监视器RUNNING，15样本/30查询、0gap/query failure，无resource_conflict。此为启动状态，不是新模型功能通过；启动后通知用户等待，不追加或反复轮询任务。


### 22.11 r30结果：九层Y完整通过，18层Full出现生成轨迹分歧（2026-12-10）

**Verified：九层已经推进，扩展矩阵未完成。** GPU4与r28/r29同UUID，14:25:15启动、14:30:25退出1，tmux dead=1/status=1。11个子阶段中前10个正常完成，`short_18_reset`的第一次Full请求失败；最终全矩阵validation_review不存在。197项远端检查无skip/error，24项监视器测试通过。监视器STOPPED，155样本/310成功查询、0gap/query failure/sample recovery，无外来或未解析PID、无resource_conflict。11个完整child区间及23个资源gate均通过；最大采样间未观测间隔1.516秒，采样显存最大16481MiB。是模型轨迹一致性拒绝，不是监视器失效或已观测到的资源冲突。

| 配置 | 数值验证 | 无oracle/常驻重置 | 本轮状态 |
|---|---|---|---|
| 9层，192输入/130步 | Full与fixed均通过，Full实际终态exact到已授权Y | Full/fixed/Full/fixed四请求全部通过 | 完整通过 |
| 18层，192输入/130步 | Full与fixed均通过 | 第一次Full在自身生成轨迹检查失败，其余三请求未运行 | 未通过 |
| 36层短、3/36层4K与16K | 未运行 | 未运行 | Unknown |
| 三层短 | 明确复用r28已通过记录 | preflight复核原实际terminal | 历史来源，不冒称本轮重跑 |

四份本轮数值证明共有7020条Attention记录，CPU重新执行原check_gate，通过原误差包络、有效KV、QKV生产、评分/窗口及生命周期要求。未执行到36层4K，r27精确样本例外本轮触发0次。

**Y参考与九层验收闭合。** 新Full validate真实运行并通过，reference_selection明确指向r26已通过Y；本地直接读取实际terminal与Y逐值比较一致。之后四个reset/check请求使用本轮新证明，原样本门槛通过；148个实际终态Tensor有限且与对应Full/fixed参考精确一致，296个追踪请求对象全部失活，常驻模型复用与bindings恢复正确。九层Y不是从失败摘要改写的PASS，X及r28/r29原失败完整保留。

**18层是新的生成轨迹失败。** `short_18/reset_check/00_full/failure.json`为own_trajectory，错误`execution without oracles changed its own validated trajectory`；与本轮自身Full验证参考比较，第72个生成token首次不同（actual=472、reference=362），前71个相同。两次均记录130个生成token，共53个位置不同。请求已经完成130次Decode和Finish，18个后端closed/call130/post_version261，无未来输入登记，失败后未进入重置验收。该Full路径不运行Predictor/Mature/DROP，fixed的18层无oracle检查还没开始；这是新进程常驻序列的第一个请求，不能直接归为上一请求残留。

与九层旧问题需要区分：九层此前生成token相同、仅终态Tensor不同；18层这次已经改变自由生成轨迹。最终logits和末段KV的差异含有不同token反馈，不能把末端最大误差直接当作某个算子的数值误差或质量损失。第72个生成token由U71输出采样，并作为U72输入，因此U72及以后差异可能含反馈影响。

**原失败张量完整。** failure_terminal.pt为48824615字节，包含actual与原reference；compared_actual为None符合源码在轨迹检查先失败、尚未构造后续终态比较对象的顺序，不是漏捕获。reference与本轮Full验证terminal精确一致，实际保存Tensor全部finite，Full每head历史位置完整0—321。没有NaN/Inf、张量保存错误或静默回退；保存的是请求完成后终态，不是第72个token时的现场logits/中间算子快照。

| 接管层 | 保存KV最早不同位置 | 对应Decode调用 | 解释边界 |
|---|---:|---:|---|
| 13、14、17、18、20、22、24、26、28、31、32、35 | 197 | U6 | 早于token反馈分歧，但终态不能证明差异产生的准确时刻 |
| 9、10 | 245 | U54 | 同样早于U72不同输入 |
| 0、2、4、6 | 263 | U72 | 与首次不同输入位置一致，不能优先当作原始原因 |

全部保存KV的192行Prefill前缀一致。最早历史位置U6/Layer13的K有30/1024元素不同、最大差0.015625；V有91/1024元素不同、最大差0.001953125。后续层差异传播更广。它们是现有制品中最早的历史位置/层证据，不是已经捕获到“首个同输入不同输出算子”，也不能仅凭append语义排除后续写坏；没有逐步历史行观察。原计划r29的U56—64/Layer26—31观察窗也不覆盖这里的U6/Layer13起点，不能直接拿旧窗口解释新故障。

**历史对照与原因边界。** 另取回r26 GPU3十八层Full参考terminal（24207931字节），原数值门槛通过、合同与r30一致；它与r30带oracle参考的130个生成token相同，但内部KV从U54/Layer9已有不同。r30无oracle实际结果相对这两个参考均在更早的U6/Layer13保存位置出现差异，且生成token不再一致。因此不能把本次18层结果套成已审查的九层X/Y并直接换参考；用户选择九层Y的决定仍有效，新配置的证据另行记录。现有材料仍不能断定库或项目实现是原因，亦没有证明可重复出现某一18层无oracle结果。当前独立Attention检查通过说明相应验证执行满足原局部误差要求，不等于跨执行逐位确定性或自由生成轨迹相同。

**本轮工作与状态。** run及两个case共55份原始制品164671821字节取回，逐文件大小与远端核对；264执行源码仍与归档逐字节一致。CPU重算四份数值证明、九层四份实际终态及重置、18层失败前缀/历史位置/finite/参考来源。所有旧证据保留；只新增CPU复核脚本及更新现有记录，未修改生产代码、门槛、依赖或启动新模型/性能实验。九层具备本轮功能通过证据，18层及完整扩展矩阵仍未通过，未产生新的普通推理时间或容量收益结论。

原始失败：[failure.json](../experiments/co_design_kvzap_expansion_y_node01_20261210_r30/received/short_18/reset_check/00_full/failure.json)；CPU复核：[local_review.py](../experiments/co_design_kvzap_expansion_y_node01_20261210_r30/local_review.py)、[local_review.json](../experiments/co_design_kvzap_expansion_y_node01_20261210_r30/local_review.json)。

### 22.12 用户授权记录数值差异并完成剩余扩展矩阵：r31（2026-12-10）

**策略变更是用户明确授权，不是根因已解决。** 用户要求后续实验记录数值差异并继续，先完成现有实验。r30的源码和CPU张量审查未发现明确项目实现错误；最早保存U6/Layer13的K、V相对L2差异约0.045%、0.065%，更符合小数值偏差传播，但首个同输入不同输出算子尚未捕获，库归因仍Unknown。所有r26—r30原失败保持原状。

**实现。** 原有single-path、扩展驱动和验收器新增显式`--numerical-policy record`，默认仍strict。只用于原Full/fixed的validate/check，不自动授权普通性能测量。有限Attention输出超出原误差包络时保留原stats，每次写入记录，每层首次保存当时真实输入输出张量；跨运行token、终态KV/Attention/logits/score ring和保留集合差异记录后继续。Sparse无oracle终态按本次实际位置提取并检查合法性，再与参考比较，不使用参考保留集合强行解释新轨迹。

有差异的请求与配置标记`COMPLETED_WITH_NUMERICAL_DIFFERENCES`，`original_gate_pass=false`，不能称数值验证通过。终态制品和参考路径、首次token分歧及差异数量完整保留；无差异仍记PASS。扩展复核重新计算终态差异并核对账本，常驻请求回收照常执行。Attention有限值、同输入QKV/评分/窗口、有效KV、KEEP边界、owner/reader、状态恢复、JIT/完整计费和资源门槛保留。无oracle路径保留终态finite检查，不宣称逐步覆盖所有瞬时非有限值。模型、默认FlashAttention、BF16和后端运算未更改。

**本地检查与复查。** 四个相关测试文件171 passed、43因本地无CUDA等环境条件skip；远端仍要求原真实CUDA检查无skip/error。增加的用例覆盖有限超限记录、首样本不覆盖、非有限/KV错误/保存失败仍中止、Sparse跨选择形状比较、记录账本与显式验收、性能入口拒绝以及终态复算。独立源码复查、AST、shell语法及git diff检查完成。没有把本地skip记为CUDA验证通过。

**启动与范围。** 两台服务器资源均已检查，node01 GPU4同UUID `GPU-e8df4311-a158-0d38-d2de-0c096b18fd47`启动前无计算进程、40310MiB空闲。15:05:26在`kvzap:expansion-record-1210-r31-gpu4`（@189/%189）启动。结果根`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261210_expansion_record_node01_r31/`，264文件独立源码快照与归档逐字节核对；本地入口`analysis/experiments/co_design_kvzap_expansion_record_node01_20261210_r31/`。

六个新配置：short_18、short_36、l3_c4096、l36_c4096、l3_c16384、l36_c16384；每个保持Full/fixed validate及Full/fixed/Full/fixed无oracle常驻重置。预检查复核并登记r28 short_3、r30 short_9的完整历史通过证据，明确不冒称本轮重跑。沿用资源监视器和独立结果目录，不清理旧失败、不改库、不追加性能或自动重试。此处仅为启动记录，运行完成、数值差异和监视器终态等待后续取回审查。

**单次启动核对：** tmux pane存活，monitor_unit及preflight完成，正在执行远端unit_checks；监视器RUNNING，22样本/44查询、0gap/查询失败，尚无退出码。不轮询等待完成；后续结果由用户通知后审查。

### 22.13 r31完整复核：扩展矩阵跑完，36层16K通过，4K轨迹差异单列（2026-12-10）

**Verified——执行完整。** node01 GPU4于15:05:26启动、15:34:26完成，exit0；29个子阶段全部正常退出，6个新配置各2次validate、4次Full/fixed/Full/fixed无oracle常驻重置及review完整。r28 short_3和r30 short_9明确作为历史复用来源，总计原八配置矩阵已覆盖。查看时原tmux窗口已不存在，不能用窗口存在证明完成；结论由退出、阶段、summary、张量及监视器终态支持。不是新增普通性能实验。

**资源与检查。** 214项远端检查无skip/error，24项监视器故障注入测试通过。监视器STOPPED，870样本/1740成功查询、0gap/query failure/recovery/foreign/unresolved，59个资源gate和29个child区间一致。最大采样间未观测区间1.536秒，采样最高使用26365MiB，无已观测OOM或争卡。采样不能排除瞬时干扰或Host抖动。

| 本轮配置 | Full/fixed局部数值验证 | 四次无oracle/状态重置实际结果 |
|---|---|---|
| 18层，192输入/130步 | 两路均通过 | Full两次均token相同但终态40字段不同；fixed均exact |
| 36层，192输入/130步 | 两路均通过 | Full两次均token相同但终态45字段不同；fixed均exact |
| 三层，4K/257步 | 两路均通过 | 全部exact |
| 36层，4K/257步 | Full一条原误差包络超限；fixed通过 | Full两次均exact；fixed两次均从第76个token偏离自身带oracle参考 |
| 三层，16K/257步 | 两路均通过 | 全部exact |
| 36层，16K/257步 | 两路均通过 | 全部exact |

这里的exact是各路径与自身参考比较，不是Full与Sparse互相相同。六配置12份validate共54132条独立Attention记录，54131条通过原误差包络；唯一超限是36层4K Full的Layer34/U251，max_abs=0.25、allowed=0.109375。保存现场的10项实际Q/K/V、选择、packed KV、输出及参考Tensor与r27捕获逐值一致，属于已审查样本的再次出现，本次按新record策略登记而非改写通过。

**新的分歧范围。** 36层4K fixed两次check均在第76个生成token首次不同（actual47865、reference20793），257个token中174处不同，终态181字段不同，包含36层的保留集合。这不是“只差一个末端舍入值”；它包含自由生成反馈后的轨迹与选择变化。末端大差值不能直接当作同输入算子误差或质量下降。尚未捕获该路径首个同输入不同输出算子，原因Unknown，不能将它自动归入r27库样本。18层短本轮没有复现r30第72个token分歧，而是token相同、终态不同。

**同路径重复与生命周期。** 直接CPU读取所有36份terminal，3204个Tensor均有限，24次reset的4272个追踪对象全部释放；绑定恢复、无oracle、无未来输入登记、逻辑长度、Graph调用数、完整计费及JIT门槛重算通过。每个配置的两次Full彼此exact、两次fixed彼此exact，共12组同路径重复一致，包括36层4K出现参考分歧的两次fixed。说明本轮在各自无oracle条件下重复稳定，不等于已解决带检查/不带检查的跨条件一致性，更不能据此证明所有代码无bug。

**容量方面已有明确记录，时间收益本轮不定论。** 以下是第一组无oracle请求终态中接管层后端KV池的实际分配账本，单位MiB；不含模型、Predictor、全部临时分配及元数据，不能代替整请求峰值或HBM流量：

| 配置 | Full KV池 | fixed KV池 | 解释 |
|---|---:|---:|---|
| 18层短 | 31.570 | 36.000 | 页粒度/静态预留使物理池大于Full，虽有效KV减少 |
| 36层短 | 63.141 | 72.000 | 同上 |
| 三层4K | 51.012 | 15.625 | 仅接管三层统计 |
| 36层4K | 612.141 | 238.750 | KV池减少61.00%；两路各自轨迹不同 |
| 三层16K | 195.012 | 48.750 | 仅接管三层统计 |
| 36层16K | 2340.141 | 863.875 | KV池减少63.08%；fixed有效KV约822.086MiB |

容量节省不等于访存或时间节省。各请求保留Setup/Prefill/Decode/Finish计费，但这是功能验证序列，无正式普通O预热、配对分组与重复设计，validate含oracle、check另有终态检查和读回；不将其中时长当作正式回本结论。36层16K已获得实际可执行、有限数值、有效KV与自身跨请求一致的证据，是否净加速仍待普通性能实验。

**制品与复核。** 145份小型/文本原件293387073字节已取回到本地r31/received；36份terminal共13819731174字节保留远端并直接CPU读取复核，不新增模型或CUDA任务。唯一数值超限Tensor样本35699445字节另外取回本地。264运行源码与归档逐字节核对，原差异账本与实际Tensor重算一致。CPU复核脚本/结果为[local_review.py](../experiments/co_design_kvzap_expansion_record_node01_20261210_r31/local_review.py)、[local_review.json](../experiments/co_design_kvzap_expansion_record_node01_20261210_r31/local_review.json)、[local_tensor_review.py](../experiments/co_design_kvzap_expansion_record_node01_20261210_r31/local_tensor_review.py)、[local_tensor_review.json](../experiments/co_design_kvzap_expansion_record_node01_20261210_r31/local_tensor_review.json)。本轮仅取回、CPU复核和更新现有记录；未修改生产代码、启动新实验、提交Git或写Drive。

### 22.14 r32首批四配置时间与存储评估：已实现，GPU4占用未启动（2026-12-10）

**授权与范围。** 用户明确要求实现并复查首批时间/存储评估，GPU4空闲后启动；仅l3_c4096、l36_c4096、l3_c16384、l36_c16384，均257次Decode、capacity257，原Full与fixed Sparse，BF16、阈值−4、W128、backend所有权、原始输出视图和同stream post不变。不增加9/18层性能点、32K、长输出、其他候选或Profile。

**调度。** 复用`run_kvzap_single_path.py`、`run_kvzap_paired_measurement.py`和`run_kvzap_expansion_validation.py`。每配置6个独立进程block，每block一份常驻模型，Full/fixed各1次预热和2次正式请求；偶数组Full/fixed/fixed/Full、奇数组fixed/Full/Full/fixed，平均位置一致。四配置共96次正式O、48次普通预热。先分别取得8份空私有Triton缓存first-JIT凭据，并在各配置做Full/fixed/Full/fixed共16次无oracle重置检查。

**显存独立。** 每配置每路径2次独立进程，每进程只跑该路径的1次预热和1次memory，共16次memory及16次memory预热。memory另记before_request、after_prefill、after_decode、after_finish的allocated/reserved及峰值；全请求峰值取Prefill前后与Decode/Finish区间最大值，终态检查读回之前采样。allocated与reserved分开，后者包含该进程预热后分配器保留状态。后端KV池/有效KV、原生历史交接仍单列，不等同HBM流量。

**完整计费与数值策略。** 普通O无逐步Profiler/数值oracle或显存查询；Setup、Prefill、Decode（包括首次Graph）、Finish全部保留请求内计费。模型加载、冷JIT、预热、请求外数值检查、binding恢复及GC/排空分别有账本和进程序列总wall。新增post_request_validation_us及含检查/回收总wall，避免把请求外检查隐藏为免费；不将各层Host跨度与设备时间相加。普通O完成后才检查全部终态字段并记录差异，只持久化logits和差异账本，避免每次重复落盘GB级KV；独立check仍保存完整terminal。数值差异不剔除样本，也不冒称原数值门槛通过；非有限终态、KV结构/生命周期、JIT、执行或资源异常仍停止。相同输入QKV/评分/窗口与原数值oracle沿用r31功能证据，不声称跨路径质量相同。

**统计。** 分别报告Setup/Prefill/Decode/Finish、完整请求、含回收、含数值检查与回收的六block配对均值差、95%小样本区间和更快组数，所有原始样本/差异保留；显存样本独立列出，不混入普通均值。r31四配置的原功能状态明确附带，36层4K已有数值差异并不被重写成完全一致。原资源监视与监视器收尾复核保留，无自动增加block、换卡或重试。

**本地检查与再次审查。** 191 passed、43项CUDA等环境检查skip，真实CUDA需远端无skip/error。新增20项检查覆盖四配置入口、O/memory隔离、配对位置平衡、全部样本保留、差异记录、缺失block拒绝、记账、生命周期以及实际driver动作路由；分析器用合成制品检验六组统计，合成结果不是性能数据。曾发现新增测试fixture产生负耗时和遗漏必需CLI参数，已修正fixture并完整重跑；本地启动模板生成的here-document定界错误也已修正，未触发远端任务。最终全部部署Python AST、8段嵌入Python、bash语法及diff检查通过。复核确认全部`kvpress/`计算/Producer/KV/Graph源码与r31逐字节不变，本轮变动为三个实验驱动及对应测试。

**部署与阻塞（Verified）。** 两台服务器均已检查；node01 GPU4同UUID `GPU-e8df4311-a158-0d38-d2de-0c096b18fd47`被用户ubuntu的PID3706649占用，进程16:01:23启动，采样剩余显存16322MiB、利用率59%。不满足空闲要求，未干预该进程，不切换GPU，不创建实验窗口或自动等待任务。已将264文件独立快照、启动器、原监视器及部署记录同步到`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261210_expansion_perf_node01_r32/`；本地入口为`analysis/experiments/co_design_kvzap_expansion_perf_node01_20261210_r32/`。状态READY_WAITING_FOR_GPU4，不是LAUNCHED；GPU4释放后仍须复核资源，再在tmux kvzap新窗口执行run_measurement.sh。未提交Git、修改依赖或写Drive。

### 22.15 r32按用户选择绑定GPU1并启动（2026-12-10）

用户明确提出使用GPU1。GPU4不是研究方法上的永久限制；§22.14当时遵循上一条指定GPU4的启动要求，原占用记录保留。再次同时检查algorithm/algorithm_new后，选择node01物理GPU1，UUID `GPU-1e39b4bf-5d45-c1da-67ac-996f3c63d552`、NVIDIA A100-PCIE-40GB；最终启动前40310MiB空闲、0%利用率、无计算进程。

只修改独立启动器及deployment设备绑定：实际CUDA设备和监视器必须为GPU1；r31参考的来源UUID仍检查为GPU4，且型号相同。取消的是新测量卡与旧参考卡必须同UUID的启动约束，不改变原数值/生命周期检查或数值差异记录策略。四配置全部Full/fixed普通O与显存请求均在GPU1执行，不能与GPU4旧计时混组成新配对样本。生产代码、四配置范围、96正式O/16独立memory及其余账本不变；shell和8段嵌入Python重新检查通过，未重复修改或测试模型计算。

16:16:22已在`kvzap:expansion-perf-1210-r32-gpu1`启动（@190/%190）。沿用此前仅准备且没有run目录的独立r32根：`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261210_expansion_perf_node01_r32/`。没有覆盖已有实验输出，GPU4占用进程未受干预。启动凭据为该根`launch_receipt.json`；启动不等于验证或性能成功，结束后仍须核对原始制品与监视器终态。

**单次启动核对：** pane存活、尚无退出码，当前阶段`unit_checks`；监视器RUNNING，27样本/54查询、gap=0、query_failures=0。启动快照已保存；不继续轮询，等待结束后审查。

### 22.16 r32结果审查：三配置完整，末配置因请求外观测缺口停止（2026-12-10）

**范围与完成状态（Verified）。** node01 GPU1、A100 PCIe 40GB，2026-12-10 16:16:22—17:10:19。只执行三层/36层×4K/16K、257步、原Full与fixed post，不含旧CPU优化候选或cached view。Full是相同接管层数下的全KV后端对照，不能把不同配置的Full均值当作同一个原生模型基线。r31功能参考来自GPU4；本轮所有新请求均来自GPU1，没有混合两卡计时。流水线退出1，55个已启动子进程各自退出0，54个阶段资源检查通过；96次正式O、48次普通预热、16次无oracle/reset、8次first-JIT均已有制品，独立memory只完成12/16次（另有12次memory预热）。36层16K的4次独立memory及其预热、配置分析器、最终review未执行。不能写成整轮成功或四配置全部完成。

**停止原因与监视器（Verified / Unknown）。** 234项真实环境单元检查无skip/error；24项监视器检查通过。监视器正常STOPPED，1615样本、3230次查询均成功，无采样外来/未解析GPU进程，只有1个`successful_sample_interval`缺口。源码`GAP_SECONDS=6`，并非早期7秒设置；相邻采样完成间隔6.436629秒，保守缺口范围从上一采样开始到下一采样完成共7.065592秒。它位于`l36_c16384/block_5/03_formal_full_O`的请求外终态检查，完全不与任何已记录Setup/Prefill/Decode/Finish重叠；该次`post_request_validation_us`为10555.257ms。原资源门槛检查整个子进程区间，因此在该block子进程完成后拒绝并停止，末组资源失败保留，不因离线定位在请求外而改判通过。两侧nvidia-smi查询本身成功且短，缺口不是查询超时、模型异常或已观测到的GPU抢占。监视器为何未及时取得下一样本、终态检查为何变长仍Unknown；不能仅凭同一时段I/O pressure上升证明NFS、CPU或存储是根因，也不能把无采样冲突当作零干扰证明。

**普通O计时（ms，Full / fixed；固定257步）。** 每配置6个独立进程block，每block每路径2次正式请求，均值按配对block复算；95%区间使用原df=5 Student t合同，无数值差异样本或计时异常值剔除。

| 配置 | Decode Full / fixed | fixed−Full Decode，95%区间 | 完整请求Full / fixed | fixed−Full完整请求，95%区间 | 完整请求变化；更快组数 |
|---|---:|---:|---:|---:|---:|
| 3层4K，完整 | 8245.609 / 8357.520 | +111.911 [51.497, 172.326] | 8663.296 / 8854.675 | +191.378 [136.018, 246.739] | +2.209%；0/6 |
| 36层4K，完整 | 8534.866 / 9768.552 | +1233.686 [1148.636, 1318.736] | 8955.596 / 10548.022 | +1592.426 [1504.172, 1680.680] | +17.781%；0/6 |
| 3层16K，完整 | 8313.146 / 8374.308 | +61.162 [−33.835, 156.160] | 10247.377 / 10394.620 | +147.242 [51.529, 242.956] | +1.437%；1/6 |
| 36层16K，仅原始计时描述，末组资源未通过 | 8572.348 / 9779.338 | +1206.990；不作为完整合格六组统计 | 10560.315 / 12181.268 | +1620.953；不作为完整合格六组统计 | +15.349%；原始6组均更慢 |

最后一行保留全部已落盘六组，不删掉末组后另算一套“通过结果”，也不将本地复算冒称远程完整分析器产物。前五组资源检查通过；末组4个正式请求已完成，但其block没有资源通过凭据。三层16K的Decode区间跨零，不能声称稳定减速或加速；其完整请求区间仍为正。36层16K前五组Decode差额为+1071.442至+1302.053ms，至少没有看到扩大输入后突然回本的现象。

**阶段账本与完整计费。** 三个完整配置的fixed−Full增量分别为：3层4K Setup +67.339、Prefill +11.576、Decode +111.911、Finish +0.546ms；36层4K为+235.114、+119.147、+1233.686、+4.469ms；3层16K为+68.464、+17.162、+61.162、+0.459ms。各路径完整请求扣除四阶段之和，仍有约0.09—0.12ms请求内未分阶段间隔，保留不强分配。这些是阶段差额，不是Predictor/Mature/Host等模块的因果成本。普通O含请求Setup、Prefill、首次Graph、全部Decode和Finish；8份空缓存first-JIT、模型加载、预热、终态检查及回收均另有制品。含回收的完整配置差额仍为+213.285/+1603.135/+147.185ms。加入终态检查后3层16K均值可能反而更低（−228.997ms，区间跨零），因为Full读回/检查更多KV；这不是推理加速，不能替换普通请求结论。36层16K末组10.56秒检查也保留在该请求外账本及sequence wall中，没有计入Decode或隐去。

Decode总时间除以257后，前三配置平均每步差额为+0.435/+4.800/+0.238ms；该均值包含首次Graph等阶段工作，不是排除初始化后的稳态单步测量。此次只固定257步，未验证输出变长是否回本。扩大接管层数增加了已观测净负担；扩大输入至16K尚未兑现端到端收益，但本轮没有新Trace，不能据此把差额全部归因于CPU提交、Predictor、Mature、KV更新或某个Attention kernel。

**独立显存测量（Verified，MiB）。** 每完整配置每路径2次单独进程，一次预热后测量；同路径两次下表数值一致。allocated为模型与请求实际分配，pool为被接管层的物理KV池；两者不是同一口径。

| 配置 | 后端KV池 Full → fixed | KV池下降 | Decode结束总allocated Full → fixed | 总allocated下降 | 完整请求peak allocated Full → fixed |
|---|---:|---:|---:|---:|---:|
| 3层4K | 51.012 → 15.625 | 69.370% | 16245.387 → 16223.373 | 22.014 | 16677.880 → 16655.866 |
| 36层4K | 612.141 → 238.750 | 60.998% | 16246.466 → 16031.605 | 214.861 | 17239.831 → 17025.407 |
| 3层16K | 195.012 → 48.750 | 75.002% | 17973.387 → 17841.079 | 132.308 | 19804.068 → 19671.760 |
| 36层16K | 本轮独立测量未执行 | Unknown | 未测 | Unknown | 未测 |

fixed终态有效KV为11.898/197.074/45.015MiB，小于各自物理池，静态预留与元数据仍存在。总allocated下降小于KV池下降，不能将KV池百分比直接宣称模型显存下降。完整请求peak reserved的fixed−Full分别为+120、−562、+534MiB；分配器保留量没有随KV池统一下降，包含预热后的分配器状态。r31的36层16K功能制品不能填补本轮未测的普通显存结果。这里没有DRAM/L2流量、功耗或能耗测量。

**数值、生命周期与原件复核（Verified / Unknown）。** 对184次已有请求逐项重跑原`_validate_sample`离线检查，核对全部schedule、阶段账本、first-JIT引用、无逐步oracle、实际设备、KV所有权及回收：28016个跟踪对象均回收。没有新增数值差异类型。36层4K fixed的24次请求均保留相对原validate的第76个token分歧、174/257个token不同及181项终态字段差异；其他路径相对自身参考没有差异记录。远程CPU只读加载16个完整reset terminal与168个measurement logits文件，1432个Tensor有限；8组同路径reset彼此exact，且各自与r31 GPU4对应无oraclereset逐值一致，所有168个测量logits也与本轮对应路径reset一致。普通O未保存每次完整KV，不能声称已再次离线逐值核对所有O的KV；其完整终态差异账本由运行时请求后检查产生。

Full/fixed自由生成轨迹仍不同，四配置首次跨路径token分歧分别在3/3/30/9；数值记录继续不是质量等价或原validate门槛全部通过，具体差异根因仍Unknown。本轮没有新增模型数值失败导致的停止。

**制品与结论。** 远程原件保留在`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261210_expansion_perf_node01_r32/`。本地`analysis/experiments/co_design_kvzap_expansion_perf_node01_20261210_r32/received/`取回794份主要日志/JSON/XML等，共63014705字节；约9.037GB（十进制）的184个Tensor文件保留远端并已CPU读取核对。独立复算见同根`local_review.json`，Tensor复核见`local_tensor_review.json`；3个远程原`paired_analysis.json`未覆盖，末配置缺失文件明确保留。此次审查只更新本报告、项目总览和结果目录中的复核记录，未修改生产代码、资源门槛、提交Git、写Drive或启动新实验。

研究判断是：前三个完整配置确认容量收益与延迟收益分离；36层扩大接管后并未把注意力局部节省转成完整请求净收益，净Decode负担反而更明显。首批矩阵仍缺36层16K独立显存及正式收尾，末组资源失败也仍在。是否补齐、如何界定后续监视区间，应另行讨论；不在本次审查中改门槛或自动续跑。

### 22.17 r33仅补齐36层16K：沿用前五组，第六组及显存独立续跑（2026-12-10）

用户授权“单纯补齐36层／16K”。本轮不重跑其他配置，生产代码、数值差异记录策略及监视器逐字节复用r32；维持6秒资源观测间隔门槛、子进程全区间缺口拒绝和完整计费。只运行block 5（2次预热、Full/fixed各2次正式O），以及独立Full/fixed各2次memory（每进程1次预热、1次memory），合计14次新模型请求。r32的block 0—4、reset检查及first-JIT凭据明确继承；原block 5失败制品仍保留在r32，不覆盖或改判。

**部署与复查。** 独立根为`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261210_expansion_perf_node01_r33/`，本地对应`analysis/experiments/co_design_kvzap_expansion_perf_node01_20261210_r33/`。264文件代码归档与监视器使用r32原副本；旧结果目录仅以显式软链引用，Triton cache单独复制，所有新输出写入r33。`continuation.json`逐block标注r32/r33来源、旧失败组排除原因及验证/first-JIT来源；最终汇总仍由原分析器读取6组，其中20次正式O继承、4次新执行，不伪称新跑24次。源码与环境冻结检查、旧阶段资源通过凭据、原234项单元检查凭据在preflight核对；不重复启动新的模型验证。监视器24项检查沿用执行。

本地复查通过bash语法、7段嵌入Python AST、唯一block 5和memory 0/1调度、显式来源及源码/监视器相同性。生成脚本的嵌入块数量校验最初误写为8，已按实际7块核对修正，未涉及模型执行。首次rsync内容已到达但复制本地组属性遭远端拒绝，改用`-rt`后同步退出0；未修改远端权限或环境。远端再次通过脚本语法检查，准备好8个继承引用和2份独立编译缓存。

**启动（Verified）。** 两台服务器资源已查询；选择与r32相同的node01 GPU1，UUID `GPU-1e39b4bf-5d45-c1da-67ac-996f3c63d552`，A100 PCIe 40GB。最终启动前40310MiB空闲、0%利用率、无计算进程。18:27:14已在`kvzap:expansion-complete-1210-r33-gpu1`启动（@191/%191），独立`launch_receipt.json`记录来源。仍须待运行结束核对新请求制品、资源终态及续跑来源；不自动追加其他实验，不修改r32失败记录。

**单次启动核对：** monitor_unit与preflight已完成，正在`l36_c16384_block_5`；pane存活、没有退出码。监视器RUNNING，23样本/46查询、0gap、0查询失败。启动快照保存为`startup_observation.json`，此后等待结束，不继续轮询。

### 22.18 r33结果复核：36层16K补齐，首批四配置完成（2026-12-10）

**执行与监视（Verified）。** GPU1 r33于18:27:14—18:33:45执行，流水线exit=0。monitor_unit、preflight、第六组普通O、4个memory阶段、分析器、final_review共9个子进程全部退出0，每个阶段均有原严格资源检查通过凭据。24项监视器检查通过；234项CUDA等检查凭据继承r32，不冒称本轮再次运行。监视器正常STOPPED，196次采样/392次查询，0gap、0query failure、0sample attempt failure、0recovery；原始采样无外来或未解析GPU进程，没有resource_conflict。采样证据不保证绝对没有Host抖动或未采样干扰。本轮没有执行/资源异常停止，没有放宽6秒门槛。

**来源与完整性（Verified）。** 36层16K的6个配对block分别为r32 block 0—4、r33 block 5；每block每路径2个正式O，共Full/fixed各12次，全部在同一GPU1、同代码/环境。r33只新增4个正式O、4个独立memory、6个预热，共14次模型请求。reset检查、first-JIT及前五组各自预热/加载账本继承r32，独立memory全部来自r33。`continuation.json`与两级分析报告中的来源相同；远程实际8个继承软链逐个核对正确，生产快照264个文件逐字节匹配r32。原r32 block 5仍留在旧根，并保持资源失败；没有进入合并统计，未按时间或数值好坏删样本。新的block 5及memory目录均为r33实际新产物。

独立离线复算同时核对前三配置原件及新合并配置：首批四配置现有24个合格配对block、96次正式O、48次普通预热、16次独立memory及16次memory预热、16次reset检查，另有8份首次JIT账本，共200次纳入本次完整合同的请求。r32旧失败组额外产生的6次请求原始记录仍保留，不计入上述合格200次。r32原流水线exit1状态没有被改写，完成的是明确分来源的r32+r33首批矩阵，不是r32单次流水线全部成功。

**数值与生命周期（Verified / Unknown）。** 14次新请求及5个新sequence状态均为PASS，`numerical_differences=[]`，与各自原validate参考轨迹/终态的运行时检查无差异。复用原`_validate_sample`对四配置192个非first-JIT请求离线核对合同、无逐步oracle、冻结JIT计数、阶段计费、KV所有权及Reader/生命周期；30336个跟踪对象全部回收，其中r33新请求4060个。直接读取14个新保存logits：均有限，均逐值等于r32对应Full/fixed reset的logits。普通O未保存完整KV终态，因此完整KV一致性依据请求后运行时检查及差异账本，不能冒称本轮又离线读回了每次普通O完整KV。

36层16K合并的48次非first-JIT请求中，每路径24次均无自身参考差异且各自只有一条生成轨迹；Full和fixed两条路径仍在第9个生成token开始不同。36层4K旧fixed分歧继续按授权记录，未改判原验证通过。首批“完成”遵循数值差异记录后继续的合同，不等于四配置跨路径质量等价，也不证明旧差异一定来自库。

**36层16K普通O时间（ms）。** 下表按6个配对block的各自均值复算，与远程分析器逐字段一致。每路径12次请求、每请求257步；95%区间仍为原df=5 Student t，独立单位是block，不是token。

| 项目 | Full | fixed Sparse | fixed−Full | 配对95%区间 | Sparse更快组数 |
|---|---:|---:|---:|---:|---:|
| Setup | 12.942 | 247.174 | +234.232 | [227.699, 240.765] | 0/6 |
| Prefill | 1972.262 | 2141.178 | +168.915 | [140.409, 197.422] | 0/6 |
| Decode | 8627.401 | 9819.749 | +1192.348（+13.820%） | [1109.910, 1274.786] | 0/6 |
| Finish | 1.177 | 5.605 | +4.428 | [4.016, 4.841] | 0/6 |
| 完整请求 | 10613.913 | 12213.826 | +1599.913（+15.074%） | [1494.254, 1705.572] | 0/6 |
| 请求+回收 | 10799.864 | 12413.471 | +1613.607 | [1469.251, 1757.964] | 0/6 |

请求四阶段之和以外保留Full 0.130ms、fixed 0.120ms未分阶段间隔，不强分配。完整请求包含Setup、Prefill、首次Graph及全部Decode、Finish；模型加载、冷JIT、预热、终态检查和回收继续分别计费，未将其记作免费。

续跑来源需同时看：r32前五组平均Decode为8587.777/9788.031ms，r33新第六组为8825.521/9978.340ms；两条路径的绝对时间都升高。新组配对差仍为+1152.819ms，落在原前五组+1071.442至+1302.053ms范围内。新组完整请求为10807.353/12361.635ms，差+1554.282ms。统计使用组内Full/fixed配对，不拿旧Full与新fixed直接相减；6组区间仍有小样本与分批条件变化的限制。

Decode/257的均值为Full 33.570ms、Sparse 38.209ms，差+4.639ms/步；包括首次Graph，不能当作逐步稳态延迟或证明每一个token都更慢。本轮不含新的Trace，阶段差额不能直接分配给Predictor、Mature、Host或Attention。257步以外的长输出回本仍未验证。

**请求外检查不能冒充推理收益。** Full/fixed平均请求后终态检查为4876.196/1727.452ms，Sparse少3148.745ms；把终态检查与回收都相加后总计15676.060/14140.923ms，Sparse反而更短。这包含实验核验读取、比较、记录等工作，必须保留在实验完整账本，但不能拿来替代普通请求加速。普通完整请求仍慢1599.913ms，含回收仍慢1613.607ms。

**36层16K独立显存（Verified，MiB）。** Full、fixed各2次独立进程，均含各自预热；同路径两次下列值一致，memory请求未混入普通O时间均值。

| 指标 | Full | fixed Sparse | 减少 |
|---|---:|---:|---:|
| 被接管层物理KV池 | 2340.141 | 863.875 | 1476.266（63.084%） |
| 终态有效KV | 2340.141 | 822.086 | 1518.054 |
| Decode结束模型总allocated | 17974.466 | 16658.791 | 1315.675（7.320%） |
| 完整请求peak allocated | 21950.019 | 20634.343 | 1315.675（5.994%） |
| Decode结束reserved | 22010.000 | 19378.000 | 2632.000（11.958%） |
| 完整请求peak reserved | 23804.000 | 21178.000 | 2626.000（11.032%） |

allocated含模型、预测器、KV及运行状态等整体实际分配；后端KV池是其中一项，不能把63.084%写成模型总显存下降。fixed有效KV仍小于物理池，存在静态预留。reserved包含预热后的分配器保留状态，与allocated、物理KV池分开报告。峰值取本次请求的Prefill前后及Decode/Finish区间，排除随后的终态核验；`before_request`里的历史peak不计入新请求peak。此处没有测HBM/L2流量、功耗或能耗。

**首批四配置合并结果。** 正值表示fixed比同配置Full更慢；各配置都是完整36层模型，3/36表示接管层数。Full亦使用对应接管层数的全KV后端，不能把跨配置Full差额直接当作原生模型缩放规律。

| 配置 | 普通Decode变化 | 普通完整请求变化 | 完整请求更快组数 | Decode结束总allocated减少MiB | 正式O / 独立显存来源 |
|---|---:|---:|---:|---:|---|
| 3层4K | +1.357% | +2.209% | 0/6 | 22.014 | r32 / r32 |
| 36层4K | +14.455% | +17.781% | 0/6 | 214.861 | r32 / r32；旧数值差异保留 |
| 3层16K | +0.736% | +1.437% | 1/6 | 132.308 | r32 / r32 |
| 36层16K | +13.820% | +15.074% | 0/6 | 1315.675 | r32前五组+r33第六组 / r33 |

3层16K Decode区间仍跨零；四配置的完整请求配对均值差区间均为正。研究判断：扩大到36层16K使整体实际显存收益更明显，但当前执行组织仍有显著净Decode负担，完整请求没有获得净加速。这里已证明容量收益与延迟收益分离；差额的算子/Host因果归因仍Unknown，未测更多输入、输出长度或质量任务，不能据单一冻结工作负载推出普遍性能结论。

**制品与本次改动。** 远程r33根保持原样；本地`analysis/experiments/co_design_kvzap_expansion_perf_node01_20261210_r33/received/`已取回104份新日志/汇总/14份logits，共16949695字节，继承制品仍从r32对应位置读取。`local_review.json`保存独立复算、四配置来源和资源/数值检查；`local_tensor_review.json`记录真实保存logits和软链/源码核对。更新本报告与项目总览；未修改生产代码、门槛、依赖或旧失败制品，未启动新模型/性能实验，未提交Git或写Drive。

## 23. 36层Full与fixed Sparse的源码级工作账本（2026-12-10）

### 23.1 范围、结论与证据口径

本节记录本轮已完成的只读源码审计，随后按用户授权同步文档。项目源码基线为8b0b8e6；执行合同是r32/r33的Qwen3-8B、36层接管、BF16、官方KVzap MLP、阈值−4、W128、257步、backend-owned cache、fixed post original普通O。没有辅助评分stream、Predictor MLP Graph、缓存输出View、Trace或逐步验证oracle。本节不是新代码、优化或实验授权。

Verified：当前Full也是matched backend，使用固定QKV生产者、Attention接口observer、每层forward Hook、后端Graph和状态生命周期；不能把这些整体写成Sparse新增。Sparse主要减少有效历史KV消费范围和KV物理容量，未减少最新KV写入、当前QKV供给复制或主要模型计算。Sparse明确新增Predictor和成熟处理，但后端KV更新少一个自定义Kernel，计入Mature后两路显式自定义Triton执行次数相同。

必须区分三种计数：项目函数／算子调用、Graph内项目显式Triton执行、库内部真实CUDA Kernel。前两者可以按成功稳态路径统计；Linear、RMSNorm、FlashAttention内部的分派不能由模块/API次数一比一推出。数学MAC与逻辑payload不是设备耗时或HBM事务。相同模型操作与形状不等于Full/Sparse自由生成中相同的hidden/QKV数值。

模型主体调用结构在上次审计中核对了Transformers v5.0.0官方模型源码；本地.venv为5.2.0，未用它冒充实验版本，也未再次读取远端库原件。实际实验版本由保存合同记录，项目接管路径由当前源码确认。官方模型源码：https://github.com/huggingface/transformers/blob/v5.0.0/src/transformers/models/qwen3/modeling_qwen3.py 。

### 23.2 完整Decode调用流程

两路共同外层：上一轮logits在GPU上argmax→generated列表保存token Tensor引用→model(input_ids=token,past_key_values=...,use_cache=True,logits_to_keep=1)→Embedding、逻辑位置与mask准备、一次共享RoPE cos/sin→36个DecoderLayer→final RMSNorm→LM Head→返回logits。普通O没有逐token item/cpu读回或显式同步；phase在整段Decode末尾同步计时。源：tools/run_kvzap_single_path.py:1038、1216。

Full-KV每层实际流程（U1构图另见§23.5）：

```text
层输入Hidden，保存Residual
→ Input RMSNorm
→ Qwen3ProducerAdapter.forward：输入与call检查，临时安装cache.update观察包装
→ slots.begin_current：owner、call/post、capacity、Reader检查
→ Q Projection → view → Q Norm → transpose
→ K Projection → view → K Norm → transpose
→ V Projection：aten.linear.out写固定V出口
→ Q/K RoPE：结果写固定Q/K出口
→ publish_current：发布Host代次，不声称GPU已经完成
→ cache.update：只增加逻辑长度并返回当前K/V，无历史append
→ Attention observer → SingleFull.before_attention → execute_fixed
→ Graph Replay：fill_current → K append → V append → commit长度/位置 → Full FlashAttention
→ backend_attention输出身份/phase/布局/owner检查
→ transpose → reshape → contiguous → 原始o_proj
→ 清空借用输出标记，恢复cache.update
→ Full forward Hook：selected_post → SingleFull.post → context.publish_post/commit_post → producer.commit_post
→ Residual Add → Post-attention RMSNorm
→ FFN：gate_proj/激活、up_proj、逐元素乘、down_proj
→ Residual Add → 下一层
```

Sparse-KV每层实际流程：

```text
层输入Hidden，保存Residual
→ Input RMSNorm
→ 同一Qwen3ProducerAdapter.forward与slots.begin_current
→ 同样Q Projection/Q Norm、K Projection/K Norm、V linear.out、Q/K RoPE
→ 同样publish_current和cache.update逻辑长度维护
→ Attention observer → SingleSparse.before_attention
→ LivePair单路径包装：outputs字典、arm_order、execute闭包、_service/nullcontext
→ execute_fixed
→ Graph Replay：
    fill_current复制QKV，并消费前一步DROP生成KEEP
    → reuse_write：KEEP写尾槽；DROP覆盖成熟记录槽；更新原位置侧表/recent映射
    → reuse_publish：有效长度/当前位置
    → Paged Sparse FlashAttention
→ 同样输出身份/phase/布局/owner检查和原始视图处理
→ 原始o_proj → 清空借用标记并恢复cache.update
→ FixedSingleKVzapFrontend.forward_hook：
    _check_decode检查call/phase/owner/cursor/前驱post
    → Predictor MLP 4096→512→8，输入为本层self_attn入口的归一化Hidden
    → score transpose视图
    → 融合Mature/W128：读旧score、产生DROP、写当前score
    → cursor及post(t)标量状态发布
→ Residual Add → Post-attention RMSNorm → 同样FFN
→ Residual Add → 下一层
```

QK Norm的准确顺序是先完成Q及其Norm，再完成K及其Norm，随后V；并非全部QKV结束后再统一Norm。cache.update此处只是元数据层：Prefill后两路接管层原生历史引用均已释放，真正历史读写发生在后端Graph。原生DynamicCache对象仍服务逻辑位置与接口，不代表仍存在完整双历史Cache。

Predictor使用self_attn入口hidden，不依赖当前Attention输出；o_proj后提交评分是实现组织。post(t)仅由U(t+1)消费；U1没有前驱Decode DROP，fill_current用设备位置屏蔽其读取。当前模型、评分和Mature在同一owner stream按序排队，Host发布标量只说明工作已提交，不表示GPU完成或CPU在此等待。

源码定位：kvpress/research/sparse_kv_producer.py:14、34、50、216、231、786、835、955、988；tools/run_kvzap_single_path.py:482、530、578、1051、1099、1127、1144、1165；kvpress/research/sparse_kv_live.py:154、328。原始transpose/reshape/contiguous两路相同，固定布局允许别名，不能仅看到contiguous便计一次D2D复制。

### 23.3 逐项工作量：减少、增加与共同工作

| 工作 | Full-KV | fixed Sparse | 性质与证据边界 |
| --- | --- | --- | --- |
| 模型Projection | Q/K/V、o_proj、FFN共7次线性变换 | 相同模型操作与形状；另有Predictor | 必要共同工作；相同形状不代表自由生成中的Tensor数值相同 |
| QK Norm与RoPE | Q、K各一次；同一project_fixed | 相同 | 没有Sparse专属转换；Q Norm在K Projection之前执行 |
| 当前QKV供给 | Graph内fill_current复制12 KiB | 相同复制，另将前一步DROP转为KEEP | 共同接口负担；是逻辑复制payload，不是实测HBM流量 |
| 最新KV写入 | K/V分两次append | K/V合写至尾槽或成熟槽 | 两路均为4 KiB／层步；Sparse没有少写最新KV |
| 历史KV搬移 | 无 | 无 | 没有DROP后128行搬移、全历史gather或重排 |
| KV管理元数据 | 有效长度、当前位置 | 另有KEEP、129项recent映射、原位置侧表 | Sparse多元数据，但KV更新的显式Kernel少一个 |
| Attention消费 | 连续Full KV，无block table | Paged KV、固定block table、逐head有效长度 | 有效历史较短；真实Kernel效率、HBM/L2访问仍Unknown |
| 输出与o_proj | transpose、reshape、contiguous、原始o_proj | 相同original视图路径 | 固定布局可保持别名；不能把contiguous调用直接计为D2D复制 |
| Predictor | 无 | 4096→512→8；2次Linear＋1次GELU | 明确新增计算、分派和中间Tensor；未测单项耗时 |
| Mature/W128 | 无 | 一个融合Triton，8个head各更新一个分数位置 | 不扫描128项、不做窗口归约、不重算旧score |
| Hook与post | 有普通生命周期ACK和状态检查 | 有评分成熟与内联post发布 | 两路都有；Full的发布调用链部分更长 |
| Residual／Norm／FFN | 执行 | 相同模型工作 | Sparse后继提交前多经过前端Hook |
| 物理分配 | 按初始长度＋257一次预留 | 按各head初始保留数＋257、按256行页取整预留 | 都不是每步分配或释放KV；Sparse没有动态共享页池 |

当前KV写入两路均为8个KV head×128维×2字节×K/V＝4096 B／层步；全36层144 KiB。当前QKV供给两路均复制12288 B／层步，全36层432 KiB。复制payload分别对应源读取和目标写入，不能将一个payload误写成总HBM流量。Sparse槽更新另写每head一个int64原位置和一个int64 recent槽号，共128 B／层步，并有KEEP、length和position标量读写。

Full append直接写尾槽，不复制旧历史；Sparse DROP覆盖成熟槽，同样不搬移旧KV。Sparse Attention不读取position_pool或recent_slots，而读取pool、有效长度与block table；recent_slots由更新Kernel用于DROP定位。已RoPE、单query全窗口Attention不需要在读取前恢复历史顺序。页寻址、head长短不均与库调度对效率的影响仍Unknown。

存储收益沿用独立memory结果：36层4K物理池612.141→238.750 MiB、终态有效KV612.141→197.074 MiB；16K物理池2340.141→863.875 MiB、有效KV2340.141→822.086 MiB。终态字节比例不是257步累计读取比例。Sparse预留池不会随每次DROP返还分配器，当前没有动态共享页池。容量减少不直接证明HBM、Attention时间或普通请求加速。

源码定位：kvpress/research/sparse_kv_live_triton.py:13；sparse_kv_slot_reuse_triton.py:10；sparse_kv_graph.py:57；sparse_kv_slot_reuse.py:150；tools/run_kvzap_incremental_reference.py:36；sparse_kv_paged.py:125、580。

### 23.4 确定的调用次数、MAC与逻辑payload

| 源码级工作 | Full每层每步 | Sparse每层每步 | 36层×257步，除另述外不含构图预热 |
| --- | --- | --- | --- |
| 共同模型线性变换 | 7 | 7 | 各64,764次；模型LM Head另计 |
| Predictor Linear | 0 | 2 | Sparse新增18,504次 |
| Predictor GELU | 0 | 1 | Sparse新增9,252次 |
| Attention forward Hook | 1 | 1 | 各9,252次 |
| 后端Graph Replay | 1 | 1 | 各9,252次 |
| Graph内显式Triton执行 | 4 | 3 | Full 37,008次；Sparse 27,756次 |
| Graph外Mature Triton | 0 | 1 | Sparse新增9,252次 |
| 上述自定义Triton合计 | 4 | 4 | 两路各37,008次；每模型步各144次 |
| 捕获的FlashAttention计算 | 1段 | 1段 | 各9,252段；库内部Kernel数量不能由API次数确定 |

稳态CPU每层只有一次graph.replay调用；_device_step、fill、append、reuse_write与FlashAttention API是在构图时组织，随后由Graph重放。Graph内Full为fill＋K append＋V append＋commit四个显式Triton，Sparse为fill＋reuse_write＋reuse_publish三个，后者再加Graph外Mature一个。次数相同不等于代价相同；Mature仍增加独立Host提交，Predictor另有设备工作及分派。

共同模型每层有7次线性变换（Q/K/o_proj/FFN共6次模块调用＋V的aten.linear.out一次）、4次RMSNorm、2次Residual Add、2次Q/K RoPE应用。36层每步分别为252、144、72、72；模型外另有final RMSNorm与LM Head。它们是源码操作次数，不是底层Kernel计数。

Predictor是两个bias=True Linear，中间GELU；层内尺寸4096→512→8由既有配置/权重核对记录确认（本报告§22）。每层每步2,101,248 MAC，另有520个bias输出加法与512元素GELU；36层每步75,644,928 MAC，257步19,440,746,496 MAC。每层2,101,768参数，36层BF16容量151,327,296 B，约144.317 MiB。这是参数容量和数学工作量，不是每步实际HBM读取或耗时。to(device,dtype).eval()在初始化完成，没有每步迁移。Linear含bias也不能推出必有额外bias Kernel；临时Tensor不等于每次cudaMalloc。

融合Mature只有一个program、num_warps=1：每head读一个旧BF16 score、一个当前BF16 score；旧值转FP32后严格小于−4产生DROP；写mature_score旧值副本、新ring值及bool DROP。每次有效payload读32 B、写40 B，36层每步2592 B，257步666144 B；不扫描128项、不做归约、不重算旧score。score ring每层2048 B，mature_score16 B，drop8 B已计入producer槽，不能重复加。

普通O validate=False：无独立QKV重算、逐步score-ring oracle、全历史提取、native mask/ratio维护、动态score FIFO cat或逐步CUDA Event。fixed Decode已绕过通用DMS回调；通用DMS主要在Prefill使用。current_stream/current_device用于身份检查，不能直接解释为等待当前GPU工作完成。来源：producer.py:84、93、216、231；kvpress/presses/kvzap_press.py:33；producer_triton.py:13；producer.py:1017（独立QKV验证分支）。

### 23.5 首次Graph准备与请求外成本

每层U1得到真实QKV后才构图。Full保存K/V、lengths、position四个Tensor；Sparse再保存position_pool与recent_slots，共六个。之后owner同步、临时stream等待owner、三次真实后端设备步骤预热且各恢复一次、一次Capture、最终第四次恢复及同步，最后U1正式Replay。Full为4个clone＋16次restore copy_，Sparse为6个clone＋24次restore copy_；各有3次额外设备预热，不能把Capture的源码调用误当第四次额外Kernel执行。graph_setup_fill_kernel_count=4是构图调用口径，不等于额外实际执行4次。

上述准备每请求每层一次，计入Decode，不是每个token重复。Sparse Predictor加载归Setup，初始评分／Packing／缓存所有权交接归Prefill；Finish保留reader drain和终态post，核验／回收另有账本。不能把这些工作移出计费，也不能把核验所需的完整KV读取错误放入普通Decode稳态。来源：sparse_kv_streaming.py:95、212；sparse_kv_slot_reuse.py:161；sparse_kv_live.py:181；single_path.py:1038、1193、1245。

### 23.6 必要／潜在可避免／未知工作分类

| 分类 | 工作 | 审计判断与保留条件 |
| --- | --- | --- |
| 必要共同工作 | 模型Projection、Norm、FFN、最新KV写入 | 两路共同承担；不能只计入Sparse成本 |
| Sparse必要算法义务 | 提供后续score、W128成熟、最终KEEP/DROP及生效边界 | 保留选择语义时必须完成；提交位置、Kernel划分不是唯一形式 |
| 必要物理安全 | owner、call/phase、Reader、输出与DROP覆盖安全 | 必须保留安全条件；检查是否合并或前置要先证明不变性及异常路径 |
| 当前执行组织 | o_proj后提交Predictor，Hook返回后继续Residual／FFN | 当前score不依赖Attention输出；位置是实现选择，改变后的收益Unknown |
| Proposed：Sparse包装简化 | outputs字典、单路径arm_order、execute闭包、nullcontext | 多路研究框架复用留下的Host组织；算法不要求，无已测耗时或收益 |
| Proposed：共同包装简化 | 每层临时cache.update闭包、安装／恢复、空_begin/_end | 两路共同负担；需保持异常恢复、接口与诊断合同 |
| Proposed：共同供给组织 | 固定生产者槽→固定后端槽的12 KiB复制 | 可评估直接绑定；须证明地址、布局、Graph输入与跨Replay覆盖安全 |
| 核验用途，不能直接删除 | position_pool原位置侧表、mature_score旧分数副本 | 普通Attention不读，终态／失败核验使用；须保留不削弱验证的证据方式 |
| 当前复用所需 | 129项recent_slots映射 | DROP定位真实读取；不能与原位置侧表一起视为冗余 |
| 初始化实现负担 | 临时Paged对象、位置重构／重复上传、全池快照和恢复 | 可独立讨论；不是每步Decode义务，也不是全部持续差额的解释 |
| 有条件的可避免工作 | 固定结束长度后没有本请求Attention消费者的新score | 仅在明确终止及重新定义终态义务后可评估；不是当前可直接跳过的工作 |
| Unknown | FA内部Kernel、实际访存／资源竞争、各项关键路径耗时 | 源码不能分配微秒或毫秒；保留未归属差额 |

Host组织并不单向对Sparse更重。Sparse的SingleSparse.before_attention转入LivePair，普通O仍创建outputs字典、单路径arm_order调用、execute闭包及nullcontext；Full走较直接的service＋lambda。反过来Full的post链包含context.publish_post/commit_post及producer.commit_post，fixed Sparse已用_check_decode后内联发布替代通用包装。按成功稳态路径中项目源码的显式身份检查，Full每层current_stream检查5次，Sparse4次；显式current_device检查均2次。这不是包括PyTorch内部的完整API计数，也不能由次数推出Host净耗时。

position_pool侧表每步写原位置，普通FA／槽复用定位不读它，主要供终态身份核验；recent_slots映射则是DROP复用真正读取的状态。mature_score普通消费不读，但验证与失败现场保存使用。可以识别核验用途，却不能在保持当前证明能力的前提下直接删除。来源：live_comparison.py:391、422；single_path.py:526、578、263、1343；producer.py:800、820；sparse_kv_paged.py:580。

一个有界请求发现（Verified关系／Proposed处理）：当前s_t→post(t+128)→U(t+129)。对于U1—U257，Decode score的t=1…128可能影响本请求后续Attention；t=129…257共129次／层、全36层4644次Predictor没有本请求内的Attention消费者，最后post257也没有U258。

这不等于4644次调用已允许跳过或其费用已经可回收。当前合同仍要求完整score_ring终态、257次成熟／post计数及最后ready状态；可继续生成与已知固定终止不是同一条件。即使新score没有本请求消费者，Mature仍可能需要消费更早旧score，不能整段一起删除。只有先明确终止语义、未来续跑需求和终态保存义务，才能评估改变；本轮不改变合同或实现。

### 23.7 与普通O结果的关系：结构一致，不作毫秒分摊

| 36层配置 | Full Decode（ms） | fixed Decode（ms） | fixed−Full（ms） |
| --- | --- | --- | --- |
| 4K | 8534.866 | 9768.552 | +1233.686 |
| 16K | 8627.401 | 9819.749 | +1192.348 |

上述仍是已有普通O结果，不是源码审计新测量。4K→16K没有改变36层每步Predictor、Mature、当前KV写入和主要Host入口次数；主要变化在历史Attention范围。Full Decode增加92.535 ms，Sparse增加51.197 ms，净差仅缩小41.338 ms。跨配置均值受不同自由生成轨迹与运行时段影响，只作描述，不是严格隔离的长度因果实验。

当前成本结构假设：更短的历史Attention消费与新增Predictor、Graph外成熟提交、部分Host包装及Paged访问效率共同决定净结果。源码支持这些工作存在及其位置，不能直接分配1233.686／1192.348 ms，也不能断言“全是CPU”“Mature计算量大”“Sparse更多KV更新Kernel”“每层Attention均已加速”。无法分配的差额继续保留为Unknown。

Proposed仅供讨论：本次先形成代码级工作账本，不自动选择优化机制、扩大矩阵或补Trace。必要算法义务、可改变的软件组织、核验用途与潜在硬件贡献继续分开判断；用户与GPT讨论后再决定下一步。原普通O、失败记录、数值差异记录政策和完整计费均保持原样。

### 23.8 事实主档、同步位置与本轮范围

普通O与显存原件：analysis/experiments/co_design_kvzap_expansion_perf_node01_20261210_r32/、co_design_kvzap_expansion_perf_node01_20261210_r33/；重点r33 local_review.json与received/l36_c16384/paired_analysis.json，续跑来源见本报告§22.18。36层16K为r32前五组＋r33第六组，旧被拒绝组未改判；数值差异仍按授权记录，不据功能完成宣称跨路径质量等价。

本节完整流程、工作量表、分类和证据边界同步至Drive《KVZap 系统层面研究收敛与 Codex 下一步工作说明（2026-12-01）》§19，并在《KVZap Phase 2：研究规划、阶段进展与待讨论问题（2026-11-17）》第三十四节记录摘要。同步更新本地项目总览入口。仅修改研究文档，未改代码、环境或实验合同，未运行测试／Trace／GPU任务，未提交或push本轮文档改动。

## 24. Attention表示对照：修订方案与Phase A合同（2026-12-11）

### 24.1 研究问题、阶段与授权

持续Decode尚无净收益，源码已能列出工作，但不能分摊约1.2秒差额。本轮先分离Attention收益端的表示与消费实现，不预设Paged、Predictor或Mature为主要根因。用户已授权记录方案、实现并复审Phase A、本地必要检查、在空闲同型号A100上通过tmux kvzap启动真实CUDA正确性验证；未授权进入性能实验、补采完整模型或改生产路径。

统一阶段：A为r9历史快照的数据/接口/CUDA正确性；B为同快照消费及必要转换的联合链成本；C为当前36层4K/16K代表快照复验；D为完整模型普通O。后三阶段仅为Proposed，不自动执行。Event包围的消费区间含主Kernel和combine，却不能自动给出各Kernel独立耗时；实际分派/CTA需独立活动证据，否则保留Unknown。Gather加Attention必须测联合链，不能把孤立时间简单相加；热/较冷缓存条件、表示准备和完整生命周期各自记账。

### 24.2 四路定义及可比较范围

| 路径 | 表示与接口 | 明确边界 |
| --- | --- | --- |
| A1 Full-Contiguous | 同份快照的Q、完整历史，with_kvcache连续缓存 | 局部Full消费参照，不是独立Full生成轨迹；输出不与Sparse强求相同 |
| A2 Sparse-Compact | 按原物理行序将有效KV打包，varlen入口 | 新Storage；Packing、元数据及空间必须计费，不称零复制 |
| A3 Sparse-Paged | 原物理页池和block table，with_kvcache | 当前消费基线，保持默认num_splits=0 |
| A4 Sparse-Segmented | 同一原页池Storage的展平别名，varlen＋cu_seqlens_k＋seqused_k | head间仍有预留间隔；零复制分段连续不是紧凑Packing |

A2/A4统一低层varlen接口、有效长度、Q/KV数值及顺序、dtype、scale、GQA和容量上界，避免同时改变split启发式。A4/A3只能称接口＋寻址＋执行路径对照；新四路没有原Paged Varlen桥接，后续如需隔离接口影响再单独讨论，不增设第五路。当前Paged强制Split-KV，Full显式num_splits=1可能切换标准Kernel，故本轮不调split参数或改变Kernel。

### 24.3 r9快照来源与证据范围

使用algorithm_new项目analysis/experiments/phase2/20261203_triggered_capture_node01_r9/fixed_control下diagnostic.json和diagnostic_snapshots.pt。原状态CONTROL_UNMATCHED、三层接管、自然生成诊断永久保留；Layer0/U182、Layer17/U182、Layer35/U181分别报告，不平均/相加外推36层或16K。只读审查已在CPU上核对24个head有效KV与同份raw_history按位置逐值一致，页映射连续、Q与slot一致、有效Tensor有限；这不是CUDA消费已通过。

Phase A只加载已存Tensor，不加载模型、不使用未来KEEP/QKV驱动模型、不修改历史原件。独立结果目录保存来源、输入形状/stride/storage offset、逐head有效长度/容量、物理起点/位置语义、实际设备身份、安装版本、四路构造及验收结果。跨卡来源显式记录；只允许同型号A100 PCIe 40GB。不存在同卡要求的旧r27失败重放不套用到本次机制pilot。

### 24.4 Phase A验收与失败合同

先核对原快照完整性、每层真实call/phase、Q/GQA对应关系、原位置唯一且合法、pool有效KV与raw_history精确对应、table/row base/容量一致。未用padding可以非finite，不将其当有效KV。A4的K/V必须与A3共享Storage和真实起点；A2必须是有效行紧凑副本，保持物理行顺序，不静默排序。全部路径只读KV，执行前后KV与元数据不变；Graph Replay重复读取当前固定输入，不能由一次CPU构造或首次输出代替真实CUDA验证。

复用既有FP32参考、舍入BF16参考及BF16 PyTorch基线，保留原e_FA <= 2*e_PT误差合同，不新增epsilon或放宽阈值。A1对完整KV参考；A2/A3/A4对同一Sparse集合参考；不同Kernel非bitwise相同不自动失败。有限数值超限仍完整记录并保留现场，不能标记Phase A通过或进入B；不更改既有完整模型“记录差异继续”的历史政策。本轮硬性身份/布局/非finite/执行/资源错误立即停止，保留完整失败原件。原r9输出作追溯对照，不把CONTROL_UNMATCHED全请求升级为通过。

检查分段padding扰动不改变合法输出、有效行写入在后续Replay可见、输入不被消费修改以及无意外KV别名/副本；这些证明数据消费合同，不单凭输出稳定宣称物理HBM从未读取padding。输出、LSE和split工作区不是KV副本，分开登记。CUDA可用性和内存检查仅用于正确性，不输出性能收益或新HBM结论。

### 24.5 当前实施状态

已新增tools/run_kvzap_attention_layout_validation.py及tests/test_kvzap_attention_layout_validation.py，复用sparse_kv_attention的独立参考与原数值验收函数，没有修改生产Attention、Graph或稀疏选择逻辑。每份历史层快照构造A1—A4，每路保存eager、两次相同Graph Replay、padding扰动Replay、有效V行修改Replay及恢复Replay，共12组合、72输出检查。A4显式登记与A3共享Storage、别名构造零KV复制；A2登记新增Storage和Packing复制字节。GPU上传后的Q/KV及元数据逐值回读核对，输入只读检查使用bytewise比较以保留原padding的NaN位型。旧r9输出仅记录追溯差异及原数值检查，不作为跨实现相等门槛。

代码完成后进行了独立二审，修正了GPU输入身份回读、保存参考与验收统计的关联、接口初始化失败状态等问题。启动脚本不再把snapshot_bytes（Tensor payload为647534424 B）误当作.pt文件大小（647580027 B）。复用r33原样资源监视器，新增运行期异常停止本任务子进程组的处理，保留原6秒观测缺口门槛及阶段结束后的新采样覆盖检查，不停止其他用户进程。

本地24项CPU合同测试、24项监视器测试通过，Python AST、9个启动器内嵌Python块、bash语法及diff检查通过；本地实际r9元数据合同也通过。无本地r9二进制原件，未在本地执行CUDA，因此这些检查不等于真实快照或CUDA通过。源码审查未发现剩余启动阻断；此时真实输入、private varlen及Graph尚待远端验收，随后完成结果见§24.7。冻结基线8b0b8e6与原有文档改动保留，未提交或push本轮改动。

### 24.6 r34启动凭据与结果边界

2026-12-11 11:38:24（北京时间）在algorithm_new/node01的GPU4启动Phase A；型号NVIDIA A100-PCIE-40GB、UUID GPU-e8df4311-a158-0d38-d2de-0c096b18fd47。启动前无该卡计算进程、利用率0%、空闲显存40310 MiB；该卡也是r9来源卡，本次不是异卡验证。另检查了algorithm资源，其可用卡型号为SXM，未用于本轮。

tmux窗口kvzap:attention-layout-1211-r34-gpu4（@192，%192）。远端独立目录/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261211_attention_layout_node01_r34；本地启动器及凭据目录analysis/experiments/co_design_kvzap_attention_layout_node01_20261211_r34/。运行使用独立code/快照、现有kvpress环境和原r9输入，未覆盖服务器生产代码、旧结果或环境。只安排监视器检查、环境/输入预检、CPU合同测试和真实CUDA Phase A；没有模型、Profiler或性能阶段。首次启动检查时该短验证已完成，随后取回输出制品并独立复核，结果见§24.7。未进入B/C/D。

### 24.7 r34完成与制品复核：Phase A通过，不作性能结论

Verified：11:39:14正常结束，五阶段child均退出0且分别具有严格资源gate。远端CPU合同24项、监视器24项通过；监视器正常STOPPED，25个样本、50次查询全部首次成功，无gap、查询失败或采样外来进程。各阶段结束后的新样本覆盖已逐项核对；Phase A由sample15前置、16—21内部、22后置覆盖。两秒采样不能排除未采样干扰。复制时远端文件mtime略领先本机，复核仅使用远端同机perf_ns，不混合两机时间基准。

已取回72份实际输出/参考制品（288个Tensor），在本地CPU逐项复算全局及每head误差指标，72份输出均满足原全局e_FA <= 2*e_PT，未放宽门槛。12组合的重复Graph、padding扰动及恢复输出均逐bit一致；有效V行变更均改变独立参考和实际Replay输出，并在恢复后回到原结果。GPU上传身份、A2复制与A4共享Storage检查全部通过；A3三份原始输出也与r9保存值逐bit一致，后者仅为追溯，不改变旧CONTROL_UNMATCHED状态。

| 历史快照 | A1 e_FA / 允许值 | A2、A3、A4各自e_FA / 允许值 | A2实际Packing复制字节 |
| --- | --- | --- | --- |
| Layer0 / U182 | 0.000244140625 / 0.0029296875 | 0.00048828125 / 0.0029296875 | 1,318,912 B |
| Layer17 / U182 | 0.0078125 / 0.046875 | 0.0078125 / 0.046875 | 10,178,048 B |
| Layer35 / U181 | 0.03125 / 0.15625 | 0.03125 / 0.1875 | 797,696 B |

表中是原始输入eager及首个Graph Replay的误差，两者本轮一致；其余变更/恢复检查独立保留在制品中。A1使用完整KV参考，不能与Sparse强求同输出。A4的零复制只指从已上传A3页池构造Segmented别名，不包含源H2D、元数据、输出/LSE/库工作区，也不意味着整个验证程序没有参考/证据副本。

制品位置：本地received/保存输出、参考、摘要及运行/监视记录，共3,672,599 B；local_review.json记录独立复核。远端完整r34目录共281,884,377 B，含3份source_inputs、12份consumer_inputs和12份mutation_inputs；这些大输入原件仍在远端，均逐项确认存在且非空。原r9的647,580,027 B快照继续原地保留，没有覆盖或删除。

结论边界：Verified为这三份历史快照上A1—A4构造、KV身份、零复制Segmented接口与真实CUDA Replay正确性。消费时间、Gather联合链成本、实际HBM流量、当前36层代表性及完整Decode收益仍为Unknown。Phase B/C/D仍是Proposed；本轮到Phase A结束，没有自动追加性能实验。

## 25. Attention表示对照Phase B：消费与Packing联合链（2026-12-11）

### 25.1 本轮授权与冻结比较对象

用户在r34 Phase A通过后授权Phase B实现、复审、本地必要检查和空闲同型号A100上的tmux kvzap运行；未授权当前36层重新采集或完整模型实验。继续复用r9 Layer0/U182、Layer17/U182、Layer35/U181三份独立快照，不合并外推模型。A1—A4定义、KV身份、数值门槛、GQA、默认num_splits=0及Sparse容量上界保持§24不变。新选中GPU先完整执行一次同卡Phase A，只有通过才进入B；保留原资源监视和失败原件。

本轮六个操作为A1/A2/A3/A4 Attention消费、A2 Packing、A2 Packing＋Attention联合链。全部以固定地址、同stream CUDA Graph运行；每次完整Attention Replay包括库内部主Kernel及Combine。Packing复用当前每head有效连续前缀，预绑定视图后以torch.cat(..., out=预分配K/V)复制，联合链在同一Graph内顺序执行两次cat及Attention，实际测量联合链，不相加孤立均值。

### 25.2 普通O、Event及缓存条件

每层独立执行warm与cache_sweep两种条件。warm重复使用同一快照；cache_sweep每次操作前写入统一128 MiB独立缓冲，只称缓存扰动条件，不宣称完全清空L2或代表真实Decode HBM读取。六操作按固定随机seed的基序及六轮轮转交错，保留每批顺序；同一进程六个block，每批128次Replay。它们是同进程配对重复，不称六个独立进程。

普通O批量wall不插任何计时Event：批前排空，计时包含128次提交及批末完成同步；cache_sweep的O还包含每次扰动及其提交，不能减去估算扰动后冒充Attention单独wall。独立E批次在warm使用外侧Events包住全部Replay；cache_sweep逐次在扰动后记录start、执行Replay、记录end，整批末才同步并读取事件。E排除扰动设备区间，但保留可能的提交间隙；不能将Event跨度等同于纯Kernel busy time，也不把E中的wall替代普通O。

主O/E后执行极小独立分派诊断，每层每操作只观察三次Replay，不使用Nsight Compute；记录实际Kernel名称、可见grid/CTA和主/Combine活动。Graph API或GPU annotation不计为Kernel。若Graph内部活动不可见、Combine可能丢失或CTA字段缺失，明确Unknown，不以main-only冒充完整消费。诊断活动之和不与普通O/Event简单相加；诊断后另做六block无Profiler的O确认。主O/E与确认合计每层216批、三层648批，不包含验证、预热或诊断。

### 25.3 转换、生命周期与证据边界

计时前污染A2目标并重新Packing，修改源页池有效V后重放Packing/联合链，核对真实复制、新值可见及恢复；计时前后保留原数值与只读检查。Setup、元数据/视图绑定、分配、初次调用、预热、构图和收尾另有账本；首次操作调用可能包含库加载/执行，不称纯JIT，布局准备已可能调用cat，CUDA/driver缓存不清空。A2复制payload为512×sum(lengths) B，逻辑读写为其两倍，不是实测HBM流量。

固定快照的预绑定视图、有效长度及预分配Graph只证明该固定形状的机制成本。实际Decode长度变化后如何更新元数据、复用或重建Graph及其费用仍为Unknown，不能直接当作可部署方案或免费转换。保留各head有效长度/容量及长度分布，不以三层均值替代；输出、LSE、库工作区和验证副本与KV表示分开描述。Phase C/D仍为Proposed，本轮不执行。

### 25.4 实施与启动状态

新增tools/run_kvzap_attention_layout_benchmark.py、tools/analyze_kvzap_attention_layout_dispatch.py及各自CPU测试；复用Phase A数据/参考/验收，不修改生产后端或Phase A实现。独立二审修正：后置数值核验直接读取timed阶段保留输出，不先Replay覆盖；独立Packing和联合链分别验证新源与污染目标；补齐A2/A4同block对照；split main已捕获但Combine缺失时，诊断不提供main＋combine时间并保留Unknown。每层36统计单元、42组配对；六同进程block仅报告配对差值与重复性，不作独立进程或显著性宣称。

本地新增17项benchmark测试、15项dispatch解析测试通过；原样资源监视器24项测试及8个启动器验收/故障场景通过，Python AST、bash、9个内嵌Python块及diff检查通过。启动器强制核对同卡Phase A、648批次及独立samples.jsonl、51条原数值检查、动态Packing、33条阶段账本、诊断原件与资源gate。CUDA及性能结果须由远端运行验证；本地未运行GPU。

run_wall_us覆盖run()入口至终态摘要准备，Python启动/import及末尾写出/退出由launcher child_exits的完整进程区间补充。阶段账本与per-op子账本存在嵌套，不能相加重复计费；未分配的序列化/交接等间隙保留残差。固定快照准备中已经执行过cat等算子，首次操作字段明确为first_operation_call_after_layout_setup，不冒充全新JIT。

2026-12-11 12:26:14（北京时间）在algorithm_new/node01的GPU4启动r35，仍为NVIDIA A100-PCIE-40GB、UUID GPU-e8df4311-a158-0d38-d2de-0c096b18fd47，与r9及r34同卡。两台服务器均已检查；启动前该卡无计算PID、利用率0%、空闲40310 MiB，algorithm空闲SXM型号未用于本轮。tmux窗口kvzap:attention-layout-perf-1211-r35-gpu4（@193，%193）。

远端新独立根为/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261211_attention_layout_perf_node01_r35，代码位于其code/；本地启动器/部署/启动凭据在analysis/experiments/co_design_kvzap_attention_layout_perf_node01_20261211_r35/。沿用既有独立环境，未覆盖共享生产代码、旧实验或r9原件。流水线仅为前置检查→新同卡Phase A→Phase B及最终制品验收，不自动扩展完整模型。首次启动检查时短任务已结束，随后取回关键制品核对，见§25.5—25.7；未提交或push本轮改动。

### 25.5 r35执行、数值与制品完整性

Verified：2026-12-11 12:27:24正常结束，六个child及各自严格资源gate完整且均退出0；各结束gate均由child结束后开始的新采样覆盖。监视器STOPPED，35个连续样本、70次首次查询，0gap/查询失败/采样外来进程；Phase B由sample22前置、23—31内部、32后置覆盖。56项工具CPU测试、24项监视器测试通过。两秒采样仍不能排除未采样干扰。

新同卡Phase A的12组合/72输出通过，Phase B的648批次、51条数值检查和33条阶段账本齐全。已取回123份实际输出/参考（492个Tensor）逐项复算原全局数值门槛与每head误差指标，均通过；其中30条after_primary/after_confirmation直接对应计时保留输出，没有额外Replay覆盖。动态Packing、源变更、污染目标、参考变化与恢复均通过。

逐批samples.jsonl与summary一致，独立复算108个统计cell及126个配对摘要一致。18份原始dispatch trace覆盖54次诊断Replay，实际126个Kernel＝45个SplitKV main＋45个Combine＋36个cat；每次Attention都有main和Combine，每次Packing有两次cat，联合链有两次cat后接main和Combine。保留一条“仅保存当前Profiler cycle”的提示；每个文件对应一个profile context及三次Replay，未见overflow/dropped警告。工具没有独立丢记录计数器，不能据此宣称绝无活动丢失。

本地received/保留输出/参考、逐批计时、18份Trace及运行/监视记录，共8,257,316 B；local_review.json登记独立复核。完整源/消费者及变更输入原件继续保留在远端r35，r9和r34不变。

### 25.6 普通O与Event结果：Paged在本轮快照上仍占优

以下每格为warm条件的“主O / 复核O / E”均值，单位µs/Replay。O包括Host提交及批末完成同步，E为单独批次的设备事件跨度；它们不是同一条样本，也不作相加。

| 操作 | Layer0 / U182 | Layer17 / U182 | Layer35 / U181 |
| --- | --- | --- | --- |
| A1 Full | 25.893 / 23.566 / 25.863 | 23.504 / 23.478 / 23.453 | 23.692 / 23.684 / 23.652 |
| A2 Compact | 16.869 / 15.608 / 16.839 | 19.787 / 19.778 / 19.753 | 13.958 / 13.953 / 13.946 |
| A3 Paged | 15.444 / 14.318 / 15.421 | 18.694 / 18.690 / 18.662 | 12.982 / 12.985 / 12.952 |
| A4 Segmented | 16.689 / 15.362 / 16.663 | 19.414 / 19.406 / 19.380 | 13.991 / 13.993 / 13.968 |
| A2 Packing | 6.410 / 7.019 / 6.372 | 10.806 / 10.807 / 10.780 | 6.998 / 6.930 / 6.848 |
| A2 Packing＋Attention | 22.071 / 19.752 / 22.043 | 28.461 / 28.456 / 28.426 | 17.741 / 17.746 / 17.710 |

三层的A2、A4及联合链相对A3，在主O、复核O与E中均为0/6组更快，方向一致。A3在这些快照上低于Full，消费节省存在；Compact/Segmented没有胜过当前Paged，逐次重新Packing增加的联合链费用也未回本。联合链为直接测量，不能以表中Packing与A2均值相加替代。Layer0主O到复核O的绝对水平发生漂移，两套数据同时保留，不以复核覆盖主O，也不将漂移强行归因于Host或GPU时钟。

缓存扰动后的E均值如下，单位µs/Replay；每次128 MiB扰动位于Event起点之前，所以表中排除了扰动设备区间。对应普通O包含扰动及提交，完整数据保留于samples，不能拿两者差值当作纯flush成本。

| 快照 | A1 | A2 | A3 | A4 | Packing | 联合链 |
| --- | --- | --- | --- | --- | --- | --- |
| Layer0 / U182 | 36.527 | 18.677 | 17.744 | 18.789 | 10.339 | 26.933 |
| Layer17 / U182 | 38.105 | 30.708 | 30.172 | 31.012 | 24.607 | 41.451 |
| Layer35 / U181 | 38.285 | 18.747 | 17.885 | 18.962 | 11.770 | 23.219 |

### 25.7 分派证据与研究判断边界

实际诊断中A1三层主Kernel的grid均为(1,18,8)，144 CTA；A2/A3/A4及联合链分别为Layer0 (1,12,8)、Layer17 (1,15,8)、Layer35 (1,6,8)，即96/120/48 CTA。所有Attention路径本轮均为SplitKV主Kernel加Combine，Combine grid为(8,1,1)。同一Sparse快照的CTA相同不意味着模板/寻址/接口完全相同；A3/A4仍是接口与执行路径对照，不能据此计算纯分页寻址成本。各Kernel的诊断duration与名称保存在dispatch原件，不能用Profiler活动和替代普通O/Event。

Verified：这三份历史快照上的Attention消费节省可见，当前Paged比所测Compact/Segmented及Packing联合链更快；本轮没有得到替换Paged的性能依据。Inference：当前约1.2秒完整Decode差额不宜优先归结为“Paged必然吃掉了KV裁剪收益”，但本轮未测Predictor、Mature、模型其余计算及动态交接，不能把差额分配给它们。

Unknown：当前36层4K/16K的代表性、真实模型中的缓存/资源竞争、动态长度的元数据和Graph生命周期费用、实际HBM流量及端到端关键路径收益。Phase C/D需要另行讨论和授权，本轮没有追加采集、优化或完整模型实验。

## 26. Attention表示对照Phase C：当前36层共同采样（2026-12-11）

### 26.1 授权、采样点与研究范围

用户授权把Phase C扩展为当前全部36层、4096/16384输入、少量共同Decode时刻，完成快照采集、A1—A4正确性、Attention及Packing联合链测量；实现后复审、本地必要检查并在空闲同型号A100 PCIe 40GB的tmux kvzap中启动。**未授权Phase D，未修改生产算法、评分调度、存储表示或Graph边界。** 本节先登记冻结方案，执行状态另记，不能将方案视为完成。

采样点固定为**U1、U130、U257**，两种输入均覆盖layer 0—35，每个配置108份、合计216份快照。U1覆盖首步Decode；W128下Decode评分s1在post129成熟、于U130消费，故U130覆盖首次消费Decode来源成熟结果；U257覆盖本请求末步。各点均在本层实际Attention完成、o_proj和当前post之前采集，使用已消费post(t−1)的当前KV。共同call不是各层物理同时发生，不能拼成同一时刻的全模型瞬时状态。只采三个固定步，不据此声称覆盖257步的时间平均。

模型使用当前r32/r33相同的Qwen3-8B、BF16、官方KVzap MLP、阈值−4、W128、fixed post original、36层backend-owned Cache及257步输出。4K/16K使用各自冻结输入前缀；每配置自然生成自己的轨迹，不注入未来KEEP/QKV，不要求Full和Sparse输出相同。A1使用该Sparse轨迹同Q的完整历史参考，A2/A3/A4使用完全相同的有效Sparse KV及原物理顺序。

### 26.2 采集、验收及计费合同

采集复用真实模型路径与独立raw历史，仅在预定层/步保存实际Q、当前KV、完整raw历史、Paged池、原位置、block table、有效长度、槽及实际Attention输出。逐快照保存CPU原件，避免在GPU累积216份副本；派生消费者输入由源和确定性转换重建，避免重复落盘多套大KV。源文件、生命周期状态、GPU身份、数学设置、生成轨迹及观测开销可追溯。采集属于扰动诊断，不将其请求wall当作普通O完整模型性能。

完整模型采集沿用既有数值差异记录政策：保存差异，不把差异记录改判数值PASS；硬性身份、生命周期、nonfinite、执行和资源异常仍停止。独立A1—A4消费验收继续严格使用原e_FA≤2×e_PT，无新增epsilon。两配置的全部局部A验收通过后才进入B型测量；任何局部数值拒绝保留现场并停止，不因历史完整模型记录策略而放宽。

测量复用Phase B：六操作A1/A2/A3/A4、Packing、Packing＋Attention联合Graph；六轮平衡次序、每批128次Replay，warm及128MiB cache_sweep，普通无Profiler O与独立Event分开，小规模独立Kernel分派诊断后再做O确认。每次Attention包含main与Combine，联合链直接测量；保持默认split，不把孤立Packing与Attention时间相加。逐head长度、容量、布局及源位置保留，实际HBM流量与真实模型资源竞争仍Unknown。

模型加载、初始化、首次调用/JIT与构图、采集/保存、验证、布局/元数据/分配、预热、普通O、Event、诊断、复核与收尾均计费。请求/进程总区间保留未归属残差，嵌套子账本不相加。来源固定快照的重复消费结果按context/call/layer分别报告；各层孤立时间之和不是完整Decode关键路径节省，也不能将差额直接归因Predictor/Mature。

### 26.3 实施状态

方案已冻结，代码实现和独立复审完成。新增`tools/run_kvzap_attention_layout_capture.py`及对应CPU测试；通过诊断进程内的临时包装复用原`SingleSparse.before_attention`，异常时恢复原方法，没有修改生产代码。A/B工具新增当前快照schema和逐份懒加载，r9默认输入仍兼容；每快照明确context/call/layer和源引用。A4继续与A3共享KV Storage，A2仍显式计费复制；保存变更行和输出/独立参考，不重复持久化每路完整KV。扩大样本后，平时仅更新当前快照摘要、完成快照/异常/终态时写总摘要，避免每小阶段重写全部累计样本。全部逐批原始记录仍实时保存。

当前源A验收在首个失败快照完成四路证据后以NUMERICAL_FAILURE退出，保留原阈值和实际完成数量；两份完整A通过后才启动B。采集与消费者交叉审查覆盖post版本、GPU输出覆盖边界、独立选择oracle、加载/释放和失败证据；修正了r9账本兼容性及源数值记录转引。每配置A为432组合/2592输出检查，B为23328批/1836输出检查；只有实际完成后才能按这些数量验收。

本地联合80项CPU合同测试全部通过，无skip；24项原样监视器故障测试、合成完整216快照验收及8类故障拒绝（共9项）通过。8个相关Python文件、启动器9个内嵌Python块、bash语法及diff检查通过。**本地未运行CUDA或模型，真实验收仍待远端。**

复用原资源监视与6秒观测缺口门槛，使用新的独立结果根，同一张实际选定GPU完成本轮采集、验证和测量；阶段结束必须由结束后开始的新采样覆盖。预检要求40GiB可用磁盘和64GiB可用Host内存。216份源raw KV约8.54GiB，按完全不DROP计算，含Paged池/位置等的保守源数据预算约17.54GiB，非实测磁盘或显存。模型差异原件、终态、输出参考和诊断另有余量。原r9/r34/r35和所有已有工作树修改保留，未提交或push。

### 26.4 r36部署与启动凭据

**LAUNCHED_NOT_COMPLETED。** 2026-12-11 13:04:48（北京时间）在algorithm_new/node01 GPU1启动，型号NVIDIA A100-PCIE-40GB，UUID `GPU-1e39b4bf-5d45-c1da-67ac-996f3c63d552`。两台服务器均已检查：node01 GPU1启动前无计算进程、利用率0%、空闲40310MiB；GPU4被其他任务占用，未干预。algorithm空闲卡为SXM且项目盘余量约2.76GiB，不符合本轮型号和存储条件。node01项目盘可用约4.58TiB，Host MemAvailable约686GiB。r36与r35的GPU4不同，来源明确登记；r36内部采集/A/B固定在同一GPU1，不混合异卡样本。

tmux窗口`kvzap:attention-layout-current-1211-r36-gpu1`（@194，%194）。远端独立根`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261211_attention_layout_current_node01_r36`，执行源码在`code/`；本地凭据根`analysis/experiments/co_design_kvzap_attention_layout_current_node01_20261211_r36/`。248个源码/项目文件冻结上传，沿用现有独立环境，未覆盖共享生产代码或旧结果。模型、Predictor和请求路径继续使用既有冻结输入。

流水线为monitor检查→环境/输入预检→CPU合同检查→4K采集→16K采集→4K严格A→16K严格A→4K消费B→16K消费B→制品验收；没有Phase D、完整模型普通O对照或新优化。首次启动检查时monitor测试已完成、预检进行中；监视器RUNNING，10样本/20查询，0gap/查询失败，未记录资源冲突。该启动观察不等于模型、数值、性能或终态监视器通过。长任务交还用户等待，结束后再复核实际制品。

交接前的启动确认已进入`capture_c4096`：环境/输入预检、远端CPU合同及monitor检查均退出0，模型PID381200；监视器47样本、0gap/查询失败，无资源冲突记录。`startup_check.json`保留此次观察，尚无终态exit_code，不继续轮询或追加实验。

### 26.5 r36完成复核：快照、数值和计时完整，附加Kernel诊断部分缺失

**Verified，2026-12-11 13:44:48正常结束。** 10个child及其严格资源gate全部退出0，监视器STOPPED，1200个连续样本、2400次首次成功查询；0gap、查询失败、恢复或采样外来/未解析PID。每child均有前置、区间及结束后才开始的新采样覆盖。最大查询0.3873秒、单次采样0.7659秒、相邻完成采样间隔2.2604秒，均低于原6秒门槛。两秒采样不能排除未采样干扰。没有实验中止、资源冲突或数值门槛失败；附加诊断覆盖不能称完整，详见§26.7。

两种输入各108份实际快照，严格覆盖36层×U1/U130/U257。远端以CUDA隐藏的CPU重载全部216源文件、4104个Tensor；1728次逐head检查确认有效位置唯一、合法、包含当前KV，物理KV按原位置与独立raw逐bit相同。全部GPU1来源、await_post、post(t−1)和2t−1版本正确。两份完整模型capture及原check_gate均PASS，数值差异记录0；这不是旧间歇问题已修复或跨路径质量等价的证明。冻结归档、本地代码及远端248个解压文件逐字节一致。

两份A各432组合/2592输出，合计864组合/5184输出；两份B各1836输出，合计3672输出。实际取回并CPU重算8856份输出/参考、35424个Tensor，原全局e_FA≤2×e_PT全部通过，全局和每head最大误差指标与记录精确一致；最差e_FA/允许值为0.5。864组合的eager与Graph输出相同，重复Replay/padding/恢复一致，有效行变更对参考和实际输出均可见；216个联合链变更/恢复通过。216份A3 Replay与原模型快照输出逐bit一致。2160条计时后检查直接核对最后测量输出，没有先Replay覆盖。

CPU复算中65项全局mean_abs_error与保存的CUDA均值相差一个FP32 ULP，最大绝对差2.3283e−10；每head均值相同。均值不是原验收门槛，最大误差门槛无差异、无放宽，完整差额保留于numeric_review.json。

全部46656个测量批次、7776个统计单元、9072个配对摘要与逐批samples.jsonl独立复算一致。普通O不含计时Event，独立E、warm/cache_sweep、确认O覆盖齐全；全部初始化/加载/构图/验证/收尾账本保留。采集和A/B分别为独立进程，采集request时间含CPU拷贝/保存/验证扰动，不用作普通完整请求性能。

本地r36/received保留实际输出/参考、元数据、逐批计时、1296份诊断原件及运行监视记录，共875113799 B；压缩取回包约280MiB。远端完整根约13.657GiB，其中216份source_inputs.pt共12707437824 B（约11.835GiB），仍在原独立根，未删除或覆盖。独立审查见snapshot_review.json、numeric_review.json、monitor_review.json、performance_review.json、dispatch_review.json及两份性能CSV。

### 26.6 36层消费结果与三层代表性

以下为warm主O的**36层算术平均，µs/Replay**；每层先取六个同进程block均值，再对36层等权平均。每次Attention包括完整Graph内main/Combine。它不是完整Decode时间，36层之和也不是模型关键路径；不把层或128次Replay当作独立请求做置信区间。

| 输入/共同call | A1 Full | A2 Compact | A3 Paged | A4 Segmented | Packing | Packing＋Attention |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 4K / U1 | 23.595 | 21.224 | 20.322 | 21.316 | 9.925 | 29.178 |
| 4K / U130 | 25.289 | 22.747 | 21.847 | 22.768 | 10.800 | 31.500 |
| 4K / U257 | 26.649 | 23.949 | 22.980 | 23.973 | 11.524 | 33.379 |
| 16K / U1 | 70.847 | 39.813 | 39.493 | 40.209 | 41.809 | 76.807 |
| 16K / U130 | 71.615 | 40.602 | 40.346 | 40.701 | 42.412 | 77.984 |
| 16K / U257 | 74.263 | 42.909 | 42.603 | 42.933 | 43.704 | 81.372 |

以下为独立诊断后的普通确认O，不能覆盖或替换主O：

| 输入/共同call | A1 Full | A2 Compact | A3 Paged | A4 Segmented | Packing | Packing＋Attention |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 4K / U1 | 23.523 | 21.175 | 20.287 | 21.175 | 9.950 | 29.191 |
| 4K / U130 | 23.576 | 21.179 | 20.314 | 21.194 | 10.080 | 29.337 |
| 4K / U257 | 23.601 | 21.180 | 20.319 | 21.203 | 10.230 | 29.523 |
| 16K / U1 | 70.172 | 39.255 | 39.190 | 39.436 | 41.820 | 76.211 |
| 16K / U130 | 70.807 | 39.383 | 39.154 | 39.513 | 41.935 | 76.327 |
| 16K / U257 | 71.606 | 39.600 | 39.304 | 39.627 | 42.248 | 76.697 |

**消费收益（Verified）：** 全部216快照的warm主O/确认O均为Paged快于Full。按36层时间之和计算，主O的Paged节省4K为13.869%/13.608%/13.765%，16K为44.255%/43.663%/42.632%；确认O分别为13.756%/13.836%/13.907%及44.152%/44.702%/45.112%。有效KV平均保留比例4K约32.2%—32.3%，16K约35.1%—35.2%；逻辑KV下降并不等于相同比例的时间或HBM下降。

**Paged并非每层最优（Verified）：** 4K三个点的36层在主O/确认O均Paged快于Compact和Segmented。16K中，同时在主O、确认O、warm E更快的Compact分别有10/13/9层，Segmented有10/10/7层。例如16K/U1/L23的Compact确认O比Paged快4.113µs（8.745%）；16K/U130/L16的Segmented快2.416µs（5.370%）。这些不能全部当作噪声。六组全层平均仍为Paged最低；16K平均优势已经较小，主O Compact比Paged慢0.637%—0.809%，Segmented慢0.773%—1.812%。它们仍是接口/表示/执行组织联合对照，不能命名为纯分页寻址成本。

**Packing负担（Verified）：** 全部216快照的主O/确认O，联合链均慢于Paged。主O联合链相对Paged每层均值增加4K 8.856/9.653/10.398µs（43.6%—45.2%），16K 37.314/37.639/38.769µs（91.0%—94.5%）。相对已准备好的Compact，联合链新增4K 7.955/8.753/9.430µs，16K 36.995/37.382/38.462µs。单独Packing见表，不能与孤立Attention相加替代联合测量。联合链六组全层均值甚至高于Full，个别层仍可低于Full；当前生产Paged没有这种逐步全量Packing，不将该费用归入现有Decode差额。

**三层代表性（Verified）：** 使用同轮、同GPU、同call数据，仅取L0/17/35，4K确认O的Paged节省为34.78%/35.06%/34.84%，全36层仅约14%；16K三层约55.75%/55.75%/56.36%，全36层约44%—45%。因此此前三层样本不能代表全层平均收益。这一判断不依赖把r35 GPU4与r36 GPU1直接混算。

**漂移与缓存条件（Verified/Unknown）：** 4K U130六操作主O较确认O整体高约7%，U257高约13%；确认O的Full/Paged随三个call基本稳定。因此主O随call增加不能直接解释为输出增长的成本；不删慢样本，漂移来源Unknown。cache_sweep E中Paged相对Full平均节省4K约28%—29%、16K约44%；Packing联合链仍比Paged慢约38%—41%及69%—71%。这是受控缓存扰动后的Event跨度，不是实际HBM计数或真实模型缓存状态；对应sweep O还包含扰动本身，不混算。

### 26.7 附加Kernel诊断的实际覆盖缺口

**Verified：** 1296份原始trace重新解析后与保存摘要逐字段相同，全部记录3次GraphLaunch；但仅145份操作trace为OBSERVED，1151份为UNKNOWN_COVERAGE，其中824份无Kernel、327份仅部分Kernel。实际记录802个SplitKV main、958个Combine、722个cat，不能用预期数量补齐。只有20/216快照具有完整三Sparse对照：4K U1的L0—17，以及16K U1的L0—1。

4K首次缺失在U1/L18/A1，16K首次在U1/L2/A1，均只有2main＋3Combine；随后存在零星单操作恢复，完整三Sparse对照没有恢复。两份测量日志未见CUPTI/overflow/dropped/buffer/error提示，保存两条Profiler cycle提示；没有独立丢记录计数器。collector源码在每个profile内显式执行三次Replay并synchronize，缺失原因仍Unknown。API存在不能证明内部活动完整，没捕获Kernel也不能解释为GPU没有执行。

完整的20份诊断中，A2/A3/A4实际main、Combine模板和CTA均相同。4K前18层的Compact−Paged平均main为−0.198µs、Combine为+1.125µs；16K仅L0/1分别为−0.752/+1.089µs。这是Profiler扰动子集的观察，不能替代普通O。16K主O/确认O均快于Paged的Compact 34份、Segmented 28份，均没有与Paged成对完整的Kernel记录，**不能据本轮诊断解释这些反例来自main还是Combine。**

缺失的独立诊断不等于已落盘的普通O/Event或数值输出缺失；但本轮不能宣称全36层Kernel成本已解释，也不能承诺前序诊断对后续运行状态完全无影响。所有Unknown原件保留，未补采或重新运行。

### 26.8 阶段判断与停止边界

Verified：当前36层真实快照的Attention消费收益存在，16K平均收益更大；Paged是这组全层平均最快的已测表示，逐次Packing联合链在所有快照中输给Paged。Phase B关于“消费收益存在、Packing不能回本”的结论延续；“Paged所有层都优于替代表示”只在本轮4K成立，16K必须保留局部反例。三层样本高估了4K的普遍节省。

Inference：本轮进一步削弱“Paged消费根本未兑现KV裁剪收益”的解释，支持把后续讨论聚焦新增前端/管理义务以及消费收益向后续模型传递的条件；没有直接测量Predictor/Mature/动态更新的关键路径费用，不能把既有约1.2秒Decode差额分配给它们。

Unknown：完整模型实际重叠/缓存/资源竞争、每步关键路径收益、16K局部表示优势的Kernel原因、诊断活动缺失与绝对耗时漂移来源、动态元数据和Graph生命周期成本。三个采样时刻不是257步平均，也不是Phase D完整模型普通O。本轮仅取回和离线复核制品、更新研究记录，未修改生产代码、门槛或环境，未启动新实验、Phase D、提交或push。
