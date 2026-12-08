# KVzap 系统层研究收敛与统一时间线审查

更新：2026-12-02；实验于2026-12-01执行。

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
