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
