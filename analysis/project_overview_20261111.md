# KVzap 项目总览与管理入口

更新：2026-12-18；分支：`research/kvzap-latest`。

**r42已完成复核（2026-12-17）：** GPU3于12月16日16:29:30退出0，18阶段、336项检查（29 CUDA）、三路first-JIT、6 reset、36普通O＋18预热完整；监视STOPPED，1359样本/2718查询，0gap/失败/采样冲突。P4_graph全部181终态Tensor与P4 exact，逐步9252次决定/消费一致；Full仍为L34/U93原有限偏差，15项失败Tensor完整，按r40记录继续。Full/P4/P4_graph Decode＝8722.422/8813.151/8703.572 ms；候选−P4为−109.580 ms（−1.243%，6/6更快，95%区间[−199.116,−20.043]），但区间跨过预注册1%界，分类仍INCONCLUSIVE，不能误读为没有方向性改善。候选−Full Decode −18.850 ms区间跨零；完整请求仍慢853.938 ms（7.952%，0/6回本）。Sparse Prefill明显波动，候选−P4请求区间跨零，不把Prefill均值差归为供给收益。实际制品/统计/终态已复核，无新实验。详见[报告04§21](co_design/04_predictor_ablation_and_decode_cost_attribution.md#21-r42完成复核供给改动改善decode但未证明超过1或完整请求回本2026-12-17)。

**r42适用边界（2026-12-18讨论补充）：** 约110 ms改善针对P4的预录DROP供给；真实Mature直接写`producer.drop`，本来没有被移除的9252次预录复制。这次校正了消融供给成本，尚未证明真实Predictor＋Mature路径会受益，不能作为在线优化替换fixed。基于真实旧score准备决定是否能减少提交/等待仍Unknown，未启动新实验。见[报告04§21.6](co_design/04_predictor_ablation_and_decode_cost_attribution.md#216-与真实predictormature路径的关系2026-12-18讨论补充)。

**r42启动历史（2026-12-16，现已完成，见上）：** 15:44:12在node01 GPU3／tmux `kvzap:drop-supply-1216-r42-gpu3`启动36层16K/257步P4、P4_graph、Full；候选仅把预录DROP供给并入已有fill，原出口、post(t)→U(t+1)、实际KV管理及动态安全检查保持，显式登记后端借用的oracle表和Graph恢复成本。先CUDA/模型验证、独立first-JIT、六次reset，再六组36次普通O＋18预热；无Trace，±1%实用界预注册，不自动扩样。本地307通过／29 CUDA跳过，监视器24检查通过；启动复核仅确认预检完成、unit_checks进行中及监视器正常，不能当作功能或收益已通过。详见[报告04§20](co_design/04_predictor_ablation_and_decode_cost_attribution.md#20-p4决定供给组织的单项验证p4p4_graphfull2026-12-16)。

归档同步（2026-12-18）：r42结果及真实Predictor＋Mature适用边界已追加到[Drive系统文档第24节](https://docs.google.com/document/d/1V86YGGNZumNaSdBhCiIKNBIppaz1w62b4JV39kpyxWk)和[Phase 2第三十九节](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)，原内容与新增表格均已回读核对。代码、测试、报告及小型复核摘要归档，大型实验制品仍保留原位置；未追加实验。

归档同步（2026-12-16）：r40/r41消融结果、数值策略及当前阻碍已补充至[Drive系统文档第23节](https://docs.google.com/document/d/1V86YGGNZumNaSdBhCiIKNBIppaz1w62b4JV39kpyxWk)和[Phase 2第三十八节](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)，回读确认原内容保留。大型原始制品按报告04§18.5保留，不纳入Git；本轮没有新实验。

**r41成熟分支消融已完整复核（2026-12-16，GPU3）：** 14:08:21退出0；18阶段、325项CPU/CUDA检查、四路首次JIT、8次reset、32普通O＋16预热完成。监视器STOPPED，1295样本/2590查询，0gap/失败/采样冲突。P2/P3/P4各9252次post、前驱DROP消费、KV长度及Attention/QKV/Projection检查一致；P4实际不更新score环，消费者145项终态exact且36个环保持Prefill；8次reset完整终态exact。Full仍仅L34/U93超原包络（0.25>0.1875），与r40指标相同、15项失败Tensor完整，按授权记录继续，未改判数值PASS。Decode Full/P2/P3/P4＝8522.201/8842.328/8965.325/8678.230 ms；P3−P2供给扰动+122.997 ms、P3−P4成熟分支移除净影响+287.094 ms、P4−Full仍+156.029 ms（1.831%）；完整请求分别+141.187/+298.745/+564.592 ms，四组方向均一致。P4仍0/4组回本，不能把供给代价跨路径直接扣除或把条件净影响当Kernel耗时。原件/统计及实际Tensor已独立复核；未启动新实验。详见[报告04§18](co_design/04_predictor_ablation_and_decode_cost_attribution.md#18-r41完成复核mature移除有净改善drop供给有代价p4仍慢于full2026-12-16)。

**r40完整复核（2026-12-16，GPU3）：** 11:42:38退出0，18阶段、299项CPU/CUDA检查、首次JIT、8次reset和32普通O＋16预热全部完成。监视器STOPPED、1400样本/2800查询、0gap/查询失败/外来进程。Full仅Layer34/U93原包络失败（0.25>0.1875），指标与r39一致，15项失败Tensor完整保存并CPU复核，原失败不改判；P0/P1/P2严格逐步验证通过，三路各181终态Tensor与采集exact，8次reset完整Tensor也exact。Decode均值Full/P0/P1/P2＝8663.165/9797.952/9898.655/8950.450 ms；移除Predictor的条件净效应P1−P2＝948.204 ms，四组皆正，但P2仍比Full慢287.286 ms（3.316%），完整请求仍慢706.779 ms（6.639%）。P1−P0区间跨零且未满足±1%等价界，供给扰动仍Unknown；不把948 ms视为纯MLP耗时，不将残差全部归Mature。已取回主要原件并复算，未启动新实验。详见[报告04§16](co_design/04_predictor_ablation_and_decode_cost_attribution.md#16-r40完整复核predictor移除有净影响p2仍未超过full2026-12-16)。

**r39三路Sparse验证通过，Full数值失败，尚无普通O：** GPU3本轮196项检查无skip；capture/P0/P1/P2均通过原数值、逐步状态及历史资源门槛，纯CPU重读原件后P0/P1/P2各181终态Tensor与capture exact。P2实际跳过9252次Decode Predictor，真实Mature/KV保持；这是新的功能证据。18:36:28停止于Full数值门槛：有效KV exact、输出有限，但误差0.25超过0.1875，按长度推得U93；失败层号和QKV/output未保存，库数值特性或实现问题仍Unknown。监视器STOPPED，716样本/1432查询、0gap/失败/外来进程。独立first-JIT、reset和普通O均未开始，供给扰动、Predictor净影响及相对Full剩余差额仍无性能证据。未启动新实验。详见[报告04§14](co_design/04_predictor_ablation_and_decode_cost_attribution.md#14-r39结束复核三条sparse验证通过full数值门槛失败尚无普通o2026-12-11)。

**Predictor消融r38资源中断，尚无性能结果：** [新报告04§11](co_design/04_predictor_ablation_and_decode_cost_attribution.md#11-r38结束复核p2验证被外来进程触发资源保护中断2026-12-11)记录12月11日GPU1复核。196项CPU/CUDA检查无skip；capture/P0/P1原数值、逐步状态及历史资源门槛均通过，纯CPU复查保存Tensor后P0/P1各181项终态与源exact。15:57:33在P2验证期间出现未归属本任务的GPU PID531977，监视器触发保护；P2子进程exit143、流水线exit1，监视器STOPPED_WITH_CONFLICT，547完整样本/1096成功查询、0gap/0查询失败。P2未完成，Full、first-JIT、reset和全部普通O均未执行，不能解释Predictor性能净影响。原记录已取回，未启动新实验。r37的UUID前缀前置失败及修复保留在新报告§9—10。

**Attention表示对照Phase C已复核（2026-12-11，r36/GPU1）：** 13:44:48正常结束；216份全36层、4K/16K、共同U1/U130/U257快照完整，8856份输出/参考满足原数值门槛，46656批计时及配对摘要独立复算一致。监视器STOPPED、1200样本/2400查询、0gap/查询失败/采样冲突。普通warm O中Paged在全部快照快于Full，全层确认O节省4K约14%、16K约44%—45%；Packing联合链全部慢于Paged。16K出现Compact/Segmented更快的部分层，全层平均仍Paged最低；三层样本高估4K普遍节省。附加Kernel诊断仅20/216快照完整，原始活动缺失和普通O绝对漂移保留Unknown，不宣称全层Kernel归因或端到端回本。未启动新实验或Phase D。详见[§26.5—26.8](co_design/03_system_research_convergence_and_timeline_review.md#265-r36完成复核快照数值和计时完整附加kernel诊断部分缺失)。

**Attention表示对照Phase B完成并复核（2026-12-11，r35/GPU4）：** 12:27:24正常结束；新同卡Phase A及Phase B共123份输出/参考、648批测量完整，原数值门槛通过。监视器STOPPED、35样本/70查询，0gap/查询失败/采样外来进程。18份独立诊断捕获45个SplitKV main、45个Combine及36个cat。三份r9快照中Paged均比Full消费更快，Compact、Segmented及Packing联合链相对Paged在warm主O/复核O/E均0/6组更快；Layer0绝对耗时漂移保留。没有得到替换Paged的依据，也不外推36层差额；未追加完整模型。合同、实现及结果见[§25](co_design/03_system_research_convergence_and_timeline_review.md#25-attention表示对照phase-b消费与packing联合链2026-12-11)。

**Attention表示对照Phase A完成并复核（2026-12-11，r34/GPU4）：** A1 Full、A2 Compact、A3 Paged、A4零复制Segmented复用r9三份独立历史快照，12组合/72输出的真实CUDA及Graph检查通过。11:39:14正常结束；监视器STOPPED、25样本/50查询、0gap/查询失败/采样外来进程。72份实际输出/参考已取回并重算原数值门槛，KV身份、padding隔离、有效行更新及恢复通过。A4零复制仅指共享原页池的别名构造；保留旧CONTROL_UNMATCHED和不同call来源，不能外推36层或性能收益。没有进入性能阶段。方案、实现及结果见[§24](co_design/03_system_research_convergence_and_timeline_review.md#24-attention表示对照修订方案与phase-a合同2026-12-11)。

**36层源码级工作账本已补齐（2026-12-10）：** 以8b0b8e6的Full matched backend与fixed post original为准，还原两条完整Decode流程。Full也有Graph、Hook和post管理；两路每层每步均写4KiB新KV、复制12KiB当前QKV，计入Mature后显式自定义Triton均为4次。Sparse新增2次Linear＋GELU及Graph外成熟提交；识别单路多路包装、核验侧表和有界请求末尾score等候选，但不据源码分摊1233.686/1192.348ms。必要／潜在可避免／Unknown与安全条件已分别记录；仅更新文档，等待用户与GPT讨论。详见[§23](co_design/03_system_research_convergence_and_timeline_review.md#23-36层full与fixed-sparse的源码级工作账本2026-12-10)。

**r33已复核，首批四配置按r32+r33补齐（2026-12-10，GPU1）：** 18:33:45退出0，9阶段和14次新请求正常完成；监视器STOPPED，196样本/392查询，0gap/查询失败/采样外来进程。36层16K采用r32前五组+r33第六组，Full/fixed Decode为8627.401/9819.749ms（Sparse慢13.820%），完整请求10613.913/12213.826ms（慢15.074%），均0/6组回本；独立显存全部来自r33，后端KV池减少63.084%，Decode结束总allocated少1315.675MiB（7.320%）。14份新logits有限且exact匹配r32同路径reset，全部新数值账本PASS；四配置合格统计共96正式O、16独立memory，36层4K旧数值差异继续保留。旧r32失败组未覆盖、未改判；未启动新实验。详见[§22.18](co_design/03_system_research_convergence_and_timeline_review.md#2218-r33结果复核36层16k补齐首批四配置完成2026-12-10)。

**r32时间/存储评估已审查，部分完成（2026-12-10，GPU1）：** 55个子进程均退出0，但36层16K末组的资源检查因6.437秒采样完成间隔超过6秒门槛而拒绝，流水线17:10:19退出1；缺口仅覆盖请求外终态检查，末组仍不改判通过。前三配置各6组普通O及独立显存完整：3层4K、36层4K、3层16K完整请求分别慢2.209%、17.781%、1.437%；Decode结束allocated分别少22.014、214.861、132.308MiB。36层16K已落盘计时也更慢，但显存未测、矩阵未完成。234项远端检查及24项监视器检查通过，监视器正常STOPPED、1615样本/3230查询、无采样外来进程或查询失败、1gap。184请求账本及1432个保存Tensor已复核，8组reset彼此及r31对应无oracle终态exact，保留36层4K fixed旧轨迹差异。未修改生产代码或追加实验。详见[§22.16](co_design/03_system_research_convergence_and_timeline_review.md#2216-r32结果审查三配置完整末配置因请求外观测缺口停止2026-12-10)。

**r31扩展矩阵完成并复核（2026-12-10，GPU4）：** 15:34:26退出0，29阶段、12 validate和24无oracle重置执行完整；214项检查通过，监视器STOPPED、870样本/1740查询、0gap/foreign/query failure。三层4K、三层16K和36层16K原检查全部通过；短18/36层Full终态差异、36层4K旧Full L34/U251误差样本与fixed第76个token分歧按授权保留。所有12组同路径重复彼此exact，3204个Tensor有限，4272个请求对象回收。36层16K后端KV池由2340.141降至863.875MiB（−63.08%），尚非普通延迟收益。六新配置加历史三层/九层短证据覆盖原矩阵；根因Unknown，不追加实验。详见[§22.13](co_design/03_system_research_convergence_and_timeline_review.md#2213-r31完整复核扩展矩阵跑完36层16k通过4k轨迹差异单列2026-12-10)。

**r30九层Y完整通过，18层轨迹失败（2026-12-10，GPU4）：** 14:30:25退出1，监视器STOPPED，155样本/310查询、0gap/foreign/query failure；197项远端检查通过。九层Full/fixed数值及四次无oracle常驻重置全部通过，Full实际terminal精确匹配已授权Y，148个reset终态Tensor exact、296个请求对象释放。18层Full/fixed数值验证通过，但首次Full无oracle在第72个生成token分歧（472对362）；保存KV最早不同历史位置为U6/Layer13，具体首算子和原因Unknown。失败张量完整finite；36层及本轮4K/16K未执行，r27例外未触发。55份主要原件约165MB取回并CPU复核，未启动新实验或性能。详见[§22.11](co_design/03_system_research_convergence_and_timeline_review.md#2211-r30结果九层y完整通过18层full出现生成轨迹分歧2026-12-10)。

**r29第一阶段诊断完成，原门槛仍失败（2026-12-10，GPU4）：** 13:08:35正常收尾、exit1；A1/A2带oracle与B1/B2无oracle四次均完成130步，实际终态彼此exact，且与r28失败请求、r26 GPU3已通过的九层Full参考exact。四次仍不匹配r28最初参考，不能改判PASS；本轮不支持把差异归因于oracle开关。A1/A2共2340条Attention/有效KV检查通过，相对r28参考最早统计差异为U60/Layer31；具体首算子Unknown。因为A没有通过r28参考，局部观察按预设条件未启动，没有row251覆盖时间序列。监视器STOPPED，93样本/186查询、0gap/foreign/query failure；210项远端检查通过。53份主要原件约153MB取回并CPU复核；原门槛和失败记录保留，未启动新实验。详见[§22.9](co_design/03_system_research_convergence_and_timeline_review.md#229-r29完成复核ab彼此一致r28原参考属于不同数值结果2026-12-10)。

**r28扩展验证未完成（2026-12-10，GPU4）：** 11:43:12因九层短配置第一次Full无oracle终态分歧退出1。三层短Full/fixed数值及四次常驻重置通过；九层Full/fixed数值通过，但Full check的130个生成token一致、终态logits/KV/Attention未逐值一致。logits最大差0.125；保存KV最早不同为Layer31/35的绝对位置251（短请求U60，非r27 U251），具体初始算子和原因仍Unknown。监视器STOPPED、131样本/262查询、0gap/foreign/query failure；195项远端检查通过。36层4K未执行，已审查例外触发0次，不能称例外续跑验证已通过。55份原始制品约85MB已取回并CPU复核，失败不改判、不追加例外，未启动新实验或性能。详见[§22.7](co_design/03_system_research_convergence_and_timeline_review.md#227-r28结果复核九层短full无oracle终态分歧扩展验证未完成2026-12-10)；实现与启动历史见§22.6。

**r27离线源码定位（2026-12-10）：** 默认Full与num_splits=1实际对应不同Kernel家族；源码按保存形状重建默认18split、varlen17split（同17个非空片），显式1转标准128×64 Kernel。PV前BF16中间权重转换可在CPU重建中解释默认最差坐标跨舍入边界，但尚未拟合单split CUDA输出，故精度特性更受支持、指令级原因仍Unknown。单次Attention相对FP64的L2误差约0.2129%，不是质量损失；36层验证阻断仍保留。仅源码/已有张量CPU分析，无新GPU实验或门槛修改，详见[§22.5](co_design/03_system_research_convergence_and_timeline_review.md#225-保存样本的分派源码与cpu数值分解2026-12-10)。

**r27异卡数值复现与诊断完成（2026-12-10）：** node01 GPU4于11:11:48完成诊断流程；175项检查通过，监视器STOPPED、132样本/264查询，无gap/foreign/query failure。36层4K Full子模型仍被原门槛拒绝，捕获Layer34/U251、17个失败Tensor；完整失败stats与r26 GPU3一致，但r26无Tensor/层号，不能宣称两卡输入逐位相同。默认直接FA、Attention-only Graph及varlen均逐位复现失败输出；num_splits=1三次单点重放通过。最差坐标FP64约38.371424、BF16参考38.25、默认输出38.5，跨一个BF16间隔导致0.25超过0.109375。输入/槽/有效KV池一致，证据指向Attention数值路径；内部误差来源及完整修复仍Unknown。原门槛不变，未启动新实验或性能测量。详见[结果§22.4](co_design/03_system_research_convergence_and_timeline_review.md#224-r27完成复核异卡复现相同数值拒绝定位到attention数值路径2026-12-10)。

**候选A r24＋r25结果已复核（2026-12-09）：** r25于14:09:34正常完成8次check及第六块4预热/8正式，监视器STOPPED，127样本/254查询，无gap/foreign/query failure。联合r24前五块与r25第六块，共48正式请求，每路12次；两轮16次check的208个实际终态Tensor有限且与各自original exact，合同/JIT/回收门槛通过。Full cached−original的Setup/Decode/请求均值差+0.198/+4.298/+4.958ms；fixed为−33.900/+66.607/−51.061ms，但请求均值受原fixed一次长Setup/Prefill拉动，相关区间均跨零，fixed cached的Decode五块更慢。r25单块Full/fixed cached请求均更慢；fixed cached相对Full cached请求+205.071ms（2.368%），0/6回本。候选A尚无稳定净收益，不据此替换original或扩展优化；全部慢样本及r24失败现场保留，明确跨运行来源。详见[§21.6](co_design/03_system_research_convergence_and_timeline_review.md#216-r25完成与r24前五块联合复核候选a尚无稳定净收益2026-12-09)。

**候选A r24因资源冲突中止（2026-12-09）：** GPU3于11:12:28检测到外部用户ubuntu的PID1141735，11:12:31退出。四路first-JIT、8次resident check及前五个配对块（20预热＋40正式）完成；第六块首个Full预热受冲突影响，未通过请求后资源门槛，六块统计未生成。监视器436样本/872查询，无gap或查询失败，最终STOPPED_WITH_CONFLICT；本轮观察到的是外部GPU占用，并非数值门槛失败。原始日志和摘要已取回，保留全部远端制品，没有重启、补样或放宽门槛。详见[§21.4](co_design/03_system_research_convergence_and_timeline_review.md#214-r24资源冲突中止复核2026-12-09)。

**候选A r23完成（2026-12-09）：** GPU3于10:40:42正常结束26阶段、28次验证请求；140项单元检查无skip/error，含真实CUDA Replay。短192/130、4K/257、无oracle及8次正反序resident重置通过；本地独立复核364个终态Tensor与各自original对照exact，208次追踪引用全部失活。监视器STOPPED，372样本/744查询，无gap/foreign/query failure。具备进入性能评估的功能条件；候选first-JIT计费凭据和配对调度仍需准备，本批无性能结论。本轮只取回及复核结果，未启动新实验。详见[§21.2](co_design/03_system_research_convergence_and_timeline_review.md#212-r23完成复核候选a功能门槛通过性能收益仍unknown2026-12-09)。

**候选A第一版（2026-12-09）：** 已实现可选固定context引用与真实Graph输出别名视图缓存，默认原路径保留。逐步元数据及全部动态/owner/读写检查、原o_proj调用和Graph边界不变；绑定计入真实U1。相关本地检查98通过、42项CUDA检查跳过；新增真实Replay检查与模型/无oracle/重置验证尚未运行，未启动性能实验。详见[实现与验证§21](co_design/03_system_research_convergence_and_timeline_review.md#21-候选a第一版仅固定引用与输出别名视图2026-12-09)。

**候选A逐项审查（2026-12-08）：** 已按写入者、生命周期、检查位置和异常语义分类Graph返回→o_proj的Host操作。固定引用可提前，输出元数据与别名视图最早在U1捕获后绑定；call/phase、owner、借用和复用约束保留，状态提交不能因不读Attention数值而前移。最小可讨论范围是绑定引用与缓存真实输出视图，保持正常Linear调用和动态检查；直接F.linear、服务路径改写与状态移位不合并实施。安全条件不等于性能收益，尚未实现或启动实验。详见[候选A审查§20](co_design/03_system_research_convergence_and_timeline_review.md#20-候选a逐项审查哪些host操作能够移出graph返回至o_proj提交区间2026-12-08)。

**当前离线研究（2026-12-08）：** r2两份完整Trace已补齐36层活动、部分DAG与三层后继端点；Attention活动减少9.754ms，占完整Decode Kernel活动0.1713%，不是wall加速比。进一步源码审查未发现Graph→o_proj必须等待设备或额外复制，普通O也没有Trace的o_proj观察Hook；fixed Predictor/Mature在o_proj之后。norm较常提前提交与FFN完成前的剩余时间有关，已区分API开始/返回，纠正原“多数已提前排队”的过强表述。Setup供给静态计数混入捕获调用，不能当作实际GPU次数，但不影响wall算术。A缩短Host路径与B扩展Graph均需保留状态、地址、覆盖安全及完整Setup合同，尚未实现。普通O可消除延迟与关键路径贡献仍Unknown，没有新GPU实验。详见[活动账本§17](co_design/03_system_research_convergence_and_timeline_review.md#17-三层attention与完整36层执行原始trace离线研究2026-12-08)、[后继端点§18](co_design/03_system_research_convergence_and_timeline_review.md#18-attention局部节省能否推进后继模型提交关系与端点离线审查2026-12-08)及[源码审查§19](co_design/03_system_research_convergence_and_timeline_review.md#19-attention至o_proj的源码审查host路径与graph边界分开判断2026-12-08)。

归档同步：r21离线修正与r22完整结果已写入[Drive系统文档§14](https://docs.google.com/document/d/1V86YGGNZumNaSdBhCiIKNBIppaz1w62b4JV39kpyxWk)及[Phase 2第二十九节](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)，保留历史内容；本地原始制品仍为事实主档，等待下一步研究决定。

**当前结果（2026-12-08，r22完整复核）：** GPU3的第一阶段O/M0/M1于13:13:02正常完成；45阶段、76摘要、71终态/1088 Tensor与冻结参考exact，267单元无skip，10次reset及原资源门槛通过。监视829样本/1658查询正常STOPPED，约1.19GB制品已取回。共同Host终点已统一；组合第二次检查在M1中约17.255µs，但局部插桩扰动明显，普通O两组排名反转，不能归因完整请求差额或宣称净收益。无新实验，等待下一步讨论。详见[结果§16.36](co_design/03_system_research_convergence_and_timeline_review.md#1636-r22完整复核额外检查可定位普通请求因果贡献尚未闭合2026-12-08)。

**前轮实现记录（2026-12-08，当时未启动）：** 已实现三条Graph路径的O/M0/M1观测，统一到后继norm终点，保留原验证、资源监视与完整计费；共28测量请求的调度仅已准备。CPU回归236通过、31项CUDA检查跳过，监视器故障注入24通过；真实模型、扰动和因果归因仍Unknown。未部署或运行远端任务，也未实现新优化候选。详见[实现与复审§16.34](co_design/03_system_research_convergence_and_timeline_review.md#1634-第一阶段host-om0m1实现与本地复审2026-12-08)。

**前次离线进展（2026-12-08）：** r21的108中心点已导出事件表、依赖DAG和分开的资源/请求账本。T中FFN先入队及组合通常提前完成局部GPU工作，M中原定义的Host区间通常增长，但其跨路径终点不等价，不能直接解释为新增Host工作或普通请求差额。72/72辅助消费者的ready Event可由同stream后续活动给出完成上界，均在消费者到达前就绪。普通O关键路径、精确交接成本及资源竞争仍Unknown。保留原件和fixed基线，未补测；下一步由用户决定。详见[离线结果§16.33](co_design/03_system_research_convergence_and_timeline_review.md#1633-r21事件级离线补齐局部完成提前host推进及消费者边界2026-12-08)。

**当前结果（2026-12-07，r21最小O/M/T完整复核）：** GPU3于15:43:03正常结束103阶段、120请求；113份实际终态共1760个Tensor与冻结参考逐值一致，原数值/无oracle/14次重置检查通过。监视器正常STOPPED，1546样本/3092查询，无gap/query failure/foreign，207次gate通过；467份制品约1.77GB已取回。12份Trace/108个中心点从SQLite复算一致：deferred与辅助Graph无主stream Kernel交叠，FFN先入队与组合分别有8/18、16/18点与FFN交叠；四路辅助72/72点的评分/成熟均早于下一同层消费者到达下界约47—54ms结束。Graph显著缩短M中的Predictor提交窗口，同stream Graph也呈O改善方向，支持提交组织收益；组合实际交叠仍未带来O净收益。每路仅2次O，Full为首尾锚点；T完整请求扰动+72.5%—82.2%，不能替代r19普通配对结果。精确消费者stall、资源竞争和完整因果成本仍Unknown，本轮未启动新实验。详见[系统报告§16.31](co_design/03_system_research_convergence_and_timeline_review.md#1631-r21完成复核graph提交收益与真实重叠的分离)。

**前次结果（2026-12-07，r19普通性能完整复核）：** GPU3六路实验13:41:51正常完成10阶段、120请求（12次reset check＋36预热＋72正式），12份实际终态共180个Tensor与冻结参考逐值一致，全部普通请求的轨迹/JIT/选择摘要/生命周期/重置门槛通过。监视器正常STOPPED，657样本/1314查询，0 gap/query failure/foreign，21个gate及完整child区间通过；308份制品248866645字节已取回，原配对统计在CPU复算一致。Full/fixed/原deferred/FFN/Graph/组合的Decode均值为8367.120/8485.693/8573.576/8541.396/8435.465/8526.968ms，完整请求为8783.372/8980.588/9067.623/9038.603/8948.521/9046.083ms。Graph相对原deferred请求改善119.102ms，六组全改善，名义95%区间[−202.178,−36.026]；相对fixed的−32.067ms区间跨零，相对Full仍慢165.149ms（1.880%，区间[91.741,238.558]）。所有Sparse完整请求及含回收请求均0/6组相对Full回本；FFN与组合尚无可靠改善证据。保留fixed基线及所有样本，机制归因、长输出收益和历史GPU4故障仍Unknown；本轮没有新实验。详见[结果§16.29](co_design/03_system_research_convergence_and_timeline_review.md#1629-r19结果graph改善原deferred尚未取得相对full的净收益)与[启动§16.28](co_design/03_system_research_convergence_and_timeline_review.md#1628-r19六路普通配对性能启动2026-12-07gpu3)。

**前次结果（2026-12-07，r18已完整复核）：** GPU3三种CPU提交候选于12:00:17正常完成全部43阶段、48次模型请求（含六次first-JIT）；FFN先入队、Predictor MLP Graph及组合均通过192/130短验证、4K/257验证、无oracle及正反序状态重置检查。42份实际终态共648个Tensor与对应冻结参考逐值相同，9次fixed验证对照一致；原correctness与最终validation gate已用执行源码在CPU独立复核，12次resident状态恢复/对象回收通过。监视器正常STOPPED，666样本/1332查询，0 gap/query failure/foreign，43个child区间与86个前后gate完整。183份原始制品657184124字节已取回。已具备同GPU3、同冻结合同下进入受监视性能实验的功能条件；启动时仍需资源检查，本轮没有启动性能。历史GPU4数值失败根因仍Unknown，三候选实际收益尚未测得。详见[结果§16.27](co_design/03_system_research_convergence_and_timeline_review.md#1627-r18结果三候选完整功能通过性能条件成立)与[启动§16.26](co_design/03_system_research_convergence_and_timeline_review.md#1626-r18三种cpu提交候选的gpu3功能验证启动)。

**前次结果（2026-12-07，r17已完整复核）：** GPU3原版fixed/deferred最小交错对照于11:21:38正常完成全部八次请求。F0—F4五次fixed和P0—P2三次原deferred均完成4K/257及Finish，通过原r7冻结参考；128个实际终态Tensor逐值相同，token、posts、lengths和逐步检查记录一致。三次P均有前后通过的F，结果`NOT_REPRODUCED`，本轮没有观察到fixed数值分歧或deferred失败。监视器正常STOPPED，172样本/344查询，0 gap/query failure/foreign，16个前后gate完整。原始结果全部取回并以执行归档中的原审查代码在CPU独立复核。可继续在GPU3做三种CPU提交候选的功能验证，保留冻结参考、fixed对照及原门槛；尚未启动后续任务或性能实验。历史GPU4故障仍未解释，不能宣称修复或新候选已通过。详见[结果§16.25](co_design/03_system_research_convergence_and_timeline_review.md#1625-r17结果八次对照通过可继续gpu3功能验证)和[启动§16.24](co_design/03_system_research_convergence_and_timeline_review.md#1624-r17在gpu3复跑r15原版最小交错对照)。

**前次结果（2026-12-07，r16已完整复核）：** GPU3的fixed最小定位于10:44:23正常结束，F0/F1/F2均完成257步与Finish，并通过原r7冻结参考；三次共48个终态Tensor与参考精确一致。每次3346个观测Tensor完整，F0/F1、F0/F2的实际逐值差异均为0，结果`NOT_REPRODUCED`：没有获得通过＋失败fixed对照，也没有首个不同Tensor/算子。监视器正常STOPPED，89样本/178查询，0 gap/query failure/foreign。结果及代码包已取回，共114601847字节，CPU原门槛与制品复核完成。相对r15同时换到GPU3并新增D2H观察，未复现原因仍Unknown，不能宣布修复或恢复性能。详见[结果§16.23](co_design/03_system_research_convergence_and_timeline_review.md#1623-r16结果复核三次fixed通过未获得失败对照或tensor首差)、[部署§16.22](co_design/03_system_research_convergence_and_timeline_review.md#1622-r16部署与启动2026-12-07gpu3)及[实现§16.21](co_design/03_system_research_convergence_and_timeline_review.md#1621-fixed共同路径审查与最小定位实现2026-12-07)。本轮未追加模型或性能任务。

**前次失败（2026-12-03，r15已复核）：** 最小交错对照只执行了fixed的F0/F1：F0与r7冻结参考逐值一致，F1自身在第119个生成token分歧，按规则`REFERENCE_FAILED`停止，deferred尚未启动。F1层17在相同输入前缀内的U62已有保留KV数值差异，首个DROP变化直到post198，不能以选择变化解释最初漂移。两个请求均完成257步与Finish；监视器42样本/84查询正常收尾，无gap/foreign/query failure。说明当前fixed自身的逐值重复性尚未成立，评分辅助分支不是此次故障的必要条件；下一步需先讨论共同路径定位，不能继续默认是并行实现致错。原始制品已全部取回，具体首算子、模型修复及六路完整验证仍未完成，性能保持关闭。见[结果复核§16.20](co_design/03_system_research_convergence_and_timeline_review.md#1620-r15结果fixed自身失去逐值重复性deferred尚未运行)。此前r8—r13的未复现、参考不匹配、部署错误及资源中断分别保留在[定位记录§16.8起](co_design/03_system_research_convergence_and_timeline_review.md#168-r8复核连续六调用未捕获差异不能宣布修复)；r14是新增版本检查误拒、模型未运行，修正后独立启动r15，未更换依赖或门槛。

**此前完成与阅读边界（2026-12-02）：** 有界post辅助分支四路实验已于15:07:32结束并完整取回复核：111份摘要、23份终态/344个Tensor、226个源码一致，远端80项单元无skip，真实三层选择及post边界保持。
六组普通Decode＋Finish均值Full/fixed/立即/延后8283.711/8371.219/8388.906/8417.022ms；请求8700.884/8868.236/8882.354/8913.298ms。
延后相对立即的请求差+30.944ms，名义95%配对区间[1.147,60.741]ms，5/6更慢；相对fixed差+45.062ms但区间跨零，不能确认稳定差异；相对Full慢2.441%，三Sparse均0/6请求回本。
延后选点计算完成早于下一消费者约32ms，但立即路36个选点也均在post等待到达前完成；有期限余量不等于有效隐藏。原结果见[§13.6—13.9](co_design/03_system_research_convergence_and_timeline_review.md#136-完成制品与独立功能复核)。
随后按用户新授权完成定向原因调查：主观察16:04:29结束、补充探针16:22:14结束。46份请求摘要、736个终态Tensor已完整取回复核一致，两份228文件执行源码各自与对应启动归档一致。
Verified：Host在原post-hook内逐算子提交完整评分/成熟后才推进模型；Nsight54个中心选点均前端结束后才提交后继模型、未捕获实际重叠；两种较小完成探针各36点支持该提交组织限制。
aux相对fixed每层/步多8KiB复制和九个CUDA API，未换来选点的有效隐藏。Nsight中心Host步扰动44%—59%，完成探针也有自身开销，不能推为所有普通步零重叠；旧延后−立即30.944ms及资源竞争的精确普通归因仍Unknown。
保留fixed及原六块普通统计，不混入少量工具对照；下一候选需讨论后继工作入队时机或减少前端Host提交，未自动实施。详见[原因调查§14.4—14.8](co_design/03_system_research_convergence_and_timeline_review.md#144-完成情况功能复核与证据位置)。
此前完整请求O/Trace采集和原始制品审查已完成，保留fixed post作为Sparse对照；本轮范围之外的新实验不自动启动。
新对话先只读恢复背景，不自动执行历史计划。
当前为真实GPU生产者与选定三层Sparse接管、三层历史Cache由后端持有，不再是早期未来表重放或纯影子验证；
其余33层仍原生Full。辅助stream未带来普通净收益，不等于单Host线程不能并发，也未发现显存容量不足。
最新见[系统研究收敛与r2结果审查§12](co_design/03_system_research_convergence_and_timeline_review.md#12-r2完成制品审查与系统结果分析2026-12-01)；
[此前状态与解释边界](co_design/02_streaming_execution_and_system_followup.md#338-评分并行解释澄清与当前暂停边界)继续保留。
下方各阶段摘要保留当时证据，旧待办不构成当前授权；本地报告和原始制品优先于Drive讨论。

**完整请求O/Trace（2026-12-01执行，2026-12-02同步）：** 六请求、四原始Trace、26个终态Tensor及227个源码文件经复核一致，约9GiB原始制品完整取回。
独立冷进程单次O的Full／Sparse请求9761.967／11276.806ms，差1514.839ms；Host I/O压力不对称，不能推广为稳定15.52%差额。
Trace请求22223.478／20626.684ms且快慢反转，不可代替O；机制与容量事实仍有参考价值。真实771次Replay的Kernel工作32.247573→22.870093ms，
Sparse另有Predictor17.146532ms及成熟窗口2.022326ms，这些不是普通关键路径分摊。三层KV池减少69.37%、live payload减少76.68%，HBM/能耗及完整因果DAG仍Unknown。
两个bench时钟校验通过，Full check全局偏移缺口8.908µs保留Unknown。主档及数据位置见报告03的§12，不与下方旧常驻预热数据合并。

**评分分支4K／257步四路结果（§33.7，完整取回复核）：** algorithm_new GPU1于11月30日16:27:26退出0，
106份summary、18份terminal及源码／日志已取回。远端54项单元通过；本地重跑原门槛、六组配对统计，264个终态Tensor逐值一致。
六组48次普通请求均值Full／fixed／pre_serial／pre_aux：Decode8063.585／8163.893／8181.291／8228.550ms，
完整请求8483.872／8649.649／8669.962／8717.724ms。三种Sparse均0/6请求回本，分别比Full慢1.954%／2.193%／2.756%。
aux比fixed请求多68.075ms，但配对区间跨零；比提前串行多47.762ms、5/6更慢，区间[+6.685,+88.840]ms。
计入回收不逆转，主要差距在Decode而非一次性初始化。独立诊断仅8/30个后续选点出现事件跨度交叠，均在层0；
全部选点评分在post前已完成，aux的Host供给与join窗口更大。不能把事件跨度当作kernel并发或纯GPU耗时。
aux的Decode驻留较其他Sparse多24.375MiB、较Full多2.361MiB；KV池相同，整请求峰值仍由Prefill主导并比Full少22.014MiB。
首次JIT隔离、普通无新Triton条目，717次进程采样未见争卡；共享Host和库缓存边界保留。
窗口`kvzap:10 score-perf-1130-gpu1`停在bash。保留原fixed基线，本次未继续优化或启动新实验。
详见[完整结果、机制解释与边界](co_design/02_streaming_execution_and_system_followup.md#337-四路性能结果辅助stream未带来普通净收益)。

**当前token评分分支（§33，真实模型小规模功能已通过）：** 保留fixed post串行基线，新增`pre_serial`提前同stream评分对照与
`pre_aux`辅助stream评分候选。只前移原MLP；窗口融合、DROP发布、post(t)→U(t+1)、A+C后端和依赖保持不变，未引入未来KEEP表。
跨stream就绪事件与Tensor生命周期登记、单在途评分、完整launch/join及异常排空已接入；新模式必须与原fixed proof的选择／token／终态精确对照。
本地实际小MLP＋Triton＋Graph的四文件108项通过，含258步两次环绕；Consumer为测试reader，不能替代真实模型证据。
algorithm_new独立环境GPU1、`kvzap:9 score-branch-1130-gpu1`的192-token、4／130步真实Qwen3验证于11月30日15:42:22完成，退出0。
九份结果已取回：四份validate、四份无oracle check和一份独立诊断check均通过；本地重新核对804次Attention／QKV／投影输入、
816次原score／窗口检查及post记录，九份终态144个Tensor与冻结串行版逐值一致，生成token一致。
评分launch／join完整，无未来KEEP表或QKV登记，原post(t)→U(t+1)边界保持。窗口保留在bash。
该小规模验证本身不提供实际kernel重叠或性能证据；后续4K／257步测量见§33.7。
详见[真实模型验收与边界](co_design/02_streaming_execution_and_system_followup.md#335-真实qwen3评分分支功能验证九项完成并取回复核)。

**O/E/H常驻模型配对（§32.12—32.13，完整结果已复核）：** algorithm_new GPU1于11月30日14:38:21退出0。
102份请求摘要（12 check＋18预热＋72正式）及12份终态取回；38项远端单元、本地CPU门槛复算和逐值终态比较全部通过；请求对象重置／释放成立，无新增正式JIT。
普通O六块均值Full／原Sparse／新Sparse：Decode8365.387／8549.501／8461.171ms，请求8782.233／9058.225／8964.594ms。
新版相对原版平均约快1%，但Decode仅4/6块、请求3/6块改善，配对区间均跨零，未确认稳定普通净收益。
新版相对Full请求慢2.076%、0/6回本；含显式回收慢2.137%。未达到原入口复核门槛，因此18次独立进程复核未触发／未执行。
E/H模式效应和新旧收益交互区间全部跨零；普通重复本身仍有百毫秒差异，Host load1为12.92—37.64，不能说插桩与运行波动已精确定量分离。
H前端Host201.004→140.586µs，局部减少约30.1%、6/6成立；不能等同请求关键路径收益。Graph／加载／预热／显式GC均保留账本，常驻模型结果不与旧冷进程混算。
详见[完整结果与边界](co_design/02_streaming_execution_and_system_followup.md#3213-六组oeh结果局部host改善普通净收益与运行波动)。本轮未继续优化或追加实验。

**对称外层Host与连续Decode诊断（§32.10—32.11，完整结果已复核）：** algorithm_new GPU1于11月30日13:47:59退出0，
42份摘要及六份终态取回；远端单元31项、普通／outer终态及冻结proof比较、本地CPU gate复核均通过。
新旧Sparse后续前端Host均值195.988→137.738µs，6/6组且三层方向均一致，支持真实局部Host调用改善约29.72%。
相同选点的旧嵌套差144.937µs，修正后69.896µs；全后续步差58.250µs，旧收益幅度被放大，但不能把跨轮差额全归纯插桩。
outer第2—257步连续区间新Sparse比原版快1.379%（5/6），仍比Full慢0.933%；该诊断结果不能替代普通总账。
普通完整请求均值Full9580.456／原Sparse9849.035／新Sparse9880.955ms，新版比原版慢0.324%（仅2/6更快），比Full慢3.137%（0/6回本）。
普通Decode新版同样未改善；模式间独立进程波动仍明显，不能直接把约45ms的Host累计缩短等同于关键路径节省。
旧proof／JIT复用且无新编译，目标GPU采样无争用；没有继续优化、追加轮数或新实验。
详见[完整结果与结论边界](co_design/02_streaming_execution_and_system_followup.md#3211-对称外层诊断结果host局部改善与普通总账的区别)。

**窗口融合4K／257步性能对照（§32.7—32.8，完整结果已复核）：** algorithm_new独立新环境、GPU1，
同框架Full、原generic Sparse、新fixed Sparse三路于11月30日13:00退出0；36份摘要及六份终态取回，本地正确性／计费gate重验通过。
远端单元27项、2313次Attention门槛通过；新旧Sparse逐步token／选择及终态逐值一致，原生历史副本按原合同释放。
18次普通计时完整请求均值Full9551.050／原Sparse9808.986／新Sparse9824.390ms。
新版相对原版慢0.157%、仅3/6组更快；对Full慢2.862%、0/6回本。新Decode仍比Full慢1.531%，不能把差距仅归首次Graph。
三层Graph总Host约0.51s，主要在层0首次warmup；实际capture合计约6.3—6.5ms，具体warmup冷启动来源Unknown。
独立诊断前端Host404.616→259.679µs、窗口55.705→31.394µs；含插桩及边界差，不能相加外推普通收益。
两种Sparse显存完全一致；整请求allocated峰值16655.866MiB，较Full少22.014MiB；三层KV池少35.3867MiB，差额还包含predictor／元数据等开销。
首次JIT隔离、测量中无新编译，采样未见目标GPU争用；动态频率及Host负载波动仍保留。
Full与Sparse自由生成在第3个token分歧，本轮不是同质量证明，也未另测原生Full；限定正确性与计费成立，普通净加速尚未成立。
本次只取回、CPU复核与更新记录，未继续优化或评分并行。详见[完整结果及解释边界](co_design/02_streaming_execution_and_system_followup.md#328-窗口融合与固定host交接4k257步结果复核)。
后续只读归因（§32.9）确认旧／新前端诊断分别8／5个嵌套窗口，旧路径额外六次Event记录会进入外层Host计时。
约145µs诊断差值不能直接视为普通节省；扣Graph后的普通Decode均值虽少5.336ms，仍仅3/6组更快且波动远大于均值。
普通入口没有逐token无插桩数组，当前尚未证明稳定每步提速，也没有证据把诊断差值全部解释为被其他真实费用抵消。

**窗口融合真实Qwen3验证（§32.6，小规模正确性通过）：** algorithm_new新环境、GPU1、
`kvzap:5 fixed-selection-1130-gpu1`的192-token／4与130步同机generic validate、fixed validate、fixed无oracle check，
六个子任务于11月30日12:32完成，退出0；两档gate均PASS，原始结果已取回复核。
三路逐步token一致，generic／fixed逐步DROP／post及Attention检查一致，终态K/V、分数环、Attention和logits逐值一致。
130步覆盖窗口环绕及新记录成熟后的消费；输入与algorithm冻结输入一致，旧proof未改写，历史辅助比较亦一致。
仅选定三层小规模功能证据；未做性能实验、全层或长输出验证，未记录全部逐步logits。
详见[实际结果与验收边界](co_design/02_streaming_execution_and_system_followup.md#326-node01真实qwen3小规模正确性同机原路径与融合路径)。

**algorithm_new独立环境（§32.5，安装与小规模CUDA验收通过）：** 已用uv在该机`kvpress/.venv`建立独立环境，
Python3.12.12／Torch2.10.0+cu128／Triton3.6.0／Transformers5.0.0／FA2.8.3.post1，与algorithm的132个非editable依赖版本一致；
补齐einops0.8.2，133包依赖检查通过。FastKVZip原环境版本、解释器及配置前后不变。
CPU14项、真实FA三接口及Graph九项、窗口／固定交接GPU三项通过，环境障碍已解除；随后真实Qwen3候选小规模验收见§32.6，性能实验尚未启动。
详见[独立环境与验收边界](co_design/02_streaming_execution_and_system_followup.md#325-algorithm_new独立uv环境与实际cuda验收)。

**窗口融合＋固定单路Host交接（§32，已实现，本地功能通过）：** 新候选用一个Triton kernel替代W128两次copy＋一次比较，
固定单路Decode直接评分／更新窗口／提交post，取消通用事件字典、callback和单路径循环；固定绑定检查移至初始化，
保留每步owner stream、call／容量／cursor／前驱及reader状态保护。Prefill、原MLP、−4阈值、post(t)→U(t+1)及A+C后端不变。
默认generic保留；显式`--selection-dispatch fixed`实现时仅开放Sparse/backend的validate／check；后续按授权补齐的性能入口见§32.7。
本地四文件79项通过，新增258步对照覆盖两次环绕、边界值、post账本、终态KV及无oracle无逐步读回；
Consumer为测试reader，不能升级为实际Qwen3／FlashAttention证据。最初因algorithm八卡有任务、algorithm_new环境不匹配，
未启动GPU模型或性能任务；随后独立环境及小型CUDA接口验收见§32.5。代码及功能入口已同步algorithm的
`analysis/experiments/phase2/20261130_fixed_selection_r1/`，该机CPU检查14 passed、10项GPU检查skipped。
没有评分并行或依赖修改，性能收益仍Unknown。详见[实现、功能与资源边界](co_design/02_streaming_execution_and_system_followup.md#32-同stream窗口融合与固定单路host交接实现与小规模功能验证)。

**成本—收益联合判断与Cache归属验证（§31，完整结果已取回复核）：** 选择“选定层Cache所有权”作为单一变量，
Full／Sparse对称提供`--selected-cache backend`：原生Prefill及初始私有Packing后，只释放三层原生历史副本，
保留模型逻辑长度、当前KV引用、未接管33层和原A+C／选择／生效边界。旧保留副本路径默认不变。
目标五路同卡比较原生Full、保留／去副本Full、保留／去副本Sparse，完整计费并同时检查Decode驻留和请求峰值，
不预设延迟回本或Prefill峰值降低。相关本地76项检查有通过证据；algorithm原环境CPU检查14 passed、7个GPU检查skipped。
代码及有门槛的运行入口已同步独立根`analysis/experiments/phase2/20261127_cache_ownership_r1/`。
先前因algorithm资源占用而未启动；2026-11-27北京时间17:33复查GPU4／5／6空闲后，沿用原GPU4与既有5.0环境，
在`kvzap:1 cache-owner-1127-gpu4`（@191／%194）启动独立流水线，先功能门槛、后五路同卡测量。
没有修改依赖。该轮于11月27日18:00:12退出0，11月30日取回全部68份摘要／终态／日志；远端21项功能检查通过，
本地重跑正确性与计费gate，9组无oracle终态111个Tensor逐值一致；原路径与冻结轨迹、同轮两种所有权完全一致。
五路整请求六组均值依次8947.060／10061.059／9544.570／10071.454／9977.140ms。
保留Full有一组Prefill3655.623ms长尾，不能将其均值差称为稳定优化收益；去副本Full仅3/6整请求更快。
去副本Sparse平均少94.315ms（0.94%，5/6更快），但较新Full／原生Full仍慢4.53%／11.51%，各0/6回本。
诊断Cache.update Host由Full32.126／Sparse27.836µs降至3.400／3.076µs；新Sparse Graph event31.300µs对Full43.110µs，
30/30选点更短，但predictor、成熟和外层post仍有明显费用，不能把插桩均值相加外推普通总账。
两路Prefill交接后allocated均少48MiB，Decode峰值约少51MiB；新Sparse结束allocated16223.373MiB，已比原生Full低21.915MiB。
释放位于Prefill后，已测请求峰值没有下降，Sparse仍比原生Full高29.072MiB；容量／延迟收益应分开判断。
首JIT独立、首Graph及所有前端／交接费用保留；原生SDPA与Graph FA、三层接管、跨路径质量Unknown和长尾边界不变。
本次仅复核与更新记录，未启动新实验或继续优化。
详见[联合判断、实现与验证合同](co_design/02_streaming_execution_and_system_followup.md#31-成本与收益联合判断选定层cache所有权的有界验证)。

**真正单路入口（§30，普通计时、分项与独立显存已复核）：** 新增独立native Full、同框架Full及选定三层Sparse入口，
其余层统一原生Full；Sparse保留原选择前端，Full不运行predictor／DROP。Graph路径每层只有一个reader，输出实际进入后续模型。
原DynamicCache仍保留且计费，A+C及Consumer未改。普通整请求计时与数值校验／异步分项／显存进程分开，首次JIT与首次Graph费用分别保留。
原44项回归及新增3项单路生命周期检查通过。algorithm GPU4在`kvzap:3 single-path-1127-gpu4`（@187／%190）执行，根为
本机项目`analysis/experiments/phase2/20261127_single_path_r1/`；192-token／4与130步及4K／257步validate＋无oracle终态check均通过。
3519次Attention数值、2346次QKV／投影输入、1182次原score／分数环核对通过；九组无oracle执行的生成及完整终态Tensor与各自验证版一致。
完整制品已取回，本地重跑gate并逐值核对九组99个终态Tensor；18份普通计时无oracle、无新Triton编译，均匹配自己的验证轨迹。
6组整请求均值：原生Full **8942.818ms**、同框架Full **9541.416ms**、Sparse **10020.286ms**；
已含predictor、初始化、完整Prefill、257次Decode和首次Graph，Sparse分别慢12.05%／5.02%，各0/6组回本。
Full／Sparse首次Graph准备493.954／518.215ms，其中预热477.170／506.751ms、capture仅5.474／5.532ms；
扣已记录Graph的阶段诊断中Sparse Decode仍较同框架Full多271.849ms，不能只归因于启动，也不能当成纯predictor或后端时间。
三层私有KV池51.011719→15.625MiB，但原生Cache仍保留；后续独立allocator峰值见下。
任务14:25:17退出1：首个native profile重复close、二次删除forward失败；39/48阶段完成，profile无摘要、memory未启动。
原普通结果可用，该轮分项／显存缺失；补测已在后续完成，质量仍Unknown。
后续§30.11已按授权修复单路入口重复close：成功关闭的Adapter移出待清理列表，finally只处理剩余对象；6项本地检查通过。
补测在原algorithm GPU4的`kvzap:4 single-diag-1127-gpu4`（@188／%191）于14:53:43退出0，独立根`analysis/experiments/phase2/20261127_single_path_diagnostics_r1/`。
18份补测摘要及全部制品已取回：三路4步功能／诊断通过，33个终态Tensor本地逐值一致；六份257步profile有1290条记录，三份独立memory通过。
诊断选点Graph event：Full／Sparse均值49.937／33.212µs，三层各10/10配对更短；但Sparse还承担predictor调用约100.690µs Host、
W128约56.821µs及外层post约102.174µs（Full17.804µs）。这些是插桩窗口，非纯GPU活动；嵌套不可相加，不能乘步数冒充原总账归因。
请求测量窗口最大allocated：原生Full16626.794、同框架Full16677.880、Sparse16655.866MiB；Sparse较同框架Full少22.014MiB，
仍较原生Full多29.072MiB。峰值发生于setup＋Prefill，Decode峰值分别16253.824／16304.931／16283.534MiB；单次allocator测量截至finish前。
原18份普通计时仍是延迟依据，补测用于归因／显存，不能拼接为新性能曲线。局部后端节省尚未抵消选择／管理和启动费用；
原生Cache仍在、仅三层接管、质量／长输出及纯kernel归因边界保留。本轮只取回复核和更新本地报告，未继续优化或启动实验。
详见[实现、验证合同与运行状态](co_design/02_streaming_execution_and_system_followup.md#30-三路真正单路入口实现功能门槛与同轮测量)。

**去mask后的性能验证合同（§29，仅设计）：** 明确§28原生KVzap与Sparse使用同一保留集合，首个分歧不是额外裁剪导致。
建议先完成无oracle的真实单路入口，比较原生Full、同供给／Graph的对称Full、选定三层Sparse；Full不承担predictor／DROP。
为将原生Full作为整请求对照，建议新有界场景中其余层均使用原生Full；这不同于旧33层仍运行KVzap的影子背景，须重新验证，不能复用旧轨迹冒充等价。
两条Graph路径暂保留原生DynamicCache及私有后端，全部实际复制、前端、初始化、首次Graph、commit及收尾计费；重复Cache不是已消除成本。
目标4K／257步验证、去验证同步后的单路生命周期和新的Full输出路径仍待补齐；当前接管CLI只支持validate，不能直接当性能入口。
原冻结基线、选择规则、A+C及质量Unknown边界保留；本轮只读审查和更新规划，没有修改执行代码或运行实验。
详见[三路对照、完整计费与前置检查](co_design/02_streaming_execution_and_system_followup.md#29-去原生mask支撑后的性能验证合同设计尚未实施)。

**首个生成分歧归因（§28，已完成小规模诊断）：** algorithm GPU4复用192-token／4步，
冻结影子、当前影子＋诊断、接管＋诊断于12:59:52全部完成，原token／post／数值记录保持。
保存的113项Prefill张量一致，首次Decode输入均为264，层0实际hidden／Q/K/V相同；
首处差异来自原生与Sparse Attention，最大绝对差0.00048828125，仍满足既有0.005126953125门槛。
同输入原生fake-key、显式mask SDPA、Sparse及原输出投影已比较，实际输出路由逐值一致；没有发现head／位置／输出错接。
差异经过网络传播后，最终logits最大差0.125：原领先token16803从20.875降到20.75，与token5567并列，实际argmax选5567。
因此本例支持数值传播触发贪心并列边界的解释；不将第2个token差异等同于接管错误，也不宣称模型质量无损。
三入口72次FA数值检查及原选择／生效边界检查通过，本地44项回归通过；约19.1MB完整制品及CPU复核结果已保留。
只增加验证诊断，未改选择／A+C／容差／依赖，未做性能实验或继续优化。
详见[同输入诊断与验收结论](co_design/02_streaming_execution_and_system_followup.md#28-第2个生成token分歧同输入attention投影及logits归因)。

**选定层Sparse Attention接管（§27，已实现并完成限定功能验证）：** 新增显式验证入口`--sparse-takeover`，
将DMS选择核心与原生mask／ratio支撑分离；层0／17／35的Decode实际返回A+C Sparse Graph输出，经原`o_proj`进入后续模型。
这些层不再构建累计mask或调用fake-key原生Decode Attention；Prefill、未选层、原生DynamicCache及Full验证对照仍保留。
本地44项检查通过；algorithm GPU4的192-token／B160／4与130步三入口验证于12:44:50退出0，完整取回复核。
2412次实际FA数值、1206次QKV、1224次DROP／score／分数环检查通过，接管版402次真实输出投影交接、408次mask关闭post检查通过，
原阈值、保护窗口、post下一步生效和A+C／Consumer保持；冻结与当前影子入口完全一致。
**重要限制：接管版自由生成从第2个token起与影子版不同。** 三个观察层的post0—129一致，层17终态post130有1个head的DROP→KEEP差异，
该终态决定未消费，不能解释前面的生成分歧。同一实际hidden的原score／DROP校验仍通过，但全模型生成／质量等价没有建立。
§27当时尚未完成配对logits／原生Attention误差传播归因；后续§28已定位首个分歧的数值传播与并列边界，质量仍未验证。
功能合同通过不等于无损模型替换或加速。
仅小规模正确性，无评分并行、性能测量或Cache／页管理重构；冻结基线与依赖保留。
详见[接管实现、真实结果及未解决问题](co_design/02_streaming_execution_and_system_followup.md#27-选择核心与原生mask分离选定层sparse-attention最小接管)。

**同stream前端4K／257性能对照（§26，已完整取回复核）：** algorithm GPU4任务于2026-11-27 11:15:24退出0，
30份摘要、144份前端trace、528份后端trace及全部日志／源码取回。3132次FA数值、1566次QKV逐值、1578次DROP、
789次score与789次分数环核对通过，token／选择／终态一致；两套首次JIT隔离，正式阶段无新Triton编译。
各8组普通计时中，前端从432—436µs降到293—296µs／层／步，三层各8/8组改善约32%；
新版新增前端准备45.797ms计费后，press加载＋准备＋全部选择窗口合计仍从512.855降到367.806ms，逐组均改善。
独立诊断显示重复准备、Prefill判断和分数窗口组织减少；原MLP实际GPU仍约17µs，原生mask维护未减少，最终commit仍约7—8µs。
新Sparse后端稳态相对同轮Full节省约27.30／2.41／15.22µs，三层各8/8组更快；
计初始化、首步Graph及全部长尾后，Full／Sparse三层后端总账均值326.045／339.686ms，尚未稳定回本。
约半秒首位进程冷费用随路径轮换，平衡均值不是独立单路冷请求时间；再计Sparse选择费用仍不能宣称超过Full。
普通／诊断分开、共享项不重复收费；仍为三层双后端影子服务，不是模型TPOT或单路显存测量。
复核额外发现新版U257的12份trace缺第一MLP GEMV活动，Host仍有相应调用；保留归因缺口，不将缺项算零。
冻结基线、选择与生效边界、A+C和依赖未变；本次只取回、离线复核和更新本地记录，没有继续优化或启动新实验。
详见[完整结果、计费与验收边界](co_design/02_streaming_execution_and_system_followup.md#265-完整取回正确性与证据复核)。

**同stream前端（§25，已实现并通过小规模功能验证）：** 显式`--same-stream-frontend`在选定层初始化准备原MLP，
用固定W128 score环替代逐步score cat，以已知call／长度替代GPU标量Prefill判断；每层BF16环2048字节＋成熟暂存16字节。
原阈值、成熟位置、post下一步生效、累计mask／ratio及A+C后端不变。默认原路径与冻结基线保留。
本地38项检查通过，含CPU／实际GPU两次环回绕；algorithm GPU4的192-token／4与130步三实现功能对照
于10:50:37退出0并完整取回复核，2412次FA检查、804次QKV逐值、816次DROP检查及408次score／408次窗口核对通过。
生成token、post、Attention误差记录及KV终态一致。仅验证功能，未运行性能阶段或评分并行，净收益仍Unknown。
初始化准备及环写回保留计费位置；validate中的重复评分／FIFO仅作oracle，不驱动候选、不用于性能结论。
详见[实现与验收](co_design/02_streaming_execution_and_system_followup.md#25-同stream选择前端初始化准备与固定w128分数环)。

**选择前端归因测量（§24，已完整取回复核）：** algorithm GPU4任务于2026-11-27 00:21:56退出0，
25份摘要、99份前端trace、264份后端trace、日志及冻结源码全部取回。
新旧4／257步共3132次FA数值、1566次QKV逐值、1578次DROP检查通过；token、选择与终态一致，首次JIT隔离。
冻结普通计时前端为431—437µs／层／步；实际trace MLP kernel仅16.6—16.8µs，另有约3.4—3.6µs库内复制。
W128／成熟GPU活动约10µs，原生mask索引约22—23µs及1.6µs读回；大量成本在Host／框架调用、发射和原生支撑组织。
详细trace明显放大Host跨度，不能把分项相加到普通总账或将差值当作全部可消除CPU时间。
轻量计时补得最终共享commit约7.3—7.6µs，callback约92µs含两路post和同步，不重复收费。
冻结Sparse后端稳态仍各层8/8组更快，但计初始化／首步的三层均值Full333.280ms、Sparse347.081ms，尚未稳定回本；
这仍是影子后端对照，非单路模型TPOT。原生mask精简、score环、并行及其净收益仍Unknown。
本轮只取回解析、更新报告；选择、生效边界、依赖及冻结基线保留，没有继续优化或启动新实验。
详见[归因结果与验收边界](co_design/02_streaming_execution_and_system_followup.md#244-完整取回正确性与运行条件复核)。

**选择前端审查（后续报告§23，仅源码和已有计时）：** 已区分KVzap评分、W128成熟判断、原生mask支撑与后端交接。
当前约440µs是整段选择前端的同步窗口；profile分项为Host／event跨度，诊断总窗口约586—592µs，且没有predictor kernel trace，
不能将约205—208µs诊断predictor区间视为纯MLP成本。每步`.to().eval()`、Prefill标量读回、score FIFO cat与累计mask索引是不同工作；
score窗口有界，累计mask可增长；C槽复用已计入后端。fake-key生成／改写另在原生Attention窗口，不与前端mask索引维护混算。
最小建议先保持同stream：初始化准备固定模块／状态、使用H×128 score环、单次决定生产并将原生mask作为影子支撑单列，补最终commit计费。
随后才有条件验证评分与QKV／Attention并行：评分依赖允许，但当前接口不支持跨stream，仍须原post发布、下一步生效，净收益Unknown。
本轮只更新本地报告，冻结§22及历史基线保留；未改执行代码、选择、生效边界或依赖，未运行测试、模型或GPU实验。
详见[前端审查与最小方案](co_design/02_streaming_execution_and_system_followup.md#23-kvzap选择前端职责费用与评分并行审查)。

**当前研究决策（Drive第二十一节讨论后）：** 检验固定真实生产者出口与单次Graph，
研究目的为验证完整生产／交接／消费链能否减少成本，以及Sparse相对同样改进的Full净差额是否改善。
Graph是机制验证工具，不预设必胜Full或必需专用硬件。研究目的见
[后续报告§19](co_design/02_streaming_execution_and_system_followup.md#19-drive第二十一节讨论研究目的与固定生产者出口的下一项任务)；
后续模型接管、动态页池、容量／吞吐及硬件增量分别验收。

**4K／257步固定出口性能对照（§22，已完整取回复核）：** algorithm GPU4上的`kvzap:fixed-producer-perf-1126-gpu4`
（@181／%184）于22:24:55退出0，34份摘要、528份trace、日志及冻结源码全部取回。
3132次实际FA比较、783次QKV逐值与789次DROP检查通过；token／选择／终态一致，正式阶段Triton缓存条目不增长。
8组配对计时中，固定出口使Full稳态后端费用降低37%—48%、Sparse降低45%—48%，两类各24/24层×组改善。
固定Sparse在层0／17／35为84.271／93.256／81.244µs/步，相对同样改进的Full快18.27%／1.90%／15.26%，各层8/8组胜出。
主要减少逐步Host供给／提交；Attention及局部更新设备活动基本不变，不能将全部改善算作Sparse专属收益。
计初始化、首步和全部长尾，三层后端完整账8组均值为原融合Full／Sparse390.989／432.518ms、
固定Full／Sparse331.975／371.517ms，257步仍无稳定回本；约0.48秒进程冷启动主要从Graph外移入Graph预热，没有消失。
QKV与DMS生产窗口各增加约18—22µs/层/步。复核发现最终`commit_post`在post／DMS细分窗口外，仅被整轮shadow wall覆盖；
因此隔离后端比较成立，完整在线生产／发布账尚未闭合，未证明模型TPOT加速。
四个独立显存进程中，Sparse相对Full的allocated峰值均少35.049MiB；固定出口自身两路各多37.5KiB。
显存是三层后端加原生模型／影子Cache范围；短fill活动trace仅部分选点捕获，不能视其余为零成本。
本轮只取回复核和更新本地记录，未改执行代码、依赖或启动新实验；冻结基线保留，停止继续优化。
详见[完整结果与验收边界](co_design/02_streaming_execution_and_system_followup.md#224-完整取回正确性与首次jit复核)。

**固定生产者出口（§20设计／§21实现，小规模功能已验收）：** 已核对algorithm实际Transformers5.0.0，
新增显式`--fixed-producer`：QKV直接写固定出口，原DMS最终比较写固定DROP；Full／Sparse对称将现有供给纳入一次后端Graph。
保持原W128、post(t)→U(t+1)、C布局／更新／Consumer，无未来KEEP／QKV登记，默认staged与旧fused基线保留。
algorithm GPU4的192-token／B160／4与130步动态／固定对照于21:50:41退出0；1608次实际FA比较通过，
402次QKV逐值与408次DROP核对通过，生成token、post、数值误差记录和KV终态均一致。仍是原生模型驱动的影子后端。
补齐QKV投影到出口、原生Cache／Attention／输出和DMS的分段计费，保留准备、构图、同步与排空；
复核补正构图中四次fill的逻辑写入统计，原始结果保留。§21当轮只有实现与正确性验证；后续§22已测性能并登记末端commit计费缺口。
计费修正后的4步远端复核于21:54:27退出0，另24次实际FA比较通过，六个context的构图供给字节记录正确。
详见[固定出口实现与验收](co_design/02_streaming_execution_and_system_followup.md#21-固定真实生产者出口与单次graph实现及小规模验收)。

**四路径性能对照（后续报告§18，已完整复核）：** algorithm GPU4的4K／257步staged／fused各Full／Sparse同轮对照
于20:27:37退出0，15份摘要及完整日志／trace已取回。4／257步共3132次实际FA比较通过，新旧同类路径数值与终态一致；
8组普通计时＋4组独立诊断按平衡顺序执行，无未来KEEP表或QKV来源登记，原生选择／生效边界及依赖不变。
融合使Full稳态费用减少约12%—13%，Sparse约19%—24%，两类各24/24个层×组改善。
同样融合后，Sparse层0／35稳态快5.90%／7.01%，层17慢2.58%；这些是隔离后端服务，非模型TPOT。
计初始化、首步和全部长尾，8组完整账平均fused Full／Sparse分别为层0的169.292／181.363ms、
层17的44.588／50.410ms、层35的42.927／43.398ms，尚未稳定回本。层35总账5/8组更快，但长尾计入后平均仍慢1.10%。
层0约0.48秒首次执行费用随四路首位轮换，先执行staged时落在Graph预热，先执行fused时落在外置供给；
不是Sparse独有或纯GPU构图费用。全部冷样本保留；上述平均仅是平衡轮换统计，不是单路独立部署冷请求时间。
原生producer及共同ready等待另记，四context共存峰值非单路峰值；同输入、对称优化的隔离服务比较成立，未证明在线整体收益。
运行根仍为该机项目`analysis/experiments/phase2/20261126_live_four_path_r1/`；本轮只取回复核与更新记录，没有继续优化。
详见[四路径完整结果](co_design/02_streaming_execution_and_system_followup.md#184-完整取回与正确性复核)。

**讨论交接（2026-11-26）：** 上述结果、C／A后续演进、真实生产者边界及固定出口／单次Graph候选，
已同步到原Drive讨论文档第二十节并回读核对；本地补充[§18.10](co_design/02_streaming_execution_and_system_followup.md#1810-固定生产者出口单次graph与长输出摊销讨论)。
当前仅更新记录，用户先与GPT讨论；不自动开始固定出口、长输出、动态页管理或RTL。

**当前供给融合迁移（后续报告§17，代码与小规模正确性已验收）：** 新增可选`--fused-supply`，Full／Sparse对称采用
一个Triton kernel从当前strided Q/K/V填固定槽；Sparse同时消费前驱GPU DROP并写KEEP。
取消K/V中间连续化、独立KEEP发布kernel和二次KEEP复制，无未来KEEP表／来源登记；
仍是供给kernel＋原Graph两次Host提交，未恢复旧A依赖预登记来源的单次Graph。
本地93项检查通过；algorithm GPU4的`kvzap:live-fused-check-1126-gpu4`（@174／%177）于20:08:17退出0，
192-token／B160／4与130步新旧模式共1608次实际FA比较通过，新旧token、post、误差记录和终态一致。
默认staged路径与历史基线保留，C／原算法／环境未改；§17当轮只做功能验收，后续性能及回本边界见§18。
详见[融合供给实现与验收](co_design/02_streaming_execution_and_system_followup.md#17-当前gpu输入的a供给融合迁移2026-11-26)。

**当前输入Full／Sparse计时入口（后续报告§16，已完成远程复核）：** 新增独立双路径validate／first_jit／bench／profile，
Full与C Sparse共用当前GPU行适配，无未来KEEP／地址表；原生DMS新增默认关闭的device／stage观察回调，选择规则不变。
初始Packing、当前staging、首次Graph、KEEP发布／消费与排空保留，predictor加载及原生前端单列；
同stream交替的event／wall窗口只表示隔离后端服务费用，不表示整模型生成时延或回本。
本地81项联合功能／计费检查通过（实际Triton／Graph，Attention reader stub）；
随后真实模型／FA和同轮费用测量已完成，结果如下；冻结基线与环境保留。
详见[流式执行报告§16](co_design/02_streaming_execution_and_system_followup.md#16-同stream真实输入的fullsparse计时入口)。
**远程结果（§16.7—§16.11，2026-11-26）：** algorithm GPU4、`kvzap:live-compare-1126-gpu4`（@173／%176）
于19:29:36退出0，全部结果已取回。192-token／4与130步、4K／257步共2346次实际FA数值比较通过，
当前输入、原始K/V身份和post延迟生效链闭合，无未来KEEP表或QKV来源登记；仍为影子后端。
4K／257正式4轮的三层完整隔离后端账均高于配对Full：中位数Full为54.70／50.17／50.42ms，
Sparse为63.53／58.38／61.09ms；层0首轮Sparse另有497.08ms Graph建立长尾，未删样本。
稳态step＋post中位数Full约190—191µs，Sparse约202—214µs。Sparse实际Attention活动约12—25µs，Full约32µs，
节省被当前KEEP发布／消费、输入交接与Host提交费用抵消。KV池相对Full减少约37%—88%，非私有峰值显存结果。
独立JIT缓存检查通过不等于所有进程首次使用成本已隔离；部分短GPU活动漏记，完整分项归因仍有限。
同输入、同Consumer、交替配对的隔离服务比较成立，不推导端到端生成速度或硬件收益；本次未启动新实验。
运行根为该机项目`analysis/experiments/phase2/20261126_live_comparison_r1/`，本地归档及原始证据入口见报告§16.7。

**真实GPU生产者接入（后续报告§15）：** 当前新增同stream影子后端入口：真实模型产生当前Q/K/V，
原生post GPU DROP直接转为固定pending KEEP，由下一次Attention消费，不再接收未来KEEP表或QKV地址登记。
复用C布局／更新kernel／Consumer，旧A重放fill不直接沿用；当前输入staging和初始Packing费用未被删除。
本地45项相关功能测试通过（Attention reader stub）；algorithm GPU4的`kvzap:live-producer-1126-gpu4`
于2026-11-26 17:32:07退出0，192-token／B160／4与130步真实模型＋FA结果已完整取回复核：
12＋390次实际FA检查、6项初始Packing及408项post记录通过；短长公共前缀完全一致，
首个Decode出生记录在post129成熟、U130消费的24条head身份链闭合。该最小功能闭环在上述范围内通过；
原生Cache仍驱动模型，未替换logits路径；
未进行性能、跨stream或动态页管理实验，冻结基线保留。详见[流式执行报告§15](co_design/02_streaming_execution_and_system_followup.md#15-真实gpu生产者与同stream最小功能闭环)。

**当前交接研究（后续报告§8—§11）：** C槽复用已取消128条后缀搬移，设备更新活动约减少52%—53%，
但该轮总wall尚无明显改善。随后A已实现“登记GPU来源→供给kernel填固定槽→更新与Attention同一次Graph提交”，
Full与C Sparse采用对称改进，旧基线保留。algorithm的4/130步功能验收后，node01 GPU7四路径4/257步重新验证通过；
257步共6,180次FA检查（含终态）、3,072条新生记录成熟链闭合，正式测量和trace已完整取回复核。
本轮新Sparse稳态耗时比旧C降低26%—39%，比同轮新Full降低19%—39%，三层各32组均更快；
计入初始化和首步Graph构建后，257步总费用仍未稳定回本。构图范围约101—187ms，
主要时间落在框架Host维护范围，实际Torch2.7源码含无条件GC，但GC本身未独立计时，不能直接扣除。
实现、计时、显存、JIT及证据边界见[流式执行报告§10.6—§10.11](co_design/02_streaming_execution_and_system_followup.md#106-完整取回与正确性复核)。
仍是完整计费的条件重放生产者，完整轨迹已就绪，尚未接入在线predictor／自回归输入依赖；
该机为PCIe、Torch2.7环境，不与此前SXM结果混算。上述结果复核后，用户另行授权长输出补测：
后续报告§11.3—§11.7已完整取回复核同机GPU7的真实4K/4096步四路径对照，
98,316次目标FA检查与95,208条新生记录成熟链通过；双方启动／构图完整计费，每层32组平衡交替。
新Sparse相对新Full稳态耗时降低17.7%／4.4%／21.2%（31/32、32/32、32/32组更快），
但4096步完整总时间仍高2.1%／3.8%／1.4%，仅6/32、4/32、6/32组更快，未找到稳定回本选点。
双方构图均约657—671ms；Sparse首步前额外准备41—43ms尚未完全抵消。来源预登记、动态频率和公共离线准备的边界保留；
本轮只复核结果与更新文档，没有继续优化、运行新实验或开发RTL。
**测量准备清理（后续报告§12）：** 随后按用户授权，为测量入口加入可选proof精简和独立GC／框架／Graph捕获Host诊断；
执行及KEEP路径保持原样，本地32项检查通过。4K/4096步同轮完整／精简proof对照已同步node01，当前GPU占用，尚未启动GPU测量；未获得新的性能结果。
**algorithm复验（2026-11-26完整复核）：** GPU4的`kvzap:proof-cleanup-1126-gpu4`于12:16:42退出0；§12.6—§12.10记录全部结果。
108／98,316次短／长目标FA检查、95,208条成熟链、768个普通样本、192个独立诊断样本和72个显存窗口核对通过。
完整／精简proof各32组对照未见一致后端提速；两模式Graph约2.30—2.90ms，Torch2.10默认入口GC为0，未改依赖或配置，不能跨环境解释node01的660ms。
精简模式登记Sparse稳态比同轮登记Full快17.4%／4.1%／20.2%，总费用仍高5.9%／15.9%／3.9%，截至4096步未稳定回本；测量工具整体历时缩短不等于请求加速。本轮只取回复核，未继续优化。
**初始化分项诊断（2026-11-26已完整复核，后续报告§13.5—§13.9）：** algorithm GPU4的
`kvzap:init-breakdown-1126-gpu4`于14:30:07退出0；108／98,316次短／长目标FA检查、95,208条成熟链、
384个普通样本、768个普通／插桩样本及12个显存窗口核对通过，A+C与冻结基线保留。
普通计时复现Sparse额外初始化34.54—35.56ms；诊断中CPU未来KEEP表准备29.69—30.09ms，占同组差额约85%—87%。
KV Gather独占Host诊断范围仅0.57—0.58ms；约33ms来源登记为Full/Sparse共同重放开销。
插桩使Sparse初始化增加1.33—1.63ms，分项不当作无扰动在线下界。完整4096步仍未回本；
主要费用定位目标已完成，在线KEEP生产与发布成本仍Unknown，本次未修改执行路径或启动新实验。
**原生KEEP准备入口（2026-11-26，本地实现，后续报告§14）：** 后续按授权新增`--native-keep`，
用保存的原生post DROP整批反相准备KEEP，保留旧Snapshot Sparse与A Full同轮对照；
只传递原始事件引用，候选校验／stack／转换／上传全部计入初始化，A+C执行、Packing、来源登记与冻结基线不变。
本地90项联合测试及1项新增污染拒绝测试通过；真实192-token／4步三层新旧KEEP表逐元素相同。
本地GPU检查为reader stub，未安装FA或修改环境。随后获授权，algorithm同一GPU4的
`kvzap:native-keep-1126-gpu4`（@171）于17:01:26退出0，已完整取回复核：81／73,737次短／长目标FA检查、
95,208条成熟链、270个普通样本、432个诊断样本及9个显存窗口通过。KEEP准备约30—32ms降至12.3—12.6ms；
新Sparse完整费用比旧版少19.17／20.51／18.90ms，三层均30/30组更快，稳态基本不变、显存相同。
计入全部后端启动费用后，4096终点层0／35比同轮Full快约4.7%／7.0%（29/30、28/30组），层17仍慢约5.5%。
2048中位数均未回本，尚不能确定精确转折点或持续收益。JIT隔离及同源重放计费成立；
未来KEEP表／QKV登记和公共离线准备仍保留，不能解释为在线模型或硬件加速。详见后续报告§14.5—§14.9。
本页与R1—R6、H1—H4构成研究阅读入口：先看本页，再按问题进入对应报告，即可理解从
算法复现、系统探索到硬件检验的推进过程。原始JSON/CSV、trace、源码、schema
与冻结记录用于技术复核；旧计划、启动记录和交接不再是理解算法阶段的必读材料。
本轮整理没有重跑模型、模拟或DC。硬件阶段已形成
[H1 架构设计与软硬件职责边界](hardware_reports/01_architecture_and_software_hardware_boundaries.md)、
[H2 RTL实现与持续执行范围](hardware_reports/02_rtl_implementation_and_sustained_execution_scope.md)、
[H3 存储实现、测量边界与完整成本](hardware_reports/03_storage_measurement_boundary_and_complete_cost.md)和
[H4 面积／时序优化与设计复盘](hardware_reports/04_area_timing_optimization_and_design_review.md)。
研究方向已进入Phase II软件—硬件协同探索；其中Phase 1已在首版范围内通过设计复核，结果见
[算法抽象与系统需求定义](co_design/01_algorithm_abstraction_and_system_requirements.md)，
包含Research Scope、Algorithm Characteristics、Unified Sparse KV Abstraction、Attention Consumer Interface、
System Requirements和Initial Hardware Hypothesis，并新增Phase 1/Phase 2的任务、交接及验收清单，逐项标记Verified / Proposed / Unknown。
§8包含真实输出示例、证据账本和Phase 1设计验收；主线已收窄为KVzap/derived共同保存策略，官方budget仅对照，
逻辑v0明确系统和硬件输入，新接口仍为Proposed；Phase 2最小闭环已有§9有界证据，两条非持久GPU Gather基线已有§10小规模计时/峰值。
§12持久更新已有CPU参考和远程三路径实验：2340项GPU正确性检查通过，直接PyTorch更新在已测前缀未回本；derived迁移及硬件新实现未启动。
§18现已复核真实4k/257步五路径的独立计时/峰值：3855项GPU检查通过、60个显存窗口释放自洽，声明合同内公平比较通过；已测Sparse均无时间回本，Paged有私有显存收益而当前最慢，瓶颈分项和硬件预算仍Unknown。
GPU软件基线在这一范围内已建立，不以Paged必须获胜为通过条件。§19已完成Paged分项诊断并提出最小方案，保留原结果且不改变算法/环境。
最新有界工作见主报告§27：局部规则、三个Triton kernel及第三步状态/Attention交接收口完成，151项CPU回归及本地12项实际GPU检查通过；Local无用旧索引辅助状态已清理，原Batch更新/Consumer执行逻辑不变。
KEEP只追加、DROP仅后续128条左移＋追加、封页只改边界；A100真实4k输入的4/257步分别12/771项检查、3,072条生命周期链及6次无逐步验证回读序列终态检查通过。上述为功能验收，随后性能结果见§27.9。
随后§27.9已完成GPU7三路径结果复核：257步Full约23ms、原Batch约163ms、Local约61ms；Local相对Batch约快2.66—2.69倍，仍为Full约2.60倍，已测前缀无时间回本。36个私有峰值窗口闭合，首次JIT隔离和合同内公平比较通过。每步kernel由42降到5，剩余Host/提交开销突出；旧解析器漏归属的Triton Driver launch已用原始correlation离线核对，诊断扰动单列。未继续优化。
**§29阶段结论（2026-11-24）：** §29固定上下文r2完整结果已取回复核：小/完整验证168/10,794项逐步数值检查、各21次无逐步observer终态及84个显存窗口通过。C同CPU输入下固定入口257步约58ms，比原Local约61ms改善5.8%，仍为原Full约24ms的2.42倍；D设备决定条件重放约52—53ms，对同设备普通控制改善3.2%—3.6%，仍约为同组Full的1.96—1.99倍。C新Full入口约27ms，反而慢于原Full，不能只选它放大Sparse优势；D没有同组原Full，在线producer仍Unknown。设备工作量不变，逐步KEEP同步减少，更新调用/提交费用仍显著；共同U3—U257设备trace完整，早期Full活动缺失及诊断漂移保留。S获得有限软件收益证据，H未验证。§27.10冻结基线及r1失败不改写；本轮有界验收完成，不继续优化或进入RTL。
**当前工作（2026-11-24）：** 用户已授权§30单步CUDA Graph有界验证。固定输入槽/设备位置的Full与Sparse普通提交/Graph四路径及两条原路径桥接入口已实现；本地真实Triton＋GPU reader替身的41项功能回归通过。远程`algorithm_new`的`kvzap-graph-1124:validate-r1`已在GPU0通过实际FA的层17四步验证（48次逐步数值检查、6次无逐步observer终态），三层257步完整验证已结束并取回复核（9,252次逐步数值检查、18次无逐步observer终态通过）。node01正式性能测量未启动；其共享负载功能结果不作性能证据。algorithm的独立SXM复验已完成六路径正确性、计时、显存与诊断复核，详见§30.7；两机结果分别保存。原选择、生效边界、局部更新规则和依赖环境不变。
**远程目录（2026-11-24迁移）：** `algorithm_new`上的当前源码位于`/home/myserver/san/zsy/zsy_2/kvpress/`，历史输入/代码快照/结果位于其`analysis/experiments/phase2/`。原`Cache/KVzap_Phase2`已整体迁出；历史报告中的旧地址按主报告§30.4映射，不再向Cache写入项目代码或实验结果。
**双机选卡：** 后续新GPU任务同时检查`algorithm`与`algorithm_new`。`algorithm`现有kvpress环境已通过Torch/Triton/FA扩展及Graph/Paged接口检查，GPU6/7在环境检查时空闲；随后GPU6实际Graph复验见§30.7。换机须先同步材料、重新通过正确性，再将六路径放在同卡同环境配对，详见主报告§30.5。
**SXM复验（已完成复核）：** `algorithm` GPU6（A100-SXM4-40GB）的六路径流水线于2026-11-24北京时间21:15结束。9,252次完整逐步检查及18次终态与node01证据一致，18个显存预检和72个正式窗口通过；24组同卡配对中，Sparse Graph的steady较同接口Eager降低约70%—73%，但257步总费用仍高于Full Graph。初始化长尾保留，在线predictor和更长输出未验证。详见主报告§30.7。
**长Decode验证（2026-11-25已复核）：** `algorithm` GPU6完成4k输入＋4096步真实采集及六路径同卡对照；147,456项逐步检查、95,208条完整成熟链及18＋144个显存窗口通过，首次JIT隔离。Sparse Graph总费用相对原Full配对中位降低约16%—19%，但比Full Graph仍高约16%—21%；扣初始化后的配对比率为0.9875/1.1053/0.9938（层0/17/35），尚无稳定稀疏独有回本。初始化随4096输入登记/决定准备增长，不能按旧257轮固定费用外推。模型采集峰值约16.59GiB，40GB卡足够；详见主报告§30.9。此次只取回复核，未继续优化或启动实验。
**流式入口（2026-11-25小规模功能通过）：** 新context仅接初始状态、容量预算及当前Q/K/V/前驱KEEP，不登记未来输入或决定表；保留页布局、三个kernel及Consumer。70项本地功能检查通过；algorithm GPU6固定B=257，真实4k输入分别执行4/130步，48/1560项逐步FA检查、各12次无observer终态及24条完整新生链通过，同Full/同Sparse与冻结路径等价。该轮未做性能测量，测试feeder仍有CPU提取/H2D成本。后续记录转入[流式执行与系统协同后续研究](co_design/02_streaming_execution_and_system_followup.md)，历史报告保留。
**流式性能对照（2026-11-25已复核）：** 同一GPU6、4k/257步四条Graph路径完成144/9,252项短/完整逐步检查、各24次无observer终态、3,072条新生链及12个私有显存窗口。24组同轮配对中，Streaming Full比Frozen Full总费用降低约7%—8%；Streaming Sparse则增加约45%—51%，没有净改善。首步之前两者均减少，但当前Sparse feeder增加256次CPU KEEP提取/阻塞H2D及持续交接；实际GPU仍是3更新＋2FA kernel，设备活动接近。共同离线准备另列，首次JIT与诊断隔离；本轮比较同CPU决定起点的完整后端/feeder，并非同device-ready producer或在线模型。详见新报告§5；冻结结果保留，本次仅取回复核，停止优化与新实验。
**GPU KEEP同轮控制（2026-11-25已完整复核）：** algorithm GPU6的五路径30组对照、20组诊断和15个显存窗口通过；完整10,794个逐步检查、27个无observer终态、3,072条成熟链通过。GPU feeder的单份决定表准备/上传均计费，相对CPU feeder总后端费用降低26.9%—30.2%，但仍比Frozen Sparse高3.5%—10.7%、比Streaming Full高40.4%—44.5%，没有时间回本。逐步KEEP H2D/同步消失，设备仍为3更新＋2FA；剩余输入交接与局部更新都占成本，显存基本不变。首次JIT隔离，公共离线准备另列，长尾和一处U1 memcpy trace缺口保留；详见[新报告§6](co_design/02_streaming_execution_and_system_followup.md#65-完整取回正确性与计费验收)。本次未改代码、启动新实验或接在线模型。
§26.11另已取回复核GPU6连续Tensor/helper实验：小验证72项、完整raw检查4,626项、唯一目标链3,072条及72个私有峰值窗口通过。同布局helper相对Torch的257步wall减少26.5%—29.4%，但system中仍约为同轮Full的6.33—7.16倍，没有时间回本；层17峰值30.04MiB仍高于Full17.30MiB。该候选没有分项Profiler；不能拿Paged分项代替其归因，也不与GPU7 Local拼接为同轮排名。
§20已按授权实施并复核首轮CPU去重，必要校验保留且不新增trusted开关；161项CPU及783项真实检查通过，257步29/30配对更快，三层同组净改善约3.97%/3.97%/3.15%。
§21已分析剩余瓶颈和职责：可开始条件性硬件架构可行性探索，不需继续优化Python直到Paged获胜；优先研究少量批任务、局部Gather/Compaction/写入和完成交接，软件继续负责全局策略、映射与生命周期，布局/微架构和硬件收益未冻结，未写RTL。
§11已完成A100远程192-token复验及真实4k/16k两条Gather基线，保留逐组交替配对event/wall、峰值和GPU状态；
原pilot不足16384的停止记录保留，长输入另取真实缓存文本，不混入历史45条结论。
软件管理全局状态、硬件执行有界搬运是拟验证分工；当前是小型软件参考，非完整runtime或引擎，Phase I结果保持原样。
架构阶段的研究过程已集中在H1；架构规格、R1—R6技术合同及实际使用的
参数profile继续保留，重复评审与来源说明按历史版本查阅。
RTL阶段74份细分历史说明和4份重复中间接口清单已合并到H2；实际工具读取的接口矩阵、事件schema和
manifest仍保留，7份只用于历史源码哈希回放的记录及2份尚未实施的旧合同清单已移除，
相应校验器继续检查语义；
旧合同原文可在整理前Git版本`636c19b`查看。事件绑定、RTL3.1和跨语言fixture检查不再依赖旧源码快照哈希，仍按事件schema、
功能范围及实际fixture内容执行检查；其他历史校验门槛不代表当前功能验证。 22份未被代码读取的RTL2/3
阶段测试摘要已归并到H2；另有7份只被旧计划自校验链读取的清单及其专用
校验器、测试被移除；4份已由H2覆盖的旧完成复核及自检链也已清理。
RTL3另外29份阶段状态、参考profile和旧复核摘要及其专用自检链也已归并；
RTL2.0早期纯计划复核及3份delivery-context规划清单的自检链同样已归并；
实际功能测试源码、事件schema与原始实验目录保留。

硬件资料已补齐M2实现分叉、S2同参验证后的成本边界及未实施优化候选。清理分两批：
先删除44份启动、重试和修复说明，再解除纯措辞检查与历史Markdown存在性依赖，
删除98份已被报告覆盖的合同副本、计划和重复分析；继续删除8份重复启动／修复及旧M2
说明和11份启动快照JSON；后续再删除4份已结束的启动、修复收据。主要功能、面积、
时序和负结果数据仍保留。README、交接和导航
已压缩为入口，不再逐次追加运行历史。真正解析的端口矩阵、当前技术合同和冻结证据
仍保留；原始JSON/CSV、实验结果及冻结记录没有改写。冻结记录中的旧硬件路径按
Git版本`636c19b`解释，不要求当前目录保存重复说明。此次检查只验证文档/校验器整理，
未重新验收RTL功能、综合或系统收益。

## 我们研究什么，目前做到了哪里

问题是：KVzap选择少留一些KV后，能否通过存储组织、一次packing和后续重复
读取，把逻辑稀疏变成值得实现的容量、访问和能量节省？这首先是稀疏KV存储与
执行管理问题；它本身不等于加速Transformer算术，也不是训练新的predictor。

**已经得到指定范围的算法结构、软件功能和条件性系统模型证据；硬件原型的
部分功能已验证，但完整持续执行、统一时序和系统净收益仍未闭合。**

## 六份报告：每一步为什么做，结果怎样推动下一步

| 报告与范围 | 本阶段要解决的问题 | 主要结论与下一步 |
|---|---|---|
| [R1 算法复现、稀疏结构与路线筛选](algorithm_reports/01_reproduction_and_route_selection.md)：baseline、trace、v1/v2、Route-B | 算法能否运行，稀疏位置是否规则，为什么选择packing？ | 45条v2 trace逻辑压缩约2.96×；比例轮廓稳定但位置不规则。原mask packing保留更多容量机会，实际硬件成本尚未比较完整 |
| [R2 Packing、调度与摊销](algorithm_reports/02_packing_scheduling_and_amortization.md)：A0—A3.20 | 整理存储是否回本，调度是否值得？ | P64容量模型接近逻辑压缩；调度的merge/dispatch可吃掉收益。长请求有正向模型区域，短输出、错误continuation和启动前缀有亏损反例 |
| [R3 功能参考与执行观察](algorithm_reports/03_functional_reference_and_execution_observations.md)：A4.0—A4.2 | hot/pending/packed能否真正参与attention，代价在哪里？ | 给定mask和数值标准下可执行；Python参考仍较慢。分源并行带来额外partial传输，逻辑事件不能直接给出物理服务时序 |
| [R4 跨模型与前端边界](algorithm_reports/04_cross_model_and_frontend_boundaries.md)：Llama、SnapKV、DMS、C0—C5 | 哪些语义可迁移，哪些机制专用？ | 两个模型提供有界KVzap语义证据；其他前端暴露不同生命周期。共同身份/作用域/遍历/比较依据尚不构成共用cache或低成本硬件 |
| [R5 Pending与metadata资源探索](algorithm_reports/05_pending_and_metadata_resource_exploration.md)：A4.3—A4.10 | 待整理KV如何保存、归属、排队和原子更新？ | 共享与span有逻辑价值；RMW拆分是负结果。内部交错改善模型排空但未消除溢出，有限shared/staging及生产者持有责任须计入 |
| [R6 前RTL成本账本与架构入口判断](algorithm_reports/06_pre_rtl_cost_ledger_and_architecture_entry.md)：A4.11—A4.14.1 | 已计成本后还剩多少机会，为什么允许进入架构？ | 三固定workload通过公平HBM的2×工程余量门槛并有正动态能量遗漏预算；允许写架构规格，未证明完整硬件净收益 |

六份报告分别给出实验目的、计划、结果、分析和直接数据来源。它们不是六组
独立样本：v1包含于v2，后续大量研究复用同一批固定请求或事件，敏感性组合数
也不等于独立请求数。Qwen、Llama、自然生成与固定continuation不合并统计。

整条因果链是：**逻辑压缩机会 → 保持mask的物理整理 → 回本条件 → 功能与执行
观察 → 适用边界 → 有限资源合同 → 条件性成本账本 → 接受实际硬件检验。**
后一个阶段在补前一个阶段未解决的问题，不能把前面的正号直接传递到最后。

## 方案的共同词汇与历史选择

Route-A的目标生命周期为：

```text
creation时预测 → 最近128条hot保护 → maturity
  → drop，或成为仍须可读的pending保留项
  → 按预算admission并追加到每layer/head的packed pages
  → 后续decode重复读取 → 最终退休/回收
```

一个KV记录属于某个layer、KV head及token位置。Qwen目标的K+V按BF16/head_dim128
为512 B，page64为32 KiB；这些是本次参数，不是算法的通用常数。打包与读取
依赖membership、position、页身份、归属和生命周期管理，不能只按payload估成本。
软件参考与RTL是不同实现；软件能重复处理状态，不代表RTL已支持全部持续行为。

Route-B改变score-to-mask以换规则性。B4,+0.25约2.14×逻辑压缩同样有价值，
但原mask在arbitrary-token packed布局下容量更好，B4生成筛查也未建立质量等价。
因此当时保留Route-B备选，优先研究Route-A；并未完成同质量、同技术的A/B完整
硬件比较。若packing/管理过贵，仍有理由重新比较，不能把历史选择当成最终胜负。

## 从前RTL账本到硬件：哪些问题真正暴露了出来

A4.14.1的正向判断有明确前提：Qwen3-8B、原mask、hot128/page64/budget512、
三个固定workload、共同合法GQA复用，以及public-CACTI和声明HBM服务参数。
它已计部分metadata宏、payload访问、admission搬运和source buffers；P3本地
stage、完整控制、partial/merge数值处理、外围、leakage及统一时序仍未全部计价。
正的动态能量遗漏预算不是面积预算，也不能支付时序违例。

后来的RTL把状态owner、publication、authority、握手和错误处理变成具体电路，
暴露出compact表及访问网络、跨owner ready链、页管理和生命周期问题。这说明
原始条件性假设需要实现检验；也不能反过来抹掉已观察的压缩、功能或模型事实。

| 硬件检验部分 | 最后已验收的范围/快照 | 仍未建立 |
|---|---|---|
| 功能 | first-use路径有测试；显式v2小规模场景覆盖一次packing后同页读两次、错误路径及retire排空 | 默认v1的重复读取、同session多组admission、完整32K并发和数值链 |
| 控制面积 | RD1＋WCG1：Route-A 2,990,737.01、Full-KV 23,091.43，同库cell-area units，约129.52× | 完整系统面积、PPA或净硬件收益 |
| 时序 | 原2 ns下Route-A primary setup WNS −0.469940 ns；primary hold无违例，补充hold-pass后setup/hold仍未闭合 | 完整顶层setup/hold/clock-gating及物理时钟树闭合 |
| 优化处置 | metadata bridge、compact membership、RD1/WCG1有各自证据；RD2负结果未集成，PM1有小面积收益但顶层setup退化后未纳入最终基线 | 局部收益能无限叠加，或当前寄存器实现是算法必然面积下界 |

上述DC快照不含后加的持久页v2功能；129.52×是控制投影比，不能推断最终系统
面积比一定更大或更小。具体实现证据按需查
[RD1＋WCG1结果](archive/dc_rd1_wcg1_full_paired_result_20261109.json)、
[持久页结果](archive/route_a_persistent_page_read_r2_result_20261109.md)。

目前集中存在四类未闭合问题：同session多组admission与journal/pending释放，
compact/P3/M2/R5等必要存储及端口，原2 ns下跨owner控制链和setup/hold，以及
完整差分成本。注册窗口关闭等候选合同仍需生产者承诺、在途操作排空和实现验证，
不能将参考模型通过当成生产RTL已实现。后续转入下述Phase II协同探索，具体软件实现和硬件微架构仍未决定。

## 硬件阶段：四份报告串起设计、实现与优化

Phase I报告整理只覆盖已有架构、RTL、存储边界和映射结果。H1串起A4→Gate-A→RTL入口，
区分正确性要求、当前Route-A合同与具体实现选择；H2串起控制骨架、首次使用、
测量DUT及重复读取验证，明确外部环境和持续执行缺口；H3对照各类存储、访问并发、
DC包含项与历史proxy，区分必要信息、职责/接口和物理表示的代价；H4串起各项优化，
保留局部/完整结果、负收益和时序代价，复盘当前方案的实现问题。H1—H4已成文。
该批报告不增加阶段评估、来源清单或配套附件，也未确定新的软硬件职责划分；后续探索见Phase II。

硬件探索的推进过程可以串成五步：

1. **从系统模型到架构。** Gate-A及RTL-entry把A4的条件性机会转成硬件R1—R6
   owner、publication、memory/source、generation与retire接口。明确唯一写入和
   发布职责有助于验证，但物理存储、共同服务时钟与完整数值实现当时仍未落实。
   原mask/位置与正确可见性属于语义；36层实例、通用wrapper兼容和具体握手
   行为则有各自的设计来源，不能统称为算法必然要求。
2. **从控制骨架到有界数据流。** RTL1完成局部控制与跨owner协作，RTL2激活
   admission、publication、读取、四消费者和回收，RTL3引入功能memory及
   partial/R4环境，C4-D闭合packed首次使用。它们积累了真实功能证据，但环境
   提供的memory/数值服务并未因此成为自主硬件attention实现。
3. **从功能模型到测量边界。** SRP、MBR、MR-1/2区分生产父控制、数组内部、
   外部服务与验证环境，并建立Full-KV对照。DC计入真实父控制，数组内部采用
   代理；因此面积比回答控制实现问题，P3/M2/R5宏、外围和外部服务仍需另计。
4. **从面积热点到具体优化。** metadata bridge去重复状态、compact membership、
   RD1共享读取、WCG1共享字门控依次取得完整顶层面积收益。相同primary口径下，
   控制面积比约为291×→171×→157×→147×→130×。PM1完整顶层仅省约0.90%且
   setup退化，RD2隔离面积反增约0.30%，均未纳入最终RD1＋WCG1基线。面积
   收益不等于时序闭合，隔离结果也不能直接加成顶层收益。
5. **从首次使用回到持续执行。** v2已在小规模15项native测试中验证同页两次
   读取及错误/retire场景；同session多组admission和journal释放仍未实现闭合。
   旧合同允许迟到registration/lookup，令历史不能仅因一次服务结束就丢弃；
   这些兼容要求需要与论文执行范围一起重新审视，不能直接扩大为免费历史存储。

| 报告 | 覆盖范围 | 要讲清楚的结论 |
|---|---|---|
| [H1 架构设计与软硬件职责边界](hardware_reports/01_architecture_and_software_hardware_boundaries.md)（已整理） | A4进入架构、Gate-A、RTL-entry、硬件R1—R6分工与有限anchor | 为何先按owner划分；正确性要求不等于当前模块/字段/握手；物理实现和持续生命周期未同步闭合 |
| [H2 RTL实现与持续执行范围](hardware_reports/02_rtl_implementation_and_sustained_execution_scope.md)（已整理） | RTL1—RTL3/C4-D、测量DUT、外部功能环境、阶段A探针、持久页v2及多组/journal讨论 | 首次使用与显式v2同页两读有界通过；多组、持续pending、数据—数值连接及目标规模覆盖仍缺 |
| [H3 存储实现、测量边界与完整成本](hardware_reports/03_storage_measurement_boundary_and_complete_cost.md)（已整理） | SRP/MBR/MR-1/2、compact/P3/M2/R5/S2、存储映射与增量账本 | Compact已计，数组/服务未完整计价；旧M2 proxy不匹配当前RTL，端口/寿命/外围与职责选择共同决定代价 |
| [H4 面积／时序优化与设计复盘](hardware_reports/04_area_timing_optimization_and_design_review.md)（已整理） | 原始DC、bridge、compact/entry_id、RD1、PM1、RD2、ST1、WCG1及顶层STA | 四项完整面积改善累计55.47%；PM1/RD2和hold-pass负结果保留，跨owner时序、存储访问与功能/成本范围仍未闭合 |

每份按目的、方案、结果、分析写成一篇，直接引用已有数据。原始数据和技术
定义保留在原位置；启动重试、工具报错和哈希过程不进入探索主线。entry_id
修复只作为正确验收的必要背景，不计作独立面积优化；ST1/RD2等研究负结果保留。
H3承接算法R6之后的真实实现成本，避免重复抄写前RTL的proxy账本。

主要依据：[架构规格](archive/architecture_spec.md)、
[首次使用闭合](archive/rtl3_9_c4_d_functional_completion_review_manifest.json)、
[MR-2](archive/measurement_dut_cut_freeze_20261025.json)、[完整增量账本](archive/route_a_incremental_storage_cost_ledger_p0_20261106.md)、
[最新完整DC结果](archive/dc_rd1_wcg1_full_paired_result_20261109.json)、
[持续页读取结果](archive/route_a_persistent_page_read_r2_result_20261109.md)。

## Phase II：软件—硬件协同探索

当前入口为[算法抽象与系统需求定义](co_design/01_algorithm_abstraction_and_system_requirements.md)。
规划修订查阅了KVzap / FastKVzip原论文、现有源码与实验，以及FlashAttention / FlashInfer官方接口，
提出完整选择快照、独立backing/layout、批任务和安全read-plan交接；Phase 1当时没有运行新模型、软件原型、RTL或综合。
当前按用户明确的兼容性边界采用KVzap/derived共同规则：保护记录首次成熟KEEP/DROP，最终KEEP不撤销、DROP不复活。
官方fixed-budget及旧mature撤销证据仅作对照，不要求首版实现任意REPLACE；完整S/P由软件校验，硬件只接有限批搬运任务。
Attention的逐head变长与单query位置/causal已有下述有界验证；其它profile和页格式仍待验证。Phase 1已补齐cache-state→append→Attention前驱链及安全回收条件，
并登记默认stream风险和远程原数组本次无法重读的限制。§8区分历史读取的FastKVzip集合、KVzap保存决策上的
确定性投影及旧输入缺少K/V/Q等问题。Phase 2已采集单请求真实输入，以原生KVzap post-hook接通Adapter/参考与Consumer：
层0/17/35的15调用、每个packed目标两次读取共30次数值检查通过，CPU相关测试9项通过。结果见主报告§9；
这是保存输入上的软件数据/数值闭环，未回接或释放原模型cache，不是实测显存节约/端到端加速。
随后使用同一保存输入建立Boolean/Index Gather两条GPU基线：15帧×2路径正确性通过，相关CPU测试14项通过；
4个短场景的索引生成、Packing、metadata、Attention、完整路径和allocated/reserved峰值已测，见主报告§10。
Index已知时的Packing较低，完整路径并非每场景更快，Host长尾原值保留；不由这一热缓存微基准推断稳定加速或硬件机会。
本轮没有持久Cache、CUDA编译或环境修改；
后续§11远程A100工作已完成：192旧输入与4096/16384真实前缀共90项正确性检查通过，所有双路径stage按组交替，
记录同期GPU状态；未见容量压力或本地式Host-only长尾，但仍有组间波动。16k全保留和layer17的Index较慢，
不能将小输入胜者推广到长输入，也未据此宣称硬件机会。新长输入为同一真实书籍的嵌套前缀，不是两条独立LongBench请求。
主报告§11.7补充：Packing是同一选择下K/V的实际整理，当前每次完整组件调用都重新整理，尚未测跨步复用或回本；
全保留Gather也不是直接使用Cache的Full-KV基线。§11.8建议下一步先做KVzap持久状态更新的正确性，再测累计费用，
借鉴FastKVzip执行组织时如实计历史复制，不先接入其算法或默认零复制；本次仅记录，未开始实现或实验。
随后用户授权的实现与实验见§12：新增持久更新和compact真实轨迹采集，相关CPU测试39项通过；
远程独立tmux按已有4步→4k/128步→16k/128步顺序全部完成，2340项GPU正确性检查通过；
8/32/128步前缀均为直接PyTorch持久更新更慢，首次整理已充分分摊，但持续重复复制与准备仍付费。
三路径比较含位置/selector编译与上传，
但Boolean/Index的dense源已预载且不计源Cache追加维护；累计费用只能按此边界解释，不能直接称部署回本或模型显存下降。
用户随后授权§13分项诊断已完成：780步真实插桩路径逐步精确对应，相关CPU测试49项通过，并获得实际CUDA kernel/拷贝记录。
高保留层17的纯CPU阶段占插桩Host时间约80%/93%，主要是历史集合/位置维护；这不是可直接消除的加速比例，低保留层插桩扰动更大。
最小建议是先将Python列表/set/逐记录位置循环改为Tensor批量处理，再决定是否减少双重拼接；本轮没有应用优化或进入硬件开发。
2026-11-17阶段复核汇总见主报告§7.6：Phase 2已有可运行软件闭环和三路径初测，但合理GPU基线尚未完成。
后续先优化上述实现性开销并复测，再统一源Cache维护计费、补有效Full-KV对照及Decode新建记录成熟覆盖，才能判断回本与硬件空间；本次未启动优化或新实验。
随后用户授权逐步调整，§14首步CPU位置/集合Tensor化已完成CPU及远程检查；原GPU筛选/双重拼接和算法边界保留，2340项同集合检查及780步Python对照通过。
高保留层17的同轮配对128步时间比为4k 3.462×/16k 7.844×，持久路径仍慢于两条Gather；复制/峰值没有减少，不称模型加速。
§15直接写出已完成74项CPU检查、2340项远程same-set检查及同轮计时；逻辑复制减少，但全部已测配对前缀更慢，保留Tensor＋concat为当前持久性能配置。
direct显示减少中间复制可被更多小块设备复制/提交抵消；它保留为复制/峰值诊断，不作为已获加速。两轮任务均已结束，源Cache统一计费、Full-KV及完整Phase 2仍未验收。
随后§16—§17完成统一生命周期合同、Paged Consumer与整页cold＋有界tail增量参考；111项CPU检查、5835项五路径GPU数值检查通过。
首次guard因GPU0新占用停止，GPU1上的r2已全部结束；真实4k257步完成3072条新生记录成熟→后继读取链，层17新增6个cold页且已封页保持不变。
六个低保留head未出现KEEP分支，已单列覆盖缺口；本轮没有新性能或显存峰值Benchmark，不能由逻辑写入减少宣布加速或完整Phase 2通过。
随后§18已在原入口新增单候选`validate/bench`，统一首次初始化、源维护、更新和Attention费用，并分离峰值窗口；相关CPU检查137项通过。
真实4k既有轨迹的4步/257步五路径分别60/3855项GPU检查通过；任务已于北京时间19:21:25正常结束，完整结果/日志/GPU状态和代码快照已取回复核。
257步60个显存窗口释放后allocated均回到共同19.0117MiB输入基点。三层累计wall中位数为Full-KV36—37ms、Index117—134ms、Boolean132—136ms、concat467—539ms、Paged666—672ms。
480个已测Sparse/Full配对全部更慢；Paged的初始化仅占总时间约0.25%—0.34%，持续更新/提交/消费费用仍高，不能只以输出太短解释亏损。
层17私有峰值增量为Full17.30MiB、concat29.99MiB、Paged11.21MiB；Paged终态比concat大，层35峰值还略高8KiB，不能宣称所有显存指标均优。
本次单请求/三层/固定容量/串行/冷allocator合同内公平比较通过，完整Phase 2仍未通过：当前Paged分项瓶颈、合理软件改善空间和硬件可改善预算尚未闭合。
共同source/H2D/Adapter排除、不同Consumer及Full私有池初始化等限制明确；不称整模型显存、独立Full-KV质量或部署加速。本轮只取回复核及更新本地文档，没有新实验。
用户随后授权§19 Paged分项诊断，GPU基线建立这一项明确有界完成。相关CPU检查144项通过；GPU2的r1被资源guard拦截并保留，GPU7的r2已正常结束，tmux窗口保留。
同一4k输入small/257步共12＋771项插桩/普通及独立raw检查通过，终态accounting与原基线一致；对照/插桩交替、独立Host/CUDA时钟及8步真实设备trace已复核。
当前显著费用是CPU生命周期和tail多小操作的Host处理/提交，FA不是主要观察到的Host费用；CPU全历史检查与有界tail计划内部份额仍未拆分。
Profiler确认index/length上传、GPU长度回读及Consumer标量置零导致同步；末尾wait很小不代表总同步免费。频率与插桩扰动显著，不能把Host比例或配对差额当可消除时间。
最小方案优先CPU snapshot/plan去重与增量化，再考虑metadata复用和批量上传，暂未应用；既有基线、选择规则、生效边界及依赖环境保持。
随后用户授权§20首轮优化：范围仅为CPU重复归约/计数/派生检查，cold及tail KEEP、历史可用性、身份/容量等必要校验保留。
Consumer max回读/cu-length缓存和tail GPU批量化明确后置；161项CPU检查和783项真实输入检查通过，普通同轮比较与额外小组分项已完成复核。
新旧257步普通同步wall中位数ms为层0 667.793→640.538、层17 650.653→639.351、层35 678.473→654.543；按同组统计耗时下降约3.97%/3.97%/3.15%，不是将两个总中位数直接相除。
plan同组约省36ms，validate与初始化反而变贵；短输出和个别长尾仍有亏损，不能说四项改动逐项都加速。GPU操作序列/写入量/峰值及终态显存保持相同。
共同allocator基点含固定8.125MiB未确证来源的Runtime分配，不能全称输入payload；旧/新释放与私有增量仍自洽。GPU资源和时钟观察、样本波动限制均已登记。
保留有限正收益版本及旧基线，本轮停止；没有新的Full/Index同轮结果，不重算跨轮速度比，不把剩余CPU开销当作硬件可全额回收时间。
随后§21只读分析新版剩余费用：snapshot＋plan约249—283ms、tail调用约164—197ms、FA调用约33ms，均为插桩Host口径，不是GPU kernel或可省时间。
软件优先处理全局资源/身份/版本和Consumer适配；GPU Runtime可研究驻留metadata与粗粒度任务，专用引擎候选承担有限任务的mask/index、Gather/Compaction和写出及局部状态。
已有证据足以筛选架构假设，尚不能证明硬件必需。首轮对照应让软件批处理/驻留策略同时用于GPU和引擎路径，计入提交、buffer、Completion、GPU可见性、HBM仲裁与实际Consumer成本。
Prefill bulk与Decode有界tail分开，批处理不能延期DROP；若完整乐观预算也不能优于可行GPU方案，应缩小或否定候选。本轮只更新文档，未新增实验或RTL。
随后用户授权§22工作包A，职责分类、Consumer输入就绪诊断及工作量/依赖草案已完成；86项CPU与234项真实FA检查通过，原输入/算法/环境保持。
30选点的metadata-ready连续/Paged varlen调用约98—104µs，Full kvcache约47—48µs，当前组合未见正消费余量。
这些是当轮混合入口的热重复API调用区间，不能归为kernel或硬件预算。
随后§22.7已完成同kvcache入口的Full/Paged及同轮Paged varlen控制：88项CPU和234项新FA检查通过，输入/算法/环境及终态原账保持。
Paged kvcache prepared约29—39µs，Full45—48µs，30点同组毛余量全部转正8.6—18.8µs；旧大额负余量主要受入口实现/调度影响。
wrapper含准备后只余−1.4—7.3µs，层17四点仍为负；API区间非纯kernel，未计完整tail更新，不能宣称生命周期回本，暂不启动B—D或RTL。
随后用户授权§23工作包B，追加NativeBatchPagedKV（旧Paged不改）及共同capacity-bound kvcache，114项CPU检查通过。
完整结果已取回复核：48＋3084项GPU检查、重新audit的3072条目标链和84个独立峰值/释放窗口通过，输入/选择/环境保持。
三层257步同轮累计wall为Full22.7—29.5ms、Index116.0—141.9ms、原Paged616.0—748.3ms、Batch160.3—207.7ms。
Batch相对原Paged同组快3.6—3.9倍，仍慢于Index/Full；288个Sparse/Full配对全慢，无时间回本。
Batch私有峰值6.35/14.65/5.64MiB，低于Full17.30MiB但比原Paged高3.2—3.4MiB，sidecar/固定scratch及更大显式KV写入是实际代价。
当前局部任务编译/8字节KEEP上传、动态nonzero均计费；收益混合软件合同/安全职责重组与GPU批量，非纯GPU或硬件收益。
B首版在声明合同内有界验收完成，不是最优/融合GPU下界；B复核仅取回/复算/更新本地，无新实验或优化，未进入C/RTL。
随后用户授权§24工作包C：保留B初始化、软件策略/8head任务、P256与原Consumer，完成纯离线条件预算，不继续优化GPU。
按真实任务重建的257步逻辑R/W为390.729/491.593/330.329MiB，另付有限控制服务；并非实测HBM事务。
胜Full的全部后续工作上限中位数仅75.879/74.250/100.682µs/步，仍须扣软件/Attention、交接与额外初始化，不能用160—208ms整体差额作硬件预算。
在r50µs/h5µs/有效200GB/s参数点，候选257步约19.396/20.512/19.497ms，能胜冻结Full目标；所有参数均未测，不作硬件预测。
保留B初始化时4步无可行延迟预算。buffer/端口/在途、平台接口与能量已列账，未给无依据面积或节能比例；结论为条件继续，未通过直接RTL/冻结微架构门槛。
随后§25复用B输入完成Full/Batch完整257步分项：147项CPU检查、24＋1542项独立raw检查及同量Frozen精确对照通过。
普通Full为24.104/30.889/30.694ms，Batch165.111/210.644/210.555ms；同组比约6.88/6.82/6.89，原B结果不覆盖。
插桩有约7%—15%扰动，单独保留。CPU task约30µs/步；局部索引/状态及整理调用组主导当前Host费用，不全称CPU计算或可消除比例。
完整Decode实际为Full5 kernels/步、Batch42 kernels＋2 copies/步；Attention kernel更省，但新增更新活动更多。
源码表明固定8×385 scratch、全tail重写、中间Tensor和动态nonzero是可研究的共同实现冗余，不是算法下界或硬件独有收益。
设备初始化有漏捕迹象、时钟未锁，保留Unknown；未来r/h和共享HBM集成仍未闭合。本轮只诊断与记录，未优化GPU/改环境/开发RTL。
本轮发现原机应通过现有`algorithm_new`别名访问node01，已找回原始输入与环境；没有修改SSH配置、安装依赖或重采输入。
本地报告、源码及制品作为正式记录，Drive只用于与GPT讨论，不替代本地证据。
2026-11-23采用Drive第十五节的收敛计划，主报告§7.6增加Qualified GPU Baseline五Gate及机制/系统两种公平性。
§18/B的有界基线结论保留，当时竞争性验收为Pending；当前Local限定范围验收与冻结见§7.6/§27.10，不以必须胜Full或无限GPU优化为条件。
主报告§26优先规划“原KVzap选择＋Head-contiguous＋FastKVzip CUDA追加helper”，核查已有源码、长Decode/消融本地结果并定义筛选/追加/Consumer与完整计费。
拟保留共享筛选/元数据的Torch/helper配对及同轮Full/Index/Batch系统对照；helper不能直接替换Paged，也不代表采用FastKVzip保留策略。
本地venv未发现helper/FA；随后§26.8已在algorithm_new/fastkvzip用既有远程Python 3.12.15、Torch 2.7.0+cu128、FA 2.8.3.post2完成禁用GPU的原生扩展导入检查。
tiny_api_cuda实际二进制含sm_80/sm_90，可在独立KVzap代码目录复用该环境，当前Python适配方案无需重新编译；实际GPU/stream/数值/性能仍待验证。
服务器8张GPU当时均有其他进程；本轮仅核查环境并更新文档，没有实现路径、修改依赖、编译或运行GPU实验。
随后§26.9完成连续helper本地代码接入：共享native DROP筛选、CPU位置/长度与varlen Consumer，分别用Torch或既有CUDA helper追加。
新增helper-validate/helper-bench，区分Full/Index/Batch/helper系统对照与同布局Torch/helper控制；保留旧入口和B执行分支。
193项相关CPU检查通过，其中CUDA及Attention调用使用明确的功能替身；当时真实GPU搬运/FA数值/stream/峰值/性能均未验收，随后独立执行结果见§26.11。
2026-11-23 16:26检查8张远程A100均有其他进程，没有完全空闲GPU；本轮未部署远程新代码或启动GPU实验，未编译/安装依赖。
derived后置为同一后端的迁移/兼容性验证，单独验收，不阻断KVzap探索；未做前不称跨算法实证兼容。
derived任务精度由其他对话验证，本项目引用结果，同集合搬运/Attention正确性仍由本项目检查。
硬件能力仍由后续Phase 2瓶颈证据决定。
以下表格保留职责调整的研究动机；具体字段、首版范围和未知项以新文档为准。

已有实现的困难提示：不应默认所有全局状态、长期历史与系统管理都必须由这块
硬件自主完成。算法可以规定保留集合、位置/顺序和生命周期；runtime或设备端
软件组织任务和内存，硬件执行有界、吞吐敏感的数据工作。以下只是候选分工：

最新映射中M2/P3 wrapper仍占顶层约67.46%，两张compact表保留366,336个数据位。
热点同时涉及必要状态、寄存器/读取网络的实现方式，以及全局管理职责放在哪里；
它不证明算法必须付出当前电路的成本，也不证明搬到软件就能免费消除这些工作。

| 层次 | 候选职责 | 仍需回答的问题 |
|---|---|---|
| 算法／执行抽象 | KVzap/derived的完整S/P、一次最终剪枝、稳定身份/位置与生效范围 | 满足共同保存规则的前端可经Adapter接入；跨算法质量按外部结果说明，不扩成任意生命周期后端 |
| 软件系统／runtime | 路径选择、粗粒度head/page/group任务组织、HBM分配与全局目录、长期记录和回收计划 | 软件维护量、命令粒度、控制流量与延迟；不能把未来decode长度当已知，也不能假设CPU逐fragment往返免费 |
| 硬件执行与局部控制 | pack/gather/DMA、活动buffer、端口仲裁/credit、GQA供数、在途完成与错误处理 | 维持数据/位置对应、可见性顺序和安全回收；软件计划不能替代真实传输完成 |
| Attention计算单元 | 根据声明接口消费数据并产生partial/result，可评估复用既有单元 | 当前partial/R4环境尚不等于自主数值实现，供数、合并、服务竞争及差分成本须计入 |

例如软件可以把全局目录编译为一批页任务，硬件执行搬运后返回完成，再由软件
决定后续读取与回收；不要求硬件永久保存全部软件历史。但数据完成前不得发布、
在途服务结束前不得复用、保留位置不得错配等约束仍要落实到双方协议中。
这属于重新选择执行边界，不能当作保持全部旧wrapper行为的局部等价优化。
是否优于当前方案，要比较软件开销、控制流量、HBM/计算重叠、硬件状态及完整
差分成本；当前证据尚未给出这套协同方案的面积或端到端收益。

## 哪些早期设想没有变成已证明的结论

正式RULER/LongBench准确率、与KVzip oracle的全面误删比较、长上下文下的
predictor质量保证、threshold/window/score量化的完整质量权衡，不在六份报告
已建立的结论内。结构阈值扫描不能代替这些质量实验。FastKVzip等新增算法的
硬件适配也尚未验收；C0—C5只分析已有前端证据，没有完成统一后端。

最初关于吞吐、内存和RTL的目标，应理解为待检验目标。软件计时、模型cycles、
HBM字节、动态能量proxy、DC cell area与物理PPA分别属于不同证据，不能互相
替代。当前研究的瓶颈是功能范围、存储与服务合同、实现成本和时序能否同时成立。

## 仓库与数据怎么找

| 位置 | 内容及用途 |
|---|---|
| [kvpress/](../kvpress/) | 软件推理与前端；[KVzap predictor](../kvpress/presses/kvzap_press.py)、[DMS包装](../kvpress/presses/dms_press.py)、[attention patch](../kvpress/attention_patch.py)是关键入口，实际数据流见R1 |
| `kvzap/`、[tools/](../tools/) | KVzap 训练、专项评测及研究脚本；上游通用 evaluation 目录已移除，需要时可从 Git 恢复 |
| [analysis/algorithm_reports/](algorithm_reports/) | 六份研究正文；从本页直接进入，不需先读中间评估/索引 |
| [analysis/hardware_reports/](hardware_reports/) | H1—H4四份硬件阶段研究正文，覆盖架构、功能、存储成本与面积/时序优化 |
| [analysis/experiments/](experiments/) | 原始结果、配置、输入副本、manifest、日志和失败运行；目录数不等于有效实验数 |
| [traces/](../traces/)、[pilot_inputs/](../pilot_inputs/) | score/mask、生命周期和请求输入，很多被Git忽略 |
| [tools/](../tools/)、[tests/](../tests/) | 采集、分析、模型与对应检查；从各报告的数据链接和实现入口查找 |
| [hardware/route_a/chisel/](../hardware/route_a/chisel/) | Chisel源码与功能测试；可从[顶层](../hardware/route_a/chisel/src/main/scala/kvpress/routea/top/RouteAKVSubsystemTop.scala)进入 |
| [hardware/route_a/dc/](../hardware/route_a/dc/)、[mem/](../hardware/route_a/mem/)、[payload/](../hardware/route_a/payload/) | 综合/STA、存储proxy与payload配置；工具存在不是结果通过 |
| [TRACE_SCHEMA](archive/TRACE_SCHEMA.md)、[架构规格](archive/architecture_spec.md) | 按需核查字段、版本及实现合同，不承担算法研究过程的补充叙述 |

理解算法研究过程读总览与R1—R6，硬件设计、实现、成本与优化过程接着读H1—H4；
核验数值、重绘分布或复现时，再进入各报告直链的
JSON/CSV、trace、配置和源码。均值不能重建完整分布，提交文档也不等于备份
Git忽略的数据。首批已清理13份旧文件，本轮继续清理22份已归并的说明、计划、
合同及恢复记录，实验数据保留。旧AGENTS和已删除说明可在Git版本`42048b2`
中查看；旧记录中的路径按当时版本解释，不要求当前目录保留重复说明。真正供C0
工具读取的跨前端归档仍保留，研究阅读只需总览与六份报告。AGENTS只保留开发
约束，不再承担项目历史或例行哈希检查。

本轮资料状态有两个明确限制：R1的原v2请求JSONL本地仍缺；R5的A4.9.2/A4.10
汇总已在已有`algorithm`项目中找到并与接受链核验，但本地仍缺副本，具体位置
和结果见R5§9。其他传递依赖并未全部重新验收。因此七份文件已串起研究解释，
不表示全部实验已可从本地离线重建。后续更新优先修改总览与R1—R6、H1—H4中的对应内容，
不再为同一研究阶段默认增加数据包、清单或新的总览副本。
旧来源恢复、测量规划、RTL阶段预检和综合准入的四个专用检查脚本已清理；
算法主线及实验结果仍保留。
已清理六个A4单阶段参数入口；共享执行器、后续全层结果入口和原实验结果保留，
若需精确重跑这些旧阶段，可从Git恢复对应入口。
