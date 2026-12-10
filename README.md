# KVzap：稀疏 KV Cache 存储与执行研究

本项目基于 NVIDIA 的 KVPress 框架，研究论文 **KVzap: Fast, Adaptive, and Faithful KV Cache Pruning** 的稀疏行为，以及如何将保留的 KV 组织成适合后续读取的存储与执行方式。当前重点是弄清算法、软件管理和硬件各自需要承担什么，并评估 packing、调度与资源管理的成本。

**当前离线研究（2026-12-08）：** 原始完整Trace已补齐36层活动与后继端点；三层Attention活动节省9.754ms，占完整Decode Kernel活动0.1713%，不是wall加速比。源码审查未发现Graph→o_proj必须等待GPU或额外复制；普通O没有Trace的o_proj观察Hook。fixed Predictor/Mature位于o_proj之后，不能解释前面的提交间隔。后继norm较常提前提交与FFN完成前的剩余时间有关；现已区分API开始/返回，收紧原“多数已提前排队”措辞。另发现Setup静态供给计数把捕获调用计入执行，影响资源账本解释，不改变wall结果。A缩短Host路径、B扩展Graph均未实现，普通O可消除延迟及完整收益仍Unknown。详见[活动账本§17](analysis/co_design/03_system_research_convergence_and_timeline_review.md#17-三层attention与完整36层执行原始trace离线研究2026-12-08)、[后继端点§18](analysis/co_design/03_system_research_convergence_and_timeline_review.md#18-attention局部节省能否推进后继模型提交关系与端点离线审查2026-12-08)及[源码审查§19](analysis/co_design/03_system_research_convergence_and_timeline_review.md#19-attention至o_proj的源码审查host路径与graph边界分开判断2026-12-08)。

**当前结果（2026-12-08，r22完整复核）：** GPU3的第一阶段O/M0/M1于13:13:02正常完成；45阶段、76摘要、71终态/1088 Tensor与冻结参考exact，267单元无skip，10次reset及原资源门槛通过。监视829样本/1658查询正常STOPPED，约1.19GB制品已取回。共同Host终点已统一；组合第二次检查在M1中约17.255µs，但局部插桩扰动明显，普通O两组排名反转，不能归因完整请求差额或宣称净收益。无新实验，等待下一步讨论。详见[结果§16.36](analysis/co_design/03_system_research_convergence_and_timeline_review.md#1636-r22完整复核额外检查可定位普通请求因果贡献尚未闭合2026-12-08)。

**前轮实现记录（2026-12-08，当时未启动）：** 已实现三条Graph路径的O/M0/M1观测，统一到后继norm终点，保留原验证、资源监视与完整计费；共28测量请求的调度仅已准备。CPU回归236通过、31项CUDA检查跳过，监视器故障注入24通过；真实模型、扰动和因果归因仍Unknown。未部署或运行远端任务，也未实现新优化候选。详见[实现与复审§16.34](analysis/co_design/03_system_research_convergence_and_timeline_review.md#1634-第一阶段host-om0m1实现与本地复审2026-12-08)。

**前次离线进展（2026-12-08）：** r21的108中心点已导出事件表、依赖DAG和分开的资源/请求账本。T中FFN先入队及组合通常提前完成局部GPU工作，M中原定义的Host区间通常增长，但其跨路径终点不等价，不能直接解释为新增Host工作或普通请求差额。72/72辅助消费者的ready Event可由同stream后续活动给出完成上界，均在消费者到达前就绪。普通O关键路径、精确交接成本及资源竞争仍Unknown。保留原件和fixed基线，未补测；下一步由用户决定。详见[离线结果§16.33](analysis/co_design/03_system_research_convergence_and_timeline_review.md#1633-r21事件级离线补齐局部完成提前host推进及消费者边界2026-12-08)。

**当前结果（2026-12-07，r21最小O/M/T完整复核）：** GPU3于15:43:03正常结束103阶段、120请求；113份实际终态共1760个Tensor与冻结参考逐值一致，原数值/无oracle/14次重置检查通过。监视器正常STOPPED，1546样本/3092查询，无gap/query failure/foreign，207次gate通过；467份制品约1.77GB已取回。12份Trace/108个中心点从SQLite复算一致：deferred与辅助Graph无主stream Kernel交叠，FFN先入队与组合分别有8/18、16/18点与FFN交叠；四路辅助72/72点的评分/成熟均早于下一同层消费者到达下界约47—54ms结束。Graph显著缩短M中的Predictor提交窗口，同stream Graph也呈O改善方向，支持提交组织收益；组合实际交叠仍未带来O净收益。每路仅2次O，Full为首尾锚点；T完整请求扰动+72.5%—82.2%，不能替代r19普通配对结果。精确消费者stall、资源竞争和完整因果成本仍Unknown，本轮未启动新实验。详见[系统报告§16.31](analysis/co_design/03_system_research_convergence_and_timeline_review.md#1631-r21完成复核graph提交收益与真实重叠的分离)。

**前次结果（2026-12-07，r19已复核）：** GPU3的r18完整功能验证通过后，r19六路普通配对性能已正常完成；12份实际终态180个Tensor exact，120次请求的原门槛及资源监视通过。Predictor MLP Graph相对原deferred的Decode改善138.111ms、完整请求改善119.102ms，六组均改善；但相对fixed的请求差异区间跨零，相对Full仍慢1.880%。所有Sparse完整请求均0/6组相对Full回本，FFN先入队及组合尚无可靠收益。完整制品已取回，统计复算一致；保留fixed基线，历史GPU4数值故障和机制归因仍Unknown，没有启动新实验。见[结果§16.29](analysis/co_design/03_system_research_convergence_and_timeline_review.md#1629-r19结果graph改善原deferred尚未取得相对full的净收益)。

**历史定位状态（2026-12-03）：** r8四个teacher-prefix诊断正常完成，但U181—186的7506项Tensor比较全exact，未捕获首差。r9随后在自然P捕获U182漂移，局部收窄为L0 QKV/Graph一致、native L1新KV已不同；fixed自身也失败，整请求CONTROL_UNMATCHED。r10与r11未复现该局部差异。r12因解包路径错误在smoke导入前停止；独立r13修正部署后GPU复制smoke通过，首P完成48×257端点Trace且NO_TRIGGER，但请求后资源门槛发现外部PID891934而停止，fixed未运行，整轮不完整。尚无具体首算子或模型修复，完整六路验证未完成，性能保持关闭。见[定位记录§16.8起](analysis/co_design/03_system_research_convergence_and_timeline_review.md#168-r8复核连续六调用未捕获差异不能宣布修复)。

**此前完成（2026-12-02）：** 有界post辅助分支四路实验已完成并取回复核，111份摘要、23份终态/344个Tensor和运行源码完整一致；真实三层选择及生效边界保持。
六组普通请求中延后汇合比立即汇合多30.944ms，名义95%配对区间[1.147,60.741]ms；相对fixed无改善证据，相对Full慢2.441%、0/6请求回本。
随后按新授权完成并行原因调查，46个请求的736个终态Tensor一致，两份执行源码快照各自与对应启动归档一致。真实Kernel捕获的54个中心选点均是前端已结束、后继模型才开始Host提交；两种较小完成探针各36点共同支持提交组织限制。
当前Host仍在原hook内逐算子提交完整评分/成熟再推进模型，换Stream和延后join没有形成预期重叠，却新增复制和事件交接。Nsight局部扰动44%—59%，不能推广为所有普通步零重叠；旧30.944ms的精确归因仍未闭合。
保留fixed与原普通统计，未开发新调度优化；完整证据及研究判断见[系统研究报告§14.4—14.8](analysis/co_design/03_system_research_convergence_and_timeline_review.md#144-完成情况功能复核与证据位置)。
此前已完成真实Qwen3三层接管的完整请求O/Trace采集与制品审查。
六请求、四套Trace、终态及源码一致；独立冷进程单次O的Full／fixed post请求为9761.967／11276.806ms，
存在Host背景差异，不能与旧常驻预热结果混算。Trace扰动较大但仍可支持机制与资源分析；
三层KV池减少69.37%、真实Replay活动减少，普通请求的完整因果成本账本尚未闭合。
保留fixed基线；本轮范围之外的优化、实验和RTL不自动启动。
新对话先读[项目总览](analysis/project_overview_20261111.md)及[系统研究收敛与结果审查§12](analysis/co_design/03_system_research_convergence_and_timeline_review.md#12-r2完成制品审查与系统结果分析2026-12-01)；
[后续研究报告§31—33](analysis/co_design/02_streaming_execution_and_system_followup.md#31-成本与收益联合判断选定层cache所有权的有界验证)保留此前常驻预热与评分分支证据。
下文历史进展中的“影子”“未来表”“待实施”等按当时章节理解，不作为当前状态或执行授权。

Phase I 的研究主线 Route-A 保留 KVzap 的原始 mask：在 KV 创建时预测，在最近的 hot window 内保护 KV，成熟后丢弃不保留的项，将保留项整理为按 layer/KV head 管理的 packed pages，供后续 decode 读取。项目还研究了其他模型、SnapKV 和官方训练 DMS 的适用边界；这些前端的选择时机、生命周期和对照标准并不相同。

当前开展 **Phase II：软件—硬件协同探索**，以 KVzap / FastKVzip-derived 的共同保存策略为主线：
成熟 KEEP 不撤销、DROP 不复活，官方 fixed-budget 保留作对照；先明确系统/硬件输入、Attention 与软件管理需求，
将专用稀疏 KV 搬运引擎作为待验证候选。入口为[算法抽象与系统需求定义](analysis/co_design/01_algorithm_abstraction_and_system_requirements.md)，
逐项区分 Verified、Proposed、Unknown；已有最小软件参考，候选硬件尚未实现，旧 Route-A 报告与结果继续保留。
最新执行方式记录见[流式执行与系统协同后续研究](analysis/co_design/02_streaming_execution_and_system_followup.md):
§8保留C槽复用结论;§10.6_§10.11已复核A固定来源登记／GPU填槽共同提交的同轮四路径结果.
node01 GPU7真实4K/257步6,180次FA检查通过;新Sparse稳态耗时比旧C降低26%_39%/比同轮新Full降低19%_39%,
但计入初始化与首步构图后的257步总费用尚未稳定回本.大额构图Host区间包含Torch2.7无条件GC,具体归因待验证.
仍是完整轨迹预登记的条件重放,未接入在线模型;原基线/算法选择和依赖环境保持不变,不与此前SXM结果混算.
后续报告§11.3_§11.7已复核同机GPU7的4K/4096步四路径结果:98,316次目标FA检查与95,208条成熟链通过.
新Sparse相对新Full稳态耗时降低17.7%／4.4%／21.2%,但计入双方启动／构图后总时间仍高2.1%／3.8%／1.4%,截至4096步未稳定回本.
双方构图均约657_671ms;Sparse首步前额外准备约41_43ms尚未完全被后续节省抵消.保持条件重放及动态频率边界,本轮未继续优化.
后续报告§12记录测量进程的有界proof清理与GC／框架清理／Graph捕获分项入口:本地32项检查通过,执行路径与KEEP不变.
4096步完整／精简proof同轮对照已准备并同步node01;因GPU占用尚未启动远程测量,暂无新的性能结论.
2026-11-26改在algorithm GPU4完成独立复验，完整结果已取回复核（后续报告§12.6—§12.10）：108／98,316次短／长目标FA检查、95,208条成熟链及72个显存窗口通过。
完整／精简proof各32组同轮对照未见一致后端提速；Torch2.10默认入口GC均为0，两模式Graph约2.30—2.90ms，不能把跨环境下降归给清理。
精简模式登记Sparse稳态比登记Full快17.4%／4.1%／20.2%，计入启动后的4096步总费用仍高5.9%／15.9%／3.9%，尚未稳定回本；执行及依赖未改变，本轮未继续优化。
协同研究的 Phase 1（算法抽象与需求）已在首版范围内通过设计复核，形成逻辑接口v0、Consumer与执行合同依据；
设计仍标为Proposed。Phase 2首个KVzap最小软件闭环已完成有界功能验证：原生post-hook、真实Q/K/V/mask、
3层15调用及30次FA同集合数值检查通过，结果见主报告§9。随后Boolean/Index Gather两条GPU基线在相同输入上通过正确性，
4个短场景已有分项/完整计时与显存峰值，见§10；后续持久更新和累计费用见§12，系统/硬件收益尚未验证。
§11进一步完成A100上的192-token重放及真实4096/16384输入：90项两路径正确性检查通过，计时按组交替，
保留event/wall、allocator峰值与同期GPU状态。长输入来自另一条真实缓存文本，独立于原45条LongBench；
16k部分场景Index反而更慢，不能从短输入确定统一胜者。
§11.7—§11.8解释Packing与Full-KV的区别及尚未验证的跨步均摊；下一步建议为KVzap持久Cache与更新基线，
先验证连续帧正确性、再计首次整理/历史重建与后续读取总成本。随后已获执行授权，§12新增持久更新/compact采集，
相关CPU测试39项通过；远程已有4步及4k/16k各128步实验全部完成，三路径2340项GPU正确性检查通过。
直接PyTorch持久更新在8/32/128步均未回本；其重复历史复制及CPU准备仍计费，结果限于源已就绪的重放，非GPU上界或完整部署收益。
§13已完成CPU位置/集合/上传/筛选/拼接与FA分项诊断，780步插桩路径精确对应，相关CPU测试49项通过。
高保留层17主要受CPU历史集合/位置维护影响；已提出Tensor化最小优化，尚未实施，不能把直接参考的费用当作硬件机会。
2026-11-17阶段汇总与后续顺序见主报告§7.6：软件闭环有界通过、三路径初测及诊断完成；合理GPU基线、统一Cache维护成本及回本判断仍待完成。
随后§14首步CPU位置/集合Tensor化复测完成，保留相同GPU复制；2340项同集合检查通过，高保留层17相对旧Python的同轮配对128步时间比为4k 3.462×/16k 7.844×，持久路径仍未回本。
§15直接写出也已完成74项CPU及远程正确性/计时：逻辑复制减少，但全部已测配对前缀更慢；当前持久性能配置保留`--position-mode tensor --write-mode concat`，direct留作复制/峰值诊断。
§16—§17完成统一计费合同、Paged Consumer及整页cold＋有界tail增量参考；111项CPU检查、5835项五路径GPU数值检查通过，真实257步完成3072条新生记录成熟→后继读取链；该轮只做功能验证。本地为正式记录，Drive仅作讨论中介。
§18独立测量现已全部结束并复核：相关CPU检查137项，4步/257步分别60/3855项GPU检查通过，初始化、源维护、更新和Attention统一计费，正式60个独立峰值窗口释放自洽。
单个真实4k请求三层的257步累计wall中位数为Full-KV约36—37ms、Index117—134ms、Boolean132—136ms、concat467—539ms、Paged666—672ms，所有已测Sparse前缀均未实现时间回本。
Paged主要改善私有显存；层17峰值增量为11.21MiB，Full-KV为17.30MiB、concat为29.99MiB。声明合同内已实现公平比较，当前Paged分项瓶颈、最佳GPU实现、整模型收益和硬件空间仍未确定；本轮复核未启动新实验。
**GPU软件基线已在上述范围建立**，负结果同样有效；Phase 2后续是瓶颈分析、必要优化和硬件机会判断。
§19已复用同一4k/257步输入完成Paged分项诊断：144项CPU检查、12＋771项真实插桩/普通/独立raw检查通过，原§18基线保留。
CPU生命周期处理和tail多小操作的Host提交费用显著；层17插桩Host分组中位数为CPU371ms、tail175ms、FA调用35ms。
首8步实际设备活动确认多次index/length上传、tail cat/write及Consumer同步；分项含插桩和运行扰动，不能当可消除比例。
最小方案先处理CPU snapshot/plan重复工作，再考虑metadata复用；尚未应用优化，KVzap选择、生效边界和依赖环境不变。
§20随后按用户授权实施一次限定的CPU去重：合并归约、复用keep_count及去掉可严格推导的重复检查；必要输入/生命周期检查保留，未混改Consumer或GPU tail。
相关CPU检查161项、4步＋257步共783项真实对照通过；257步同轮30个配对中29个更快，三层同组耗时下降中位约3.97%/3.97%/3.15%。
plan下降但validate与初始化未受益，短输出不保证更快；GPU数据操作/复制账/显存完全相同。保留这次有限正收益版本并停止本轮，不覆盖原基线或继续微调。
§21分析去重后的CPU管理、细碎提交/同步与tail处理，明确软件/引擎分工；已具备条件性硬件架构可行性探索输入，先比较软件批任务＋GPU与相同软件策略＋专用引擎的完整成本，不把剩余Host时间当硬件预算，暂不写RTL。
§22完成收敛工作包A：职责调查、两口径Consumer调用诊断、必要工作量与合法依赖；86项CPU和234项真实FA检查通过。
原4k/257轨迹30选点中，metadata-ready Sparse varlen约98—104µs，Full kvcache约47—48µs，尚无正的局部消费余量。
这是当轮varlen/kvcache混合入口的热重复API区间；后续同入口结果见§22.7，不能归为kernel/生命周期结论。
§22.7同入口对照现已完成，88项CPU和234项新FA检查通过；同轮Paged kvcache prepared约29—39µs、Full约45—48µs，
30点配对毛余量转正约8.6—18.8µs，说明此前大额负余量主要受入口实现/调度影响。wrapper含准备后仅余−1.4—7.3µs，
高保留层四点为负；完整tail更新及初始化未计入该局部窗口，不宣称生命周期回本，本轮不进入B。
随后按用户授权进入§23工作包B：一版native单成熟记录、8head批量PyTorch更新及共同capacity-bound kvcache已接通，
114项相关CPU检查通过；完整结果已取回复核，small48＋正式3084项GPU检查、3072条目标链及84个独立显存窗口通过。
真实4k/257步三层的同轮累计wall为Full22.7—29.5ms、Index116.0—141.9ms、原Paged616.0—748.3ms、Batch160.3—207.7ms。
Batch相对原Paged同组快3.6—3.9倍，但仍慢于Index及Full；已测Sparse/Full的288配对全部更慢，没有时间回本。
Batch私有峰值6.35/14.65/5.64MiB，低于Full17.30MiB，却比原Paged高约3.2—3.4MiB；源仍驻留，不是整模型显存结果。
局部任务/GPU状态减少CPU组织和上传，但固定scratch使KV显式写入增加；每步KEEP为8字节，非bit packing，动态nonzero仍计费。
B首版声明合同内比较及有界验收完成，旧结果保留；不把改善全归GPU/硬件，也不当最优GPU下界。B复核时未继续优化或进入C/RTL。
随后§24完成工作包C离线条件预算：保留B初始化、软件任务与Consumer，重建同任务逻辑读写、时间上限及资源成本，不继续优化GPU。
257步存在模型可行区域；保留B初始化时4步即使后续免费也不能胜Full。软件/交接延迟及共享HBM平台仍Unknown，结论为条件继续，未证明硬件收益或进入RTL。
§25随后完成B完整257步分项：147项CPU检查、24＋1542项新raw数值检查及对应Frozen精确对照通过。
同轮普通Batch仍约慢6.8—6.9倍；CPU任务约30µs/步，主要Host调用组是KV索引/状态和整理。
完整Decode trace为Full每步5个kernel、Batch42个kernel＋2次小copy，Attention设备活动减少但额外更新活动更多。
固定scratch、整tail重写和非融合操作属于实现选择，不据此认定GPU固有瓶颈或硬件收益；本轮仅诊断，未优化GPU/改环境/开发RTL。
2026-11-23将Drive讨论第十五节落实到主报告§7.6/§26：已有功能/诊断基线及合同内公平比较保留，当时竞争性验收为Competitive Baseline Pending；当前Local有界验收与冻结见§27.10。
新增正确性、完整计费、实现代表性、瓶颈归因、可复现范围五Gate；不要求GPU必须胜Full或优化到极限。
下一项采用KVzap＋连续布局＋FastKVzip现有CUDA追加helper，单列同布局Torch/helper控制和Full/Index/Batch系统对照。
§26.8已在algorithm_new的fastkvzip会话核查既有Python/Torch/FA/helper导入及sm_80二进制；可复用远程环境，无需先重编译，实际GPU正确性仍待验证。
§26.9完成本地接入及193项CPU检查，新增helper-validate/helper-bench和system/append两种模式；未运行真实helper/FA或新Benchmark。
实现后检查8张远程A100均有其他进程，没有完全空闲卡；后续先小规模GPU正确性，再完整验证和计时，不将CPU替身通过当CUDA验收。
§26.10记录2026-11-24在GPU6启动连续Tensor/helper两组对照；§26.11已取回复核完整结果：72项小验证、4,626项完整raw检查及72个私有峰值窗口通过。
同布局helper相对Torch的257步wall减少26.5%—29.4%；system中helper约147—169ms，仍为同轮Full约6.33—7.16倍，已测前缀未回本。层17 helper峰值30.04MiB高于Full17.30MiB；该候选没有分项Profiler，不把源码历史复制直接当时间瓶颈。
2026-11-24的Paged有界调整见§27：标量规则、三个Triton kernel及第三步状态/Attention交接收口已完成。151项CPU回归、本地12项GPU检查通过；A100真实4k输入的4/257步分别12/771项检查及3,072条生命周期链通过，另6次无逐步验证回读的序列终态检查通过。Local旧索引辅助状态已清理，原Batch更新不变；随后性能结果见§27.9。
§27.9已取回复核GPU7三路径完整结果：257步单层Full约23ms、原Batch约163ms、Local Triton约61ms。Local相对Batch约快2.66—2.69倍，仍耗时约为Full的2.60倍；已测前缀未回本，私有峰值下降。首次JIT隔离与合同内公平比较通过；原始trace确认每步42→5个kernel，Host/提交费用仍突出，诊断扰动与Driver API归属限制已记录。未继续优化。
**§29阶段结论（2026-11-24）：** §29固定上下文C/D对照已完整取回复核：4步/257步分别168/10,794项逐步数值检查、各21次无逐步observer终态及84个私有峰值窗口通过。C同CPU输入下，257步原Local约61ms、固定入口约58ms，配对改善约5.8%，仍约为原Full的2.42倍；D设备决定条件重放约52—53ms，同设备控制约54—55ms，同组Full约27ms，仍未稳定回本。C的新Full约27ms，慢于约24ms的原Full，不能将其当最强对照；D不是在线predictor接入，也未与原Full同组比较。GPU更新仍为三个kernel，D消除了逐步上传同步但未消除提交费用；21份trace的共同U3—U257窗口闭合，早期Full活动缺失已标明。详见主报告§29.4—§29.8。本轮有界验证完成，§27.10冻结基线和r1失败保留，不继续优化或进入RTL。
**当前工作（2026-11-24）：** 用户已授权§30单步CUDA Graph有界验证。固定输入槽/设备位置的Full与Sparse普通提交/Graph四路径及两条原路径桥接入口已实现；本地真实Triton＋GPU reader替身的41项功能回归通过。远程`algorithm_new`的`kvzap-graph-1124:validate-r1`已在GPU0通过实际FA的层17四步验证（48次逐步数值检查、6次无逐步observer终态），三层257步完整验证已结束并取回复核（9,252次逐步数值检查、18次无逐步observer终态通过）。node01正式性能测量未启动；其共享负载功能结果不作性能证据。algorithm的独立SXM复验已完成六路径正确性、计时、显存与诊断复核，详见§30.7；两机结果分别保存。原选择、生效边界、局部更新规则和依赖环境不变。
**远程目录（2026-11-24迁移）：** `algorithm_new`上的当前源码位于`/home/myserver/san/zsy/zsy_2/kvpress/`，历史输入/代码快照/结果位于其`analysis/experiments/phase2/`。原`Cache/KVzap_Phase2`已整体迁出；历史报告中的旧地址按主报告§30.4映射，不再向Cache写入项目代码或实验结果。
**双机选卡：** 后续新GPU任务同时检查`algorithm`与`algorithm_new`。`algorithm`现有kvpress环境已通过Torch/Triton/FA扩展及Graph/Paged接口检查，GPU6/7在环境检查时空闲；随后GPU6实际Graph复验见§30.7。换机须先同步材料、重新通过正确性，再将六路径放在同卡同环境配对，详见主报告§30.5。
**SXM复验（已完成复核）：** `algorithm` GPU6（A100-SXM4-40GB）的六路径流水线于2026-11-24北京时间21:15结束。9,252次完整逐步检查及18次终态与node01证据一致，18个显存预检和72个正式窗口通过；24组同卡配对中，Sparse Graph的steady较同接口Eager降低约70%—73%，但257步总费用仍高于Full Graph。初始化长尾保留，在线predictor和更长输出未验证。详见主报告§30.7。
**长Decode验证（2026-11-25已复核）：** `algorithm` GPU6完成4k输入＋4096步真实采集及六路径同卡对照；147,456项逐步检查、95,208条完整成熟链及18＋144个显存窗口通过，首次JIT隔离。Sparse Graph总费用相对原Full配对中位降低约16%—19%，但比Full Graph仍高约16%—21%；扣初始化后的配对比率为0.9875/1.1053/0.9938（层0/17/35），尚无稳定稀疏独有回本。初始化随4096输入登记/决定准备增长，不能按旧257轮固定费用外推。模型采集峰值约16.59GiB，40GB卡足够；详见主报告§30.9。此次只取回复核，未继续优化或启动实验。
**流式入口（2026-11-25小规模功能通过）：** 新context仅接初始状态、容量预算及当前Q/K/V/前驱KEEP，不登记未来输入或决定表；保留页布局、三个kernel及Consumer。70项本地功能检查通过；algorithm GPU6固定B=257，真实4k输入分别执行4/130步，48/1560项逐步FA检查、各12次无observer终态及24条完整新生链通过，同Full/同Sparse与冻结路径等价。该轮未做性能测量，测试feeder仍有CPU提取/H2D成本。后续记录转入[流式执行与系统协同后续研究](analysis/co_design/02_streaming_execution_and_system_followup.md)，历史报告保留。
**流式性能对照（2026-11-25已复核）：** 同一GPU6、4k/257步四条Graph路径完成144/9,252项短/完整逐步检查、各24次无observer终态、3,072条新生链及12个私有显存窗口。24组同轮配对中，Streaming Full比Frozen Full总费用降低约7%—8%；Streaming Sparse则增加约45%—51%，没有净改善。首步之前两者均减少，但当前Sparse feeder增加256次CPU KEEP提取/阻塞H2D及持续交接；实际GPU仍是3更新＋2FA kernel，设备活动接近。共同离线准备另列，首次JIT与诊断隔离；本轮比较同CPU决定起点的完整后端/feeder，并非同device-ready producer或在线模型。详见新报告§5；冻结结果保留，本次仅取回复核，停止优化与新实验。
**GPU KEEP同轮控制(2026-11-25已完整复核):** algorithm GPU6的五路径30组对照/20组诊断和15个显存窗口通过;完整10,794个逐步检查/27个无observer终态/3,072条成熟链通过.GPU feeder的单份决定表准备/上传均计费,相对CPU feeder总后端费用降低26.9%_30.2%,但仍比Frozen Sparse高3.5%_10.7%/比Streaming Full高40.4%_44.5%,没有时间回本.逐步KEEP H2D/同步消失,设备仍为3更新＋2FA;剩余输入交接与局部更新都占成本,显存基本不变.首次JIT隔离,公共离线准备另列,长尾和一处U1 memcpy trace缺口保留;详见[新报告§6](analysis/co_design/02_streaming_execution_and_system_followup.md#65-完整取回正确性与计费验收).本次未改代码/启动新实验或接在线模型.
FastKVzip-derived后置为迁移/兼容性验证，不作为KVzap启动或核心验收前提，未迁移前不宣称跨算法实证兼容。
derived生成精度由其他对话验证，本项目引用结果并保留同集合实现数值检查。

已有结果表明指定样本存在逻辑压缩与条件性的存储机会；离线 byte/cycle 模型不是实测加速。现有 RTL 是研究原型，持续 decode、完整系统成本及统一时序仍未闭合。具体结果、适用范围和重要负结果见[项目总览](analysis/project_overview_20261111.md)和 [R1—R6](analysis/algorithm_reports/)。

## 目录结构

| 路径 | 用途 |
| --- | --- |
| [kvpress/presses/](kvpress/presses/) | 基于 KVPress 的算法和模型接口；包括 KVzap、SnapKV 以及 KVzap 路径使用的 DMSPress |
| [kvpress/research/](kvpress/research/) | 离线研究的共享计算：packing、调度、生命周期、Route-A 软件参考、资源模型和跨前端分析 |
| [tools/](tools/) | 模型采集、已有 trace 重放、模拟和结果输出的命令行入口；[download_model_cache.py](tools/download_model_cache.py) 用于下载模型缓存 |
| [tests/](tests/) | 现有算法、trace、模拟和软件参考测试 |
| [pilot_inputs/](pilot_inputs/) | 本地 pilot 请求和准备信息；部分输入可能不在其他 checkout 中 |
| [traces/](traces/) | predictor score/mask 等 trace；`traces/pilots/` 存放本地 pilot 请求的 trace |
| [analysis/experiments/](analysis/experiments/) | 历史实验结果与中间数据，按实验目录保存 |
| [analysis/algorithm_reports/](analysis/algorithm_reports/) | 算法阶段六份研究报告 R1—R6 |
| [analysis/hardware_reports/](analysis/hardware_reports/) | 架构、RTL、成本及面积/时序复盘 H1—H4 |
| [hardware/route_a/](hardware/route_a/) | 现有 Route-A Chisel/RTL 原型及相关实验；不是完整系统实现 |
| [papers/](papers/) | 论文资料，本地 `KVzap.pdf` 是原论文 |
| `.local/server/` | 本机服务器访问说明，不纳入 Git |

`pilot_inputs/`、`traces/` 和 `analysis/experiments/` 中的大部分生成数据受 `.gitignore` 规则影响，**不能假定克隆仓库就包含它们**。开始实验前先确认需要的模型权重、请求和输入数据已经在运行机器上。原始实验输出不要覆盖；入口通常要求输出目录不存在。

## 研究主线与入口

下表中的脚本从仓库根目录以 `python -m tools.<脚本名>` 运行；具体参数使用 `--help` 查看。

| 研究问题 | 主要计算或功能 | 常用入口 |
| --- | --- | --- |
| KVzap 复现与 trace | [KVzapPress](kvpress/presses/kvzap_press.py)、[trace.py](kvpress/trace.py) | [run_kvzap_baseline.py](tools/run_kvzap_baseline.py)、[export_kvzap_predictor_trace.py](tools/export_kvzap_predictor_trace.py)、[analyze_kvzap_trace.py](tools/analyze_kvzap_trace.py) |
| 协同研究软件闭环与GPU Cache基线 | [sparse_kv.py](kvpress/research/sparse_kv.py)、[sparse_kv_attention.py](kvpress/research/sparse_kv_attention.py)、[sparse_kv_gather.py](kvpress/research/sparse_kv_gather.py)、[sparse_kv_persistent.py](kvpress/research/sparse_kv_persistent.py)、[sparse_kv_paged.py](kvpress/research/sparse_kv_paged.py) | [run_kvzap_software_loop.py](tools/run_kvzap_software_loop.py)、[run_kvzap_gather_baseline.py](tools/run_kvzap_gather_baseline.py)、[run_kvzap_persistent_baseline.py](tools/run_kvzap_persistent_baseline.py)、[run_kvzap_incremental_reference.py](tools/run_kvzap_incremental_reference.py)；真实输入及执行范围见主报告§9—§19 |
| 同任务专用引擎的条件预算 | 冻结B逐步长度/计费结果，保留软件/交接与有效服务率敏感性；非硬件实测 | [analyze_kvzap_batch_engine_budget.py](tools/analyze_kvzap_batch_engine_budget.py)；范围、成本和否决线见主报告§24 |
| B完整轨迹分项诊断 | 冻结普通对照＋Host hook＋完整Decode设备归因，保留所有原基线 | [profile_kvzap_batch_b.py](tools/profile_kvzap_batch_b.py)；实际结果、扰动和限制见主报告§25 |
| 连续布局＋CUDA追加helper | KVzap原选择/生效边界；共享DROP筛选及metadata的Torch/helper控制 | [run_kvzap_incremental_reference.py](tools/run_kvzap_incremental_reference.py)的`helper-validate`/`helper-bench`，`--helper-comparison system\|append`；真实验证及完整计时/峰值已复核，分项未测，见§26.11 |
| packed-page 容量 | [packing.py](kvpress/research/packing.py) | [simulate_kvzap_packed_pages.py](tools/simulate_kvzap_packed_pages.py) |
| 调度模拟 | [scheduling.py](kvpress/research/scheduling.py) | [simulate_kvzap_route_a1_scheduler.py](tools/simulate_kvzap_route_a1_scheduler.py) |
| decode 生命周期与摊销 | [lifecycle.py](kvpress/research/lifecycle.py)、[amortization.py](kvpress/research/amortization.py) | [run_kvzap_decode_lifecycle_trace.py](tools/run_kvzap_decode_lifecycle_trace.py)、[replay_kvzap_decode_lifecycle_pages.py](tools/replay_kvzap_decode_lifecycle_pages.py)、[simulate_kvzap_route_a3_traffic.py](tools/simulate_kvzap_route_a3_traffic.py) |
| Route-A 软件功能参考 | [route_a.py](kvpress/research/route_a.py)、[route_a_policy_backend.py](kvpress/route_a_policy_backend.py) | [run_kvzap_route_a4_reference.py](tools/run_kvzap_route_a4_reference.py)、[run_kvzap_route_a40_policy_gate.py](tools/run_kvzap_route_a40_policy_gate.py) |
| pending、metadata 与成本 | [pending.py](kvpress/research/pending.py)、[metadata.py](kvpress/research/metadata.py)、[cost.py](kvpress/research/cost.py) | [simulate_kvzap_route_a410_queue_contract.py](tools/simulate_kvzap_route_a410_queue_contract.py)、[simulate_kvzap_route_a4122_metadata_cycle_energy.py](tools/simulate_kvzap_route_a4122_metadata_cycle_energy.py)、[analyze_kvzap_route_a4141_accounted_net_benefit_ledger.py](tools/analyze_kvzap_route_a4141_accounted_net_benefit_ledger.py) |
| 跨模型与前端 | [cross_frontend.py](kvpress/research/cross_frontend.py)、[snapkv.py](kvpress/research/snapkv.py)、[dms.py](kvpress/research/dms.py) | [analyze_cross_frontend_c3_commonality.py](tools/analyze_cross_frontend_c3_commonality.py)、[analyze_snapkv_route_a_p1_packed_opportunity.py](tools/analyze_snapkv_route_a_p1_packed_opportunity.py)、[run_dms_route_a_m4_active_resident_attention_gate.py](tools/run_dms_route_a_m4_active_resident_attention_gate.py) |

生命周期采集在真实模型的 dense 生成过程中只读观察 predictor；后续 page、admission 和流量由软件重放或模型计算。Route-A 软件参考比较相同 mask 下的 attention 组织；无模型参考不是性能实现。SnapKV 的已有证据主要覆盖 terminal prefill，官方 DMS 检查使用原生活跃槽位顺序，不能直接当成 KVzap 的 append-only packed cold。

## 小规模验证

以下命令使用当前仓库的 `.venv`，不下载模型或修改环境；在其他机器上需要先有与项目依赖兼容的 Python 环境。所有命令均从仓库根目录运行。

先检查 packing、调度和 Route-A 软件参考：

```bash
.venv/bin/python -m pytest -q \
  tests/test_simulate_kvzap_packed_pages.py \
  tests/test_simulate_kvzap_route_a1_scheduler.py \
  tests/test_kvzap_route_a4_reference.py

.venv/bin/python -m tools.run_kvzap_route_a4_reference
```

第二条命令用确定性小样例比较分源 attention 合并与同一保留记录的 dense 计算；它不加载真实模型，也不测量速度。

如本地有下列 LongBench core v1 的单条 predictor trace，可以运行一次 A0 容量重放和 A1 调度模拟。输出写入新建的临时目录，不覆盖已有结果：

```bash
trace_dir=traces/pilots/longbench_core_v1_shard0/requests/00010_longbench__multi_news__row000144_04bbfd3c93
output_root=$(mktemp -d /tmp/kvzap-study-XXXXXX)

.venv/bin/python -m tools.simulate_kvzap_packed_pages "$trace_dir" \
  --page-tokens 64 --output-dir "$output_root/a0" &&
.venv/bin/python -m tools.simulate_kvzap_route_a1_scheduler \
  --a0-dir "$output_root/a0" --page-tokens 64 --pe-counts 8 \
  --batch-sizes 1 --output-dir "$output_root/a1"

printf '结果目录：%s\n' "$output_root"
```

A0 输出逐请求、逐 layer/head 的页容量及汇总；A1 输出逐 layer、batch 和策略汇总。A1 是按声明参数执行的离线模拟，单条 trace 的结果不代表真实服务延迟或吞吐。A0 接受的 predictor-only trace schema 以脚本校验为准；早期 Gate-A 的 `kvzap-predictor-trace-1.0` 不能直接用于此入口。

## 后续实验

- 对新模型或请求采集 trace 时，先通过对应入口的 `--help` 确认参数，并用小样本检查模型、predictor、mask 和输出位置；真实模型运行需要相应权重与计算资源。
- 原始输入、旧实验数据和报告分开保存；新实验使用新输出目录，避免覆盖已有结果。
- 模型观察、软件功能、声明参数下的模拟、综合和真实系统测量分别报告。逻辑压缩或模型中的 bytes/cycles 节省不能直接称为物理显存、HBM 流量或端到端加速。
- 已退役的历史脚本可从 Git 历史查看或恢复；旧硬件 scoreboard 的部分 Python 参考已退役，不能直接假定旧验证链仍可运行。
