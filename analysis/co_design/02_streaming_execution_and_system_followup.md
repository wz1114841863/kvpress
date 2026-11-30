# KVzap流式执行与系统协同后续研究

更新：2026-11-30。本文接续[算法抽象与系统需求报告](01_algorithm_abstraction_and_system_requirements.md)§30.10，
记录后续实现和验证；原报告保留Phase 1设计、Phase 2历史实验及冻结基线，不迁移或覆盖历史结果。
沿用Verified（代码/实验已有证据）、Proposed（设计建议）、Unknown（未验证）标记。

**当前状态与暂停边界（§31—33，2026-11-30）：** 已完成真实Qwen3选定三层的Sparse Attention接管，
移除被接管层的原生历史Cache副本，保留当前GPU生产者、A固定出口／后端Graph、C槽复用和固定W128分数环。
没有未来KEEP表或未来QKV登记；post(t)仍在U(t+1)消费，其余33层保持原生Full。
窗口融合与固定Host交接已确认局部Host窗口减少，但尚未确认稳定普通请求收益（§32.13）。
评分提前同stream／辅助stream的功能与4K／257步四路对照已完成：Full／fixed post／pre_serial／pre_aux的
完整请求均值8483.872／8649.649／8669.962／8717.724ms，三种Sparse均0/6回本（§33.7）。
保留fixed post作为本轮较好的Sparse基线；辅助stream候选保留为功能与负结果证据，不替换基线。
**用户要求暂时暂停后续优化；当前仅收束文档与讨论，不启动新实现、实验或RTL。**
§33.8补充stream、显存和研究边界；本地报告／原始制品为事实依据，Drive仅用于讨论。

**阅读说明：** 下列摘要保留各阶段当时的结果与授权范围，按引用章节理解；旧“影子验证”“未来表”“待启动”等状态
不代表当前实现。当前进度先读本段及§31—33，不自动恢复历史段落中的“下一步”。

**历史前端审查（§23，仅当时源码与已有结果）：** 已拆分KVzap评分、W128成熟判断、原生mask支撑和后端交接。
约440µs是当前整段选择前端的同步窗口；独立诊断的分项有明显插桩影响，且没有predictor kernel trace，不能称为纯MLP时间。
确认每步`.to(...).eval()`、Prefill标量判定、score FIFO拼接和累计mask索引是不同工作；C槽复用已经计入后端，不重复计费。
建议先做同stream的有限状态与准备工作收口，并保留原生mask作为明确计费的影子支撑；之后才判别评分与主计算并行的净收益。
评分只依赖当前层Attention输入hidden states，但当前接口仅支持同stream；跨stream、纯评分成本及净改善均为Unknown。
本轮只更新本文与总览，未改执行代码、依赖、选择／生效边界，未启动模型、GPU实验或测试；冻结§22基线保留。

**历史研究方向（§19—20，Drive第二十一节讨论后）：** 检验固定真实生产者出口与单次Graph，
验证稳定生产／发布／消费合同能否减少完整链条的交接与提交成本，并观察Sparse相对同样改进的Full净差额。
Graph是验证工具，系统收益与硬件增量分别证明；不以单次提交本身作为研究贡献。
§20记录远端5.0.0源码核对与最小设计；§21已实现可选固定出口与一次后端Graph，Full／Sparse对称接入。
原4／130步真实模型对照共1608次FA比较通过，QKV／DROP、生成token及终态一致；已增加生产者分段计费入口。
原staged／fused基线、W128、C布局和依赖保留。§22的4K／257步同轮对照已完整取回复核：3132次实际FA比较通过，
固定出口使Full后端稳态费用降低37%—48%、Sparse降低45%—48%，各24/24个层×组改善；
同样改进后Sparse在层0／17／35稳态快18.27%／1.90%／15.26%，但计初始化、首步及长尾仍无稳定257步回本。
QKV与DMS生产窗口各增加约18—22µs/层/步，不能只看后端缩短；本次发现最终`commit_post`未单列计费，完整在线账尚未闭合。
独立显存进程中Sparse相对Full的allocated峰值少35.049MiB，固定出口自身多37.5KiB；均为三层影子后端范围。
本轮只复核并更新记录，未修改执行代码或启动新实验；详细数据、冷启动归属和比较边界见§22.4—22.9。

**四路径计时结论（§18，已完整复核）：** algorithm GPU4的4K／257步staged／fused各Full／Sparse对照于20:27:37退出0。
3132次实际FA比较通过；8组普通计时及4组独立诊断完整取回。融合使Full稳态费用降低约12%—13%、Sparse降低约19%—24%；
同样融合后，Sparse在层0／35稳态快约5.9%／7.0%，层17慢约2.6%。计初始化、首步与全部长尾后尚无稳定257步回本。
约0.48秒首次执行费用随四路首位轮换，不能归为Sparse独有或纯Graph构建；全部样本保留，平衡轮换总账见§18.6。
当前可比范围仍是同步隔离后端服务，原生producer另计，未替换模型或证明在线TPOT。本轮只取回复核与更新报告，未继续优化。

**当前供给融合（§17，2026-11-26已验收）：** 新增可选`--fused-supply`，Full／Sparse对称使用一次当前QKV供给kernel，
Sparse在其中消费前驱GPU DROP并写KEEP；取消K/V连续中间副本、独立KEEP发布kernel及二次KEEP复制。
没有未来表或来源登记，仍为“供给kernel＋既有Graph”两次Host提交，未声称恢复旧A单次Graph。
本地93项检查通过；algorithm GPU4的192-token、B160、4／130步新旧路径真实模型／FA校验于20:08:17退出0，
1608次实际FA比较通过，新旧token、post、数值误差记录与终态一致。冻结基线、C及原生选择保留；
§17当轮未运行性能实验；后续同轮性能与回本边界见§18。

**前轮结论（§6完整复核）：** GPU KEEP重放相对CPU feeder使完整后端费用降低约27%—30%，
准备/上传均已计入，但仍比Frozen Sparse慢约3.5%—10.7%、比Streaming Full慢约40%—45%。
逐步CPU往返是重要测试负担，剩余差距还包括安全输入交接和真实局部更新；尚未接入在线predictor。

**审查判断（§7，源码审查／Proposed）：** 暂停逐热点优化，先审查工作为何必须发生。
DROP后的128行搬移来自保持物理时间顺序的布局选择，不能作为KVzap必要成本。
优先建议一次C类“更新—消费表示”判别：检查能否以有界近期槽映射复用DROP位置，同时让现有Consumer直接读取无空洞有效前缀。
§7记录当时的设计建议和停止点，不代表候选已验证。

**C阶段结论（§8.4—§8.8完整复核）：** C槽复用在真实4K/257、三层的原选择和数值门槛下通过，
无需读前重排即可取消128行后缀搬移；设备更新活动减少约52%—53%，私有allocated峰值各少0.494MiB。
但完整wall相对原有序Sparse只小幅改善约0.2%—0.7%，steady反而高约0.4%—0.6%，仍比同轮Full慢41%—44%。
本轮证明该搬移可避免、设备更新可减负，未得到明显完整时延收益；不继续逐点优化或启动后续实验。

**交接审查（§9，仅源码与已有trace）：** 当前Graph没有包含输入供给；每步仍由Host分别提交3次QKV D2D、
Sparse另1次KEEP D2D，再提交Graph。可以研究固定生产者缓冲区与提交边界，但必须同时计入生产者填槽、就绪及复用依赖，
且让Full获得相同通用改进。尚未证明这些费用能全部删除，或真实在线执行会取得同等收益。

**A实现进展（§10）：** 已新增固定来源登记＋GPU填槽的条件重放入口，Full与C Sparse都可将填槽、更新和Attention
放入同一个Graph；来源登记／地址表／KEEP表及填槽工作均计费。49项本地相关检查通过；algorithm GPU6真实4K输入的
4/130步四路径验收完成，分别108/3,132次实际FA数值检查（含终态）通过，24条新生记录成熟链闭合。
该次为功能验收；后续性能结果见下段，旧基线和更新kernel保持原样。

**257步结论（§10.6—§10.11已完整复核）：** node01 GPU7同轮对照中，A使Sparse稳态每步费用减少26%—39%，
新Sparse相对同轮新Full稳态快19%—39%，三层各32组均更快。257步完整总费用仍未稳定回本；
本轮首步Graph构建范围约101—187ms，主要时间落在框架进入capture前的Host区间，源码包含PyTorch2.7无条件GC。
这不是纯GPU构图或KV算法必要成本，但全部保留计费。四路径功能、费用核对及JIT隔离通过；
仍是预登记完整轨迹的条件重放，不能推导在线模型收益，也不与此前SXM／Torch2.10结果混算。

**node01长输出结论（§11.3—§11.7完整复核）：** 同机GPU7真实4K/4096四路径正确性与测量结束。
新Sparse相对新Full稳态耗时降低17.7%／4.4%／21.2%，31/32、32/32、32/32组更快；
但4096步完整总费用仍高2.1%／3.8%／1.4%，未达到预先登记的稳定回本条件。
双方构图均约657—671ms且已计费；新Sparse首步前比新Full多约41—43ms，后续节省尚未完全抵消。
大额框架capture与离线登记不能视为算法必要成本，本轮也未独立归因；输入轨迹、容量与频率均不宜和旧257结果直接混算。

**最新初始化诊断（§13.5—§13.9已复核）：** algorithm GPU4同一4K/4096步普通计时复现Sparse额外初始化
约34.54—35.56ms。独立诊断定位：CPU未来KEEP表准备约29.69—30.09ms，约占同组初始化差额的85%—87%；
KV Gather独占Host诊断范围约0.57—0.58ms。未来来源登记约33ms由Full/Sparse共同承担。
插桩使Sparse初始化增加约1.33—1.63ms，不能将分项直接拼成上一轮的精确差额或纯GPU时间。
完整4096步仍未回本；本轮完成费用定位，未优化初始化／KEEP路径，也未验证在线producer成本。

**最新结果（§14.5—§14.9，2026-11-26已完整复核）：** algorithm同一GPU4的4K／4096步原生KEEP三路径对照已完成。
81／73,737次短／长目标FA检查、95,208条成熟链、270个普通样本、432个诊断样本及9个显存窗口核对通过。
新Sparse相对旧Snapshot Sparse完整费用减少约19.17／20.51／18.90ms，三层均30/30组更快，稳态基本不变；
CPU KEEP准备约30—32ms降至12.3—12.6ms。计双方启动后，层0／35在4096步终点比Full快约4.7%／7.0%，
29/30、28/30组更快；层17仍慢约5.5%。2048步中位数均未回本，只能称两层终点收益，不能确定持续回本长度。
未来KEEP表／QKV登记仍保留完整计费，在线producer与硬件增量收益未验证；本轮只取回解析，没有启动新实验。

**后续真实生产者接入（§15，2026-11-26）：** 新增当前GPU Q/K/V与原生post DROP的同stream交接，
不接受完整未来KEEP表或QKV来源登记，复用C槽布局、更新kernel与Consumer。本地45项相关功能检查通过，
本地Attention为reader stub；algorithm GPU4的192-token、B160、4／130步真实模型＋FA功能验证已完成并取回复核，
12＋390次实际FA检查通过，短长公共前缀完全一致，首个Decode出生记录的24条head身份链闭合。
这是实时影子后端，原生Cache／logits仍是模型主路径；没有新的性能或完整在线替换结论，冻结基线保留。

**后续双路径计时入口（§16，现已完成远程复核）：** 新增真实当前GPU输入下的Full／C Sparse对照，
分离validate／first_jit／bench／profile，默认不执行实验。Full与Sparse共用当前行适配，
初始Packing、首次Graph、KEEP发布／消费和排空保留计费；predictor初始化及原生前端单列，
双方串行隔离服务时间不解释为整模型生成时延。本地81项联合检查通过；远程结果见下段及§16.7—§16.11。

**真实输入双路径结果（§16.7—§16.11，2026-11-26完整复核）：** algorithm GPU4的
`kvzap:live-compare-1126-gpu4`于19:29:36退出0；192-token／4与130步、4K／257步共2346次实际FA比较通过，
当前GPU Q/K/V和post KEEP完成同stream交接，无未来KEEP表／QKV来源登记；原生Cache仍驱动模型轨迹。
正式4轮中，三层的完整隔离后端服务账均比同轮Full高。U2—257的step＋post中位数，
Full约190—191µs，Sparse约202—214µs；Sparse Attention设备活动约12—25µs，Full约32µs，
但Sparse多出的KEEP发布与消费交接抵消了节省。KV池缩小约37%—88%，不是私有显存峰值测量。
独立首编译及后续cache计数检查通过，但首进程Sparse Graph warmup仍有约0.49秒长尾，已完整计费；
部分短kernel／复制活动漏记，诊断不能作为完整GPU费用分解。没有证明在线生成加速或专用硬件收益。
本轮只取回复核和更新记录，冻结基线、选择、生效边界及依赖环境保留，未启动新实验。

## 1. 本轮目标与保留边界

**Verified（用户授权）：** 实现不依赖完整未来轨迹的流式入口，分离容量上限B与实际输出长度N，先做小规模正确性验证。
保持原KVzap选择、生效边界、P256/W128页布局、三个局部更新kernel和既有FlashAttention Consumer；
不做动态页管理、性能测量、新模型采集、依赖修改或RTL。

**Verified（历史起点，非本轮结果）：** 原报告§30.9已复核4k输入＋4096步六路径重放。
Sparse Graph相对Full Graph尚无稳定总时间回本；初始化混入全部未来输入登记/KEEP决定表准备。
页池按最坏KEEP情况为每head连续预留；Consumer查页表，writer按连续head区域寻址。
这些历史结论保留，本轮不通过改变计费边界改写其结果。

**Proposed（本轮验收目标）：** 证明后端context只依赖初始状态、固定规格、B和当前步输入；
实际N可以在B以内停止。允许结果只有接口/功能进展，不预设执行更快。

## 2. 已实现的流式入口

**Verified（代码）：** 新增[StreamingKVExecution](../../kvpress/research/sparse_kv_streaming.py)，
冻结`GraphKVExecution`、`ResidentKVExecution`、Page实现、Triton kernel和DMS/KVzap选择代码未改。
这六个文件已与上一轮长Decode源码快照逐字节比较一致。
新类直接复用冻结设备步骤、输入视图检查和post提交规则，另实现当前输入驱动的构造、交接、延迟构图与结束。

逻辑调用为：

```python
context = StreamingKVExecution(
    initial_state, mode="sparse_stream_graph", q_heads=32,
    scale=128 ** -0.5, capacity_budget=B, initial_post_version=1,
)
# 每次仅提供当前ready的数据；实际结束长度不传给context。
output = context.execute(
    call, predecessor_post_version, q, new_k, new_v,
    keep_cuda=previous_post_keep, mature_position=mature_position,
)
# 下游Reader先在owner stream排队读取output，再允许后续覆盖。
context.commit_post(call, current_post_version)
# EOS或资源上限结束后；不执行N+1整理。
context.finish()
```

示例中的KEEP仅适用于第二次及之后的Sparse调用；U1传`None`，内部使用全KEEP。
Full不接收成熟KEEP。新入口支持Full/Sparse各自Graph与Eager模式，Eager仅用于基本功能对照。

| 项目 | 当前实现与边界 |
|---|---|
| 构造输入 | 当前初始state、固定shape/dtype/scale、初始post版本和B；没有`layer`、未来frames或完整KEEP表 |
| 容量与停止 | B必须与初始Backing预留一致；允许0≤N≤B；超限拒绝，不偷偷扩容、不按容量撤销成熟KEEP |
| 当前输入 | 每步接收Q、新K/V；Sparse U2起接GPU bool[H] KEEP、成熟位置和前驱post版本 |
| 原边界 | 初始prefill post已经落实；U1追加位置L；U(t≥2)落实post(t−1)对L+t−130的决定，再追加L+t−1 |
| 输入检查 | 当前shape/dtype/device/别名及call/post/owner stream/容量检查；没有重新评分、全历史Snapshot扫描或热路径GPU回读 |
| 数据交接 | 保留3次QKV staging及Sparse每步8B KEEP D2D；U1使用内部8B全KEEP，不从未来轨迹取决定 |
| 临时来源生命周期 | source在copy范围内`record_stream(owner)`，context不持有整段或当前外部Tensor引用；数据必须已在owner stream就绪，record_stream不替代ready依赖 |
| 首次Graph | 构造时不建图；首次真实输入stage后建图，保留整池快照、3次预热和4次恢复，再正式执行U1 |
| 首次staging差别 | 新路径先把U1输入stage一次再构图，构图内部不重复stage；旧路径初始化stage加U1再次stage的记录保留，不谎称所有构建复制数相同 |
| 输出与结束 | 下一replay复用output槽；同stream下游Reader须先排队，finish在末post提交后排空owner并关闭；state保留供终态审查，随后对象释放 |

**Verified（仍存在的成本）：** 初始Packing、固定容量页池、position sidecar、Graph整池快照与恢复、
输入检查/copy/record_stream、三个kernel和Attention全部保留。构造不再遍历未来N步，不代表容量相关成本不随B增长。
延迟构图没有消除构图费用；本轮不报告性能数字。

## 3. 正确性入口与验证边界

**Verified（代码）：** 新增[正确性入口](../../tools/run_kvzap_streaming_validation.py)，只支持验证参数，
没有bench/profile入口。复用原真实输入的Adapter、raw K/V、位置、Dense Attention reference和cold witness。
四条路径为Frozen Full Graph、Frozen Sparse Graph、Streaming Full Graph、Streaming Sparse Graph。
Frozen控制按原方式登记B份输入，实际仅执行N步；Streaming context不接收这些未来输入。
Full只与Full、Sparse只与Sparse核对冻结等价，不要求Full与Sparse不同保留集合产生相同Attention输出。

**Verified（feeder合同）：** 测试driver从上一post的真实CPU集合提取本次成熟KEEP，再上传GPU并交给新runtime；
记录提取次数与H2D payload，runtime另记录D2D和QKV staging payload。
这条功能feeder与旧D整段设备决定表的性能合同不同；它不是在线predictor，也不证明准备或交接免费。
虽然driver为了冻结控制持有B帧，runtime只接当前数据；后续若计时，所有feeder成本必须单列并进入相应完整账。

**Verified（本地验证）：**

- 新增[流式功能测试](../../tests/test_sparse_kv_streaming.py)25项：固定B=130下N=0/4/130，延迟构图初态恢复、
  KEEP/DROP、成熟位置、封页、cold不变、K/V身份、旧Reader顺序、非法交接、短生命周期来源及私有资源释放。
- 与冻结Graph、Resident和Local Triton相关测试合计70项通过（15.69s）；使用现有RTX3060 Laptop、真实Triton更新和可捕获GPU reader替身。
  本地没有FlashAttention，不能把该结果表述为实际FA数值验收。
- 新入口语法、CLI帮助和文档diff检查通过；没有安装依赖。
- 日志：`analysis/experiments/co_design_kvzap_streaming_20261125_r1/local_validation.log`。

**Verified（远端执行与完成）：** 同时检查algorithm与algorithm_new后，选择algorithm GPU6，
UUID `GPU-e5ad0498-3fcf-09c3-043d-2cb5aebb5e70`；启动前无其他compute PID、空闲40,313MiB。
复用该机kvpress `.venv`（Torch2.10.0+cu128、Triton3.6.0、FA2.8.3.post1）及已有真实4k/257输入。
独立tmux为`kvzap-stream-1125:gpu6`，根目录为
`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261125_streaming_r1/`。
`code/`保存运行快照，`run/`保存日志、环境/资源与退出码，`4/validation/`与`130/validation/`保存结果。
流程固定B=257，先N=4三层四路径，再N=130三层四路径；任何失败即停，没有性能阶段。
服务器日志记录4步于11:12:39、130步于11:13:24通过，随后退出0；结果已取回本地
`analysis/experiments/co_design_kvzap_streaming_20261125_r1/received/`。
取回工具提示远端文件mtime领先本地约1—3分钟，原始时间戳保留；本轮不据两机时间戳计算执行性能。

**Verified（逐项结果复核）：**

| 真实输入验证 | 容量B | 实际N | 三层四路径逐步检查 | 无observer终态 | 完整新生生命周期链 |
|---|---:|---:|---:|---:|---:|
| 短检查 | 257 | 4 | 48通过 | 12通过 | 尚未达到新生记录成熟并被下次Attention消费的边界 |
| 成熟边界检查 | 257 | 130 | 1560通过 | 12通过 | 24通过，每层8条 |

逐项核对finite、K/V精确复制、原位置及原数值门槛，最大绝对Attention误差0.0625，
没有放宽原来“FA误差≤2×同输入PyTorch舍入误差”的要求。每条路径的call连续；
Frozen与Streaming的同Full、同Sparse逐步数值记录及canonical存储/生命周期账本完全相同。
没有据此声称Attention输出逐位一致或Full与Sparse的不同集合相等。
N=130只完整消费了每head第1条新生记录的成熟决定；层0/17该目标链覆盖KEEP/DROP，层35该目标只有DROP，
不能称这次小验证覆盖全部head的双分支。更广的定向边界与封页由本地功能测试补充，完整长输出尚未重验。

实际执行账本确认：新context的`registered_future_input_views=0`、`decision_tape_bytes=0`，B均为257，
执行数分别为4/130，末post为9/261；每个context仅建1个Graph并分别replay 4/130次，构图恢复4次。
每层每路径QKV staging payload分别49,152/1,597,440B；Sparse runtime的KEEP D2D分别32/1040B。
功能feeder另执行3/129次前驱KEEP提取和24/1032B H2D，首步使用内部sentinel。
这些实际准备/复制没有消失；功能账本将其明确保留，没有生成速度或峰值显存结论。

**Verified（本轮有界验收）：** 流式执行入口及小规模真实Attention正确性通过；
固定容量下零步/早停/满容量、当前输入生命周期和拒绝非法交接有本地功能证据，
固定B=257而实际N=4/130的真实数值、前驱链和冻结等价有A100/FA证据。
停止在功能验收，不自动启动性能测量或动态页管理。

## 4. 已知限制与停止点

**Unknown：** 真实模型/predictor生产者直接输出到稳定槽、跨stream接入、实际在线KEEP生产费用、
在线初始化/持续执行的净时间变化、动态页池、Graph跨请求复用与减少恢复写集的收益。
保存轨迹下的4k/257步完整费用已在§5完成测量，不将它推广为在线结果。
当前固定Page预留和三个kernel不变，已有逻辑稀疏与物理容量利用率差距仍存在。

**Proposed（功能验收时的后续计划，现已获得下节测量授权）：** 同预算、同输入供给起点的流式/冻结Full和Sparse对照，
分别统计重放准备、资源建立、首步构图、交接/执行与退出排空；不将成本移动当加速。
真实producer直写、动态Page管理和tail新布局分别决定，不顺带引入完整Serving或旧Route-A硬件生命周期体系。

## 5. 冻结版与流式版Graph的同口径测量

### 5.1 授权、计费与验收边界

**Verified（2026-11-25用户授权）：** 复用已有真实4k/257步输入，比较Frozen Full/Sparse Graph和Streaming Full/Sparse Graph。
固定容量B=257，正式执行N=257；先短正确性、完整正确性，再测量。保持算法、native post生效边界、Page布局、
三个更新kernel和Attention Consumer；不修改冻结实现、不做动态页管理或新模型采集。

**Verified（本轮实际测量合同；验收见§5.3—§5.8）：**

- 共同起点是保存的真实CPU选择结果，以及共同准备的初始K/V与逐步Q/新增K/V。共同Adapter重放和QKV上传
  单独计时、记录字节；不将这一离线准备描述为在线免费输入，也不重复分摊成路径自己的费用。
- 路径总费用从私有state/context建立之前开始，到第N次Attention及post完成、owner stream排空为止。
  Frozen的未来输入登记、CPU KEEP提取/stack/整表H2D在初始化内；Streaming的当前KEEP提取/H2D在每步内，
  二者均进入完整账。QKV staging、KEEP D2D、合法性检查、提交、更新、Attention、post及必要同步全部保留。
- 四条路径共享相同GPU、环境、B/N、真实Q/K/V、轮换顺序、冷allocator和同步选点；
  Full全量保留，Sparse两版保持相同选择与生效边界。
  普通计时记录配对wall/event；event包含Host提交间隙，不等于GPU忙碌时间。首次JIT/代码加载单列，
  正式样本仍支付新context的分配、Graph预热/capture/恢复费用。
- 同时记录初始化结束、U1结束及4/128/130/257步结束。Frozen在初始化构图，Streaming在U1构图，
  因此净改善以总费用判定；稳定执行统一比较U1之后的256步，不能直接比较两者的“total减初始化”。
- 分项诊断独立于普通总计时：区分state/context建立、当前feeder提取/H2D、输入检查、QKV staging、KEEP交接、
  Graph replay提交、post与退出排空。Graph内部构建时间与外层context/首步时间有包含关系，不相加；
  Host调用跨度、CUDA时间区间与实际设备活动也不相加。插桩扰动用普通/插桩配对保留。

**Unknown（测量前）：** 新接口能否降低完整费用、首步之前的实际净变化、逐步CPU feeder是否抵消减少登记的收益。
Frozen采用一次整表上传而当前Streaming feeder采用逐步上传，两者可比较同一CPU决定起点的完整实现费用，
但不能据此单独归因“流式context”的收益，也不是相同device-ready producer的微基准。
当前`.to(device)`保留默认阻塞行为；其Host跨度可能包含等待前序GPU工作，不能全当8B传输或带宽成本。
真实设备predictor接入、完全在线QKV生产、动态Page及更长输出的结果仍未验证。

**Proposed（验收）：** 新测量runner与已有正确性入口同集合/位置/KV/Attention一致，普通与插桩路径一致，
无observer终态和账本一致；计时不夹带逐步验证回读，不遗漏feeder和结束排空，不把初始化迁移当加速；
报告同组配对差值/比率、分项扰动、GPU状态和结论范围。负结果同样保留，不自动继续优化。

### 5.2 实现、检查与执行登记

**Verified（代码与本地检查）：** 新增独立[测量入口](../../tools/run_kvzap_streaming_comparison.py)，
复用原正确性入口/数值oracle及统计工具，不修改任何执行runtime。新增
[计费合同测试](../../tests/test_kvzap_streaming_timing.py)6项，与旧Graph计时回归合计10项通过（7.61s）。
其中2项使用真实Triton与GPU Reader替身，覆盖B=6/N=4四路径普通/插桩、当前输入、完整账本与终点前排空；
不是实际FlashAttention验收。其余检查覆盖逐样本配对、U1后稳态、构图费用迁移及feeder上传计费。
初次测试出现测试oracle未截取N步原始数据的问题，修正测试切片后通过，runtime未改变。
语法、CLI帮助、shell语法与diff检查通过。Graph/Resident/Paged/Triton/Streaming及DMS/KVzap七个源文件
与上轮流式功能源码快照逐字节相同。

**Verified（启动与完成）：** 已同时检查algorithm与algorithm_new，选择仍空闲的algorithm GPU6，
UUID `GPU-e5ad0498-3fcf-09c3-043d-2cb5aebb5e70`、A100-SXM4-40GB，复用原`.venv`：
Torch2.10.0+cu128、Triton3.6.0、FA2.8.3.post1。新独立tmux为`kvzap-stream-perf-1125:gpu6`，
根目录为`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261125_streaming_performance_r1/`。
`code/`保留运行快照，`run/`记录阶段、日志、GPU状态/进程、环境和退出码；输入继续使用原
`inputs/kvzap_native_4k_257/attention_inputs.pt`，不重新采集模型、不复制大输入。
流水线为独立首次JIT、N=4/B=257正确性、N=257/B=257正确性、24组普通四路径计时、
16组八种普通/插桩组合诊断与独立trace；每层四路径另做1次完整私有显存窗口。
任何步骤失败即停止；固定层0/17/35、同卡与环境，不跨轮拼接Full对照。
本地入口/快照/脚本位于`analysis/experiments/co_design_kvzap_streaming_performance_20261125_r1/`。
流水线于北京时间2026-11-25 11:27:20开始，11:33:30全部结束，退出0。后续按用户授权取回
`run/`、`first_jit/`、`4/`、`257/`的完整摘要、日志和12份trace到该本地目录的`received/`，
本次只做离线复核与文档更新，没有继续优化、运行测试或启动GPU实验。

### 5.3 完整正确性、计费与首次JIT复核

**Verified（实际FA与原始KV证据）：**

| 实际N，统一B=257 | 原正确性入口 | 新普通runner | 新插桩runner | 无observer终态 | 唯一完整新生链 |
|---|---:|---:|---:|---:|---:|
| 4 | 48通过 | 48通过 | 48通过 | 24通过 | 尚未到成熟消费边界 |
| 257 | 3,084通过 | 3,084通过 | 3,084通过 | 24通过 | 3,072通过 |

逐项检查finite、精确K/V、原位置、native前驱链与原Attention误差门槛，四路径普通/插桩记录和旧入口一致。
257步最大绝对误差0.125，最大误差/允许门槛为1.0；层17 Sparse call248的误差与允许值同为0.015625，
各实现一致且没有放宽门槛。这里证明原数值准则及记录等价，不声称每份FA输出另做了逐位相等验证。
原入口检查、新普通检查和新插桩检查合计分别144/9,252次；无observer的24次包含原入口12次和新入口12次，
没有把重复验证算作更多独立请求。

288个正式样本（3层×24组×4路径）和384个诊断样本（3层×16组×8种普通/插桩组合）
逐项匹配正确性证明中的完整账本与feeder记录。每context为1个Graph、257次replay、3次warmup、4次restore、末post515；
没有N+1物理整理。QKV逐步staging每层每路径3,158,016B。
Frozen Sparse初始化准备257×8=2,056B KEEP表，运行时D2D为2,056B，构图另有8B复制；
Streaming Sparse逐步提取/上传256次，共2,048B，运行时D2D仍2,056B（含U1内部全KEEP）。
由此确认成本没有因把feeder移出context而漏记。

**Verified（首次JIT隔离）：** 独立空缓存进程中，Frozen Full首context/U1/排空共1,329.014ms、
Frozen Sparse为1,138.124ms，编译项0→2→5；之后Streaming Full/Sparse为4.460/7.441ms，均5→5，
复用了前面已编译的相同kernel。不能拿这四个数宣称流式独立cold-start快几百倍，也不是纯编译时间。
正式bench和profile各层的编译项均5→5；全轨迹预热在正式样本之外，但每个样本仍新建Graph并支付构图/恢复费用。

依据：[4步正确性](../experiments/co_design_kvzap_streaming_performance_20261125_r1/received/4/validation/summary.json)、
[257步正确性](../experiments/co_design_kvzap_streaming_performance_20261125_r1/received/257/validation/summary.json)、
[首次JIT](../experiments/co_design_kvzap_streaming_performance_20261125_r1/received/first_jit/summary.json)。

### 5.4 普通计时：启动改善不等于完整Sparse改善

**Verified（24组普通样本）：** 下表除每步列为µs外，其余为ms中位数。Graph构建是**包含项**：
Frozen包含在初始化中，Streaming包含在U1中，不能再加到总数。
首步增量是各样本U1检查点减初始化检查点；稳定执行是各样本终点减U1检查点，再除256。
各列独立取中位数，不能相加或相减复算其他列。完整费用含当前feeder及结束排空，公共离线准备另见§5.6。

| 层 | 路径 | 初始化 | 首步增量 | 累计完成U1 | Graph构建（已包含） | U2—257每步µs | 257步总wall / event |
|---:|---|---:|---:|---:|---:|---:|---:|
| 0 | Frozen Full | 4.343 | 0.120 | 4.463 | 2.272 | 46.950 | 16.487 / 16.493 |
| 0 | Frozen Sparse | 8.979 | 0.116 | 9.118 | 2.534 | 43.975 | 20.439 / 20.443 |
| 0 | Streaming Full | 0.803 | 2.402 | 3.223 | 2.222 | 47.223 | 15.330 / 15.336 |
| 0 | Streaming Sparse | 3.145 | 2.654 | 5.851 | 2.500 | 96.894 | 30.649 / 30.627 |
| 17 | Frozen Full | 4.796 | 0.118 | 4.921 | 2.239 | 46.832 | 16.918 / 16.922 |
| 17 | Frozen Sparse | 9.295 | 0.119 | 9.413 | 2.405 | 47.175 | 21.493 / 21.497 |
| 17 | Streaming Full | 1.241 | 2.391 | 3.634 | 2.204 | 47.095 | 15.692 / 15.696 |
| 17 | Streaming Sparse | 3.598 | 2.507 | 6.115 | 2.360 | 102.054 | 32.269 / 32.271 |
| 35 | Frozen Full | 4.598 | 0.119 | 4.717 | 2.274 | 46.884 | 16.733 / 16.737 |
| 35 | Frozen Sparse | 10.632 | 0.113 | 10.751 | 2.532 | 43.864 | 21.884 / 21.887 |
| 35 | Streaming Full | 0.790 | 2.397 | 3.212 | 2.213 | 47.274 | 15.350 / 15.355 |
| 35 | Streaming Sparse | 3.484 | 2.868 | 6.438 | 2.701 | 97.515 | 31.536 / 31.541 |

层17构图内部Host中位数（µs）：

| 路径 | 快照及输入就绪 | 3次预热/恢复 | capture | 最终恢复 | 构建总数 |
|---|---:|---:|---:|---:|---:|
| Frozen Full | 349.470 | 819.161 | 944.400 | 83.871 | 2,239.311 |
| Frozen Sparse | 352.930 | 942.766 | 969.316 | 89.450 | 2,405.407 |
| Streaming Full | 306.021 | 814.291 | 953.011 | 83.385 | 2,204.286 |
| Streaming Sparse | 319.920 | 931.620 | 972.690 | 89.230 | 2,360.142 |

构建总数还含流/Graph对象建立等间隙，上述子项分别取中位数；延迟构图没有消除这约2.2—2.7ms。

**Verified（同组配对，非两个中位数相除）：**

| 总费用比较 | 层0 / 层17 / 层35比率 | 配对差额中位数ms，层0 / 17 / 35 | 更快组数，各24组 |
|---|---|---|---|
| Streaming Full / Frozen Full | 0.9288 / 0.9281 / 0.9173 | −1.172 / −1.214 / −1.368 | 22 / 20 / 20 |
| Streaming Sparse / Frozen Sparse | 1.5116 / 1.5027 / 1.4489 | +10.317 / +10.777 / +9.718 | 4 / 2 / 4 |
| Streaming Sparse / Streaming Full | 1.9924 / 2.0540 / 2.0517 | +15.263 / +16.517 / +16.187 | 1 / 2 / 4 |
| Frozen Sparse / Frozen Full | 1.2345 / 1.2664 / 1.3018 | +3.874 / +4.508 / +4.966 | 2 / 2 / 1 |

Full流式版本轮后端总费用确有约7%—8%的改善；累计完成U1节约约1.25—1.41ms，
后续每步反而略增0.29—0.39µs，收益主要来自启动阶段，不是每步kernel更快。
Sparse流式版累计完成U1节约约3.22—4.10ms，但后续每步增加52.84—54.77µs，最终慢约45%—51%。
它相对Frozen Sparse的4步前缀比率为0.668/0.679/0.628，128步已变为1.243/1.249/1.175；
短前缀优势不能推出延长输出必然获益。这里的前缀均来自统一B=257的一轮持续执行，不是不同容量的独立初始化。
两种Sparse相对各自Full的257步总费用均没有稳定回本；少数反向配对与长尾全部保留。

依据：[普通计时原始组与统计](../experiments/co_design_kvzap_streaming_performance_20261125_r1/received/257/benchmark/summary.json)。

### 5.5 分项诊断：新增费用位于供给与交接，设备工作基本不变

**Verified（独立Host插桩，不是普通计时拆账）：** 层17各阶段如下。每步列只覆盖U2—257，
Graph replay是Host提交跨度，不是GPU执行时间；`.to(device)`的Host跨度含框架/驱动及可能的前序GPU等待。

| Host阶段，µs/步 | Frozen Full | Frozen Sparse | Streaming Full | Streaming Sparse |
|---|---:|---:|---:|---:|
| CPU当前KEEP提取 | — | 初始化内 | — | 12.793 |
| 当前KEEP H2D调用 | — | 初始化内 | — | 22.957 |
| ready/形状/身份等检查 | 9.105 | 9.606 | 15.016 | 20.650 |
| QKV staging调用 | 30.366 | 30.611 | 35.396 | 38.338 |
| KEEP D2D调用 | — | 9.573 | — | 11.096 |
| Graph replay提交 | 10.065 | 10.173 | 10.172 | 12.163 |
| post提交 | 0.685 | 0.751 | 0.890 | 1.138 |

层17的256次流式KEEP提取累计Host中位数3.275ms、上传调用5.877ms；
另外两层分别为2.971/4.931ms与3.330/5.739ms。
一次最终排空Host中位数：层17四路径依次34.826/32.640/35.115/31.770µs，**不是每步开销**。
层0 Frozen Full诊断中该排空中位数为0.755ms，反映仍有待完成工作，保留该现象，不推广到普通样本。

初始化诊断中，层17state建立Host中位数依次1.267/4.162/1.085/4.141ms；
context建立为5.109/6.260/0.128/0.117ms。Frozen context包含Graph构建，Streaming的构建位于U1。
Frozen context逐样本扣其内部构建Host时间后，中位剩余约1.478ms（Full）/3.480ms（Sparse），
仍混合未来输入登记/检查、slots、Sparse整表KEEP提取/stack/H2D等。
**Unknown（分项精度）：** 本轮没有对Frozen整表feeder及这些构造操作分别打点，不能将该剩余数全部称为KEEP准备时间。

插桩与普通诊断配对的总费用比率中位数范围0.992—1.146；诊断轮本身也有漂移，
例如层17 Streaming Sparse的诊断普通路径为38.722ms，正式bench为32.269ms。
因此上表只能定位操作，不能相加重建正式32.269ms、计算可消除百分比，或和GPU活动相加。

**Verified（12份实际GPU trace）：** 按`cudaGraphLaunch` correlation关联
`stream_comparison::<call>::graph_replay`，每份都有连续U1—U257的257次launch，每次正好5个kernel：
3个更新和2个FA。排除state初始化、构图预热/capture/恢复，不把它们算成正式Decode设备工作。
层17正式replay及交接的设备活动累计如下，单位ms；这是独立trace的忙碌活动和，不是wall。

| 设备活动 | Frozen Full | Frozen Sparse | Streaming Full | Streaming Sparse |
|---|---:|---:|---:|---:|
| 3个更新kernel，共771次 | 1.432 | 2.414 | 1.433 | 2.430 |
| FA kernel，共514次 | 7.346 | 5.685 | 7.344 | 5.706 |
| QKV D2D，共771次 | 2.089 | 2.084 | 2.090 | 2.084 |
| KEEP D2D，共257次 | — | 0.472 | — | 0.474 |
| 当前KEEP H2D，共256次 | — | — | — | 0.351 |

Streaming Sparse的256次H2D总共只传2,048B；对应Host API还出现256次`cudaStreamSynchronize`，
该trace中这些同步调用累计Host约2.160ms，不能再与上面Host H2D总跨度相加。
层0/35也确认256次上传及同步，设备H2D活动约0.351/0.343ms；同类更新/Attention活动与冻结版本接近。
这支持“额外费用主要集中于当前CPU供给、检查、提交和同步交接”的判断，
**不支持**“8B传输受HBM带宽限制”或“局部更新kernel突然慢了一倍”。
流式入口每步重新验证临时输入并记录来源生命周期；Frozen预先登记整段输入，KEEP整表只上传一次，
二者设备计算相同但Host工作与流水关系不同。各项精确占普通时延差多少、在线GPU producer能省多少仍未证明。

依据：[Host诊断样本](../experiments/co_design_kvzap_streaming_performance_20261125_r1/received/257/profile/summary.json)，
同目录`layer_{0,17,35}_{full_slot_graph,sparse_slot_graph,full_stream_graph,sparse_stream_graph}_trace.json`。

### 5.6 公共准备、显存与资源状态

**Verified（离线公共准备，另列且不遗漏）：** bench进程读取整份保存轨迹CPU wall为1,727.767ms，一次。
共同Adapter重放/原始帧重建/初始及增量QKV上传合计，层0/17/35分别为1,269.544/892.433/1,024.217ms；
每层共同QKV payload为19,935,232B，driver持有257帧。
这些是每层一次的公共准备观察，未拆成纯H2D时间，也不是在线predictor或模型生成费用。
它们在§5.4候选后端表外，对四条路径同样处理；一次完整离线重放应加相应公共准备，文件加载只加一次，
不能再按24个计时样本重复收取。加入相同公共费不会改变配对绝对差额与排序，但改善百分比会明显缩小；
“Full改善7%—8%”仅指完整候选后端费用，不能称整份离线程序或LLM推理加速。

**Verified（独立显存窗口，allocated增量MiB）：**

| 路径 | 层0峰值 / 最终 | 层17峰值 / 最终 | 层35峰值 / 最终 |
|---|---:|---:|---:|
| Frozen Full | 34.3213 / 17.0254 | 34.3213 / 17.0254 | 34.3213 / 17.0254 |
| Streaming Full | 34.3213 / 17.0254 | 34.3213 / 17.0254 | 34.3213 / 17.0254 |
| Frozen Sparse | 6.3193 / 3.3276 | 22.6167 / 11.4526 | 5.7681 / 2.6929 |
| Streaming Sparse | 6.3174 / 3.3257 | 22.6147 / 11.4507 | 5.7661 / 2.6909 |

12个窗口释放后allocated全部回到各自基线；reserved缓存保留不是泄漏。
当前Sparse池仍为2.75/10.75/2.125MiB，两版相同；流式只少约2KiB决定表相关存储，
没有新的Page容量利用收益。以上排除共同输入与模型，只是私有后端峰值，包含Graph快照/池，不能当整模型显存节省。

**Verified（资源记录）：** 369条GPU状态采样、174组进程采样中，每组最多1个本任务compute PID，
5个顺序PID对应首次JIT、两次validation、bench、profile，未观察到同卡并发负载。
bench/profile采样SM均1,095MHz、显存频率1,215MHz；bench显存557—601MiB、温度40—41°C，没有显存压力。
未锁频，且采样不能排除短时干扰；其他卡有负载，也没有CPU调度trace来排除共享Host扰动。
正式wall/event基本贴近，最大绝对差188.004µs；所有长尾保留，单样本总时间最高91.251ms。
不能将长尾直接归因于外来GPU负载，也不能把24组小幅优势推广为跨请求、跨运行稳定收益。

依据：普通计时中的`memory`及`common_preparation`，
[`run/gpu_state.csv`](../experiments/co_design_kvzap_streaming_performance_20261125_r1/received/run/gpu_state.csv)、
[`run/gpu_process_samples.log`](../experiments/co_design_kvzap_streaming_performance_20261125_r1/received/run/gpu_process_samples.log)。

### 5.7 比较是否公平与本轮验收

**Verified（声明合同内通过）：** 四条路径同GPU6、同环境、同真实4k/257输入、同B=257；
Full两版均全量保留，Sparse两版保持相同KVzap决定/生效边界；Full两版之间、Sparse两版之间分别保持相同布局与更新kernel，
四路径复用相同Attention Consumer入口。各路径在24组的每个顺序位置出现6次。
初始化、各自feeder、首步构图、交接、执行、post、统一检查点及终端排空均计入，正确性与计时独立，
首次JIT和插桩不混入普通结果；同组配对与U1后稳定区间已独立重算一致。
因此可比较**同一保存CPU决定起点下，两套完整后端/feeder实现**，负结果不是因为删掉某一方费用。

**Unknown／明确不覆盖：** 两套feeder机制并不相同，Frozen一次整表上传、Streaming逐步阻塞上传；
本轮没有相同device-ready producer的纯context控制，不能把差异全部归于流式抽象本身。
真正在线predictor→KEEP、当前QKV生产、跨stream协同、整模型生成、其他请求/更长输出及动态Page均未验证。
原Full是相同保存轨迹上的全KV执行控制，不是另跑一个完整Full-KV模型生成。
冻结与流式基线均保留；这不是最优GPU下界或专用硬件收益证据。

### 5.8 直白结论与停止点

**Verified：** 流式化已经解决“后端必须知道全部未来输入”的接口依赖，也减少了第一步之前的工作，
但并没有自动把后端变快。Full没有逐步KEEP feeder，省下的启动费用大于新增检查/交接费用，257步有小幅净收益；
Sparse当前CPU feeder把一批决定拆成256次提取和上传，并增加逐步交接与检查，持续成本超过启动节省，完整费用更差。
GPU依然从较少KV的Attention读取中得到局部收益，三个更新kernel及页布局没有退回旧的40多个kernel重建路径。
新的负结果定位在这版流式供给/交接机制，不能据此否定成熟KEEP不撤销的策略或全部设备驻留流式方案。

**Proposed（研究解释，不授权实施）：** 后续若评估device-resident producer或其他交接方式，应保持现有数值、
完整计费和冻结控制，先区分在线必要工作与当前feeder实现选择；本轮不提出已量化的可消除预算。
按用户要求停止在完整取回、复核与本地文档更新，不继续优化、不启动新的实验或动态页管理。

## 6. GPU KEEP重放对照：隔离测试feeder与流式入口

### 6.1 研究问题与授权边界

**Verified（源码与前轮证据）：** KVzap predictor在GPU hidden states所在设备运行，DMS的成熟DROP mask也在GPU产生；
`run_kvzap_software_loop.py`为采集证据将其复制到CPU，§5流式性能入口再逐步提取/H2D。
这个往返属于测试feeder选择，不是`StreamingKVExecution`的要求。§5完整费用有效，
但同时改变了runtime入口和决定供给，不能据其45%—51%的劣化判断真实在线流式执行。
当前输入检查、来源生命周期维护等也改变了Host工作，不能把整个差额直接扣给H2D。

**Verified（2026-11-25用户授权）：** 实现GPU KEEP重放，保留冻结版及当前CPU feeder作同轮控制，
对称计入决定表准备/上传；先功能验证，再检查远程GPU、独立tmux运行。保持选择、生效边界、Page、
三个kernel及Consumer，不接完整在线模型、不改依赖或开展其他优化。

### 6.2 最小实现与完整计费

**Verified（代码）：** 增量修改[现有测量入口](../../tools/run_kvzap_streaming_comparison.py)，新增
`sparse_stream_gpu_graph`，runtime仍调用原`StreamingKVExecution(mode="sparse_stream_graph")`。
Frozen Graph/Resident、Streaming、Paged、Triton及DMS/KVzap共七个源文件与§5运行快照逐字节一致。
没有增加runtime接口、设备kernel、GPU mask评分或新的Page管理逻辑。

| 路径 | 决定供给及归属 | 计费 |
|---|---|---|
| `full_slot_graph` | 原Frozen Full | 原初始化/构图、每步执行、排空 |
| `sparse_slot_graph` | 原Frozen内部GPU表 | 初始化完整提取/stack/H2D/行视图；逐步8B D2D |
| `full_stream_graph` | 原Streaming Full | 原延迟构图、每步执行、排空 |
| `sparse_stream_graph` | 保留原CPU feeder | 每步提取/H2D，再8B D2D |
| `sparse_stream_gpu_graph` | **driver持有**GPU表，runtime只接当前行 | 初始化完整提取/stack/H2D/行视图；逐步取行、8B D2D |

新driver直接复用Frozen的`cpu_keep`提取规则，随后用相同的`torch.stack→to(device)→unbind`建立
单份`[B,H]`表及行view。全部操作发生在候选计时起点之后、初始化检查点之前，每个独立样本重新建立，
不免费借用公共预制表，也不给Frozen重复加一张表。B=257/H=8时初始上传2,056B，包含U1全KEEP行；
Streaming U1仍用内部sentinel，U2—U257从driver表取256个前驱决定，保留原post顺序和成熟位置。
新的逐步路径不从CPU快照提取KEEP、不做KEEP H2D；GPU行与runtime写槽分离，原D2D与`record_stream`继续计费。

GPU表和行view由driver保留到终态显存/账本观察之后，再随结果对象释放，避免提前释放让显存对比显得更低。
`feeder`独立记录表准备行数、初始上传字节及已消费GPU行数；runtime自身的future views与decision tape仍为0。
性能与正确性记录升级为schema2/独立合同，旧四路径结果和运行快照保留，不把旧proof当作本轮验收。

**Proposed（比较回答的问题）：** GPU-feeder Streaming对CPU-feeder Streaming隔离供给方式；
对Frozen Sparse比较同样一次GPU表准备/供给下的入口差异；对Streaming Full比较相应完整后端成本。
继续采用固定B=257/N=257、层0/17/35、同卡同环境、冷allocator、累计wall/event与U1后稳定区间，
首次JIT/诊断独立，公共离线输入准备另列。五路径采用30组轮换/反转，每个顺序位置6次；
普通/插桩共10种组合采用20组，每个位置2次。完整终态另做每层每路径一个私有显存窗口。

### 6.3 本地验证及远端验收计划

**Verified（本地功能）：** 扩展[现有计时测试](../../tests/test_kvzap_streaming_timing.py)，与旧Graph计时回归
合计13项通过（13.12s）。包括B=6/N=4五路径普通/插桩的K/V、输出与canonical账本一致；
独立前驱post推导的决定表行与Frozen规则相等；表准备在初始化检查点内、逐步无额外CPU提取/上传；
N=130热路径禁止CPU Tensor上传和GPU内容回读的检查通过，driver表释放检查通过；五路径顺序平衡通过。
GPU部分使用本地真实Triton＋Reader替身，不是实际FA验收，结果日志在
`analysis/experiments/co_design_kvzap_streaming_gpu_keep_20261125_r1/local_validation.log`。
语法、CLI帮助、shell语法与diff检查通过，未安装或更新依赖。

**Proposed（远端失败即停）：** 新runner以旧四路径正确性入口为oracle，对五路径普通/插桩逐步验证、
无observer终态、原位置/KV及原FA误差门槛做比对。新GPU表另从真实前驱post独立推导全部B行验证，
并检查runtime不持有未来frames/inputs/表。N=4、N=257验证均通过后才进入正式bench/profile；
普通样本、诊断与显存账本均必须匹配本轮proof，测量中不得新增JIT specialization。

**Unknown：** 相同GPU决定供给下，流式入口的完整净收益与剩余费用尚待本轮结果。
driver拥有保存轨迹和整表仍是条件重放，不是在线predictor；真实GPU成熟mask生产、原生前端动态索引维护、
跨stream接入和在线未知输出长度下的完整初始化成本仍未验证。此轮不重写保护窗口，不取消8B D2D，
不推断新硬件收益，也不开展动态页管理。

### 6.4 远端启动记录（结果待复核）

**Verified（资源与环境）：** 本地验证通过后同时检查algorithm与algorithm_new。
algorithm GPU6/7与algorithm_new GPU7空闲；选用与§5相同的algorithm GPU6，
UUID `GPU-e5ad0498-3fcf-09c3-043d-2cb5aebb5e70`、A100-SXM4-40GB、启动前空闲40,313MiB。
其余卡有任务，未干预其他进程。复查原输入仍在、原环境Torch2.10.0+cu128/Triton3.6.0/FA2.8.3.post1可导入。

**Verified（启动，不等于验收通过）：** 独立tmux为`kvzap-stream-gpukeep-1125:gpu6`，新根目录：
`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261125_streaming_gpu_keep_r1/`。
`code/`为本轮快照，`run/`保存环境、阶段、GPU状态/进程与退出码；`first_jit/`、`4/validation/`、
`257/validation/`、`257/benchmark/`、`257/profile/`分别存证据。继续读取原4k/257输入，旧结果不覆盖。
流水线依次首次JIT、4步验证、257步验证、30组五路径计时及15个独立显存窗口、20组普通/插桩诊断和15份trace。
每阶段失败即停；结果完整取回并核对前，尚不能声称GPU feeder获得了净性能改善。
本地脚本与快照在`analysis/experiments/co_design_kvzap_streaming_gpu_keep_20261125_r1/`。

**Verified（远端小规模结果已取回复核）：** 首次JIT阶段完成，4步真实FlashAttention验证通过，
覆盖层0/17/35、B=257、五路径普通/插桩与原四路径oracle，共168个逐步数值/KV检查、
27个无observer终态检查通过，保持原FA误差门槛。新GPU feeder每层257行均与独立前驱post推导一致；
本次实际消费3个成熟决定，热路径CPU提取与KEEP H2D均为0，初始化上传2,056B与Frozen一致。
已取回证据为上述本地目录的`received/4/validation/summary.json`。
启动检查时流水线已进入257步验证；完整验证及性能结果尚未取回复核，不能据小规模PASS声称整轮完成。

**Verified（后续完成状态检查，2026-11-25）：** 远端`run/stages.tsv`记录全部阶段结束，
北京时间13:15:12退出0。首次JIT、4/257步验证、bench及profile摘要均为PASS；
层0/17/35各有30组bench、20组普通/插桩诊断，15份trace已生成。
此处仅确认流水线执行完成与结果文件存在，完整性能、计费和数值明细仍待取回复核，不提前给出净收益结论。
按用户要求，后续实验统一使用所在服务器的`kvzap` session、每轮独立命名window；
algorithm已有该session，本轮`kvzap-stream-gpukeep-1125`保留作历史记录。

### 6.5 完整取回、正确性与计费验收

**Verified（2026-11-25，本地复核保存结果，未重新运行实验）：** `run/`、首次JIT、257步
validation/benchmark/profile、15份trace及实际运行源码已取回
`analysis/experiments/co_design_kvzap_streaming_gpu_keep_20261125_r1/received/`。
完整验证共有10,794个逐步数值/KV检查、27个无observer终态检查及3,072条唯一新生记录完整成熟链通过；
这些逐步检查包括原四路径oracle和新五路径普通/插桩，不是10,794份独立请求。
每层257行GPU决定与前驱post独立推导一致，实际消费256行，未改变原FA数值容差。
各Sparse路径的最终逻辑post计数一致，终态post版本为515；物理cache保持最后一次Attention集合，
不额外执行N+1整理。正式样本没有逐步observer或GPU内容回读。

独立复核450个普通计时样本、600个诊断样本与15个私有显存窗口的账本均匹配本轮proof，
初始化/累计U1/首步增量/稳定区间/完整费用及各配对中位数均由原始组重新计算一致。
五路径30组中每个顺序位置各6次；十种普通/插桩组合20组中每个位置各2次。
环境、输入路径/大小/mtime、B=N=257、Consumer和页大小在proof与测量间一致。
七个runtime/算法源文件与前轮快照及当前源码逐字节相同，未通过改选择或设备工作获取收益。

**Verified（JIT边界）：** 首次独立进程中，Frozen Full/Sparse的“建state/context＋U1＋排空”
分别约1,266.368/1,086.647ms，Triton条目由0→2→5；随后三条Streaming路径复用这5项。
这是顺序冷启动记录，不是五条路径独立冷JIT对比。正式bench/profile每层编译条目始终5→5，
先做各路径预热；上述首次JIT没有混进普通计时，首请求Graph构建费用仍完整保留。

依据：[完整正确性](../experiments/co_design_kvzap_streaming_gpu_keep_20261125_r1/received/257/validation/summary.json)、
[首次JIT](../experiments/co_design_kvzap_streaming_gpu_keep_20261125_r1/received/first_jit/summary.json)。

### 6.6 同轮完整费用：去掉逐步CPU feeder，尚未超过冻结Sparse

**Verified（30组普通样本中位数）：** 下表除每步列为µs外均为ms。
初始化包括新GPU表准备/上传；Frozen在初始化内构图，Streaming在U1内构图。
所以不能只比较初始化；累计U1与257步总费用均包含构图，Graph列是其中一部分，不再另加。
每列独立取中位数；U2—257每步由各样本终点减U1后除256，含逐步交接及最终排空。

| 层 | 路径 | 初始化 | 首步增量 | 累计U1 | Graph构建（已含） | U2—257每步µs | 257步总wall / event |
|---:|---|---:|---:|---:|---:|---:|---:|
| 0 | Frozen Full | 4.107 | 0.111 | 4.219 | 2.170 | 46.895 | 16.225 / 16.228 |
| 0 | Frozen Sparse | 8.396 | 0.107 | 8.507 | 2.395 | 41.799 | 19.245 / 19.248 |
| 0 | Streaming Full | 0.717 | 2.271 | 3.008 | 2.114 | 47.159 | 15.083 / 15.087 |
| 0 | Streaming Sparse，CPU feeder | 2.886 | 2.483 | 5.357 | 2.354 | 93.598 | 29.344 / 29.347 |
| 0 | Streaming Sparse，GPU feeder | 4.857 | 2.486 | 7.384 | 2.352 | 54.015 | 21.294 / 21.298 |
| 17 | Frozen Full | 4.210 | 0.110 | 4.319 | 2.146 | 46.766 | 16.294 / 16.297 |
| 17 | Frozen Sparse | 8.806 | 0.111 | 8.918 | 2.294 | 47.084 | 20.974 / 20.975 |
| 17 | Streaming Full | 0.736 | 2.291 | 3.025 | 2.106 | 46.978 | 15.040 / 15.043 |
| 17 | Streaming Sparse，CPU feeder | 3.339 | 2.388 | 5.757 | 2.254 | 99.197 | 31.168 / 31.169 |
| 17 | Streaming Sparse，GPU feeder | 5.422 | 2.378 | 7.809 | 2.242 | 54.344 | 21.733 / 21.736 |
| 35 | Frozen Full | 4.174 | 0.111 | 4.305 | 2.153 | 46.781 | 16.276 / 16.279 |
| 35 | Frozen Sparse | 8.552 | 0.105 | 8.658 | 2.392 | 41.848 | 19.378 / 19.381 |
| 35 | Streaming Full | 0.705 | 2.308 | 3.009 | 2.120 | 47.031 | 15.043 / 15.046 |
| 35 | Streaming Sparse，CPU feeder | 2.886 | 2.494 | 5.390 | 2.364 | 93.124 | 29.280 / 29.283 |
| 35 | Streaming Sparse，GPU feeder | 4.945 | 2.477 | 7.421 | 2.346 | 54.220 | 21.362 / 21.363 |

**Verified（先同组配对再取中位数，不是两个中位数相除）：**

| 完整费用比较 | 比率：层0 / 17 / 35 | 差额中位数ms：层0 / 17 / 35 | 更快组数，各30组 |
|---|---|---|---|
| GPU-feeder Sparse / CPU-feeder Sparse | 0.7265 / 0.6982 / 0.7312 | −8.056 / −9.398 / −7.857 | 28 / 28 / 24 |
| GPU-feeder Sparse / Frozen Sparse | 1.0976 / 1.0349 / 1.1068 | +1.875 / +0.731 / +2.055 | 5 / 6 / 6 |
| GPU-feeder Sparse / Streaming Full | 1.4040 / 1.4450 / 1.4175 | +6.091 / +6.686 / +6.275 | 4 / 5 / 2 |
| CPU-feeder Sparse / Frozen Sparse | 1.5194 / 1.4838 / 1.5154 | +10.012 / +10.148 / +9.938 | 4 / 3 / 5 |
| Frozen Sparse / Frozen Full | 1.1876 / 1.2910 / 1.1865 | +3.031 / +4.725 / +3.032 | 3 / 5 / 6 |
| Streaming Full / Frozen Full | 0.9310 / 0.9244 / 0.9257 | −1.119 / −1.234 / −1.207 | 24 / 24 / 28 |

GPU feeder相对当前CPU feeder的完整后端费用降低26.9%—30.2%，**不是省略准备费用后的虚假收益**。
累计U1反而增加约2.04—2.07ms，因为表准备前移；后续每步同组配对减少38.89—44.83µs，最终获益。
这验证了§5额外负担中存在显著的测试供给因素，不能将CPU feeder结果直接当作在线GPU KEEP结果。

但GPU feeder相对Frozen Sparse仍慢3.5%—10.7%：累计U1节省约1.12—1.16ms，后续每步反增
7.33—12.33µs，至257步已吃完启动节省。层0/17/35的累计比率在U1为0.863/0.874/0.867，
U128为1.023/0.992/1.034，U257为1.098/1.035/1.107。短前缀优势不能当作持续收益。
新GPU-feeder Sparse相对Streaming Full的稳定每步也慢约14.4%—15.7%，完整费用高40.4%—44.5%。
在本轮4k/257边界内没有稳定时间回本，不能凭“输出变长会摊销”推断必然超过Full；
更长上下文下Full Attention增长与稀疏保留率变化须另有证据。

依据：[同轮原始计时、配对与显存](../experiments/co_design_kvzap_streaming_gpu_keep_20261125_r1/received/257/benchmark/summary.json)。

### 6.7 剩余费用：输入交接仍较重，设备收益也受局部更新抵消

**Verified（独立Host诊断，层17，U2—257，µs/步）：**

| Host阶段 | Frozen Full | Frozen Sparse | Streaming Full | CPU-feeder Sparse | GPU-feeder Sparse |
|---|---:|---:|---:|---:|---:|
| 当前CPU KEEP提取 | — | 初始化内 | — | 12.340 | — |
| 当前KEEP H2D调用 | — | 初始化内 | — | 22.119 | — |
| 当前GPU表行查找 | — | 内部引用 | — | — | 0.194 |
| ready/身份/形状等检查 | 8.966 | 9.635 | 15.275 | 20.487 | 17.509 |
| QKV staging调用 | 28.627 | 29.132 | 34.334 | 36.640 | 34.553 |
| KEEP D2D调用 | — | 9.119 | — | 10.648 | 10.482 |
| Graph replay提交 | 9.494 | 9.722 | 9.883 | 11.441 | 10.088 |
| post提交 | 0.663 | 0.703 | 0.852 | 0.923 | 0.877 |

GPU feeder每步查行仅约0.19µs，原CPU提取/上传调用消失；但当前输入仍逐步检查，
3次QKV copy及KEEP copy前各有`record_stream`，仍需Graph提交和post交接。
Frozen预先登记并持有全部输入，当前流式入口需保护外部临时Tensor生命周期，二者Host工作不同。
源码依据：[Streaming execute](../../kvpress/research/sparse_kv_streaming.py)、
[测量入口](../../tools/run_kvzap_streaming_comparison.py)。这些费用不都能安全删除，也不都该由硬件承担。

新GPU表的初始化Host诊断，层0/17/35：CPU提取与stack约1.961/2.298/2.383ms，
一次H2D调用0.024/0.032/0.033ms，行view建立0.134/0.182/0.199ms，全部计费。
层17另有state建立3.929ms、context建立0.122ms、U1构图2.623ms；这些是插桩轮观察，不替代普通计时。
Frozen表准备仍包含在原context内，没有独立分项；不能把其context扣构图后的所有余量称为KEEP费用。
层17最终排空约33µs仅一次，不是每步收费。

**Unknown（分项可加性与精确归因）：** 普通/插桩同组总费用比率中位数为1.001—1.117；
诊断普通样本本身也漂移，如层17 GPU-feeder Sparse诊断普通为28.093ms，正式bench为21.733ms。
上表中的Host调用可含驱动等待，Graph提交不是GPU计算；不能相加重建54.344µs普通每步时延，
也不能把各项相加后宣称可消除预算。没有Host调度trace来确定长尾根因。

**Verified（15份设备trace）：** 按正式`graph_replay`内`cudaGraphLaunch` correlation归属，
每份都有连续U1—U257的257次launch，各含3个更新＋2个FA kernel；排除初始化/构图预热/capture/恢复。
新GPU feeder的逐步KEEP H2D与对应Host同步均为0，原CPU feeder仍有256次H2D（共2,048B）及
256次`cudaStreamSynchronize`。后者设备H2D活动仅约0.34—0.35ms、Host同步约2.07—2.11ms，
属于上传调用内的重叠观察，不能重复加到上一表中。

层17正式257次执行的设备活动累计如下（ms），只表示被trace记录的设备忙碌活动，不是wall：

| 活动 | Frozen Full | Frozen Sparse | Streaming Full | CPU-feeder Sparse | GPU-feeder Sparse |
|---|---:|---:|---:|---:|---:|
| 更新kernel，771次 | 1.423 | 2.448 | 1.409 | 2.458 | 2.443 |
| FA kernel，514次 | 7.322 | 5.686 | 7.324 | 5.681 | 5.705 |
| QKV D2D，771次 | 2.091 | 2.084 | 2.089 | 2.084 | 2.086 |
| KEEP D2D，257次 | — | 0.471 | — | 0.474 | 0.474 |
| 当前KEEP H2D，256次 | — | — | — | 0.351 | — |

**Verified（由同一诊断轮活动推导，非端到端分解）：** 三种Sparse的实际更新/Attention基本相同，
GPU feeder的收益不是三个kernel变快。与Streaming Full相比，层17 Attention活动节省约1.619ms，
但额外局部更新约1.033ms和KEEP D2D约0.474ms已抵消其中约1.508ms。
加上几乎相同的QKV D2D，两者已记录的上述设备活动总和仅差约0.114ms。
因此本层不能只讲“GPU计算节省很大，全被Host吃掉”；局部更新和细小设备交接也消耗了多数Attention节省。
层0/35的Sparse Attention活动约4.185/3.750ms、Full约7.343/7.329ms，设备机会更大，
但当前流式每步仍约54µs，说明执行交接同样限制其兑现。以上不等于专用硬件的可消除时间或实测HBM带宽。

**Unknown（局部trace缺口）：** 层35 Streaming Full的U1有3条QKV `cudaMemcpyAsync` API记录，
却缺少对应GPU memcpy活动，只能匹配其余768次；不补造缺失时间，不将该份QKV活动总和当作完整257步统计。
其257组正式Graph kernel均完整，正确性/计时/账本也独立通过；层17上表不受此缺口影响。

依据：[Host诊断原始样本](../experiments/co_design_kvzap_streaming_gpu_keep_20261125_r1/received/257/profile/summary.json)
及同目录15份`layer_*_trace.json`。原40多个kernel的通用重建路径没有恢复。

### 6.8 显存、公共准备与运行波动

**Verified（私有allocated增量MiB，独立窗口）：**

| 路径 | 层0峰值 / 最终 | 层17峰值 / 最终 | 层35峰值 / 最终 |
|---|---:|---:|---:|
| Frozen/Streaming Full，二者相同 | 34.3213 / 17.0254 | 34.3213 / 17.0254 | 34.3213 / 17.0254 |
| Frozen Sparse | 6.3193 / 3.3276 | 22.6167 / 11.4526 | 5.7681 / 2.6929 |
| CPU-feeder Sparse | 6.3174 / 3.3257 | 22.6147 / 11.4507 | 5.7661 / 2.6909 |
| GPU-feeder Sparse | 6.3198 / 3.3281 | 22.6172 / 11.4531 | 5.7686 / 2.6934 |

15个窗口释放后allocated均回到公共基线。新GPU表有效payload为2,056B，分配取整后相对CPU feeder
增加2,560B；相对Frozen多512B的已分配存储，与Streaming单独全KEEP sentinel相符。
没有改变Page容量利用；当前池仍为2.75/10.75/2.125MiB，省显存来自既有稀疏布局。
峰值包含初始化快照与Graph私有池，排除共同输入和模型；不能当作整模型显存节省。

**Verified（公共离线准备另列）：** bench进程CPU读取轨迹约1,607.162ms，一次；
每层共同Adapter/原始帧重建/初始及增量QKV准备与上传约1,135.099/857.758/1,010.169ms，
每层共同QKV payload为19,935,232B，driver仍持有257帧。这些不是纯H2D或在线模型费用。
五条路径同样处理；一次完整离线重放应加相应公共准备及一次文件加载，不能按30样本重复收费。
加相同公共费不改变绝对差额及排序，但GPU feeder相对CPU feeder的全离线程序改善比例仅约0.29%—0.38%；
§6.6的26.9%—30.2%明确是**完整候选后端**改善，不是完整LLM推理或整份离线程序加速。

**Verified（资源与长尾）：** 434条GPU状态和206组进程记录中，每组最多1个本任务compute PID，
5个顺序PID对应五阶段，未观察到同卡竞争。与实际普通bench/profile样本时间重叠的12/18条状态采样中，
SM/显存频率均1,095/1,215MHz、温度41°C；显存分别557—601/569—613MiB，没有显存容量压力。
未锁频且采样有限，不能排除短时干扰、共享Host或驱动影响。
普通样本累计wall/event最大差约188.515µs，所有长尾保留，最高总wall约95.107ms；
不能因某些配对反向就删样本，也不能把中位改善说成每次请求均获益。

### 6.9 公平性结论与研究含义

**Verified（本轮有界验收通过）：** 同卡/同环境/同真实输入/同B、五路径均保留，
初始化、决定准备/上传、首步构图、每步交接、执行、post、统一检查点与排空完整计费，
首次JIT及诊断与正式计时分离。Frozen Sparse与GPU-feeder Sparse各自付费建立单份同规则GPU表，
逐步均消费GPU决定；原CPU feeder仍作同轮控制，没有免费借用冻结表或给冻结版重复收费。
可据此判断本实现中供给方式的净影响，以及同GPU决定供给下流式与冻结入口的差别。
这不等于最优GPU下界、公平接入在线predictor或整模型加速证明。

**Verified（直白结论）：** 前轮流式Sparse过慢，确有显著的CPU测试feeder因素；本轮已拿掉这部分逐步往返，
完整费用改善约27%—30%。但GPU KEEP流式入口仍比Frozen Sparse慢、比Full更慢。
后端不依赖未来轨迹的接口目标已实现，持续执行成本尚未追平预先登记输入的冻结入口。
当前瓶颈同时包括初始化Packing/构图、逐步检查和来源生命周期、QKV/KEEP staging与提交，
以及真实的局部更新设备成本；不能统一归为搬运带宽问题或全部认为是CPU冗余。

**Proposed（研究判断，不授权继续实现）：** 下一步若讨论系统/硬件，应分别核算
“当前输入怎样低成本、安全交接给稳定设备槽”与“局部更新消耗了多少Attention节省”，
先说明能移除的Host工作、保留的依赖/生命周期以及增加的设备成本。
本轮已提供比CPU feeder更接近设备生产者的控制，但不意味着需要继续无限优化Python，
也不支持只因Host跨度较大就把相同控制照搬进硬件。

**Unknown／停止边界：** driver依然预备完整B行GPU表、保存未来QKV；真实predictor→最终KEEP→当前槽、
在线未知输出长度下的生产/交接、跨stream协同均未验证。当前表准备时间不能直接当在线predictor时间，
也不能将其无成本删除。更长输出、更多请求、动态Page、端到端性能、实测HBM/能量与硬件可消除预算仍Unknown。
本次只取回、分析和更新本地文档，未改执行代码、未启动新实验或进行其他优化。

**Verified（Drive讨论同步，2026-11-25）：** 按用户要求，将主报告§28—§30.10及本文§1—§6的
职责审查、固定上下文、Graph、4096步长Decode、流式CPU/GPU KEEP对照与证据边界，
增量写入原[KVZap Phase 2讨论文档](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)
第十八节，并更新首页当前判断。采用revision约束写入，回读核对54个新增正文/标题段落、
3张原生表格共68个单元格；原19张表及历史正文/结构保留，首页两段概述按当前状态更新。
§18.8将稳定输入槽交接、一个长输入判别场景、tail组织/更新成本及同策略硬件预算分别列为
**Proposed待讨论候选**，尚未选择或授权下一轮实验。Drive用于讨论，本地报告与原始结果继续作为事实主档；
本次没有修改执行代码、依赖或启动实验。

## 7. 实现机制审查：哪些工作必须发生，哪些来自当前表示（2026-11-25）

### 7.1 Drive第十九节与本次范围

**Verified（讨论来源）：** 已完整阅读原[Drive讨论文档第十九节](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)。
其要求从“怎样让某个操作更快”转向“该操作为什么需要发生”，分别审查输入交接、DROP物理更新、Attention消费余量和静态页预留。
A（交接）、B（消费场景）、C（更新—消费表示）、D（硬件预算）是审查后的备选判别工具，不是四项连续必做优化。
本节同步该讨论并核对当前源码、§6原始summary及主报告§28/§30.10；不重新采集模型、Profile或跑正确性／性能实验。
旧01报告、冻结实现和全部结果保持原样；下文新候选均为Proposed，不把源码可表达性升格为运行验证。

**Verified（已有结论保持）：** 40个更新kernel缩到3个、Graph和GPU KEEP供给均在各自对照合同下带来改善；
最新同轮仍未稳定超过合理Full。层17完整Streaming Full／GPU-feeder Sparse分别15.040／21.733ms，
U2—257分别46.978／54.344µs每步。独立设备trace中，Attention节省约1.619ms，额外更新约1.034ms加KEEP复制约0.474ms，
已经抵消大部分设备端毛节省。它说明不能只归因CPU，也不说明更新费用已经是算法下界。
这些是§6.6—§6.7及[原始benchmark](../experiments/co_design_kvzap_streaming_gpu_keep_20261125_r1/received/257/benchmark/summary.json)、
[profile](../experiments/co_design_kvzap_streaming_gpu_keep_20261125_r1/received/257/profile/summary.json)的历史实测，非本次新实验。
Host范围、设备活动和普通wall不相加为总账；层17归因不推广为所有head、层或4096步的结论。

### 7.2 当前执行义务、所有权与成本来源

**Verified（源码）：** [Streaming execute](../../kvpress/research/sparse_kv_streaming.py#L144)的顺序是
当前call／前驱post／容量／owner／Tensor检查 → QKV staging → GPU KEEP staging → Graph replay → 返回Attention输出 → 调用方提交post。
[Graph设备步骤](../../kvpress/research/sparse_kv_graph.py#L57)内部是
`stage_drop → write_append → commit_counts → flash_attn_with_kvcache`；Full使用自己的追加和长度发布，不接收KEEP。

- **Verified：** 外部producer拥有来源QKV／KEEP，runtime拥有稳定输入槽、页池、位置映射、计数、Graph及输出槽。
  当前仅支持owner stream内数据已经ready；`record_stream`保护分配器生命周期，不建立跨stream生产完成依赖。
  旧Attention／下游Reader须先排队，后续update／replay才能覆盖相应存储；Host post版本不是GPU完成事件。
  [finish](../../kvpress/research/sparse_kv_streaming.py#L212)在末post后排空，末步不虚构N+1更新。
- **Verified：** 初始prefill post先落实；U1只追加位置L；U(t≥2)应用前驱post对`L+t−130`的决定，再追加`L+t−1`。
  成熟KEEP不撤销、DROP不复活，保护窗口仍是128。不能为了省搬移而提前DROP或多保留一个已应删除的记录。
- **Verified：** 初始Packing、资源预留和首步构图有真实启动费用；整池快照和4次恢复来自当前Graph初始化策略，
  不是算法要求。离线轨迹加载、完整未来QKV和KEEP表是重放供给；真实在线producer尚未接入，不能无成本删去生产工作。
- **Verified：** 当前每步没有全历史Snapshot重建或全页表扫描。已移出热路径的oracle、observer、旧索引重建和CPU KEEP往返，
  不再次登记为下一轮可省费用。

### 7.3 四项机制审查

下表的义务与代码行为为**Verified**；替代方案为**Proposed**；替代的净效果及平台能力为**Unknown**。

| 成本／必要义务 | 当前实现选择与源码 | 最小替代、成本迁移与反例 | 判别条件 |
|---|---|---|---|
| 当前输入正确、ready、寿命覆盖读取 | `streaming.py:155–194`逐步接临时Tensor、验证、record_stream、复制到稳定QKV／KEEP槽；Frozen预登记并持有全部来源 | 注册有界稳定槽及producer协议，可初始化保证静态条件；动态依赖、覆盖顺序仍必须满足。若producer仍产生临时Tensor，复制费用只是移到producer。真实模型是否能直接写槽Unknown | A类对照必须给Full相同公共槽机制，并计填槽、依赖、生命周期和初始化；不能只删检查或把feeder放到计时外 |
| 按原边界移除DROP、写入新KV、发布正确长度 | `paged_triton.py:13–80`为维持有序无洞前缀，先把DROP之后128条K/V及position存入scratch，再移回前一行，最后追加 | 不要求物理时间顺序时可研究复用DROP槽；若必须有序，可研究分段／环形，但其寻址、mask、拼接或多次Attention均须收费。成熟记录身份不等于compact rank | C类先证明新表示可直接消费；若更新省下的成本变成读前重排，不能称整体收益 |
| Attention读取本步准确集合、正确GQA与位置语义 | `graph.py:42,71–74`以每KV head一个伪序列、单Query、GPU长度及BlockTable读当前有效前缀，Q/K已按原位置完成RoPE，无额外rotary | 当前接口未要求按Original Position物理排序；更一般的多Query、滑窗、相对位置bias不能据此支持。更长输入／工作集诊断只回答机会大小 | B类需固定交接和布局，同条件Full/Sparse；当前无L2/HBM计数，不把缓存命中或带宽称为已确认原因 |
| 容量充足、writer／reader地址一致、发布与回收安全 | `paged.py:125–172,439–452`按初始保留数+B逐head连续预留；reader查页表，writer用base+rank；封页只改计数 | 动态补页可能提高实际利用率，但须改writer寻址、处理分配失败／发布／回收，并保留稳定地址及Reader安全；不能仅缩小计数就称释放物理显存 | 暂后置，独立评估容量；4096步有效槽／预留槽12.22%／44.79%／4.96%与层35约0.849MiB有效KV、17.125MiB池仍是既有负证据 |

**Verified（工作量而非HBM测量）：** `stage_drop`读取`base+length−128`开始的128行至scratch，
`write_append`将其写回`base+length−129`。BF16/D128下，每个DROP head的128行K+V为65,536B；
stage和shift各读写一遍，共262,144B逻辑K/V访问，另有位置sidecar和新KV写入。
这些地址操作明确服务于保持后缀顺序；不能将此字节账当成实际HBM流量或可按峰值带宽直接兑现的时间。
scratch配置为H8×128×D128的K/V及H8×128的int64 position，共532,480B
（[分配源码](../../kvpress/research/sparse_kv_paged.py#L677)），不含其他状态和Graph峰值。

**Verified（head差异）：** 本次重读[原始生命周期验收](../experiments/co_design_kvzap_streaming_gpu_keep_20261125_r1/received/257/validation/summary.json)：
各层前128个Decode出生记录的1,024条已消费链，层0／17／35分别KEEP/DROP为55/969、616/408、18/1006；
层17不同head的DROP为17、29、101、40、66、19、14、122，偏斜明显。
这只统计指定出生记录，不是257步全部成熟决定的总数；不能用它乘257推算整轮搬移量。

### 7.4 优先候选C：物理有序是否必要

**Proposed（审查后提出的新候选，尚未选为实现）：** 保持每head的有效数据占据无空洞前缀，
但不要求这个前缀按原始时间排序；额外维护有界近期记录→物理槽映射。
这不是Drive已经决定的布局，也不改变冻结路径原有合同。

1. 初始prefill Packing暂保持原样。U1照原边界追加新KV，并建立近期候选的槽映射。
2. 下一次执行时，用前驱post的成熟记录身份查槽。若KEEP，旧记录留在原槽，新KV追加到有效前缀末尾，长度加1。
3. 若DROP，在旧Reader已排队结束之后，将该记录所在槽改写为当前新KV，长度不变；无需移动其后的128条记录。
4. 更新近期槽映射及Original Position sidecar，再发布长度供同一次Attention消费。没有多留DROP，也没有提前使用未来决定。

**Proposed（有界状态推导）：** 初始post保留128条保护记录；U1追加后，物理Attention态中有129条尚待后续逐次处理的近期记录。
其中一条可能已被当前post决定，但要到下次执行才落实。可用每head 129项循环槽映射描述这一现有滞后边界；
“129”不是把保护窗口改成129。以int64存储时H8×129为8,256B，另需游标／长度／现有身份状态；
这只是候选元数据规模，不是已测峰值下降。
每次DROP+新增是一出一进，故可复用被删除槽而维持无洞前缀；KEEP+新增才扩展前缀。
候选依赖当前单token、每head每次至多一个成熟决定，不能直接扩展到任意REPLACE或批量删除。

**Verified（接口证据）／Proposed（等价性推导）：** 当前`flash_attn_with_kvcache`实际参数为
`q=[Hkv,1,G,D]`、`k=v=None`、`rotary_cos=rotary_sin=None`、`window_size=(-1,-1)`、`causal=True`。
[FlashAttention v2.8.3官方接口](https://github.com/Dao-AILab/flash-attention/blob/v2.8.3/flash_attn/flash_attn_interface.py#L1410)
定义causal mask按右下角对齐，默认无ALiBi。因此在当前单Query、所有selected position不晚于Query、
Q/K已完成原位置RoPE的限定下，所有有效KV均可见；同时置换K/V不改变数学上的Attention和GQA归属。
采集端在Attention函数入口保存实际Q/K/V，见[observer](../../tools/run_kvzap_software_loop.py#L152)；
位置编码与选择范围沿用既有输入验收，不按compact rank重新RoPE。
**Unknown：** 改变归约顺序后BF16误差能否通过原数值门槛、真实FA调度和时延如何，尚未运行验证。
官方API证据不等于当前已安装Consumer对候选的数值验收。

**Proposed（必须同步改变的验证和状态含义）：** 保留Canonical Snapshot及Record ID／Original Position，
物理槽rank单独记录。现有[validate_attention](../../kvpress/research/sparse_kv_attention.py#L308)和
[`_check_positions`](../../tools/run_kvzap_incremental_reference.py#L150)要求物理materialize后顺序等于原始selected顺序，
因此不能原样用来判断候选；应在不计时的验证器中按身份核对K/V精确值、唯一性、集合和位置，
独立dense参考仍从原始Q/K/V+mask构建，数值门槛不放宽。
不能在正式Attention前免费排序／重排，再称Consumer直接支持新表示。

**Proposed（代价和反例）：** 成熟KEEP记录可以不搬，但近期槽可能分散在较早的物理页，
所以旧“连续cold prefix／封页后整页永不写”不能作为新布局的不变量；要改为成熟KEEP记录自身不改写，
仅近期槽在合法DROP后可复用。当前P256、连续预留池和BlockTable格式有望保留，cold/tail计数的含义则不能照搬。
新增成本是槽映射读写、身份对应、初始化及构图复位；写入不再局限在物理tail，缓存／局部性影响Unknown。
多Query、滑窗、依赖rank的bias、Consumer内部重新RoPE或任意删除将破坏上述简化条件，均不纳入候选首版。
本候选不解决静态页池浪费、producer交接或整体初始化全部费用，也不预设三kernel一定能合并为某个数量。

### 7.5 只推荐一个后续判别，不自动执行

**Proposed（优先C，A/B/D后置）：** 先判别“无需物理时间顺序时，能否取消DROP后缀搬移而不增加读前整理”。
相比继续压缩Python检查，这项更直接改变实际必须执行的工作；相比先换长上下文，不依赖挑选有利场景。
但它不是已证明的最大热点或最终架构。A仍可解释在线输入安全交接，B仍可判断读取机会，D仍用于最后的硬件增量预算，
本轮不将它们展开为连续实验计划。

| 判别项目 | 有界方案（均为Proposed） |
|---|---|
| 假设 | 同一准确可见集合下，槽复用可免去128条后缀搬移，现有单Query Consumer直接消费；节省超过新增映射维护和读端影响 |
| 最小输入 | 复用现有4K/257、层0/17/35真实Q/K/V及KEEP；先覆盖U1/U2、128/129/130、KEEP/DROP、P256边界及末步post，不采新模型输入 |
| 实现变量 | 仅候选的物理槽状态、局部更新和必要独立验证器；P256预留、同一GPU KEEP供给、相同Graph交接、FA API和数值门槛不变。冻结有序Sparse及同入口Full保留 |
| 首个关口 | 地址/集合/身份/原位置与原生生效边界一致；每个head有效前缀无洞、无重复；成熟KEEP不改写；Reader安全；未经排序的实际FA输出通过原有同mask dense数值门槛 |
| 关口后的测量 | 如另获实现与实验授权，先正确性后同轮配对event/wall；计初始Packing、映射建立、决定准备/上传、首步构图与快照、每步输入交接、更新、Attention和结束排空；单列分项、逻辑字节、私有峰值及所有长尾 |
| 公平性 | 同一算法选择、N/B、GPU/环境和供给；Full获得相同公共Graph/交接条件，不承担Sparse槽映射；新候选的metadata和验证所需运行态状态不免费。只在计时外做独立oracle排序，不在Consumer前隐藏复制 |
| 否决条件 | 身份/边界/数值不通过则停止；需要同规模重排或额外消费使更新+Attention无净下降，则否决该机制的延迟主张；若稳态下降但初始化抵消，明确记录仅局部改善，不宣称完整回本 |
| 可回答／不能回答 | 回答128行搬移是否可避免及取消后的净效应；不能证明在线producer、长输入普适收益、动态页池、整模型加速或专用硬件价值。即使GPU机制足够，也应缩小硬件主张 |

**Unknown（保留）：** 真实在线生产者直接写槽及跨stream依赖、实际L2/HBM/能量、4096步详细归因、
新物理顺序的数值与缓存行为、动态页分配成本、系统机制的新颖性及硬件增量收益。
当前可以明确的是仍有“实现方式选择”可审查，不能由当前未胜Full推出没有研究空间；
也不能由找到替代方式推出一定有正收益或一定需要专用硬件。

**Verified（本轮停止）：** 已形成四项义务—实现—替代—代价审查和一个优先判别建议。
本次仅修改本报告；没有修改执行代码、旧主报告、数据或依赖，没有启动测试、模型、GPU实验或RTL。
后续等待用户讨论选择，不自动执行C或其他候选。

## 8. C有界验证：槽复用实现与远程流水线（2026-11-25）

### 8.1 实现边界

**Verified（本轮授权）：** 用户要求实现C的有界验证。本轮只改变Sparse物理记录组织与对应局部更新，
保留KVzap最终选择、原生post→下一Attention生效边界、W128、P256、每head连续最坏KEEP预留、
现有GPU KEEP重放、流式QKV／KEEP staging、Graph提交和原FlashAttention Consumer。
不接在线模型，不做动态页管理、稳定producer槽、其他GPU优化或RTL；旧冻结实现和结果保留。

| 文件 | 本轮变化 |
|---|---|
| [sparse_kv_slot_reuse.py](../../kvpress/research/sparse_kv_slot_reuse.py) | 独立SlotReusePagedKV／SlotReuseExecution；复用原初始Gather与页预留，增加H8×129槽映射；继承原execute、post、finish及输入检查；以候选自己的可变状态完成同策略构图复位 |
| [sparse_kv_slot_reuse_triton.py](../../kvpress/research/sparse_kv_slot_reuse_triton.py) | 两个kernel：按KEEP追加／DROP槽复用写入一条新KV，然后发布长度和下一原始位置；同stream内数据先于长度可见 |
| [run_kvzap_streaming_comparison.py](../../tools/run_kvzap_streaming_comparison.py) | opt-in `--slot-reuse`三路径对照；默认旧五路径保留；新增候选独立身份／数值验收，复用原计时、显存、配对和trace入口 |
| [test_sparse_kv_slot_reuse.py](../../tests/test_sparse_kv_slot_reuse.py) | 实际Triton／Graph的有界生命周期、无设备回读、跨页／环绕、写入范围和发布、旧Reader、无observer执行及资源释放测试 |

**Verified（代码）：** 近期映射记录每head的physical rank；环下标为
`(new_original_position − (initial_tokens − 128)) % 129`。
U1使用原全KEEP sentinel，向末尾追加并填入第129个映射项，不读取未初始化槽；U2开始消费前驱post的决定。
KEEP保留原槽并在末尾追加，DROP直接用新KV覆盖对应成熟记录槽。写kernel同时更新position sidecar与近期槽映射，
随后publish kernel执行`length += KEEP`并推进原始位置。当前保护窗口仍是128，129只表示原有post滞后的物理近期态。

**Verified（代码和本地功能）：** 更新过程不读取或复制历史K/V，不维护旧cold/tail计数，也不宣称整页封存后永不写。
初始Packing及预留池格式不变；维护的是“所有仍保留的记录不换槽”，非“所有页不可改写”。
候选没有128行scratch，近期槽映射8,256B；仍保留完整position sidecar等必要验证状态。
这些是逻辑工作量和状态规模，不是HBM、能耗或实测显存收益。

**Verified（冻结边界）：** 已逐字节核对当前`sparse_kv.py`、`sparse_kv_attention.py`、`sparse_kv_paged.py`、
`sparse_kv_paged_triton.py`、`sparse_kv_resident.py`、`sparse_kv_graph.py`及`sparse_kv_streaming.py`
与上一轮GPU KEEP源码快照一致。本轮未修改这些算法、Consumer或冻结运行时文件。

### 8.2 正确性与计费合同

**Verified（已实现的验收入口，实际FA结果待验证）：** 正式Consumer直接读取无洞但无序的物理前缀，
不增加排序、Gather、Tensor重建或额外Attention调用。独立observer在实际Attention结束后读取身份sidecar，
检查准确集合、唯一性、所有存活记录原槽不变及近期映射，再仅为验证将副本按身份排序。
已有`validate_attention`仍从原始Q/K/V＋原mask构建独立dense参考，原`E_fa ≤ 2 E_pt`门槛不变。
同时核对实际KEEP输入与前驱post、原生maturity位置和post版本链；分别验证普通、带分项hook及无observer执行。
不把验证器的排序当成Consumer能力，所有observer／oracle工作保持在计时之外。

**Verified（测量入口）：** `--slot-reuse`只测三条路径：
`full_stream_graph`、`sparse_stream_gpu_graph`、`sparse_stream_reuse_graph`。
两条Sparse每样本各自准备并付费上传同规则B×H GPU决定表；Full不承担KEEP特有费用。
三者共享相同真实QKV、N/B、流式交接、Graph机会和FA接口。
候选初始化包含槽映射与sidecar；首步构图仍为整池快照、3次预热、4次恢复，没有同时优化Graph初始化。
统一记录初始化、累计首输出、首步、steady及完整event/wall；保留最终排空和相同前缀同步。
私有峰值包括状态、初始化快照和Graph池，结束检查资源释放；公共离线准备另列，首次JIT及Profiler分离。
kernel由3变2与后缀搬移消失共同属于此机制变化，不能仅凭最终总时间将两者收益精确分摊。

**Verified（本地已运行）：** 使用原`.venv`，执行
`.venv/bin/python -m pytest -q tests/test_sparse_kv_slot_reuse.py tests/test_kvzap_streaming_timing.py`，
16项通过，31.92s。新增7项使用真实Triton及Graph，覆盖固定B257下实际N0/4/130/257、
U1/U2、跨页和129槽环绕、KEEP/DROP、数据写入与长度发布分离、旧Reader顺序、无热路径回读和私有资源释放；
其余9项保留原计时／feeder合同检查。另完成CLI帮助和远程脚本语法检查。
本地RTX3060 Laptop的Reader替身检查数据及顺序，不是实际FlashAttention数值或性能证据。
没有安装、升级或修改依赖。

### 8.3 远程启动与验收门槛

**Verified（启动前检查）：** 同时检查algorithm和algorithm_new。
algorithm GPU6/7均无compute PID，利用率0%，空闲约40,313MiB；algorithm_new GPU7空闲，其余卡存在进程。
选择algorithm的原GPU6：A100-SXM4-40GB，UUID `GPU-e5ad0498-3fcf-09c3-043d-2cb5aebb5e70`。
原环境Torch2.10.0+cu128、Triton3.6.0、FA2.8.3.post1导入成功；不同服务器结果不混用。

**Verified（已启动，未宣称完成）：** 使用已有`kvzap` session，独立window `slot-reuse-1125-gpu6`。
远程项目`/home/myserver/workplace1/zsy/zsy_2/kvpress`，实验根为
`analysis/experiments/phase2/20261125_slot_reuse_r1/`，代码快照在`code/`，阶段日志在`run/`。
复用原`analysis/experiments/phase2/inputs/kvzap_native_4k_257/attention_inputs.pt`，不重新采集或覆盖输入。
本地启动脚本为[run_remote.sh](../experiments/co_design_kvzap_slot_reuse_20261125_r1/run_remote.sh)。

流水线依次为：独立首次JIT → 三层4步正确性 → 三层257步完整正确性 →
30组平衡三路径bench及独立显存窗口 → 24组普通／插桩profile及9份设备trace。
固定B257、层0/17/35；每阶段再次检查同卡空闲，GPU状态与compute PID采样保留。
任一正确性或计费验收失败即停止，不放宽数值门槛、不启动后续性能阶段；结果目录独立且禁止覆盖。

**Unknown／后续判定：** 真实FA是否接受该无序表示并通过原数值门槛、槽映射／随机写入对局部性与读端的影响、
更新＋Attention净费用、完整初始化能否回本、实际私有峰值均等待远程结果。
先取回完整summary／日志／trace，再判断C应保留还是否决；不因本地通过、启动成功或kernel数量减少宣称胜Full。
本轮完成后不自动继续A/B/D、长输入、动态页管理或硬件开发。

**Verified（首次启动检查与短验收回读）：** 远程首次JIT阶段于北京时间14:46:40结束，4步验收于14:46:59结束，
随后进入257步完整验收。本次仅做一次启动检查，并取回已结束的
[4步summary](../experiments/co_design_kvzap_slot_reuse_20261125_r1/received/4/validation/summary.json)，未反复轮询运行中的阶段。
复核B257、三条指定路径和层0/17/35一致；候选每层普通4步＋hook4步＋无observer末步共9次数值检查，合计27项通过，
K/V精确身份对应、存活槽不变、近期映射及前驱决定边界通过。
层0/17/35最大绝对误差分别0.00048828125／0.015625／0.0625，最大`E_fa/(2 E_pt)`分别约0.211／0.444／0.500，
沿用原门槛，未放宽。该结果确认短前缀实际FA能直接消费候选，但不能替代257步出生→成熟→首次消费、环绕和完整计时验收；
以上Unknown现收窄为完整轨迹数值与性能未知。

### 8.4 完整取回与正确性验收

**Verified（执行完成）：** algorithm GPU6流水线于北京时间2026-11-25 14:51:51结束，exit0。
首次JIT、4步及257步正确性、bench、profile全部完成；已取回`run/`、`first_jit/`、`4/`、`257/`与执行源码`code/`，
不下载或改写原模型输入。证据根为
[received](../experiments/co_design_kvzap_slot_reuse_20261125_r1/received/)，
阶段顺序见[stages.tsv](../experiments/co_design_kvzap_slot_reuse_20261125_r1/received/run/stages.tsv)。
本轮为取回、静态源码和既有结果复核，没有重新执行GPU测试或实验。

**Verified（完整轨迹）：** [257步验收](../experiments/co_design_kvzap_slot_reuse_20261125_r1/received/257/validation/summary.json)
覆盖3层×3条路径×（257普通＋257带hook＋1无observer末态）＝4,635次实际Consumer数值检查；
其中C候选1,545次。三层C的最大`E_fa/(2 E_pt)`分别0.8／1.0／0.5，最大绝对误差
0.001953125／0.015625／0.0625，全部满足原门槛，层17存在达到门槛的样本，不声称误差余量充分。
K/V按实际身份精确对应、集合唯一且无洞、存活记录原槽不变、近期映射及前驱KEEP／post边界均通过。
与原独立生命周期记录一致的3,072条指定Decode出生→成熟→首次消费链覆盖KEEP与DROP，
全程包含U1/U2、128/129/130、P256及129槽环绕。三条路径末post版本均515；物理cache是最后Attention集合，
逻辑末post另行登记，没有执行N+1整理。无observer末态与有observer计费一致，验证用排序未进入消费或计时路径。

**Verified（证据一致性）：** 复核validation／bench／profile的输入路径、大小、mtime、环境、路径集合、N/B及模式一致；
实际运行的候选源码、kernel及测量入口与启动源码包／本地源码一致，原7个算法及冻结运行时文件与前轮快照仍一致。
两条Sparse各自支付单份257×8＝2,056B GPU决定表准备和上传，逐步消费256个成熟决定行，另有U1全KEEP sentinel；
三条路径共同保留QKV staging，Sparse各有257次8B KEEP D2D；没有逐步CPU KEEP提取或H2D。

### 8.5 同轮完整时间：设备改善尚未转化为明显wall收益

**Verified（普通bench）：** 3层各30组平衡轮转／反向顺序，每条路径在每个顺序位置各10次，共270个完整样本。
统一保留初始化、1/4/128/130/257前缀同步、首步构图、决定表费用及末尾排空。
从原样本重算中位数、同组配对比率与差额，与保存summary一致；显存另测，hook／trace不混入本表。
依据：[benchmark/summary.json](../experiments/co_design_kvzap_slot_reuse_20261125_r1/received/257/benchmark/summary.json)。

| 层 | Full完整wall ms | 有序Sparse完整wall ms | C槽复用完整wall ms | C／有序Sparse配对比率 | C／Full配对比率 |
|---|---:|---:|---:|---:|---:|
| 0 | 15.136 | 21.667 | 21.508 | 0.9928 | 1.4124 |
| 17 | 15.049 | 21.766 | 21.709 | 0.9978 | 1.4403 |
| 35 | 15.025 | 21.609 | 21.527 | 0.9928 | 1.4275 |

比率先逐组配对再取中位数，不是两个中位数相除。C对有序Sparse的完整wall差额中位数
为−0.153／−0.048／−0.154ms，30组中20／21／19组更快，只有约0.2%—0.7%的小幅变化。
C对Full仍慢41.2%／44.0%／42.7%，差额约6.210／6.639／6.429ms；仅4／2／3组更快，不能用少数反向配对宣称稳定回本。

| 层 | Full steady µs/步 | 有序Sparse steady µs/步 | C steady µs/步 | C／有序Sparse steady配对比率 |
|---|---:|---:|---:|---:|
| 0 | 47.258 | 54.471 | 54.824 | 1.0055 |
| 17 | 47.076 | 54.399 | 54.674 | 1.0050 |
| 35 | 47.114 | 54.425 | 54.706 | 1.0037 |

steady按每样本`(U257−U1)/256`计算，包含实际交接、执行及末排空，排除首步构图。
C相对有序Sparse的steady没有改善，小幅增加约0.4%—0.6%；相对Full增加约15.8%—16.1%。
完整费用轻微下降与启动阶段有关，不能解释为持续每步加速：层17的Full／有序Sparse／C初始化为
0.731／5.452／5.497ms，累计首输出为2.994／7.837／7.669ms，单独记录的构图Host跨度为
2.089／2.242／2.037ms（已包含在首输出中，不另加）。C的初始化没有消失，构图约少0.205ms，steady反而略慢。
这些分项各自中位数不可直接相减拼成精确完整差额。

**Verified（前缀与长尾）：** C／Full配对累计比率从U1的2.438／2.558／2.494降到U257的
1.412／1.440／1.427，各已测前缀均未出现稳定中位回本。C／有序Sparse从U1约0.973／0.979／0.979
走向U257约0.993／0.998／0.993，首步优势被后续费用逐渐抵消。
所有长尾保留，普通样本总wall最高约92.617ms；累计wall/event最大绝对差约211.349µs。
event区间包含Host供给／提交间隙，不是纯GPU忙碌时间；不能用相同口径event也较慢推出kernel更慢。

### 8.6 设备trace与Host诊断：取消搬移有效，读端没有接手整理

**Verified（9份独立设备trace）：** 根据每个`graph_replay`内`cudaGraphLaunch`的correlation归属设备活动，
每份均准确覆盖U1—U257，不计初始化、预热、capture或恢复。
Full／有序Sparse每步3个更新＋2个FA kernel；C每步2个更新＋2个FA kernel。
每份均有771次QKV D2D，Sparse另有257次KEEP D2D；本轮未发现对应memcpy活动缺失，逐步交接内无同步API。
这些是独立Profiler轮的设备活动累计，不与普通wall、Host调用跨度相加。

| 层 | Full更新 ms | 有序Sparse更新 ms | C更新 ms | 有序Sparse FA ms | C FA ms | C更新减少 |
|---|---:|---:|---:|---:|---:|---:|
| 0 | 1.438 | 2.478 | 1.173 | 4.164 | 4.169 | 52.7% |
| 17 | 1.407 | 2.432 | 1.168 | 5.684 | 5.710 | 52.0% |
| 35 | 1.422 | 2.539 | 1.181 | 3.731 | 3.718 | 53.5% |

C的更新＋FA活动相对有序Sparse分别少1.300／1.238／1.371ms；FA变化约+0.005／+0.026／−0.013ms，
没有增加读前排序、全Tensor重建或额外Attention调用。
因此“更新节省全部转嫁给Consumer”的否决情形在本轮没有发生。
设备端收益来自取消后缀搬移及3→2个kernel这组共同机制变化，本轮不能再将二者精确分开。

层17设备活动的完整组件如下，单位ms，均为257步累计：

| 活动 | Full | 有序Sparse | C槽复用 |
|---|---:|---:|---:|
| 更新 | 1.407 | 2.432 | 1.168 |
| Attention | 7.353 | 5.684 | 5.710 |
| QKV D2D | 2.088 | 2.084 | 2.087 |
| KEEP D2D | — | 0.472 | 0.474 |

**Verified（逻辑工作账）：** 有序Sparse三层的tail stage与shift写出合计243.25／101.75／251.75MiB；
C均为0，每层257步仅写2,056条新K/V，共1,052,672B，另写position及近期槽映射各16,448B。
这一逻辑字节量不能当作实际HBM字节；设备trace提供的是时间收益，尚无L2/HBM计数或能量证据。

**Verified（Host诊断，层17 steady，µs/步）：**

| Host范围 | Full | 有序Sparse | C槽复用 |
|---|---:|---:|---:|
| ready／形状／身份／owner检查 | 15.106 | 17.149 | 17.183 |
| QKV staging调用 | 34.957 | 35.259 | 35.031 |
| KEEP D2D调用 | — | 10.804 | 10.786 |
| Graph replay提交 | 9.826 | 10.088 | 9.964 |
| post登记 | 0.907 | 0.912 | 0.917 |

C的GPU表行查找约0.193µs/步，与有序Sparse约0.190µs接近；末排空约27.6µs，仅一次，不作为每步同额收费。
每层24组普通／hook配对，hook/普通总费用比率中位数约1.061—1.109；独立诊断轮本身也漂移，
如层17C普通profile约27.929ms，而正式bench约21.709ms。
上表含Python、驱动提交及可能等待，不能相加重建54.674µs的正式steady，也不能扣除后宣称硬件可省比例。

**Proposed（据证据的解释）：** C减少了实际设备工作，Graph设备跨度也缩短；每步仍经过同样的检查、
3次QKV copy、1次KEEP copy、Graph提交和post交接。它们在Host诊断中没有同步下降，
与“设备提前完成，但完整流水线未因此更快”一致。
这使输入供给／提交与依赖交接成为更重要的剩余问题，但不是已经证明所有差距都是纯CPU计算，
也不能把独立Profiler里的空档全部当作正式运行可消除预算。未知项包括驱动调度、实际重叠和真实在线producer。

### 8.7 显存、首次JIT与运行资源

**Verified（9个独立显存窗口，allocated私有增量峰值MiB）：**

| 层 | Full | 有序Sparse | C槽复用 |
|---|---:|---:|---:|
| 0 | 34.321 | 6.320 | 5.826 |
| 17 | 34.321 | 22.617 | 22.123 |
| 35 | 34.321 | 5.769 | 5.274 |

C各层峰值减少0.494MiB，末态私有allocated增量分别2.827／10.952／2.192MiB，较有序Sparse各少约0.501MiB。
所有路径释放后allocated回到各自基线；reserved峰值仍是Full44MiB、Sparse层0/35为24MiB、层17为44MiB，未同幅下降。
减少主要与取消532,480B scratch、增加8,256B槽映射及取消旧计数状态相符，实际峰值还受分配对齐和Graph快照影响。
KV池仍为2.75／10.75／2.125MiB，两条Sparse的live records、有效KV及预留页一致，未改善静态容量利用。
上述峰值计入候选初始化和Graph临时资源，排除共同输入、模型及predictor，不能称整模型显存收益。

**Verified（JIT隔离）：** [first_jit](../experiments/co_design_kvzap_slot_reuse_20261125_r1/received/first_jit/summary.json)
使用独立空Triton缓存；Full／有序Sparse／C的首次context＋U1＋排空约1,298.261／1,073.154／332.398ms，
包括编译、初始化和构图，不是纯编译时间。缓存条目按0→2→5→7增长；正式bench及profile各层均保持7→7，
未出现新specialization。该summary的scope字符串沿用旧“frozen”措辞，实际CLI／rows均为本轮三条stream路径，
以路径和执行源码为准，不将其当作另外测量了Frozen控制。

**Verified（公共离线费用）：** bench加载原轨迹约1,618.491ms一次，每层共同Adapter／QKV准备及上传
约1,029.256／882.115／995.088ms，每层payload 19,935,232B，仍持有257个预备帧。
这些共同费用另列，完整离线程序需要加一次加载及相应公共准备；不把候选后端的小幅差额说成整份离线程序或LLM加速。
GPU决定表准备／上传则已经在两条Sparse各样本初始化内收费，没有免费删除feeder。

**Verified（资源）：** 321条GPU状态及152组compute PID采样中，每组最多一个本任务PID，
5个顺序PID对应五阶段，未观察到同卡竞争。与普通bench／profile实际计时区间重叠的12／8条采样均为
SM1,095MHz、显存1,215MHz；bench温度41—42°C、显存577—601MiB，profile温度42°C、显存557—613MiB。
没有显存容量压力；未锁频且采样有限，不能排除短时干扰、共享Host或驱动长尾。

### 8.8 C的验收结论与停止点

| 问题 | 本轮结论 |
|---|---|
| 能否保持原KVzap选择、生效边界及身份？ | **Verified：可以，在本轮3层4K/257、W128、单Query范围内通过** |
| 物理时间顺序及128行搬移是否必要？ | **Verified：本profile不必；槽复用可取消，成熟KEEP不换槽** |
| 是否把成本转移到读前重排？ | **Verified：没有；现有FA直接消费，无额外调用，数值通过，FA活动基本不变** |
| 更新＋消费的设备工作能否减少？ | **Verified：能，设备更新活动约减半，更新＋FA累计各少约1.24—1.37ms** |
| 完整后端是否明显更快／是否回本？ | **Verified：未得到明显改善；总wall仅少约0.2%—0.7%，steady略增，仍慢于Full约41%—44%** |
| 是否证明专用搬运硬件有必要？ | **Unknown：没有；软件表示已经移除了大块后缀搬移，旧搬移量不能继续作为必要硬件预算** |

**Proposed（研究收敛）：** 保留C作为已验证的替代表示与GPU候选，原有序Sparse／Full继续冻结保留。
本次不是“没有可改进之处”的证据，而是将两个问题分开：GPU局部更新可以简化，但当前输入交接和提交方式仍未把设备优势兑现成wall优势。
不据此继续微调C的kernel；若后续获授权，应优先讨论已有A类生产者／执行交接合同，以及完整关键路径中哪些费用真正可移除。
是否需要专用硬件必须在这种更合理的软件表示下重新计价，不能使用旧128行搬移、旧40-kernel或CPU feeder开销作硬件收益。

**Unknown／本轮停止：** 真实在线QKV／KEEP生产及跨stream、长输入／长输出迁移、多Query／滑窗／位置bias、
动态页池、实际HBM／能量、整模型吞吐和硬件成本均未由本轮证明。
本次只取回复核既有结果并更新本报告，没有修改执行代码、重跑实验或自动进入A/B/D、RTL。

## 9. 输入供给、交接与提交方式审查（2026-11-25）

**范围：** 只检查当前Full／有序Sparse／C槽复用的源码、已有结果及设备trace。
保留§8冻结结果，不修改执行代码、选择、生效边界、Page布局、Consumer或环境，不运行新测试／实验。
本节细化§7的A类问题，不将“GPU已有KEEP”直接等同于“生产者已接入”或“无需交接”。

### 9.1 当前输入究竟来自哪里

| 数据／过程 | 当前实现与证据 | 解释与边界 |
|---|---|---|
| 原始Q/K/V及决定 | `run_kvzap_software_loop.py`在真实Attention与DMS post边界采集；`prepare_layer`重建Adapter并核对集合 | **Verified：真实算法轨迹，不是随机输入；当前计时却不执行原模型或predictor** |
| Q、新K/V供给 | `run_kvzap_incremental_reference.py::prepare_layer`事先把全部B帧上传GPU；`prepare_common`单列共同费用 | **Verified：当前步取已驻留Tensor引用，不是CPU每步上传；下步QKV不依赖当前重放输出生成** |
| KEEP供给 | `prepare_gpu_keep_rows`从真实CPU Snapshot提取完整B行、stack、一次H2D并建立GPU行视图；两条Sparse每样本初始化内计费 | **Verified：每步取前驱合法决定行，U1用内部全KEEP；不是每步CPU阈值判断／H2D，也不是在线predictor** |
| post记录 | `run_sequence::commit`推进版本，并给`post_selected_cpu`赋现有Tensor引用 | **Verified：没有逐步复制／扫描完整Snapshot；版本推进不等于设备完成** |

源码：[共同输入准备](../../tools/run_kvzap_incremental_reference.py)、[GPU feeder与计时入口](../../tools/run_kvzap_streaming_comparison.py)、
[真实采集入口](../../tools/run_kvzap_software_loop.py)。
Runtime本身只接当前输入、没有未来表；测试driver仍拥有B帧及B行决定，二者不能混淆。
因此未知实际输出N的Runtime接口已经成立，但当前离线供给端的准备量仍随B增长。

**Verified（原生前端源码）：** `KVzapPress.score`在hidden states所在设备运行预测器，
`DMSPress.forward_hook`保留score窗口，在成熟时产生最终DROP；若配置`drop_mask_transform`，以变换后结果为准。
后端所需的是该最终决定对应的KEEP，不是score。当前重放没有执行score生产、窗口维护或DROP→KEEP适配。
原生`torch.where`、历史masked indices追加及采集用CPU复制，也没有进入本轮后端计时。
源码：[KVzap predictor](../../kvpress/presses/kvzap_press.py)、[DMS成熟决定](../../kvpress/presses/dms_press.py)。
**Unknown：** 真实前端能否以稳定GPU槽直接发布最终KEEP、所需适配及费用；目前不能把预加载决定表称为该适配的验证。

### 9.2 当前每步的提交链及成本归属

**Verified（源码）：** C继承`StreamingKVExecution.execute/commit_post/finish`的交接方式，
只更换Graph内更新表示；Frozen Graph也把QKV／KEEP staging放在Graph外。

```text
Host取当前GPU Q/K/V、前驱KEEP引用
  → ready检查：call/post/容量/owner + Tensor规格与别名
  → Q、K、V分别record_stream并D2D复制进固定输入槽
  → Sparse的KEEP另行record_stream并D2D复制进8B固定槽
  → 一次Graph replay〔C：写入 → 长度/位置发布 → Attention〕
  → Host登记post；同stream旧Reader先入队，才能允许下一步覆盖
```

源码：[Streaming执行](../../kvpress/research/sparse_kv_streaming.py)、
[C执行与Consumer](../../kvpress/research/sparse_kv_slot_reuse.py)、[Frozen Graph](../../kvpress/research/sparse_kv_graph.py)。
Graph中的FA Python wrapper、query view及输出reshape不在每步Host回放时重新执行；不能再将其当成逐步待消除工作。

**Verified（本次重读层17三份既有trace）：** 257步中，各路径QKV范围都有771次`cudaMemcpyAsync`，
两条Sparse的KEEP范围另有257次；各路径均有257次`cudaGraphLaunch`。上述交接／replay范围没有同步API。
即Full每步3个copy提交＋1个Graph提交；Sparse每步4个copy提交＋1个Graph提交。
这里数的是提交操作，不把Graph内部kernel数混算为Host launch数。
本profile的Q/K/V合计仅12KiB/步，KEEP仅8B/步；工作量小不代表Python／PyTorch／驱动提交费用为零。
证据：[层17 C trace](../experiments/co_design_kvzap_slot_reuse_20261125_r1/received/257/profile/layer_17_sparse_stream_reuse_graph_trace.json)，
同目录的Full／有序Sparse trace，及§8.6全部层结果。

层17 C的既有Host诊断为：ready约17.183µs/步、QKV staging调用35.031µs、KEEP交接10.786µs、
Graph提交9.964µs、post登记0.917µs；表行引用仅约0.193µs。
这些是带观测的Host调用范围，不是纯CPU执行，也不能相加还原正式54.674µs/步。
设备KEEP复制累计0.474ms／257步约1.84µs/步，不能将Host的10.786µs全解释成8B搬运时间。
具体数值及测量扰动沿用§8.6；本次未新测量或把diagnostic差额转为可兑现收益。

**Verified（同步位置）：** 正常计时不启用`observe`中的`.item()`、materialize或身份Oracle；
`timing_sample`只在初始化及指定前缀1/4/128/130/257记录并等待event，末尾另排空owner。
首次构图还有快照／预热／恢复同步。因而存在已计费的初始和检查点等待，不能称完全无Host等待，
但也没有“每步先等GPU完成、再回读KEEP”的现存问题。性能计时不包含输出用于后续模型计算的Reader。

### 9.3 哪些义务必须保留，哪些来自当前输入接口

| 项目 | 当前原因 | 审查判断 |
|---|---|---|
| shape/dtype/device、K/V连续性、输入别名检查 | 每步允许新的外部Tensor；检查读取Host元数据，不回读GPU数据 | **Verified／Proposed：当前接口下有用途；固定且由Runtime拥有的来源缓冲区可在登记时保证，不应只删除检查而仍接任意Tensor** |
| `record_stream` | context不持有来源Tensor；保护异步copy完成前的分配器生命周期 | **Verified／Proposed：对临时来源不能盲删；若来源固定且持有到排空，可由明确所有权替代。它不保护来源被主动覆写，也不建立跨stream数据ready依赖** |
| QKV及KEEP staging | 当前来源逐步地址不同，Graph读固定地址 | **Verified／Proposed：是当前Graph输入适配，不是算法要求额外复制；能否合并提交或直接生产到固定槽取决于上游接口** |
| call、前驱post、成熟位置、容量 | 确保U(t)消费合法前驱决定，既不提前DROP也不重复／遗漏更新 | **Verified：语义义务每步存在；可由上下文和顺序表达，不要求每步生成完整descriptor，但不能靠预知未来跳过** |
| input ready、旧Reader完成、槽可复用 | 异步writer／reader共享输入、pool及输出存储 | **Verified：必须有真实执行依赖；可以由同stream排序表达，无需新增每步CPU同步** |
| 完整B表及B份GPU QKV | 保存轨迹的条件重放生产者 | **Verified：是本测试供给选择，不是未知N在线执行的必要准备；删除它后必须补上并计费真正的当前输入供给** |

**Verified（当前安全边界）：** API要求输入已经在owner stream就绪；仅检查调用时的当前stream，并不能证明别的stream已写完。
跨stream生产者必须先建立ready事件／等待依赖。`commit_post`只推进Host逻辑版本，不能代替该ready或GPU Completion。
同stream下，只要生产／copy／Graph／下游Reader／下一次覆写按依赖入队，就不需要每步Host等待。
若生产者或Reader在别的stream，当前测试不能证明其安全交接；还需防止下一步覆写尚未使用完的输入或Graph输出槽。
源码：[post登记](../../kvpress/research/sparse_kv_resident.py)、Streaming的`execute/finish`；
[现有生命周期测试](../../tests/test_sparse_kv_streaming.py)只作源码依据，本轮未重跑。

### 9.4 一个有界的后续方向：固定当前输入槽与明确生产／消费依赖

**Proposed，尚未实现或启动：** A类验证应只改变生产者—执行器交接合同，保留C的两个kernel、布局、Consumer和全部选择边界。
目标是判断“输入交接与Graph能否组成更少Host提交的执行段”，不继续压缩post赋值等微小热点。

1. 一次登记当前Q/K/V及Sparse最终KEEP的固定GPU槽、规格、所有权和owner stream；容量B与实际停止N继续分开，
   不为全部未来帧逐一登记。U1无前驱成熟决定，U2起仍消费上一post在合法成熟位置的最终KEEP。
2. 生产者填槽→数据ready→更新／发布／Attention→旧Reader完成→槽复用，给出唯一可检查的顺序。
   单stream优先；跨stream必须明确事件，不把`record_stream`当fence。
3. 固定来源地址可作为扩大Graph捕获范围的候选；直接写执行器输入槽也可作为上游能力假设。
   两者尚未证明可与真实前端连接；固定槽本身不会自动减少提交，更不保证消除copy。
4. 计入生产者填槽、必要转换／复制、ready及输出使用依赖。若只是把原4次Host copy移到“feeder”标签下，
   或在外面先copy进新槽、图内再copy一次，不能宣称原交接费用被消除。
   用GPU轨迹表模拟填槽仍只能是条件重放，表的准备／上传／存储和取行工作须计费，不能称在线验证。
5. Full必须得到相同QKV供给和提交改进；Sparse独有的KEEP生产／交接仍单列。
   同时保留旧执行合同作为控制；不能只改善Sparse的三次共同QKV copy，再用旧Full声称回本。

这一方向不是要求重新实现调度器或专用硬件。若连同生产端收费后无法减少总提交／总wall，或需要增加拷贝与等待，
应保留负结果；不得靠排除feeder或初始化改变结论。是否实施及具体采用哪一个提交方案另行讨论。

### 9.5 本次审查结论

**Verified：** C确实减少GPU更新工作；当前输入供给、4次Sparse D2D交接和Graph外Host检查／提交没有随之改变。
最新路径已经没有旧40多个更新kernel、逐步CPU KEEP上传、全历史重建或128行搬移，不能继续把它们算作剩余瓶颈。

**Proposed（解释）：** 当前值得检验的是交接接口和执行段边界，而非继续假设搬KV更快就能兑现加速。
固定输入／生命周期合同可能让软件减少通用Tensor接口费用，但其中QKV部分同样应改善Full。

**Unknown：** 正式无Profiler运行中Host供给、驱动与设备等待各占多少关键路径；生产端计费后的净收益；
真实在线predictor到最终KEEP槽的适配；跨stream与下游Reader接入；是否能缩小Sparse相对Full差距。
当前证据既不证明“所有差距都是CPU问题”，也不证明这些费用是GPU不可避免、必须由专用硬件接管的下界。

## 10. A实现：登记来源与GPU填槽共同提交（2026-11-25）

### 10.1 本轮实现范围与来源合同

**Verified（代码）：** 新增[登记执行入口](../../kvpress/research/sparse_kv_registered.py)和
[Triton供给kernel](../../kvpress/research/sparse_kv_registered_triton.py)，扩展现有
[比较入口](../../tools/run_kvzap_streaming_comparison.py)的`--registered-input`模式。
七个已有Graph／Resident／Streaming／Paged／C运行时与上轮C源码快照逐字节一致。
选择、post生效边界、保护窗口、P256静态预留、C两个更新kernel和FA Consumer不变。

**Verified（生产者边界）：** 本轮采用保存轨迹的GPU生产者，仍有完整B帧QKV和B行KEEP；
不把它命名为无未来输入的在线模型。后端固定槽大小不随实际N增长，执行可在N≤B停止，
但条件重放生产者的来源登记／KEEP准备仍随B增长，这轮未解决在线初始化的全部问题。
没有接入predictor、动态页管理或新的Attention。

登记时一次核对QKV规格／别名，持有原GPU Tensor引用并登记owner stream生命周期；
生成`int64[B,5]`的Q/K/V地址及Q的head/channel stride表并上传。
它允许原Q非连续，不额外重建QKV Tensor。B=257时新增地址表10,280B；
Sparse另有已计费的`bool[B,8]`决定表2,056B，沿用原始Snapshot提取规则。
不再为新路径建立B个KEEP行view；Full不承担KEEP准备或存储。

来源在owner上ready后登记，并在执行到排空期间保持不变；Runtime持有来源至排空，不接受逐步换入任意Tensor。
这是一条更强的输入合同。未来在线生产者如何提供可更新的有界槽仍为**Unknown**，
不能用本次保存轨迹的不可变来源协议代替它。

### 10.2 每步执行及计费变化

**Verified（代码及本地实际GPU功能）：** 新路径每步保留call／前驱post／容量／owner检查，
随后提交一次Graph，Graph内顺序如下：

```text
GPU producer_fill：由当前device position选择本行Q/K/V及前驱KEEP，写固定槽
  → 原Full追加／发布，或原C write／publish
  → 原FlashAttention Consumer
```

设备position只由原发布kernel推进；U1填全KEEP，U2起读当前行对应的上一post最终决定。
新kernel不评分、不改变选择、不处理Page或KV生命周期，也不读取下一步决定。
沿用同stream旧Reader先入队、再允许下次覆盖的合同；post登记仍不是GPU Completion，末尾仍排空。

**Verified（未消失的工作）：** QKV每步仍复制12KiB，Sparse KEEP仍写8B，另增加地址／stride查询。
只是这些填槽工作从4次Host `copy_`提交变成一个真实GPU供给kernel，捕获在同一次Graph内。
Full获得相同供给机制，3次Host QKV copy也被替换。
每步不再检查来源Tensor或调用`record_stream`；这些被前移到来源登记，不是免费删掉。
保留首步整池快照、3次预热、4次恢复；预热／capture的填槽也位于已计费构图内，不借此宣称启动费用下降。

**Proposed（尚未测量的收益）：** 减少Host小操作提交，有可能让设备的局部更新收益反映到wall。
新增供给kernel、地址表初始化和所有权登记也可能抵消收益；本轮不预设更快。
新路径仍由Host逐步提交Graph，没有常驻设备调度器。

### 10.3 同轮对照入口与验收

`--registered-input`提供四条路径：

| 路径 | 数据更新／Consumer | 输入与提交 |
|---|---|---|
| `full_stream_graph` | 冻结Full | 原3次D2D＋Graph |
| `sparse_stream_reuse_graph` | 冻结C | 原3次QKV＋1次KEEP D2D＋Graph |
| `full_stream_registered_graph` | 同一Full | 登记来源，供给kernel与后端一起Graph提交 |
| `sparse_stream_registered_graph` | 同一C | 同样的来源登记／供给，另消费最终KEEP |

**Verified（计费入口）：** 初始化内计来源检查／引用持有、CPU地址表构造和H2D；Sparse的CPU决定提取／stack／H2D仍计一次。
共同原始轨迹加载、Adapter及QKV上传按旧合同单列；新路径不将额外准备藏入共同费用。
私有显存窗口包含新增地址表；原始QKV已作为共同驻留输入，只增加引用，不重复声称这部分显存为私有分配。
实际填槽kernel在每次Graph执行中计费，分项时通过独立device trace识别，不能用Host Graph调用跨度代替其设备时间。
`context_create`与其内部登记／上传范围有重叠，不把插桩子项再次相加成总费用。
入口保留first-JIT、正确性proof、配对event/wall、独立显存及普通／插桩诊断功能；正式测量须先有同配置proof。

**Verified（本地功能）：** 新增[8项A专项检查](../../tests/test_sparse_kv_registered.py)，
连同Streaming、C、计时合同回归共49项通过。实际执行RTX 3060上的Triton供给／更新及Graph，Attention使用明确的GPU reader替身，
不是本地FA验收或性能证据。覆盖不同地址／内容／stride的Q、精确K/V、前驱KEEP、成熟边界、N=0/4/130且B=257、
旧输出Reader、源引用保留及释放、错误call/post/stream拒绝，以及无逐步GPU回读、无逐步来源重复检查／生命周期登记。
两处测试辅助代码问题（pytest保留的`setup`命名、标量byte view）已在本地修正后重跑通过，未改算法或放宽数值门槛。

**Verified（远程运行已结束并取回复核）：** `algorithm` GPU6，tmux `kvzap:registered-input-1125-gpu6`，
远程根`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261125_registered_input_r1/`。
本地运行快照和脚本位于[实验目录](../experiments/co_design_kvzap_registered_input_20261125_r1/)。
复用原4K/257输入，B=257；独立首次JIT后，四路径在layers 0/17/35上验证4和130步，
保留真实FA同集合原门槛、原始raw K/V独立oracle、身份／位置／前驱检查，以及无逐步observer的终态检查。
本次没有正式bench／profile阶段。流水线于北京时间2026-11-25 16:00:17退出0，实际摘要和日志已取回：
[4步验证](../experiments/co_design_kvzap_registered_input_20261125_r1/received/4/validation/summary.json)、
[130步验证](../experiments/co_design_kvzap_registered_input_20261125_r1/received/130/validation/summary.json)、
[首次JIT](../experiments/co_design_kvzap_registered_input_20261125_r1/received/first_jit/summary.json)。

### 10.4 真实输入验收结果与下一关口

**Verified（限定范围功能通过）：** 四条目标路径、3层，4步为96次逐步plain/hook检查＋12次无observer终态，
130步为3,120次逐步检查＋12次终态。仅两条新入口分别为54和1,566次（含终态）。
各项finite／精确K/V及原数值门槛通过；新路径的逐步数值统计和终态统计与同类Full／C控制一致。
另逐步检查供给槽的Q、新K/V精确等于当前真实帧，KEEP等于上一post对应成熟记录的最终决定，未仅检查最终Attention误差。
130步下新Sparse三层的最大误差／原允许误差均≤0.5；同一套原始门槛未放宽。

**Verified（生命周期与限制）：** 固定B=257，在N=4/130结束，末post分别9/261；
无逐步observer的执行仍得到相同终态，未执行N+1更新。
130步覆盖首个Decode-born位置4096的出生U1→post129成熟→U130生效，每层8条、共24条完整链。
该子集每head仅1条目标新生链；层0/17全层合计同时出现KEEP/DROP，层35这批目标记录全DROP，
不能称每head双分支或完整257步验收。原始全部决定表也单独按前驱post核对。

**Verified（准备和环境）：** 每条新路径持有771个QKV视图引用，地址／stride表10,280B；
新Sparse另持有2,056B KEEP表，130步实际填槽130次、读取成熟行129次，逻辑QKV写入1,597,440B、KEEP写入1,040B。
这些为代码／逻辑账，尚不是device trace的提交计数、HBM流量或私有显存峰值。
独立首次JIT缓存按0→2→4→5→6增长；最后两项对应Full/Sparse供给kernel编译，首context费用含登记／构图／预热，不是稳态性能。
远端沿用Python3.12.12／Torch2.10.0+cu128／Triton3.6.0／FA2.8.3.post1；
125条GPU状态和60组进程采样未见同卡多进程，无容量压力，但这不是正式计时资源验收。

**Proposed（下一关口，未启动）：** 先补齐同轮257步四路径正确性proof，再使用已有测量入口比较旧／新Full和旧／新C。
保留配对event/wall、初始化和首步构图、源登记／表上传、完整每步执行、独立device trace及显存峰值。
重点检查一次Graph内的供给工作与减少Host提交后的净效果，所有新增准备均计费；不顺带继续修改kernel或Consumer。
正式性能、初始化回本、真实在线供给及长输出仍为**Unknown**，不能由本次功能通过宣布A已带来加速。

### 10.5 A四路径性能对照启动与冻结边界

**Verified（授权、源码与资源检查）：** 用户要求先看性能对照，再讨论后续工作。
本轮执行文件与§10.4已验收的A源码快照一致，未修改Runtime、kernel、Consumer或算法。
同时检查两台服务器：algorithm全部GPU已有其他任务，GPU6/7各约18GiB占用且100%利用率；
algorithm_new/node01的GPU7为空闲A100 PCIe 40GB（约17MiB、0%、无compute PID），选它运行全部路径。
资源状态仅为启动时观察，流水线继续记录GPU状态／进程，并在各阶段开始前检查空闲条件。

| 项目 | 本轮固定配置 |
|---|---|
| 服务器／GPU | `algorithm_new`，hostname `node01`，GPU7；UUID `GPU-d2181103-fab0-e425-69d4-5529ada5f932`；A100-PCIE-40GB |
| 现有环境 | `/home/myserver/san/zsy/zsy_2/FastKVZip/.venv/bin/python`；Python3.12.15、Torch2.7.0+cu128、Triton3.3.0、FA2.8.3.post2；只复用环境，不调用FastKVzip helper或修改依赖 |
| 输入 | 原`20261117_incremental_pages_r2/257/capture/attention_inputs.pt`，1,029,028,109B；这是algorithm上4K/257副本的原始来源，未重新采集 |
| 轨迹／布局 | 原4K输入，B=N=257，layers 0/17/35，原选择／post边界／W128／P256／同一Consumer |
| 四路径 | 旧Full、旧C Sparse、新登记Full、新登记C Sparse，使用`--registered-input` |
| 正式计时 | 每层32组平衡交替顺序，每组四条路径；配对event/wall，前缀1/4/128/130/257，所有长尾保留 |
| 分项与显存 | 每层32组plain/hook诊断；另12份device trace、12个独立私有显存窗口；不把插桩Host跨度当正式稳态或纯设备时间 |
| 顺序／失败处理 | 独立空缓存首次JIT→4步正确性→257步正确性→bench→profile；同环境proof通过才允许测量，任一阶段失败停止 |
| tmux | node01的`kvzap:registered-perf-1125-gpu7`；该服务器此前没有`kvzap`，按用户统一会话约定新建，历史session保持原样 |

**Verified（记录位置）：** 本地[脚本及源码快照](../experiments/co_design_kvzap_registered_input_performance_node01_20261125_r1/)
已保存；远程独立根为
`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261125_registered_input_performance_node01_r1/`，
其中`run/stages.tsv`与`run/exit_code`记录阶段和退出状态，`first_jit/`、`4/validation/`、
`257/validation/`、`257/benchmark/`、`257/profile/`分别保存结果。没有覆盖此前SXM验证或性能结果。

**Proposed（结果判断口径）：** 先比较旧／新Full与旧／新Sparse，确认A的共同提交改进；
再比较本轮新Sparse／新Full，判断稀疏独有的净收益。保持来源登记、地址表／KEEP表准备上传、
初始Packing、构图／复位、实际填槽、更新、Attention及末排空完整计费；共同离线加载／QKV准备继续单列。
新环境的结果只能与同轮控制比较，不能把PCIe与SXM、Torch2.7与2.10的差额归给A。

**启动时状态（历史）：** 完整正确性、计时、显存、trace与资源复核当时尚未完成，不能由启动宣布性能改善或回本。
启动后一次检查确认：北京时间16:15:55开始，阶段日志记录首次JIT与4步验证PASS，16:16:34进入257步验证；
这些启动状态不是完整结果验收，本轮不反复轮询。
任务完成后只取回复核和讨论；不自动追加优化、接在线模型、动态页管理或硬件开发。

### 10.6 完整取回与正确性复核

**Verified：** 流水线于北京时间2026-11-25 16:25:14退出0。首次JIT、4步／257步验证、bench、profile均结束；
JSON、12份trace、环境／GPU／进程日志及运行代码已取回
[本地实验目录](../experiments/co_design_kvzap_registered_input_performance_node01_20261125_r1/received/)。
关键执行文件与启动快照及本地源码一致。本次只读取既有制品和两台机器的框架源码，没有修改执行方式或启动新实验。

**Verified（实际检查）：** [4步](../experiments/co_design_kvzap_registered_input_performance_node01_20261125_r1/received/4/validation/summary.json)
四路径合计108次FA检查；[257步](../experiments/co_design_kvzap_registered_input_performance_node01_20261125_r1/received/257/validation/summary.json)
为6,168次plain/hook逐步检查＋12次无逐步observer终态，共6,180次，其中新入口3,090次。
实际K/V精确、输出finite、原数值门槛、QKV填槽、前驱KEEP与生效边界通过；
新Full／新Sparse的逐步及终态数值统计分别与同轮旧Full／旧C一致，没有放宽门槛。
新Sparse三层最大误差／原允许误差为0.8／1.0／0.5。

每层1,024条、合计3,072条Decode-born成熟→后继消费链完整；末post为515，不虚构U258更新。
层0的head2/4/7、层35的head0/1/3在这批目标新生记录中未出现KEEP，保留该覆盖限制；层17各head覆盖双分支。
每个普通样本、插桩样本、显存窗口及trace的执行账／feeder账都与本轮proof一致。
96组正式试次共384个样本，每层每条路径在四个顺序位置各出现8次；
96组profile共768个plain/hook样本，每个变体在八个位置各出现4次。

### 10.7 稳态明确改善，完整总费用尚未稳定回本

**Verified（正式普通样本）：** 下表为单层U2—U257的平均每步wall中位数，单位µs；
先对每个样本用末点减U1，再除256，包含区间内输入供给、执行、检查点等待及末排空。
不是整模型单token生成时延，也没有从event中扣Host构图时间。
证据：[benchmark](../experiments/co_design_kvzap_registered_input_performance_node01_20261125_r1/received/257/benchmark/summary.json)。

| 层 | 旧Full | 旧C Sparse | 新Full | 新C Sparse |
|---|---:|---:|---:|---:|
| 0 | 64.755 | 54.210 | 53.508 | 35.214 |
| 17 | 64.654 | 58.596 | 53.330 | 43.286 |
| 35 | 64.572 | 53.342 | 53.305 | 32.629 |

同组配对比率中位数：新Full相对旧Full稳态减少17.4%／17.5%／17.4%；
新Sparse相对旧C减少35.0%／26.1%／38.9%；新Sparse相对新Full减少34.2%／18.8%／38.8%。
上述三种比较在每层均为32/32组更快。设备执行与末排空全部计费，改善不只来自缩短初始化。
本轮旧C也已比旧Full稳态快约9%—17%；这属于本轮平台／环境下的观察，
不能把此前SXM结果与本轮数值的全部差额都归给A。

**Verified（完整后端费用）：** 含初始化、首步构图及257步的wall中位数如下，单位ms。
共同离线加载／QKV准备另列于§10.10；下表不是完整离线程序或LLM总时延。

| 层 | 旧Full | 旧C Sparse | 新Full | 新C Sparse |
|---|---:|---:|---:|---:|
| 0 | 206.432 | 204.189 | 201.045 | 197.048 |
| 17 | 152.491 | 155.933 | 143.737 | 152.668 |
| 35 | 118.449 | 121.133 | 119.500 | 118.520 |

**必须按同组配对判断回本，不能用上表两个独立中位数相除。** 启动费用波动较大，
例如层0新Sparse独立中位数低于新Full，但同组配对总费用并不占优：

| 层 | 新Sparse／旧C总费用比 | 更快组数 | 新Sparse／新Full总费用比 | 更快组数 |
|---|---:|---:|---:|---:|
| 0 | 0.9775 | 20/32 | 1.0054 | 14/32 |
| 17 | 1.0002 | 16/32 | 1.0186 | 9/32 |
| 35 | 0.9731 | 27/32 | 0.9995 | 16/32 |

新Sparse相对新Full在1/4/128/130步的配对中位数均更慢，257步只有层35略小于1且仅半数组获胜，
因此尚未建立稳定的完整回本。全部长尾保留，最大总wall约276.191ms；
累计wall/event差绝对值最大约1.631ms。event区间也包含Host供给空档，不能把它当纯GPU忙碌时间。

### 10.8 设备trace和Host诊断：减少的确实是交接与提交工作

**Verified（12份独立trace）：** 每份都有257次合法`cudaGraphLaunch`，由correlation核对其设备活动。
旧Full图内仍为3更新＋2FA kernel，旧C为2更新＋2FA；新路径各多一个`_fill`供给kernel。
新路径的正式逐步范围不再有独立QKV／KEEP memcpy提交，旧Full仍有771次QKV copy API，旧C另有257次KEEP copy API。
图外交接范围未见每步同步API；既有更新kernel和FA调用未被换成另一套计算。

层17完整257步device活动累计，单位ms：

| 活动 | 旧Full | 旧C Sparse | 新Full | 新C Sparse |
|---|---:|---:|---:|---:|
| QKV D2D | 2.538 | 2.536 | — | — |
| KEEP D2D | — | 0.665 | — | — |
| 新供给kernel | — | — | 1.066 | 1.110 |
| 原KV更新 | 2.038 | 1.667 | 2.003 | 1.606 |
| Attention | 10.262 | 8.021 | 10.290 | 8.010 |

新Sparse供给约4.32µs/步，旧QKV＋KEEP复制设备活动约12.46µs/步；更新及Attention基本不变。
因此收益同时涉及更少的Host小操作提交和更低的设备供给活动，不能全部称纯CPU收益。
新图本身因包含供给而从约38.02µs增至42.24µs的中位设备跨度；旧图外的复制不能漏掉，
不能据图内跨度增加反向判断完整每步更慢。
层35旧Full的U1有3个copy API却缺对应memcpy活动，已保留，未补零或插值；该路径的device copy累计只覆盖U2—U257。
其余设备关联完整，本文分项表使用完整的层17；此缺口不改变正式wall/event测量。

**Verified（层17 Host诊断，µs/步）：** 旧C的ready检查约17.07、QKV staging调用33.79、KEEP交接10.31、
Graph提交9.72；新C分别为6.69、无图外staging、无图外KEEP copy、7.75。post登记约0.84→0.67。
初始化新增来源登记约2.59ms、地址表上传约0.031ms；KEEP提取／stack约2.64ms、上传约0.031ms仍保留。
来源登记是context_create的子范围，不能重复相加。这些是独立插桩调用范围，不相加重建正式43.286µs/步。
plain/hook完整总费用比率中位数约0.995—1.021，但启动漂移会稀释该比率，不能据此认定每步插桩扰动同样小。

**Verified（排队与排空）：** 新Full／新Sparse的层17末排空约4.43／3.18ms，旧路径约0.053／0.039ms，
均已计入末检查点。Host可以更快提交，剩余GPU队列在末尾排空；这不是漏计执行，也不能当成新增的逐步同步费。
**Unknown（在线迁移）：** 重放的未来QKV／KEEP已经存在，Host可连续排队；
真实在线模型需依赖前步输出生产新输入，其生产和就绪关系尚未接通。不能直接把这轮吞吐映射为在线逐token时延。

### 10.9 大额启动费用定位：capture范围包含框架Host维护

**Verified（正式记录）：** 初始化（首步之前）的wall中位数，单位ms：

| 层 | 旧Full | 旧C Sparse | 新Full | 新C Sparse |
|---|---:|---:|---:|---:|
| 0 | 0.957 | 6.443 | 3.543 | 8.935 |
| 17 | 1.797 | 7.082 | 4.280 | 9.224 |
| 35 | 0.936 | 6.220 | 3.358 | 8.470 |

新增登记确实增加了首步之前的费用。更大的项目是首步Graph构建：各路径中位数在层0约179—187ms、
层17约125—134ms、层35约101—102ms，占完整总费用约83%—91%。其中绝大部分落在`capture`计时范围；
快照、3次预热与恢复各自约亚毫秒到1ms，不能把全部构图费用解释为KV池复制。
这些都是首步内费用，不与总费用再次相加，也不是已隔离的首次Triton JIT。

**Verified（本次只读框架源码调查）：** node01实际安装的
`/home/myserver/san/zsy/zsy_2/FastKVZip/.venv/lib/python3.12/site-packages/torch/cuda/graphs.py`
中，Torch2.7的`graph.__enter__`在capture_begin前依次执行`torch.cuda.synchronize()`、无条件`gc.collect()`和`torch.cuda.empty_cache()`。
12份trace里，构图范围最大的Host API间空档约80.9—128.4ms，均在`cudaDeviceSynchronize`结束与`cudaFree`开始之间，
与该GC／Host维护区间一致；不是某个更新kernel或`cudaGraphInstantiateWithFlags`本身执行了这么久。

同时读取algorithm现有Torch2.10的对应源码：`gc.collect()`由`torch.compiler.config.force_cudagraph_gc`控制，
该环境读取值为False；本项目入口没有改写该配置。
**Proposed（归因解释）：** 当前PyTorch入口的Host垃圾回收是大额capture费用的主要嫌疑，
离线轨迹／proof等活跃Python对象及共享Host调度也可能影响它。
**Unknown：** 没有独立测量GC本身，不能把上述空档全部精确归给GC，更不能直接扣除后宣布净加速。
本轮未修改框架、关闭GC、排除首步或换环境重跑。
同平台四路径仍按实际费用比较；这部分既不能当作KV算法必需成本，也不能作为专用硬件可独占消除的预算。

### 10.10 显存、JIT、公共准备与资源

**Verified（12个独立显存窗口）：** 私有allocated峰值增量MiB如下；各窗口释放后allocated均回到基线。

| 层 | 旧Full | 旧C Sparse | 新Full | 新C Sparse |
|---|---:|---:|---:|---:|
| 0 | 34.321 | 5.826 | 34.332 | 5.836 |
| 17 | 34.321 | 22.123 | 34.332 | 22.133 |
| 35 | 34.321 | 5.274 | 34.332 | 5.285 |

新增路径各多约0.0103MiB（10.5KiB），与地址表分配对齐一致；初始KV池和保留集合没有改变。
新Full末态增量17.036MiB，新Sparse为2.837／10.962／2.203MiB。
reserved峰值仍为Full44MiB，Sparse层0/35为24MiB、层17为44MiB；没有同幅变化。
这些不含共同输入、模型或predictor，不能称整模型VRAM收益；CPU来源引用的持有也不等于新增GPU Tensor分配。

**Verified（JIT隔离）：** 独立空缓存首轮按0→2→4→5→6增长；四路径首次context＋U1＋排空约
1,437.1／992.4／584.6／565.2ms，包含初始化与构图，不是纯编译或稳态时间。
验证／预热后缓存为9项，各层正式bench与profile均保持9→9，没有测量中新增特化。

**Verified（公共离线准备）：** 正式bench轨迹加载约1,435.748ms一次；层0/17/35共同Adapter／QKV准备上传
约1,241.597／928.935／1,043.586ms，每层19,935,232B，仍保留257帧。
它们不因A而免费消失；完整离线程序需计入，相同起点的后端对照则单列。

**Verified（资源观察）：** 557条GPU状态、258组compute PID采样，每组最多一个任务PID，5个顺序PID对应五个阶段。
与正式bench／profile计时区间重叠的59／92个采样均为SM765MHz、显存1,215MHz；
bench显存约577—601MiB、温度32—33°C，无容量压力。
未锁频，采样不能排除短暂干扰或共享Host问题。该机PCIe、SM频率和软件环境与此前SXM不同，不跨轮拼接性能。

### 10.11 A本轮验收与停止结论

| 问题 | 结论 |
|---|---|
| 功能、选择与生效边界是否保持？ | **Verified：通过本轮4K/257、三层、单Query范围验收** |
| 提交与供给是否真的改变？ | **Verified：图外多次copy提交消失，真实供给kernel进入同一Graph，准备和执行均计费** |
| A是否有每步性能收益？ | **Verified：在本条件重放下，Full稳态约快17%，Sparse约快26%—39%** |
| 新Sparse是否优于合理的新Full？ | **Verified：稳态快19%—39%，各层32/32组；257步完整总费用未稳定回本** |
| 比较是否公平？ | **Verified：声明的同源重放合同、同轮同卡同环境、对称改进与计费成立；完整费用判断受启动大额波动限制** |
| 是否已经证明线上LLM或硬件收益？ | **Unknown：没有；完整轨迹预登记、在线生产／依赖、长输出和硬件增量仍待研究** |

**Proposed（研究判断）：** A使C的软件设备执行优势更充分地进入稳态费用，说明输入交接与执行组织值得研究。
收益已经由GPU软件供给kernel＋Graph实现，不能重复列为专用硬件独有收益。
后续讨论应区分真实在线生产／交接、算法所需初始化与当前框架／重放维护；
不能继续把旧40个kernel、128行搬移、逐步CPU KEEP上传或本轮全部GC范围当作必要硬件工作。
本轮停在结果复核，不追加优化、长输出实验或RTL。

## 11. A长输出对照：双方启动费用与累计回本（2026-11-25）

### 11.1 目的、输入与计费合同

**Verified（新授权）：** 用户随后要求补充长输出实验，包含Full的构图成本，观察何时能有明确收益。
本轮复用原报告§30.9的真实4K输入＋4096步Decode；不重新生成模型输入，不改变KVzap选择、post生效边界、
Page布局、C槽复用、A供给kernel、Attention Consumer或依赖环境。仍是条件重放，不能替代完整在线生成时延测量。

**Verified（材料与资源检查）：** 原输入在algorithm的
`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261124_graph_long_decode_r1/4096/capture/attention_inputs.pt`，
大小23,938,973,369B，保留原文件，复制到本轮node01独立目录。
两台服务器均已检查：algorithm八张卡均有其他任务；node01 GPU7空闲，无compute PID，约40,310MiB可用。
因此沿用§10同一张A100 PCIe GPU7、同一Torch2.7/Triton3.3/FA2.8.3.post2环境，UUID不变。
长轨迹来自先前algorithm的独立真实采集；不宣称与node01旧257轨迹逐帧相同，四路径只使用本轮同一输入比较。

**Proposed（执行与比较范围）：**

| 项目 | 本轮固定范围 |
|---|---|
| 四路径 | 旧Full、旧C Sparse、新登记Full、新登记C Sparse；主比较为新Sparse／新Full |
| 容量与实际长度 | B=N=4096；所有累计前缀使用同一B和完整来源登记，不按未来KEEP缩小预留 |
| 层及选点 | 层0/17/35；1/4/128/130/257/512/1024/2048/4096步 |
| 普通计时 | 每层32组四路径平衡交替；同组累计wall/event、比率、差额及更快组数；全部长尾保留 |
| 启动成本 | 双方state/context、初始Packing/复制、来源登记、必要KEEP准备上传、首步Graph快照/预热/capture/复位全部计入 |
| 稳态与区间 | U1之后的平均每步，以及相邻选点内同一样本差分；按实际区间步数归一化，绝不相减两个独立中位数 |
| 供给与同步 | 每步填槽／更新／Attention、Host提交及post、各选点同步和末排空均计入；不扣除疑似GC范围 |
| 其他费用 | 首次JIT单独记录；共同离线轨迹加载、Adapter/QKV准备上传单列，完整离线程序需另加，不能称其免费 |
| 显存 | 既有四路径独立窗口，记录allocated/reserved峰值和释放检查；不把CPU输入文件大小当成GPU需求 |
| 执行顺序 | 空缓存首次JIT→B4096/N4正确性→B4096/N4096完整正确性→正式bench；任一步失败停止 |

本轮不再做全长Profiler或新GPU优化。当前图在同一context中复用；全长容量下的来源登记和KEEP表仍依赖B，
不是未知输出长度的最终在线初始化方案。本轮257前缀承担B4096的初始化，不是上一轮B257结果的直接复现。
4096输出结束时完整历史长度为8192；不据此推断几十万token长上下文表现。

**Proposed（先登记判断口径）：** 先分别报告三层，不将三层平均冒充整模型。
以新Sparse／新Full的同组完整wall为主要回本证据，event交叉检查；
某选点配对比率中位数小于1、至少29/32组更快，且后续已测选点保持这一条件，才标记为该观察范围内的稳定收益。
若首次满足仅在4096终点，报告“终点收益”及组数，不宣称已证明持续回本；
若交叉发生在两个选点之间，只给区间，不用线性外推虚构精确token阈值。
这是一项操作性判据，不是置信区间；同时报告收益幅度、差额分布和长尾。
仅稳态更快、总费用未满足时，继续明确写“尚未稳定回本”。

### 11.2 测量入口与启动准备

**Verified（最小代码修改）：** 仅扩展现有`run_kvzap_streaming_comparison.py`长输出选点和相邻区间结果；
`run_kvzap_graph_comparison.py::interval_results`增加可选paths/pairs参数以复用统计，旧入口默认行为不变。
所有Runtime、更新／供给kernel与算法代码未修改。
现有计时、Graph统计及登记执行测试共22项通过（47.49s），覆盖原短选点、长终点、同样本差分、配对身份、
首步构图不能混入稳态收益及原登记路径功能；本地GPU Reader替身不作为实际FA或远端性能证据。

**Verified（记录位置）：** 本地[运行脚本、代码快照和检查日志](../experiments/co_design_kvzap_registered_long_decode_node01_20261125_r1/)；
远端独立根为`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261125_registered_long_decode_node01_r1/`。
输入复制、验证和测量均不覆盖原实验。

**Verified（启动，非验收）：** 23,938,973,369B输入已完成服务器间SCP复制，大小核对通过；
2026-11-25北京时间17:08:37在node01的`kvzap:registered-long-1125-gpu7`启动，窗口ID为`@136`。
`run/stages.tsv`、`run/exit_code`及`run/pipeline.log`记录阶段、退出与总日志；
`first_jit/`、`4/validation/`、`4096/validation/`、`4096/benchmark/`分别保存结果。
该窗口设置完成后保留，方便查看；不会覆盖其他kvzap窗口。
启动后一次检查确认输入与空闲资源gate通过，17:08:45进入FIRST_JIT，GPU7仅见本任务PID 3492861。
**Unknown（启动时状态）：** 远端4/4096正确性、JIT隔离、计时、显存和累计回本尚待流水线运行及完整复核。
随后等待结束，不反复轮询，也不自动优化或扩展更长轨迹。

### 11.3 完整取回与功能、计费核对

**Verified：** node01流水线于北京时间2026-11-25 18:24:23退出0；首次JIT、4步验证、4096步验证和三层bench均结束。
结果、日志和实际运行代码已取回[本地目录](../experiments/co_design_kvzap_registered_long_decode_node01_20261125_r1/received/)，
24GB原输入继续保留两端，不重复下载。实际关键Runtime／kernel／测量源码与启动快照、本地源码一致。
本次仅检查现有结果并更新文档，没有重新执行模型、GPU实验或修改实现。

**Verified（原数值门槛）：** [4步结果](../experiments/co_design_kvzap_registered_long_decode_node01_20261125_r1/received/4/validation/summary.json)
为108次检查；[4096步结果](../experiments/co_design_kvzap_registered_long_decode_node01_20261125_r1/received/4096/validation/summary.json)
四路径共98,304次plain/hook逐步检查＋12次无observer终态，共98,316次，其中新两路径49,158次。
K/V精确对应、输出finite、原误差门槛、前驱KEEP、实际填槽和位置检查通过；
新Full／新Sparse的逐步及终态数值统计与同轮旧Full／旧C各自一致。
新Sparse三层最大误差／允许误差为0.9412／1／1；没有放宽数值门槛。

三层各31,736条、合计95,208条新生记录成熟→下一Attention消费链完整，末post为8193，无U4097虚构整理。
层0 head2/4/7、层35 head0/1/3仍未出现新生记录KEEP，保留覆盖限制；层17各head覆盖KEEP/DROP。
96组共384个普通计时样本，四路径在每个顺序位置各出现8次；全部样本的执行与feeder账对应本轮proof。
从原始样本重算累计、首步、稳态、相邻区间、同组比率／差额／更快组数，均与summary一致。
12个独立显存窗口的执行账对应proof，释放后allocated回到基线。

### 11.4 四路径费用与长输出回本判断

**Verified（正式普通wall）：** 下表为含初始化、首步Graph及4096步的单层后端总时间中位数，单位ms。
共同离线加载／QKV准备单列于§11.6，不是完整程序或整模型时延。
证据：[benchmark原始样本及统计](../experiments/co_design_kvzap_registered_long_decode_node01_20261125_r1/received/4096/benchmark/summary.json)。

| 层 | 旧Full | 旧C Sparse | 新Full | 新C Sparse |
|---|---:|---:|---:|---:|
| 0 | 835.560 | 921.693 | 840.781 | 855.192 |
| 17 | 839.996 | 930.771 | 854.362 | 887.554 |
| 35 | 853.266 | 935.677 | 855.118 | 864.647 |

新Sparse／旧C的同组总时间比为0.9312／0.9536／0.9245，更快30/32、32/32、32/32组，
说明A相对旧C已有约4.6%—7.5%的完整费用改善。
新Full／旧Full为1.0053／1.0096／1.0062：其稳态改善尚未抵消新增来源登记等启动成本。
旧C／旧Full仍为1.1010／1.1099／1.1021。上述均为同组比率中位数，不用两个独立总时间中位数相除。

主比较——新Sparse／新Full累计总wall：每格为配对比率及更快组数。

| 输出前缀（统一B4096） | 层0 | 层17 | 层35 |
|---|---:|---:|---:|
| 257 | 1.0593；1/32 | 1.0548；0/32 | 1.0570；3/32 |
| 512 | 1.0565；1/32 | 1.0533；0/32 | 1.0539；3/32 |
| 1024 | 1.0510；2/32 | 1.0512；1/32 | 1.0478；4/32 |
| 2048 | 1.0406；4/32 | 1.0466；4/32 | 1.0365；5/32 |
| 4096 | 1.0205；6/32 | 1.0378；4/32 | 1.0142；6/32 |

4096步配对差额中位数仍为+17.102／+31.824／+12.084ms；1/4/128/130步也未满足收益条件。
**Verified（按事前判据）：** 未找到稳定回本选点，不能给出已验证的回本token阈值。
差额随输出增加在缩小，但不能据此线性外推超过4096步必然回本，也不自动启动更长轨迹。

### 11.5 每步收益存在，但额外启动费用尚未抵完

**Verified（U2—U4096）：** 先对每个样本用末点减U1，再除4095，平均每步wall中位数如下，单位µs。
包括当前输入供给、更新、Attention、必要Host调用、检查点及最终排空，不是单独kernel时间。

| 层 | 旧Full | 旧C Sparse | 新Full | 新C Sparse | 新Sparse／新Full配对比 | 更快组数 |
|---|---:|---:|---:|---:|---:|---:|
| 0 | 42.452 | 52.984 | 35.216 | 28.962 | 0.8227 | 31/32 |
| 17 | 42.692 | 53.308 | 35.208 | 33.651 | 0.9561 | 32/32 |
| 35 | 43.175 | 53.446 | 35.207 | 27.755 | 0.7885 | 32/32 |

新Sparse相对旧C稳态耗时降低45.2%／36.9%／48.1%，三层均32/32组更快；
相对新Full降低17.7%／4.4%／21.2%。这是区间平均费用的优势，不是逐个token或整模型生成时延保证。

相邻区间末段结果——新Full／新Sparse，单位µs/步：

| 层 | U1025—U2048 | U2049—U4096 | 末段Sparse／Full配对比；更快组数 |
|---|---:|---:|---:|
| 0 | 34.812／28.914 | 35.646／29.009 | 0.8141；31/32 |
| 17 | 34.797／33.616 | 35.655／33.643 | 0.9438；32/32 |
| 35 | 34.801／27.751 | 35.662／27.696 | 0.7773；32/32 |

长输出后半程仍有收益；Full在本轮已测范围内仅小幅变贵，没有出现随KV增长而大幅拉开差距的现象。
本轮没有Profiler，不能进一步将变化精确拆成Attention、更新或频率贡献。

**Verified（启动分解）：** 下表均为单层wall中位数，单位ms；首步Graph在U1中，仅计一次。

| 层 | 旧Full初始化 | 旧C初始化 | 新Full初始化 | 新C初始化 | 新Full构图 | 新C构图 |
|---|---:|---:|---:|---:|---:|---:|
| 0 | 1.279 | 44.790 | 36.907 | 78.683 | 658.112 | 658.078 |
| 17 | 1.256 | 44.983 | 38.365 | 80.549 | 665.856 | 666.896 |
| 35 | 1.203 | 45.086 | 38.469 | 81.366 | 669.956 | 671.248 |

四路径Graph范围约657—671ms，主要仍在capture范围（约655—669ms），双方全部保留计费。
源码已在§10核对到Torch2.7无条件GC；**Unknown：** 本轮没有GC独立计时或设备trace，不能把整个capture归给GC。
也不能因它数值很大，就认为它全是Sparse相对Full的额外负担：双方构图费用接近。

更直接的配对差额是：新Sparse首步之前比新Full多41.287／41.973／42.877ms；
完成首步时多43.513／44.054／42.669ms；后4095步累计节省25.565／6.338／30.515ms。
这些是各分量的配对中位数，不能逐列相加当作同一个样本；完整差额以§11.4为准。
新Sparse额外准备包括初始Packing、4096行KEEP提取／stack／上传及其他状态；
本轮没有重新计各子阶段，不能把41—43ms全部精确归为KEEP表或硬件可消除预算。

**Proposed（解释）：** 当前收益仍在逐步偿还启动差额，长输出并未使局部执行优势消失。
但登记12,288个未来Q/K/V视图、构造4096行决定表属于当前条件重放方案；
它们随B增长，不是未知输出长度的在线系统必须预先做完的算法义务。
本轮不能由负的总回本结论推导“稀疏Attention无收益”，也不能由正稳态推导“在线部署已经加速”。

### 11.6 显存、JIT、资源与公共准备

**Verified（私有allocated峰值增量，MiB）：**

| 层 | 旧Full | 旧C Sparse | 新Full | 新C Sparse |
|---|---:|---:|---:|---:|
| 0 | 64.376 | 36.466 | 64.533 | 36.622 |
| 17 | 64.376 | 52.700 | 64.533 | 52.856 |
| 35 | 64.376 | 35.149 | 64.533 | 35.305 |

新入口各增加0.15625MiB，对应163,840B地址表；Sparse另有32,768B KEEP表，仍由原保存策略支付。
新Full末态32.178MiB，新Sparse为18.247／26.372／17.612MiB。
reserved峰值Full70MiB，Sparse46／62／46MiB；各窗口释放后allocated均回到基线。
不含共同输入和模型，不是整模型VRAM结果。

新Sparse末次Attention有效KV保留率为6.78%／36.04%／2.65%；
KV池17.75／25.75／17.125MiB，槽利用率12.22%／44.79%／4.96%。
固定容量仍按最坏KEEP预留，因此容量利用问题没有被A解决；未实现动态Page管理。
逻辑写入账未出现历史tail搬移，不代表实测HBM流量或能耗。

**Verified（JIT）：** 独立首次context＋U1＋排空为旧Full1,756.8ms、旧C1,235.2ms、新Full879.6ms、新C886.8ms，
缓存依次0→2→4→5→6；这是含构图和初始化的首次费用，不是纯编译时间。
验证／预热后，各层正式bench缓存均9→9，未在计时中新增Triton特化。

**Verified（运行条件与长尾）：** 4,521条GPU状态，计时窗口内339条；进程采样最多一个compute PID，
四个顺序PID对应四个执行阶段。计时重叠样本显存623—671MiB、温度33—39℃，无显存容量压力。
SM频率765—1,410MHz，显存1,215MHz；稳态重叠采样72条中66条为1,410MHz，未锁频。
这与§10短实验的765MHz观察不同，不能把跨轮每步时间变化都归为输出长度或算法效果。
同轮仍保持同卡、同环境、平衡交替和完整计费；采样不能排除短时干扰或共享Host负载。

全部长尾保留：最大总wall约1,055.420ms；层35新Sparse第10组在2048点的wall/event差达13.799ms，
层0第4组在128点约2.142ms。累计和区间统计均未剔除这些点，event也不是纯GPU忙时。

**Verified（共同离线费用）：** bench读取原轨迹约29.993s；三层各自Adapter／QKV准备上传约24.651／20.697／21.923s，
每层共同QKV有效载荷64MiB，保存4096帧。这些在所有候选之间共享、单列，不能称为免费或在线producer成本。
若计算完整离线程序，应加入对应公共准备；它们不会改变同一层各路径的绝对时间差，但会稀释比率。

### 11.7 本轮验收结论与停止点

| 问题 | 结论 |
|---|---|
| 长输出功能、生效边界和身份是否保持？ | **Verified：真实4K/4096、三层、单Query范围通过，98,316次目标检查与95,208条成熟链** |
| 双方Graph和初始化是否完整计费？ | **Verified：均计入普通累计wall/event，没有扣除GC、来源登记或决定表准备** |
| 新Sparse是否有明确稳态收益？ | **Verified：相对新Full平均每步降低17.7%／4.4%／21.2%，后半程仍保持；不是整模型逐token结论** |
| 是否找到稳定回本长度？ | **Verified负结果：截至4096步未达到§11.1判据，终点仅6/32、4/32、6/32组更快** |
| A是否改善旧C完整费用？ | **Verified：同轮总费用降低约4.6%—7.5%；不能把它说成已经超过Full** |
| 是否已证明线上／硬件收益？ | **Unknown：未来输入预登记、在线生产依赖、启动费用必要性与专用硬件增量仍待研究** |

本轮止于完整复核与记录；不继续优化GPU，不自动延长输出、关闭GC、修改依赖或开发RTL。

## 12. 测量进程proof清理与Graph构建费用拆分（2026-11-25）

### 12.1 授权范围与实现

**Verified（代码）：** 按用户授权，仅调整测量进程持有的验证对象及诊断入口。
`tools/run_kvzap_streaming_comparison.py`新增两个独立开关：

- `--compact-proof`：先读取原完整proof，执行原PASS、输入身份、环境、路径、步数／容量和feeder合同检查；
  随后只保留合同元数据、所测层／路径的执行accounting和feeder账，释放逐步数值检查等完整对象树。
  默认不开启，保留完整proof的模式仍可同轮运行；磁盘上的原验证文件不删除、不覆盖。
- `--graph-setup-diagnostics`：独立诊断进程内临时包装PyTorch已有调用，退出时恢复；
  不编辑环境文件、不关闭GC、不跳过同步或allocator清理。普通性能样本不开启此开关。

**Verified（源码对照）：** 与§11冻结源码逐文件比较，`kvpress/`及`tools/`的Python执行源中，
只有本测量脚本变化。`run_sequence`、KEEP提取／上传、来源登记、Runtime、Page布局、更新kernel、
Consumer及验证器均未改变。Sparse额外41—43ms准备费用的KEEP交接问题不在本轮修改范围内。

**Verified（保留的检查）：** 每个计时样本继续比对完整执行账和feeder账；独立显存窗口继续核对执行账、
释放后allocated及JIT特化数。真实数值／位置／身份检查仍由完整验证器提供，不能用精简对象的存在替代数值验证。
新增测试覆盖原proof不匹配时拒绝、账目变化时拒绝、诊断函数参数／返回值／异常传递及包装恢复。

### 12.2 计费与拆分合同

**Verified（实现的Host分项）：**

| 分项 | 计时范围与解释 |
|---|---|
| 显式GC | `torch.cuda.graph.__enter__`内部实际调用的`gc.collect()`；不把整个capture范围称为GC |
| 框架清理 | 入口已有的全设备同步、`empty_cache()`；分别记录调用次数和Host耗时 |
| Graph捕获API与记录 | `capture_begin`、Graph body记录、`capture_end`分别计时；这是Host调用区间，不是GPU纯忙时 |
| Context其他费用 | enter/exit内部未归入上述调用的残余，包括stream context操作及诊断包装开销 |
| capture外层残余 | Runtime原capture跨度减去完整context跨度，包括Graph对象构造、最终stream同步等；不直接归因设备执行 |
| 构图其他步骤 | 原有snapshot、warmup、restore、Graph总费用继续保留 |

上述context分项互斥，合计应对应context总Host跨度；嵌套总量和分项不能重复相加。
普通配对累计wall/event仍完整包含实际发生的GC、框架清理、构图、初始化、feeder和终态排空。
诊断样本单列，不代替未插桩的性能结论；event仍可能包含Host空隙，不能称为纯kernel时间。
测量前的公共event预热／显存清理沿用旧测量边界，不将其冒充请求工作。

**Verified（公共离线计费）：** 新增`shared_proof_preparation`，分别记录原文件读取／解析、合同检查、
投影／对象释放、释放后的GC以及合计wall。它与原轨迹读取、公共Adapter／QKV准备一起单列；
如评价完整离线重放，应计入一次，不能因移到正式样本之前就称为消失，也不能给每个重复样本重复计费。
这是验证工具准备费用，不是在线KVzap必须保存完整数值proof的义务。

**Unknown：** 精简后仍保留实际输入轨迹、当前层数据及必要执行对象；剩余GC不会自动变成零。
清理能解释此前约660ms中的多少、是否改善单请求总费用，必须等待同轮结果，不预先保证。

### 12.3 同轮对照方案与验收

**Proposed（已写入独立启动脚本，尚未GPU执行）：**

1. 复用§11原4K／4096步输入，B=N=4096、层0/17/35、P256/W128不变。
   保留四路径：旧Full、旧C Sparse、登记输入版Full、登记输入版C Sparse；主比较为后两条。
2. 使用原node01环境和独立输出／Triton缓存。先单列首次JIT，再以真实输入做4步实际FA及诊断包装正确性检查。
   4096步数值证据复用§11原完整proof：执行／验证源码不变、输入不变，运行时仍严格检查原环境和全部合同。
   不把本次复用宣称为重新执行了98,316次检查。
3. 四个独立普通测量进程按完整proof→精简proof→精简proof→完整proof运行，各16组；
   每种模式每层共32组，每个进程内四路径均衡正反交替。进程隔离防止完整proof继续污染精简模式。
   比较Full与Sparse时使用同进程同组配对；跨模式按进程块报告，不能强行伪造一一配对。
4. 另运行完整／精简proof各8组构图诊断；独立显存窗口、配对event/wall、所有长尾、GPU状态和进程采样均保留。
   诊断块与普通块的扰动及共享Host负载仍需注明。
5. 取回后确认全部账目、JIT和释放检查通过，再比较GC／框架清理／Graph记录各自变化。
   回本判据延续§11：双方完整启动费用计入，前缀与终点均报告，不能只用稳态外推必然回本。

### 12.4 验证与资源状态

**Verified（本地）：** `test_kvzap_streaming_timing.py`、`test_kvzap_graph_timing.py`和
`test_sparse_kv_registered.py`合计32项通过。包括真实CUDA Graph／Triton配合reader替身的Full／Sparse检查：
有／无构图诊断时输出精确一致，执行账／feeder账一致，终态排空；不将reader替身称为实际FA验证。
启动脚本通过`bash -n`；冻结执行源对照通过。

**Verified（远程CPU原证据检查）：** 使用node01既有解释器，禁用GPU可见性后读取§11原445,204,931B的
完整proof，核对精简前后三层×四路径共12份执行／feeder账精确一致，并确认故意改变feeder账会被拒绝。
精简合同与账本序列化为30,129B JSON；这是保留内容的序列化大小，不是Python实际RSS测量。
旧文件保留，实际执行／验证源与旧快照一致；检查日志为本轮`run/proof_projection_check.log`。
此项只证明原证据精简的等价性，不是新的GPU数值或性能实验。

**Verified（资源检查）：** 本轮同时检查algorithm与algorithm_new。node01八卡均有其他compute进程，
原GPU7亦在运行其他任务；algorithm的GPU0/1空闲，但其Torch2.10的GC入口与原node01 Torch2.7不同。
本轮要解释原660ms构图范围，因此保留node01环境，未换环境混算，也未在占用GPU上开始性能计时。

本地材料：`analysis/experiments/co_design_kvzap_proof_cleanup_node01_20261125_r1/`。
远程已同步的独立根：
`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261125_proof_cleanup_node01_r1/`。
其中`code/`为本轮源码快照，`run_remote.sh`为启动脚本；原输入和原proof直接只读引用§11目录。
脚本每阶段先检查固定GPU无其他进程且显存充足，不满足即停止。
**Unknown（待运行）：** 远程真实FA小验证和4096步普通／诊断同轮测量尚未启动；尚无本轮性能改善结论。
获空闲资源后使用现有`tmux kvzap`的独立窗口，不恢复或覆盖旧实验窗口；本轮不调整KEEP或进入其他优化。

### 12.5 algorithm独立复验启动（2026-11-26）

**Verified（新增授权与资源）：** 用户因algorithm_new持续占用，授权改用algorithm执行本轮测试。
本次重新检查双机：node01八卡均有其他compute进程；algorithm的GPU4/5空闲、约14MiB占用且0%利用率，
GPU0—3虽有0%利用率采样但仍各占约47GiB并持有compute进程，GPU6/7也在运行任务。
选择GPU4（A100-SXM4-40GB），不把其他卡的64GB容量或0%利用率误当作本卡配置／空闲依据。
原node01启动材料及冻结结果保留，未运行或覆盖。

| 项目 | 本轮固定值与处理 |
|---|---|
| 服务器／GPU | `algorithm`，hostname `guest-AS-4124GS-TNR`，物理GPU4，UUID `GPU-607c36f4-adec-9aa7-4d7e-76350597f445` |
| 现有环境 | 项目`.venv/bin/python`；Python3.12.12、Torch2.10.0+cu128、Triton3.6.0、FA2.8.3.post1；实际导入及SM80能力查询通过 |
| GC行为 | 实际`graph.__enter__`源码仅在`torch.compiler.config.force_cudagraph_gc=True`时调用GC，现场值为False；不改配置或依赖来模拟node01 |
| 原输入 | `analysis/experiments/phase2/20261124_graph_long_decode_r1/4096/capture/attention_inputs.pt`，23,938,973,369B；复用原文件，不重新采集或复制大输入 |
| 轨迹与执行 | B=N=4096，层0/17/35；保持四路径、选择、生效边界、KEEP供给、Page、kernel和Consumer；源码直接复用§12已通过本地32项检查的209文件快照 |
| 正确性关口 | 独立空缓存首次JIT→4步实际FA／诊断包装验证→4096步完整验证；本机生成新proof，不沿用或改写node01 proof的environment |
| 普通／诊断测量 | 完整→精简→精简→完整proof四进程，各16组；每种模式每层32组；另各8组构图诊断。每组四路径平衡交替，显存、event/wall、JIT、公共准备和资源记录保持§12.3口径 |
| 会话与窗口 | `kvzap:proof-cleanup-1126-gpu4`，window ID `@169`，保留退出窗口；北京时间2026-11-26 10:52:11启动流水线 |

**Verified（启动材料）：** 本轮仅新增独立运行脚本／快照及文档记录，未修改测量或执行源码；脚本`bash -n`通过。
现有输入、环境和资源预检已完成；脚本在每阶段前仍检查固定GPU无其他compute进程，任一关口失败即停止。
启动后的一次确认显示北京时间10:52:16已进入`FIRST_JIT_BEGIN`，窗口存活、尚无退出记录，
GPU4仅有本任务解释器PID2002957（约460MiB）且环境记录确认`force_cudagraph_gc=False`。
这是流水线启动确认，不是首次JIT完成或正确性通过结论。
本地材料位于`analysis/experiments/co_design_kvzap_proof_cleanup_algorithm_20261126_r1/`。
远端独立根为
`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261126_proof_cleanup_algorithm_r1/`：
`code/`为执行快照，`run/`保存阶段／环境／GPU／日志，`4/validation/`和`4096/validation/`保存新证明，
`4096/full_1`、`compact_1`、`compact_2`、`full_2`、`diagnostic_full`、`diagnostic_compact`保存各独立进程结果。

**Proposed（本轮能回答）：** 在algorithm现有默认环境中，精简proof是否改变完整后端费用，
Graph实际捕获／框架清理各占多少，以及同一轮Full／Sparse在完整计费下的差距和回本情况。
若Graph入口未调用GC，诊断中的该项应如实为零，不能强制增加GC后混作默认环境结果。

**Unknown（启动时）：** 本机完整正确性、计时和显存结果尚未验收；不能由启动宣布收益。
该机SXM／Torch2.10结果独立记录，不能把它与node01 PCIe／Torch2.7的差额归为proof清理效果，
也不能用它直接定量解释原约660ms中的GC份额。node01原环境下的归因仍未完成。
启动后仅确认任务正常进入流水线，不反复轮询，不扩展KEEP交接、在线模型或其他优化。

### 12.6 algorithm完整结果取回与功能验收（2026-11-26）

**Verified：** 流水线于北京时间2026-11-26 12:16:42退出0，首次JIT、小／完整验证、四个普通块和两个诊断块均结束。
完整JSON、运行日志、GPU／环境记录、执行源码和脚本已取回
[本地received目录](../experiments/co_design_kvzap_proof_cleanup_algorithm_20261126_r1/received/)。
执行快照内所有Python文件及启动脚本与本地本轮版本一致；原24GB输入继续保留远端，没有重新采集。
本次只取回、解析已有结果并更新记录，没有运行新GPU实验、修改执行代码或依赖。

**Verified（实际检查）：**

- 4步为96次plain/hook逐步检查＋12次无observer终态，共108次；含60次实际Graph setup诊断包装，入口GC调用均为0。
- 4096步为98,304次plain/hook逐步检查＋12次无observer终态，共98,316次目标FA检查；
  K/V精确、输出finite、原数值门槛及新／旧同布局输出统计一致。新Sparse的最大误差／允许误差为0.9412／1.0／1.0，未放宽门槛。
- 三层各31,736条、合计95,208条Decode-born成熟→后继消费链闭合；逐条检查出生、成熟及下一次消费关系，末post为8193，无虚构U4097。
  层0 head2/4/7、层35 head0/1/3仍缺目标新生KEEP分支，层17各head覆盖双分支；不扩大覆盖范围。
- 普通块共768个样本，独立诊断块192个样本。全部执行账与feeder账对应本机新proof，
  各块顺序均衡；从原样本重新计算phase、区间、配对比率，与保存统计一致。
- 72个独立显存窗口（普通48＋诊断24）执行账一致，释放后allocated均回到共同基线。
  各正式／诊断块均保持9→9项Triton缓存，没有计时中新增特化。

**Verified（本轮含义）：** 这是“跨机重新验证执行路径＋第一步proof清理的受控对照”。
两种proof模式使用同一份本机完整数值证据、同一执行代码与相同输入：
完整模式保留验证对象树，精简模式先完成相同合同检查再释放无关对象，只持有必要账本。
它没有修改KEEP交接、局部更新或Attention，不是新一轮KV执行算法优化；也不是只把旧版重复跑一次。

### 12.7 同轮费用：proof清理未带来一致的后端提速

**Verified（普通样本，单层完整后端wall，ms）：** 完整／精简模式各合并两个16组块，各32组；
下表包含初始Packing／来源登记／KEEP表、首步Graph、4096次执行与末排空。
共同离线准备另列于§12.10，不是整模型或整个测量程序耗时。

| proof模式 | 层 | 旧Full | 旧C Sparse | 登记Full | 登记C Sparse | 登记Sparse／Full配对比 | 更快组数 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 完整 | 0 | 183.598 | 263.087 | 181.082 | 192.757 | 1.0567 | 7/32 |
| 完整 | 17 | 184.628 | 265.932 | 181.341 | 212.382 | 1.1680 | 4/32 |
| 完整 | 35 | 184.618 | 265.123 | 180.956 | 189.217 | 1.0288 | 4/32 |
| 精简 | 0 | 184.122 | 264.203 | 181.360 | 192.068 | 1.0593 | 2/32 |
| 精简 | 17 | 185.488 | 266.901 | 182.175 | 211.555 | 1.1593 | 4/32 |
| 精简 | 35 | 186.644 | 268.034 | 183.317 | 190.909 | 1.0387 | 7/32 |

路径时间是各自样本中位数；右侧比率及组数来自同组Full／Sparse配对，不能用两个独立中位数代替。
完整／精简之间是分进程ABBA块比较，没有强行配对不同时段的trial编号。
相对完整proof，精简模式登记Full的独立中位数变化约+0.15%／+0.46%／+1.30%，
登记Sparse约−0.36%／−0.39%／+0.89%；变化方向不一致，不能宣布清理使后端稳定加速。
登记路径的稳态跨模式变化均不足0.04%，没有清理后每步明显变快的证据。

**Verified（已有A机制在本轮的效果）：** 精简模式中，登记Sparse相对同轮旧C的完整wall减少
27.3%／20.5%／28.9%，三层均32/32组更快；这来自此前已实现的A路径对照，不能归功于本次proof清理。
完整proof控制也保留该执行机制，原基线没有被删除。

### 12.8 Graph分项：当前环境两种模式均未执行入口GC

**Verified：** 普通样本四路径的Graph构建中位数均约2.30—2.90ms。
登记Full三层完整proof为2.878／2.880／2.861ms，精简proof为2.862／2.859／2.877ms；
登记Sparse为2.707／2.889／2.677ms与2.705／2.901／2.662ms。
保留完整proof时已经没有约660ms的大额构图范围，因此不能说“清理把660ms降到了约3ms”。

独立诊断192个样本均实际记录：同步1次、allocator清理1次、capture begin/end各1次、入口GC 0次。
相应Host分项与context／外层capture跨度逐样本自洽。以层17各8组诊断中位数为例，单位µs：

| Host分项 | 完整proof Full | 完整proof Sparse | 精简proof Full | 精简proof Sparse |
|---|---:|---:|---:|---:|
| Graph入口显式GC | 0 | 0 | 0 | 0 |
| 同步＋allocator清理＋context其他费用 | 315.870 | 325.565 | 315.925 | 314.920 |
| capture begin＋操作记录＋capture end | 682.826 | 673.485 | 676.430 | 674.591 |
| 外层capture剩余范围 | 48.089 | 47.876 | 47.625 | 47.324 |

这些是Host调用跨度，不能称纯GPU忙时；表内为分别取中位数，不能相加还原某一个样本。
快照、预热／复位等仍在Graph总费用内；诊断不替换普通性能样本。

**Verified（边界）：** 当前Torch2.10保持原默认`force_cudagraph_gc=False`，本轮没有关闭GC或修改配置。
“入口GC为0”不等于整个程序没有GC：proof释放后的GC有独立费用，每个正式样本计时前的公共清理也仍调用GC。
**Unknown：** node01 Torch2.7中的无条件GC占原660ms多少仍未直接测得。
本机SXM／Torch2.10与node01 PCIe／Torch2.7之间的绝对时间差不能当作proof精简效果或算法收益。

### 12.9 稳态收益与累计回本

**Verified（精简模式，U2—U4096）：**

| 层 | 登记Full平均µs/步 | 登记Sparse平均µs/步 | Sparse配对耗时减少 | 更快组数 |
|---|---:|---:|---:|---:|
| 0 | 34.767 | 28.711 | 17.4% | 32/32 |
| 17 | 34.757 | 33.324 | 4.1% | 32/32 |
| 35 | 34.768 | 27.731 | 20.2% | 32/32 |

完整proof下分别为34.763／34.761／34.770µs和28.703／33.322／27.732µs，也均32/32组更快。
这是单层、保存输入已就绪的区间平均后端费用，包含交接、执行、检查点和排空，不是整模型逐token时延。

**Verified（仍未回本）：** 精简模式登记Full首步前初始化为35.908／36.773／37.269ms，
登记Sparse为71.401／71.683／73.553ms；配对额外准备约35.504／34.623／36.141ms。
后4095步配对累计节省约24.771／5.875／28.812ms；完整4096步差额仍为+10.718／+28.925／+7.085ms。
各项均为独立配对统计，不能相加构造同一请求。准备范围未做新的逐子阶段profile，不能全部归给KEEP表。

| 输出前缀（仍使用B4096） | 精简Sparse／Full：层0 | 层17 | 层35 |
|---|---:|---:|---:|
| 257 | 1.7151；0/32 | 1.7188；1/32 | 1.6916；0/32 |
| 1024 | 1.4050；1/32 | 1.4550；2/32 | 1.3837；2/32 |
| 2048 | 1.2206；1/32 | 1.2986；3/32 | 1.2040；5/32 |
| 4096 | 1.0593；2/32 | 1.1593；4/32 | 1.0387；7/32 |

全部9个选点、两种proof模式均未达到§11事前稳定回本判据；event交叉检查也未改变结论。
较小的公共Graph开销让相同量级的Sparse额外准备更明显地反映在百分比中，
不能直接把本机+5.9%／15.9%／3.9%与node01+2.1%／3.8%／1.4%相比后断言执行机制退化。

### 12.10 显存、公共费用、长尾及验收结论

**Verified（私有allocated峰值增量，MiB）：** 两种proof模式、全部普通／诊断块的同路径显存值一致。

| 层 | 旧Full | 旧C Sparse | 登记Full | 登记C Sparse |
|---|---:|---:|---:|---:|
| 0 | 64.376 | 36.466 | 64.533 | 36.622 |
| 17 | 64.376 | 52.700 | 64.533 | 52.856 |
| 35 | 64.376 | 35.149 | 64.533 | 35.305 |

登记Full末态32.178MiB，登记Sparse18.247／26.372／17.612MiB；不含共同输入和模型。
本次proof清理针对Host验证对象，不改变GPU页池，也没有测量Python RSS，不能用JSON大小推导实际Host峰值节省。
完整proof为445,205,554B，精简账本序列化为30,131B，所有必要账目仍与原proof一致。

**Verified（JIT）：** 独立首次context＋U1＋排空为旧Full1,417.754ms、旧C671.577ms、
登记Full409.813ms、登记Sparse417.280ms，缓存0→2→4→5→6；包含构图／初始化，不是纯编译时间。
验证／预热后18个层级普通／诊断测量结果均9→9，无计时中新增特化。

**Verified（公共离线费用）：** 四个普通进程读取原轨迹约30.654—31.294s；各层共同Adapter／QKV准备约18.896—24.272s，
每层共同QKV payload64MiB。完整proof读取／检查约3.556—3.560s；精简模式合计约4.096—4.132s，
其中对象投影／释放约269—270ms、随后GC约286—302ms；这项一次性准备费用没有被隐藏或扣除。
完整离线重放应加入一次对应公共准备，不将它们称免费，也不按每个试次重复归入单请求费用。

普通测量进程整体历时：完整两个块299.266／311.043s，精简两个块232.704／242.597s。
**Proposed（源码解释）：** 测量工具每次样本开始前仍在计时外主动GC；减少存活proof树可降低这类重复扫描负担，
与“测量程序完成更快、候选后端未一致提速”相符。但这段测量外GC未单独计时，不能将全部进程差额归给它。
程序历时还包含加载、预热、重复试次及显存检查，不能把约一分钟的工具级缩短称为请求执行加速。

**Verified（资源／长尾）：** 5,054条GPU状态记录，进程采样最多一个compute PID，九个顺序PID对应九阶段。
与普通计时重叠的158条GPU采样中157条SM为1,410MHz、1条1,095MHz，显存601—671MiB、温度41—48℃；
两诊断块42条重叠采样均1,410MHz。未锁频，未观察到同卡竞争，但不能排除共享Host、驱动或采样间隙干扰。
全部长尾保留：普通样本最大总wall358.455ms；`compact_1`层35登记Full在128点的wall/event差最大9.400ms。
不据异常点删样本或强行宣称清理收益。

**Verified（本轮有界验收）：** 正确性、同轮对照合同、proof精简等价性、计费和显存释放通过；
该环境中清理未产生一致的后端加速，Sparse保持稳态优势而完整4096步尚未回本。
**Unknown：** node01原GC归因、在线KEEP生产／交接、未知输出长度的必要初始化成本以及专用硬件增量收益仍未闭合。
本轮停于结果复核，不继续优化、改变GC配置或自动启动其他实验。

## 13. Sparse额外初始化的分项诊断（2026-11-26）

### 13.1 本轮问题与保留范围

**Verified（授权与已有证据）：** 用户要求复用原4K/4096步输入，测清§12.9登记Sparse相对登记Full
额外约35—36ms的初始化。A的GPU供给／共同Graph提交及C的DROP槽复用已实现，不重新设计KEEP接口或槽复用。
C主要减少GPU更新费用、FA活动基本不变；A已在条件重放下取得稳态收益。当前要解释的是启动费用，
不是重新登记旧40-kernel、128行搬移或逐步CPU KEEP上传为待优化问题。

**Verified（代码）：** 仅加入初始化观测。比较入口新增`--initialization-diagnostics`，限定为
`--registered-input`的validate/profile；普通bench不开启。`DenseSource`和`SlotReusePagedKV.create`
增加可选测量回调，后者复用`PagedKV.create`已有诊断点。原分配、索引、Gather、重复位置上传、旧cold/tail临时状态
及其次序均保留；没有实施上一轮提出的初始化清理。KEEP完整表的提取规则、上传、来源登记、A/C kernel、
post生效边界、Consumer、Page预留和依赖环境保持不变。与§12冻结快照相比，仅三个执行源有观测相关变化，
另更新已有计时测试；旧源码快照和结果保留。

### 13.2 分项定义、证据性质与计费

| 分项 | 本轮观测范围 | 在线对应关系（源码分析，不是在线实测） |
|---|---|---|
| KEEP表CPU准备 | `cpu_feeder_tape_prepare`下单列4096行`cpu_keep_extract_rows`及`cpu_keep_stack` | **Verified：** 当前从未来完整CPU集合重建决定表属于重放；**Unknown：** 在线GPU前端产生并发布当前最终KEEP的费用 |
| KEEP上传 | `feeder_tape_h2d`，H8/B4096为32,768B | **Verified：** 是当前重放费用，不是在线GPU predictor必然需要的CPU往返；不免费删除或移出账本 |
| 初始KV整理 | Sparse八head的`init_gather`；Full对应`init_source_copy` | **Verified：** 当前布局转换／私有Backing初始化的实际工作；**Proposed：** 在线采用当前布局仍须提供相同有效数据，不据此认定所有实现必须同样复制 |
| 初始选择／索引 | `cpu_init_plan`与`init_index_upload` | **Verified：** 包含初始选集、长度、预留规划和索引上传；这些功能有在线对应，但CPU快照及逐head上传是当前实现选择 |
| 分配及页／槽状态 | `init_allocate`、页表／长度上传、slot bases、position pool、recent map、KEEP槽等 | **Verified：** 保留当前所需状态和旧初始化临时状态；不会将所有测得成本直接标成算法必要下界 |
| 未来来源登记 | `cpu_source_registration`，含B帧QKV检查、地址／stride表构造、record_stream及引用持有；另列`source_table_h2d` | **Verified：** Full/Sparse共同承担的条件重放准备；在线需要生命周期和就绪保障，但不需要预先登记未知的全部未来Tensor |
| 其余构造及等待 | state/context未覆盖部分、外层零散工作、初始化检查点同步等待 | **Unknown：** 未归因部分显式保留，不强行全部归给KEEP或Packing |

**Verified（测量实现）：** 记录嵌套Host调用范围，同时计算排除子范围的`host_self_us`。
所有独占Host分项＋检查点等待＋未覆盖Host余量，与同一样本完整初始化wall对账。
`context_create`包含来源登记，`state_create`包含初始Gather和元数据，父项不得和子项重复相加。
KEEP行提取／stack仍只有原来一份表，未另外执行一遍被计时的重建。

CUDA event只放在Gather／复制、索引／表上传和GPU槽状态的叶子范围，不逐项同步。
events在样本开始前预热，沿用原初始化检查点和结束排空；event区间含Host提交空隙，不能当作纯kernel或HBM时间，
也不能与Host时长相加。诊断回调在初始化检查点之后移除，U1构图和全部Decode不增加诊断事件或逐步回调。
普通性能和分项profile分别运行；profile内普通／插桩成对轮换，量化观测扰动，不拿插桩总时延替代正式结果。

### 13.3 验证与运行计划

**Verified（本地）：** 首组相关测试90项通过，包括真实Triton／Graph配合reader替身的初始化插桩前后
输出、存活K/V、执行账／feeder账精确一致，以及嵌套去重和异常传递；这不是实际FlashAttention验收。
启动脚本`bash -n`通过。冻结源码逐文件对照确认，A供给kernel、C两个更新kernel、Consumer和KEEP规则未修改。

**Verified（资源／环境预检）：** 本次检查algorithm和algorithm_new：algorithm GPU4/5/7无compute进程、
约14MiB占用／0%利用率；node01八卡均有进程。计划使用与§12相同的algorithm物理GPU4
（A100-SXM4-40GB，UUID `GPU-607c36f4-adec-9aa7-4d7e-76350597f445`）。现有Python3.12.12、
Torch2.10.0+cu128、Triton3.6.0和FA2.8.3.post1导入通过；`force_cudagraph_gc=False`保留不变。
原23,938,973,369B输入仍在原路径，不重新采集或复制大轨迹；启动时再次检查空闲状态。

**Proposed（待运行）：** 独立首次JIT→4步实际FA及初始化观测正确性→4096步普通／观测完整正确性→
32组未插桩四路径bench→32组普通／初始化插桩的平衡profile。四路径保持旧Full、旧C Sparse、
A Full、A+C Sparse，主比较为后两条。同层同组同GPU对比；保留event/wall、显存窗口、GPU状态、
公共轨迹／Adapter／proof准备和长尾。完整4096步验证生成本轮proof，不将旧证据冒充新运行结果。

本地材料：`analysis/experiments/co_design_kvzap_initialization_breakdown_algorithm_20261126_r1/`。
远程独立根计划为algorithm项目下`analysis/experiments/phase2/20261126_initialization_breakdown_algorithm_r1/`，
源码在`code/`，日志在`run/`，计时输出在`4096/benchmark/`与`4096/initialization_profile/`。
**Unknown：** 各分项实际毫秒数、35—36ms在本轮能否复现、插桩扰动及在线对应成本尚待取回后复核。
本轮不清理旧状态、不改变KEEP生产／交接方式、不优化更新／Consumer，也不启动在线模型或RTL。

### 13.4 远程启动登记

**Verified（启动）：** 北京时间2026-11-26 13:16:34在algorithm固定GPU4启动，
`tmux kvzap:init-breakdown-1126-gpu4`，window `@170`、pane `%173`，设置保留退出窗口。
实际运行根为`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261126_initialization_breakdown_algorithm_r1/`。
启动前再次核对GPU4无其他compute进程；脚本各阶段继续检查同一GPU，任一验证／资源关口失败即停止。
现有环境、原输入和冻结基线不变；不与node01计时混算。

本地另组34项计时／槽复用／Graph相关检查通过（与上述90项部分重叠，不相加为独立测试数）。
流水线将输出`run/stages.tsv`、`run/exit_code`、GPU状态／进程及Host load采样，
以及短／长验证、普通bench与初始化profile的独立summary。
**启动时Unknown：** 当时尚未取得完整远程验收或性能结果；后续完整复核见§13.5—§13.9。

### 13.5 完整取回与正确性、测量合同复核

**Verified：** 流水线于北京时间2026-11-26 14:30:07退出0，窗口`@170`保留，首次JIT、4步验证、
4096步完整验证、32组普通bench及32组普通／插桩profile均结束。已取回源码、原始summary、日志和资源记录至
`analysis/experiments/co_design_kvzap_initialization_breakdown_algorithm_20261126_r1/received/`；不复制原23.94GB输入。
本次依据原始样本及源码复核，不只依据PASS或退出码：

- 短验证108次、长验证98,316次目标FA检查通过；K/V精确、finite、原数值门槛、普通／初始化插桩输出一致。
  每路径4096次调用、最后post版本8193，没有虚构U4097。原Full控制的hook账是基础账，普通记录另追加Graph字段；
  共同字段和逐步数值检查一致，不因字段层次不同将其误判为执行差异。
- 95,208条指定新生记录链逐项核对出生、128步后成熟及再下一步首次消费；层0的head2/4/7及层35的head0/1/3
  在该目标集中仍缺KEEP分支，层17各head双分支覆盖。保持原覆盖边界。
- 普通3层×32组×4路径＝384个样本；profile为3层×32组×8普通／插桩变体＝768个样本。
  位置轮换均衡。所有样本的执行账和feeder账与本轮完整proof一致；普通四种配对、九个前缀的wall/event
  差额、比率和中位数从原始同组数据重算一致。所有384个插桩样本只含初始化事件，逐步诊断记录为空。
- 384份初始化分项均满足嵌套父子去重和完整wall对账，保留未覆盖范围及检查点等待；未把Host和CUDA相加。
  12个独立显存窗口释放后allocated回到共同输入基线；全部6份层级bench/profile记录JIT特化数保持9→9。
- 取回源码与本地运行快照一致；相对§12冻结快照只有三个执行源的初始化观测及已有测试变化，
  A供给kernel、C更新kernel、Consumer、KEEP选择和交接规则未变化。原输入身份及同机环境合同一致。

原始依据：[普通计时](../experiments/co_design_kvzap_initialization_breakdown_algorithm_20261126_r1/received/4096/benchmark/summary.json)、
[初始化诊断](../experiments/co_design_kvzap_initialization_breakdown_algorithm_20261126_r1/received/4096/initialization_profile/summary.json)、
[完整验证](../experiments/co_design_kvzap_initialization_breakdown_algorithm_20261126_r1/received/4096/validation/summary.json)。
本轮复核仅在CPU解析已有文件，未重新运行模型、GPU实验或改执行代码。

### 13.6 普通计时：额外初始化复现，仍未完整回本

**Verified（未插桩，单位ms）：** 四条路径包含初始化、首步构图、4096步执行与结束排空。

| 层 | 旧Full总wall | 旧C Sparse总wall | A Full总wall | A+C Sparse总wall | A+C／A Full配对比率 |
|---|---:|---:|---:|---:|---:|
| 0 | 180.556 | 260.397 | 180.675 | 191.755 | 1.0595 |
| 17 | 180.795 | 260.841 | 181.101 | 210.005 | 1.1609 |
| 35 | 183.046 | 264.236 | 182.893 | 189.466 | 1.0347 |

| 层 | A Full初始化 | A+C初始化 | 配对额外初始化 | 后4095步配对节省 | 完整配对差额 |
|---|---:|---:|---:|---:|---:|
| 0 | 35.240 | 71.258 | +35.562 | 24.907 | +10.744 |
| 17 | 36.030 | 70.326 | +34.541 | 5.818 | +29.082 |
| 35 | 37.459 | 73.075 | +35.439 | 28.658 | +6.467 |

各列分别统计中位数，不能直接相加构造同一个请求。首步前初始化不含随后U1中的Graph构建：
A Full构图约2.839／2.805／2.820ms，A+C约2.670／2.850／2.644ms，均已计入总wall，不再另加。
本轮复现的是约35ms启动差额，并未通过本次观测降低它。

稳态每步Full为34.766／34.698／34.723µs，Sparse为28.702／33.295／27.725µs；
配对减少17.5%／4.1%／20.2%，更快组数32/32、31/32、32/32。
全部九个累计前缀的Sparse／Full配对中位数仍大于1，每个选点的更快组数均0/32，尚未回本。
这是单层条件重放后端费用，不是整模型token生成时间。

### 13.7 分项结果：主要额外费用是CPU未来KEEP表准备

**Verified（独立诊断，单位ms）：** 下表使用排除嵌套子项后的Host范围，包含观测event提交和回调开销；
每项先按样本合计、再取32组中位数。各行中位数之和不要求等于完整wall中位数。

| 初始化组成 | Full层0 | Sparse层0 | Full层17 | Sparse层17 | Full层35 | Sparse层35 |
|---|---:|---:|---:|---:|---:|---:|
| KEEP CPU提取／stack及临时处理 | 0 | 30.089 | 0 | 29.824 | 0 | 29.694 |
| KEEP表上传范围 | 0 | 0.113 | 0 | 0.122 | 0 | 0.120 |
| 初始KV复制／Gather | 0.150 | 0.585 | 0.151 | 0.584 | 0.151 | 0.572 |
| 初始选集／预留规划及索引上传 | 0 | 1.142 | 0 | 1.369 | 0 | 1.083 |
| 其余状态创建（含分配／元数据） | 1.038 | 3.494 | 1.132 | 3.923 | 1.071 | 3.585 |
| 未来QKV来源登记 | 32.471 | 32.898 | 32.869 | 33.414 | 32.948 | 33.502 |
| 来源地址表上传范围 | 0.178 | 0.188 | 0.181 | 0.199 | 0.184 | 0.194 |
| 其余context创建 | 1.508 | 1.761 | 1.790 | 1.954 | 2.007 | 1.993 |
| 外层余量＋检查点等待 | 0.055 | 0.068 | 0.053 | 0.066 | 0.054 | 0.067 |

包含Gather和选集等子项的Sparse `state_create`总范围为5.269／5.897／5.252ms，Full为1.200／1.280／1.225ms；
这两个父范围不能再加到上表。未来来源登记确实约33ms，但Full和Sparse都支付，不是Sparse独有的35ms差额。
按每个诊断组先算KEEP准备＋上传占Sparse−Full初始化差额的比例，再取中位数，为86.9%／85.1%／86.2%。

**Verified（KEEP细分）：** CPU抽取4096行约28.240／27.874／27.783ms，stack约1.035／1.032／1.032ms；
CPU表准备其余约0.8—0.9ms含临时容器处理等未再细分的Host工作。
依据[实际提取函数](../../kvpress/research/sparse_kv_resident.py#L65)及
[重放准备](../../tools/run_kvzap_streaming_comparison.py#L294)，这里是在真实CPU Snapshot上做
逐行定位、device/dtype/shape检查、小Bool Tensor的contiguous及stack，没有运行predictor或重新评分。
不是GPU在花30ms搬运32KiB决定表。

**Verified（Host调用与event需分开）：** 上表上传／Gather独占范围含计时event开销。
不含外层event提交的原操作Host调用及叶子event区间如下，单位ms；event仍含Host提交间隙，不是纯设备忙时。

| 操作 | Host调用：层0／17／35 | CUDA区间：层0／17／35 |
|---|---|---|
| Sparse初始Gather（8个head合计） | 0.361／0.363／0.355 | 0.474／0.474／0.466 |
| Sparse KEEP表上传 | 0.047／0.052／0.051 | 0.063／0.068／0.067 |
| Full初始KV复制 | 0.111／0.113／0.112 | 0.138／0.138／0.139 |

旧初始化的`cpu_init_head`约0.280—0.325ms、重新拼接位置约0.055—0.071ms；前者也含必要页表工作，
不能全算可删冗余。这些观测不支持把清理旧cold/tail构造作为解决30ms主差额的主要手段。

### 13.8 插桩扰动、资源与计费限制

**Verified（普通／插桩同组对照）：** 初始化诊断不是零扰动。

| 层 | Full插桩额外初始化ms | Sparse插桩额外初始化ms | 诊断进程普通Sparse−Full ms | 插桩Sparse−Full ms |
|---|---:|---:|---:|---:|
| 0 | +0.154 | +1.333 | 33.815 | 34.695 |
| 17 | +0.272 | +1.482 | 34.195 | 35.266 |
| 35 | +0.310 | +1.628 | 33.319 | 34.499 |

Sparse插桩初始化相对普通增加约1.9%—2.4%，Full增加约0.4%—0.9%；
两路径插桩／普通稳态比率中位数都约0.9998—1.0008，与诊断未进入Decode一致。
profile普通启动差额比独立bench稍低，不能将不同进程的分项机械拼成§12或本轮bench的精确35ms。
约30ms CPU提取主因在三层均成立，但亚毫秒分项不是无扰动在线下界。

**Verified（显存）：** 12个窗口与§12同路径数值一致。A Full私有allocated峰值64.533MiB，
A+C为36.622／52.856／35.305MiB；末态为32.178MiB和18.247／26.372／17.612MiB。
不含共同输入和模型；诊断event没有混入普通显存窗口。

**Verified（JIT及公共离线费用）：** 独立首次context＋U1＋排空为旧Full1,409.240ms、旧C706.277ms、
A Full380.142ms、A+C443.116ms，缓存0→2→4→5→6；不是纯编译时间。
正式测量前完成验证／预热，全部bench/profile层级记录均9→9。
普通／诊断进程读取轨迹约32.183／30.780s；每层共同Adapter/QKV准备约18.210—21.463s，payload64MiB。
读取／核对／精简proof及释放GC合计约4.118／4.126s。公共准备仍单列、完整离线重放计一次，
不是免费输入，也不是在线每请求必须读取数值proof的工作。

**Verified（资源与长尾）：** 4,403条GPU状态样本、五个顺序PID，采样最多同时一个compute进程。
与普通／诊断样本重叠的81／171条GPU采样全部SM 1,410MHz，占用约601—671MiB，温度41—51℃；未锁频。
对应Host系统load1在普通样本约23.11—59.90、诊断样本约12.14—54.28，不能据GPU空闲排除Host调度扰动。
全部长尾保留：普通总wall最大290.021ms；普通最大wall/event差约7.224ms；
诊断Sparse `state_create`在层0／35最大17.060／23.769ms，显著高于中位数，未归因或剔除。

### 13.9 测量目标验收与在线解释

| 目标 | 结论 |
|---|---|
| 复现Sparse额外初始化 | **Verified：** 同一GPU／环境／输入下约34.54—35.56ms |
| 分清KEEP、Packing、状态、来源登记 | **Verified：** 嵌套Host分项、叶子event、未覆盖余量及插桩扰动已测，主要差额定位到CPU未来KEEP表准备 |
| 保持A+C、选择、生效边界和完整计费 | **Verified：** 数值／生命周期／账目／源码复核通过，未实施执行优化 |
| 区分重放与在线工作 | **Verified（源码）：** 全未来KEEP表及QKV来源登记是当前重放生产方式；初始有效KV、长度／映射和数据ready有在线功能对应 |
| 得到在线必需费用的精确毫秒数 | **Unknown：** 未接GPU predictor／在线发布，分配复用、初始化布局适配和生产依赖也未实际接通；不能把剩余约几ms直接叫在线下界 |
| 是否已经实现总时间回本／硬件收益 | **Verified／Unknown：** 本轮完整4096步仍未回本；移除重放准备后的在线净收益及硬件价值尚未验证 |

**Proposed（收敛）：** 本轮主要测量目标已达成。下一项若继续，应围绕A尚未闭合的GPU最终KEEP生产／发布和
初始化计费合同，而不是重新做C槽复用或优先优化亚毫秒Gather。真实在线不会预知全部未来决定，但前端生产、
窗口推进、就绪及复用依赖并不免费；把已有表移到计时外，或直接从旧总时间减去30ms，不能作为在线加速证据。
本次只取回、解析和更新本地报告；不改执行代码、不启动新实验、不自动实施后续优化。

## 14. 原生成熟输出KEEP准备入口（2026-11-26，本地实现与功能检查）

### 14.1 本轮改变什么

**Verified（源码）：** 按§13诊断后的有界方案，在现有
[测量入口](../../tools/run_kvzap_streaming_comparison.py)增加`--native-keep`。
本轮仅改变保存输入的KEEP准备来源：

- 旧A+C Sparse仍从完整CPU Snapshot逐步提取成熟位置，再stack并上传；旧模式和冻结数据保留。
- 新A+C Sparse直接使用采集器保存的`post_hook.matured_drop_mask`和`matured_start`，
  校验后整批stack、反相得到KEEP并上传。前端的阈值、保护窗口和最终保留结果不变。
- 两者继续调用同一个`RegisteredSparseExecution`，复用A的GPU来源填槽和C的槽复用。
  当前设备步骤为producer fill＋两个C更新kernel＋既有Consumer；没有新增执行kernel。

[共同输入准备](../../tools/run_kvzap_incremental_reference.py)仅在该模式下保留原始post对象引用，
不提前生成KEEP，不clone决定，也不把候选转换移到计时外。
完整Snapshot仍保留为独立正确性依据，公共Adapter重建、Q/K/V上传与来源登记未被删除。
这里“原生输出”指已经保存的真实算法结果，**不是接通了在线GPU predictor**。

### 14.2 映射、生效边界与计费合同

**Verified（实现／测试）：** 设初始长度为L、容量预算为B、实际执行N≤B。

| 项目 | 本轮实现 |
|---|---|
| Prefill post | 已进入初始Sparse状态；不重复用作U1的成熟决定 |
| U1 | 全KEEP占位行；初始Packing及首步执行沿用旧逻辑 |
| Ut，t≥2 | 使用Decode post(t−1)，要求`matured_start=L+t−130`；KEEP=`~matured_drop_mask` |
| 原生决定格式 | CPU Bool `[1,H,1]`、单记录成熟、W128；核对前驱call与post version |
| B=1 | 仅全KEEP行，不stack空集合 |
| N<B | 仍准备／上传B行；实际只消费N−1个成熟决定，提前停止不减初始化账 |
| 最后post(B) | 正常生命周期提交，但不进入本轮B行消费表；不提前应用到UB |
| 输入错误 | 缺失、错位、错误dtype/shape/window明确失败；不回退Snapshot、不重新评分 |

**Verified（入口合同）：** 同轮三路径为A Full、旧A+C Snapshot Sparse、新A+C native-post Sparse。
旧`--registered-input`四路径及默认入口不变。新模式单独标记
`native_post_keep_comparison_v1`及`saved_native_post_vs_snapshot_keep_control`合同，
必须取得包含新路径的正确性proof，不能复用旧proof冒充验收。

新Sparse的事件遍历与格式检查、stack、CPU批量反相／表分配、B×H上传均在每次初始化收费。
账目记录B−1个原生post、B×H上传表、N−1个实际成熟决定；QKV来源登记和GPU填槽照旧收费。
Full继续承担相同QKV来源准备和A执行，不人为增加Sparse专用KEEP工作。
普通总计时、paired event/wall、显存窗口、首步Graph、JIT隔离沿用既有实现；
默认普通30组、plain/hooked诊断24组，三路径及六种诊断组合保持平衡交替。

**Verified（诊断接口）：** 增加`cpu_native_post_validate`、`cpu_native_drop_stack`、
`cpu_native_drop_to_keep`；上传仍为`feeder_tape_h2d`。
普通profile中三个子项嵌套于`cpu_feeder_tape_prepare`，不能把inclusive父子值相加；
`--initialization-diagnostics`沿用exclusive/self分项，Decode不插桩。
这些是已接入的测量能力，本轮没有产生新的性能数字。

### 14.3 实际验证与限制

**Verified（本地测试）：** 以下四个现有测试文件联合执行90项通过；随后新增的原生DROP值污染拒绝测试单独1项通过，合计91项。

```bash
.venv/bin/python -m pytest -q tests/test_kvzap_streaming_timing.py tests/test_sparse_kv_registered.py tests/test_kvzap_incremental_reference.py tests/test_kvzap_capture_input.py
.venv/bin/python -m pytest -q tests/test_kvzap_streaming_timing.py -k wrong_value
```

覆盖旧入口回归、新旧表等值、B=1／130、N<B、末post不消费、前驱错位与非法格式拒绝、
真实GPU producer/update/Graph的KV和位置等值、终态排空、容量计费与proof隔离。
故意反转一个合法格式DROP时，独立Snapshot身份校验拒绝结果，未用新builder自证。
GPU单元检查使用reader stub，**不是FlashAttention数值验收或性能测量**。

**Verified（真实输入CPU映射）：** 另只读加载已有
[192-token／4步采集输入](../experiments/co_design_kvzap_native_loop_20261116_r1/attention_inputs.pt)，
层0／17／35的新旧`[4,8]`表逐元素相同；每行KEEP数量分别为
`[8,0,0,1]`／`[8,7,4,6]`／`[8,0,0,0]`。
原始post引用身份、默认prepare不增加事件字段、post(t−1)到Ut映射均通过检查。
这是已有真实算法输出的离线核验，没有新跑模型。该小样本不能代替4096步生命周期验收。

**Unknown（本地实现时状态，后续远端结果见§14.5）：** 本地环境为既有Torch2.11.0+cu130，CUDA/Triton可用，但未安装FlashAttention；
未改依赖。远端4K／4096步新入口FA验收、同轮总时间／初始化／显存对照均尚未启动。
本轮没有访问远端、重新采集、运行性能Benchmark或同步覆盖冻结结果。

**Proposed（下一次测量）：** 经用户授权后，以现有4096步输入运行`--native-keep`，
先短／长正确性，再独立首次JIT、普通三路径对照和初始化分项；保留共同行前准备完整计费。
比较应回答“从保存的原生成熟输出准备，能否减少Snapshot重建造成的额外费用”，
而不是从§13总耗时直接减去约30ms。

**Unknown（在线边界）：** 新入口仍使用完整B行未来决定表及QKV来源表，未解决未知输出长度、
在线predictor生产／就绪／发布、槽位复用依赖等问题。真实在线必须承担的初始有效KV、
长度／位置／映射、容量预留和数据ready仍保留；不能将本轮重放改进称为在线初始化已经闭合。

### 14.4 远程三路径对照启动（2026-11-26）

**Verified（授权与资源预检）：** 用户随后授权开展远程试验。同时检查algorithm和algorithm_new：
algorithm的GPU4／5／7无compute PID、利用率0%，各约40,313MiB空闲；node01八卡均有其他进程。
选择与§13相同的algorithm GPU4，A100-SXM4-40GB，UUID `GPU-607c36f4-adec-9aa7-4d7e-76350597f445`。
该机GPU0—3为64GB型号，本轮不混用。原长输入文件仍为23,938,973,369字节；Host可用约151GiB，
所在磁盘可用约95GiB，足够本轮复用输入与新增结果；没有复制约23.94GB输入或修改旧结果。

**Verified（现有环境）：** 在新窗口内实际导入检查通过：项目既有`.venv`，Python3.12.12、
Torch2.10.0+cu128、Triton3.6.0、FlashAttention2.8.3.post1；`force_cudagraph_gc=False`保持原值。
未安装依赖、重编译FA或修改Graph默认配置。运行源码为本轮独立快照，原生准备以外的A+C执行保持不变。

| 项目 | 本轮位置／配置 |
|---|---|
| 服务器、窗口 | `algorithm`，`kvzap:native-keep-1126-gpu4`，window `@171`、pane `%174`，保留退出窗口 |
| 启动时间 | 北京时间2026-11-26 16:01:56进入`FIRST_JIT_BEGIN` |
| 远程结果根 | `/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261126_native_keep_algorithm_r1/` |
| 本地源码／启动脚本 | [实验目录](../experiments/co_design_kvzap_native_keep_algorithm_20261126_r1/)，其中`code/`及`run_remote.sh` |
| 复用输入 | 同机项目`analysis/experiments/phase2/20261124_graph_long_decode_r1/4096/capture/attention_inputs.pt` |
| 全程范围 | 层0／17／35，N=4096、B=4096；短验证N=4仍保持B=4096 |
| 对照路径 | A Full、A+C Snapshot Sparse、A+C native-post Sparse，同卡同环境 |

**Verified（已提交流水线）：** 独立空Triton缓存的层17首次JIT → 4步初始化诊断／FA验证 →
4096步诊断／FA完整验证并生成新proof → 30组平衡交替普通bench → 24组普通／初始化插桩profile。
bench不带初始化插桩；bench/profile都读取本轮新proof并检查JIT条目不增长。
每阶段前重新检查选定卡无外部compute进程；运行中记录GPU显存／利用率／频率／功耗／温度、compute PID和Host load。
任何命令失败即停止后续阶段，`run/exit_code`记录退出值；日志分别在`run/first_jit.log`、
`validate_4.log`、`validate_4096.log`、`benchmark.log`、`initialization_profile.log`，阶段表为`run/stages.tsv`。

**Unknown（启动时状态，后续完整复核见下节）：** 启动检查确认pane存活、环境导入及空闲预检通过，已进入首次JIT；
不代表新入口真实FA验证、完整计费核对或性能测量通过。完成后需取回新proof、配对event/wall、
初始化exclusive分项、显存窗口及资源记录，才判断原生准备能减少多少费用、是否总时间回本。
本轮仍为保存真实输出的条件重放，不接在线predictor，不改变选择、生效边界、容量布局或冻结基线。

### 14.5 完成取回、正确性与完整计费复核

**Verified（完成与材料）：** `kvzap:native-keep-1126-gpu4`于北京时间2026-11-26 17:01:26退出0，
首次JIT、4步／4096步验证、bench、初始化profile均有完成记录。
完整JSON／日志／资源记录共396,732,022字节取回
[received目录](../experiments/co_design_kvzap_native_keep_algorithm_20261126_r1/received/)，未复制原长输入或改写旧结果。
以下判断来自原始逐步检查与逐组样本的CPU复算，而非仅依赖PASS／exit0。

**Verified（正确性）：** 三条目标路径的4步／4096步分别81／73,737次FA数值检查（普通、插桩及无observer终态）
均满足原门槛，K/V复制精确、输出有限；同层新旧Sparse的全部检查和运行账目相同。
95,208条Decode出生记录的birth→maturity→首次消费链闭合，成熟后仍在下一次Attention生效；
未改变前驱post、窗口或终态不执行N+1的边界。真实输入中的分支覆盖限制保留：层0的head2/4/7、
层35的head0/1/3没有观测到该出生链范围内的KEEP，层17各head均覆盖KEEP/DROP，不伪造缺失分支。

**Verified（费用与公平性）：** 270个普通样本、432个普通／插桩样本的accounting及feeder逐项等于本轮proof；
9个显存窗口的账目一致，释放后allocated回到公共基线。
每层30组普通计时，6种路径顺序各5次，每路径每个位置各10次；诊断24组的6种组合每位置各4次。
新旧Sparse均准备4096行、上传32,768B，实际消费4095个成熟决定；新路径遍历4095个原生post，DROP有效载荷32,760B。
Full与Sparse均登记4096组QKV、上传163,840B来源地址表、执行4096次producer fill；没有把新准备移出计时。
同一GPU4、环境、输入文件及N/B已核对；运行快照相对§13仅改变两个工具及对应测试，
C布局、Page、Consumer、registered执行及Triton kernel保持逐字节相同。

依据：[4步proof](../experiments/co_design_kvzap_native_keep_algorithm_20261126_r1/received/4/validation/summary.json)、
[4096步proof](../experiments/co_design_kvzap_native_keep_algorithm_20261126_r1/received/4096/validation/summary.json)、
[普通计时原始样本](../experiments/co_design_kvzap_native_keep_algorithm_20261126_r1/received/4096/benchmark/summary.json)。

### 14.6 总时间、稳态与4096步终点收益

**Verified（普通计时）：** 下表为各列独立中位数；单层后端完整wall包含初始化、U1构图、4096步交接／执行与最终排空。
初始化不含随后U1的Graph；Graph已包含在完整时间内，不再加一次。共享离线准备另列，见§14.8。

| 层 | 路径 | 初始化ms | Graph范围ms | U2—4096平均µs/步 | 完整4096步ms |
|---:|---|---:|---:|---:|---:|
| 0 | A Full | 35.664 | 2.875 | 34.767 | 181.066 |
| 0 | A+C旧Snapshot | 70.893 | 2.668 | 28.710 | 191.275 |
| 0 | A+C新原生KEEP | 51.593 | 2.679 | 28.704 | 172.098 |
| 17 | A Full | 36.695 | 2.879 | 34.790 | 182.212 |
| 17 | A+C旧Snapshot | 72.597 | 2.869 | 33.332 | 212.533 |
| 17 | A+C新原生KEEP | 52.727 | 2.861 | 33.336 | 192.302 |
| 35 | A Full | 36.254 | 2.886 | 34.778 | 181.644 |
| 35 | A+C旧Snapshot | 71.045 | 2.651 | 27.741 | 187.628 |
| 35 | A+C新原生KEEP | 52.475 | 2.649 | 27.735 | 168.885 |

**Verified（新／旧Sparse同组配对）：** 初始化分别减少19.337／20.063／18.782ms，完整费用减少
19.172／20.507／18.900ms，完整比率0.89981／0.90394／0.89932，三层均30/30组更快。
稳态比率为0.99969／0.99971／0.99983，仅17／16／16组略快，判断为基本不变；
本轮减少的是启动准备，不是再次加速C更新或Attention。

**Verified（新Sparse／Full同组配对）：**

| 层 | 额外初始化ms | 后4095步节省ms | 完整差额ms | 完整wall比率 | 更快组数 |
|---:|---:|---:|---:|---:|---:|
| 0 | +16.054 | 24.809 | −8.572 | 0.95255 | 29/30 |
| 17 | +16.003 | 5.870 | +10.092 | 1.05541 | 0/30 |
| 35 | +16.314 | 28.889 | −12.697 | 0.93000 | 28/30 |

各项是配对后各自取中位数，不能机械相加。层0／35在4096步终点已有约4.7%／7.0%的总后端收益；
层17每步能省的费用较少，仍未抵消启动差额。完整event配对比率0.952546／1.055414／0.929924，
胜出组数同为29／0／28，与wall判断一致；event含Host提交间隙，不是纯设备忙时。

**Verified／Unknown（回本范围）：** 已测1/4/128/130/257/512/1024/2048/4096九个前缀；
到2048，新Sparse／Full中位数仍为1.04170／1.12664／1.02442，更快组数1／0／2。
层0／35首次中位数小于1只出现在4096终点，且超过九成配对更快。
依§11对“仅终点首次满足”的限定，报告为**终点收益**，不宣称已经确定精确回本长度或证明更长输出持续获益。
没有把30/30另设为新的通过门槛；层17截至4096仍未回本，也不能将三个代表层直接汇总成整模型加速。

### 14.7 初始化下降来自哪里，什么还没有消失

**Verified（初始化诊断，单位ms）：** 216个插桩样本的父子嵌套、exclusive/self及总账逐项闭合；
所有插桩只在初始化，Decode阶段无额外stage记录。

| 项目 | 层0 | 层17 | 层35 |
|---|---:|---:|---:|
| 旧Snapshot KEEP准备完整范围 | 31.143 | 31.879 | 30.337 |
| 新原生KEEP准备完整范围 | 12.328 | 12.619 | 12.361 |
| 新−旧KEEP准备配对差额 | −18.844 | −19.022 | −18.017 |
| 新：原生事件遍历、格式及前驱检查 | 10.316 | 10.650 | 10.379 |
| 新：DROP stack | 1.899 | 1.870 | 1.870 |
| 新：分配与批量反相 | 0.050 | 0.068 | 0.054 |
| 新：KEEP上传exclusive范围 | 0.077 | 0.080 | 0.077 |

KEEP准备减少约59%—61%，解释同组插桩初始化下降的约96%—98%。
新版stack反而高于旧版约1.01—1.04ms；主要收益来自将约28.5—30.0ms的Snapshot逐行提取，
替换为约10.3—10.7ms原生事件遍历／校验。它仍在CPU处理保存的结果，并没有运行predictor。
上传原操作Host调用仅0.034／0.035／0.033ms、叶子event区间0.048／0.049／0.047ms，
不与父范围或Host重复相加；决定表传输不是这轮十几ms剩余准备的主要原因。

**Verified（剩余初始化）：** 新Sparse state创建父范围5.103／5.845／5.046ms，Full为1.302／1.203／1.180ms；
Sparse内含Gather exclusive约0.583／0.589／0.577ms、初始选集／索引1.141／1.420／1.131ms和其余状态工作。
Gather的原Host调用约0.36ms，event约0.47—0.48ms；不能把state父范围和其子项再次相加。
QKV未来来源登记Full为32.810／34.332／33.118ms、新Sparse为32.936／34.723／33.199ms，
这是双方都保留的重放准备，不是Sparse独有的额外约16ms。

**Verified（诊断扰动）：** Full插桩增加0.158／0.227／0.109ms，旧Sparse增加1.226／1.805／1.246ms，
新Sparse增加1.305／1.532／1.048ms（约2.0%—2.8%）；steady比率约0.9991—1.0005。
profile普通样本中新Sparse−Full初始化差额15.706／16.316／15.619ms，与独立bench接近但不相同，
不能跨进程拼分项或直接扣去12ms宣称在线收益。

依据：[普通／插桩原始样本与exclusive分项](../experiments/co_design_kvzap_native_keep_algorithm_20261126_r1/received/4096/initialization_profile/summary.json)。

### 14.8 显存、JIT、公共离线准备与长尾

**Verified（私有allocated增量）：** Full三层峰值均64.533MiB，末态32.178MiB；
新旧Sparse峰值均为36.622／52.856／35.305MiB，末态18.247／26.372／17.612MiB。
KEEP表有效大小、KV布局及容量预留不变，故本轮没有额外GPU显存节省。
这里不含共同输入／模型，也不是Host RSS；原生事件引用和CPU临时表没有独立RSS测量。

**Verified（JIT）：** 独立首次context＋U1＋排空为Full1,758.695ms、旧Sparse1,021.608ms、新Sparse64.276ms，
缓存依次0→3→6→6。新Sparse最后运行，复用相同kernel的编译产物，64ms不能作为独立冷启动加速证据。
完整验证后，普通bench和profile各层缓存均9→9，正式测量没有混入首次编译。

**Verified（公共离线费用）：** bench/profile读取轨迹32.400／30.166s，proof读取／精简／释放GC为3.576／3.565s。
bench三层共同Adapter/QKV准备为21.428／17.206／23.143s，profile为21.109／21.182／22.828s，
每层共同QKV payload64MiB。它们单列，完整离线程序计一次，不按每个试次重复收费；
相同公共费不改变候选绝对差额，但会大幅缩小整份离线程序的相对改善，§14.6不表示完整离线程序或在线模型加速。

**Verified（资源）：** 全程3,564条GPU状态记录、5个顺序PID，进程采样最多同时一个compute进程。
与bench/profile样本重叠的52／79条GPU采样均SM1,410MHz，显存617—671／623—671MiB，温度41—47／42—49℃。
Host load1为30.81—62.60／23.06—57.61；未锁频且采样有限，不能排除共享Host或短暂干扰。

**Verified／Unknown（长尾保留）：** 普通／profile最大完整wall为226.043／230.827ms，全部保留。
普通2,700个检查点wall/event绝对差中位2.200µs，P99约146.666µs，6个点超过1ms；最大差约11.987ms。
层0新Sparse唯一输给Full的第11组，在U1024检查点有约10.769ms wall/event差；
层35输给Full的第22／26组初始化为69.049／68.126ms，高于中位52.475ms，Graph仍约2.6ms。
这些支持存在Host侧延后／初始化波动，但没有调度trace，不能指定根因或删除这些试次。

依据：[首次JIT](../experiments/co_design_kvzap_native_keep_algorithm_20261126_r1/received/first_jit/summary.json)、
[资源与环境日志](../experiments/co_design_kvzap_native_keep_algorithm_20261126_r1/received/run/)。

### 14.9 本轮结论与后续边界

**Verified：** 本轮属于A类输入准备／交接研究。相同真实选择、边界和A+C执行下，
较直接的原生输出准备减少了约19—21ms完整后端费用，三层均30/30组快于旧Sparse；
层0／35的已有稳态优势首次在本轮4096终点覆盖启动差额，层17仍未覆盖。
这说明先前总时间负结果包含可以降低的重放实现成本，不能直接作为稀疏算法或GPU必要执行的下界。

**Unknown：** 剩余约12ms仍是完整未来表的检查／拼接，约33ms来源登记也是重放方式；
在线GPU生产不会照搬这两张未来表，但需要真实predictor／成熟化、输入就绪、Reader完成与槽复用交接。
初始有效KV、长度／位置／映射和容量准备仍有在线功能对应，具体代价不能由本轮直接推定。
因此A已取得初始化改善和有条件终点收益，完整在线A、B消费场景及最新软件策略下的D硬件预算仍未闭合。
本轮没有继续调整GPU、接在线模型、扩大输出长度或启动硬件实验；冻结基线和负结果保留。

## 15. 真实GPU生产者与同stream最小功能闭环

### 15.1 范围、接口与实现

**Verified（代码，非性能结论）：** 用户在§14结论后授权接入真实GPU生产者。本轮新增
[live交接模块](../../kvpress/research/sparse_kv_live.py)和
[真实模型验证入口](../../tools/run_kvzap_live_producer.py)，原算法、已冻结重放入口、C布局／更新kernel及FA Consumer不改。
本轮不接跨stream生产者、不做动态页管理、完整Cache替换、性能测量或RTL。

与先前保存轨迹不同，模型本轮实际执行：Qwen3-8B产生当前已应用RoPE的Q/K和V，
原生`KVzapPress.score`产生GPU重要性，`DMSPress`维持W128并输出本轮实际成熟DROP。
在Attention包装器的fake-key处理之前取得当前Q/K/V；Decode仅取当前新增K/V行，不整理历史完整Tensor。
原生完整Cache保持为模型主路径，Sparse后端实时执行同集合Attention并独立校验，其输出暂不替换模型logits。
因此称**真实生产者驱动的影子后端功能闭环**，不称完整在线推理系统已接管。

| 对象／工作 | 本轮实现 | 状态与边界 |
|---|---|---|
| 当前Q/K/V | 直接由本轮模型Attention入口传入固定执行槽 | Verified（代码）；不登记未来Tensor或地址 |
| 当前成熟决定 | 原生GPU `matured_drop_mask[1,8,1]`取反写入固定`pending_keep_cuda[8]` | Verified（代码）；不从CPU Snapshot取Decode KEEP，不重算score或threshold |
| 生效KEEP | 下一次更新把pending复制到既有kernel KEEP槽 | Verified（代码）；固定8字节pending＋8字节消费槽，另保留U1哨兵 |
| 保护记录 | 原生前端保留W128 score；C继续使用129槽近期映射 | Verified（代码）；129来自post滞后一轮，保护窗口未变成129 |
| 初始Packing | 原生Prefill post完整选择生成一次CPU Snapshot，调用原C初始化 | Verified（代码）；仍有初始选择回读、metadata上传和Gather，不声称初始化免费 |
| 容量与终止 | 后端只接收B；驱动逐步供给，可在N≤B时停止 | Verified（代码／本地测试）；驱动验证上限不用于构造后端未来输入 |
| 数据准备费用 | 当前K/V若跨head不连续，仅当前行`.contiguous()`后再复制固定槽 | Verified（代码）；存在两段小复制，不掩盖为无成本生产者 |

**Verified（A与C的关系）：** C槽复用实现原样保留。旧A的`registered` fill kernel读取预登记QKV地址／未来KEEP行，
不适用于本轮真实生产者，因此本轮复用固定槽思想和C Graph执行，但采用当前输入staging。
不能将旧A+C重放的性能数字直接贴到本轮，或声称旧A的单次提交费用已经保留。
本轮先验证交接正确性，不混入下一轮提交优化。

### 15.2 原生边界与最小执行合同

**Verified（代码／本地功能）：** 设Prefill长度L，主线顺序为：

1. 原生Prefill Attention读取原完整集合；post选择完成后初始化Sparse state，版本1。
2. U1加入位置L的当前K/V，不消费任何Decode成熟决定，使用all-KEEP哨兵。
3. post(t)发布位置`L+t−129`的GPU成熟DROP，取反写pending KEEP；提交版本`2t+1`。
4. U(t+1)消费上一post，处理其成熟记录，再写本轮新增K/V，发布length并调用原Consumer。
5. 特别地，post129使第一个Decode出生记录L成熟；U130才读取这个决定。
6. 终止post仍提交，随后同stream排空；不伪造U(N+1)，不提前将终止决定施加到已完成的Attention。

`LiveKVExecution.execute(call, query, keys, values)`不接收Snapshot或未来轨迹。
`publish_post(call, matured_start, matured_drop_mask, score_buffer_length)`检查当前call、W128边界和张量规格，
对实际GPU DROP执行取反；`finish()`排空已提交工作。调用stream必须等于创建者stream，错误stream拒绝。
同stream先读后覆写保证pending、当前QKV槽和输出槽的安全复用；`record_stream`只保护分配器生命周期，
不替代跨stream Data Ready。现有Graph初始化仍使用同步的辅助capture stream，之后真实生产者／交接／消费在owner stream。

### 15.3 正确性依据和本地验收

**Verified（源码依据）：** `kvpress/presses/dms_press.py:forward_hook`与
`kvpress/presses/kvzap_press.py:score`为原生选择来源；`kvpress/attention_patch.py:attention_patch`
决定观察与fake-key的先后。独立CPU oracle复用`NativeKVzapAdapter`读取真实原生累计mask，
校验post前驱链及成熟KEEP不撤销／DROP不复活。Decode oracle只检查执行结果，不生成传入后端的KEEP。

实时验证入口对每个观察层／每步检查：

- 实际消费KEEP、版本及成熟位置与当前原生可见集合一致。
- 当前Q/K/V暂存逐元素相同；C位置映射没有漏项、重复项或保留项搬移。
- 仅在Attention之后为校验重排副本，实际Consumer仍直接读取C的无序有效前缀。
- 实际FA输出与相同原生保留集合的独立FP32 reference比较，沿用`validate_attention`原BF16误差门槛，未加容差地板。
- 初始packed K/V逐元素一致，结束时post已提交且没有虚构下一次更新。

**Verified（本地测试）：** 以下45项通过，包括新增5项，使用实际GPU/Triton/Graph和测试Attention reader：

```bash
.venv/bin/python -m pytest -q \
  tests/test_sparse_kv_live.py tests/test_sparse_kv_slot_reuse.py \
  tests/test_sparse_kv_registered.py tests/test_sparse_kv_streaming.py
```

新增测试由循环内GPU算子产生当前Q/K/V与DROP，不预登记未来轨迹；覆盖N=0／4／130、B=257、
原生post滞后、动态数据、strided当前行、终止post、无GPU选择回读及错误stream／前驱拒绝。
`--help`、Python语法检查和`git diff --check`通过。本地没有FlashAttention，不把这些测试当作真实FA或模型验证。

### 15.4 真实模型验证运行记录与验收

**Verified（已完成并取回复核）：** 同时检查algorithm与algorithm_new后，前者GPU4／5／7空闲，后者有活动任务。
选algorithm GPU4（A100-SXM4-40GB，UUID `GPU-607c36f4-adec-9aa7-4d7e-76350597f445`），
启动前显存14MiB／util0；继续使用原`.venv`，Torch2.10.0+cu128、Triton3.6.0、FA2.8.3.post1、Transformers5.0.0。
`kvzap:live-producer-1126-gpu4`（window @172／pane %175）运行以下顺序，仅功能验证：

- 真实已有`cached_book__row000000`请求的192-token前缀；不重复／填充文本。
- Qwen3-8B现有权重与官方MLP predictor、threshold−4、W128、层0／17／35。
- B固定160；独立进程分别生成4和130步，后端不接收这两个停止长度。
- 保留固定步数验证以覆盖U130；EOS会记录，本轮不是自然答案长度或质量测试。

本地代码快照／启动入口：`analysis/experiments/co_design_kvzap_live_producer_20261126_r1/`。
远端根：`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261126_live_producer_r1/`；
日志`run/launch.log`、退出码`run/exit_code.txt`，结果`steps_4/summary.json`与`steps_130/summary.json`。
北京时间2026-11-26 17:32:07退出0；四份完整日志／结果已取回本地上述实验目录的`received/`，未覆盖旧结果。

| 验收项 | 4步 | 130步 | 证据范围 |
|---|---:|---:|---|
| 实际FA同集合检查 | 12 | 390 | 三观察层、每步原BF16门槛；非整模型输出替换 |
| 原生post与版本链 | 15 | 393 | 包括每层Prefill post；所有Decode决定在下一Attention消费 |
| 初始Packing检查 | 3 | 3 | K/V逐元素一致、W128及位置集合对应 |
| 运行末态 | call4／post9／closed | call130／post261／closed | 已排空，无额外U5／U131 |
| 每层未来KEEP表／来源登记 | 0／0 | 0／0 | 当前运行接口与终态accounting交叉检查 |
| 每层pending KEEP | 8字节 | 8字节 | 随停止长度不增长；不含既有消费槽／U1哨兵 |

**Verified（复核）：** 两个独立真实模型进程的初始选择、前4步token IDs、全部公共Attention统计和post记录完全一致，
两者B均为160、N分别4／130，证明本次后端无需按实际停止长度重建未来决定表。
每层Graph创建1次，replay次数恰等于N；所有输出finite，K/V exact检查和原误差门槛通过。
U130消费post129的位置192（即第一个Decode出生记录），层0／17／35分别KEEP 1／2／0个head，
DROP 7／6／8个head，共24条出生→保护→成熟→下一Attention身份链闭合，覆盖实际KEEP和DROP分支。
两次均未遇到EOS；这是固定验证长度的正确性，不是答案质量或自然停止分布。

**Verified（保留的工作量）：** 每层130步仍有1,597,440字节当前Q/K/V固定槽写入、532,480字节
strided当前K/V行连续化和1,040字节KEEP消费槽复制；这些为逻辑payload，不是实测HBM流量或计时。
初始Gather、metadata／页容量、Graph snapshot／restore与GPU取反发布也真实存在。
删除未来表不等于删掉这些在线有对应的工作，本轮没有给出它们的性能或能耗预算。

依据：[4步完整结果](../experiments/co_design_kvzap_live_producer_20261126_r1/received/steps_4/summary.json)、
[130步完整结果](../experiments/co_design_kvzap_live_producer_20261126_r1/received/steps_130/summary.json)、
[运行日志](../experiments/co_design_kvzap_live_producer_20261126_r1/received/run/launch.log)。

**Unknown（保留边界）：** 尚未验证本轮配置之外的长上下文／更长Decode、跨stream就绪／复用、native Cache替换、
完整模型数值／质量和性能、未知长度下动态页扩容及新的硬件增量预算。
原生DMS trace callback仍对cache_len／matured_start读标量，原生mask处理自身还有`torch.where`；
验证入口还包含CPU Snapshot、同步读回和独立Dense reference。这些不会变成CPU feeder决定KEEP，
但也说明当前不是无同步生产Runtime。后续性能必须明确这些检查的移出边界，计入真实predictor、成熟化和交接成本，
并给Full-KV相同生产者／准备口径；不能把本轮验证耗时与§14重放速度直接比较。

**阶段结论：** “接真实GPU生产者、同stream完成最小功能闭环”在上述192-token／4与130步、三观察层的
影子执行范围内通过验收。原生算法没有改变，当前成熟决定已不经CPU未来表传递；本轮到此停止，
没有自动扩为性能比较、跨stream实现、完整Cache替换或硬件开发。

## 16. 同stream真实输入的Full／Sparse计时入口

§16.1—§16.6保留实现、本地验收和启动时的记录，含当时尚未验证的事项；
后续远程实验的完成状态、适用范围及仍未解决的问题以§16.7—§16.11为准。

### 16.1 本轮实现及不变范围

**Verified（代码）：** 按§15后讨论，实现[独立对照入口](../../tools/run_kvzap_live_comparison.py)。
原生模型继续生成共同轨迹，两个私有后端接收同一当前Q/K/V；只有Sparse接收原生GPU成熟DROP。
容量B独立于驱动停止长度N；两个后端均不接未来KEEP表、来源地址表或未来Q/K/V。
原`run_kvzap_live_producer.py`影子验证入口及所有冻结实验快照保留。
本轮只实现与本地验证，没有同步或运行新的远程任务，没有接管模型、改变C布局／kernel／Consumer或依赖环境。

| 文件 | 修改 | 证据状态 |
|---|---|---|
| `kvpress/research/sparse_kv_live.py` | 新增LiveFullKVExecution，Full／Sparse共用当前strided K/V行适配；可选记录当前行、GPU KEEP发布及post提交 | Verified：本地GPU功能，Attention为reader stub |
| `kvpress/presses/dms_press.py` | 默认关闭的device_callback与stage_callback；原生最终DROP原对象发布，回调元数据从连续完整native backing shape推导 | Verified：CPU前后选择一致检查；新组合尚未真实模型运行 |
| `tools/run_kvzap_live_comparison.py` | 双路径校验、首次JIT、配对隔离计时、实际Graph trace、准入与费用输出 | Verified：本地接口／计费检查；实测时延Unknown |
| `tests/test_sparse_kv_live.py`、`tests/test_dms_device_observer.py`、`tests/test_kvzap_live_comparison.py` | 对称输入、GPU决定、native前端不变、fake-key污染、计时和校验边界 | Verified：本轮联合测试 |

**Verified（原生语义）：** 新device_callback不使用旧trace_callback的标量`.item()`，也不额外计算一遍预测DROP，
不改变score、threshold比较、W128、成熟后不撤销或post→下一Attention边界。
原生`is_prefilling`的同步、`torch.where`及累计fake-key索引维护仍执行，分别观察，不声称已消除。
shape推导只适用于当前完整、连续native Cache，不泛化到已裁剪native Cache或任意position域。

### 16.2 校验与执行分离

**Verified（代码／本地检查）：** `validate`模式保留独立CPU NativeKVzapAdapter、实际cache_position观察、
位置／K/V检查和相同原始集合的FP32数值参考；先检查两条路径，再允许使用该新双路径结果进入测量。
Full的参考由Prefill原始K/V及逐步新增行独立构建，绝不从candidate backing或已被fake-key修改的历史native K读取。
Sparse依旧按原生可见集合校验，实际Consumer不为了校验重排。

`bench`／`profile`不创建Decode CPU Adapter或Dense reference，不逐步回读位置、KEEP或token ID。
只有初始Sparse选择会回读一次GPU成熟DROP，构造当前初始化仍需要的CPU selected/protected；该费用在Sparse初始化窗口内。
生成token直接在GPU反馈给原生模型，仅在轮末统一读取输出日志，日志不驱动后端。
Prefill原始K/V借用到该层post完成初始化，之后不保留为未来来源；两个后端各自拥有完整或Sparse backing。

**Verified（代码门槛）：** bench/profile需要本入口的双路径validate结果及独立first_jit结果，
匹配模型／predictor路径、请求与实际tokenized Prefill、threshold／W128、B、层及Torch／Triton／FA／Transformers环境。
validate覆盖至少`min(130, N)`步，检查两路径call覆盖、数值通过、终态closed、版本及无未来表；
旧§15 Sparse-only PASS不作为替代。测量结束还核对公共生成token前缀和各轮轨迹一致。
first_jit从空的专用Triton cache开始；bench/profile要求已暖cache，并检查本轮没有新增Triton编译记录。
若最终JIT或轨迹检查失败，结果标FAIL并保留全部尝试数据，不作为有效性能结论。
这不等于已验证所有更长Decode；后续扩大N仍应按研究问题安排相应正确性覆盖。

### 16.3 计费合同

**Proposed／Verified（合同已编码，尚无本轮真实性能证据）：** 每个层／当前调用，先将模型输入就绪等待单独记录，
再按轮次、层、调用交替Full／Sparse顺序，初始化、step、post和finish均使用同一顺序规则；下一轮反转。
每个服务窗口记录配对event／同步wall，并拆Host提交与末端等待。每个窗口末端同步会改变提交节奏，
所以这些数据是**串行隔离服务费用**，不是无插桩在线Decode时延；其总和不能直接判定整模型回本。

| 费用 | 记录方式与归属 |
|---|---|
| 原生模型／tokenizer加载 | 单列共同实验准备wall，非任一后端每请求费用 |
| press／predictor加载与注册 | 每轮单列setup wall，不计到Full；逐层上GPU／dtype转换实际发生在首次Prefill的predictor阶段，常驻权重跨请求摊销未测 |
| 原生前端 | 每层Prefill／Decode记录独立producer窗口；profile区分setup、predictor、maturity、legacy mask和ratio |
| 初始后端状态 | 两边各自计分配／源复制或Gather、长度／位置／页表、当前槽及context创建；Sparse含初始选择回读 |
| 当前输入与执行 | step窗口包含调用检查、当前行连续化、QKV固定槽复制、Sparse KEEP消费槽复制、首次Graph建立及Graph replay |
| GPU KEEP发布 | 原生producer窗口结束后，Sparse post窗口取反写pending KEEP并提交；Full只有相同生命周期的Host post，无KEEP |
| Graph初始化 | U1计入整个构建／warmup／restore；内部Host分项保留，不将CUDA event区间当GPU纯忙时 |
| 收尾 | 两边finish排空单列；输入就绪等待与计时器事件准备分别记录，不强塞给先运行的一边 |

**Verified（输出结构）：** `summary.json`保留逐轮逐层逐call的`service_rows`、`source_ready_waits`，
以及按round分列的`isolated_service_sums`、各context的`graph_setup_host_us`及逻辑状态／复制账。
Host与event表达同一窗口的不同观测，不能相加；嵌套Host details记录depth，不能直接累加到父窗口。
原生producer不嵌套包含KEEP发布；profile保留未归属Host提交余量，避免声称所有调度开销都已被阶段覆盖。
Full的post安排在原生producer之后只是影子框架顺序，**不代表Full在线执行需要等待或支付predictor**。

**Proposed（解释边界）：** predictor／成熟化确有Sparse前端功能对应，但legacy累计mask／ratio是原生影子模型的执行方式，
不直接视作新后端必要工作。先将观测分开，不能任意删除它们后声称得到在线系统总时延，
也不能将完整producer账强加给Full。整轮`whole_shadow_round_wall_us`包含原生网络、重复Attention、两后端和计时工具，
仅为程序运行记录，不作为任何候选的生成速度。

### 16.4 分项诊断与运行入口

**Verified（代码）：** profile使用实际Graph路径，在指定call（默认0／1／2／128／130）导出各服务的PyTorch trace，
汇总实际kernel／memcpy／memset活动名称与时长；保留原trace，不用eager时间推算Graph内的更新或Attention耗时。
若没有捕获到设备活动则显式标missing，不能将其解释为零GPU费用。
profile同时记录初始化、staging、KEEP发布及原生五阶段的Host／event观察。
这些是插桩诊断，和普通bench分列，不能将其精确相加替代普通wall。
本轮未实现隔离单候选显存峰值测量；两个后端与原生Cache共存，逻辑pool字节不冒充私有峰值或HBM流量。

入口参数如下，命令仅供后续获授权后在远程已有FA环境执行，**本轮没有执行这些模型命令**：

```bash
# 以下路径应指向既有真实模型、官方predictor、请求及新的独立结果目录。
export TRITON_CACHE_DIR="$TASK_ROOT/triton_cache"
common=(--model "$MODEL" --predictor "$PREDICTOR" --input-jsonl "$REQUEST"
        --request-id cached_book__row000000 --layers 0 17 35
        --context-tokens 4096 --capacity-budget 257)
.venv/bin/python tools/run_kvzap_live_comparison.py first_jit "${common[@]}" \
  --decode-limit 1 --output "$TASK_ROOT/first_jit"
.venv/bin/python tools/run_kvzap_live_comparison.py validate "${common[@]}" \
  --decode-limit 257 --output "$TASK_ROOT/validate"
.venv/bin/python tools/run_kvzap_live_comparison.py bench "${common[@]}" \
  --decode-limit 257 --rounds 4 --validation "$TASK_ROOT/validate/summary.json" \
  --jit-proof "$TASK_ROOT/first_jit/summary.json" --output "$TASK_ROOT/bench"
.venv/bin/python tools/run_kvzap_live_comparison.py profile "${common[@]}" \
  --decode-limit 257 --rounds 2 --validation "$TASK_ROOT/validate/summary.json" \
  --jit-proof "$TASK_ROOT/first_jit/summary.json" --output "$TASK_ROOT/profile"
```

启动前仍需检查两台服务器GPU；先小规模新双路径真实模型验证，再决定4K/257正式任务。
每轮独立结果目录、同卡同环境；长任务使用`kvzap` session独立window。上述round数只是首轮示例，不是稳定收益判据。

### 16.5 本地验收与关键Unknown

**Verified（本轮本地）：** 联合81项检查通过：

```bash
.venv/bin/python -m pytest -q \
  tests/test_kvzap_live_comparison.py tests/test_sparse_kv_live.py \
  tests/test_sparse_kv_slot_reuse.py tests/test_sparse_kv_registered.py \
  tests/test_sparse_kv_streaming.py tests/test_dms_device_observer.py \
  tests/presses/test_dms_trace.py tests/test_sparse_kv_software.py
```

覆盖真实Triton／Graph的0／4／130步、对称strided输入、非校验Decode无选择数据回读、
native fake-key污染下Full独立参考、post延迟生效及终态；DMS默认与观察模式在W128/130步下mask／score buffer／ratio一致。
计费测试使用受控clock/event验证提交＋末端等待与wall对应、源等待分离、分项不重复计入、按round保留和proof拒绝路径。
联合测试过程中曾遇到轮次字段新增与测试夹具更新不同步的两项失败；夹具更新完成后81项整组重跑通过。
语法检查、CLI `--help`及diff检查通过。

**Unknown：** 本地Attention仍为reader stub；新双路径入口的真实模型／FA、真实profiler设备活动、JIT隔离和时延表现待远程验证。
§15的402次实际FA验证属于旧Sparse-only入口，不升级为本轮Full／Sparse对照已验收。
代码已具备下一轮小规模验证条件，但尚不能宣布新的公平性能结果、在线回本、私有峰值显存改善或硬件预算。
本轮不自动启动远程实验、扩大输出长度、替换native Cache、实现跨stream或继续优化GPU。

### 16.6 获授权后的远程启动记录

**Verified（启动，非完成）：** 用户随后明确授权检查空闲服务器并启动实验。2026-11-26同时检查两台服务器：
algorithm GPU4／5／7无compute进程，显存各14MiB、util0%；algorithm_new八张卡均有驻留compute进程。
固定algorithm GPU4，A100-SXM4-40GB，UUID `GPU-607c36f4-adec-9aa7-4d7e-76350597f445`。
启动前再次确认该卡空闲，并在各独立阶段前检查卡上没有其他compute进程。
继续使用原`.venv`：Torch2.10.0+cu128、Triton3.6.0、FA2.8.3.post1、Transformers5.0.0；模型／predictor／请求均检查可读。
服务器磁盘当时剩余约94GiB；本轮只保存摘要／计时／trace，不保存完整QKV轨迹。

- tmux：`kvzap:live-compare-1126-gpu4`，window @173，pane %176。
- 远端根：`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261126_live_comparison_r1/`。
- 本地运行源码快照和脚本：`analysis/experiments/co_design_kvzap_live_comparison_algorithm_20261126_r1/`。
- 原输入：沿用`20261124_graph_long_decode_r1/inputs/selected_request.jsonl`中的`cached_book__row000000`，
  predictor沿用该目录的官方副本；模型读取既有Qwen3-8B权重。本轮实际运行模型生成Q/K/V，不读取旧attention_inputs轨迹。

顺序如下，整个脚本采用失败即停，各输出目录首次创建且不覆盖旧结果：

1. **192-token、B160：** 独立first_jit；4步及130步双路径数值验证；4步／2轮普通入口检查；4步／1轮profile入口检查。
2. **4K、B257：** 使用另一空Triton cache独立first_jit；257步完整双路径数值验证。
3. **正式对照：** 同一GPU运行257步／4轮bench，随后257步／2轮profile；profile选点0／1／2／128／130／257。

三观察层仍为0／17／35，threshold−4、W128和native post生效边界不变。
Full／Sparse初始化、每步和post按既定规则交替；profile与普通计时分列，首次JIT不混入正式样本。
GPU状态以1秒采样，进程和Host load以2秒采样；不锁频，不删除长尾。
第一轮4组仅作为有界费用观察，不预先保证统计稳定收益。

运行状态与输出：`run/current_stage`、`run/stages.tsv`、`run/launch.log`及每阶段日志；
最终退出码`run/exit_code`；小规模结果在`small/`，正式结果在`formal/`。
本次启动复核补正了一处说明：KVzap predictor加载在press setup，逐层`.to(device,dtype)`在`score`内，
所以首次Prefill predictor分项含设备迁移／转换；费用没有删除，执行代码和选择策略未改，仅更新结果说明文本。

**Unknown：** 已成功创建窗口并启动流水线，不代表新的真实FA、Graph profiler、完整费用比较已经通过。
后续需取回完整退出状态、数值检查、JIT记录、轨迹一致性、计费分项及GPU状态再形成结论；
本轮仍是隔离后端服务费用测量，不升级为模型接管、在线生成时延或端到端回本。

**Verified（一次启动确认）：** 北京时间19:25:13启动；日志显示19:25:31完成small first_jit，
19:25:43完成4步validate，19:25:44进入130步validate。确认时GPU4仅见本轮PID2257264，显存约16,408MiB，
尚无总退出码。这里只登记阶段日志及进程确在运行，未完整取回审核小规模数值结果；启动后不反复轮询。

### 16.7 完整取回与功能验收（2026-11-26）

**Verified（本轮取回复核）：** 流水线于19:29:36完成，`run/exit_code=0`；九个阶段均有PASS摘要。
本地完整取回摘要、日志、状态采样及原始profiler trace，保存在
[`co_design_kvzap_live_comparison_algorithm_20261126_r1/received/`](../experiments/co_design_kvzap_live_comparison_algorithm_20261126_r1/received/)。
远端位置、GPU、输入及环境沿用§16.6；取回不包含Triton编译缓存，远端缓存未删除。
本次仅分析已有产物，没有运行新的模型、Benchmark、仿真或测试，没有修改执行代码／依赖。

原始证据入口：

- [阶段状态与退出记录](../experiments/co_design_kvzap_live_comparison_algorithm_20261126_r1/received/run/stages.tsv)。
- [192-token／4步验证](../experiments/co_design_kvzap_live_comparison_algorithm_20261126_r1/received/small/validate_4/summary.json)、
  [192-token／130步验证](../experiments/co_design_kvzap_live_comparison_algorithm_20261126_r1/received/small/validate_130/summary.json)、
  [4K／257步验证](../experiments/co_design_kvzap_live_comparison_algorithm_20261126_r1/received/formal/validate_257/summary.json)。
- [正式4轮bench](../experiments/co_design_kvzap_live_comparison_algorithm_20261126_r1/received/formal/bench/summary.json)、
  [独立2轮profile](../experiments/co_design_kvzap_live_comparison_algorithm_20261126_r1/received/formal/profile/summary.json)、
  [原始trace目录](../experiments/co_design_kvzap_live_comparison_algorithm_20261126_r1/received/formal/profile/traces/)。
- 本地同级`code/`及`run_remote.sh`保存本次运行源码和命令；源码解释以该快照为准。

**Verified（内容复核，不只读取PASS）：**

| 验证规模 | 真实Full／Sparse FA比较 | 初始K/V检查 | 每层post覆盖 |
|---|---:|---:|---|
| 192-token、B160、4步 | 24 | 6 | post0—4 |
| 192-token、B160、130步 | 780 | 6 | post0—130 |
| 4096-token、B257、257步 | 1542 | 6 | post0—257 |

共2346次实际FA结果均有限，初始／新增K/V精确对应原始记录，采用既定FP32参考及BF16误差门槛；
不是Full与Sparse应输出相同数值，而是各自与相同保留集合的独立参考比较。
正式层0／17／35的最大绝对误差分别为Full的0.0009766／0.015625／0.125，
Sparse的0.0019531／0.015625／0.0625；全部满足既定`e_fa <= 2 * e_pytorch`门槛，
没有临时加误差下限或数值回退。绝对误差随层输出尺度变化，不能统一描述为小于1e−3。

逐call复核Full长度为`4096+t`；Sparse U1只加入8条新记录，之后每次总记录数变化为
`8 - post(t-1).drop_count`。原始代码的逐head位置／KEEP检查通过，汇总结果与上述集合递推及终态一致。
正式257步覆盖每层前128个Decode出生位置的成熟与下一步消费，三层共3072条head身份链；
post129决定出生位置4096，U130才消费。终态为call257、post version515、closed，无虚构U258。
各阶段合同、同规模公共token前缀和正式各轮生成轨迹一致；小规模B160分别在4／130步停止。

所有context的未来KEEP表和未来输入登记均为0；每context一次构图、257次正式replay。
bench/profile没有逐步CPU选择oracle；Sparse初始化仍有一次选择回读，费用保留。
正式bench的15,480条服务记录、9,288条输入就绪等待，以及逐轮／层／call交替顺序均复核一致；
`wall = host_submit + host_end_wait`成立。九份摘要及小／正式共174份原始trace均可读，
设备活动汇总与对应原始trace一致；**汇总一致不等于profiler没有漏记**，见§16.9。

**适用范围：** 这是实时模型GPU输入上的双后端功能及隔离服务测量。原生Cache／Attention仍产生后续hidden state和token，
两候选输出尚未进入模型logits路径；Full使用同一原生模型轨迹的Q及独立保存的原始K/V，
不是另一条独立Full-KV模型生成轨迹。未验证模型接管、质量变化、跨stream或动态扩容。

### 16.8 普通计时：Attention节省尚未抵消当前交接费用

**Verified（formal/bench，4轮，同卡同输入）：** 下表为每层257步的完整隔离后端账，
含初始状态／Packing、首次Graph、step、post及finish；不含单列的native producer或共同模型准备。
两路径都执行整个Attention，且当前行适配对称。它不是整模型请求时延。

| 层 | Full四轮总费用（ms） | Sparse四轮总费用（ms） | Full／Sparse各自中位数（ms） |
|---|---|---|---|
| 0 | 64.982 / 54.402 / 50.332 / 54.997 | 565.594 / 66.165 / 60.901 / 55.775 | 54.700 / 63.533 |
| 17 | 50.391 / 50.280 / 49.772 / 50.054 | 58.920 / 58.385 / 58.381 / 58.350 | 50.167 / 58.383 |
| 35 | 50.627 / 50.524 / 50.066 / 50.310 | 70.262 / 55.736 / 56.683 / 65.498 | 50.417 / 61.091 |

三层共12组完整配对中Sparse均更慢；层0首轮大长尾原样保留，不用中位数隐藏首次使用账。
初始化本身（不含首步Graph）Full通常约0.20—0.42ms，层0首轮9.66ms；
Sparse通常约2.64—3.10ms，另有11.60／12.80／15.10／16.75ms样本。
profile中初始选择回读、页状态建立、位置／近期槽和context都有实际费用，
但插桩轮不能精确解释普通轮的某个长尾。

**Verified（首次Graph及JIT边界）：** 两规模各使用独立空cache完成first_jit，记录由0变8；
后续validate／bench／profile均为8→8，满足本入口的cache文件计数门槛。
然而正式bench首个Sparse context的Graph建立仍为497.083ms，其中warmup与三次restore为487.789ms，
capture为3.950ms；同层首轮Full建立7.050ms。其他层建立约1.5—2.0ms，
层0后续Full／Sparse也有约6ms样本。独立profile新进程首个Sparse建立479.557ms，
其中warmup469.960ms，说明该首次使用现象并非只有一个孤立样本。

**Unknown：** cache文件数不增长，不能证明没有进程内Triton初始化、缓存加载、运行时模块装载或其他首次使用费用。
profile首Sparse trace的整个kernel活动合计仅约83µs；记录到约4ms模块装载及部分CUDA API费用，
不足以解释约470ms的warmup范围。此次没有独立GC／Python加载分项，不能把它归因于旧Torch2.7的660ms GC，
也不能称为GPU真实执行了0.49秒或将其免计。**首编译缓存检查通过，所有冷启动费用已彻底隔离仍未证实。**

**Verified（普通bench的U2—257；每项为1024个窗口中位数，单位µs）：**

| 层 | Full step | Sparse step | Full post | Sparse post | Full step＋post | Sparse step＋post |
|---|---:|---:|---:|---:|---:|---:|
| 0 | 160.785 | 152.530 | 29.765 | 51.330 | 190.375 | 203.750 |
| 17 | 161.240 | 162.595 | 29.835 | 51.285 | 190.665 | 213.680 |
| 35 | 160.975 | 150.750 | 29.855 | 51.345 | 190.861 | 201.835 |

最后两列对同call的step与post先求和，再取中位数，未将两项中位数直接相加。
每轮配对均值差`Sparse−Full`分别为：层0约11.62—15.16µs，层17约21.04—23.21µs，
层35约10.43—18.40µs。即使不讨论首步初始化，本轮也没有观察到包含当前post的稳态费用优势。

普通step的Host提交中位数Full约126.7—126.9µs、Sparse约137.1—137.3µs；
末端等待Full约34µs、Sparse约13.7—25.8µs。Sparse完成设备工作后等待更少，却需要更多Host提交。
post的Host提交约23.3—23.5µs对45.1—45.2µs，末端等待均约6.2—6.4µs。
这与源码的额外GPU KEEP发布及消费槽复制相符；**Host提交包含框架／CUDA API费用，并非纯CPU计算时间**。
event同样含Host供给间隙，不能解释为GPU纯忙时，亦不能与wall相加。

原生producer另列：普通Decode每层中位数约405.8—409.9µs，未放进上表，也未强加给Full。
模型／tokenizer共同准备约4.768s，四轮press／predictor setup约58.7—67.5ms；
逐层首次Prefill predictor还包含lazy设备迁移／dtype转换。整轮影子运行约14.85—16.08s，
含原生36层模型、两个三层候选与计时器，不能除以257后称为候选TPOT。
输入就绪等待与工具准备保留在摘要中；正式bench四轮累计分别约417.09ms和0.472ms，
前者包含上游模型就绪等待，不重复计入某一候选后端。

### 16.9 分项证据：设备计算变少，交接和观察费用仍显著

**Verified（独立profile，实际Graph设备活动）：** 每层／路径取两轮call2／128／130／257，共8个选点，
Attention包括FA forward及combine，更新包括对应Graph内所有局部更新kernel。

| 层 | Full Attention（µs） | Sparse Attention（µs） | Full更新（µs） | Sparse更新（µs） |
|---|---:|---:|---:|---:|
| 0 | 32.064 | 13.985 | 4.448 | 4.000 |
| 17 | 32.496 | 24.529 | 4.464 | 3.968 |
| 35 | 31.824 | 12.287 | 4.528 | 4.032 |

上述24个Sparse稳态选点都记录了C的两个更新kernel及两个Attention kernel；Full为三个更新kernel和两个Attention kernel。
旧40+通用Tensor尾部重建没有重新出现，128行搬移仍为0。保留少的层0／35确实节省更多Attention设备时间，
但局部更新只有约4µs，当前总差距不能主要解释为KV搬运速度不够。

**Verified（源码与插桩Host诊断）：** 当前真实输入路径是
`strided当前K/V → 两次contiguous → 三次Q/K/V槽复制 → Sparse额外KEEP槽复制 → Graph replay`；
原生post后还有一次`logical_not(DROP, out=pending_KEEP)`及Host生命周期提交。
没有恢复CPU未来KEEP表或逐步CPU选择回读，但也没有保留旧A依赖未来来源地址表的单次供给kernel。
本轮与旧A+C的约几十微秒条件重放费用不是相同执行合同，不能把差异全解释为算法退化。

仅作为定位用途，未导出trace的profile稳态窗口中，当前行适配Host中位数约79—80µs，
ready检查约35—38µs，三次QKV staging约59µs，Sparse KEEP消费交接约30µs，Graph replay提交约28—29µs；
Sparse post的KEEP发布Host范围约51µs。**这些含`record_function`等诊断扰动：**
profile的step wall约274—301µs，明显高于普通bench的约151—163µs。
不能将上述分项拼成普通bench时间，不能将51µs直接称作KEEP kernel执行时间。

原生producer的profile分项Host中位数约为：setup78µs、predictor194—195µs、maturity82µs、
legacy mask维护131—132µs、ratio9µs，另有约39µs未归属Host提交范围；整体wall约548—550µs。
predictor／成熟化具有算法职责；累计fake-key mask／ratio服务于当前原生影子模型，
并未证明新存储后端必须保留它们。也不能直接扣掉这些费用后宣称完成在线总时延分析。

**Unknown（profiler覆盖缺口，不能当作零成本）：** 174份trace与摘要汇总一致，但正式30个Sparse post trace
仅6个观察到设备kernel，其余24个为missing；其中24个稳态post选点只有3个看到约2.016µs的logical_not。
代码每步都提交该操作，缺失样本不能按0计算平均。Full post仅有Host工作，其无设备活动符合代码。
稳态step预期两次当前行copy kernel、Full三次／Sparse四次槽D2D；部分trace只看到0／1个copy kernel，
各路径每层末选点还各少记录一次D2D。Graph内更新及Attention在这些选点完整，
但整个服务窗口的设备活动总和不完整，不能用于精确的全部GPU费用或带宽／能量预算。
日志有profiler周期清理提示；现有证据不足以确定其与漏记的因果关系。未通过修改profiler或重跑来掩盖该限制。

### 16.10 容量、资源状态与比较边界

**Verified（逻辑分配账，非私有峰值测量）：** 正式四轮终态相同，Full每head4353条；
Sparse保留率包含当前保护窗口，各层分配受P256及容量B影响。

| 层 | Full KV池（MiB） | Sparse KV池（MiB） | 池减少 | Sparse live记录／Full记录 | Sparse GPU元数据（字节） |
|---|---:|---:|---:|---:|---:|
| 0 | 17.004 | 2.750 | 83.83% | 2610 / 34824（7.49%） | 53608 |
| 17 | 17.004 | 10.750 | 36.78% | 20238 / 34824（58.12%） | 184968 |
| 35 | 17.004 | 2.125 | 87.50% | 1569 / 34824（4.51%） | 43272 |

两边每层均记录257步新KV写入1,052,672字节；每边当前K/V连续化累计同为1,052,672字节，
QKV槽复制累计3,158,016字节。Sparse仅有8字节pending KEEP及当前消费槽，未来决定表为0；
逻辑交接账2,056字节包含首步8字节sentinel，其余256步消费前驱GPU决定。
这些是代码逻辑payload，不是实测HBM读写；各内存类别也不能直接相加冒充allocator峰值。

**Verified（资源采样）：** 正式bench阶段GPU4最多观察到本轮一个compute PID2260671，profile为PID2261752，
未见同卡并发compute任务。阶段采样含加载／卸载，SM频率210—1410MHz，中位1410MHz，显存频率1215MHz；
正式bench整进程显存最高17,454MiB，profile最高17,531MiB。Host一分钟load在bench约19.52—46.53，
profile约12.53—19.52；没有固定CPU核或锁GPU频率，不能声称无Host干扰。
1秒GPU、2秒进程采样不能排除采样间隙活动，不能将某个长尾精确归因于资源争用。
两候选及原生模型共存，这些整进程显存数字不代表任何一个候选的独立峰值。

**Verified／Unknown（公平性）：** 同轮同卡、相同当前Q/K/V、相同Consumer、配对交替、初始与交接完整计费、
独立数值门槛和保留全部长尾，使当前两种**隔离后端服务实现**可以比较。
每窗末端同步、Host包装、观察回调和初始读取仍有实际费用，因此这些数据不是最优GPU基线下界。
三层四轮也不构成全模型、全层或多请求统计；未测私有显存峰值、真实在线TPOT、跨stream并发或系统能量。

### 16.11 本轮验收结论与研究含义

| 项目 | 状态 | 本轮结论 |
|---|---|---|
| 实时Q/K/V及原生GPU成熟决定交接 | Verified | 同stream、不使用未来表，当前输入及前驱post语义通过 |
| 新Full／Sparse实际Attention正确性 | Verified | 2346次同集合参考检查，包含保护窗口跨越与终态 |
| 配对后端服务费用 | Verified | 4K／257步三层4轮完成，Sparse完整及step＋post稳态均未胜出 |
| 设备Attention与C局部更新 | Verified | Attention显著减少；更新约4µs，未恢复尾部搬移 |
| JIT／首次使用完全隔离 | 部分Verified／Unknown | 独立cache及8→8检查通过；首进程warmup约0.49秒尚未完整归因 |
| 完整GPU分项 | 部分Verified／Unknown | Graph活动可用，短copy／KEEP活动漏记，不能给完整设备账 |
| KV池容量 | Verified | 本轮逻辑池减少约37%—88%；独立峰值尚未测 |
| 在线模型接管及端到端加速 | Unknown | 仍为影子后端，未形成该证据 |

**研究判断（Proposed，基于上述结果）：** 本轮的推进是把“未来数据已准备好”的条件重放换成真实GPU生产者，
确认后端可以正确接收当前输入／决定，并把交接成本显式测出来。它没有证明Sparse整体更快，
也没有否定稀疏Attention的设备收益：层0／35实际Attention分别少约18／20µs，但当前Host提交、
KEEP发布及消费和输入槽适配消耗了这个余量。应继续区分算法必要依赖、当前安全包装与观察工具成本，
不能把这些费用全部归为软件不可避免或直接归为专用引擎可节省的预算。

若后续推进，优先问题是当前生产者缓冲区、KEEP表示与Consumer固定槽如何在保持前驱生效边界下交接，
以及哪些检查能初始化保证、哪些依赖每步确实必须执行。Full应获得相同通用供给／提交改进，
GPU生产／发布／排空不得漏计。是否值得改写发布或融合供给，需要另行限定范围；本轮不自动实施。
当前每步包含post的平均增量已为正，仅延长输出只能摊薄初始化，不能据此保证最终回本；
更长上下文下Attention差额如何增长仍Unknown，须由对应输入和完整合同的后续证据回答。

## 17. 当前GPU输入的A供给融合迁移（2026-11-26）

### 17.1 本轮范围与实现

**Verified（源码与用户授权）：** 在§16审查后，为真实GPU生产者增加可选`--fused-supply`，
Full与Sparse同时使用；默认staged控制路径保留，§16运行快照及结果不覆盖。
不重新引入未来KEEP表或QKV来源登记，不改变KVzap选择、W128／post生效边界、C布局／更新kernel、Consumer或依赖环境。
本轮只做代码与小规模正确性验证，不运行bench／profile，不推导性能或回本。

| 文件 | 改动 |
|---|---|
| [sparse_kv_live_triton.py](../../kvpress/research/sparse_kv_live_triton.py) | 新增一次当前QKV／前驱DROP融合供给kernel，支持各Tensor的head／channel stride |
| [sparse_kv_live.py](../../kvpress/research/sparse_kv_live.py) | 可选fused执行和原生DROP借用；默认控制保留；两路径共享供给检查／提交实现 |
| [run_kvzap_live_comparison.py](../../tools/run_kvzap_live_comparison.py) | 新增`--fused-supply`，传给两路径；新合同区别于旧staged proof |
| `tests/test_sparse_kv_live.py`、`tests/test_kvzap_live_comparison.py` | 扩展现有正确性、动态stride、生命周期、边界和proof检查 |

**Verified（代码）：** 每步路径为：

```text
本步GPU Q/K/V（允许strided视图）＋上一post的GPU DROP
  → 一个Triton供给kernel：直接写Q/K/V固定槽，Sparse同时将DROP反相写KEEP消费槽
  → 已有Full／C Graph：更新 → 长度发布 → 原FlashAttention
当前原生post：仅持有本次DROP引用及登记边界，供下一步消费
```

K/V不再先生成连续临时Tensor；QKV三次独立`copy_`与Sparse KEEP槽`copy_`由一次供给替代。
Sparse post不再单独执行`logical_not`或写pending KEEP，极性转换融合到下一次fill。
仍写QKV共12KiB／步，Sparse另写8B KEEP，仍进行当前源生命周期登记，不是零复制。
源地址／stride直接作为当前kernel参数，不新增每步指针表上传；stride不作为值特化参数，避免随Cache长度逐步生成新特化。

**迁移边界：** 这是**一次供给kernel＋一次既有Graph，两次Host提交**。
旧A读取预登记不可变来源，才能把fill也捕获在Graph中；本轮真实来源地址每步可能变化，
尚未建立生产者直接写固定入口的合同，不能声称已恢复旧A的单次Graph或旧性能收益。
本轮迁移的是融合当前供给及减少独立提交的机制，未新增GPU常驻调度或改写模型生产者。

### 17.2 决定借用、首次输入与安全交接

**Verified（代码合同）：** 原生`DMSPress`的threshold比较生成本次GPU bool DROP，随后没有对它原地改写。
新post持有该Tensor的强引用，不复制或回读；**发布后必须保持不变，直到下一次供给在owner stream读取完毕**。
同stream排队保证先读后覆写，`record_stream`保护临时源的分配器生命周期，不能防止调用者原地修改或代替跨stream依赖。
该合同适配当前原生生产者，不自动泛化到任意反复覆写同一buffer的生产者。

U1通过GPU position判断没有前驱Decode决定，mask掉占位DROP读取并写全KEEP；U2起只读取post(t−1)。
融合供给先执行，首次Graph预热／capture再读取已填好的合法U1槽；继续沿用原状态快照和恢复。
供给提交后释放运行时对已消费DROP的引用，原Tensor存储由同stream／分配器记录保护。
`state.keep_cuda`仍表示最近一次实际消费的决定，因此既有inspection及最后DROP记账不被新post提前覆盖。
terminal post仅被保留，不生成N+1；N=0既不供给也不构图。finish保留原排空语义。

Full与Sparse执行同一套当前QKV规格、别名及owner检查；合并了Live／父类重复的execute检查，
保留call、容量、前驱发布、成熟位置和源生命周期要求。初始Packing及一次选择回读维持原样。
没有删除原生模型的mask维护或计时器同步，没有接管模型输出。

**Verified（记录与防混用）：** 新模式合同包含
`input_supply=current_qkv_fused_with_borrowed_predecessor_drop_v1`；旧staged proof不能证明新模式通过，反之亦然。
accounting单列融合供给次数、无独立输入copy提交／KEEP发布kernel，以及当前借用DROP payload。
这些是代码逻辑操作／payload账，不冒充profile计数、HBM流量或显存峰值。
测量入口可识别新模式，但本轮只调用`validate`；首编译隔离和性能证据仍待后续授权。

### 17.3 本地验证及真实FA小规模运行

**Verified（本地实际执行）：** 沿用已有环境，联合93项检查通过：

```bash
.venv/bin/python -m pytest -q \
  tests/test_sparse_kv_live.py tests/test_kvzap_live_comparison.py \
  tests/test_sparse_kv_slot_reuse.py tests/test_sparse_kv_registered.py \
  tests/test_sparse_kv_streaming.py tests/test_dms_device_observer.py \
  tests/presses/test_dms_trace.py tests/test_sparse_kv_software.py
```

覆盖新旧模式、Full／Sparse、eager／Graph、0／4／130步及N<B；使用实际GPU Triton和Graph，Attention为确定性reader stub。
新增检查包括变化的Q/K/V head／channel stride及storage offset、strided DROP、强引用直到消费与消费后释放、
post不提前覆盖已消费KEEP、错stream／别名／前驱拒绝，以及非校验路径无CPU选择回读。
保留独立数值／K/V身份／fake-key污染检查。语法、CLI帮助和diff检查通过；
C、Streaming、旧A及原生DMS／KVzap相关文件与§16运行快照比较一致。
本地Torch2.11.0+cu130、Triton3.6.0，无FlashAttention，未安装依赖；reader stub不能升级为真实FA验证。

**Verified（启动）：** 同时检查algorithm与algorithm_new后，前者GPU4／5／7空闲，后者各卡有驻留进程。
选择algorithm同一GPU4，UUID `GPU-607c36f4-adec-9aa7-4d7e-76350597f445`，继续使用原项目`.venv`。
独立窗口`kvzap:live-fused-check-1126-gpu4`（@174／%177）；启动前及各阶段前检查GPU空闲。
远端根为项目`analysis/experiments/phase2/20261126_live_fused_validation_r1/`，
本地代码／脚本在[`co_design_kvzap_live_fused_validation_algorithm_20261126_r1/`](../experiments/co_design_kvzap_live_fused_validation_algorithm_20261126_r1/)。
复用原请求／官方predictor／Qwen3-8B权重，192-token、B160、层0／17／35，依次验证staged与fused的4／130步。
流水线仅包含四个`validate`，失败即停；没有first_jit计时、bench、profile或长输出实验。
20:06:59启动staged_4；20:07:12阶段PASS并开始staged_130。完整结果须取回复核后登记，不以启动代替验收。

### 17.4 真实模型／FA验收结果与停止点

**Verified（完成及内容复核）：** 流水线于20:08:17结束、退出0，四个阶段全部完成。
结果已取回同一本地根的`received/`；原始依据为
[staged_4](../experiments/co_design_kvzap_live_fused_validation_algorithm_20261126_r1/received/staged_4/summary.json)、
[staged_130](../experiments/co_design_kvzap_live_fused_validation_algorithm_20261126_r1/received/staged_130/summary.json)、
[fused_4](../experiments/co_design_kvzap_live_fused_validation_algorithm_20261126_r1/received/fused_4/summary.json)、
[fused_130](../experiments/co_design_kvzap_live_fused_validation_algorithm_20261126_r1/received/fused_130/summary.json)，
以及[运行日志与环境记录](../experiments/co_design_kvzap_live_fused_validation_algorithm_20261126_r1/received/run/)。
实际环境保持Python3.12.12、Torch2.10.0+cu128、Triton3.6.0、FA2.8.3.post1、Transformers5.0.0；没有安装或升级依赖。

| 模式 | 4步实际FA比较 | 130步实际FA比较 | 结果 |
|---|---:|---:|---|
| staged Full／Sparse控制 | 24 | 780 | 通过 |
| fused Full／Sparse候选 | 24 | 780 | 通过 |

合计1608次，其中新融合路径804次；24项初始K/V检查通过。
逐call检查有限输出、精确K/V、原BF16参考门槛、路径覆盖、长度及post版本；
Full每head长度为192+t，Sparse U1只新增、之后记录数变化为`8−前驱post.drop_count`。
新路径130步覆盖post129决定出生位置192、U130才消费的三层24条head身份链。
各context最终closed、版本2N+1，无未来KEEP表／输入登记；只建立一次Graph、执行N次replay。

**Verified（同输入新旧一致）：** 去除供给模式标记后，两模式模型／输入／环境合同相同。
同N的新旧token、初始选择记录、全部post记录、每步FA误差记录及最终Full／Sparse cache state逐项相同；
4步token也与130步公共前缀相同。新路径当前K/V中间连续化payload为0，
每步供给kernel一次、独立输入copy提交及KEEP发布kernel逻辑计数均为0；QKV真实填槽payload仍为N×12KiB。
终态Sparse仅借用最后post的8B DROP，没有消费它；消费KEEP仍对应最后实际更新。

**验收结论：** 当前输入的融合供给与GPU DROP借用合同在以上范围内通过；
KVzap选择及延迟生效、C状态组织、Attention数值和默认控制均保持一致。
本轮四份摘要`service_rows`及`source_ready_waits`均为空，运行仅为`validate`，
没有执行bench／profile或分析Graph建立时间来宣称加速。编译是功能运行的一部分，没有取得新的首编译隔离性能证据。

**Unknown／停止点：** 更长上下文／输出、真实服务wall、显存峰值、回本、跨stream、生产者固定出口及单次Graph供给均未验证。
原生Cache仍驱动模型轨迹，候选没有接管logits；本次不继续优化、启动性能或更改硬件方向。
后续若获授权测量，应让Full／Sparse使用同一供给模式，保留当前staged控制，完整计入当前源登记、融合供给、
真实producer、post、初始化／构图及排空；不可直接套用旧A的单次Graph性能或§16的旧分项时长。

## 18. 融合供给与staged四路径同轮计时（2026-11-26，已完整复核）

§18.1—18.3保留实现与启动时记录；完整结果和当前结论见§18.4—18.9。

### 18.1 授权、四路径入口与不变范围

**Verified（授权与代码）：** 用户在§17验收后授权4K／257步性能对照，先正确性后计时，暂不继续优化。
本次仅扩展`tools/run_kvzap_live_comparison.py`的测量组织及对应测试；
所有`sparse_kv*.py`运行时／供给／C kernel，以及原生DMS／KVzap代码与§17验收快照相同。
未修改选择、post生效边界、保护窗口、C布局、Consumer、固定输入接口或依赖环境。

新增`--compare-supply`，同一次模型运行建立四个独立context：

| 路径 | 保存方式 | 当前供给 |
|---|---|---|
| staged_full | Full | 原连续化与逐项QKV copy |
| staged_sparse | C Sparse | 原QKV copy、pending KEEP发布与消费copy |
| fused_full | Full | 单次当前QKV融合供给kernel＋原Graph |
| fused_sparse | C Sparse | 单次当前QKV／前驱DROP融合供给kernel＋原Graph |

四条路径接收同一当前Q/K/V，两个Sparse接收同一原生post决定；没有未来输入登记或KEEP表。
复用§16的原请求、官方predictor及Qwen3-8B，重新实时运行模型，使用相同4096-token前缀及257步边界，
不是改回旧保存QKV重放。B257，层0／17／35，threshold−4、W128不变。
两个Sparse分别维护校验用的previous positions；Full独立保留原始K/V，不从fake-key历史重建参考。
新合同明确四路及供给映射，旧两路proof不能代替四路验证。

### 18.2 顺序、完整计费与解释边界

**Verified（已编码合同）：** 初始化、step、post、finish均按四路Williams顺序执行，
以`round+layer+call`选择轮换行；四组内每条路径占据每个位置一次，每个有向相邻组合出现一次。
普通bench共8组，每组单独Python进程、内部四路同轨迹，使用`--rounds 1 --round-offset 0…7`；
profile另4组独立进程，offset0…3，选点0／1／2／128／130／257。
独立进程与顺序轮换用于避免首次context库加载总落在固定供给路径；不删除、均摊或抵扣任何冷启动样本。
同组仍共享模型／运行时环境，各费用的来源范围须在结果复核时分别解释。

主结论使用普通bench，profile分项及实际设备trace单列，不能拼接成无扰动wall。
每路径保留初始Packing／状态、首次Graph、当前供给、KEEP发布或借用、执行及排空；
每服务窗口保留event／wall、Host提交与末端等待，嵌套details不重复相加。
原生producer每层只执行一次，单列；当前输入ready等待也在四路之前一次记录，不强塞给第一条路径或重复计费。
fused post没有独立GPU操作，但其Host借用／边界提交仍计费。
模型／tokenizer、press／predictor准备及计时工具准备保留，整轮影子wall不作为候选TPOT。

**Unknown（不提前升级）：** 独立first_jit与cache记录仍不能证明进程内所有首次加载已隔离；
沿用完整冷启动计费。既有profiler短copy／KEEP活动漏记风险仍保留；Full及fused post无GPU活动符合源码，
staged Sparse post无活动则不能按零执行费用解释。四context共存的整进程显存不是单路径私有峰值。
本轮仍为带同步的隔离后端服务比较，未接管模型，也不直接证明在线TPOT、端到端回本或专用硬件收益。

### 18.3 本地检查、远程启动与结果位置

**Verified（本地）：** `tests/test_kvzap_live_comparison.py`的17项检查通过，
包含真实Triton／Graph配合reader stub的四路4／130步、独立Full历史、无选择回读、数值／身份／终态、
四路阶段顺序及proof完整性；CLI帮助、语法和diff检查通过。未增加性能测试断言。

**Verified（启动）：** 启动前检查algorithm与algorithm_new：algorithm GPU4／5／7空闲，另一台各卡有驻留任务。
选择algorithm GPU4，A100-SXM4-40GB，UUID `GPU-607c36f4-adec-9aa7-4d7e-76350597f445`；
复用项目原`.venv`，原模型／predictor／请求文件检查可读。统一窗口
`kvzap:live-four-perf-1126-gpu4`（@175／%178），未覆盖旧窗口或数据。

- 远端：`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261126_live_four_path_r1/`。
- 本地源码快照与脚本：[co_design_kvzap_live_four_path_algorithm_20261126_r1](../experiments/co_design_kvzap_live_four_path_algorithm_20261126_r1/)。
- 输出：`first_jit/`、`validate_4/`、`validate_257/`、`bench_g0…g7/`、`profile_g0…g3/`。
- 状态／日志：`run/current_stage`、`run/stages.tsv`、各阶段log及最终`run/exit_code`。

流水线顺序为独立first_jit→四路4步验证→四路257步完整验证→8组普通计时→4组诊断；失败即停。
完整257步验证应覆盖三层四路径共3084次实际FA结果及12项初始K/V检查。
GPU状态1秒、进程及Host load2秒采样；各阶段开始前检查固定GPU空闲，不锁频或改变环境。
当前仅确认窗口及流水线启动，真实四路校验和计时结果待完成后取回复核；不将启动登记当作通过。

**Verified（一次启动确认，非完整结果验收）：** 日志记录20:20:25开始first_jit、20:20:39阶段PASS；
20:20:52完成4步验证，20:21:58完成257步验证，20:21:59进入普通计时、20:22:25首组bench阶段PASS。
实际环境为Python3.12.12、Torch2.10.0+cu128、Triton3.6.0、FA2.8.3.post1、Transformers5.0.0，
Torch原配置`force_cudagraph_gc=False`未改。上述为阶段日志确认，尚未取回数值及计时摘要作完整复核，
未出现最终退出码；其余阶段仍由已启动脚本顺序执行。启动确认后不反复轮询或重复启动。

### 18.4 完整取回与正确性复核

**Verified（本次完成与内容复核）：** `run/stages.tsv`记录20:25:33完成8组bench，20:27:37完成4组profile并`END 0`，
`run/exit_code`为0。结果已完整取回原本地实验根的
[`received/`](../experiments/co_design_kvzap_live_four_path_algorithm_20261126_r1/received/)；
保留原运行源码快照、日志、环境、GPU／Host采样及原始trace，没有覆盖此前任何结果。
关键入口：
[4步验证](../experiments/co_design_kvzap_live_four_path_algorithm_20261126_r1/received/validate_4/summary.json)、
[257步验证](../experiments/co_design_kvzap_live_four_path_algorithm_20261126_r1/received/validate_257/summary.json)、
[bench_g0](../experiments/co_design_kvzap_live_four_path_algorithm_20261126_r1/received/bench_g0/summary.json)、
[profile_g0](../experiments/co_design_kvzap_live_four_path_algorithm_20261126_r1/received/profile_g0/summary.json)、
[阶段与资源日志](../experiments/co_design_kvzap_live_four_path_algorithm_20261126_r1/received/run/)。其余组位于同根。

- 15份摘要均PASS且无失败记录；4步／257步分别48／3084次实际FA比较，共3132次，另24项初始K/V检查通过。
- 检查实际当前Q/K/V、精确K/V身份、原数值门槛、各head长度递推、`post(t)→U(t+1)`延迟生效及终态排空。
  staged与fused同类路径的逐步数值诊断及最终cache state逐项一致；所有阶段合同及公共生成token前缀一致。
- N257各context均closed、post版本515、一个Graph／257次replay。最终post保留而未提前消费，无未来KEEP表或QKV来源登记。
- 8组bench和4组profile各6966条服务记录、2322条ready等待；逐阶段四路Williams顺序、分项汇总及
  `wall=host_submit+host_end_wait`重算一致。独立first_jit后缓存条目0→12，此后各阶段12→12。

上述最后一项证明文件缓存门槛通过，**不证明新进程的全部首次执行费用已消失**。本轮恰好观察到显著首次使用费用，见§18.6。

### 18.5 融合供给改善了什么：普通计时

**Verified（普通bench）：** 表中稳态为每组U2…U257的`step+post`算术平均，再取8组中位数，单位µs／层／步。
U1只从稳态表中分列，仍全额进入§18.6总账；其余长尾没有删除。这是隔离后端服务时间，不是整个模型生成一个token的时间。

| 层 | staged Full | fused Full | staged Sparse | fused Sparse | fused Sparse／Full配对变化 |
|---|---:|---:|---:|---:|---:|
| 0 | 183.12 | 158.75 | 196.09 | 149.13 | −5.90%，8/8组更快 |
| 17 | 184.27 | 163.32 | 205.93 | 166.96 | +2.58%，1/8组更快 |
| 35 | 183.02 | 159.51 | 195.58 | 149.23 | −7.01%，7/8组更快 |

相对各自staged，Full三层配对改善13.12%／11.99%／12.87%，Sparse改善23.80%／19.46%／23.69%，
两类各24/24个层×组稳态平均均改善。百分比取组内配对比值的中位数，不用两列中位数相除替代。

**Verified（源码＋分项）：** Full取消K/V先连续化与QKV逐项copy提交，改为一次当前GPU供给；
Sparse还把前驱DROP反相、KEEP消费合进同一供给kernel，post只借用GPU DROP并登记边界。
供给仍写当前QKV、仍做源生命周期与状态检查，之后仍由Host另提交Graph；不是零复制或单次Graph。
运行代码依据为快照中的`sparse_kv_live.py::_current_rows/_execute_fused/publish_post`和`sparse_kv_live_triton.py`。

普通bench稳态窗口的全样本中位数如下，单位µs；step与post分别统计，不能用中位数之和代替上表的逐步平均：

| 路径 | 层0 step／post | 层17 step／post | 层35 step／post |
|---|---:|---:|---:|
| staged Full | 158.11／22.90 | 157.99／22.99 | 157.99／22.94 |
| fused Full | 133.91／23.80 | 134.33／23.83 | 134.35／23.84 |
| staged Sparse | 148.08／44.24 | 157.38／44.56 | 146.47／44.38 |
| fused Sparse | 118.46／26.60 | 128.50／26.83 | 117.42／26.79 |

Full主要省在step；Sparse同时省step及post。Full post基本未改善，符合本次修改范围。
融合后Full step的Host提交约96.9—97.7µs、末端等待约35.96—37.10µs；
Sparse约100.1—101.0µs、16.94—28.06µs。Sparse post的Host仍约20.2—20.4µs，Full约17.3—17.4µs。
这些包含Python／框架与计时边界，不能把Host提交全部视为CPU有效工作或专用硬件可删除预算。
配对event区间仍记录：fused Full step约122.88—123.90µs，Sparse约106.50—117.76µs；
event与wall重叠且可能包含供给空隙，不能相加，也不能把event直接称作GPU忙时。

### 18.6 初始化、首次执行与257步完整后端账

**Verified（不删冷样本）：** 每组总账为该路径initialize＋全部257次step＋post＋finish，
首次Graph已经包含在U1 step中，不能再加一次。下面取8组全部样本算术平均，单位ms。
每4组形成一次完整顺序轮换，每条路径恰好占据首位一次；8组均保留，没有抵扣共享冷启动。

| 层 | staged Full | staged Sparse | fused Full | fused Sparse | fused Sparse相对同轮fused Full |
|---|---:|---:|---:|---:|---:|
| 0 | 171.948 | 194.457 | 169.292 | 181.363 | +7.13% |
| 17 | 49.627 | 60.719 | 44.588 | 50.410 | +13.06% |
| 35 | 49.028 | 56.210 | 42.927 | 43.398 | +1.10% |

这些均值是**本实验平衡轮换的统计量**，不是某一路独立部署的冷请求时延。
尤其层0共享首次执行费用落在哪一路，受顺序影响：

| bench组 | 层0 U1首个路径 | U1 wall范围 | 主要落点 |
|---|---|---:|---|
| 0／4 | staged Sparse | 491.45—496.00ms | Graph预热／首次执行 |
| 1／5 | fused Full | 482.72—482.83ms | Graph外供给，Graph本身约17.8—17.9ms |
| 2／6 | fused Sparse | 483.25—486.62ms | Graph外供给，Graph本身约19.0—19.3ms |
| 3／7 | staged Full | 477.45—477.49ms | Graph预热／首次执行 |

**本轮修正了§16的归因限制：大额首次使用费用并非Sparse专有，也不能全称作Graph构建。**
诊断profile同样显示：先执行staged时约471—494ms落在warmup；先执行fused时约472—485ms落在外置supply。
对应首步trace累计kernel＋copy只有约0.156—0.340ms，capture约3.85—3.89ms；
大量Host／框架冷准备未被trace进一步解释。Triton首次运行初始化是可能来源，**Unknown：尚未完整归因，不能据此直接扣除**。

普通初始化本身也完整保留。下表为中位数[最小,最大]，单位ms：

| 层 | staged Full | fused Full | staged Sparse | fused Sparse |
|---|---:|---:|---:|---:|
| 0 | 1.798 [0.173,9.622] | 2.380 [0.167,10.930] | 17.431 [12.067,22.811] | 19.180 [11.609,24.896] |
| 17 | 0.182 [0.159,0.267] | 0.199 [0.163,0.387] | 2.665 [2.320,16.229] | 2.795 [2.443,11.869] |
| 35 | 0.187 [0.160,0.377] | 0.204 [0.154,0.276] | 2.612 [2.254,9.155] | 2.588 [2.219,3.090] |

本轮未优化初始化；Sparse仍有一次选择回读、初始Packing和状态建立。插桩下层17／35的选择回读约0.51—0.56ms，
`initial_paged_state`包围段约3.42—3.82ms（含内层分项）；它们不是普通bench的无扰动拆账，不能重复相加。
层17／35普通首次Graph各路径中位约1.50—1.74ms，全部纳入上述总账。

**回本判断：** fused Sparse／Full在两次完整4组轮换中的总费用差分别为：
层0 +6.19%／+8.07%，层17 +20.59%／+5.69%，层35 +2.85%／−0.64%。
层35总账中位Sparse42.514ms、Full42.886ms，5/8组Sparse更快；但全样本平均仍慢1.10%，不能称稳定回本。
该层g0/U118 step为7.198ms，其中Host提交7.183ms、末端等待14.4µs；保留该长尾而未删除。
层17还有g1/U13 step 5.632ms、其中Host提交5.606ms；尚不能将这些长尾归为算法必然成本或某个外部进程。
层0的单组胜负强烈受首位冷启动分配影响，不能用其中2/8组胜出宣称回本。
**结论是稳定减少了供给费用，但257步完整后端账尚未稳定超过对称改进的Full。**

### 18.7 设备执行、原生producer及尚未闭合的费用

**Verified（独立profile）：** 每层每路径4组×4个稳态trace选点U2／128／130／257，共16样本。
实际Graph中Attention与更新活动中位数如下，单位µs，不能拼接为普通bench wall：

| 层 | fused Full Attention | fused Sparse Attention | Full更新 | Sparse更新 |
|---|---:|---:|---:|---:|
| 0 | 31.744 | 13.728 | 4.544 | 4.080 |
| 17 | 29.984 | 22.576 | 4.528 | 3.968 |
| 35 | 31.600 | 12.192 | 4.576 | 4.000 |

staged的Attention活动与对应fused同量级；本轮改善来自供给和交接，不是Attention换了实现。
层17保留更多KV，Attention节省约7.4µs，小于另两层约18—19µs，因此更难覆盖Sparse剩余管理费用。
Graph中Full为3个更新＋2个Attention kernel，Sparse为2个更新＋2个Attention kernel，融合供给另在Graph外。
目前不能再用“40多个重建kernel”解释新路径，也不能把差额主要归为约4µs的局部更新。

带`record_function`的普通插桩稳态Host中位数：staged当前行整理约74µs、QKV填槽约59µs，
Sparse另有KEEP交接约30µs；fused供给Full约79µs、Sparse约84µs。
Sparse post的KEEP发布约44µs变为借用约18µs；ready检查约35—38µs、Graph replay Host约27—30µs仍在。
插桩有明显扰动，这些仅用于源码职责归因，不作为可消除时间或与§18.5相减。

**Unknown（trace覆盖）：** 外置fill仅Full 12/48、Sparse 13/48个稳态选点被记录，已观察的设备中位2.288／2.816µs；
staged Sparse post的logical_not仅12/48，已观察中位2.016µs。Graph内更新和Attention覆盖完整。
未记录到的外置短操作不能按0计；fused Sparse／Full post按源码无GPU操作，不与上述漏记混为一谈。

**Verified（单列而非免账）：** 原生producer每层只执行一次，8组总费用中位为层0／17／35的
188.067／109.540／126.859ms，稳态producer窗口中位411.36／408.62／408.05µs。
它包含预测、成熟决定及原生mask／ratio维护；初次还含懒加载／dtype与device准备。
这部分没有塞给Full或给两个Sparse重复计费，也没有包含在§18.6的后端表。
若讨论部署Sparse相对Full的完整模型收益，不能省略预测和真正必要的前端费用；
同时不能直接把支持影子模型的全部legacy mask／ratio开销当成新后端必需成本。
**Unknown：最低在线producer费用、接管模型后的TPOT及整请求回本仍未测得。**

整轮model／tokenizer准备中位约4.761s，press／predictor准备约62.37ms，均原样留在摘要。
共同输入ready等待另记，普通稳态`current_qkv_ready`中位5.43µs、`native_post_ready`3.72µs、
`native_producer_input_ready`37.25µs，不强塞给四路中的首路，也不重复算四次。
嵌套分项、event、Host、整轮影子wall互相重叠；未将它们直接相加冒充某一路在线总时延。

### 18.8 公平性、资源与显存边界

**Verified（当前隔离服务合同内可比）：** 同一卡、同输入实时轨迹、相同选择和生效边界、独立四路state，
Full／Sparse都得到融合供给改进；计时包含当前供给、KEEP发布或借用、初始化、首次Graph和排空。
四路各占据首位两次，源ready和原生producer单列，普通计时与profile分开。
依据为执行快照`run_kvzap_live_comparison.py::arm_order/ServiceRecorder/LivePair`及全部原始记录。
没有用旧§16不同轮数据充当本轮staged控制，也没有只给Sparse应用优化。

GPU采样未发现同卡并发PID；普通计时215个1秒样本峰17595MiB，温度39—54℃，
SM时钟中位1410MHz，范围210—1410MHz包含加载与空闲。Host load1中位9.26、范围7.32—17.76；
1—2秒采样不能排除短扰动，不能称CPU严格隔离，也没有证据将本次差距归为显存不足。

终态预留KV池Full各层17.0039MiB，Sparse为2.750／10.750／2.125MiB，新旧供给模式完全相同。
融合取消每层257步约1.004MiB累计K/V中间连续化payload，QKV填槽仍累计3.012MiB；
这些是逻辑数据量，非实测HBM字节。模型和四个context同时驻留，**17595MiB不是任一候选的私有峰值**，
本轮不能据此声称融合降低了多少峰值显存。

**Unknown／限制：** 同进程共享库、allocator、设备缓存和首用准备；逐服务同步影响正常重叠与提交节奏；
三个抽样层不能代表全模型各层合计；同一原生稀疏模型轨迹上的Full后端也不是独立Full模型生成。
所以“比较公平”限于上述隔离后端合同，不能升级为独立部署冷启动、完整在线TPOT或系统能耗公平对比。

### 18.9 本轮验收结论与停止点

**Verified：** 四路同输入正确性与计费复核通过；融合当前QKV供给及GPU DROP借用在当前4K／257步范围内
稳定降低各自staged的稳态费用，成熟KEEP／DROP及延迟生效不变，无未来表。
低保留层已有后端稳态优势，初始Packing、每步交接和真实长尾仍妨碍257步稳定回本；原生前端费用另有证据且未被隐藏。
大额首次执行费用现在有跨四路轮换的证据，不能再归为Sparse独有的Graph开销。

**Unknown：** 完整冷准备的内部归因、严格独占环境下的长尾、独立单路峰值、在线前端最低费用、
固定生产者出口／单次Graph、跨stream、接管模型及更长输出的稳定收益均未由本轮解决。
本次仅下载、解析与复核既有结果，更新本报告和总览；没有修改执行代码、依赖环境，未运行新实验或继续优化。
后续是否调整固定入口与提交方式由用户讨论后决定，不因本轮存在局部收益而自动推进。

### 18.10 固定生产者出口、单次Graph与长输出摊销讨论

**Verified（源码审查）：** 当前消费端Q/K/V槽已在`SlotReuseExecution`／`StreamingKVExecution`构造时固定。
未固定的是每步生产者传来的QKV／DROP地址和stride。`sparse_kv_live.py::_execute_fused`仍逐步做规格、别名、
owner与前驱检查，登记临时源的`record_stream`，单独launch融合fill，再提交Graph；post借用动态DROP并提交版本。
因此再增加一层固定buffer并复制进去，并不自动减少当前两次Host提交，还可能新增复制。

**Proposed（有界候选，未实现）：** 研究真实GPU生产者能否提供稳定出口，使供给与原更新／Attention由一次Graph消费。
可能减少一次独立发射、动态参数包装、逐Tensor借用／释放及可在绑定时保证的静态检查。
KEEP可研究让原比较结果直接写固定GPU DROP槽；同stream保证先消费`post(t−1)`再发布`post(t)`。
QKV应确认能否在RoPE后、原生Cache拼接前取得稳定生产出口；额外copy、producer填槽、地址上传或图节点更新仍须计费。
不重新引入未来KEEP表／来源登记，不因固定buffer而省略当前步、容量、前驱生效和旧Reader排空义务。
单次Graph仅指该段后端，不代表predictor及整模型自动纳入一次提交。
接口依据：[PyTorch 2.10 CUDA Graph说明](https://docs.pytorch.org/docs/2.10/notes/cuda.html#cuda-graphs)，
普通重放复用捕获地址，主要减少CPU参数设置与dispatch；官方能力不等于本项目适配成功。

**Proposed（判别条件）：** 从真实当前输入产生到Attention输出的完整链确实减少工作／提交，才构成改进；
把费用挪到producer或计时窗口外不构成收益。Full获得同样适用的改进；双方若等量减少每步费用，
Sparse相对Full的净差额可能不变。不能把约100µs普通Host提交或插桩供给79—84µs全部当成可删除预算。
若只有大幅模型重构、额外隐藏复制或更换比较边界才能得到改善，应返回讨论，不继续以逐热点优化扩大范围。

**Proposed（摊销解释，不是外推结果）：** ms总账和µs单步并不矛盾。每步净省10µs，257／1024／4096步分别累计
2.57／10.24／40.96ms；若额外启动15ms且净节省恒定，约1500步可抵消，这只是算例。
回本比较累计净节省与双方额外启动差额，不是让Sparse独自偿还共同首次执行费用；原始账仍完整保留。
层0／35当前约10µs量级后端稳态优势意味着存在摊销机会；层17若每步持续更慢，单纯延长输出不会回本。
长上下文下Full与Sparse记录数、容量、Consumer效率和长尾均可能变化；整系统还须计入必要预测／前端费用。
当前live四路仅覆盖257步，旧4096条件重放不能替代真实在线长输出验证。

**Unknown／停止点：** 稳定真实生产出口的实现代价、单次提交的净节省、在线前端最低费用和长输出回本均未验证。
用户要求先将截至本节的进展同步Drive，再与GPT讨论；本次只更新文档，不修改执行代码、启动实验或自动推进候选。

**Verified（Drive同步，2026-11-26）：** 已增量更新原[KVZap Phase 2讨论文档](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)
首页摘要并新增第二十节，覆盖本文§8—18的C／A演进、条件重放与实时影子区别、最新四路径数值、首次执行／长尾归因、
公平性、固定生产者出口候选和长输出摊销条件。采用revision约束写入；回读确认49个新增正文／标题段落、
2张原生数值表、官方接口链接及历史正文／表格结构保留。固定出口与单次Graph仍标Proposed／Unknown。
Drive为讨论媒介，本地报告与原始结果为事实主档；当前等待用户与GPT讨论后的安排，不继续实现或实验。

## 19. Drive第二十一节讨论：研究目的与固定生产者出口的下一项任务

### 19.1 研究对象、目标与当前授权

**Verified（讨论来源）：** 已完整阅读原[Drive讨论文档第二十一节](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)，
并结合本文§8—18与当前源码核对。用户在本轮明确下一步继续固定生产者出口／单次Graph，同时要求保持研究目的清晰。
本次完成讨论分析和本地记录，不把远端文档中的潜在方向清单视为同时实现全部方案的授权。

**Proposed（研究目标）：** 面向一次性最终裁剪、逐KV head变长的预测驱动稀疏KV，在保持选择、保护／成熟时序、
身份／原位置和Attention可见集合的条件下，研究存储、增量更新、生产者交接与消费如何协同兑现实际系统收益。
`Lifecycle-aware Sparse KV Execution Design`可作为当前工作定位，不是论文贡献已经定稿。
真实延迟、物理容量、并发吞吐或资源／能耗收益分别需要预先声明的对照和验收，不能在某项失败后用另一项未经测量的收益代替。
专用硬件须在合理同任务GPU实现之后证明独立增量，不以必须有Accelerator为前提，也不要求先证明GPU绝对最优。

**证据校准：** Drive§21.2关于旧4096步仍慢的概括适用于较早版本；本文§14.5—§14.9后来已获得层0／35条件重放终点收益，
层17仍慢，且未来表／登记仍在。应保留这项正结果，同时不能将它移植为当前live路径的在线回本。
当前单层KV预留池大小已知，Unknown是整模型私有峰值、动态物理容量兑现及并发收益，不能混为全部容量事实未知。
Drive§21的A—F是新的研究方向分类，其中D为模型接管、F为硬件增量；不同于§7／Drive§19旧A—D中D为硬件预算，
后续以任务名称引用，不把字母相同视为同一工作包或必做流水线。

### 19.2 下一项要回答的可否定问题

**Proposed（核心假设）：** 真实GPU生产者与后端采用稳定、有界的当前数据发布合同后，可以在不登记未来数据、
不改变选择和生效边界的条件下，减少动态源包装、生命周期处理和独立提交；这些节省在计入生产者新增工作后仍存在。
需分别回答“完整执行链是否更快”和“Sparse相对对称改进Full的额外成本是否下降”，二者不能互相代替。

**Verified（动机）：** §18显示融合供给使Full稳态减少约12%—13%、Sparse约19%—24%，说明交接组织确实影响费用。
低保留层的Attention已节省约18—19µs，层17约7µs；局部更新仅约4µs。剩余外置供给＋Graph两次提交仍是明确可研究的接口选择，
但约100µs普通Host跨度并非全部可删，也不是专用硬件预算。257步完整账尚未稳定回本，当前仍是影子后端。

### 19.3 具体接口事实与最小可行性边界

| 对象 | Verified：当前事实 | Proposed／Unknown：下一项需闭合 |
|---|---|---|
| Q/K/V | 消费端固定槽已存在；当前hook接Attention接口，再取原生Cache末行 | 确认真实生产者在RoPE后／Cache拼接前能否稳定发布，避免仅新增一层copy |
| DROP | `DMSPress`原threshold比较产生新GPU bool Tensor，post后交给后端 | 研究比较结果写固定GPU槽；保持post(t)到下一步，不提前应用，不混同Prefill的大范围选择 |
| 生命周期 | 当前逐源检查、record_stream、强引用借用；同owner stream | 固定形状／地址可绑定时检查，当前步／容量／前驱仍保证；先消费旧值再覆写，保持原生读者有效 |
| 提交 | `sparse_kv_live.py::_execute_fused`先launch fill再replay Graph | 明确是生产者直接写槽，还是有限生产与消费共同捕获；参数更新、复制、地址发布均计费 |
| 输出 | `run_kvzap_live_comparison.py::observer`最终返回原Attention结果 | 固定出口试验仍不自动构成候选接管；后续接管另需质量及真实生成链验证 |

**Verified（源码范围）：** 本地可读Qwen3实现为既有Transformers5.2.0／Python3.13环境，
`modeling_qwen3.py:264—280`顺序为Q/K投影及norm、V投影→RoPE→cache.update→Attention；
RoPE返回新Tensor，forward未暴露专门的稳定输出buffer接口。最新实验远端是Transformers5.0.0／Python3.12，
**Unknown：具体生产者改动须以该远端版本再核对，不能宣称本地逐行调查已证明远端可直接接入**。本轮未访问远端或修改依赖。

**后续更新：** §20已完成algorithm实际5.0.0的只读核对；上述访问限制是§19当时的状态。
远端生产顺序已确认，直接写固定出口的数值、内部临时分配和性能仍未验证。

**Proposed（最小交付）：** 在实现前固定QKV／DROP各自的writer、reader、地址／stride、就绪、生效版本和复用顺序，
明确需要修改生产者的哪一个有限边界。若向前捕获投影／RoPE导致hidden state或cos／sin也须重新填槽，新增工作一并计入；
不能只把动态入口问题上移。仍优先单请求、同stream、原W128／C布局／Consumer，不同时开展新布局、动态页池或完整Serving。

### 19.4 对照、计费与结果如何改变研究决策

**Proposed（对照）：** 当前live融合Full／Sparse作为直接控制，候选固定出口／单次Graph也各有Full／Sparse。
先复用4K／257步与相同抽样层；原staged及历史结果继续保留，不用跨轮数字代替本轮控制。
Full获得相同适用的QKV／提交改进，只有Sparse承担最终决定／稀疏状态的额外义务。
机制对照先维持同一实时模型轨迹和选择；实现候选接管模型后，轨迹与质量需要另行评价，不能沿用影子验收替代。

**Proposed（完整链计费）：** 起点不能从“新槽已免费填好”开始。
生产者新增写槽／复制、地址或参数发布、必要预测／成熟决定、后端更新、Attention、post、安全复用与排空均有归属；
初始化、首次Graph及进程冷准备保留。原生影子Cache／mask维护单列，不认作新后端全部必需，也不静默删除。
所有新旧候选采用相同计时／同步口径；若需要减少测量干扰，应作为对称、单独说明的测量变化，不能只对候选取消等待。
Host、event、GPU活动按各自边界解释，不直接相加或相减为可删除成本。

| 观察结果 | 研究判断与停止条件 |
|---|---|
| 生产者新增费用计入后，完整链不降／退化 | 当前固定出口方案的净收益假设未成立；记录成本转移，停止该实现的继续微调 |
| Full／Sparse均更快，Sparse净差额基本不变 | 证明通用执行组织有效，尚无Sparse特有增量；A完成诊断，不据此声称稀疏创新或回本提前 |
| Sparse相对合理Full的净差额稳定改善 | 支持生产者—消费合同确实限制稀疏收益；再决定有界模型接管或场景验证，仍非论文／硬件结论 |
| 只有后端窗口变小，producer费用增大或漏计 | 不接受为净收益，不调整计费起点来制造胜例 |
| 只有功能闭环通过 | 得到工程与语义证据；性能、质量、容量和硬件价值仍分别待验证 |

本项不要求预先保证跑赢Full，也不以任何正数作为统计充分条件；保留多组配对、顺序平衡和实际长尾，
同时报告稳态与完整总账。更长Decode只用于验证预先声明的趋势，不靠不断加长输出追逐正结果。

### 19.5 与模型接管及最终贡献的关系

**Proposed：** 固定生产者出口先回答低成本真实交接是否可行；它为后续接管提供数据与生命周期合同，
但后续模型接管不自动包含在本轮。接管时须由候选Attention输出驱动后续网络及下一步生成，并处理原生Cache依赖、
预测器输入、跨层／跨步所有权、位置和质量。届时才可主张完整TPOT／TTFT或真实物理显存收益。
若当前机制本身不支持净收益，应据结果选择一次消费余量诊断、独立容量研究或收缩路线，不自动扩展为全部方向。

**Unknown（贡献边界）：** Graph、Paged和槽复用的组合本身不是已建立的新颖性；相关工作及Drive提及的原位KV复用线索
仍需专门核对，本文未作论文新颖性结论。系统价值成立后，再判断是否存在有限硬件的独立性能／能量／资源收益。
**本轮停止点：** 已明确下一项方向与判别合同，只更新本报告和总览；未修改执行代码、运行测试／模型／GPU实验或开发RTL。

## 20. 远端5.0核对与固定生产者出口的最小接口设计

### 20.1 实际核对范围与源码结论

**Verified（2026-11-26，只读访问）：** 本轮通过SSH读取`algorithm`上的既有Python3.12环境、模型配置和上轮冻结代码。
环境根`E=/home/myserver/workplace1/zsy/zsy_2/kvpress/.venv/lib/python3.12/site-packages`；
冻结代码根`R=/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261126_live_four_path_r1/code`。
包元数据确认Transformers5.0.0；该轮环境记录为Torch2.10.0+cu128、Triton3.6.0、FlashAttention2.8.3.post1。
只使用文件读取和包元数据读取，没有加载模型、执行CUDA算子、修改环境或启动实验。

| 来源（以下均为本轮读取的远端文件） | Verified：源码／配置事实 | 对接口设计的约束 |
|---|---|---|
| `E/transformers/models/qwen3/modeling_qwen3.py:252—294` | Q/K投影与norm、V投影→RoPE→`cache.update`→Attention→`o_proj` | 当前QKV的最早完整出口在RoPE后／Cache拼接前；现有Attention观察点已晚于拼接 |
| 同文件`:157—180,236—249` | RoPE的两次乘法及最终加法产生新Q/K；V来自`nn.Linear`；forward无稳定输出buffer参数 | 仅在原观察点套hook不能使生产地址固定；需要有限的生产者出口适配 |
| 同文件`:401`；`E/transformers/cache_utils.py:84—121,940—970` | 默认创建DynamicCache；Full层用DynamicLayer；K/V更新分别`torch.cat` | 不能把拼接后历史Tensor末行当成固定生产地址；本项也不声称消除原生历史cat |
| Qwen3-8B本地权重的`b968826…/config.json` | Q32／KV8／D128、36层、hidden4096、attention_bias=False、无sliding window | 候选首版固定B1／单Query／BF16；与KVzap的W128保护窗口不是同一概念 |
| `E/transformers/integrations/hub_kernels.py:230—245,401—424`及包元数据 | 该环境未安装`kernels`；无该包时RoPE装饰器返回原函数；class装饰器登记`rotary_fn` | 本次不依赖Hub替换内核；未来实现仍检查实际module，不能仅按函数名假定路径 |
| `R/tools/run_kvzap_live_comparison.py:448—473`；`R/kvpress/presses/base_press.py:194—203` | observer调用候选后仍返回原Attention；DMS注册self_attn forward hook；runner使用SDPA和官方MLP scorer | 当前仍为真实生产者影子验证；post发生在该层原Attention／o_proj完成调用之后 |
| `R/kvpress/presses/kvzap_press.py:87—99`；`R/kvpress/presses/dms_press.py:110—143` | 选定MLP只用当前hidden states估分；score FIFO超W128后用最老score执行`score < threshold` | DROP是当前成熟记录的最终决定，不是对当前新KV立即裁剪，也不是后端重新打分 |
| `R/kvpress/presses/dms_press.py:148—192` | DROP随后用于原生索引维护；device callback在其后发布；可选transform位于threshold之后 | 首版绑定runner实际使用的`drop_mask_transform=None`；有transform时不能发布其前的临时决定 |
| `R/kvpress/attention_patch.py:61—88` | fake key改写拼接后的完整Cache，query只被读取 | 稳定当前K/V与原生拼接结果分离；不能别名到可被fake key修改的历史Cache |
| `E/torch/include/ATen/ops/{linear,add,lt}.h:27—36` | 存在`linear.out`、`add.out`及`lt.Scalar_out`输出算子接口 | 提供直接写固定输出的候选；仅证明接口存在，不证明CUDA执行、位级一致或无内部临时分配 |

模型配置完整位置为`/home/myserver/workplace1/zsy/zsy_2/Cache/HF_Cache/hub/models--Qwen--Qwen3-8B/snapshots/b968826d9c46dd6066d109eabc6255188de91218/config.json`。
上述结论来自安装源码、配置和冻结实验入口，不是新实验，也不来自本地5.2.0的替代推断。
远端访问本次成功；未访问node01，也未核查其他环境能否采用相同接口。

### 20.2 首选最小方案：生产者固定出口，供给纳入Graph

**Proposed：** 首版只处理选中层的单token Decode。Prefill保留原流程，初始选择和Packing仍按现有合同执行。
在请求／层初始化时分配并绑定一组生产者出口，QKV逐步更新、DROP在原post边界更新；不登记未来输入或决定。

| 对象 | 固定形状／类型 | Writer与Readers | 语义及所有权 |
|---|---|---|---|
| `current_q` | `[1,32,1,128]` BF16 | 当前Qwen3 Q投影／norm／RoPE；后端fill与原生Attention读取 | 已应用原位置RoPE的当前Query，生产者持有整个请求内的强引用 |
| `current_k` | `[1,8,1,128]` BF16 | 当前K投影／norm／RoPE；后端fill和原生Cache拼接读取 | 当前原位置的真实K，不是fake key，不与Cache或后端写池别名 |
| `current_v` | `[1,8,1,128]` BF16 | 当前V投影；后端fill和原生Cache拼接读取 | 当前真实V；投影可写`[1,1,1024]`底层存储，再建立一次固定view |
| `mature_drop` | `[1,8,1]` bool | 原DMS成熟score的最终threshold比较；原生索引维护、下一步Sparse fill读取 | 每head一项，只描述本次出窗口记录；Full不读取、不为其准备KEEP |
| 发布元数据 | request／layer、call、原位置、post version、matured position、owner stream | Host按真实调用顺序维护；后端检查前驱 | 不含score、未来长度或未来地址；不能用CPU计数自行生成KEEP/DROP |

固定的是Tensor地址、形状、stride和所有者，不是每步数据。原位置来自真实`cache_position`合同；
当前单请求连续Decode可用已校验的`L+t−1`维护Host身份，不逐步读回GPU标量。
QKV共12KiB、DROP共8B是该配置下每层出口的逻辑payload，非新增峰值显存估计。
现有各后端的私有QKV槽仍保留，Graph／allocator、投影临时Tensor和池内存另计。

**Proposed（直接生产，避免新增一层发布copy）：**

- Q/K保留原投影、norm、RoPE的运算顺序及dtype；只将RoPE最后的加法输出写入固定Q/K槽。
- V优先采用同一权重／bias语义的`linear.out`写固定V底层存储，不另算一次普通V再复制。
- Decode原`score < threshold`比较直接写`mature_drop`；比较的仍是原FIFO最老score，保持W128、阈值和NaN／并列规则。
  score FIFO及原生mask维护不在本项优化范围；Prefill批量DROP保留原对象，不塞入单记录槽。
- 对生产者出口的改变限于研究入口显式启用的适配，不修改site-packages文件，不全局替换其他模型／训练路径。
  若直接输出算子在该环境不成立或改变数据，不静默退化为额外copy并宣称合同成功；先报告失败及新增代价。

**Unknown：** 这些out算子的实际CUDA路径、数值一致性、内部copy／临时内存和生产费用尚未执行验证。
首选方案不是“已经没有复制”：现有fill仍将12KiB QKV写入后端槽，Sparse还把前驱DROP转为KEEP。
本项只将该fill从独立Host发射移入原Graph，不同时取消私有槽、改变C更新kernel或Attention接口。

### 20.3 生产、发布、消费与安全复用的时序

**Proposed（沿用已验证的生效边界）：** 设Prefill长度为`L≥128`，Decode从`t=1`编号。
`P(t)`产生原位置`L+t−1`的QKV；`D(t)`是post(t)对原位置`L+t−129`发布的DROP。
`U(t)`仅消费`D(t−1)`，其成熟原位置为`L+t−130`；U1不消费Decode决定，Prefill post已进入初始状态。

```text
Prefill Attention → 原Prefill post／初始Packing → 绑定固定出口与独立后端状态
P(t)：真实投影／norm／RoPE写QKV → 发布 current(t)
      → 原生cache.update（影子模式保留）
      → G(t)：fill[QKV(t), D(t−1)] → 原更新／长度发布 → 候选Attention
      → 原生Attention／o_proj及其读者
post(t)：原predictor → 原score FIFO成熟 → threshold写 D(t)
         → 原生mask维护 → 发布 post(t)
      → 下一步P(t+1)、G(t+1)；终态post(N)不虚构G(N+1)
```

上图中多个候选后端仍按对照顺序分别执行；只有同一语义的输入出口可以共享，只读而不共享可写Cache状态。
QKV在cache.update前生产／发布，候选消费仍放在现有Attention边界，不为缩短窗口提前执行或移走原生cat费用。
predictor输入虽然是hidden states，也不把原post计算提前到本次Attention之前。

**Proposed（最小逻辑调用合同，不是本轮实现）：**

1. `bind`：绑定请求／层、owner device/stream、固定QKV／DROP与stride、W128、容量上限、Consumer和私有状态；
   一次检查类型、形状、非别名、权重配置及无transform。容量上限与实际输出步数分离。
2. `publish_current(t)`：QKV生产已在owner stream排队后登记当前版本；只允许下一步一次发布。
   **ready表示同stream消费有顺序依赖，不表示GPU已完成写入**，不加每步CPU同步来伪造ready。
3. `consume(t)`：检查下一call、有效前驱、owner和容量，然后一次replay；固定指针不再逐Tensor登记借用。
   GPU position与Host call仍各按现有合同推进，不能因地址固定而省略版本及容量义务。
4. `publish_post(t)`：原比较及原生读者已排队，原device callback边界提交`D(t)`的版本／成熟位置。
   只为下一次U生效；Full只确认自身生命周期，不等待或读取Sparse决定作为其计算条件。
5. `finish`：排空所有已提交读者再释放绑定和私有状态；不消费最后一个尚无后继Attention的DROP。

**Proposed（安全复用）：** 同一owner stream上必须先排队旧值的全部读取，再排队下一次覆写。
`current_q/k/v`的读者包括所有候选fill、原生cat／Attention；`mature_drop`的读者包括原生索引维护及下一步Sparse fill。
因此D(t−1)在G(t)读取之后才可由post(t)覆写；QKV(t)也不能在其读者尚未排队时发布t+1。
Graph输出本身是复用存储，验证／后继网络的读取必须在下一次replay覆写前排队；如要保留历史证据，验证阶段显式复制。
不能把历史事件中的Tensor引用当不可变快照，否则下一次post会改掉旧证据。

固定出口由请求持有到drain结束，同stream稳态可取消对这些固定Tensor重复`record_stream`与动态强引用交接。
这不允许移除原生临时Tensor自身的生命周期保证，也不意味着`record_stream`能解决写后读依赖。
首版不接受跨stream生产／消费、并发覆写、取消或外部未登记Reader；出现这些情况停止该入口，后续另定义event／复用协议。
在请求销毁、异常退出或恢复默认forward前，同样必须排空Graph及原生Reader，不能只看Host函数已经返回。

### 20.4 单次Graph的准确范围与首步约束

**Verified（当前代码）：** `sparse_kv_live.py::_execute_fused`先launch fill再replay；
`sparse_kv_live_triton.py::_fill_current`已通过GPU position判断U1不读DROP；
`fill()`当前却在U1选择`first_keep_cuda`作为占位地址，之后才选择实际DROP。
`sparse_kv_slot_reuse.py::_build_graph`目前只捕获更新／Attention，并做三次预热、状态恢复和正式捕获。

**Proposed：** 候选Graph内顺序固定为`现有fill → 原Full或C更新／发布 → 现有FA Consumer`，
每次后端调用仅提交一次Graph；QKV投影／norm／RoPE、原DMS预测／比较及其Host调用仍在Graph外，不能称为全模型单提交。
Full同样把fill纳入Graph，保持原Full更新；Sparse保持C的两项更新与已有Consumer，不重写更新算法。

首次建立时必须满足以下约束：

- 从第一次capture起绑定同一个`mature_drop`地址及固定stride；可在初始化置false，但U1必须仍由GPU position屏蔽读取。
  **不能捕获`first_keep_cuda`再期望后续Python换Tensor使Graph改读新地址**，也不能在capture时把`call==1`固化为永远无DROP。
- 使用真实U1的固定出口；构图side stream先等待owner生产完成，生产者不得在构图期间覆写出口。
  预热／capture后恢复全部可变KV、长度、position及C映射状态；新增fill写到的输入槽／KEEP须恢复或由正式fill确定性重写。
  不恢复／覆写外部生产者槽，不推进真实Host版本，不重复发布post。
- 正式U1仅执行一次。first JIT、snapshot、三次预热／恢复、框架清理、capture、最终恢复和同步均保留计费。
  不借单次Graph删除约0.48秒冷长尾；其归因仍须按实际发生阶段记录。
- 绑定期间不得resize／重新分配出口，不能通过逐步graph node patch或地址表上传绕过这一约束而不计费。

**Proposed（预期修改边界，尚未实施）：** 优先在当前live研究模块／入口增加局部可撤销的Qwen3 Decode出口适配及绑定，
`dms_press.py`仅增加默认关闭的最终比较out出口；live的Graph body包入已有fill。
复用现有Full／C state、Triton供给和更新、FA、校验入口，不修改冻结实现默认行为。
若需要大范围重写Qwen3 forward、向上捕获hidden state／cos／sin或新建内存管理体系才能成立，返回讨论而不扩大本项。

### 20.5 Full对称对照与真实输入一致性

**Proposed：** 后续首先仍用4K／257步、原抽样层、同卡同环境；四个逻辑对照如下。

| 路径 | 生产方式 | 后端提交 | 算法／状态 |
|---|---|---|---|
| 控制Full | 当前动态QKV | 当前外置fill＋Graph | 原Full |
| 控制Sparse | 当前动态QKV与原动态DROP | 当前外置fill＋Graph | 原KVzap／C |
| 候选Full | 固定QKV出口 | fill纳入单次Graph | 同一Full更新，无DROP读取 |
| 候选Sparse | 固定QKV与原post固定DROP出口 | fill纳入单次Graph | 同一KVzap／C、生效边界不变 |

生产方式变了，不能把四个后端都挂到新生产者上，再把控制也称为“原生产链”。
最小完整对照采用**两种生产模式分别运行匹配的Full／Sparse**：模式之间按组平衡顺序，模式内Full／Sparse交替。
各轮仍由同一原生模型路径驱动生成；先核对生成token、实际QKV、最终DROP、位置和post序列一致，才允许比较。
不能只以同seed代替真实输出一致性，也不能为了一致而喂未来QKV／KEEP表。
每种模式的共同QKV生产只实际发生一次，完整账明确共享观察与单路归属，不给两个context重复算成两次真实生产。

**Proposed（功能门槛）：** 小规模验证覆盖U1／U2、保护窗口边界、KEEP和DROP、多次覆写、页边界和终态post。
新出口QKV与原生产结果逐值一致、DROP逐项完全一致；Full／Sparse各与自身相同集合的Dense Reference比较，沿用原数值门槛。
另核对固定地址／stride、初始Packing、成熟KEEP不撤销、原位置和C状态；验证复制与读回只用于验收，不能混入普通性能路径。
若候选out算子改变原结果，不通过放宽门槛、改阈值或使用新token轨迹掩盖。

若后续净差额出现无法归因的变化，可以增加“同固定生产者、fill仍外置”的短诊断来区分生产出口和Graph合并；
该诊断不是本轮新增必做路径，也不以其结果取代上述完整旧／新生产链对照。

### 20.6 完整计费：新增生产费用不能消失在ready之前

**Verified（计时源码纠正）：** §18.7的约408—411µs `native_producer`稳态窗口对应
`run_kvzap_live_comparison.py::native_stage`中的DMS setup／predictor／maturity／legacy mask／ratio；
**它不包含QKV投影、norm或RoPE**。原`current_qkv_ready`仅登记输入到达后的等待，不能代表完整QKV生产费用。
因此旧后端账可保留为控制证据，但新方案须补齐改动所在的生产窗口，不能直接沿用旧名字宣称“已完整计入生产者”。

**Proposed（账本及采样边界）：** 普通bench保留配对event／wall、提交和末端等待、完整冷样本；独立profile解释分项。
QKV生产新增窗口从相同的attention hidden-state输入ready、投影前开始，到QKV实际写出；
两种生产模式采用相同边界。原Cache拼接、native Attention及DMS各有明确归属，不能因出口提前而丢出总记录。

| 项目 | 必须保留的工作／费用 | Full／Sparse归属与解释 |
|---|---|---|
| 初始化 | 模型／predictor准备、固定出口分配／初始化／绑定、初始KV状态／Packing、计时工具准备 | 通用准备对称；Sparse初始选择／Packing和predictor不能免费；工具准备单列 |
| QKV生产 | q/k/v projection、norm、RoPE及out实现的临时内存／内部copy；任何新增发布操作 | Full与Sparse同享相同改进；旧新各计实际费用，不能先填好新槽再起表 |
| 后端供给／执行 | fill、原更新／长度发布、FA、Host dispatch／replay／post、输出使用与drain | 即使fill进Graph仍计GPU搬运和存储，不按零复制记账 |
| 决定生产／交接 | 原predictor、score FIFO、成熟比较、post元数据、安全复用 | Sparse部署必要；Full不负担预测／DROP；原实现重复工作不自动等同算法下界 |
| 影子支撑 | 原生cache.cat、fake key／历史mask／ratio、原生Attention、其余网络 | 保留实际整轮账，另标影子依赖；不直接当成新后端必须全部继承，也不静默扣掉 |
| 首次执行 | JIT、GC／框架清理、Graph snapshot／预热／捕获／恢复及同步 | 对称拆分，保留首位冷样本与顺序；不能假定由普通长输出自动消除 |
| 等待及内存 | 源ready等待、计时末端等待、分配与reserved峰值、Graph池／snapshot／生产临时Tensor | 同口径记录；共存context／模型峰值不能冒充单路私有峰值 |

普通计时中新增细分同步会改变执行节奏，因此producer分项诊断与主后端对照明确区分，不能只对候选减少等待。
Host跨度、event区间、profile kernel时间有重叠；不能简单相加或用wall减GPU活动得出可删Host预算。
需要给出两种生产模式的整轮实际wall，以及不重叠边界下的QKV、DMS、后端费用归属；共同等待只算一次。
如将各隔离服务费用归并为单路“完整机制账”，明确这是包含同步边界的服务账，不能命名为实际模型TPOT。
共享predictor在影子模型中执行一次，不强加给Full，也不因为共享就从Sparse部署讨论中免除。

研究判别分别报告：旧／新Full完整机制费用、旧／新Sparse完整机制费用、每种模式的`Sparse−Full`净差额，
以及首步／初始化和逐步累计差额。Generic QKV改进、Sparse交接改进、影子支撑费用分别说明。
当前仍没有候选Attention驱动后续网络，因此即使服务账转正，也不能称完整模型加速或线上回本。
更长输出须观察累计净节省是否覆盖额外准备，不能仅用单步中位数线性外推。

### 20.7 验收、停止条件与研究目的

**Proposed（本项回答的问题）：** 固定、有限的真实生产出口能否以更低完整代价将成熟决定和当前QKV交给现有GPU稀疏后端，
以及这种组织是否减少Sparse相对合理Full的额外执行费用。它不是为了反复优化GPU直到获胜，也不预设必须设计硬件。

| 验收／停止项 | 条件与后续决策 |
|---|---|
| 功能与生命周期 | 必须通过§20.5及固定地址、前驱、Reader排空检查；任一选择、数值、生效或复用错误即停止性能比较 |
| 最小可行性 | 若只能靠额外隐藏copy、未来表、逐步地址重登记或广泛模型重构成立，当前最小方案不成立，返回讨论 |
| 真实机制 | 确认后端一次replay、fill确实在图内、producer未重算／复制同一输出；原生生产launch仍如实计数 |
| 绝对净改善 | 计入producer变化、准备及冷启动后旧新比较仍改善；仅后端变小而生产更贵，不接受为净收益 |
| 稀疏增量 | 若Full／Sparse同等改善而净差额不变，记录通用执行改善，结束本项诊断，不声称Sparse特有收益 |
| 证据稳定性 | 保留配对组、顺序、全部长尾；改善小于组间波动时结论为未确定，不挑层／删样本／不断加长输出追逐正数 |
| 路线价值 | 若Sparse净差额稳定改善，再讨论接管或场景验证；若仍主要受原生支撑限制，明确需模型接管证据，不能自动转为硬件预算 |

**Verified（本轮完成）：** 远端5.0.0实际生产顺序、原生Cache行为、MLP／DROP位置和现有Graph边界已核对；
已形成固定出口、同stream可见性／复用、对称Full、完整计费及停止条件的设计。
**Proposed：** 直接out生产、固定DROP绑定、供给纳入Graph、两生产模式配对及完整账仍是待实现方案。
**Unknown：** out算子的实际数值与内部成本、单次提交净节省、原生支撑移除后的在线费用、真实长输出回本、
跨stream、全模型接管、动态容量和硬件独立增量均未验证。

**本轮停止点：** 只更新本报告和项目总览；没有修改执行代码／依赖、运行测试／模型／CUDA算子或启动远程实验。
后续若获授权，先实现这一有限合同并完成小规模正确性，再决定同轮性能验证；不自动进入模型接管或其他优化。

## 21. 固定真实生产者出口与单次Graph实现及小规模验收

### 21.1 本轮实现范围

**Verified（代码，2026-11-26）：** 按§20合同新增显式启用的`--fixed-producer`；Full与C Sparse共用当前真实GPU生产出口，
各自Graph包含原供给kernel和原更新／FA。默认staged及原`--fused-supply`仍可运行，历史代码／结果保留。
没有未来KEEP表、未来QKV地址登记、模型接管、跨stream或动态页管理；没有安装或修改依赖，没有启动bench／profile。
首版严格绑定已核对的Transformers5.0.0、Qwen3-8B、BF16、B1／单Query、SDPA原生影子路径和W128。

| 修改位置 | 实际功能与边界 |
|---|---|
| `kvpress/research/sparse_kv_producer.py`（新增） | 独立保存Qwen3版本相关适配；每层仅固定当前QKV及8B DROP，具有当前／post版本、owner和读者关系 |
| 同模块`project_fixed`／`Qwen3ProducerAdapter` | Q/K最后RoPE加法out、V的linear.out直接写固定出口；Prefill调用原forward；Decode仅适配被选中实例，不改site-packages |
| `kvpress/presses/dms_press.py` | 新增默认关闭的`decode_drop_output`；无transform、单记录Decode的原`< threshold`直接写出口；未适配层返回None走原比较 |
| `kvpress/research/sparse_kv_live.py` | 显式绑定固定生产者，新增`execute_fixed`；捕获同一个DROP地址，从GPU position判断U1；复用原Graph预热、恢复和Consumer |
| `tools/run_kvzap_live_comparison.py` | 接入固定模式、动态对照的`--producer-accounting`、`--producer-control`及生产者数值验收；补齐源生产费用归属 |
| 原三个live／DMS测试文件 | 增加直接输出、固定槽覆写、捕获后的供给、原阈值、对照证据及计费窗口检查 |

**Verified（代码边界）：** 生产出口在模型请求开始前分配一次，不依赖实际最终输出长度；Prefill仍使用原生大Tensor。
容量预算是160步、验证实际停止于4／130步；分配的出口不随该步数增长。QKV出口每层12288B，DROP为8B，合计12296B逻辑payload，
由同层Full／Sparse共享，只读消费；各自私有输入槽与KV状态分离。该数字不是额外峰值显存结论。
源生产者仍有原投影、norm、RoPE、预测和成熟比较；单次Graph仅指后端供给／更新／Attention段。
固定路径仍沿用必要post检查和提交状态，不声称Host工作全部消除。

### 21.2 交接与复用已经接通的内容

**Verified（代码及功能检查）：**

- QKV只在上一call的所有已绑定消费者与post完成Host提交后覆写；发布表示写入已在owner stream排队。
- DROP只在本次所有消费者已读取前驱后才允许覆写。原native mask读者与后续Sparse消费者沿同stream排序。
- U1捕获的就是持久DROP地址；原供给kernel通过GPU position屏蔽U1，不捕获未来不会更新的占位Tensor。
- Graph预热／capture恢复原KV、长度、position及C映射；正式fill重写私有输入和KEEP；不恢复或修改生产者出口。
- 原post(t)仍仅在U(t+1)生效。terminal post保留，不增加一次虚构更新；Graph输出读者在下次replay前排队。
- 正常退出与异常清理均先同步排空，再恢复实例forward和释放出口关系；临时Cache.update观察包装在finally恢复。
- 没有用额外发布copy代替直接生产。Graph内的QKV供给搬运仍存在，不能称零复制。

验证时显式保存实际DROP bits，而非保存随后会被覆写的Tensor引用。QKV独立原运算复算、选择读回与Dense Reference只在validate执行，
不成为未来输入，不进入bench／profile路径。真实模型仍由原生Attention输出驱动；本轮仍为真实生产者影子验证。

### 21.3 生产者完整计费入口

**Verified（已实现，未运行性能测量）：** 固定模式自动启用新生产者观察；动态控制须使用
`--fused-supply --producer-accounting`。动态控制调用原Qwen3 forward，两模式都采用相同Cache.update观察边界。
QKV窗口从投影前开始，到cache.update前结束；原生cache.update、原生Attention和输出projection分为独立影子窗口。
原DMS窗口继续记录setup、predictor、maturity、mask和ratio。不能将旧约408—411µs DMS窗口误称完整QKV生产费用。

原生press准备与新增adapter准备分开记录；producer出口分配、context绑定、初始Packing、首步Graph、post、Reader排空、
计时ready／末端等待与整轮wall都有归属。adapter中局部分配统计是整体adapter准备的子项，不能重复相加。
QKV生产实际共享一次，DMS只作Sparse前端义务分析；不把共享工作重复乘以消费者数量，也不把predictor算给Full。
原生cache.cat及fake key等影子支撑单列保留。

**后续复核修正（§22.7）：** 上段是实现时的计费意图，不能视为完整归属已经验收。
固定出口最后的`commit_post`实际在逐路post及DMS计时窗口之外，只进入整轮shadow wall；
因此已补齐QKV生产窗口，但生产／最终发布链尚有未独立归属的Host费用。原始代码和输出保留，不将缺项记为零。

**Verified（复核发现并修正的计费元数据）：** 供给进入Graph后，三次预热和一次capture也执行fill。
当前代码新增`graph_setup_fill_kernel_count=4`；每个context的`graph_setup_input_staging_bytes=4×12288=49152`，
Sparse另有`graph_setup_keep_copy_bytes=32`（4次每head KEEP写入），Full为0。后者是逻辑写入量，不代表独立copy kernel。
正常replay的每步搬运与构图写入分开，不把额外四次fill算成额外有效Decode。
最初4／130步归档的两个旧setup字节字段仍为0；原文件不改写，该缺项不影响功能结果，但不能用这些字段宣称无构图供给。
修正不改设备执行路径，本地Full／Sparse定向检查已通过；补充4步远端验收另存，不覆盖原快照。

**Verified（修正后的补充验收）：** `kvzap:fixed-producer-accounting-1126-gpu4`于21:54:27北京时间退出0。
`fixed_4_accounting/`另24次实际FA比较通过；QKV、DROP、token、post、误差与KV终态和原4步记录一致。
取回复核六个context均报告4次构图fill、49152B输入写入，Sparse为32B KEEP写入、Full为0。
因此本轮真实FA比较合计1632次，其中1608次为主对照、24次为统计修正后的复核，没有运行性能测量。

**Unknown：** 新窗口的实际时间、插桩影响及完整净收益未测。新计费仍为对称同步隔离服务，不能直接与旧窗口拼接、
将Host/event/profile跨度相加，或当成实际整模型TPOT。也没有证明out算子内部不存在临时分配或copy。

### 21.4 本地与远端功能证据

**Verified（本地）：** 原有与新增live／DMS联合检查43项通过；另两项新增CPU合同检查通过，分别覆盖固定生产证据门槛和四段生产计费不重叠。
计费字段修正后，固定Full／Sparse两项130步Graph检查再次通过。共45项不同检查有通过证据；没有依赖安装或全套无关测试。
其中GPU用例执行实际Triton／Graph，Attention为确定性reader stub；BF16直接输出用例执行真实GPU GEMM／out算子。
远端真实模型／FlashAttention证据不能由这些stub检查替代。

**Verified（远端完整取回复核）：** 两台服务器资源只读检查后，选择algorithm空闲GPU4（A100-SXM4-40GB，
UUID `GPU-607c36f4-adec-9aa7-4d7e-76350597f445`）。使用原Python3.12.12、Torch2.10.0+cu128、Triton3.6.0、
Transformers5.0.0和FA2.8.3.post1；`kvzap:fixed-producer-check-1126-gpu4`（@179／%182）于21:50:41北京时间退出0。
复用已有`cached_book__row000000`请求、Qwen3-8B与官方MLP predictor，threshold −4、192-token Prefill、B160、层0／17／35。
任务只有validate，逐个执行动态对照／固定候选的4步及130步，无bench／profile阶段。

| 输入／验证 | 动态Full＋Sparse | 固定Full＋Sparse | 复核结论 |
|---|---:|---:|---|
| 192-token／4步，三层实际FA比较 | 24次 | 24次 | 原数值门槛全部通过 |
| 192-token／130步，三层实际FA比较 | 780次 | 780次 | 原数值门槛全部通过，覆盖首个Decode出生记录成熟及后继消费 |
| 固定出口与原生产运算逐值比较 | 对照提供原轨迹 | 402次QKV三元组检查 | Q、K、V完全一致，没有放宽门槛 |
| 最终DROP与原阈值比较 | 原比较 | 408次（含Prefill） | 最终选择完全一致 |
| 生成token、逐post bits／边界、数值误差记录、KV终态 | 同真实轨迹 | 与动态对照完全一致 | 全部独立取回复核通过 |

共1608次真实FA比较；观察到的最大绝对误差为0.0625，每一项均满足其原始对应门槛，新旧整份数值检查记录一致。
130步层17有head终态267条，跨过256页边界；其余层及本地合成输入覆盖不同KEEP／DROP分布。
终态各context均closed、call=N、post_version=2N+1；固定路径一个captured Graph、N次replay、外置供给提交0、未来输入登记／决定表均0。
本地还在第二步起禁止调用Python供给launcher，Graph继续正确执行，确认fill已经捕获而非仅改变统计名称。
这些是当前选定profile的功能证据，不是长输出质量、加速或跨模型兼容性结论。

远端根：`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261126_fixed_producer_check_r1/`。
首轮源代码保留于`code/`，计费字段修正快照为`code_accounting_fix/`；本地完整日志、环境与摘要保存在
`analysis/experiments/co_design_kvzap_fixed_producer_check_20261126_r1/received/`。
原始入口脚本也保留在该本地实验目录；旧§18基线与输入、权重、依赖未改写。

### 21.5 当前验收与停止点

**Verified：** 固定真实QKV／最终DROP出口、同stream前驱交接、Full对称接入和一次后端Graph已通过小规模功能验收。
完整生产者计费及对照证据门槛已有代码，固定模式的validate要求匹配动态对照；旧接口proof不能代替本接口数值验收。
**Unknown：** 尚未运行新入口性能对照，因此不知道提交节省是否覆盖生产者变化、构图与初始化，也不知道Sparse相对Full的净差额是否改善。
当前仍保留原生Cache／Attention驱动模型，不是候选接管，更不是整模型回本证据。
**本轮停止点：** 完成代码、功能检查与报告；不自动启动性能实验、长输出、模型接管或进一步优化。

## 22. 4K／257步融合供给与固定出口的同轮性能对照

### 22.1 授权、代码范围与比较方式

**Verified（准备与启动，2026-11-26）：** 用户授权按§20—21合同比较原融合供给与固定出口单次Graph，各有Full／Sparse，
完整记录生产、初始化、首次Graph、交接、执行、等待与显存。本轮不继续优化生产者、后端、KVzap策略、C布局或Consumer。
只修改`tools/run_kvzap_live_comparison.py`的测量功能及对应测试：新增独立`memory --memory-path full|sparse`入口，
按实际单路建立context；使用相同模式的完整双路径正确性／JIT证据作为前置条件。性能阶段要求覆盖实际测量长度的验证，
不能只凭130步证明宣称257步已验证。

**Verified（本地检查）：** `tests/test_kvzap_live_comparison.py`共26项通过，包括单独Full／Sparse的当前输入和原生fake-key历史场景、
已有配对数值／proof合同、单路显存入口的双路径证据要求和路径顺序。Python编译与启动脚本语法检查通过。
没有改依赖或执行算法；新增显存读数与峰值reset仅在memory action使用，不插入普通bench逐步路径。

**Proposed（本轮预定协议，任务完成前不作结果）：**

1. 同一GPU、同一冻结代码快照和既有环境，复用原请求`cached_book__row000000`、官方MLP、threshold −4、seed42、
   4096-token Prefill、容量257／实际257步、层0／17／35。当前输入仍由真实模型逐步产生，不喂未来QKV或KEEP。
2. 两种生产方式分别建立独立Triton缓存，首次JIT用真实一步单独记录；随后各做4步与257步验证。
   固定模式逐值比较原QKV和最终DROP；验证完再比较两种模式的生成token、完整post bits／边界、数值记录与终态。
3. 8个配对组，每组原融合／固定出口各一个独立进程，进程内Full／Sparse按原交替规则测量。
   生产模式顺序按`floor(group/2) mod 2`交替，与组内Full／Sparse先后形成平衡；不把四路都接到新生产者上冒充旧新生产链对照。
4. 另做4个配对诊断组；选点U0／1／2／128／130／257，保留原Graph执行并采集初始化／step／post的trace。
   QKV、原生Cache／Attention／输出及DMS有各自event／wall窗口，独立profile数据不与普通bench跨度混加。
5. 四个独立显存进程分别测原融合Full、原融合Sparse、固定Sparse、固定Full；每次仅有该类型后端，包含三个抽样层。
   各进程从相同模型准备边界reset峰值，保留allocated／reserved及其增量、模型加载峰值、首步Graph临时snapshot等。
6. 每个阶段检查GPU空闲；持续记录显存、利用率、时钟、功率、温度、进程与Host负载。任何阶段失败即停止，不覆盖已有输出或自动换机。

### 22.2 计费与显存解释范围

**Verified（测量实现）：** 普通计时保留每个隔离服务的配对CUDA event／同步wall、Host提交和末端等待。
新增QKV生产窗口起点在投影前；原生cache.update、Attention、输出projection及DMS分别记录。
producer／adapter准备、初始选择读回与Packing、首次Graph各子项、post和drain均保留；源ready等待单列而非免费。
首次JIT独立并不免除测量进程自身的冷库／构图长尾，所有样本保留。

**边界：** 每个计时进程有该生产模式的Full／Sparse共存，共同QKV生产只发生一次；不能给两路重复记为两次实际生产。
DMS费用区分必要预测／成熟与原生影子维护，不直接把全部约408—411µs当成Sparse必需，也不能将其免除后宣称整系统回本。
Host、event、profile活动可能重叠，不相加为总时延；两种模式各自的整轮shadow wall也不是单路模型生成时延。

显存专用进程没有另一个候选后端共存，也不启用逐服务计时栅栏；但仍包含原生模型、原生稀疏影子Cache／predictor、
三个抽样层的一个后端类型及其首次Graph准备。`incremental_peak`是相对模型准备后当前占用的差，
不等于纯后端私有分配或整模型稀疏部署显存；allocated与reserved分别解释。显存进程的wall不作为性能样本。
选择、输入、位置和生效边界以本轮完整验证为准；旧§18或§21的小规模结果不能替代本轮验收。

### 22.3 远端启动记录与当前状态

**Verified（资源／环境）：** 只读检查algorithm与algorithm_new；algorithm GPU4／5／7当时空闲，node01均有运行进程。
选algorithm GPU4（A100-SXM4-40GB，UUID `GPU-607c36f4-adec-9aa7-4d7e-76350597f445`），沿用既有Python3.12环境，
Torch2.10.0+cu128、Transformers5.0.0、Triton3.6.0、FA2.8.3.post1；启动脚本再次核对环境与空闲状态。
源码来自§21的`code_accounting_fix/`独立副本，仅同步本轮测量入口／测试修改，不覆盖旧快照、输入或结果。

- tmux：`kvzap:fixed-producer-perf-1126-gpu4`，窗口`@181`／pane `%184`。
- 远端根：`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261126_fixed_producer_perf_r1/`。
- 日志：`run/current_stage`、`run/stages.tsv`、分阶段log、`run/gpu_state.csv`和`run/gpu_process_samples.log`；终态写`run/exit_code`。
- 数据输入：同机`20261124_graph_long_decode_r1/inputs/`及原Qwen3权重缓存；没有重新收集或修改样本。
- 本地启动脚本：`analysis/experiments/co_design_kvzap_fixed_producer_perf_20261126_r1/run_remote.sh`。

**启动检查：** 两种模式的首次JIT及4K／4步验证阶段均已退出0；一次启动健康检查时正在`control_validate_257`，
尚未产生终态exit_code。这里只确认流水线正常启动，未将阶段日志当成完整结果验收。
**启动时状态（历史记录）：** 当时尚未取回最终结果，未作性能、显存或回本判断。后续完整结果如下；本轮没有重复启动或继续优化。

### 22.4 完整取回、正确性与首次JIT复核

**Verified（2026-11-26）：** algorithm任务于22:24:55北京时间退出0。34个阶段全部结束：2个首次JIT、
4个正确性阶段、16个普通计时进程、8个诊断进程、4个单路显存进程。34份摘要、528份原始trace、
冻结源码与全部运行日志已取回至
[`co_design_kvzap_fixed_producer_perf_20261126_r1/received/`](../experiments/co_design_kvzap_fixed_producer_perf_20261126_r1/received/)。
以下结论根据原始记录重新统计，不仅依据退出码或摘要中的PASS。

| 检查 | 结果与证据范围 |
|---|---|
| 4K／4步与257步实际FA数值检查 | 两模式合计48＋3084＝3132次通过；K/V精确对应、有限值、各自原误差门槛保持 |
| 固定出口生产一致性 | 783次QKV三元组逐值检查、789次最终DROP检查通过；没有修改threshold或生效边界 |
| 新旧轨迹与生命周期 | token、完整post bits／边界、数值检查记录及最终KV状态一致；全部context closed，call=N，post_version=2N+1 |
| 捕获与供给 | 每context一次capture、N次replay；固定路径外置供给提交为0、构图fill为4次，无未来KEEP表或QKV登记 |
| 样本完整性 | 每个bench／profile进程6966条服务记录、5418条源ready等待；三层初始化、257个step／post、finish及258个生产窗口齐全 |
| 独立首次JIT | 两种缓存分别0→12项；后续bench／profile／memory均12→12，正式计时未产生新增Triton编译条目 |
| trace原始证据 | 528份trace重新汇总的设备活动与摘要一致；短fill活动存在覆盖限制，见§22.5 |

1013个GPU状态样本均为原GPU4 UUID，采样记录中最多同时一个本任务GPU进程，34个阶段PID对应齐全。
显存使用17—17627MiB、GPU利用率0%—100%、SM时钟210—1410MHz（中位1410）、显存时钟始终1215MHz，
温度36—59°C；低利用率／低时钟包含阶段间空闲。没有看到采样时的同卡并发任务，
但这些采样不能排除短暂干扰，不能单凭它们将Host长尾归因于外部占用。所有冷启动与长尾样本保留。

### 22.5 稳态改善来自哪些操作

**Verified（普通计时）：** 每组先对U2—257的256次`step＋post`取均值，再对8组取中位数；单位µs，表内为同步wall／配对event。
该窗口包括后端当前输入供给、更新、Attention、post及其计时同步，**不包括源QKV／DMS生产**。
event区间也可能包含GPU等待Host继续提交的空隙，不能等同kernel活动之和。

| 层 | 原融合Full | 原融合Sparse | 固定出口Full | 固定出口Sparse |
|---|---:|---:|---:|---:|
| 0 | 166.376／145.018 | 156.720／135.712 | 104.170／83.182 | 84.271／62.846 |
| 17 | 167.173／146.150 | 168.837／147.674 | 95.403／74.422 | 93.256／72.308 |
| 35 | 182.748／161.838 | 156.223／135.118 | 95.981／74.662 | 81.244／59.944 |

固定相对原融合，Full的配对组降幅中位数为37.41%／42.87%／47.61%，Sparse为46.49%／44.75%／48.13%，
两类均24/24个层×组改善。固定Sparse相对同轮固定Full快18.27%／1.90%／15.26%，各层8/8组更快；
原融合Sparse对应为快5.52%、慢0.86%、快14.75%。百分比取配对组比例的中位数，不直接用表内中位数相除。
层17也出现了稳定但较小的后端优势；这还不是整模型每token生成时间。

**Verified（提交与设备证据）：** 两模式各96个稳态trace选点中，原融合为96次外置`cuLaunchKernelEx`加96次`cudaGraphLaunch`，
固定出口只剩96次`cudaGraphLaunch`。原fill仍在Graph内执行，没有删除必要供给搬运。
普通计时的step Host提交窗口，Full约102—118µs降至28—37µs，Sparse约106—107µs降至28—30µs。
post仍约Full27µs、Sparse32µs，未因单次Graph消失。

| 设备活动中位数，µs；原融合→固定出口 | 层0 | 层17 | 层35 |
|---|---:|---:|---:|
| Full Attention | 32.208→32.000 | 32.048→32.208 | 32.082→32.304 |
| Sparse Attention | 14.081→14.000 | 24.768→24.384 | 12.368→12.320 |
| Full局部更新／发布kernel合计 | 4.560→4.576 | 4.544→4.448 | 4.464→4.480 |
| Sparse局部更新／发布kernel合计 | 4.128→3.968 | 3.888→3.904 | 4.032→3.904 |

**分析（由上述源码与实测推断）：** Attention与局部更新设备活动基本相当，主要改善是把动态供给的Host参数处理／提交
移入固定地址Graph执行，减少逐步交接与启动费用。Full也获得很大通用改善，不能将全部降幅称为Sparse专属收益；
例如层35的Sparse相对Full绝对稳态余量并未扩大。

**Unknown（诊断限制）：** 每层／路径16个稳态trace选点中，fill仅4个U2选点捕获到活动，U128／130／257未记录到；
两模式各为24/96。已观察的fill中位数为原Full约2.45—2.48µs／Sparse3.02—3.25µs，
固定Full1.87—1.90µs／Sparse2.67—2.86µs；不能把未捕获点记为零，或由此宣布完整GPU活动预算闭合。
profile中的Host跨度受插桩明显扰动：外置fill的约394—432µs与固定Graph提交的约348—373µs不能和普通bench混算，
也不能据其差值宣称省掉数百微秒。上表稳态结论来自独立普通计时。

### 22.6 初始化、首步及257步后端完整账

**Verified：** 下表为8组算术均值，单位ms；每一项包括初始化、全部257个step（含首次Graph）、全部post及finish。
它是三层抽样的隔离后端服务账，不含QKV／DMS；没有删去冷样本，也没有把首步替换成稳态。

| 层 | 原融合Full | 原融合Sparse | 固定出口Full | 固定出口Sparse |
|---|---:|---:|---:|---:|
| 0 | 296.440 | 311.301 | 278.085 | 288.451 |
| 17 | 45.545 | 63.746 | 27.232 | 43.689 |
| 35 | 49.004 | 57.471 | 26.658 | 39.377 |
| 三层合计 | 390.989 | 432.518 | 331.975 | 371.517 |

固定Sparse仍比固定Full分别多10.366／16.457／12.719ms，合计多39.542ms；原融合合计差41.529ms。
所以后端本身明显改善，但本轮257步尚无稳定回本。层17／35完整账均0/8组胜出；层0为4/8，受首位冷启动归属控制，不能称稳定优势。
原融合与固定两类的三层合计Sparse−Full组差均呈正负交替；固定为约−453至＋522ms。
这里的均值用于保留全部冷费用并平衡首位顺序，**不是各路径独占冷进程的部署时延**。

| 初始化均值，ms | 层0 | 层17 | 层35 |
|---|---:|---:|---:|
| 原融合Full | 7.751 | 0.260 | 0.266 |
| 原融合Sparse | 22.417 | 18.160 | 15.476 |
| 固定Full | 4.813 | 0.277 | 0.281 |
| 固定Sparse | 18.747 | 17.609 | 16.537 |

固定Sparse三层初始化约52.893ms，Full约5.371ms；初始选择、Packing与状态创建仍存在。
独立profile中初始选择读回约0.49—0.80ms、CPU初始计划约3.2—4.6ms、包含子操作的初始Paged状态创建约12—16ms；
固定出口绑定约0.06ms。这些是有嵌套的诊断跨度，不相加为普通初始化账，也不把本次初始化波动归因于未改动的Packing优化。

**Verified（首次费用归属）：** 每个进程层0首先执行的后端，原融合首步为479.002—494.848ms，
其中Graph窗口仅17.980—19.715ms；约460.834—476.168ms位于Graph外的首次供给执行范围。
固定出口首步为478.063—495.679ms，其中Graph为477.959—495.576ms，主要落在预热范围469.420—485.665ms。
层0两个后端首步相加再取组均值，原融合494.434ms、固定494.627ms，几乎不变。
因此本轮主要是把约0.48秒进程冷启动从Graph外移入Graph预热，不能说新设计多出／省掉了这半秒，
也不能称它为纯GPU构图或KV算法必要成本。独立首次JIT已隔离，但进程自身冷执行没有因此免费。
层17／35首步均值约1.7—2.3ms。尚未独立验证半秒冷启动内部各库／模块加载的精确占比。

### 22.7 生产者费用及完整计费的缺口

**Verified（普通计时）：** 下表与§22.5相同统计方式、单位µs、wall／event，均为U2—257逐层生产窗口。
QKV从投影前到cache.update前，DMS覆盖setup／predictor／maturity／原生mask维护／ratio。

| 层 | 原QKV | 固定QKV | 原DMS | 固定DMS |
|---|---:|---:|---:|---:|
| 0 | 456.786／444.024 | 476.407／463.812 | 422.513／411.998 | 443.916／433.260 |
| 17 | 450.127／437.214 | 467.982／455.254 | 419.027／408.406 | 439.598／428.966 |
| 35 | 447.093／434.202 | 469.431／456.710 | 420.220／409.410 | 441.489／430.846 |

新QKV与DMS窗口各增加约18—22µs；生产者费用没有免费消失。固定输出适配与发布检查是源码中的新增工作，
但本轮没有逐函数消融，不能将全部增量精确归因到某一个检查或out算子。

| 三层／全部Prefill与257步的已记录来源费用，8组均值ms | 原融合 | 固定出口 |
|---|---:|---:|
| QKV生产 | 528.824 | 542.465 |
| 当前DMS生产（含影子维护） | 444.597 | 466.070 |
| producer adapter准备 | 2.790 | 11.977 |
| producer关闭 | 0.068 | 0.042 |
| 原生press／predictor准备 | 66.669 | 67.812 |
| 共同source-ready等待，单列 | 185.483 | 184.392 |

QKV与共同adapter在进程内只生产／准备一次，不按实际共存的Full／Sparse重复计费；adapter局部计时是总准备的子项。
DMS有Sparse所需预测，也含当前影子实现的mask／ratio维护，不能将全额视为算法必要下界；Full不承担稀疏预测义务。
模型／tokenizer加载均值约4.94／4.97秒是共同准备。整轮双后端影子wall约16.685／16.637秒，
还包括原生模型与未改层，不能据其差值声称候选整模型加速。

为展示生产费用的影响，记B为§22.6后端完整账、Q为QKV、A为adapter准备与关闭。
三层`B+Q+A`在原融合Full／Sparse为922.671／964.200ms，固定为886.459／926.002ms；
这是为每个候选分摊同一份共同生产费用后的**部分账**，两列不能相加成实际进程费用。
若对Sparse再加入当前测得的全部DMS与press准备，原Sparse为1475.466ms、固定Sparse为1459.883ms；
该归属示例仍不支持Sparse超过对应Full。它包含可分离的影子维护，且不是单路线上实测总时延，不用其比值外推真实系统差距。

**Verified（本次发现的计费缺口）：** 冻结
[`run_kvzap_live_comparison.py`](../experiments/co_design_kvzap_fixed_producer_perf_20261126_r1/received/code/tools/run_kvzap_live_comparison.py)
的`on_post`在每个`_service(..., "post", ...)`结束后才调用`producer.commit_post(self.call)`（约260—263行）；
冻结[`sparse_kv_producer.py`](../experiments/co_design_kvzap_fixed_producer_perf_20261126_r1/received/code/kvpress/research/sparse_kv_producer.py)
的`commit_post`仍执行owner、reader与版本检查／提交。DMS窗口在`native_ratio end`关闭，之后才进入device_callback，
所以最终commit不在DMS计时中，也不在逐路post中；只被整轮shadow wall覆盖。外围callback分派同样不能假定零成本。
这修正了§21.3／§22.2“每项已有完整归属”的过强理解：补齐了QKV生产，**尚未完全闭合生产者最终发布链的细分计费**。

**Unknown：** 最终commit及外围分派的独立成本、单路线上同步方式与净时延尚未建立。
不能把上述部分账称为“全部在线费用”，也不能将整轮双后端shadow wall硬分给一条路径。
已经记录的初始化、首步、后端与生产费用没有给出Sparse净胜Full的证据；缺项不能用于推断反向收益。

### 22.8 独立单路显存结果

**Verified：** 各显存进程只有一个类型后端，三层、相同原生模型／影子Cache／predictor准备边界。
单位MiB；增量峰值相对模型准备后的当前allocated，不是纯后端独占分配。

| 路径 | allocated峰值 | reserved峰值 | allocated增量峰值 |
|---|---:|---:|---:|
| 原融合Full | 16843.714 | 17066 | 1219.108 |
| 原融合Sparse | 16808.665 | 16970 | 1184.059 |
| 固定出口Full | 16843.751 | 17066 | 1219.145 |
| 固定出口Sparse | 16808.702 | 16970 | 1184.095 |

两种版本Sparse相对Full的allocated峰值都少35.049MiB，reserved少96MiB；reserved包括分配器粒度，不能当实际KV payload。
固定相对原融合，两路都只多38400B＝37.5KiB峰值，与小型固定出口相符，但不把allocator结果强等同于逻辑payload。
三个出口逻辑payload共36888B，现有KV池布局／容量未改。
Full三层KV池合计51.0117MiB；Sparse层0／17／35分别2.750／10.750／2.125MiB，合计15.625MiB，
比Full少35.3867MiB。此容量节省来自已有Sparse布局，不是本次Graph改动创造的。
全过程仍保留原生模型与Cache，不能由约16GiB进程峰值或三层池差外推整个模型部署压缩率。

### 22.9 比较公平性、验收结论与停止点

| 验收问题 | 本次结论 |
|---|---|
| 原选择、位置、生效边界与真实输入是否保持 | **Verified**：同输入／模型／阈值／环境，完整实际FA与生产逐值检查通过 |
| 原融合与固定出口的后端是否对称可比 | **Verified（限定范围）**：同一GPU、8组模式与路径平衡、全部样本保留；Full也采用固定出口与单次Graph |
| 后端稳态是否改善 | **Verified**：Full与Sparse各24/24层×组改善；固定Sparse相对固定Full三层均8/8胜出 |
| 初始化和首次Graph是否免费或被隐藏 | **Verified**：均保留；约0.48秒冷费用转移到Graph预热，首位轮换；不能视为单路部署冷请求账 |
| 首次JIT是否隔离 | **Verified**：独立冷缓存阶段；正式阶段缓存条目不增长，进程冷启动仍保留 |
| 当前257步是否完整回本 | **未达到**：后端完整账尚未稳定胜Full；加入当前生产费也无正收益证据 |
| 是否已完成全部在线费用的公平对照 | **Unknown／未闭合**：末端commit未细分、共享费用归属与影子维护需区分；没有单路接管模型的TPOT |
| 显存是否可比 | **Verified（限定范围）**：四个独立单路进程与相同边界；只证明三个抽样层和当前影子进程的峰值 |
| 是否证明专用硬件收益 | **Unknown**：本轮证明软件生产／消费合同能减少Host交接费用，未测硬件增量、能量或真实部署收益 |

**当前结论：** 固定地址生产出口与一次后端Graph使真实输入下的执行明显更轻，说明交接／提交组织确实有可量化影响；
但相同通用改进同样帮助Full，初始化和前端费用也不能忽略。不能从后端稳态转正宣布系统回本，或假设增加输出长度必然回本。
**本轮停止点：** 仅取回、独立复核、源码核对和更新本地记录；保留所有冻结基线、现有执行代码与依赖，
不补跑、不优化、不接管模型、不进入硬件实现。计费缺口与trace限制如实登记，后续工作等待用户决策。

## 23. KVzap选择前端职责、费用与评分并行审查

### 23.1 授权范围与证据

**Verified（只读审查，2026-11-26）：** 按用户要求检查预测、W128窗口／成熟判断、原生mask维护及交接费用，
评估评分并行与最小调整。这里的“选择前端”是当前`DMSPress(press=KVzapPress(...))`组合，
不是新增另一种训练DMS算法；KVzap负责评分，DMSPress负责窗口和阈值执行。

依据是§22归档的`analysis/experiments/co_design_kvzap_fixed_producer_perf_20261126_r1/received/`：
8组×2模式普通计时、4组×2模式诊断及冻结`code/`。本轮只解析已有JSON、阅读源码和官方接口，
不重新运行任何模型或GPU操作。相关8个当前文件与冻结副本逐字节一致：base／kvzap／dms press、attention_patch、
producer、live、slot_reuse_triton及live comparison入口。没有新增哈希清单或改写原结果。
安装环境仍以已归档`run/environment.txt`和§20远端源码调查为依据；本轮未重新访问远端安装目录，
不将本地其他Transformers版本当成远端5.0.0证据。

以下源码行号对应上述冻结版本：

| 源码位置 | 已确认的职责与计费边界 |
|---|---|
| `kvpress/presses/kvzap_press.py:49—55,87—99` | 原MLP为Linear／GELU／Linear；`score`仅使用Attention输入hidden states，每次先`.to(device,dtype).eval()`，再前向和transpose |
| `kvpress/presses/base_press.py:37—40,198—203` | `is_prefilling`将GPU标量`.item()`转为Host bool；选择逻辑注册在self_attn的forward结束hook |
| `kvpress/presses/dms_press.py:96—164` | 读取输入／位置、评分、Decode score FIFO拼接、取最老score、执行原`< threshold`；fixed模式原比较写稳定DROP |
| 同文件`:166—213` | `where`形成新DROP索引并拼接累计索引，统计压缩率；这些阶段结束后才调用device_callback |
| `kvpress/attention_patch.py:68—82` | 下一次原生Attention按累计索引生成／写入fake key；不在上述DMS窗口内 |
| `tools/run_kvzap_live_comparison.py:62—89,138—161,287—307` | 普通同步wall／event；profile中额外记录五段Host／event；raw trace只包initialize／step／post，没有包DMS producer |
| 同入口`:221—263` | 前端callback与源ready等待、逐路post、最后共享`producer.commit_post`有不同边界；最终commit仍未独立计时 |
| `kvpress/research/sparse_kv_live.py:239—281,325—335` | Sparse post校验／借用DROP／提交版本；Full post仅确认生命周期，不做稀疏选择 |
| `kvpress/research/sparse_kv_live_triton.py:34—41`；`sparse_kv_slot_reuse_triton.py:10—33` | 下一步Graph内DROP转KEEP、槽写入／复用与长度发布，已经计入后端step |
| `kvpress/research/sparse_kv_producer.py:27—52` | 当前固定出口有owner、当前版本和全部Reader检查，仅支持同stream；直接跨stream调用不符合现合同 |

### 23.2 现有时间到底证明了什么

**Verified（原始普通计时重新汇总）：** 对每组U2—257取均值，再取8组中位数，单位µs／层／步。

| 层 | 原融合选择前端wall／event | 固定出口选择前端wall／event | 固定Full post wall | 固定Sparse post wall |
|---|---:|---:|---:|---:|
| 0 | 422.513／411.998 | 443.916／433.260 | 26.590 | 31.803 |
| 17 | 419.027／408.406 | 439.598／428.966 | 26.975 | 31.791 |
| 35 | 420.220／409.410 | 441.489／430.846 | 27.073 | 32.144 |

前端窗口包括setup到ratio，**不包括**下一步Paged写入、Attention、逐路post、最终producer commit及单列ready等待。
post已在§22后端`step＋post`中计费；不能把约32µs再次加入后端总账。Full的post是测试合同中的读者／版本确认，
不是Full需要运行predictor。固定Sparse约32µs post中，Host提交窗口约25.3—25.6µs、末端计时等待约6.4µs；
没有新增KEEP发布kernel，KEEP取反在下一步fill完成。剩余提交检查不等于零成本，也不是32µs纯设备执行。

**Verified（既有诊断数据重新汇总）：** 每模式4组，每组每层256步；两模式共6144条稳态前端记录。
下表为各层“4组步均值的中位数”的范围，单位µs，不混入Prefill或U1。

| 诊断分项 | 原融合Host区间 | 固定出口Host区间 | 固定出口event区间 | 源码上包含什么 |
|---|---:|---:|---:|---|
| setup | 83.6—84.1 | 82.9—83.7 | 80.8—81.9 | 取kwargs／Cache，位置Tensor运算，Prefill判定及其标量读回 |
| predictor | 204.6—206.8 | 205.0—208.0 | 204.8—208.4 | 每次`.to().eval()`、原MLP调用、transpose，以及提交间隙 |
| maturity | 84.9—85.4 | 104.8—105.2 | 104.0—104.5 | FIFO cat／切片、原比较、固定出口provider与校验、成熟位置运算 |
| native mask | 137.4—138.5 | 137.6—138.4 | 136.9—137.8 | 动态索引生成、偏移、累计历史索引cat |
| ratio | 10.1—10.2 | 10.0—10.3 | 10.0—10.3 | 长度与压缩率统计 |

同一诊断模式的整个前端wall为原融合567.5—571.1µs、固定586.4—591.7µs；
未落入五段Host子项的提交区间约38—39µs，另有约7µs末端等待。各项独立取中位数不要求相加等于总中位数。
诊断增加了每阶段event与Python记录，运行环境也可能波动；它明显不同于普通约419—444µs，
**不能从444减去诊断mask的138，或将诊断predictor的205称为纯MLP时间**。
固定maturity诊断比控制高约20µs，与新增provider／检查／out比较路径一致，但尚无逐函数消融，不能全部归因到一个函数。

**Unknown（证据缺口）：** 8个profile的前端均没有raw kernel trace；现有528份trace只覆盖后端服务。
event区间包含CPU发射间隙及可能的同步等待，Host区间也包含提交与等待，二者接近不证明“全部在GPU计算”或“全部是CPU”。
现有数据不能给出原MLP纯kernel时长、`.to().eval()`独占时间、window／mask各算子的可消除时间，
更不能用`wall−event`当纯CPU开销。约440µs是当前执行窗口，不是算法计算下界，也不是可以全部靠并行隐藏的GPU活动。

### 23.3 预测与W128：必要语义和实现选择

**Verified（当前源码）：** predictor使用`kwargs["hidden_states"]`，即该层Attention的输入；
不是Attention输出、其他层hidden或原生Cache中的K/V。选定MLP即使接口接收keys／values／attentions，也没有读取它们。
每条新记录只评分一次；成熟时读取旧分数，不重跑128条记录的预测。

| 工作 | 必须保留的内容 | 可以研究的实现调整（Proposed） |
|---|---|---|
| 原MLP评分 | 同层同输入、原权重、dtype、运算与最终选择；不能换近似模型或阈值 | predictor device／dtype／eval准备在初始化完成，稳态直接调用已准备的层模块 |
| 运行阶段与身份 | 请求／层／call、原位置及首次Prefill边界 | 首版单请求连续Decode已知call和长度，避免每步从GPU读取Prefill bool；不适用于任意resume／chunked Prefill |
| score等待成熟 | 新记录分数在W128内保存，到原成熟边界使用 | 固定H×128 score环形缓冲，替代每步`cat`出H×129后再切片 |
| 成熟比较 | 原`score < threshold`，包含原dtype与比较规则；成熟KEEP不撤销 | 只比较本步出窗口的H个旧分数，写既有固定DROP；不扫描成熟历史 |
| 发布 | post(t)只被U(t+1)消费，原位置／版本一致 | 复用现有固定DROP／post合同，补齐最终commit的费用归属 |

`.to()`每步被调用不等于每步重新上传权重；已在目标device／dtype时仍有调用及模块处理，但实际占比未知。
首次Prefill包含真实权重迁移／dtype转换，把准备前移必须保留这笔启动费用。
当前score FIFO的Decode payload有界为H×129，**不会随整个输出长度无限增长**；它的问题是小Tensor反复分配／拼接／提交，
不能当成大量KV搬运瓶颈。相反，原生累计mask索引的长度会随DROP累计增长，两者需要分开。

**Proposed（固定窗口的最小等价次序）：** 保留原Prefill评分与成熟前缀选择，初始环按原位置保存Prefill最后128条score。
设Prefill长度L、Decode t从1开始：本次新记录位置`L+t−1`，post(t)成熟位置`L+t−129`。
在原post边界读取环中最老score并比较，之后用本次新score覆写该环槽并推进索引；不能先覆写再比较。
U(t)仍消费D(t−1)，对应成熟位置`L+t−130`；U1沿用初始Packing，无额外Decode DROP。
终态post(N)仍发布，不虚构U(N+1)。最小状态为有界score环、一个环索引、当前score／DROP及现有版本元数据，
与未知最终输出长度无关；不恢复未来KEEP表、不做早期DROP生效，也不新增全局生命周期体系。
score环属于算法前端内部状态；统一后端仍只接收最终选择结果，不接score、不重新判断阈值。

**Verified（职责区分）：** C后端的近期槽映射是物理位置管理：KEEP保留旧槽并追加新KV，DROP用新KV复用对应旧槽，
后续发布有效长度。它采用129项近期映射以配合延迟生效，保护策略仍是W128。
score环与KV槽映射用途不同，不能合成一份含糊的“128窗口”；本轮不改变C映射、KV布局、供给／更新kernel或Consumer。

### 23.4 原生mask与交接：哪些仍需要，哪些不应强加给候选

**Verified（源码与官方接口）：** 前端`torch.where(drop)`采用单参数动态索引形式，随后可能拼接全部历史DROP索引。
该形式等价于`nonzero(as_tuple=True)`，CUDA上的nonzero需要Host／Device同步，
见[PyTorch2.10 where](https://docs.pytorch.org/docs/2.10/generated/torch.where.html)及
[nonzero说明](https://docs.pytorch.org/docs/2.10/generated/torch.nonzero.html)。这解释了为何小8-head决定也可能引入同步，
但没有证明诊断mask跨度全部来自该同步。

必须分开两项原生支撑：

- 当前post中的累计mask索引生成／合并及ratio，在前端DMS窗口内。
- 后续原生Attention的fake-key生成与历史K改写，在`native_shadow/attention`窗口内，不在DMS窗口。

候选Paged Consumer只读取有效KV及长度／页表，不消费累计DROP索引或fake key。
**Proposed：** 候选正式前端只需发布最终决定，不必维护原生累计mask和每步压缩率；必要位置、有效长度与Attention语义仍保留。
当前影子模型还用原生mask驱动生成，所以本轮不能直接关闭它，否则模型轨迹及后续真实hidden／QKV都会改变。

**Proposed（避免重复生产的最小边界）：** 同一实际评分／成熟结果只生产一次，同时供给候选后端与原生mask观察者。
原生索引维护和fake-key路径作为明确单列、仍真实执行的影子支撑保留；验证时与冻结原评分／DROP对照，
性能路径不得悄悄再跑一遍predictor或使用预存未来决定。不得把原生维护排除出窗口后，直接宣称整轮wall减少同等时间。
候选未来接管模型才能验证不保留该支撑的真实在线费用；本轮不进入接管。

**Verified（交接账）：** DROP输出provider及其owner／reader检查在maturity内；逐路`publish_post`另在后端账；
最后共享`FixedProducerSlots.commit_post`与外围callback路由仅在整轮wall内，没有独立细分。
现有约32µs Sparse post也不是完整交接总和。形状／device／固定地址的部分检查可考虑初始化绑定保证，
但每次call／前驱版本、读者顺序、真实生产完成依赖与覆写安全仍须保持；本轮不把所有检查一律删除。
最小测量补充应包住最终发布／commit，标明各子段已归属哪里，不重复加到maturity或已有post中。

### 23.5 评分并行的可行性与最小依赖合同

**Verified（依赖）：** 当前MLP不等待本次Attention结果；同一Attention输入hidden就绪后，
QKV／Attention与评分在数据上可分支。当前出窗口旧记录的score早已保存，新的score并不是这个旧决定的数学输入。
这只是允许改变执行调度，不能改变何时发布／应用该决定。

**Proposed（首个并行候选）：** 只让“当前新score计算”在辅助stream上与主计算重叠，
score环更新、成熟比较、固定DROP发布以及C后端全部留在owner stream和原post位置。
比让整个DMS包装跨stream迁移更小，也避免原生mask与共享DROP多Writer。

```text
主stream：H(t)就绪 → QKV(t) → Graph[读取D(t−1)，更新，Attention] → 原生层输出
             │                                                        │
评分stream： 等H就绪 → 原MLP(H(t)) → 当前score就绪 ────────────────────────┤
主stream post(t)：等当前score → 读取旧环score／原阈值比较 → 更新环
                 → 原边界发布D(t)／提交 → 下一步Graph消费
```

最小安全要求：

1. predictor权重准备完成；辅助stream等待H(t)的真实ready event，保持输入存储活到最后一次评分读取。
2. 只使用该层同一份Attention输入，不改norm／dtype／算子形状；一次新记录一次评分。
3. 当前score的生产完成在post被owner stream等待；主路径不在分叉后立刻等待，否则没有重叠机会。
4. D(t−1)必须被当前Graph的所有消费者读完后才能覆写；辅助stream不直接写现有固定DROP。
5. 单个score槽若复用，下一次写入必须晚于上次post读取；保留必要引用／复用依赖，退出和异常排空两个stream。
6. 缓冲区保活与执行依赖是两件事；`record_stream`不能代替ready／reader完成依赖。

以上stream顺序与生命周期要求依据
[PyTorch2.10 CUDA streams](https://docs.pytorch.org/docs/2.10/notes/cuda.html#cuda-streams)。
当前producer／consumer的owner检查明确拒绝跨stream，**不能只加一个stream上下文就认为已经接通**。

**Unknown（性能）：** 没有并行trace，未知纯MLP活动能覆盖多少、是否与QKV争用SM／带宽，以及event／Host发射增加多少。
同stream把评分提前，只改变顺序，不构成GPU并行；也不能用约440µs前端wall当作可隐藏的评分时间。
当前同步隔离测量会切断重叠，未来并行判别必须另测从同一输入ready到本步输出及必要post完成的完整区间，
内部event仅作诊断，保持冻结串行口径作为控制。post仍在原边界完成；本方案不利用128步余量引入跨多步任务队列或批量预测。

### 23.6 建议的有界调整顺序与文件范围

**Proposed（先同stream收口，再做一次并行判别；本轮不实施）：**

1. **先补必要归因。** 在现有测量入口给MLP／窗口／mask选择少量独立设备trace，补最终commit与callback费用；
   普通性能测量保持无逐算子插桩，诊断单独运行。给出纯设备活动、Host提交／等待和整体wall，不能拼接不同模式的数字。
2. **同stream最小前端。** 初始化准备原predictor及固定运行信息；单token Decode用有界score环替代cat，
   仍以原阈值写相同固定DROP，接现有post／Graph合同。保留原Prefill和必要动态版本检查。
   先复用现有PyTorch算子与模块，不预设必须写新CUDA／Triton kernel，也不把预测网络纳入本次后端Graph重构。
3. **明确原生观察者。** 最终DROP只生产一次，原生mask继续维持当前轨迹并单列费用；
   候选核心不再依赖累计mask／ratio，测试支撑仍计入整轮实际wall。不能通过删除原生维护改变输入或制造免费收益。
4. **条件性并行。** 同stream版本通过等价性与完整计费后，仅比较§23.5的评分分支与其串行控制。
   如果MLP活动很短、争用或交接成本盖过收益，停止扩展并行；不继续逐点优化或直接推导硬件必要性。

有限修改入口应优先在现有`kvpress/research/sparse_kv_producer.py`和`tools/run_kvzap_live_comparison.py`内显式选择候选模式，
默认冻结模式不变；只有确有需要时为`dms_press.py`增加默认关闭的结果接入点，保持通用`KVzapPress`及其他算法行为。
首轮仍限定已验证的Qwen3／官方MLP、单请求连续Decode及层0／17／35，其余层沿用原生路径。
不修改C、Full／Sparse更新kernel、Consumer、KV布局、依赖、阈值／保护策略；不建立新的scheduler或全局Page Manager。
这只是后续实现范围建议，不是代码已经存在，也不承诺无需接口调整就能并行。

### 23.7 后续对照、验收与停止条件

**Proposed（未来授权实施时）：** 冻结§22固定出口串行前端为控制；候选先同stream精简，之后最多增加一个评分并行分支。
复用同一请求与4K／257场景，先短功能验证，再覆盖128步成熟与环回绕；不以历史3132次FA检查代替新前端验收。

- **语义：** 原输入hidden、score／最终DROP、成熟位置、post版本、后继Attention可见集合、K/V身份和数值保持；
  Prefill初始集合、首个Decode出生记录成熟、KEEP／DROP混合及terminal post均需覆盖。不放宽误差或改变原阈值规则。
- **生命周期：** 没有未来KEEP／QKV登记；当前score不被提前覆写；候选只有一次有效评分，D(t)不被U(t)使用；
  并行版本等待与排空可证明，不能靠每步全设备同步掩盖错误。
- **计费：** 原权重准备／搬移、score环分配与Prefill种子、首次Graph／JIT、评分／成熟比较、mask支撑、发布／commit、
  事件／等待／收尾和显存都保留。并行时量实际关键路径，不把各stream event相加，也不把“提前计算”当作零成本。
- **Full对称性：** 共同QKV、输入就绪、通用准备和计时方式对称；Full不承担predictor／DROP义务。
  仍为共同原生轨迹上的后端对照，不能把双后端影子整轮wall解释成独立Full或Sparse模型TPOT。
- **接受条件：** 新旧选择与输出正确，净改善在完整候选前端＋后端区间出现，初始化与测试支撑单列但不隐藏；
  仅移出计时窗口、重复评分或只缩短一个局部阶段不算通过。Full／Sparse相对差额单独报告。

**当前Unknown：** 纯MLP设备占比、逐项可避免开销、score环实际收益、移出重复准备后的前端费用、
并行争用与事件成本、最终发布缺项数值、真实模型接管后的无原生mask运行成本及系统回本条件。
现有证据支持一次有限的前端组织验证，不支持宣布predictor是算法瓶颈下界、并行必然获益或专用硬件已经必要。

**本轮完成与停止点：** 四项源码审查及既有计时解析完成，形成以上职责、费用边界和最小方案。
只修改本报告与项目总览；没有修改执行代码、运行测试／模型／GPU Benchmark、访问远端启动任务或调整依赖。
所有Verified均来自已有源码／实验或官方接口；新方案、并行执行及性能仍为Proposed／Unknown。

## 24. 选择前端归因测量：实现与远程启动

更新：2026-11-27。**范围：** 执行§23建议中的第一项归因补测，保持固定出口Full／Sparse及冻结普通计时。
只增加测量代码，不实施score环、模块准备前移、原生mask精简、评分并行或任何后端优化。
本节24.1—24.3保留实现与启动记录；2026-11-27已完成全部结果取回与离线复核，正式结果及限制见24.4—24.9。

### 24.1 测量实现与费用边界

**Verified（当前源码）：** 仅修改`tools/run_kvzap_live_comparison.py`及其现有测试，增加显式
`--frontend-attribution`，限定固定出口的validate／bench／profile。与§22冻结源码逐文件内容比较，
运行源代码中只有该测量入口不同；`dms_press.py`、KVzap predictor、生产者／更新kernel／Consumer未修改。
原`score`调用、`.to().eval()`、score拼接、阈值比较、保护规则、累计mask索引和ratio仍原样执行。
不产生未来KEEP表，不改变`post(t)`由`U(t+1)`消费的边界。

| 项目 | 本轮记录 | 解释与计费边界 |
| --- | --- | --- |
| MLP实际执行 | 原MLP临时forward hook的Host范围、CUDA event间隔、profiler关联的kernel活动 | 不替换网络或重算score；Host与event均可能含发射间隙，只有kernel活动是设备活动时长 |
| predictor准备／收尾 | `predictor_prepare`与`predictor_finalize` Host范围及关联设备活动 | 原`.to().eval()`在准备段，score视图处理在收尾段；首次Prefill权重迁移保留 |
| W128窗口与成熟判断 | 原`maturity`阶段Host／event及算子、kernel trace | 包含score拼接、成熟片段与原阈值比较、固定DROP出口准备；本轮不提前改成环 |
| 原生mask | `native_mask_maintenance`与`native_ratio`分列 | 累计mask索引属于此处；fake-key生成／改写仍在原生Attention窗口，不能称已在此单独测出 |
| 每路KEEP交接 | 原Full／Sparse `post`及既有细项 | 原样保留；包含每路发布与检查，不重复计入最终commit |
| 最终共享commit | `producer_commit.host_call_us` | 包住原`commit_post`，不新增CUDA event或同步；这是Host状态提交，不虚构设备时间 |
| callback外围 | `host_inclusive_us` | 含ready等待、所有路径初始化／post与最终commit；可检查外围余量，不能再加到上述子段 |

**Verified（归因方法）：** GPU kernel可能在Host调用返回后执行，因此通过CPU发射的correlation与External id
关联所属阶段，不按GPU时间戳是否落入Host区间判断。无法关联的活动显式保留为`unattributed`。
若选点没有捕获恰好一次MLP及真实MLP设备活动，门槛失败，不能把缺失记录报告成零GPU开销。
归因代码临时安装hook，退出时移除；原生选择输出由独立正确性对照核验。

**Proposed（本轮分析口径）：** Host调用范围是包含框架、发射及可能等待的wall跨度，不是纯CPU运算时间；
MLP event区间含设备空闲与发射间隙，kernel活动和event／Host相互重叠，不相加。
setup诊断Host范围还包含原计时器ready／begin开销；详细插桩的额外event、hook、profiler启停和导出保留在诊断整轮wall中。
所有诊断结果只用于定位，不替代无细分插桩的普通性能结果，也不直接外推为在线可消除时间。

### 24.2 正确性与普通计时控制

**Verified（本地已执行）：**

```bash
.venv/bin/python -B -m pytest -q tests/test_kvzap_live_comparison.py tests/test_dms_device_observer.py
```

结果为**34 passed**。包括实际GPU上的小型MLP输出不变、trace捕获／发射关联与hook移除，
最终commit在两路post之后且不增GPU等待，以及已有DMS原生选择／边界检查与后端功能检查。
这不等于Qwen3真实4K输入或远端Torch环境下的完整验收。远程启动脚本`bash -n`通过。

**Proposed（已提交执行的顺序，尚待完整结果）：**

1. 同一GPU与独立任务Triton缓存，单独运行冻结路径的首次JIT。无新执行kernel，之后共用已预热缓存。
2. 冻结入口与归因入口分别运行真实4K Prefill、4步和257步Decode。
   两者均对照§22原动态生产者proof，检查实际QKV、DROP、token轨迹、post与数值；再比较新旧KV终态。
   归因入口另外要求选点设备活动及全部callback／commit记录完整。4／257均通过才进入计时。
3. **8组普通对照：** 冻结入口的`bench`与新增归因入口的`bench`交替。
   后者只额外记录Host callback／最终commit时钟，不安装MLP hook、额外MLP event或profiler。
   组间模式顺序与层／步Full／Sparse顺序交叉，保留全部首步与长尾，观察轻量计时本身的影响。
4. **4组独立profile：** 选点`call=0,1,2,128,130,257`，覆盖Prefill、首步、稳定期、窗口边界和终步。
   记录三层0／17／35的前端设备trace和已有后端诊断。没有用profile数字替换普通计时的总账。

完整计费继续保留模型／tokenizer准备、press／predictor加载、生产者绑定、初始化Packing、首次Graph、
QKV生产、DMS、每步执行、post、同步与排空；新增最终共享commit和callback归因不改变原计费边界。
Full不被收取Sparse predictor义务；共同原生模型及双后端影子整轮wall仍不能解释为独立模型TPOT。
本轮不重复独立显存实验，不以双路径共存的显存值替代§22的单路显存对照。

### 24.3 远端环境、任务位置与验收状态

**Verified（启动前现场检查）：** `algorithm` GPU4／5／7无计算进程且各有40313MiB可用；
`algorithm_new`八张卡均有任务。本轮选择与§22相同的`algorithm` GPU4，
NVIDIA A100-SXM4-40GB，UUID `GPU-607c36f4-adec-9aa7-4d7e-76350597f445`。
现场导入确认Torch2.10.0+cu128、Triton3.6.0、FlashAttention2.8.3.post1、Transformers5.0.0，依赖未调整。
共享服务器状态仍可能变化，脚本每个独立阶段检查目标卡无外部计算进程且至少35000MiB空闲，否则停止；
运行中记录GPU状态、进程、主机load供结果复核。

- 远端根：`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261127_frontend_attribution_r1/`。
- tmux：`kvzap:8`，窗口`frontend-attrib-1127-gpu4`，window `@182`／pane `%185`。
- 启动脚本：根目录`run_remote.sh`；日志`run/launch.log`、逐阶段日志、`run/current_stage`、`run/stages.tsv`、`run/exit_code`。
- `code_frozen/`直接复制§22远端冻结源码；`code/`只替换本轮测量入口与对应测试。原结果不覆盖。
- 输入继续引用`20261124_graph_long_decode_r1/inputs/selected_request.jsonl`及官方predictor；
  请求`cached_book__row000000`，Qwen3-8B、seed42、threshold−4、W128、Prefill4096、B257／N257。
- 本地启动记录：`analysis/experiments/co_design_kvzap_frontend_attribution_20261127_r1/run_remote.sh`。

**Verified（启动后单次健康检查，仅运行状态）：** 00:10:01开始首次JIT，00:10:16结束；
冻结4步与归因4步入口分别于00:10:30／00:10:44返回PASS，随后进入`ordinary_validate_257`。
窗口仍在运行、环境记录正确；完整257步差分门槛与后续计时尚未完成，本轮不将阶段日志代替完整结果复核。

**启动时Unknown（后续实测见24.4—24.9）：** 原MLP纯GPU活动占比、Host与设备间隙、窗口／成熟及累计mask实际占比、
共享commit及callback外围成本、普通计时与轻量插桩偏差。未完成远端正确性与25个阶段的结果复核前，
不宣布精简或并行的收益，也不以诊断总时间替代已冻结性能基线。

**启动轮停止点（历史）：** 测量实现、本地验证、环境检查与远端启动完成。通知用户等待；不反复轮询，
不提前实施前端简化、评分并行或其他优化。完成后应先取回完整摘要／前端trace及普通控制，按本节范围解释归因。

### 24.4 完整取回、正确性与运行条件复核

**Verified（原始结果，本次仅离线复核）：** 任务于北京时间2026-11-27 **00:21:56**结束，exit0，25个阶段全部完成。
完整106MiB制品已取回本地
[`co_design_kvzap_frontend_attribution_20261127_r1/received/`](../experiments/co_design_kvzap_frontend_attribution_20261127_r1/received/)，
包括25份摘要、99份前端trace、264份后端trace、全部日志、GPU状态、运行源码及冻结对照；没有覆盖旧基线。
具体阶段及正确性门槛可查
[`stages.tsv`](../experiments/co_design_kvzap_frontend_attribution_20261127_r1/received/run/stages.tsv)和
[`correctness_gate.txt`](../experiments/co_design_kvzap_frontend_attribution_20261127_r1/received/run/correctness_gate.txt)。

- 两个入口各4／257步，共**3132次实际FA数值检查、1566次QKV逐值检查、1578次DROP检查**通过。
  新旧token、真实post／DROP、数值误差记录和KV终态一致；原误差门槛未放宽，不将Attention浮点比较称为逐值相同。
- 重新检查所有摘要的实际合同、覆盖与原生token前缀；首次JIT缓存条目0→12，正式bench／profile条目不增长。
- 99份前端trace逐份按原始发射关联重算，活动名称、计数、时长与摘要一致；每份均捕获一次MLP，
  没有未归属GPU活动。264份后端trace也从原始事件重算一致。普通性能不以trace存在代替正确性。
- 归因入口共10035条commit及10077条callback记录，逐阶段与层／步数对应；bench不包含MLP hook／profiler。
- 冻结与测量源码只有runner及对应测试不同，原DMS、predictor、固定出口、C布局、更新kernel、Consumer相同。
  普通对照仍实际执行冻结入口，而非仅关闭新入口标志后自称冻结。

**Verified（环境及公平性范围）：** 全部阶段同一algorithm GPU4／同一依赖，26次阶段前资源检查通过。
GPU／进程采样未见两个计算进程同时占卡，共25个任务进程；SM时钟最高／中位数1410MHz，温度35—58℃。
空闲采样也包括在状态文件中。Host仍共享，load1范围6.82—77.14；普通计时前几组load较高，随后下降，
该指标包含本任务与其他负载，不能据此精确归因某个长尾或宣称Host完全隔离。
8组模式顺序与Full／Sparse顺序交叉、全部冷样本与长尾保留。
日志有profiler逐cycle清理事件提示；各选点使用独立profile并即时导出，实际363份trace均在，不视为跨cycle累计证据。

### 24.5 普通计时控制：前端仍约0.43ms，不是trace中的1.5ms

**Verified（普通计时）：** 每组先对U2—257取均值，再取8组中位数；单位µs／层／步，wall／event配对。
`ordinary`为冻结入口，`attributed bench`只多Host callback／commit计时。下表前端含setup至ratio，
不含后端step／post、最终commit或source-ready等待。

| 层 | 冻结前端wall／event | 轻量归因前端wall／event | 轻量相对冻结的配对组wall变化中位数 |
| --- | ---: | ---: | ---: |
| 0 | 436.888／426.014 | 433.682／423.056 | +0.303% |
| 17 | 430.934／420.282 | 428.890／418.316 | −0.146% |
| 35 | 432.168／421.700 | 432.442／421.652 | +0.134% |

百分比按组配对后取中位数，不用两列中位数相除。该量级与§22固定出口约440µs一致，
没有算法／执行优化，不能将小幅波动称为提速。冻结前端Host提交窗口约424—431µs，末端计时等待约6.0—6.1µs；
Host提交内仍包含原生同步与GPU发射，不能称424—431µs全部是纯CPU计算。

| 层 | 冻结Full后端wall／event | 冻结Sparse后端wall／event | 轻量归因Full后端wall／event | 轻量归因Sparse后端wall／event |
| --- | ---: | ---: | ---: | ---: |
| 0 | 102.307／81.356 | 83.622／62.476 | 108.766／87.922 | 81.449／60.600 |
| 17 | 95.098／74.028 | 92.964／71.998 | 94.677／74.028 | 92.475／71.610 |
| 35 | 95.018／73.784 | 80.500／59.504 | 94.810／73.780 | 80.519／59.204 |

后端仍为`step＋post`，不加前端。冻结Sparse三层各8/8组稳态更快，配对余量分别约19.16／2.38／14.43µs。
轻量记录不是完全无扰动：例如层0 Full比冻结高约6.46µs，原因没有单独消融；不能把新入口当作性能改进版本，
也不能根据两个近似数字声称时钟记录零成本。结论以冻结普通计时为主，新增入口用于补缺项。

**Verified（完整账保留）：** 初始化、首步、全部257步和finish不删减，三层后端总费用的8组算术均值，
冻结Full／Sparse为333.280／347.081ms，轻量归因为335.504／345.283ms；仍未稳定回本。
冻结三层初始化为Full5.251ms、Sparse29.386ms；与§22不同的冷费用不能归因到本轮未实施的优化。
约半秒的首位冷执行仍随路径顺序转移，冻结三层Sparse−Full组差约−471至＋496ms，
平衡均值不是单路独占进程的冷请求时延。冻结QKV总窗口531.141ms、DMS442.187ms、press准备64.236ms另列；
双后端原生影子整轮wall均值16.198秒，不是候选单路模型TPOT。

### 24.6 常规分段诊断：哪些工作占据前端调用过程

**Verified（独立profile，尚未开启raw trace的步）：** 排除U2／128／130／257的trace选点，
每组剩余252个稳态调用取均值，再取4组中位数。单位µs，表内Host／event。
这些调用仍有分段event和观察hook，故不是普通计时的无扰动分解。

| 项目 | 层0 | 层17 | 层35 | 原源码工作 |
| --- | ---: | ---: | ---: | --- |
| setup | 82.420／80.564 | 81.850／79.851 | 81.973／80.050 | kwargs／Cache、位置运算、Prefill判定及标量读回 |
| predictor整体 | 211.712／212.079 | 207.530／207.672 | 207.396／207.611 | 模块`.to().eval()`、原MLP、transpose |
| W128与成熟 | 105.140／104.369 | 104.843／104.131 | 104.497／103.693 | score cat／切片、原比较、DROP出口检查、成熟位置 |
| 原生mask索引 | 137.491／136.649 | 135.707／134.810 | 138.641／137.984 | where／nonzero、索引偏移、累计索引cat |
| ratio | 10.116／10.135 | 10.113／10.139 | 10.473／10.524 | 长度、压缩率统计 |
| 前端完整诊断窗口 | 596.837／584.889 | 587.157／574.944 | 593.378／581.502 | 包含分段之间计时／记录和末端等待 |

前端诊断总窗口约587—597µs，明显高于冻结普通431—437µs，**不能从普通430µs中减掉诊断mask的138µs，
也不能把predictor整体207—212µs解释成MLP纯GPU运算**。独立中位数不要求各项相加等于总中位数。

### 24.7 原始前端trace：MLP实际GPU活动约17µs

**Verified（设备活动，诊断选点）：** 4组×4个稳态选点U2／128／130／257，每层16份trace取中位数，单位µs。
下表Host列只指这个**重插桩trace模式**，与24.6的分段event模式及24.5普通计时分别报告。
原始示例见
[`层17／U128 trace`](../experiments/co_design_kvzap_frontend_attribution_20261127_r1/received/attributed_profile_g0/frontend_traces/r0_l17_u128_frontend.json)，
汇总字段见各`attributed_profile_g*/summary.json`的`frontend_attribution.rows`。

| 项目 | GPU kernel活动：层0／17／35 | 同阶段GPU memcpy活动：层0／17／35 | trace Host范围：层0／17／35 |
| --- | ---: | ---: | ---: |
| predictor准备 | 0／0／0 | 0／0／0 | 170.031／166.860／163.435 |
| MLP调用 | 16.768／16.640／16.848 | 3.488／3.616／3.392（DtoD） | 230.435／219.205／212.821 |
| predictor收尾 | 0／0／0 | 0／0／0 | 9.530／9.190／9.380 |
| W128与成熟 | 9.984／10.000／10.096 | 0／0／0 | 177.286／172.450／176.736 |
| 原生mask索引 | 22.640／22.384／22.752 | 1.600／1.632／1.632（DtoH） | 249.435／241.510／234.425 |
| ratio | 0／0／0 | 0／0／0 | 13.240／13.444／13.230 |

**MLP：** 每个Decode trace包含两个线性层及GELU、第二层归约，共4个kernel；另有两次库内DtoD复制。
约17µs是kernel活动，加上已观察复制约20µs；MLP event跨度却为275.632／262.752／257.520µs，
主要不能解释成矩阵运算。Host范围包括框架／算子调用与提交，且被profiler放大。
准备段Decode没有设备活动，证实此处并非每步重新上传权重；不据此认为Python模块遍历和`.eval()`免费。
本轮未单独计`.to()`与`.eval()`，不能拆出各自准确的普通成本。

**窗口／成熟：** GPU活动可对应到score cat约4.11—4.19µs、原阈值比较约2.34—2.37µs、
两个成熟位置算子合计约3.49—3.58µs；Host还执行切片与固定DROP provider／owner／reader检查。
这仍是有界H×129 score处理，不是在GPU上重跑128条记录的MLP，也不是Paged KV的128条后缀搬移。

**原生mask：** GPU非零索引生成约10.5—10.6µs，索引偏移约2.0—2.1µs，三份历史索引cat约9.8—10.0µs；
另有一次DtoH约1.6µs及相应Host等待。trace内`where`调用约119—128µs，其中嵌套`nonzero`约103—112µs，
三次cat Host调用合计约45—50µs；嵌套时长不相加。这里复制的是累计**索引**，不是重复复制历史K/V。
fake-key生成／改写仍在原生Attention支撑窗口，本轮没有单独归因那部分。

**setup与同步：** 观测到Prefill判定的`aten::item`及DtoH，原生标量判断确实带同步；
此外诊断setup范围包括计时器ready／begin。setup kernel约4.2µs、DtoH约1.8µs，
Host范围却达686—1065µs，不能称其为在线必要setup费用。MLP、maturity准备等阶段没有观察到原生stream同步，
不能将其所有Host间隙都称为等待GPU；mask阶段有真实nonzero读回同步。

全部前端trace的kernel活动合计中位数约53.1—54.6µs，加memcpy约60.2—61.5µs；
相同trace选点的DMS总wall为1477.566—1548.401µs，远高于普通计时。
**这些数据支持“GPU实际算的工作量远小于当前调用／组织跨度”的定性归因，不支持把430−60直接宣布为370µs可消除CPU费用，
也不支持按17／430给出同模式精确占比。** 首个trace活动和进程冷路径保留，未以零值补缺失活动。

**Prefill单列：** 4组trace下整段4096-token MLP的kernel中位数为155.826／133.089／129.185µs，
准备段存在约414／424／431µs的设备复制；不能与单token Decode的17µs混算。
冻结普通Prefill DMS三层中位数为65.096／1.916／23.660ms，包含冷准备、原生选择与mask，不能称为纯MLP费用。
上述冷费用并未从完整账删除，本轮不对首次准备内部各项做新的优化归因。

### 24.8 最终commit与callback：计费缺口已补数值，不是主要瓶颈

**Verified（轻量bench）：** 每组U2—257取均值，再取8组中位数，单位µs／层／步。
以下记录没有额外commit CUDA event或同步，不使用重插桩trace里的Host数值。

| 项目 | 层0 | 层17 | 层35 |
| --- | ---: | ---: | ---: |
| 最终共享`commit_post` | 7.253 | 7.440 | 7.588 |
| Full post（已有后端子项） | 26.270 | 26.600 | 26.591 |
| Sparse post（已有后端子项） | 31.413 | 31.158 | 31.656 |
| callback前ready等待 | 3.597 | 3.593 | 3.578 |
| callback完整Host区间 | 91.653 | 91.833 | 92.909 |
| callback减去两路post、ready、commit后的余量 | 22.939 | 23.048 | 23.135 |

commit主要是owner stream、call／post版本、reader状态检查与Host字段提交，未新增GPU处理。
按全部257步，三层commit合计的8组均值为5.739ms；每层约1.9ms，必须记账，但远小于选择前端本身。
callback余量按同一次调用逐项相减后统计，包含Python分派／kwargs／计时器记录及结果登记，
不是已经证明可全部优化掉的单路在线成本。
callback同时包含两条实验后端及计时同步，不能把92µs全额加到某一条路径，也不能在已计post后再加一次callback。
共享commit不重复向Full与Sparse各收一份；它需要什么单路部署归属，仍须未来实际执行合同确认。

本轮补齐了§22的最终commit数值与callback外围观察，但仍是**隔离服务窗口及双后端影子**。
不将补计费描述为已经建立独立在线全模型总账或端到端回本。

### 24.9 瓶颈判断、未解决问题与本轮停止点

**Verified＋源码解释：** 原MLP不是每步花约440µs在GPU上计算；单token的MLP kernel约17µs，
当前整段前端普通wall约431—437µs。最突出的矛盾是大量Host／框架调用、细小算子提交、
阶段判断与动态索引读回／维护，将有限设备工作组织成了较长的逐步执行链。
predictor整体调用是分段诊断中最大的一项，但包含模块准备和Host提交；原生mask、成熟判断与setup也各占明显跨度。
最终commit约7.3—7.6µs是应补齐的小项，不是解释前端高成本的主因。
这些前端kernel与原生mask支撑不等于旧Paged Tail的40+通用kernel问题重新出现，后端A+C没有被改回旧实现。

**分析（证据支持的方向，不是本轮实施）：**

1. 初始化固定模块信息、避免Decode重复查询已知阶段、把score等待成熟组织成有界状态，均有源码依据；
   但普通总账中的可节省量尚未通过候选实现测出。不能把上述诊断Host时长直接写成收益预算。
2. 原生累计mask是影子模型维持原轨迹的支撑，和候选后端只需要当前DROP不同；有职责分离空间，
   但当前不能删除支撑后继续宣称同一原生轨迹／完整账。fake-key与模型接管尚未独立验证。
3. 只并行MLP GPU运算不能预先承诺隐藏整段0.43ms前端；观察到的计算加库内复制约20µs，
   与冻结后端Sparse节省的2—19µs已处在相同量级。评分Host发射能否提前、实际重叠、资源争用和event开销仍Unknown。
4. 当前证据更支持先厘清前端执行组织和支撑职责，不能由此证明需要专用MLP硬件、
   或认为只加速KV搬运／最终commit就能解决整体差距。本轮没有实施这些调整。

**仍为Unknown：** 无逐项插桩时MLP独立Host调用与各阶段的精确分解；初始化准备前移／score环的净收益；
单路实际必要的交接开销；无原生mask支撑的模型接管；评分并行的净改善；完整在线回本。
本轮解决了实际设备活动与最终commit缺测，并保留可比较的普通对照；未把上述Unknown升级为Verified。

**验收结论：** 归因测量完成、正确性及取回完整性通过；可据此判断当前开销主要在前端组织／发射与原生支撑，
无法从诊断直接给出可消除的精确百分比。本次仅取回、离线解析并更新本报告与项目总览，
未修改执行代码、未新增GPU实验、未继续优化或调整依赖；冻结基线与原始记录全部保留。

## 25. 同stream选择前端：初始化准备与固定W128分数环

更新：2026-11-27。**范围：** 根据§23的有界方案及§24归因，仅调整选定层0／17／35的同stream前端，
先实现与小规模正确性验证；不评分并行、不修改A+C后端、不开展性能实验。原生mask继续驱动影子模型。

### 25.1 合理性与本次实现边界

**Proposed（研究判断）：** 该调整合理，因为§24确认了重复准备、阶段识别与小状态组织的实际调用成本，
且这些工作不要求改变评分网络或保留策略。但减少拼接并不自动等于执行更快；分数环仍需读写与提交，净收益待测。
不把§24的重插桩Host时间写成预计收益，也不把初始化前移当成费用消失。

**Verified（实现）：** 沿用现有文件，仅新增一个研究前端类和显式`--same-stream-frontend`选项：

| 文件 | 本次变化 |
| --- | --- |
| `kvpress/research/sparse_kv_producer.py` | `SameStreamKVzapFrontend`：初始化原MLP、固定分数环、当前成熟分数及顺序检查 |
| `kvpress/presses/dms_press.py` | 默认空的`selection_frontends`逐层接入；未选层仍走原路径；mask／ratio／发布原代码复用 |
| `tools/run_kvzap_live_comparison.py` | 候选绑定／清理、独立合同标识、初始化费用字段、原score／窗口验证门槛 |
| 现有两份相关测试 | 新旧分数、累计mask、两次环回绕、阈值规则和候选验证证据检查 |

`KVzapPress.score`、MLP结构／权重／dtype／阈值未改；既有QKV固定出口、KEEP交接、C槽复用、更新kernel、Graph和Consumer未改。
默认不启用新前端；原始源码和§24制品独立保留。

### 25.2 新旧执行差别与生命周期

**Verified（源码）：**

1. **初始化。** 在`press(model)`加载原predictor并建立固定生产者后，对选定层执行一次原模块`.to(device,dtype).eval()`，
   分配`[1,8,128]`分数环。真实BF16下每层2048字节；另有`[1,8,1]`成熟分数暂存16字节。
   仍使用原MLP计算，不将评分编入Graph、不更换CUDA／Triton算子或依赖。
2. **Prefill。** 原MLP对实际完整hidden评分；按原阈值处理成熟前缀，最后128条分数拷入环。
   原生mask和初始Packing继续使用同一最终DROP。原Prefill选择不改成近似、分块选择或提前裁剪。
3. **Decode阶段识别。** 使用现有`LivePair.call`及初始长度，确认连续单token调用与原生cache extent；
   不再从GPU `cache_position`取标量反复推断是否Prefill。仍有廉价Host分支`call==0`及必要顺序／owner检查，
   不宣称所有逐步状态检查都被删除。
4. **成熟与环更新。** 读取cursor指向的旧分数到16字节暂存，以原`score < threshold`写既有固定DROP，
   再把当前新score写入同一环槽，cursor按128回绕。当前score只评分一次；成熟时不重算历史记录。
   暂存使原trace callback在环槽覆写后仍能读取正确成熟分数；需要跨post保存的观察者自行复制。
5. **原生影子支撑。** 原where／nonzero、索引偏移与累计cat、ratio仍执行；没有删除累计mask，也没有替换原生Cache。
   这些cat是mask索引cat，和被移除的分数FIFO cat不同。fake-key仍由原生Attention路径处理。
6. **发布／消费。** `post(t)`成熟位置仍是`L+t−129`；同一次Attention已完成后才发布D(t)，
   下次`U(t+1)`消费；终态post仍保留。原DROP owner／reader检查、commit和排空保持。

候选的`DMSPress.scores_buffer[layer]`指向**物理分数环**，不是按原位置排序的FIFO；只有长度为128的原生元数据接口继续共用。
cursor由研究前端持有；校验按cursor恢复逻辑顺序，不在正常执行中反复重建有序Tensor。
仓库中已检查该字段的读者，当前仅DMS自身与相关测试使用；不为未知外部FIFO读者建立兼容复制。

**首版范围：** 单请求、完整Prefill长度>128、随后连续单token Decode、固定owner stream、已核对的Qwen3／官方MLP。
不支持任意resume、chunked Prefill、跳步／重新Prefill或跨stream迁移；不以取消检查的方式静默支持这些输入。
128分数环与C后端的129项近期KV槽映射是不同状态，后者保持原样。

### 25.3 计费保留与正确性检查

**Verified（源码计费位置，尚非性能结论）：** 原模块准备与环分配计入新增`selection_frontend_setup_wall_us`，
逐层`setup_wall_us`是其子项，不重复相加。Prefill种子拷贝、Decode成熟暂存／比较／环写回仍在`maturity`阶段；
原生mask与ratio保留独立阶段标签，fake-key仍在原生Attention账中。原commit／callback测量入口保留。
Full不被收取Sparse评分义务；共同影子轨迹与原先的后端服务窗口解释不变。

正常候选调用不执行原`KVzapPress.score`中的重复准备，而是直接调用已准备的同一MLP。
**只有validate模式**额外调用原`score`作为逐值oracle，并用原FIFO规则检查成熟分数、DROP和环的逻辑内容。
这些重复评分／FIFO、读回与比较不驱动算法，不能用功能验证运行估算稳态性能；也不能把它们隐藏到未来正式计时中。
新合同`selection_frontend=prepared_same_stream_w128_v1`要求独立分数与窗口证据，旧proof不能冒充新前端验证。

**Verified（本地）：**

```bash
.venv/bin/python -B -m pytest -q tests/test_dms_device_observer.py tests/test_kvzap_live_comparison.py
```

最终**38 passed**。新增CPU／实际GPU的192-token＋258步对照，逐调用比较原MLP输出、成熟位置／DROP、累计mask、ratio和分数逻辑顺序；
覆盖两次环回绕、post129的首个Decode出生记录成熟、阈值相等时KEEP及独立非有限分数比较规则。
检查环地址不变，非oracle候选没有重复`.to().eval()`、GPU Prefill标量读取或分数cat，也没有未来score表；
跳步与错误stream被拒绝。相关既有A+C GPU功能检查保留。
首轮新增proof测试误接旧测试尾部导致1项失败，已修正测试组织并完整重跑38项通过，没有以放宽算法检查解决。

### 25.4 真实模型小验证与当前状态

**Verified（资源检查／启动）：** 两台服务器均已检查；algorithm GPU4／5／6／7及algorithm_new GPU7空闲。
使用与§24相同的algorithm GPU4（A100-SXM4-40GB，启动前40313MiB可用），不切换依赖。

- tmux：`kvzap:9`，`frontend-check-1127-gpu4`，window `@183`／pane `%186`。
- 远端根：`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261127_same_stream_frontend_check_r1/`。
- 本地启动记录：`analysis/experiments/co_design_kvzap_same_stream_frontend_check_20261127_r1/run_remote.sh`。
- `code_frozen/`保留§24执行源码；`code/`只替换上述三个运行文件和两份测试。原输入／模型／结果不覆盖。
- 原请求／官方predictor，Qwen3-8B，seed42、threshold−4、W128、192-token Prefill、容量160。
  三种实现均运行4步和130步validate：原动态生产者、原固定出口、新固定出口＋同stream前端。
  只有功能动作，没有bench、profile、显存对照或性能阶段。

**启动时Unknown（后续结果见25.5）：** 真实模型新旧数值、token／post／终态等价性当时待复核；实际性能改善仍未知。
本轮不进入评分并行或进一步优化，不把本地小MLP检查当作完整模型证据。

### 25.5 真实模型结果、验收与停止点

**Verified（完整取回后重新校验）：** algorithm GPU4任务于北京时间2026-11-27 **10:50:37**结束、exit0。
全部六个validate阶段完成；6份摘要、日志、原始／候选源码及本轮缓存已取回
[`co_design_kvzap_same_stream_frontend_check_20261127_r1/received/`](../experiments/co_design_kvzap_same_stream_frontend_check_20261127_r1/received/)。
环境仍为Python3.12.12、Torch2.10.0+cu128、Triton3.6.0、FA2.8.3.post1、Transformers5.0.0，未改依赖。

| 功能检查范围 | 4步三实现合计 | 130步三实现合计 | 结果 |
| --- | ---: | ---: | --- |
| Full／Sparse实际FA数值检查 | 72 | 2340 | 共2412次通过，误差门槛未放宽 |
| 候选原score逐值核对 | 15 | 393 | 共408次，含各层Prefill；同hidden、同原MLP输出 |
| 候选成熟分数／DROP／环内容核对 | 15 | 393 | 共408次，按cursor恢复逻辑顺序与原FIFO一致 |

两种固定出口路径另共804次QKV逐值、816次DROP检查通过。三实现的生成token、逐步post／最终DROP、
每次Attention数值检查记录、初始与最终KV状态一致；后端仍逐值核对实际读到的K/V，未将浮点Attention输出宣称为逐值等价。
4步时cursor=4，130步时cursor=2；三层均固定2048字节score环＋16字节成熟暂存，
当前call／post／终态读者排空符合原合同，没有未来score／KEEP／QKV表。
功能门槛原始记录见
[`correctness_gate.txt`](../experiments/co_design_kvzap_same_stream_frontend_check_20261127_r1/received/run/correctness_gate.txt)，
候选逐层证据见
[`prepared_validate_130/summary.json`](../experiments/co_design_kvzap_same_stream_frontend_check_20261127_r1/received/prepared_validate_130/summary.json)。

**计费描述更正（不修改原结果）：** 取回复核时发现归档摘要通用`predictor_setup`文案仍沿用“首个Prefill懒准备”；
候选专属`selection_frontend_scope`、`selection_frontend_setup_wall_us`及逐层初始化记录已正确表示初始化准备。
当前runner已将通用文案按候选模式修正，未来候选归因文案也不再声称使用原FIFO；
这是摘要文字修正，不改执行或数值路径，不覆盖本次运行快照／原摘要，也未因此追加GPU实验。

**验收结论：** 同stream前端已实现，并通过本地及原Qwen3／官方predictor的小规模功能验证。
本次支持“原保留决策及post下一步生效可以在此组织下保持”，不代表已接管模型、所有层／请求都已覆盖或已获得性能收益。
原mask支撑、固定出口A+C、冻结基线与原数据均保留；全部准备和分数写回均有计费位置。
尚未测量普通运行下初始化、前端、影子支撑及整体服务的净变化；不根据validate中的oracle／同步费用比较快慢。
本轮到此停止，不做评分并行、GPU性能实验或额外优化。

## 26. 原固定出口与同stream前端：4K／257步同轮性能对照

更新：2026-11-27。**授权范围：** 在§25小规模功能验证之后，复用既有4K／257场景进行同轮测量，
Full／Sparse对称比较；只测量，不进一步修改前端、评分并行、A+C后端、选择规则或依赖。
§26.1—26.4保留测量合同与启动记录；全部结果已于2026-11-27取回复核，正式结果与限制见§26.5—26.9。
不沿用小验证的运行耗时推断加速，不将独立诊断分项拼入普通计时总账。

### 26.1 四条路径、普通计时与冻结边界

| 前端模式 | Full后端 | Sparse后端 | 运行来源 |
| --- | --- | --- | --- |
| `native`，原固定出口 | 既有固定出口Full Graph | 既有固定出口C Sparse Graph | §24冻结源码的`--fixed-producer` |
| `prepared`，同stream前端 | 相同Full Graph | 相同C Sparse Graph | §25实现，加`--same-stream-frontend` |

**Verified（源码／入口核对）：** 实际评分网络、阈值、W128、post下一步生效、原生mask、QKV出口、后端更新与Consumer保持；
新旧运行源码独立保存，不修改§24／25原制品。与§25小验证源码相比，当前runner只修正了候选摘要的计费描述文字，
包含“准备段不再执行`.to().eval()`”的说明，没有增加执行优化。

**Proposed（本轮比较合同）：** 两版各8组普通`bench`、4组独立`profile`，总计30个阶段，含2个首次JIT与4个正确性阶段。
两版普通计时均启用相同的`--frontend-attribution`轻量Host commit／callback时钟，**不安装MLP hook或profiler**。
这与§24的“轻量归因bench”口径一致；不是声称完全无计时开销，也不把它与历史无commit时钟的普通行直接相减。
同轮四路径在同一GPU／同一环境中按组交替；模式顺序按4组周期交叉Full／Sparse的层／步顺序。
所有首位冷启动、首步与长尾保留，不以稳态替换完整账。

### 26.2 正确性、JIT与诊断顺序

**Verified（本地预检）：** 本轮重新运行现有两份相关测试，**38 passed**；运行脚本`bash -n`通过。
前端执行文件与§25已验证快照内容一致；摘要说明修正已做语法检查，不改变运行数值路径。

**Proposed（已配置的远端顺序，完整完成状态待复核）：**

1. 原固定出口和新前端各用独立空Triton缓存完成一次单步`first_jit`，与正式计时隔离。
   首次Graph及进程冷执行仍会在各正式进程中真实计费；JIT预热不等于这些费用免费。
2. 两版分别运行真实4K Prefill的4步与257步validate。共同复用§22原动态生产者proof为校验参照，
   本轮新生成token、post／DROP、初始KV、实际Attention数值及终态必须相同。
   新前端额外逐值检查原score、成熟score／DROP和分数环逻辑内容，覆盖两次环回绕。
   4／257两组均通过后才进入正式测量，不能用§25的192-token小验证替代。
3. 两版各8组普通计时，使用各自新proof和首次JIT记录。正式执行关闭全部score／FIFO／Dense oracle，
   不用校验耗时作为性能结果。每组保留配对wall／event、Host提交／末端等待、初始化、首步及所有257步。
4. 两版各4组独立诊断，选点`call=0,1,2,128,130,257`；记录MLP／窗口／原生mask与后端实际活动。
   不将诊断Host或event跨度加到普通总账，也不把设备活动缺失填成零。
5. 最终对已有摘要做离线完整性检查：每个257步测量进程应有771条commit、774条callback，
   bench无前端trace行、profile有18行；新前端正式阶段oracle关闭、初始化字段完整，Triton条目不增长。

### 26.3 完整费用与避免重复收费

| 费用 | 保留位置及解释 |
| --- | --- |
| 模型／tokenizer、press／predictor加载 | 既有独立准备字段，保留共同冷费用；不把press加载强加给独立Full的算法义务 |
| QKV adapter与固定出口 | `producer_adapter_setup_wall_us`及关闭记录；逐层子项不重复加到总项 |
| 新前端准备 | `selection_frontend_setup_wall_us`；包括模块迁移／dtype／eval和分数环分配，逐层报告为子项 |
| Prefill选择与种子 | 原模式的首次懒准备仍在Prefill前端；候选种子写入仍在maturity，不能只比较Decode而丢掉前移费用 |
| KV初始Packing／状态 | 各路径initialize，保持源数据、输出布局及算法集合一致 |
| 首次Graph与每步后端 | 各路径step；首步包含原Graph准备／预热／capture，之后仍保留全部step及post、finish |
| 逐步选择前端 | 普通DMS总窗口包含setup、predictor、成熟处理、原生mask与ratio；分项仅由独立诊断说明 |
| 原生mask／fake-key | mask索引和ratio已在DMS内，不能再外加；fake-key仍在原生Attention支撑窗口，保留其实际费用与影子属性 |
| 最终commit | 两版都用相同Host时钟测量，共享最终提交只记一次，不给Full和Sparse各加一份 |
| callback与同步 | callback为含两路post／commit／ready的父区间；外围余量按同次调用扣除子项，源ready等待另列 |
| 整轮实际wall | 保留全部双后端影子运行、仪器准备和诊断开销；它不是独立Full／Sparse模型的TPOT |

**Proposed（结果解释）：** 先比较同轮普通前端及初始化的净变化，再比较同样供给下Full／Sparse的后端差额，
最后连同上述费用解释完整账。不能只看缩短后的前端窗口而忽略初始化，也不能将原生mask支撑当作零成本。
共同QKV、共享commit与callback父子区间有实际记录，但不硬摊出未经单路部署验证的端到端结论。
本轮不新增独立显存实验；GPU状态文件的占用采样不冒充单路径峰值。

### 26.4 远端资源与启动记录

**Verified（现场检查）：** algorithm GPU4／5／6／7空闲，各有40313MiB可用；algorithm_new GPU7也空闲。
选择与既有证据相同的algorithm GPU4，A100-SXM4-40GB，UUID `GPU-607c36f4-adec-9aa7-4d7e-76350597f445`。
现场导入确认Torch2.10.0+cu128、Triton3.6.0、FlashAttention2.8.3.post1、Transformers5.0.0；未改变依赖。
每阶段启动前检查同卡可用性；GPU状态、计算进程与Host load持续记录，保留共享Host可能影响长尾的证据。

- tmux：`kvzap:10`，窗口`frontend-perf-1127-gpu4`，window `@184`／pane `%187`。
- 远端根：`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261127_same_stream_frontend_perf_r1/`。
- `code_frozen/`是§24原固定出口源码；`code/`是§25候选加已说明的摘要文字修正。
- 本地启动脚本：`analysis/experiments/co_design_kvzap_same_stream_frontend_perf_20261127_r1/run_remote.sh`。
- 日志位于远端`run/launch.log`、逐阶段日志、`run/stages.tsv`、`run/current_stage`、`run/exit_code`；
  语义门槛为`run/correctness_gate.txt`，结束后的记录完整性检查为`run/accounting_gate.txt`。
- 输入仍引用`20261124_graph_long_decode_r1/inputs/`的原请求与官方predictor；
  `cached_book__row000000`、Qwen3-8B、seed42、threshold−4、W128、层0／17／35，Prefill4096、B257／N257。

**启动时Unknown（后续结果见§26.5—26.9）：** 4K完整正确性门槛及性能阶段仍待验收；初始化前移后总费用是否降低，
分数环的提交／写回是否抵消收益，原生mask成为多大瓶颈，Full／Sparse总账与回本条件均不能提前确定。
本轮只准备并启动上述对照，通知用户等待；不反复轮询、不评分并行、不继续优化。

**Verified（启动后单次健康检查，仅运行状态）：** 两版首次JIT、两版4K／4步入口均已返回PASS；
原固定出口4K／257步入口于11:03:07返回PASS，随后开始`prepared_validate_257`。
窗口存活、环境记录正确；新版完整语义门槛及后续测量尚未完成，不将阶段日志代替最终制品复核。

### 26.5 完整取回、正确性与证据复核

**Verified（原始结果及本次离线复核）：** algorithm GPU4任务于北京时间2026-11-27 **11:15:24**结束，exit0，
30个阶段全部完成。约140MiB制品已完整取回
[`本轮received/`](../experiments/co_design_kvzap_same_stream_frontend_perf_20261127_r1/received/)，
含30份摘要、144份前端trace、528份后端trace、全部日志、GPU状态、两套运行源码及独立JIT缓存。
运行顺序见[`stages.tsv`](../experiments/co_design_kvzap_same_stream_frontend_perf_20261127_r1/received/run/stages.tsv)，
远端门槛见[`correctness_gate.txt`](../experiments/co_design_kvzap_same_stream_frontend_perf_20261127_r1/received/run/correctness_gate.txt)和
[`accounting_gate.txt`](../experiments/co_design_kvzap_same_stream_frontend_perf_20261127_r1/received/run/accounting_gate.txt)。

- 本地重新检查全部摘要的合同、覆盖、终态与实际token前缀。新旧合同仅增加`selection_frontend`标识，
  请求、Prefill token、threshold−4、W128、B257、层0／17／35、Consumer、输入出口与C布局相同。
- 4／257步两版共**3132次FA数值检查、1566次QKV逐值检查、1578次DROP检查**通过；
  新前端另外通过**789次原score逐值、789次分数环逻辑内容检查**，覆盖两次回绕。
  新旧初始KV、post／DROP、数值误差记录与KV终态一致；本地另与§22原动态生产者proof核对token和post一致。
  保留原数值容差，不能将FA数值检查称为逐位一致。
- 全部context终态closed，post版本及下一步消费链正确；没有未来KEEP表或未来QKV登记。
  普通／诊断中的score和FIFO oracle均关闭，验证时的重复评分不进入性能账。
- 两套首次JIT各自0→12条目；之后正式计时条目不增长。首次进程冷执行、Graph准备仍留在正式账中。
- 24个bench／profile进程共**18504条commit、18576条callback**，每进程771／774条；
  普通bench无前端trace行，每个profile有18行，MLP hook仅在独立诊断安装。
- `code_frozen/`的Python文件与§24实际运行源码一致。候选执行文件与§25小验证一致，runner仅有已登记的摘要描述修正；
  原生mask、A+C后端、KVzap网络与依赖未在本轮改变。

**Verified／Unknown（trace完整性的额外限制）：** 672份trace逐份重算，已记录的GPU活动名称、计数、时长均与摘要一致；
前端没有无法归属阶段的已捕获GPU活动。**这不等于每个trace捕获了全部设备活动。**
新版U257的12份MLP trace只捕获3个kernel，缺少第一线性层GEMV；同一Host区间仍有两次`aten::linear`和4次kernel发射。
新版U2／128／130共36份则均捕获4个MLP kernel。库内复制也有发射数与已捕获活动数不一致的现象。
这是设备活动归因的缺口，具体捕获原因Unknown；不把缺项记零、不声称算法少算一层或复制已被消除。
后端短fill活动也并非每个选点都捕获，不能由4／5个已记录kernel推断执行路径改变。
原始PASS门槛只要求“观察到一次MLP及非零设备活动”，没有保证每个kernel齐全；本次复核将此限制明确补入。
正确性、独立普通计时及完整wall记录仍成立，纯设备成本结论只使用捕获充分的选点，且不声称全路径设备归因已经闭合。

**Verified（运行条件）：** 31次启动前资源检查通过，842条GPU状态采样和进程记录保留；
目标卡共30个实验进程，采样未见两个计算进程同时占卡。SM时钟中位数／最高1410MHz，温度34—58℃。
Host共享，load1全程5.06—53.56，普通计时阶段6.74—49.67；不能宣称Host隔离或把某个长尾精确归因于外部负载。
全部组、首步和长尾保留。状态采样最高17627MiB是模型与双后端共存的采样值，**不是单路径allocated／reserved峰值**；
本轮未增加独立显存测量。

### 26.6 普通计时：前端每步减少约32%，后端保持原有收益

**Verified（同轮普通bench）：** 每组先对U2—257取算术均值，再取8组中位数；下表单位**µs／层／步**，wall／event配对。
两版均只有相同的轻量commit／callback时钟，无MLP hook、分项event或profiler。
前端DMS窗口包含setup、原MLP、W128成熟处理、原生mask和ratio，不含后端或最终commit。

| 层 | 原前端wall／event | 同stream前端wall／event | 配对组wall降幅中位数 | 更快组数 |
| --- | ---: | ---: | ---: | ---: |
| 0 | 435.595／425.108 | 294.450／283.902 | 32.45% | 8/8 |
| 17 | 432.555／421.526 | 292.540／281.658 | 32.20% | 8/8 |
| 35 | 432.295／421.812 | 295.654／285.038 | 31.89% | 8/8 |

配对减少约141.323／138.752／137.579µs。Host提交跨度从426—430µs降至286—290µs，末端计时等待仍约6.0—6.1µs。
提交跨度包含框架调用、kernel发射及原生同步，不能把它全部称为纯CPU计算。
共同QKV生产wall从层0／17／35的467.295／463.115／461.308µs变为469.730／462.733／460.827µs，
没有相应数量级的生产费用转移；评分网络与实际score检查均保持。

| 层 | 原Full后端wall／event | 原Sparse后端wall／event | 新Full后端wall／event | 新Sparse后端wall／event |
| --- | ---: | ---: | ---: | ---: |
| 0 | 110.310／89.372 | 81.988／60.880 | 108.264／87.004 | 81.805／60.128 |
| 17 | 95.641／74.576 | 93.164／72.354 | 95.103／74.002 | 92.455／71.448 |
| 35 | 94.919／74.124 | 80.494／59.612 | 95.688／74.362 | 80.382／58.996 |

后端为`step＋post`。新Sparse相对同轮新Full的配对节省为**27.299／2.405／15.217µs**，
降幅25.25%／2.52%／15.84%，三层各8/8组更快。原版也各8/8组更快；本轮没有修改后端，
不能把Full或Sparse的小幅波动算作新的后端优化收益。特别是层0 Full存在Host／event长尾，全部仍进入均值。

**Verified（普通commit及交接）：** 最终共享commit的层0／17／35分别从7.668／7.413／7.651µs变为
7.174／7.612／7.641µs，三层全部257步总计8组均值从5.861ms变为5.788ms，基本不变。
callback仍约92—93µs，包含两路post、ready等待和这一次commit；扣除同次子区间后的外围余量仍约23.1—23.5µs。
不能将callback再加到post／commit之上，也不能把这23µs全认作单路系统的必要或可消除成本。

### 26.7 初始化、首次Graph与完整账：有净改善，但没有超过Full

**Verified（普通计时完整记录）：** 以下单位**ms**，按8组算术均值汇总，保留所有冷启动、U1及长尾。
选中三层的服务费用相加；press加载是整次实际加载费用，不能伪称只加载了三个predictor。

| 费用 | 原固定出口 | 同stream前端 | 计费解释 |
| --- | ---: | ---: | --- |
| 模型／tokenizer加载 | 4969.037 | 4960.848 | 共同进程准备，另列，不是后端成本 |
| press注册／predictor加载 | 64.946 | 58.253 | 整次加载；独立Full没有该选择义务，变化不归功于新算法 |
| QKV adapter／固定出口准备 | 11.890 | 11.250 | 共同准备，逐层子项不重复加 |
| 显式同stream前端准备 | 无独立项，原准备在Prefill | 45.797 | 模块迁移／dtype／eval、分数环分配及等待，真实计费 |
| Prefill DMS选择窗口 | 100.611 | 24.297 | 原懒准备在这里；新种子写入仍在这里，不能只看移出费用 |
| 全部Decode DMS窗口，含U1 | 347.298 | 239.459 | 包含每步原生mask／ratio，非纯MLP |
| **选择相关合计：press＋显式准备＋Prefill／Decode DMS** | **512.855** | **367.806** | 同一组内相加，无父子区间重复 |
| Full KV／后端初始化 | 5.279 | 5.019 | 包含原状态建立 |
| Sparse KV／后端初始化 | 24.164 | 30.889 | 初始选择读回、Packing、状态及绑定均保留 |
| Full首次Graph准备，三层合计 | 248.972 | 243.516 | `graph_setup_host_us.total`，是首步的子项 |
| Sparse首次Graph准备，三层合计 | 248.978 | 242.962 | 同上，不再外加到后端完整账 |
| **Full后端完整账** | **332.759** | **326.045** | initialize＋全部257步step／post＋finish |
| **Sparse后端完整账** | **339.028** | **339.686** | 同口径，含上列初始化及首次Graph |

**净变化：** 选择相关合计逐组均下降，平均减少**145.050ms**，组差范围139.074—159.149ms。
即使不把press加载的6.693ms波动计作优化，新版“显式准备＋全部DMS”仍平均少138.357ms。
新增45.797ms已经付账，并非靠把每步准备移出计时窗口获得表面收益。
三层显式准备子项约28.004／9.853／7.860ms；总项还含组织费用，不重复累加。
MLP首次Decode冷执行也没有删除：层0 U1的DMS原13.125ms、新12.475ms，已计入全部Decode。
Sparse初始Packing／状态本轮反而平均增加6.725ms，未删掉不利样本；执行代码不变，具体冷状态／分配原因没有独立消融，仍Unknown。

**首次Graph的解释：** 层0首位路径仍承担约0.47—0.49秒进程冷执行，主要落在Graph warmup，
随Full／Sparse先后顺序转移；不是每条路径都恰好花表中的约0.24秒，也不是纯GPU capture耗时。
例如新版层0 Full／Sparse Graph总项均值238.712／239.171ms，其中warmup约233.330／233.952ms；
capture约2.805／2.616ms。原版层0总项245.346／245.226ms。没有改Graph代码，不能将约6ms变化归因为本轮Graph优化。
其他层仍有首步长尾，如新版层35 Full的U1最高6.740ms，保留在总账。

**Sparse相对Full：** 新版后端完整账平均仍多**13.641ms**；原版多6.269ms。
新版层0／17／35分别为Full271.465／27.195／27.385ms、Sparse278.739／32.017／28.931ms。
后端稳态节省尚未稳定覆盖初始化及冷费用；前端变快不等于这部分后端差额也自动改善。
新旧三层后端各有4/8组Sparse总账更低，但正负跟首位冷路径轮换：新版Sparse−Full范围−457.227至＋478.598ms，
原版−472.665至＋489.791ms。不能把这4组称为已经实现请求回本，也不能用平衡均值冒充独立单路冷请求时间。

**算法额外费用不能给Full也加一份：** 仅作隔离账本核算，将上述选择合计加到Sparse后端，
原／新分别为851.884／707.492ms；相对各自Full后端差额均值519.125／381.447ms。
这是**已测组件的预算差额，不是独立模型端到端时间或加速比**：包含整次press加载、三层选择／后端及原生mask支撑，
未对共同生产与影子服务强行分摊。新版这个组件组合比原版每组均少128.418—168.518ms，平均少144.392ms；
真实组织改善成立，超过Full的结论仍不成立。具体请求可复用多少加载／Graph冷成本也尚未测量。

完整账之外的共同／支撑记录继续保留：QKV全部窗口530.772→529.851ms；adapter关闭0.045→0.040ms；
ready等待190.896→188.722ms，其中QKV输入ready173.404→171.050ms包含前序模型工作等待，不能全算成KV交接冗余；
其余ready约17.5—17.7ms。测量工具准备0.164→0.163ms，commit见§26.6。
原生Cache／Attention／输出支撑窗口394.073→393.912ms，其fake-key仍在原生Attention内。
双后端影子整轮wall为16.214→16.129秒，包含未改的其余模型层、原生推理和仪器费用；不是两种独立模型的TPOT。
callback父区间不再加到上述子项，原生mask已在DMS内也不重复收费。

### 26.8 独立诊断：减掉了什么，哪些费用仍在

**Verified（独立profile，分项event模式）：** 下表只用U2—257中排除trace选点2／128／130／257的252步，
先取每组均值再取4组中位数，单位µs；每格为**原→新Host跨度**。这些调用仍有分段event和hook，
不能当作普通约294µs的无扰动拆分，更不能直接从普通总时间减掉某项诊断时间。

| 项目 | 层0 | 层17 | 层35 | 源码／执行含义 |
| --- | ---: | ---: | ---: | --- |
| setup | 83.123→21.621 | 81.955→21.826 | 82.429→21.909 | 已知call／长度替代每步Prefill GPU标量判断，仍保留当前输入检查 |
| predictor整体 | 209.826→134.926 | 207.121→134.908 | 207.533→134.799 | 原MLP仍运行，重复模块准备移至初始化 |
| W128与成熟 | 104.133→74.005 | 104.398→73.524 | 104.282→74.223 | score cat改为固定环的两次局部写入与原阈值比较 |
| 原生mask索引 | 137.178→142.353 | 136.396→142.234 | 137.367→141.445 | 原where／nonzero、位置偏移、累计索引拼接仍在，未改善 |
| ratio | 10.123→9.208 | 9.947→9.184 | 10.421→9.184 | 原统计仍保留 |
| 前端完整诊断wall | 591.830→429.316 | 585.013→429.428 | 589.944→427.414 | 含分段记录与末端等待，不能替代普通计时 |

对应event中位数：原／新setup约80—81／21.5—21.8µs，predictor约207—210／134µs，
成熟约103—104／73µs，mask约136／141µs；event仍含发射间隙，不是kernel活动相加。
这支持“准备与调用组织减少、窗口有界更新有效”，不支持“评分网络计算本身大幅加速”。

**Verified（raw trace设备活动及其边界）：** 使用两版同样的U2／128／130完整MLP选点，每层12份trace取中位数。

| 项目 | 原GPU kernel活动：层0／17／35 | 新GPU kernel活动：层0／17／35 | 解释 |
| --- | ---: | ---: | --- |
| 原MLP | 16.896／16.560／17.024 | 17.008／16.816／17.200 | 仍约17µs，网络算量没有减少 |
| W128与成熟（全部稳态选点） | 10.080／10.080／10.112 | 6.464／6.432／6.784 | 原cat＋比较＋位置运算4个kernel，变为两次copy＋比较3个kernel |
| 原生mask索引（全部稳态选点） | 22.576／22.352／22.785 | 22.512／22.352／22.464 | 仍8个kernel；约1.6—1.8µs DtoH活动另列且保留 |

setup原有GPU标量／比较／读回活动在新版没有发射；源码改用已知call和CPU形状信息，与trace一致。
predictor准备Host在重插桩trace中从约170—181µs降至20—22µs，无Decode权重迁移GPU活动；
实际初始化迁移费用已经计入§26.7。原生mask成为当前前端组织中显眼的剩余部分，但它是维持原生模型轨迹的影子支撑，
不能将其全部视为未来Sparse后端必需，也不能在本轮账中擅自扣除。

**Unknown（重插桩偏差）：** 新版MLP raw trace的Host范围约459—464µs，高于原约212—224µs，
但同轮非trace分段predictor整体反而下降，普通前端也各组下降。原始trace前端整体约1.49—1.51ms／新1.18—1.20ms，
远高于普通计时。故不能用重插桩Host范围宣称新MLP在线变慢，也不能把这些范围与普通账直接相减。
§26.5所列U257缺失GEMV、库内复制捕获不足及短fill问题继续保留，不把设备trace之和当作完整设备成本或全可消除Host余量。
本轮到此仅解释证据，不增加补测或优化。

### 26.9 验收结论、公平比较与停止点

- **Verified：功能与选择边界通过。** 当前4K／257步、三层真实输入下，原score／DROP、保护窗口、post下一步生效、
  K/V身份与Attention数值保持；未引入未来输入，也未改变Full／Sparse共用后端合同。
- **Verified：同stream前端存在净改善。** 普通计时每层各8/8组更快，约32%；计入新增准备后，选择相关完整组件账仍各组改善。
  不能将减少的Host／框架费用直接等同于硬件可省时间或宣称predictor计算加速。
- **Verified：Sparse后端稳态仍更快，完整回本没有成立。** 新版各层8/8组稳态胜出；初始化、首次Graph与长尾计入后，
  三层后端均值仍高于Full。再计Sparse选择前端，隔离组件账的差距更大；本轮未证明独立模型TPOT加速。
- **Verified：比较在已声明范围内公平。** 同GPU／环境／真实输入／KVzap选择／生效边界，同样的固定出口A+C，
  组间模式与Full／Sparse顺序交叉，先正确性后测量，首次Triton JIT单列，准备和冷Graph不丢，
  普通／诊断分开，Full不被收取Sparse评分义务。新旧改善不是因为使用不同保留集合或删去初始化费用。
- **Unknown：部署和归因仍有限。** 仍为原生模型驱动、三层双后端影子服务；选中层之外的原生前端未改，
  单路模型接管后mask支撑如何退出、真实关键路径、跨请求加载／Graph复用、长输出净收益、评分并行与专用硬件收益均未验证。
  Shared Host、首位冷费用转移及少量trace捕获缺口已登记；没有新的单路径峰值显存结论。

本次只取回完整制品、离线重算校验与费用、更新本报告和项目总览。没有修改执行代码、运行新模型／GPU实验、
继续优化或评分并行，冻结源码／历史结果及依赖环境保留。

## 27. 选择核心与原生mask分离：选定层Sparse Attention最小接管

更新：2026-11-27。**本轮授权：** 先实现选定层最小接管并进行小规模正确性验证。
保留KVzap原评分／阈值、W128与post下一步生效、A+C后端、原生DynamicCache和冻结影子基线；
不做评分并行、性能实验、Cache／页管理重构或依赖修改。

### 27.1 研究判断与实现范围

**Verified（§26结果与源码）：** 新前端普通约293—296µs／层／步；独立诊断中predictor调用约135µs、
原生mask维护约141—142µs，实际MLP设备kernel约17µs。诊断含插桩，不能直接从普通总账扣除mask诊断跨度。
候选后端只消费当前成熟DROP和位置／版本，不消费原生累计`masked_key_indices`。
后者与fake-key改写支撑原生Attention，旧影子入口仍由原生输出驱动生成，因此不能只关mask而继续声称同一路径。

**Proposed（本轮目的）：** 先验证“真实Sparse输出进入后续网络后，选定层能否退出这套兼容支撑”，
再判断剩余必要前端的开销及是否值得评分并行。新stream不能自动消除Host调用，约17µs设备评分也不能等同于
可隐藏整个predictor调用窗口。本轮只验证执行职责能否分离，不将去mask预先计成性能收益。

**Verified（已实现）：** 复用现有三个执行文件和两份测试，没有新增runtime模块。

| 文件 | 最小修改 |
| --- | --- |
| `kvpress/presses/dms_press.py` | 原mask／ratio代码移入`_maintain_native_mask`；默认仍调用。显式`native_mask_disabled_layers`只停用指定层的兼容支撑，评分、成熟与device callback照常 |
| `kvpress/research/sparse_kv_producer.py` | 显式takeover模式将当前Sparse Graph输出从`[1,Hq,1,D]`转为Qwen的`[1,1,Hq,D]`，交给原`o_proj`；核对实际投影输入、拒绝Decode调用原生Attention |
| `tools/run_kvzap_live_comparison.py` | 新增`--sparse-takeover`，只允许`validate + --fixed-producer + --same-stream-frontend`；默认影子模式不变。实际返回Sparse结果、独立选择校验、输出路由及完整生成检查 |
| 两份既有相关测试 | 无mask时的原score／DROP等价、环回绕、当前KV生命周期、投影输入及接管proof检查 |

执行入口明确拒绝接管模式的bench／profile／memory／first_jit及前端归因选项，防止把本轮含大量oracle的功能路径当性能入口。
A+C更新kernel、Graph、供给、C布局及Attention Consumer文件与§26运行快照逐文件内容一致；没有重新编译自定义CUDA扩展或改依赖。
默认支撑代码的调用分解不冒充性能不变证据；原冻结代码实际保留并作为本轮功能对照。

### 27.2 实际执行链与安全边界

**Verified（源码）：**

1. **Prefill不接管Attention。** 仍按原生完整Prefill执行，生成同一初始KV与评分；post产生原成熟前缀DROP，
   新前端种子及初始Packing规则不变。选定层不再创建原生累计mask；未选定层保持原实现。
2. **Decode输入仍为真实当前生产。** Qwen原QKV投影／norm／RoPE写固定出口，原生DynamicCache照常append，
   本轮不改变完整源Cache的分配、长度管理或生命周期。无未来KEEP／QKV表。
3. **候选Sparse结果真正返回。** 原A+C Graph先消费前驱DROP，完成局部更新与Attention。
   接管分支返回这一Graph的实际输出，经过正确head顺序转换、原`o_proj`及后续模型层，生成新的logits和下一步token。
   选定层Decode不调用原生Attention wrapper，因此不执行其fake-key生成／K改写；不会算完Sparse又返回原生结果。
4. **评分与下一步决定不变。** 用该层当前Attention输入hidden执行原MLP，固定128分数环读出成熟score，
   原`score < threshold`写固定DROP。原生mask／ratio关闭不改变`post(t)`发布及`U(t+1)`消费。
   当前新score不是当步成熟旧记录的重新评分；终态post发布但不额外消费。
5. **同stream复用。** Graph输出借用到原输出投影读取；当前模型调用随后继续执行，下一次Graph覆写在同一owner stream后续调用。
   DROP仍须等当前两路消费者读完前驱决定后覆写，发布／commit／finish／异常排空保持。
   本轮没有为跨stream建立新合同；validate中的同步检查也不作为无插桩并发安全的证据。

**范围限制：** 只有选定层0／17／35的Decode输出接管；完整模型并非全部换成Sparse Cache。
Full后端在此validate中仍运行，作为相同当前输入的数值对照，不驱动模型；原生完整Cache也保留。
这些工作不能在未来计费中当作已经消失，不能据本轮宣称显存或时间收益。
关闭层不再填写原生mask数量／ratio；trace中相应统计为`None`，不是“零裁剪”。剩余层的ratio均值不能代表全模型压缩率。

### 27.3 正确性合同：同输入等价与自由生成分开

**Verified（实现的门槛）：**

- 每次实际hidden用原`KVzapPress.score`作逐值oracle，用原FIFO规则检查成熟score／DROP及分数环逻辑内容；
  这些重复评分只在validate，不输入候选决定。
- 复用原独立K/V与同保留集合Dense Reference、原BF16数值容差；逐步检查实际Graph输出、读取KV、长度、身份和前驱post。
- 因原生mask已关闭，原Adapter所需的集合核对由**验证专用CPU账本**从已经核对的post DROP累积；
  它不回传生产者／Graph、不驱动模型，也不伪称正常执行需要累计GPU索引。原生支撑关闭与验证oracle是两个对象。
- 每次检查选定层完整源K/V未被fake-key改写、累计mask为空、ratio未计算；核对原生Decode Attention调用数为0，
  Sparse返回和`o_proj`输入逐值核对次数等于Decode步数；Prefill原生Attention次数为1。
- 检查每次模型输出logits有限、实际贪心token继续驱动下一步，无参考token强制注入；最终读者排空、版本及无未来表条件保持。

**Proposed／Unknown（验收解释）：** 接管后FA与原生SDPA／fake-key可能有浮点差异，后续hidden可能逐步不同。
因此，“同一当前hidden的原算法score／DROP一致”是硬门槛；“两条自由生成轨迹的token和后续post完全一致”另作实测记录。
接管proof使用独立`attention_driver=selected_sparse_decode_v1`，不能充当原影子路径proof。
原动态生产者对照的输入合同必须匹配，但自由生成差异不被悄悄当作同输入选择策略变化，也不能据有限logits宣称生成质量无损。
若出现数值、身份、原score／DROP、输出路由或生效边界失败，功能验收失败；不能放宽原容差或回退原生输出掩盖问题。

### 27.4 本地检查与远端小规模验证

**Verified（本地）：**

```bash
.venv/bin/python -B -m pytest -q tests/test_dms_device_observer.py tests/test_kvzap_live_comparison.py
```

结果**44 passed**。包含CPU／实际GPU的258步分数环校验，关闭mask时禁止调用`torch.where`并核对原score、成熟DROP；
保留默认影子检查，实际GPU上130步原更新kernel／Graph与reader stub检查接管集合／边界，
CPU投影路由测试使用不同于原hidden的Graph结果，确认它被真正送入输出投影且不能落回原生Decode。
真实FlashAttention与Qwen模型证据必须由以下远端验证补充，不能由stub替代。语法、运行脚本`bash -n`与未改后端文件核对通过。

**Verified（资源与启动）：** 同时检查algorithm与algorithm_new；前者GPU4／5／6／7空闲，后者GPU7空闲。
选择algorithm GPU4（A100-SXM4-40GB，UUID `GPU-607c36f4-adec-9aa7-4d7e-76350597f445`），启动前40313MiB可用。
采用原kvpress环境；脚本核对Torch2.10.0+cu128、Triton3.6.0、FA2.8.3.post1、Transformers5.0.0，依赖不修改。

- tmux：`kvzap:1`，`takeover-check-1127-gpu4`，window `@185`／pane `%188`。
- 远端根：`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261127_sparse_takeover_check_r1/`。
- 本地启动脚本：`analysis/experiments/co_design_kvzap_sparse_takeover_check_20261127_r1/run_remote.sh`。
- `code_frozen/`保留§26同stream影子实现；`code/`仅替换本轮三个运行文件和两份测试；原动态生产者proof复用§25。
- 三种入口：冻结同stream影子、当前代码同stream影子、当前代码Sparse接管；各做4步和130步validate。
- 原请求／官方predictor、Qwen3-8B、seed42、threshold−4、W128、192-token Prefill、B160、层0／17／35。
- 每阶段前检查目标卡空闲；日志／阶段／环境／GPU状态及最终`correctness_gate.txt`保留。只有功能阶段，没有性能阶段。

**启动时Unknown（结果见§27.5）：** 本轮真实模型接管的数值、生成轨迹、mask支撑退出和130步成熟边界当时待完整制品验收。
不把启动成功或本地44项检查称为远端通过；本轮不评分并行或继续优化。

### 27.5 远端完整结果与验收边界

**Verified（原始制品＋本地离线复核）：** 任务于北京时间2026-11-27 **12:44:50**结束，exit0，六个validate阶段全部完成。
约14MiB的6份摘要、日志、GPU状态、冻结／候选运行源码和本轮缓存完整取回
[`本轮received/`](../experiments/co_design_kvzap_sparse_takeover_check_20261127_r1/received/)。
本地重新运行现有`check_proof`并核对各项实际记录、短长前缀与后台文件，未仅依赖PASS／退出码。
原始门槛见[`correctness_gate.txt`](../experiments/co_design_kvzap_sparse_takeover_check_20261127_r1/received/run/correctness_gate.txt)，
接管详细证据见[`takeover_validate_130/summary.json`](../experiments/co_design_kvzap_sparse_takeover_check_20261127_r1/received/takeover_validate_130/summary.json)。

| 检查 | 三种入口4步合计 | 三种入口130步合计 | 范围 |
| --- | ---: | ---: | --- |
| 实际Full／Sparse FA数值检查 | 72 | 2340 | 共2412次，逐步对各自真实输入的同集合Dense Reference，原BF16门槛不变 |
| 当前QKV逐值检查 | 36 | 1170 | 共1206次，原Qwen投影／RoPE与固定出口 |
| DROP原阈值检查 | 45 | 1179 | 共1224次，含Prefill |
| 原score逐值检查 | 45 | 1179 | 共1224次，同一当前hidden上原评分调用与准备后MLP |
| 原FIFO／环及成熟检查 | 45 | 1179 | 共1224次，含Prefill种子 |

冻结影子与当前代码影子的token、post／DROP、每次数值误差记录、初始与最终KV元数据完全一致，支撑拆分没有改变默认行为。
三种入口各自4步均与其130步公共前缀一致；三者Prefill初始选择和实际初始K/V检查一致。

**Verified（只统计接管版）：** 4步／130步分别实际接管12／390次Attention，且同样有12／390次`o_proj`输入逐值检查；
合计**402次真实输出交接**。每个选定层每次运行原生Prefill Attention调用1次、原生Decode Attention调用**0次**，
选定层完整原生K/V未被改写检查合计402次；mask为空且ratio未计算的post检查合计408次。
Prefill加每步实际模型logits共136次有限性检查通过，生成的token被实际送入下一步；不是仅在旁边计算Attention。

130步时每层score cursor=2，当前／post call=130，context终态closed、post version=261，
`post129`成熟位置192的首个Decode出生记录由`U130`消费，原延迟边界保持；`post130`终态决定没有被提前消费。
各context无未来决定表／来源登记，A+C与Consumer文件保持冻结内容。
接管版Sparse相对独立FP32舍入参考的最大绝对误差，层0／17／35在130步中分别为0.0009765625／0.015625／0.0625；
逐次误差／原允许上限的最大比率分别1.0／0.5／0.5，没有放宽容差。

**Verified（必须保留的不一致）：自由生成轨迹并不相同。** 4步及130步接管版都从**第2个生成token**开始不同于冻结／当前影子版。
前四个token ID为影子`[264,16803,518,279]`、接管`[264,5567,315,279]`。
这不是“全部结果一致”的验收；也不能从logits有限或Attention误差门槛通过推导生成质量无损。

在已观察的三个层中，130步的post0—129的DROP均与影子版相同；唯一post差异在层17的**终态post130**：
原位置193、KV head4，影子为DROP、接管为KEEP（该post总DROP数3→2）。
位置193对应第2个Decode出生记录；两条生成路径在它出生时输入已不同。同一实际hidden上的原score／FIFO校验仍逐次通过，
所以这不是将阈值或保存策略改掉。此终态post本轮未消费，**不能用它解释早在第2个token发生的生成分歧**。
未选定层的全部DROP没有在本入口逐项保存，不把三个层的观察扩大为所有层的选择一致。

**当时Unknown（生成差异原因；后续归因见§28）：** §27证据支持“替换了真正驱动模型的Attention计算，局部同集合数值门槛通过”。
FA与原生SDPA／fake-key数值差异及其后续传播是待检查方向，但本轮没有保存完整的配对logits／argmax间隔，
也没有做同输入下原生Attention到最终logits的逐段误差归因，不能将第2个token分歧直接定性为无害舍入。
没有证据支持全模型质量等价、长序列稳定性或实际加速。

**验收结论：** 本轮代码与限定的数据／执行合同功能验证完成：选择核心与兼容支撑可分离，
选定层真实Sparse输出→原输出投影→后续模型→下一步输入的链路已经运行；同输入原选择与原生效边界保持。
**自由生成轨迹等价未成立，质量仍Unknown。** 本结果不能作为“无损模型替换已完成”或性能验收。
后续继续前应保留并解释上述分歧，不以取消数值检查、强制原token或返回原生输出隐藏差异。
本轮停在此处：未启动评分并行、性能实验、Cache／页管理重做或进一步优化，历史基线／原始制品与依赖保留。

## 28. 第2个生成token分歧：同输入Attention、投影及logits归因

更新：2026-11-27。**授权范围：** 定位§27首个生成分歧，比较原生与Sparse的同输入计算，
区分数值传播与接管实现问题。保留原KVzap选择、post下一步生效、A+C、冻结基线和原数值门槛；不做性能实验。

### 28.1 诊断入口与证据边界

**Verified（源码与实际运行）：** 仅在现有`tools/run_kvzap_live_comparison.py`增加
`--takeover-diagnostics`，限制为固定出口＋同stream前端的单轮validate、最多4步。
`TakeoverDiagnostics`记录Prefill与首次Decode的输入、36层Attention输入／实际投影输出／block输出及最终logits，
并在层0／17／35的首次Decode上计算以下局部对照：

| 局部结果 | 使用的数据／执行方式 | 是否驱动模型 |
| --- | --- | --- |
| native_copy | 当前真实Q、原始K/V的独立副本、同一实际保留集合；调用原fake-key＋SDPA wrapper | 否，诊断副本 |
| explicit_sdpa | 同一Q与原始K/V，按实际集合生成显式boolean mask，直接调用远端Transformers SDPA函数 | 否 |
| sparse | 实际A+C Graph产生的输出；没有另写Sparse计算 | 仅接管版是；影子版仍使用原生输出 |
| fp32_rounded | 既有独立逐head FP32 Dense Reference，转回原BF16 | 否，仅作原数值门槛参考 |

各结果经同一原`o_proj`权重计算诊断投影，另记录模型实际投影输出逐值核对。
native_copy只改写K副本，临时mask在`finally`恢复；原生Cache、DROP和模型驱动选择均不受诊断影响。
额外计算／CPU保存是正确性插桩，**不能使用本轮wall或初始化字段作性能比较**。
没有修改DMS、生产者Adapter、更新kernel、Graph、C布局或Consumer；没有引入未来KEEP表、强制参考token或回退原生输出。

**Verified（远端源码）：** 本轮直接读取algorithm现有Transformers5.0.0
`integrations/sdpa_attention.py`：单query Decode时`is_causal=False`；原入口没有显式mask时可走GQA，
显式mask入口会展开KV head。两者计算语义可比较，但不是同一底层计算路径，不能要求逐bit相同，
也不能把其差异作为放宽数值门槛的理由。本轮实际consumer没有Sliding Window／外部Attention mask。

### 28.2 运行与冻结行为复核

**Verified：** 本地既有两份相关测试**44 passed**。同时检查两台服务器资源后，选algorithm GPU4，
复用原Python3.12.12／Torch2.10.0+cu128／Triton3.6.0／FA2.8.3.post1／Transformers5.0.0，未修改依赖。

- tmux：`kvzap:2 takeover-diag-1127-gpu4`，window `@186`／pane `%189`。
- 远端：`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261127_takeover_diagnosis_r1/`。
- 原192-token真实请求、seed42、threshold−4、W128、B160、层0／17／35；三入口各4步，不扩大场景。
- 冻结影子、当前影子＋诊断、当前接管＋诊断全部完成；2026-11-27 **12:59:52**结束，exit0。
- 完整取回约19.1MB，含源码、3份summary、2份实际Tensor制品、局部比较、日志、环境及GPU状态。

结果根为[`本轮received/`](../experiments/co_design_kvzap_takeover_diagnosis_20261127_r1/received/)，
可重复的CPU复核见[`analyze.py`](../experiments/co_design_kvzap_takeover_diagnosis_20261127_r1/analyze.py)，
数值结果见[`analysis.json`](../experiments/co_design_kvzap_takeover_diagnosis_20261127_r1/analysis.json)。
复核重新执行原`check_proof`；三入口共72次实际Full／Sparse Attention数值检查、36次QKV与45次DROP／score／分数环检查通过。
**每个入口的token、post和逐次数值误差记录，均与§27同入口冻结制品完全相同**，插桩没有修复或制造本次生成分歧。
原数值容差、选择校验及接管检查没有更改。

### 28.3 第一处差异位于哪里

**Verified（实际Tensor对比）：** 两路保存的113项Prefill张量逐值相同；首次Decode输入token均为264。
层0的Attention输入hidden、当前Q、原始历史及新K/V均逐值相同。三处选定层的保留集合和Prefill K/V也相同。
因此首次Decode没有输入token、初始Packing或已有选择集合差异。

在这个**完全相同的层0输入**上：

| 观测量 | 最大绝对差 |
| --- | ---: |
| 原生fake-key／SDPA与Sparse Attention输出 | 0.00048828125 |
| 原生输出相对FP32舍入参考 | 0.00048828125 |
| Sparse输出相对FP32舍入参考 | 0.000244140625 |
| 显式mask SDPA相对FP32舍入参考 | 0.00048828125 |
| 原生与Sparse经过同一输出投影后的结果 | 0.00048828125 |
| 两路层0 block输出 | 0.00390625 |

该点既有门槛为0.005126953125，三种局部Attention结果均满足；没有加入新的误差下限或调大容差。
层1的Attention输入已经不同，最大差0.0009765625；后续经过残差、归一化、Attention和MLP继续传播。
这不是“每层都在相同hidden上运行”：层17／35的跨路径输入已不同，**只能在每条路径内部比较相同Q/K/V的局部对照**。
跨路径直接比较这两层输出不能全部归为该层Consumer误差。

六组同输入局部对照（两轨迹×三层）均通过既有数值上限；两条轨迹内层17／35的数值如下，避免混用不同输入：

| 实际输入来自 | 层 | 原生相对FP32舍入参考 | Sparse相对FP32舍入参考 | 原允许上限 |
| --- | ---: | ---: | ---: | ---: |
| 影子 | 17 | 0.00390625 | 0.0078125 | 0.03125 |
| 接管 | 17 | 0.015625 | 0.0078125 | 0.046875 |
| 影子 | 35 | 0.03125 | 0.0625 | 0.125 |
| 接管 | 35 | 0.03125 | 0.03125 | 0.1875 |

**Verified（排查接管及mask）：** 在三层上，影子模型实际Attention及投影输出与native_copy逐值相同；
接管模型实际Attention及投影输出与Sparse诊断投影逐值相同。结合原QKV、逐head K/V与位置／长度检查，
本次未发现错接输出、head排列、旧Graph结果或生效错一步的问题。
同集合显式mask SDPA也满足原门槛；用实际fake key计算的FP32 softmax中，六组被DROP记录的总概率均为0，
最大被DROP score均小于−1916。该诊断支持排除本点fake-key明显漏屏蔽，不能外推为所有请求的证明。

### 28.4 为什么恰好在第2个token改变

**Verified：** 第1个生成token由共同Prefill logits决定，两路都是264。
第1次Decode开始使用替换后的Sparse Attention，其输出形成**第2个生成token**的logits，所以这里是最早可能发生分歧的位置。
这与post下一步生效没有冲突，也不是post130决定提前使用。

首次Decode最终logits为BF16，实际数值如下；在约20这一量级，相邻BF16数的间隔为0.125：

| token ID | 影子原生logit | Sparse接管logit |
| --- | ---: | ---: |
| 16803 | **20.875** | **20.75** |
| 5567 | 20.75 | **20.75** |

影子第一名领先0.125；Sparse中两者并列最高。实际`argmax`选择5567，
CPU重算也与生成记录一致；没有采样随机性或额外token强制。
整个logits最大绝对差为**0.125**、均方根差约**0.02603**，足以消除原本很小的第一名间隔。
不能把“第2个token不同”单独解释成接管路径严重错位，也不能由这些差值推出质量无损。

**基于证据的归因：** 首处差异已定位为同Q/K/V、同选择集合的原生SDPA与Sparse Consumer数值输出差异；
它经过后续网络传播，使末端近邻候选形成并列，改变贪心选择。数值运算／归约方式不同是与源码和实测一致的解释，
本轮没有进一步分解底层kernel的每个舍入环节。
实际结果对应的局部输出与投影已核对，不支持把此分歧归因于输出接错或原生mask退出后的集合变化。

### 28.5 更新验收结论与停止点

- **Verified：** §27首个token分歧的直接原因已有证据链：相同输入→局部Attention数值差异→网络传播→logits并列→argmax改变。
  原选择、生效边界、逐head数据和实际输出路由检查保持；冻结影子和冻结接管结果均未被改写。
- **Verified（限定范围）：** 本例没有发现需要修改接管实现才能解释的错误；既有局部数值门槛通过。
  这不意味着所有层／上下文／请求的接管都已验收，也不意味着两路生成逐token等价。
- **Unknown：** 该数值差异对长序列稳定性、模型质量和任务指标的影响；其他输入的近邻logit／阈值敏感性；
  全模型接管、容量收益及性能净收益。本轮没有设立或放宽logits／质量门槛。

后续若继续推进，应把同输入局部正确性与模型级质量验证分别验收，不能强制使用影子token隐藏分歧，
也不需要为追求原生逐bit结果而在本轮改变选择或Attention实现。
本次停止在归因和记录：未修订执行算法／A+C、未评分并行、未运行性能实验，未重做Cache或页管理。

## 29. 去原生mask支撑后的性能验证合同（设计，尚未实施）

更新：2026-11-27。**本轮仅源码审查及对照／计费／正确性要求定义**，不改执行代码、不运行实验。

### 29.1 当前可以认定什么

**Verified（§27—28）：** 在已测三层及小规模场景中，没有发现选择、生效边界、KV身份／位置或输出接管错误。
§28比较的原生路径也是KVzap：通过fake-key屏蔽被DROP记录；Sparse通过实际保留集合读取。
两者使用相同集合，首个生成分歧支持Consumer数值差异经网络传播的解释，**不是本次Sparse比原生额外裁剪了KV**。
真正未裁剪的Full-KV与KVzap之间，还存在保留集合不同带来的算法误差，不能混为一件事。
模型质量及更大场景仍Unknown；本轮不把“未见明显实现问题”升级为全面等价。

**Verified（当前源码限制）：** `Qwen3ProducerAdapter`和runner只允许验证模式下Sparse接管；
`LivePair`默认同时运行Full／Sparse，validate还含重复原评分、CPU集合账本、K/V／输出比较和同步。
当前`memory_path`只有单后端存储控制，仍不等于独立Full模型或单路接管计时。
因此不能直接解除`--sparse-takeover`的限制就计时，也不能把§26诊断中的mask跨度从普通总时间里直接扣掉。

### 29.2 首选对照与研究范围

**Proposed：** 下一轮先回答“选定三层退出mask支撑后，完整选择＋更新＋Attention的净费用，以及集成开销”。
采用独立单路进程，保留以下三条有明确名称的路径：

| 路径 | 选定层0／17／35 | 其余层 | 回答的问题 |
| --- | --- | --- | --- |
| 原生Full-KV | 原生完整Cache＋原生Attention，无KVzap前端 | 原生Full，无KVzap | 对现有原生Full是否获得实际收益 |
| 对称Full | 固定当前QKV出口＋Full Graph／相同FA接口；完整KV，无predictor／score环／DROP | 同上 | 相同供给和Consumer机制下Sparse是否划算 |
| 选定层Sparse | 原KVzap predictor＋W128成熟决定＋固定出口＋A+C Sparse Graph；无原生mask／ratio／fake-key | 同上 | 选择与维护费用能否由少读KV抵消 |

两条Graph路径采用相同的当前QKV生产、dtype、scale、同stream、容量上限与输出投影方式；每层只运行实际使用的那一个后端。
Full保留其必要的append、长度、输出生命周期和post确认，但不为了共用接口计算没有用途的score／DROP。
`LiveFullKVExecution.publish_post`已具有无DROP的确认语义；仍需在单路入口正确调用、绑定实际reader并验证，不能用假评分维持旧双路合同。
冻结影子版保留作历史／正确性控制；含重复后端和oracle的影子总时间不作原生Full比较分母。

**重要范围声明：** 表中是新的“三层启用KVzap、其余层Full”的有界集成场景，尚未实现。
它保持选定层原算法规则，但背景不同于此前其余33层也使用原生KVzap的影子模型；不能复用旧生成轨迹作为新场景的完整正确性证明，
也不能要求不同hidden上的DROP逐位等于旧轨迹。应重新在实际hidden上核对原选择。
若保留旧33层KVzap背景，则只能将对应Full分支称作“选定层Full对照”，不能将其整轮耗时称作全模型Full-KV。
本轮不扩大Sparse接管层数，三层结果不能外推全36层加速或质量结论。

**Proposed（不重做Cache的限制）：** 两条Graph路径暂时都保留当前原生DynamicCache及私有后端。
原生Full仅承担自身实际需要的Cache；不能为了对称而给它新增私有副本。
重复的完整Cache增长／复制在Graph路径仍实际发生，必须收费、登记显存；同两条Graph对照可以控制该因素，
但不能从与原生Full的比较中删掉它，不能声称已实现完整物理Cache替换或全模型容量节省。

### 29.3 输入、轨迹与公平性

**Proposed：** 首轮复用原4K请求与257步规模、同层、threshold−4、W128、同B与已有环境；不同时改变布局、kernel或评分调度。
三条路径使用相同prompt token、模型权重、Prefill长度和Decode forward次数，独立产生当前QKV与输出，不引入未来KEEP或QKV表。
Sparse对自己当前hidden运行原算法；Full没有保留集合约束。不同自由生成轨迹可以产生不同值，须登记，不能伪称两模型每步hidden完全一致。
同输入／同集合的计算等价由独立validate中的局部oracle保证；整模型自由运行计时回答该请求下的实际执行费用，不承担质量等价证明。
若另做强制共同token的工作量诊断，必须独立标为条件执行，计其供给成本，不能代替自由生成或掩盖分歧；首轮不要求增加此路径。

同机同卡、同依赖、同容量及相同测量边界，沿用分组交替／平衡运行顺序；独立进程避免三路共存争抢显存和共享首次冷费用。
启动前检查GPU，保留GPU状态、Host负载和全部长尾，不跨服务器／版本拼接比较。
普通计时、分项诊断、独立显存测量分开；旧proof不能通过改标签用于新场景。

### 29.4 完整费用与判定口径

**Proposed：** 以普通单路请求wall作主要结论，CUDA event记录相同边界的设备时间区间；event与wall不相加。
不在普通执行中沿用每个子阶段强制同步的旧`ServiceRecorder`来代替真实串行模型执行；必要计时／终态排空两边对称。
细分时钟、profiler及额外同步仅用于独立归因，不将其分项相加或从普通总账中相减。

| 费用 | 计费规则 |
| --- | --- |
| 模型／tokenizer与predictor加载 | 分别列出；Full不承担predictor。当前若每请求加载，就计该请求，不能假设已跨请求摊销 |
| 初始化 | 出口、状态、长度／页表、score环与模块准备、初始选择读回／上传、初始Packing和实际分配／复制都保留 |
| Prefill | 原模型计算、QKV／RoPE、Cache写入、首次选择与种子发布均计；Prefill内完成的Packing是其子项，不重复外加 |
| Decode生产／前端 | QKV投影、norm／RoPE、原生Cache append；Sparse另计原MLP、W128读写／成熟比较和DROP发布，Full不计稀疏工作 |
| 后端与输出 | 实际供给、局部更新、长度发布、Attention、reshape／contiguous（若发生复制）、原输出投影均计 |
| 调度与交接 | Host调用、Graph提交、post确认、最终commit、必要等待、输出reader排空与收尾均计，父子窗口不重复收费 |
| 首次开销 | 双方实际首次Graph warmup／capture及冷执行计入U1；首次JIT单列，冷启动总账包括它，预编译账明确其边界 |
| 其余网络 | 实际残差、MLP、norm、lm_head／token选择及未接管层全部留在整请求wall中；不能只加三层分项冒充整模型时间 |

至少同时报告：选定层完整服务（含Sparse前端）、普通完整Decode、初始化／首步均计入的请求总账。
请求总账按“实际请求级准备＋完整Prefill＋N次Decode forward＋收尾”互不重叠地求和；
各段包含的子项只用来解释来源，不能再加一次。模型加载／首次编译的进程冷账单列并给出包含它们的总额。
沿用U1—U257的257次Decode forward定义，终态post仍实际执行／计费，即使它没有后继消费者；
明确首个token来自Prefill、循环末端logits是否消费，不能把既有循环计数直接等同生产级257-token TPOT。

显存采用各路径独立进程的allocated／reserved峰值及初始化／Decode范围，列清原生完整Cache、私有后端与predictor占用。
验证Tensor、两路后端共存或整卡`nvidia-smi`采样峰值不冒充单路峰值。

**Unknown（净收益）：** 去mask预计减少兼容支撑，但predictor及其Host调用、成熟／commit、初始Packing、首次Graph和重复Cache仍在。
不能用“293µs普通前端−约141µs诊断mask”估算净收益，也不能用旧后端节省量保证新总账回本。
主判定分别给出Sparse对对称Full、Sparse对原生Full的同轮差额：只胜前者时，只能声明机制对照收益；
稳态胜而含启动总账负时，明确未在已测长度回本；不同层或组结果不能只选有利样本。

### 29.5 计时前必须补齐的功能检查

以下均为**Proposed／待执行**；§27的192-token／130步和§28的首次Decode归因不能替代这些门槛：

1. **真实单路与Full对照。** Full输出由完整集合计算并真正进入网络；Sparse由所选Graph输出进入网络。
   每层每步只有一个实际后端；Full无predictor／DROP／mask，Sparse无原生mask／ratio／fake-key，也无性能路径oracle。
   其余层按表中Full背景运行，不能误用旧全层DMS hook。完整集合Full、同集合Sparse各对自己的Dense Reference验证，绝不要求两者Attention相同。
2. **新场景的原选择和数据。** 每次实际hidden逐值核对原score／DROP、原阈值、GQA／RoPE、KV身份／原位置与实际输出投影。
   先短验证，再覆盖目标4K／257步；检查post(t)→U(t+1)、128窗口回绕、U129／130成熟交接、后续回绕与实际页／槽转换。
   未触发的转换如实登记，不能由总步数宣称覆盖；原数值门槛保持。
3. **去掉验证同步后的生命周期。** 用不含逐步`.cpu()`、`torch.equal`／有限性读回或诊断同步的实际执行分支做短功能运行，
   结束后再核对生成、终态和必要数据。证明QKV、DROP与Graph输出借用到消费结束，安全性不依赖validate暗中的同步。
   Full与Sparse各自正确确认post和排空，不能依赖另一个对照reader；首步Graph预热／恢复不多消费DROP，终态post不提前应用。
4. **初始化及重复请求。** 请求重置、mask为空、分数环／页状态重置，容量上限独立于测量步数；原生Cache与私有后端初始内容一致。
   不读取未来输入，不靠前一次验证留下的状态。移除插桩后不能只跳过失败检查；需取得对应执行模式的新功能证据。
5. **计费自检。** 单路提交／评分／Attention／commit数量与实际N对应，首次Graph只计一次；普通模式无数值oracle／profiler，
   完整主wall覆盖末端工作。对新模式重新验证／预热JIT，不能直接使用旧双路proof证明新计时入口正确。

**Proposed（验证范围）：** 有界性能探索不必先完成大规模质量Benchmark，但所有结果须保留“选定三层／特定请求／质量未验证”的限制。
同输入局部数值通过不等于质量通过；若出现新的集合、位置、生命周期或原门槛失败，应先停止计时定位，不能用已知浮点分歧作通用解释。

**下一项最小工作：** 经用户授权后，先实现单路接管与无稀疏前端的Full出口／确认路径，完成上述小规模及目标输入验证，
再运行三路普通计时、独立分项与峰值测量。本节是设计建议，不代表该入口已实现或实验已启动；本轮不评分并行、不优化其他执行路径。

## 30. 三路真正单路入口：实现、功能门槛与同轮测量

更新：2026-11-27。用户已授权依次实现单路入口、验证正确性、再测性能。本节接续§29；历史影子代码与结果保留。

### 30.1 已实现的范围

**Verified（源码）：** 新入口`tools/run_kvzap_single_path.py`支持`native`、`full`、`sparse`三条路径。
采用独立进程，每次仅运行一条路径；选定层0／17／35之外全部是原生Full，不安装DMS hook。
这是§29明确的新三层集成场景，不复用旧全层KVzap轨迹作为正确性证明，不比较不同hidden上的DROP是否逐位相同。

| 路径 | 实际模型驱动与状态 |
| --- | --- |
| native | 普通模式使用原生Qwen／SDPA／DynamicCache；没有QKV Adapter、私有后端、predictor或DMS hook |
| full | 固定当前QKV出口→唯一Full Graph→原输出投影；无predictor／score环／DROP生成，使用无选择的post确认 |
| sparse | 原KVzap MLP＋固定W128环／原成熟DROP；固定当前出口→唯一Sparse A+C Graph→原输出投影；不维护原生mask／ratio，不调用fake-key Attention |

`SingleSparse`复用原`LivePair`的单Sparse实例、原Adapter oracle和初始化／发布／finish；
`SingleFull`复用`DenseSource`与`LiveFullKVExecution`，避免用假DROP维持Full状态机。
唯一核心扩展在`kvpress/research/sparse_kv_producer.py`：新增显式`backend_takeover`，
只允许与唯一实际reader匹配的Full或Sparse；保留原`sparse_takeover`仅验证入口及默认影子行为。
普通新入口不执行`torch.equal`／有限性读回等数值oracle；必要的形状、owner stream、版本与输出对象身份检查保留。
Graph输出仍借用到原`o_proj`消费，当前层返回后才由原同stream顺序推进下一步；Full不等待不存在的稀疏评分。

没有修改KVzap网络、threshold−4、W128、post(t)→U(t+1)、A+C更新kernel、Graph、C布局、FA Consumer或依赖。
两条Graph路径继续调用原生DynamicCache.update并保存私有后端，重复完整Cache维护仍实际执行／计费。
原生Full不被额外加入这份私有副本；本轮不声称已完成Cache替换、全层Sparse或质量验收。

### 30.2 正确性与测量分离

**Verified（代码合同）：**

- `validate`：每步核对完整集合Full或同集合Sparse的既有Dense Reference／误差门槛、当前QKV、数据／位置与真实投影；
  Sparse还执行原score／FIFO核对及原生mask为空检查。保存实际生成token和终态Tensor。
- `check`：走无逐步数值oracle的实际执行分支；模型结束并排空后，对该路径的validate核对全部生成token、终态KV／Graph输出、
  Sparse分数环及最终logits，要求逐值一致。它验证去掉校验同步后的生命周期，不强制参考token驱动模型。
- `bench`：仅使用请求阶段计时，保持普通模型执行；全过程的数值检查关闭，末端只核对本路径已验证的token轨迹和必要状态。
- `profile`：独立进程使用异步event／Host嵌套窗口，结束后统一解析，不在每个分项插入等待；不与普通wall混加。
- `memory`：独立进程分别记录准备／Prefill及Decode的allocated／reserved峰值，不保留验证Tensor或另一路后端。
- `first_jit`：空的路径专用Triton缓存、一个真实Decode输入；正式计时要求对应新合同的JIT与validate制品，且缓存条目不增长。

校验proof先审查再仅保留token身份，完整数值proof不留在测量进程；终态Tensor只在validate／check导出和比较。
普通总账包含请求准备、实际完整Prefill（含初始Packing）、全部Decode forward（含首次Graph及终态post）、最终排空。
模型／tokenizer加载与请求总账另列；验证proof读取单独登记，不当运行时算法费用。
层内计时为诊断，不能相加冒充整模型时间；调用`o_proj`、剩余33层、lm_head与argmax均实际包含在普通主wall。
沿用257次Decode forward定义：第一个记录token由Prefill产生，最后一次Decode的logits不再取样，不将此循环直接称作生产级257-token TPOT。

**明确的诊断限制：** 原生计时Adapter的部分标签仍名为`native_shadow`，在此入口代表实际原生计算窗口，并非另跑影子网络。
Graph接管后的输出投影尚无独立分项窗口，但它包含在普通Decode主账中，不记零、不据分项缺席声称被消除。
本轮分项event表示流上的时间区间，含Host发射间隙，不能直接作为算子活动时间或HBM吞吐。
validate的逐步oracle发生在其运行中，因此validate的wall不作性能证据；只在结束后进行的终态导出／核对位于请求计时之外。

### 30.3 本地检查与远端启动

**Verified（本地）：** 原`test_dms_device_observer.py`与`test_kvzap_live_comparison.py`共**44 passed**；
新增`tests/test_kvzap_single_path.py` **3 passed**。
新检查用实际GPU更新kernel／Graph和既有reader替身，验证Full／Sparse唯一reader的130步执行，
执行期间禁止GPU Tensor的`cpu/item/tolist/nonzero`；Full若请求DROP即失败，最终实际KV逐值核对。
另验证异步诊断不调用每阶段等待。源码语法、CLI与远程脚本`bash -n`通过。
这些本地检查不能替代真实模型／FA，也没有性能含义。

**Verified（资源及启动）：** 同时检查algorithm与algorithm_new；选择algorithm空闲GPU4，
A100-SXM4-40GB，UUID `GPU-607c36f4-adec-9aa7-4d7e-76350597f445`。
复用原`.venv`，启动脚本核对Torch2.10.0+cu128、Triton3.6.0、FA2.8.3.post1及Transformers5.0.0，环境不修改。

- tmux：`kvzap:3 single-path-1127-gpu4`，window `@187`／pane `%190`。
- 远端根：`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261127_single_path_r1/`。
- 脚本：[`run_remote.sh`](../experiments/co_design_kvzap_single_path_20261127_r1/run_remote.sh)。
- `code_frozen/`保留§28运行源码，`code/`只加入新入口／新测试并替换producer的显式单路适配。
- 输入沿用原真实请求／官方predictor，seed42、B257、层0／17／35；短场景192-token，目标场景4096-token。

顺序为：三路径192-token／4与130步validate＋check；三路径独立首次JIT；4K／257步validate＋check；
完整功能gate通过后，6组平衡排列的独立三路bench、2组独立profile及3个独立memory进程。
合计48个阶段，任何错误停止后续阶段；GPU每阶段前重新检查，保存GPU状态、Host负载、日志和退出码。
北京时间14:12:16开始。启动不等于通过；真实模型门槛、完整费用、回本与显存结果均待制品复核。

### 30.4 功能门槛通过，正式测量进行中

**Verified（远端实际检查＋本地摘要复核）：** 三路径192-token／4与130步、4K／257步的validate和check均完成；
另有三路径首次JIT。功能gate通过后，于北京时间**14:18:31**进入独立进程的同轮普通计时。
对应门槛见[`correctness_gate.txt`](../experiments/co_design_kvzap_single_path_20261127_r1/received/run/correctness_gate.txt)，
目标Sparse摘要见[`sparse_validate/summary.json`](../experiments/co_design_kvzap_single_path_20261127_r1/received/sparse_validate/summary.json)。

| 检查 | 已完成结果 |
| --- | --- |
| 三路径实际Attention数值 | 共3519次，含原生SDPA与对应Full／Sparse FA；原同集合门槛保持 |
| 两条Graph路径QKV生产／输出投影输入 | 各2346次逐值核对；每层唯一reader，原生Decode Attention调用0次 |
| Sparse原score／FIFO／分数环 | 各1182次，含Prefill，原阈值／成熟规则未改 |
| 去逐步oracle后的执行 | 九组check各与自己的validate生成token相同；远端完整终态KV、Graph输出、最终logits和Sparse分数环逐值一致 |
| 终态及固定B | 本地重新检查各摘要gate、token与终态元数据；均closed，Graph replay数等于实际步数，短4／130步公共token前缀一致，B均257 |
| 新生记录成熟边界 | 130／257步Sparse的post129成熟原Prefill长度位置，即首个Decode出生记录，仍由后继U130消费；原逐步集合／KV检查通过 |

本地已取得并检查这些完整摘要；大Tensor的逐值比较由远端check实际完成，未冒称已在本地再次重算全部Tensor。
check分支没有逐步generation finite检查、Attention数值记录或重复score／FIFO；其终态核对在运行并排空之后进行。
这为没有oracle读回／同步的实际单路执行提供了证据，但不扩大为跨stream、动态页池或所有请求的证明。

**启动阶段的Unknown（后续结果见§30.5—30.10）：** 正式普通计时／分项／显存是否全部完成、完整性能制品验收、Sparse相对对称Full／原生Full的净差额、启动回本和模型质量。
不从首组计时、小规模PASS、原后端收益或已关闭mask推导稳定性能收益；不同时进行评分并行、Cache／页管理重构或新kernel优化。

### 30.5 制品取回与失败范围：普通计时完成，分项及显存未完成

更新：2026-11-27。**Verified（原始制品＋本地CPU复核）：** algorithm任务于北京时间**14:25:17退出1**，
完整取回约298MB制品、日志及运行源码，共39份成功摘要。不是48个计划阶段全部通过：
九组validate／check、三路首次JIT和**6组×3路普通bench全部完成**；第一个`profile_g0_native`在清理时失败，
没有写出profile摘要，后续五个profile及三个memory均未启动，`accounting_gate.txt`没有生成。

失败来自独立profile入口的重复清理：`finish()`已调用`adapter.close()`恢复原`forward`；
随后`finally`以`slots is None or not slots.closed`判断，原生诊断Adapter的`slots is None`再次触发close，
第二次`del self.module.forward`报`AttributeError`。
普通native不安装Adapter；两条Graph路径有已关闭的slots，因此不经过这个重复删除分支。
该错误不能解释成Attention数值失败，也不能把未落盘的分项当作完成；本轮只定位，没有修改执行代码或补跑。
依据：[运行阶段](../experiments/co_design_kvzap_single_path_20261127_r1/received/run/stages.tsv)、
[失败日志](../experiments/co_design_kvzap_single_path_20261127_r1/received/run/profile_g0_native.log)、
[运行版本入口](../experiments/co_design_kvzap_single_path_20261127_r1/received/code/tools/run_kvzap_single_path.py)。

本地CPU复核进一步读取了九组validate／check的实际`terminal.pt`：**99个终态Tensor逐值一致且浮点有限**，
重新执行各自的数值／选择gate，3519次Attention、2346次QKV及投影输入、1182次score及分数环检查保持。
18份bench均与自己的验证轨迹相同；没有逐步数值oracle、诊断窗口或显存采样插桩；
每个Graph层257次实际reader调用、257次replay、终态post版本515、无未来输入登记／KEEP表。
Sparse共774次选择post，两个Full均不运行选择；不拿三路之间已经分歧的自由生成token作等价证明。
关键运行源码与本地对应文件核对一致（DMS仅末尾空行差异）。
复核计算保存在[CPU复核脚本](../experiments/co_design_kvzap_single_path_20261127_r1/review_results.py)与
[复核结果](../experiments/co_design_kvzap_single_path_20261127_r1/review_results.json)；它们只读取既有制品，没有运行模型或GPU实验。

### 30.6 三条单路普通计时：计入当前实际费用后没有回本

**Verified（6组普通计时，以下为算术均值，单位ms）：** 三路同一4096-token请求前缀、257次Decode forward、B257、
同一GPU4／原环境，六种排列各一次、各路独立进程。原生Full为全36层SDPA；同框架Full与Sparse仅层0／17／35接管，
其余33层原生Full。所有路径都实际驱动后续模型；Sparse的每步predictor、W128、DROP与commit实际执行并计费。

| 普通费用 | 原生Full | 同框架Full | Sparse |
| --- | ---: | ---: | ---: |
| 请求setup | 0.026 | 27.548 | 155.443 |
| Prefill，含路径自身初始化／初始Packing | 784.553 | 791.775 | 828.174 |
| 全部257次Decode，**已含首次Graph** | 8158.077 | 8721.722 | 9017.832 |
| finish／排空及终态统计 | 0.018 | 0.231 | 18.682 |
| **整请求wall** | **8942.818** | **9541.416** | **10020.286** |
| 整请求范围（6组） | 8850.375—9157.775 | 9454.217—9618.292 | 9906.951—10268.887 |
| 模型／tokenizer准备，单列 | 5198.917 | 5145.424 | 5159.190 |
| 模型／tokenizer准备＋整请求 | 14141.735 | 14686.840 | 15179.476 |

整请求还含约0.14—0.15ms阶段计时边界开销，不用表中四项四舍五入值代替主wall。
模型／tokenizer准备不是请求服务稳态；该加总也不是包括Python启动、所有模块导入和制品导出的完整进程寿命。
proof读取／校验是测量支撑，位于请求外单列，未将validate运行时间当性能。

| 配对组 | 原生Full请求wall | 同框架Full请求wall | Sparse请求wall |
| --- | ---: | ---: | ---: |
| 0 | 8931.057 | 9522.041 | 10089.736 |
| 1 | 8850.375 | 9520.905 | 10026.980 |
| 2 | 8940.810 | 9517.268 | 9915.898 |
| 3 | 8916.246 | 9454.217 | 9906.951 |
| 4 | 8860.643 | 9618.292 | 9913.262 |
| 5 | 9157.775 | 9615.770 | 10268.887 |

Sparse相对原生Full平均多**1077.468ms／12.05%**，相对同框架Full多**478.870ms／5.02%**，两者均**0/6组更快**。
逐组差额分别975.089—1176.605ms和294.969—653.117ms。百分比是均值之比，不是逐组百分比的均值。
加入各自模型／tokenizer准备后仍分别多1037.741ms／7.34%、492.636ms／3.35%，仍各0/6组回本。
同框架Full本身比原生Full多598.598ms／6.69%，所以不能把Sparse对原生Full的全部差距归因于裁剪或predictor。

配对event／wall均保留：Decode event均值为8157.971／8721.611／9017.700ms，对应上述wall。
它们在整个阶段首尾记录，中间包含Host发射间隙和GPU等待；event接近wall**不证明GPU算子占满这些时间**，
二者不能相加，也不能用差值计算全部CPU开销。

### 30.7 已有阶段归因与仍缺的分项

**Verified（普通阶段／已有嵌套子计时）：** Sparse比同框架Full多478.870ms，可按当前总账分成：
setup多127.895ms、Prefill多36.399ms、Decode多296.111ms、finish多18.451ms，以及微小边界差额。
这说明本轮差距不是只有初始化，Decode阶段也仍有净差额。

1. Sparse setup 155.443ms中，官方predictor加载均值**65.798ms**，三层predictor迁移／准备与W128环创建合计**43.334ms**；
   Adapter准备另有13.494ms，剩余是装配及其他setup工作。这些是setup的子项，不能再加到整请求上。
   Full没有predictor；同框架Full setup均值27.548ms、中位15.490ms，g5为91.272ms，保留该长尾，没有剔除。
   Sparse setup范围136.286—191.250ms。依据入口`setup()`、`SameStreamKVzapFrontend.__init__`及各摘要子计时。
2. 三层**首次Graph完整准备**，Full／Sparse合计**493.954／518.215ms**，已经包含在Decode中。
   其中预热＋三次恢复为**477.170／506.751ms**，实际capture为**5.474／5.532ms**，其余是快照、恢复及未单列准备。
   所以约半秒不是“纯Graph capture”；主要已定位到首次预热窗口，不能进一步未经trace就认定全是GC、编译或FA计算。
   本轮没有更细的驱动／库冷启动分解。
3. 仅作账面诊断，扣掉各自已记录的Graph准备，Decode剩余为原生Full **8158.077ms**、同框架Full **8227.768ms**、
   Sparse **8499.617ms**。Sparse仍比同框架Full多**271.849ms**、六组均为正，按257次折算约**1.058ms／次**。
   这是包括整模型和其他首次执行费用的剩余平均差，**不是单步后端计时、纯predictor费用或已测稳态TPOT**。
   当前257步没有显示“只要摊销初始化即可回本”；更长输出下差距是否改变仍Unknown，不能线性外推必然转正。
4. Sparse finish的18.682ms不全是必要排空：源码`LivePair.finish()`在此窗口调用`refresh_accounting()`和`state.accounting()`，
   包括`lengths_cuda.cpu().tolist()`、DROP统计`.sum().item()`等终态报告读回，另有实际排空／关闭。
   它们已经计入主账，没有在本次复核中扣掉；没有独立分项，不能把18.682ms全部称作必要生命周期成本或全部称作可省成本。

**Unknown（本轮缺失）：** 每步MLP GPU活动／Host调用、W128成熟判断、QKV生产、post／commit、DynamicCache复制、
局部更新、Attention以及提交／同步各自占多少。profile没有落盘，普通阶段差值无法拆出这些数；
旧影子实验的分项只能解释待查方向，不能代替本次真正单路的测量。
源码能确认原生mask维护／fake-key Decode Attention在选定Sparse层已不执行，
但原生DynamicCache仍追加完整历史，私有Full／Sparse后端也保留自己的KV；这些复制与生产／评分Host调用均仍真实发生。
不能据此断言现在最大的瓶颈就是某一个kernel或predictor。

**Verified（首次JIT边界）：** 三路专用空Triton缓存的一步请求总账分别为859.800／2636.063／2955.601ms，
Full／Sparse其中Graph准备为1701.259／1822.841ms。两条Graph路径缓存JSON条目0→6；18份普通bench条目保持不变，
首次JIT已分开记录，普通计时仍支付每个新进程的首次Graph／预热。
一步`first_jit`包含setup、Prefill、一次Decode及finish，**不是纯编译时间**；不能把整个一步请求再加到257步请求上。
因此本轮可判断“预编译缓存下、计预测器／请求初始化／首次Graph仍不回本”，
但没有测得精确的“完全冷缓存257步、编译单项分离”的总账；不伪造该数。

### 30.8 显存：有私有KV池证据，没有独立峰值结果

本节记录原普通计时轮的证据边界；后续独立峰值补测见§30.15，原失败及缺项记录保留。

**Verified（终态状态账本，六组一致）：** 三个选定层的私有Full KV池合计**51.011719MiB**；
Sparse私有KV页池合计**15.625MiB**，少**35.386719MiB**。Sparse实际存活KV payload为**11.897949MiB**，
另外有约**0.268791MiB**页／位置等GPU元数据；池容量、实际payload和元数据是不同量，不能混称压缩率。
Full私有池三层均为17.003906MiB；Sparse层0／17／35分别为2.75／10.75／2.125MiB。
原生Full没有额外私有后端池，不代表没有原生KV。

**Unknown（独立memory未运行）：** 三路allocated／reserved峰值及整模型峰值差额。
不能把35.386719MiB说成实测整进程峰值节省，更不能沿用上轮影子结果的35.05MiB作为本轮数字。
本轮只有三层稀疏，36层原生DynamicCache仍保留，两条Graph路径还有额外私有池、Graph工作区／快照，Sparse还有predictor。
因此逻辑上少读／保存到私有稀疏池的KV，不等于原生Cache已经释放，更不等于模型权重也变小。
GPU状态采样覆盖全流程，最高17591MiB，只作资源记录；它包含验证阶段、CUDA上下文和缓存，采样也可能漏峰，不能代替独立allocator峰值。

### 30.9 公平性与适用范围

**Verified（当前实现的有界同轮对照）：** 同卡／同前缀／同容量／同Decode次数／同环境，六种进程顺序平衡，
没有用逐步oracle的时间替代普通性能；所有实际生产、选择、原生Cache维护、后端、初始化和首次Graph都留在普通主账。
GPU全程772个状态样本；进程采样每次最多一个该卡compute进程，每阶段空闲检查通过。
但采样不能保证采样间隔内绝对独占；共享Host一分负载在普通阶段为8.53—32.54，存在系统波动，
只报告保留全部六组的观察，不把均值差当作完全隔离平台上的常数。

以下边界必须与结论同时保留：

- **Full对照职责不同。** 原生Full回答当前端到端实现是否值得；同框架Full控制共同固定出口／Graph／私有后端开销。
  原生是SDPA，同框架Full／Sparse是FA kvcache，不能把三路差值全称作算法稀疏收益。
- **不是同轨迹微基准或质量证明。** 三路实际自由生成，在后续token／hidden上分歧；同框架Full与原生Full也可能因数值次序分歧。
  每条路径对自身validate／同输入Dense Reference通过，不等于三路输出或任务质量等价。
- **不是Cache完全替换。** 只有三层接管，原生DynamicCache重复维护已经付账；当前实现可比，不代表最优Full服务框架或成熟Sparse系统的性能上限。
- **不是完整测量验收。** 普通请求计时结论可用；分项、显存未完成。不同于旧双后端影子／全层DMS背景，不能直接拼接旧逐层µs与这次整请求ms宣称优化收益。

### 30.10 本轮验收结论与停止位置

| 项目 | 状态及结论 |
| --- | --- |
| 三路单路执行、原选择及post下一步生效、去oracle后生命周期 | **Verified**，既有功能门槛和九组实际终态复核通过；限本次输入／选定层／同stream |
| 4K／257步六组普通性能及完整当前请求计费 | **Verified**，Sparse较原生Full慢12.05%，较同框架Full慢5.02%，各0/6组回本 |
| 初始化／首次Graph以外是否已显示净收益 | **Verified（阶段诊断范围）**，扣已记录Graph后Sparse Decode剩余仍更慢；不能据此宣称逐步后端本身变慢 |
| 完整分项瓶颈、独立显存峰值 | **当时Unknown**，首个profile清理失败、memory未启动；后续补测验收及仍有的分项限制见§30.12—30.16 |
| 长输出回本、质量等价、全层Sparse、真正释放原生Cache | **Unknown**，本轮未提供这些证据 |

本轮完成制品取回、CPU复核和本地报告更新，**没有继续优化、修补运行代码或启动新实验**。
若后续补齐原计划，首先需要修复诊断入口的重复close，然后补齐独立profile／memory；这属于未完成的原验收项，
不能把本轮失败当作支持立即开展新优化的依据。

### 30.11 诊断清理修复与缺失测量补跑

更新：2026-11-27，用户授权修复重复close并补齐分项／显存，保持已完成普通计时和冻结基线。

**Verified（源码及本地检查）：** 只修改`tools/run_kvzap_single_path.py`的请求结束清理：
`close_adapters()`在每个Adapter成功排空、恢复forward后，从待清理字典移除它；正常finish和finally共用该清理函数。
finally不再根据是否有固定slots推断是否已经close；若关闭途中失败，已经完成的对象不再重复关闭，未完成对象仍保留用于异常清理。
没有改变Adapter内部、生产者／选择前端、post边界、Graph、A+C、Consumer或计费阶段；没有吞掉关闭错误。

`tests/test_kvzap_single_path.py`新增继承forward／实例forward两种实际Adapter恢复检查，以及部分关闭失败的检查。
该文件共**6 passed**：包括原两种130步单reader GPU功能检查及异步诊断不逐项等待检查。
远端复制源码与原运行版逐文件比较，只有测量入口和该测试文件不同；脚本`bash -n`及修改文件语法检查通过。

**Verified（资源与启动）：** 同时检查algorithm与algorithm_new；选择原实验的algorithm GPU4，
同一A100-SXM4-40GB／UUID `GPU-607c36f4-adec-9aa7-4d7e-76350597f445`，检查时约40313MiB空闲、没有compute进程。
原`.venv`的Torch2.10.0+cu128／Triton3.6.0／FA2.8.3.post1／Transformers5.0.0保持。

- tmux：**`kvzap:4 single-diag-1127-gpu4`**，window `@188`／pane `%191`。
- 远端独立根：`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261127_single_path_diagnostics_r1/`。
- 本地补测脚本：[run_remote.sh](../experiments/co_design_kvzap_single_path_diagnostics_20261127_r1/run_remote.sh)。
- 从原单路任务复制源码及已预热Triton缓存到补测根，仅替换上述两个文件；原18份bench、全部proof、源码、缓存和结果目录均不写入。
- 复用原请求／模型／predictor，4096-token、B257、层0／17／35、W128、threshold−4、seed42；所有步骤独立进程，同卡执行。

**执行顺序：** 三路各先做4K／4步validate、check和实际profile，共9个功能／诊断冒烟阶段。
validate须通过原门槛，check比较自身validate的完整终态，profile须正常清理并落盘；还核对原257步验证轨迹的四步前缀。
全部通过后，补原计划两组profile（native→full→sparse及反向），选点仍为0／1／2／128／130／256／257，
再分别运行三路独立memory。目标9个补测阶段均引用原4K／257步验证及首次JIT证据，要求无新Triton缓存条目。
保存GPU状态、进程／Host负载、阶段日志和退出码；任何阶段失败停止后续阶段，不覆盖原失败制品。

**Verified（单次启动检查）：** 14:48:37开始；截至14:49:14，原生Full的4K／4步validate、check和profile均通过，
此前失败的原生诊断实际完成清理并落盘；随后进入同框架Full的短程验证，tmux仍运行、没有终态退出码。
**Unknown（当时启动状态，后续验收见§30.12—30.16）：** 三路完整功能门槛、六份257步分项和三份独立峰值仍待运行完成后验收。
补测是另一个时间段的诊断／显存观测，普通延迟结论仍以§30.6原18份bench为准；不能用诊断wall替换普通wall或将嵌套分项相加。
本轮不重跑普通计时、不精简前端、不评分并行、不调整执行路径或Cache／页管理。

### 30.12 补测完整取回及功能／计费复核

更新：2026-11-27。**Verified（远端原始制品＋本地CPU复核）：** 补测于北京时间**14:53:43退出0**。
完整取回234,344,881字节制品，包含18份摘要：三路各validate／check／profile短程检查共9份，
六份4K／257步profile及三份独立memory。完整profile有**1290条异步窗口记录**，短程profile另有375条；
日志、运行源码、源码差异、GPU／Host状态和终态Tensor均保留。

本地重跑原验证gate，三路4步共**36次Attention数值、24次QKV及24次输出投影输入、15次score及15次窗口核对通过**；
三个check的**33个终态Tensor**与各自validate逐值一致且浮点有限。四步生成前缀与原257步验证一致。
六份完整profile和三份memory均与原各自257步验证的生成token相同；普通执行没有数值oracle，Sparse的774次选择post及
每层257次唯一reader／replay、终态版本515、无未来KEEP表／QKV登记保持。两条Graph路径的终态KV状态账本与原普通计时一致。
目标补测Triton条目不增长；18份原普通计时仍保留，没有重跑或覆盖。

依据：[远端完成门槛](../experiments/co_design_kvzap_single_path_diagnostics_20261127_r1/received/run/accounting_gate.txt)、
[CPU复核及统计脚本](../experiments/co_design_kvzap_single_path_diagnostics_20261127_r1/review_results.py)、
[本地复核结果](../experiments/co_design_kvzap_single_path_diagnostics_20261127_r1/review_results.json)。
运行源码与原版逐文件比较，仍只有单路入口清理和对应测试不同；本次取回复核不修改这些执行代码。

### 30.13 逐步诊断：后端重放有局部收益，新增选择与交接费用仍在

**Verified（异步窗口计时，非kernel活动trace）：** 以下选取**U2／128／130／256／257**，
排除Prefill和首次Graph的U1；两组×三层×五个选点，每行30个样本，均值单位µs／层／次。
Host为被包裹Python调用跨度，event为同stream事件区间，两者不相加。
`step`包含`cpu_ready_check`与`graph_replay`；Sparse `post_and_commit`包含`post`及其借用／commit子项，不能重复累计。

| 诊断窗口 | 原生Full Host / event | 同框架Full Host / event | Sparse Host / event |
| --- | ---: | ---: | ---: |
| QKV生产，含投影／归一化／RoPE；Graph路径还含固定出口发布 | 424.575 / 310.921 | 454.037 / 355.328 | 445.267 / 336.009 |
| 原生DynamicCache.update | 26.418 / 43.042 | 27.585 / 39.663 | 27.206 / 38.468 |
| 原生SDPA Attention，单独窗口 | 55.059 / 63.795 | — | — |
| 后端step，含检查／Graph提交／状态推进 | — | 75.495 / 95.334 | 73.756 / 76.561 |
| ↳ Graph replay，已含于step | — | 12.663 / 49.937 | 11.076 / 33.212 |
| 选择前端setup，逐步边界与输入检查 | — | — | 11.009 / 11.230 |
| predictor调用 | — | — | 100.690 / 118.716 |
| W128分数环／成熟DROP | — | — | 56.821 / 71.953 |
| post及最终producer commit，外层窗口 | — | 17.804 / 22.801 | 102.174 / 113.220 |
| ↳ Sparse backend post，已含于上一行 | — | — | 66.214 / 75.810 |
| ↳ 借用当前DROP引用，已含于post | — | — | 0.990 / 11.947 |
| ↳ backend CPU commit，已含于post | — | — | 1.839 / 11.469 |

原生路径仍沿用标签`native_shadow`，在此代表实际原生计算，没有另跑影子Attention。
原生输出投影另测得42.106／70.144µs；Graph接管路径的输出投影包含在原普通主账，但**没有单独诊断窗口**，不能当作零。
Graph内部的供给、三个更新kernel与FA没有在本次重放中逐项拆开；Graph replay不是纯Attention，
与原生SDPA一行的输入组织／工作边界不同，不能把两行差值全解释成稀疏收益。

**这组数据支持的判断：**

1. **Sparse后端存在局部执行收益。** 同组同层同选点的Graph event，层0／17／35相对同框架Full分别平均少
   **20.173／8.499／21.504µs**，各10/10个配对选点更短。层17的保留量更大、节省更小，与已有存储状态相符；
   这只是本次三个层的观察，不是控制变量实验。Host step均值只从75.495降到73.756µs，Host管理并未随KV量同比缩小。
2. **选择与交接是本次新增费用的重要来源。** Full没有predictor或W128；Sparse额外有约100.7µs predictor调用、
   56.8µs成熟处理及11.0µs前端setup窗口。Sparse外层post约102.2µs，Full约17.8µs。
   从执行路径和选点量级看，这些费用足以解释为什么后端局部窗口节省没有直接变成整请求收益；
   不能据这30个插桩样本乘以771，将其伪装成对原普通总差额的精确分解。
3. **post的102.2µs并不是“复制KEEP要102µs”。** 当前成熟DROP留在GPU固定出口，后端只借用引用，已测借用本身Host约1µs；
   backend标量commit约1.8µs。外层还包括生命周期／stream／形状／别名检查、Python回调组织、最终producer确认和诊断插桩。
   两路post的插桩嵌套深度不同，其差值不能直接当成普通路径的净管理开销。
   最终producer commit没有独立子窗口，不能把外层减去两个子项的残差全算成必要CPU工作或全算成可删除冗余。
4. **三路都有较大的共同模型及Cache费用。** QKV生产Host窗口约425—454µs，原生Cache追加约26—28µs；
   这些仍实际执行，Sparse没有释放原生历史，也没有消除原生Cache的追加复制。
   但三路Cache窗口相近，不能把Sparse相对同框架Full的全部差距归因于历史复制。其余33层和模型其余算子也没有因此变稀疏。

**Unknown（不能由本次窗口计时推出）：** 100.690µs中MLP纯GPU活动、Host调用与可重叠等待分别占多少；
Graph内部更新和Attention的精确比例；逐步完整Host空隙；两条接管路径的独立输出投影费用。
本次没有CUDA kernel trace。例：仅保存DROP引用不发GPU算子，Host约0.990µs，event却约11.947µs，
已经说明event还包含发射／调度间隙；不能把它当成GPU搬运8个决定要12µs，也不能与旧MLP纯kernel数据直接比较。

### 30.14 初始化、收尾和原普通计时之间的关系

**Verified（仍以原18次bench为性能结论）：** 原生Full／同框架Full／Sparse整请求均值仍为
**8942.818／9541.416／10020.286ms**。Sparse较原生慢**12.05%**、较同框架Full慢**5.02%**，各0/6组回本。
这些总账已包含预测器、初始Packing、全部模型计算、首次Graph及收尾，不能再加诊断子项。
原普通计时中，Sparse相对同框架Full的478.870ms差额仍分布在setup **127.895ms**、Prefill **36.399ms**、
Decode **296.111ms**、finish **18.451ms**及微小计时边界。扣各自已记录Graph准备后Decode剩余差271.849ms，
只能作阶段账面诊断，不是本轮重新测得的稳态或纯后端差额。

**Verified（补测Prefill窗口及源码）：** 两组诊断的三层Full私有后端initialize Host合计30.129／30.167ms，
Sparse initialize为406.377／302.437ms，其中`initial_selection_readback`合计339.205／238.996ms，
但对应event仅0.949／0.703ms。Sparse初始集合通过成熟DROP的`.cpu()`形成CPU选择集合，
Host窗口会等待此前尚未完成的GPU Prefill／评分工作，不能将这239—339ms全部归为额外Packing，或全部归为CPU集合计算。
它还会与前面异步GPU窗口覆盖相同工作。实际初始页状态构建窗口Host合计39.034／30.989ms；
后续槽位、位置和context准备也存在，但均是initialize子项。
这解释了为什么不能用诊断中的数百ms直接替换普通Prefill仅多36.399ms的净差额；本次不扣除等待或更改初始化策略。

**Verified（收尾边界）：** Sparse profile finish总wall为17.636／17.521ms，
但其中单独包裹的后端`finish`排空调用仅约数十µs／层；外层仍含终态账本读回、统计、Adapter关闭及报告组装。
因此此前约18.7ms的普通finish不等于纯必要排空成本；统计／检查与必要关闭尚无完全独立计时，不能把差额全部指定给某一个操作。

两组profile整请求wall分别为native 9053.748／9052.230ms、Full 9824.928／9618.128ms、
Sparse 10308.819／10019.414ms；相对各自原普通均值变化约−0.01%到＋2.97%。
这是插桩与不同进程／时段波动的混合，不能相减得到纯插桩成本，也不能因总时间接近就认为每个局部小窗口没有扰动。
profile只用于定位方向；首次JIT和首次Graph的原计费边界保持，不产生新的长输出回本结论。

### 30.15 独立显存：较同框架Full有节省，仍高于原生Full

**Verified（各路径一个独立memory进程，单位MiB）：** 三路加载模型后的allocated均为15624.606MiB。
在请求setup前重置峰值，Prefill结束采样并再次重置，Decode结束、finish与终态导出之前采样。
下面“测量窗口最大值”取setup＋Prefill和Decode两段峰值的最大值；不是包括模型加载临时空间、finish及制品导出的完整进程峰值。

| PyTorch allocator指标 | 原生Full | 同框架Full | Sparse |
| --- | ---: | ---: | ---: |
| setup＋Prefill peak allocated | 16626.794 | 16677.880 | 16655.866 |
| Decode peak allocated，含首次Graph | 16253.824 | 16304.931 | 16283.534 |
| Decode结束allocated | 16245.288 | 16296.398 | 16275.001 |
| **测量窗口最大allocated** | **16626.794** | **16677.880** | **16655.866** |
| 测量窗口最大reserved | 16946 | 17044 | 16948 |

Sparse的测量窗口最大allocated比同框架Full少**22.014MiB**，但比原生Full多**29.072MiB**；
Decode峰值分别少**21.397MiB**、多**29.710MiB**。本次不能说Sparse已经比原生Full节省整模型显存。

私有KV池账本仍是Full **51.011719MiB**、Sparse **15.625MiB**，少**35.386719MiB**；
这与实际allocated只少约21—22MiB并不矛盾：Sparse还有predictor、GPU元数据、分数窗口和其他运行时Tensor。
以Decode结束allocated作同一时点比较，私有KV池节省之外的净额抵消约13.990MiB；
它是残差账，不是逐对象allocator归因，不能全部指定给predictor权重。
原生Full没有额外私有后端；两条Graph路径继续保留36层原生DynamicCache，因此Sparse只是缩小了额外三层私有池，
并没有把原生Full Cache替换掉。模型加载后的约15.26GiB常驻分配及未稀疏的33层也不会随这三层裁剪消失。

reserved代表PyTorch缓存分配器保留量，受分配／释放次序及Graph池影响；不能把Full／Sparse最大reserved相差96MiB
称为有效KV少用了96MiB。上述结果是单次独立allocator测量，没有重复峰值稳定性统计，
也不覆盖PyTorch之外的CUDA上下文／第三方分配，不与nvidia-smi整卡采样混用。
依据：三路[原生Full](../experiments/co_design_kvzap_single_path_diagnostics_20261127_r1/received/memory_native/summary.json)、
[同框架Full](../experiments/co_design_kvzap_single_path_diagnostics_20261127_r1/received/memory_full/summary.json)、
[Sparse](../experiments/co_design_kvzap_single_path_diagnostics_20261127_r1/received/memory_sparse/summary.json)原始摘要及入口峰值重置位置。

### 30.16 公平性、验收结论与仍未知的内容

**Verified（限定合同内）：** 本次补测与原普通计时使用同一物理GPU4、模型／请求前缀、B257、257步及原环境。
完整合同和各自生成轨迹匹配；新源码只有清理修复，原选择、生效边界、C布局及当前GPU生产者不变。
两组诊断采用正反顺序；显存是各自单路独立进程，没有同时保留另一对照后端或数值proof Tensor。
GPU状态305个样本、每次compute进程采样最多一个，Host一分负载10.97—14.17；未观察到该卡并发计算进程，
不把间隔采样当作绝对独占证明，也不声称共享Host无波动。

**比较是当前实现的有界公平对照，不是已证明质量等价的最优系统对照：**
原生Full为SDPA，两条Graph为FA；同框架Full用于控制共同供给／Graph／重复Cache费用。
三路均真实自由生成，只对自己的验证轨迹及同输入数值reference负责，跨路径token／hidden和任务质量不等价。
只接管三层、原生Cache仍保留，这些限制不能随分项测量完成而取消。
普通耗时来自原六组bench，补测分项来自另一时段的两组profile；可以解释费用来源，不能拼出一条新的“优化后整请求”曲线。

| 验收项 | 结果 |
| --- | --- |
| 重复close修复、三路短程功能及无oracle终态 | **Verified**，全部通过 |
| 原计划六份257步分项与三份独立显存 | **Verified**，完成并取回复核，原失败记录保留 |
| Sparse后端局部重放收益 | **Verified（诊断选点）**，三层各10/10配对event更短；不扩展成纯Attention或整请求加速 |
| 计入预测器／初始化／首次Graph是否回本 | **Verified**，原普通六组均未回本，分别较原生／同框架Full慢12.05%／5.02% |
| 显存收益 | **Verified（单次allocator测量范围）**，较同框架Full小，仍高于原生Full |
| MLP纯GPU活动、Graph内部算子分解、全部Host空隙、接管输出投影独立费用 | **Unknown**，窗口诊断不等于完整kernel归因 |
| 质量等价、长输出回本、全层Sparse、去原生Cache后的性能／显存 | **Unknown**，本轮未验证 |

本轮仅取回制品、执行CPU复核并更新本地记录；未修改执行代码、依赖或选择策略，未启动新实验，也未继续优化。

### 30.17 Drive同步与阶段收束讨论

更新：2026-11-27。已将§20—30.16的进展同步至现有[Drive讨论文档第二十二节](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)，
并更新首页当前状态；回读确认新增正文、结果表及标题一致，原有章节和GPT讨论保留。
同步内容包括固定出口与单次Graph、同stream选择前端、真实三层接管、三路普通计时及补测、显存／公平性边界和剩余Unknown。
本地报告及原始制品仍是正式证据，Drive用于讨论。

**Proposed（待用户与GPT讨论）：** 将当前状态收束为“KVzap GPU基线与选定层真实单路接管验证已建立；当前实现尚未获得完整收益”。
不将每个可优化热点都视为基线无法结束的理由；下一步应选择一个可证伪的系统机制，先明确同语义GPU对照、完整计费和继续／停止条件。
评分并行、Cache替换、全层接入、长输出和动态页管理都是候选，不是本轮自动授权的任务清单；专用硬件仍需独立增量证据。
本次仅同步文档和记录讨论边界，没有修改执行代码或启动实验。

## 31. 成本与收益联合判断：选定层Cache所有权的有界验证

更新：2026-11-27；用户授权先联合判断，再开展一次有界验证。承接Drive§23的成本—收益讨论，
保持KVzap选择、W128、post(t)在U(t+1)生效、A+C布局／三个更新kernel／Consumer和依赖环境。
**Proposed为验证假设，代码检查及已执行功能检查分别标记；远端性能结论在完整结果复核前均为Unknown。**

### 31.1 联合判断：工作义务与当前实现分开

| 工作 | 必要义务与当前证据 | 成本／收益判断及本轮处理 |
| --- | --- | --- |
| 原MLP与W128成熟决定 | **Verified**，保持算法必须产生相同score／最终DROP及生效边界；§30 predictor Host窗口约100.690µs、成熟窗口56.821µs | 必要工作不代表这些窗口是下界；融合／重叠可研究，但本轮不改，避免同时改变生产与存储两个机制 |
| QKV模型生产 | **Verified**，Full／Sparse都需要投影、RoPE和当前KV；选点Host约425—454µs | 共同模型成本，不全是稀疏增量；固定出口和Graph保留 |
| 更新与交接 | **Verified**，记录身份、长度、成熟替代和读者顺序必须正确；C已去掉128行shift | 每步借用DROP约1µs，外层post约102µs混合检查／回调／插桩，不能全称必要或冗余；本轮不删检查、不改提交链 |
| 被接管层原生历史副本 | **Verified（源码）**，真实Decode使用私有后端输出，但原DynamicLayer仍对完整历史做两次cat；原生Cache.update Host约26—28µs | **Proposed**：历史只归私有后端，模型接口保留逻辑长度与当前KV；既减少历史复制，也释放重复存储。Full／Sparse对称改，避免把共同收益算作稀疏独有贡献 |
| 未接管33层 | **Verified**，仍使用原生Attention及完整Cache | 保留其数据／接口义务，不能把全部DynamicCache删除 |
| Page／槽管理 | **Verified**，当前逐head静态预留、固定block table、GPU长度与位置／recent-slot更新；`SlotReusePagedKV.create/accounting`可核对 | 没有逐步动态申请、共享池或空闲链回收，不能虚构这些时间。预留闲置槽／页尾与metadata仍计容量；本轮不改页机制 |
| finish与初始读回 | **Verified**，普通finish含统计与必要排空，Prefill `.cpu()`还等待前序GPU工作 | 费用确有可区分部分，但不是全部可删除；保持原计费，不通过扣账制造收益 |

**Verified（当前收益）：** §30配对选点Graph event为Full49.937／Sparse33.212µs，三层各10/10更短；
私有KV池51.011719→15.625MiB。完整请求仍慢12.05%／5.02%，Sparse窗口最大allocated仍比原生Full多29.072MiB。
因此本轮选择“存储所有权”这一单一变量：它有明确的重复工作证据，同时有物理驻留容量和执行费用两个可检查结果。
不预设它是最大延迟瓶颈，不要求本轮一定回本；其他前端／交接机制仍保留后续研究位置。

### 31.2 最小接口与实际修改

**Verified（远端源码调查）：** algorithm原环境Transformers5.0.0的Qwen3Model用
`past_key_values.get_seq_length()`生成下一步cache_position，再生成position_ids／RoPE及causal mask；
`Cache.get_mask_sizes`委托给每层，DynamicLayer以`get_seq_length()+query_length`返回逻辑尺寸。
原DynamicLayer.update对K/V各做一次历史拼接。被接管层的Attention observer实际返回私有Graph输出；
prepared KVzap MLP评分使用当前hidden，额外读取KV的路径主要是接口形状检查和后续publication长度。
不能把一条当前KV的物理行数当作完整原位置长度。

**Verified（代码，待真实模型验证）：**

- `sparse_kv_producer.py`新增`BackendOwnedCacheLayer`和`handoff_selected_cache`。仅在完整原生Prefill及选定层初始私有Packing已沿owner stream提交后，替换三层的原生历史对象。
  Cache层保留逻辑tokens计数、原mask尺寸合同及当前固定K/V出口引用，Decode更新只推进逻辑长度，不再cat历史。
  同stream allocator复用及原Prefill阶段完成等待保留，不新增逐层同步或empty_cache。
- Full／Sparse均通过`--selected-cache backend`显式启用，默认`retained`仍为旧基线；原生Full禁止此选项。
  其余33层不改；保留初始Packing、既有A+C执行和所有预测／发布费用。
- `LivePair`／`SingleFull`在候选Decode接受一行当前KV，原位置与Oracle完整集合按逻辑长度计算；验证使用独立pristine历史，不能把它当在线存储。
- DMS的prepared frontend按当前视图核对形状；device callback从frontend逻辑长度发布cache_len／成熟位置。
  score、阈值和窗口算法未改，普通路径没有由此引入GPU读回。
- 入口在Prefill窗口内计入所有权交接，终态检查36层逻辑长度和实际backing行数；报告被释放的原生storage引用字节。
  初始释放字节不是allocator峰值或HBM事务；共享当前出口也不重复计新增存储。
- 候选仅支持本次单请求、单Query、同stream、无offload／beam／crop／请求复用的运行合同。
  这些未支持操作显式报错；旧历史一旦释放，不能自动退回原生Attention。异常沿已有排空关闭路径结束本次请求。

本轮修改范围为上述producer、DMS长度发布、已有live／single入口和两个现有测试文件；不新增GPU kernel或重构Attention。
完整原生Prefill仍保留，交接位于Prefill结束，因此**不能预先声称会降低此前已经出现的Prefill峰值**；
主要容量观察是交接后／Decode的实际allocated，完整请求窗口峰值同时保留。

### 31.3 验证目标、对照与停止条件

**Proposed（本轮合同）：** 复用原4K／257步请求、Qwen3-8B／官方predictor、层0／17／35、threshold−4及B257。
五路为原生Full、保留副本Full、后端所有权Full、保留副本Sparse、后端所有权Sparse。
保留副本版须与冻结§30结果的自身轨迹／终态一致；两种所有权下同一路径须满足原数值门槛并逐值比较token、logits、K/V、分数环、选择／成熟边界。
这能验证本次变量未改变算法／数值路径，不代表Full与Sparse之间任务质量等价。

先执行本地及远端原环境检查、192-token／4与130步候选validate＋无oracle check，再做五路4K／257步完整validate/check。
每路首次JIT独立空缓存记录。只有以上门槛通过，才进入六组五路普通计时、正反两组分项及每路独立显存；
Full／Sparse的保留／接管对照相邻并各三次互换先后，原生Full在首／中／末各两次，全部同GPU独立进程。
普通event/wall、模型加载、setup、Prefill／交接、首次Graph、Decode、前端／post／finish全部保留；诊断不能重算普通总账。

本轮回答三个问题：

1. **成本必要性：** 在当前限定合同下，三层完整原生历史及逐步cat是否确实可以取消，而原位置、选择和生效边界不变？
2. **实际收益：** 比较交接后／Decode实际allocated与完整窗口峰值；分别比较两路Full、两路Sparse的普通时间和Cache诊断。
   同时与本轮原生Full比较，区分共同去副本收益与稀疏独有净差。逻辑复制字节只作工作量，不冒充HBM计数。
3. **剩余差额：** 去副本后选择／成熟／发布费用是否仍覆盖局部后端节省？若延迟无稳定改善但Decode驻留下降，分别报告，不继续调参追求胜例。

功能／同轨迹门槛失败即停止性能阶段；GPU占用或环境不符则停止启动后续阶段，不抢卡或更改依赖。
如果没有实际驻留下降，检查引用是否仍保留；若功能正确且驻留下降而整体仍无收益，接受限定负结果。
本轮不扩到全层、长Decode、动态页池、评分并行或RTL，结束后先取回复核再决定下一机制。

### 31.4 本地检查与运行准备

**Verified（本地）：** 首轮四个相关测试文件74 passed；随后对新增当前KV视图／逻辑长度发布的DMS用例单独运行12 passed，
合计76个不同检查已有通过证据（74项中DMS原有10项重复，新增2项）。本地GPU用例执行真实Triton／Graph，Attention为测试reader；
本地Torch2.11／Transformers5.2，不能替代远端Torch2.10／Transformers5.0的真实模型证据。
Cache测试验证历史Tensor引用释放、130次逻辑位置推进、当前出口借用、未接管层不变，以及不支持操作拒绝。

两台远端均已检查；algorithm GPU4、5、6及algorithm_new GPU1、7在检查时空闲。
优先复用原algorithm GPU4（A100-SXM4-40GB，UUID `GPU-607c36f4-adec-9aa7-4d7e-76350597f445`），启动前再次检查。
本地运行入口：[run_remote.sh](../experiments/co_design_kvzap_cache_ownership_20261127_r1/run_remote.sh)。
远端预定独立根：`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261127_cache_ownership_r1/`；
使用原`.venv`、原请求及权重，新源码／缓存／结果独立，冻结§30原始目录不写入。
**Unknown：** 远端真实模型门槛与性能／显存尚未执行完成，不将代码实现或本地通过视作本轮收益成立。

**Verified（原环境CPU接口检查与实际资源阻塞）：** 代码／入口已同步到上述独立根。启动前复查时algorithm GPU4／5／6已被其他进程占用，
八卡均有计算任务；空闲显存不足且不满足独占比较。algorithm_new GPU1／7虽空闲，但现有FastKVZip环境实际为
Torch2.7.0+cu128／Triton3.3.0／Transformers4.51.3／FA2.8.3.post2，没有本项目`.venv`。
它不满足本轮已核对的Transformers5.0生产者合同；没有擅自改依赖、移植接口或沿用跨环境proof。

仅在algorithm的`tmux kvzap`独立窗口执行`--cpu-check`（显式隐藏CUDA设备），原Torch2.10／Transformers5.0环境
**14 passed、7个GPU用例按预期skipped**，检查已结束。首轮收集因冻结源码包未带测试helper而失败，补齐已有helper后重跑通过；
原失败日志保存为`cpu_preflight_missing_helpers.*`，成功记录为`cpu_preflight.log/exit`，均取回本地实验目录。
这是测试打包修正，不是算法或环境修改。继承mask尺寸合同的新增检查也在本地单独通过。

**上述资源检查时的停止状态：远端真实模型／GPU功能门槛和性能流水线未启动，没有GPU任务在后台等待或自动轮询。**
运行入口已准备；随后用户通知资源空闲，启动情况见§31.5。当前没有本轮加速或实际显存收益结论。

### 31.5 远端资源复查与流水线启动

**Verified（启动与环境，2026-11-27北京时间17:33）：** 再次同时检查两台服务器，algorithm的GPU4／5／6均无计算进程、利用率0%，
各有40313MiB空闲；algorithm_new的GPU1／7也空闲。本轮沿用原algorithm GPU4及其既有5.0环境，未切换依赖。
实际启动时环境检查通过：Torch2.10.0+cu128、Triton3.6.0、Transformers5.0.0、FlashAttention2.8.3.post1、SM80，
`force_cudagraph_gc=False`。物理GPU UUID仍为`GPU-607c36f4-adec-9aa7-4d7e-76350597f445`。

在`tmux kvzap:1 cache-owner-1127-gpu4`（window @191、pane %194）启动既定入口，
输出根为`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261127_cache_ownership_r1/`。
`run/launch.log`记录总日志，`run/current_stage`与`run/stages.tsv`记录模型阶段，`run/unit_checks.log`记录前置检查，
最终状态写入`run/exit_code`。先执行GPU功能与真实模型门槛，通过后按§31.3执行五路同卡测量；任一门槛失败即停止。
本次只启动已准备的验证，没有更改执行代码、算法、输入、基线或实验协议。

**当时状态（启动确认）：** 尚在前置检查，真实模型正确性与性能／显存未复核；随后完成并于2026-11-30取回复核，见§31.6—31.10。

### 31.6 完成状态与正确性验收

更新：2026-11-30。**Verified（运行制品＋本地CPU复核）：** algorithm GPU4流水线于2026-11-27北京时间18:00:12退出0。
完整源码快照、日志、终态Tensor、68份摘要及缓存已取回
[本地received目录](../experiments/co_design_kvzap_cache_ownership_20261127_r1/received/)，约424MB。
其中9份validate、9份无oracle check、5份独立first_jit、30份普通bench、10份profile、5份独立memory；远端21项功能测试通过。
保留先前CPU检查的打包失败记录，不将其混入本轮成功结果。

本地重新执行保存入口中的correctness/accounting gate，结果通过；额外逐值比较9组validate/check的111个终态Tensor，全部一致。
9份validate共有4659次Attention检查、3888次QKV及对应投影输入检查、1956次原score与1956次分数环检查通过。
192-token／4与130步候选对冻结原路径、4K／257步原路径对冻结原路径、同轮retained对backend均满足原门槛，
token、logits、K/V、score ring、选择／成熟记录逐值一致。普通计时、分项及显存进程均没有数值oracle，轨迹与各自proof匹配。

**本轮已验证的具体机制：** 交接后层0／17／35只暴露1行当前KV，36层逻辑长度均正确达到4353；其余33层仍保留4353行原生历史。
Full／Sparse每层每步只有一个后端reader，实际输出进入后续模型；三层Prefill历史引用各16MiB，共48MiB被释放。
原生Full不接入该机制，不运行predictor；同框架Full仍保存全部KV，只取消冗余副本。
本轮没有扩大Sparse覆盖层数，也没有引入未来KEEP表／未来输入登记，post(t)仍在U(t+1)生效。
上述证明只覆盖限定请求及执行合同，不能升级为跨路径质量等价或完整Serving Cache替换。

依据：[正确性gate](../experiments/co_design_kvzap_cache_ownership_20261127_r1/received/run/correctness_gate.txt)、
[计费gate](../experiments/co_design_kvzap_cache_ownership_20261127_r1/received/run/accounting_gate.txt)、
[阶段记录](../experiments/co_design_kvzap_cache_ownership_20261127_r1/received/run/stages.tsv)、
[实际入口](../experiments/co_design_kvzap_cache_ownership_20261127_r1/received/code/tools/run_kvzap_single_path.py)。

### 31.7 普通耗时：小幅改善，但尚未回本

**Verified（六组同轮普通测量，ms）：** 请求包含setup、Prefill／初始Packing及交接、257次Decode、首次Graph和finish。
以下是各列分别求均值；请求还包含阶段间Python开销，因此不强求四阶段之和精确等于请求。

| 路径 | setup | Prefill | Decode257（含首次Graph） | finish | 整请求均值 | 整请求中位数 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 原生Full | 0.031 | 770.321 | 8176.529 | 0.030 | **8947.060** | 8944.910 |
| 保留副本Full | 18.007 | 1271.247 | 8771.350 | 0.290 | **10061.059** | 9542.411 |
| 后端所有权Full | 16.470 | 777.620 | 8750.035 | 0.281 | **9544.570** | 9531.116 |
| 保留副本Sparse | 155.255 | 867.104 | 9031.842 | 17.079 | **10071.454** | 10015.593 |
| 后端所有权Sparse | 161.786 | 835.032 | 8962.810 | 17.293 | **9977.140** | 9914.602 |

**必须保留的长尾：** `bench_g1_full_retained` Prefill为3655.623ms，其他五组为774.019—813.698ms；
该组整请求12719.476ms，不能把它导致的均值差全部归因于去副本。
Full去副本整请求均值少516.489ms（5.13%），但配对仅3/6更快、配对差中位数反而为+21.030ms；
仅作敏感性说明，同步排除两路group1后，新Full均值反而多17.590ms。正式总账保留全部六组，**不据此声称Full稳定提速5.13%**。
长尾原因**Unknown**，当前窗口／采样不能将其确定归为共享Host、GPU执行或某一代码段。

Sparse去副本整请求均值少94.315ms（**0.94%**），配对5/6更快、配对差中位数−72.345ms；
Decode均值少69.032ms，同样5/6更快。支持本轮观察到小幅改善，尚不构成跨运行条件的稳定百分比保证。
新Sparse对新Full仍多**432.570ms／4.53%**，对原生Full多**1030.080ms／11.51%**，两种比较均0/6回本。
新Sparse与新Full之差分布在setup约145.316ms、Prefill57.412ms、Decode212.775ms和finish17.012ms，不能只归为初始化。

配对event/wall均保留：五路Decode event均值依次为8176.421、8771.236、8749.921、9031.729、8962.690ms，
与对应wall接近；这种包围整段工作的event包含提交空隙，**不是纯GPU kernel活动时间**。
模型／tokenizer加载另记，包含加载的过程均值依次14189.781、15435.989、14975.559、15286.938、15250.334ms；
它不包含进程导入、验证门槛、结果序列化等所有进程开销，也不能把加载差归因于Sparse机制。

首次JIT独立进程记录，原生0→0、四条Graph路径0→6缓存条目，所有bench/profile/memory的条目数保持不变。
首次Graph仍在普通请求Decode中付账：四条Graph路径三层合计准备均值为506.066、488.281、531.837、543.721ms；
其中warmup与恢复为483.341、476.346、512.632、512.805ms，实际capture为10.032、5.474、12.924、10.869ms。
不能将总准备时间称为纯capture，也不能把独立first_jit整次请求时间称为纯编译时间。
仅作为阶段诊断，扣已记录Graph准备后，新Sparse Decode仍比新Full多157.335ms；这不是独立测得的稳态TPOT，
但本轮不支持“差距只剩首次Graph，输出延长必然回本”的判断。

依据：[普通保留Full长尾样本](../experiments/co_design_kvzap_cache_ownership_20261127_r1/received/bench_g1_full_retained/summary.json)、
[新Full样本](../experiments/co_design_kvzap_cache_ownership_20261127_r1/received/bench_g0_full_backend/summary.json)、
[新Sparse样本](../experiments/co_design_kvzap_cache_ownership_20261127_r1/received/bench_g0_sparse_backend/summary.json)，
完整六组位于同级`bench_g0`—`bench_g5`五路目录，均值由本地读取全部30份摘要计算。

### 31.8 分项诊断：取消了什么，哪些费用仍在

**Verified（两组profile，共2412条窗口记录）：** 下表仅取U2／128／130／256／257，三层×两组，每项30个样本均值，单位µs，单元格为Host／event。
普通计时与诊断分开，窗口嵌套不能相加，event含Host提交空隙。`cache_update`沿用日志中的`native_shadow`标签，
它表示原模型Cache接口位置；候选在该位置只做逻辑长度更新，不能因旧标签而认为仍在运行影子Attention。

| 窗口 | 保留Full | 新Full | 保留Sparse | 新Sparse |
| --- | ---: | ---: | ---: | ---: |
| QKV生产 | 436.608／321.604 | 453.283／353.826 | 443.913／336.794 | 442.192／328.431 |
| Cache.update | **32.126／42.394** | **3.400／12.015** | **27.836／38.844** | **3.076／11.025** |
| 后端step（含Graph） | 71.453／88.747 | 77.645／90.692 | 73.468／78.780 | 72.750／76.527 |
| 其中Graph replay | 10.548／47.445 | 11.756／43.110 | 10.773／33.417 | 10.678／31.300 |
| predictor调用 | — | — | 100.896／118.818 | 98.726／116.668 |
| W128与成熟判断 | — | — | 56.732／72.363 | 55.408／70.451 |
| 外层post与commit | 16.890／18.671 | 17.311／25.293 | 101.672／111.718 | 101.562／111.684 |

**实现与观察相符：** 原完整历史K/V两次cat已由逻辑计数替代，Cache.update Host下降约25—29µs／被接管层／选点。
新代码没有对应的数据复制kernel，约11—12µs event不可解释为同等大小的必要GPU算术。
原Full与Sparse都受益，这是共同去冗余，不能全记作Sparse独有收益；也不能将这些插桩均值直接乘771次预测普通整请求节省。

新Sparse后端Graph event仍小于新Full：43.110→31.300µs，30/30选点配对更短；层0／17／35分别少13.414／6.861／15.155µs。
这个Graph包含供给、更新和Consumer，不能单独称为Attention读带宽收益。
同时Sparse每层仍有predictor调用约98.726µs Host、成熟判断55.408µs和外层post101.562µs；
后者含检查、回调及嵌套post，不能全部视为最小commit，内部DROP借用约1.038µs、标量commit约1.775µs仍很小。
本轮没有测出纯MLP GPU活动或所有Host空隙，因此只能确定**选择前端／成熟／发布链仍是明显的剩余增量方向**，
不能把其当前实现费用宣布为算法下界，也不能由这些窗口直接计算专用硬件可节省的总时间。

依据：[新Full诊断](../experiments/co_design_kvzap_cache_ownership_20261127_r1/received/profile_g0_full_backend/summary.json)、
[新Sparse诊断](../experiments/co_design_kvzap_cache_ownership_20261127_r1/received/profile_g0_sparse_backend/summary.json)及各自group1，
[Cache归属实现](../experiments/co_design_kvzap_cache_ownership_20261127_r1/received/code/kvpress/research/sparse_kv_producer.py)。

### 31.9 独立显存：Decode驻留收益已兑现，Prefill峰值未改变

**Verified（各路径一次独立进程，PyTorch allocator，MiB）：** 模型加载后基线五路均为15624.606MiB。
峰值在请求前重置，Prefill后再次重置以单列Decode；测量到finish前，模型加载峰值、finish／终态导出及非PyTorch分配不在该峰值范围内。
不是生产Serving全生命周期峰值，也不是nvidia-smi进程总显存。

| 路径 | Prefill交接后allocated | Decode结束allocated | Decode峰值allocated | 请求已测窗口最大allocated | 已测窗口最大reserved |
| --- | ---: | ---: | ---: | ---: | ---: |
| 原生Full | 16209.021 | 16245.288 | 16253.824 | 16626.794 | 16946 |
| 保留副本Full | 16260.108 | 16296.398 | 16304.931 | 16677.880 | 17044 |
| 后端所有权Full | 16212.108 | 16245.387 | 16253.923 | 16677.880 | 17044 |
| 保留副本Sparse | 16238.094 | 16275.001 | 16283.534 | 16655.866 | 16948 |
| 后端所有权Sparse | 16190.094 | 16223.373 | 16232.530 | 16655.866 | 16948 |

两路去副本在Prefill交接后均实减**48.000MiB**；Decode峰值分别降51.008／51.004MiB。
终态Full降51.012MiB、Sparse降51.629MiB；后者额外差异不直接归为原生副本字节，allocator快照还有临时对象／分配对齐等影响。
新Sparse的Decode结束allocated已比原生Full低**21.915MiB**，比新同框架Full低22.014MiB。
这说明在当前三层范围内，实际Decode驻留已获得相对原生Full的节省，不能再沿用“仍一定比原生Full高”的旧结论。

但五路最大allocated均出现在setup＋Prefill，释放动作发生在完整原生Prefill之后，**两种所有权的请求已测峰值完全相同**。
新Sparse该峰值仍比原生Full高29.072MiB，最大reserved也未因去副本而下降。
不能把约51MiB的Decode下降写成请求峰值同等下降或可立即增加同等并发容量。
三层私有KV池仍为Full51.011719／Sparse15.625MiB，容量预算与布局未变；剩余33层、约15.6GiB权重、predictor和临时工作区继续占用。
所以高逻辑裁剪率没有理由直接变成整模型显存的同比下降；本轮也没有测HBM事务、动态能量或Serving并发收益。

依据：[原生Full显存](../experiments/co_design_kvzap_cache_ownership_20261127_r1/received/memory_native/summary.json)、
[新Full显存](../experiments/co_design_kvzap_cache_ownership_20261127_r1/received/memory_full_backend/summary.json)、
[新Sparse显存](../experiments/co_design_kvzap_cache_ownership_20261127_r1/received/memory_sparse_backend/summary.json)，
及同目录`memory_full_retained`／`memory_sparse_retained`。

### 31.10 公平性与本轮研究结论

**Verified（限定比较合同）：** 五路使用同一GPU4、原请求／模型／环境／层范围；保留／取消副本同一路径数值完全一致。
六组配对先后各三次互换，普通／诊断／显存分开，首次JIT隔离，首次Graph、交接及前端全部计费；没有扣除不利样本。
1516个GPU状态样本、644组进程采样均未观察到该卡并发计算进程；Host一分负载范围6.63—54.65，
GPU频率并未锁定，间隔采样不证明全程绝对独占。Full group1长尾的精确来源未定位，不能以均值表宣称稳定提速。

公平性的适用边界保持：原生Full为SDPA、同框架Full／Sparse为FA；仅三层接管，其余33层原生Full。
跨Full／Sparse自由生成轨迹可能不同，本轮验证的是同输入Consumer及同算法所有权变更正确性，不是跨路径质量等价。
单次显存测量、单请求／4K／257步、固定容量、无动态页池／跨stream／请求复用，不能推广到完整服务系统。

| 问题 | 本轮结论 |
| --- | --- |
| 三层完整原生历史是否必须保留？ | **Verified：在本合同内不需要。** 取消后数值／选择／逻辑位置不变，历史由既有后端持有 |
| 是否减少真实工作与存储？ | **Verified：是。** 原历史cat消失，Cache.update窗口下降，Decode实际allocated下降约51MiB |
| 是否已获得完整Sparse加速？ | **Verified：否。** 新Sparse较新Full／原生Full仍慢4.53%／11.51%，各0/6回本 |
| 是否只是初始化阻碍？ | **Verified：不能这样概括。** 新Sparse Decode仍较新Full多212.775ms，已有Graph准备扣除诊断也未消除差额 |
| 必需的工作是否等于当前必需费用？ | **Proposed研究判断：不等于。** 预测／成熟／发布义务保留，但其调用与执行组织仍可改进；本轮没有证明当前时间为下界 |
| 本轮是否支持继续优化搬运kernel或立即设计RTL？ | **Unknown／证据不足。** 共同副本已消除，余下重点是选择前端和执行交接，而不是把全部差距归于KV搬运 |

本轮收束为：**消除一个确实不必要的存储副本，验证了实际驻留收益和局部费用下降；总延迟尚未回本，收益和剩余差距分别记录。**
后续如继续研究，应围绕仍需保留的选择／成熟／发布义务提出单一有界机制，明确其减少哪种实现成本或与模型计算如何重叠；
不能以删除预测器、更改保留集合或扣除费用制造收益，也不能假定延长输出必然转正。
本次仅取回制品、执行CPU数据复核并更新报告；未修改执行代码、重跑GPU实验、继续优化或启动RTL。

## 32. 同stream窗口融合与固定单路Host交接：实现与小规模功能验证

更新：2026-11-30。用户授权实现“窗口融合＋固定单路Host交接”，保留每步必要检查与冻结基线，不做评分并行或性能实验。
承接§31：新Sparse后端Graph有局部节省，但完整Decode仍未净加速；成熟窗口55.408µs、外层post101.562µs是Host诊断窗口，
不是算法下界，也不全部是可删除费用。

### 32.1 本轮范围与保持的语义

**Verified（源码）：** 成熟决定读取旧分数，不依赖本步新MLP分数；当前串行来自调用组织。
本轮只合并操作和发布包装，仍保持原同stream顺序：当前Attention／输出投影提交后，执行当前MLP、窗口更新及post。
没有提前计算／发布决定，没有跨stream事件或未来KEEP表。post(t)只用于U(t+1)，终态post不额外执行KV更新。
首版限定单请求、单Query Decode、Hkv8、W128、BF16、固定threshold=-4、选定层后端拥有Cache。
原MLP及严格`score < threshold`不变；相等KEEP、NaN不DROP，正负无穷遵循原比较。
Prefill、初始选择／Packing、A+C供给及KV更新kernel、Consumer和依赖均保持原实现。

### 32.2 代码与接口

**Verified（实现及本地功能）：**

- 新增[`sparse_kv_producer_triton.py`](../../kvpress/research/sparse_kv_producer_triton.py)：单次8-head kernel读取旧环槽，
  保存旧BF16分数，执行原阈值比较写固定DROP，再将新分数写回原槽。原两次copy＋一次比较合为一次提交，
  不创建每步旧槽切片Tensor；cursor为运行时参数，不按128个值分别编译。
- [`sparse_kv_producer.py`](../../kvpress/research/sparse_kv_producer.py)新增`FixedSingleKVzapFrontend`，复用原predictor和Prefill。
  Prefill后一次绑定唯一consumer／producer／分数环／DROP，核对固定模式、设备、地址不重叠及初始版本。
  Decode绕过通用DMS的KV抽取、事件字典、callback、单路径循环、临时闭包和多层post包装，直接完成评分、融合窗口更新及提交。
- 每步仍在覆盖DROP前检查device／owner stream、producer未关闭、当前hidden形状／dtype、call连续、容量、cursor、
  consumer已到`await_post`及各端前驱编号。`begin_current`与`execute_fixed`原入口检查不删除。
  重复Prefill在原hook前拒绝；重复post／错误stream／关闭后的调用拒绝。
- post一次推进pending DROP引用、成熟原位置、published_call、post_version、phase及producer/frontend编号；
  不重复增加KV长度，不更换固定DROP地址，不引入GPU读回。
- [`run_kvzap_live_comparison.py`](../../tools/run_kvzap_live_comparison.py)仅将原post验证块提取为`observe_post`。
  原路径继续使用同一账本；候选仅在validate时创建观察事件，账本不执行后端发布。
  原分数环验证也提取为观察方法，保留原score／FIFO核对，不参与实际选择。
- [`run_kvzap_single_path.py`](../../tools/run_kvzap_single_path.py)新增显式`--selection-dispatch fixed`；默认`generic`及原合同保持。
  候选需配合`--path sparse --selected-cache backend --threshold -4`，目前只允许`validate`／`check`，不开放性能入口。
  proof增加`selection_dispatch=fixed_single_fused_w128_v1`，验收核对融合及提交次数。Full不执行虚构的评分工作。

**Proposed（性能机制）：** 减少两次窗口算子发射和通用Host包装，尚未测量净延迟改善。
原55.4µs／101.6µs不能整体视为可节省预算；MLP、比较和生命周期义务仍在。

### 32.3 已执行的小规模验证

**Verified（本地RTX3060 Laptop、Torch2.11.0+cu130／Triton3.6.0／Transformers5.2.0）：**

1. 融合kernel独立对照258步、两次环绕，覆盖阈值相等、相邻BF16、NaN／±inf；完整窗口与成熟分数逐字节一致，
   DROP相同，未修改其他槽，固定缓冲地址不变。
2. 旧／新入口各运行192-token初始状态＋258步，使用小型原KVzap MLP和合成hidden／QKV、真实Triton供给／C更新／Graph，
   Consumer为已有数据敏感测试reader。逐步分数环、成熟分数、DROP、reader输出、成熟位置、post版本和最终K/V一致，
   终态post未提前应用。
3. 有／无分数oracle分别验证；有oracle分支实际执行原`observe_post`账本，当前Attention集合和post集合保持正确前驱关系，
   259条Prefill＋Decode post记录两路一致。测试reader不承担真实FlashAttention数值证明。
4. 固定Decode在旧hook／callback／通用post／重复发布检查入口被禁止时仍通过，确认没有退回旧路径；
   无oracle分支禁止逐步GPU `.cpu()`／`.item()`／`.tolist()`／`.nonzero()`，仍完成全部步骤。
5. 四个相关测试文件最终**79 passed**，包含原有76项及新增3项，见
   [local_tests.log](../experiments/co_design_kvzap_fixed_selection_20261130_r1/local_tests.log)。
   独立运行新增集成测试时发现monkeypatch依赖包属性导入顺序，已改为定位已加载模块；独立2项和最终整组均通过。
   该修正仅涉及测试，没有修改算法或放宽容差。

这些输入是小型模型／合成状态，不能冒充Qwen3-8B官方predictor的真实自由生成验证。
新kernel首次JIT在功能验证中自然发生，没有用其时间作性能结论；后续性能对照仍需单独隔离编译。

### 32.4 远端环境与剩余验收

**Verified（资源与环境检查）：** algorithm八张GPU均有计算进程，没有抢占共享卡运行模型。
algorithm_new GPU1／2／7空闲，但现有环境实际为Torch2.7.0+cu128／Triton3.3.0／Transformers4.51.3／FA2.8.3.post2，
不满足当前Qwen3生产者的5.0接口合同；未修改环境或移植接口。

源码及功能入口同步至algorithm独立根
`/home/myserver/workplace1/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261130_fixed_selection_r1/`。
以§31源码快照为基础，仅同步本轮改动；冻结§30／§31输入、源码和结果不覆盖。
入口：[run_remote.sh](../experiments/co_design_kvzap_fixed_selection_20261130_r1/run_remote.sh)。
其GPU分支仅计划192-token／4与130步validate＋无oracle check，与§31冻结proof逐值比较后直接结束，没有性能阶段。
当前没有GPU任务、后台等待队列或自动轮询。

原环境CPU检查在`kvzap:2 fixed-selection-cpu-1130`（@194／%197）完成，显式隐藏CUDA；
退出码0，**14 passed、10 skipped**（GPU检查跳过），耗时11.11s，见
[cpu_preflight.log](../experiments/co_design_kvzap_fixed_selection_20261130_r1/received/cpu_preflight.log)。
这是原环境的CPU入口／回归检查，不是原环境CUDA或真实模型验证。
**Unknown：** 新候选在原Torch2.10／Transformers5.0环境下的实际CUDA／FlashAttention及Qwen3-8B自由生成结果，
以及延迟、首JIT和资源收益。本地检查不能替代这些证据。本轮没有评分并行、性能实验或后端扩展。

### 32.5 algorithm_new独立uv环境与实际CUDA验收

更新：2026-11-30。用户授权在algorithm_new的KVpress目录建立独立环境，匹配algorithm已验证依赖，保留FastKVZip原环境。
本小节解除§32.4当时的运行环境限制；不自动启动模型实验或性能测量。

**Verified（实际安装、导入与依赖检查）：**

- 新解释器：`/home/myserver/san/zsy/zsy_2/kvpress/.venv/bin/python`。
- 独立Python：`kvpress/.local/python/cpython-3.12.12/bin/python3.12`；uv缓存位于`kvpress/.local/uv-cache`，不启用system-site-packages。
- Python **3.12.12**、Torch **2.10.0+cu128**、Triton **3.6.0**、Transformers **5.0.0**、FlashAttention **2.8.3.post1**，CUDA运行库12.8、CXX11 ABI true。
- algorithm的**132个非editable发行包版本全部匹配**。旧环境缺少FlashAttention声明的einops，新环境补齐**einops 0.8.2**；`uv pip check`检查133包通过。
- Transformers实际具有`DynamicLayer`、`DynamicCache.layers`及Qwen3的`past_key_values`参数；四项核心运行库实际从新`.venv`导入。
- FastKVZip原环境的全部发行包版本、Python版本／基础解释器、`pyvenv.cfg`前后相同。未修改系统Python、驱动、CUDA Toolkit、shell／代理配置或其他环境。

安装使用现有uv 0.13.5。初次公网下载遇到失效代理／不可达的外网，SSH也短暂超时；原失败日志保留。
随后只读导出algorithm已验证安装的包内容，重打包为wheel，经两机内网传输并检查完整性，由uv在目标新环境离线安装。
Python复制的是独立的standalone发行包，**没有复制或共用原虚拟环境**；没有重新编译Torch／FlashAttention。
导出过程中修正了setuptools内置子包WHEEL的识别和通用py2／py3 wheel文件名标签，均未改变运行库计算代码。
三个dill命令入口只在新环境重定位解释器首行并更新安装记录，避免残留源机器路径。
旧editable KVpress安装元数据未复制；项目从工作目录／指定源码快照运行，避免旧安装路径混入新环境。
临时包传输服务已关闭，目标离线安装包与私有uv缓存保留用于复用。
源端约4.3GiB临时导出包的清理命令在最后一次SSH连接中断时未获完成确认；其位置为algorithm项目下
`analysis/experiments/phase2/20261130_env_export_r1/packages/`，不属于原虚拟环境。安装与全部验收结果已取回，不依赖这次清理。

**Verified（小规模功能，A100 PCIe GPU1）：**

1. CPU回归 **14 passed、10 skipped**，GPU测试在CPU轮显式跳过，见[cpu_tests.log](../experiments/co_design_kvzap_node01_environment_20261130_r1/received/cpu_tests.log)。
2. 真实FlashAttention的连续kvcache、Paged kvcache、varlen三路，使用BF16／GQA／129与257长度，与FP32参考比较；
   eager、Graph重放及原地址修改Query后重放共**9项通过**，最大绝对误差0.0013747。
   该合成环境检查使用atol=0.005、rtol=0.02，不替代或放宽真实模型的原正确性门槛，见[cuda.json](../experiments/co_design_kvzap_node01_environment_20261130_r1/received/cuda.json)。
3. 窗口融合独立检查及有／无oracle固定单路258步对照共**3 passed**，包含实际Triton与Graph执行；
   此组集成测试的Attention仍为测试reader，与上一项真实FA接口检查分别计证，见[gpu_tests.log](../experiments/co_design_kvzap_node01_environment_20261130_r1/received/gpu_tests.log)。
4. 新环境的仓库根目录`import kvpress`及`uv run --no-sync`入口通过。环境版本、隔离及旧环境不变复核见[environment.json](../experiments/co_design_kvzap_node01_environment_20261130_r1/received/environment.json)。

远端记录：`kvpress/analysis/experiments/phase2/20261130_independent_env_r1/`；本地记录：
[`co_design_kvzap_node01_environment_20261130_r1`](../experiments/co_design_kvzap_node01_environment_20261130_r1/)。
安装和验收分别使用`kvzap:env-install-1130`、`kvzap:env-verify-1130-gpu1`；安装／验收退出码均0。

后续从该机项目目录使用`.venv/bin/python`，或`/home/myserver/.local/bin/uv run --no-sync python ...`。
当前版本按已安装基线固定，未用`uv sync`重新解析项目依赖或改写项目锁文件。
历史node01实验仍按其旧Torch2.7／Transformers4.51环境解释；新实验需同卡、同环境重新完成其规定的正确性与Full／Sparse对照。

**当时边界：** 本环境验收轮仅证明新环境和小规模CUDA接口可用，未接入评分并行，未启动模型、Benchmark、RTL或新的优化。
随后真实Qwen3小规模正确性结果见§32.6；性能及回本仍为Unknown。

### 32.6 node01真实Qwen3小规模正确性：同机原路径与融合路径

更新：2026-11-30。用户授权使用algorithm_new新环境补齐§32的真实Qwen3功能证据，不开展性能实验。

**Verified（启动前核对）：** 新环境仍为Python3.12.12／Torch2.10.0+cu128／Triton3.6.0／Transformers5.0.0／FA2.8.3.post1。
两机请求JSONL、官方predictor配置及权重内容一致；本轮跨机复用时仅核对这三个实际输入文件，没有重新生成实验数据。
node01复用`20261116_gather_long_r2/selected_request.jsonl`与`20261116_native_r1/code/predictor`，
Qwen3-8B仍为`b968826d9c46dd6066d109eabc6255188de91218`快照，已确认模型分片齐全。
启动前GPU1／2／7空闲，选定GPU1（A100 PCIe 40GB，UUID `GPU-1e39b4bf-5d45-c1da-67ac-996f3c63d552`）；
每个子任务前检查该卡无计算进程且空闲显存不少于35000MiB。

**Verified（本轮实际执行范围）：** 每档使用192-token真实输入、容量257、层0／17／35、W128、阈值−4、seed42。
分别执行4与130个真实Decode forward，每档顺序为`generic validate`、`fixed validate`、`fixed check`，共六次。
130步覆盖分数环绕、新生成记录首次成熟并在下一步消费；首个采样token来自Prefill，末次Decode logits不再采样。
选定三层由既有A+C后端接管，其余33层保持原生Full；没有评分并行或执行代码修改。

同机原／新路径的合同仅允许新增`selection_dispatch`字段，其余参数、逐步token、逐步DROP／post版本／成熟位置、
Attention数值检查、初始KV、终态K/V／可见集合／分数环／Attention及最终logits必须一致。
每个validate仍调用原score／窗口oracle及既有数值门槛；fixed check使用其自己的同机proof，确认无oracle执行的轨迹和终态不变。
入口没有保存每一步的完整logits，因此本轮不能声称“全部逐步logits逐位一致”。

algorithm的§31冻结proof只作只读历史辅助比较；其路径与GPU名称保持原样，**不作为node01的`--proof`，也不修改环境字段冒充本机验证**。
同机对照通过与否独立判定；跨机token／DROP／数值检查是否一致另行记录，不能预设不同GPU诊断值必然逐位相同。
脚本内原有计时字段仅随功能入口保存，本轮不据此分析延迟、JIT收益或回本。

入口：[run_remote.sh](../experiments/co_design_kvzap_fixed_selection_node01_20261130_r1/run_remote.sh)与
[check_results.py](../experiments/co_design_kvzap_fixed_selection_node01_20261130_r1/check_results.py)。
远端根：`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261130_fixed_selection_node01_r1/`；
窗口：`kvzap:5 fixed-selection-1130-gpu1`（pane `%142`）。各子任务失败即停止，末尾只做两档正确性比较，没有Benchmark阶段。
启动前源码快照、入口帮助与脚本语法检查通过；旧源码、环境、数据与结果未覆盖。

**Verified（完成与结果复核）：** 2026-11-30北京时间12:26:10开始，六个子任务于12:32:07全部完成，流水线退出码0；
两档`gate_4.json`、`gate_130.json`均PASS。已取回源码快照、六份summary／terminal、日志与gate，保存于
[`received/`](../experiments/co_design_kvzap_fixed_selection_node01_20261130_r1/received/)，并在本地重新比较终态Tensor及逐步token／post总数。

| 验收项 | 4步 | 130步 | 证据范围 |
|---|---|---|---|
| 同机generic与fixed逐步token、DROP／post和Attention数值检查 | 一致 | 一致 | 原选择、窗口oracle及既有Attention门槛保持不变 |
| generic／fixed validate／fixed无oracle check终态 | 逐值一致 | 逐值一致 | K/V、可见集合、分数环、Attention与最终logits |
| 三层post总数 | 15 | 393 | 每层Prefill一次，加每个Decode forward一次 |
| fixed每层融合成熟kernel／Decode post次数 | 4／4 | 130／130 | 130步覆盖128分数环绕及新生成记录成熟后的消费 |
| 与algorithm历史proof的token、post、Attention检查辅助比较 | 一致 | 一致 | 路径和GPU差异如实保留，未改写旧proof |

结论：窗口融合＋固定单路Host交接已补齐真实Qwen3-8B的**限定小规模正确性证据**，当前验收未发现选择或生效边界变化。
没有运行性能实验，不能由子任务墙钟时间推断收益；没有验证全层Sparse、长输出或全部逐步logits逐位一致。
性能、回本及更大范围数值行为仍为Unknown。冻结基线、依赖环境、KVzap选择、生效边界及A+C后端均保留。

任务结束后窗口仍为node01的`kvzap:5 fixed-selection-1130-gpu1`，停在bash；它与algorithm上的同名session独立。

### 32.7 窗口融合与固定Host交接：4K／257步同轮性能合同

更新：2026-11-30。用户授权在algorithm_new独立环境中对照原路径与新候选；不开展评分并行，不继续优化执行策略。

**Proposed（本轮执行合同）：** 三路均使用同一请求的4096-token前缀、257次真实Decode forward、capacity257、
层0／17／35、BF16、W128和阈值−4。三路为同框架Full/backend、原generic Sparse/backend、新fixed Sparse/backend；
其余33层保持原生Full。Full不运行预测器或虚构的窗口处理；两种Sparse仅窗口更新与Host交接实现不同。
同框架Full仍是已验证的连续kvcache对照，不将历史algorithm或旧node01环境的时间混入本轮。

本轮复用§32.6的模型、官方predictor、请求文件及新独立环境；源输入不重采样。
先为三路分别记录独立空缓存的首次JIT，再执行本轮4K／257步validate和无oracle check。
generic／fixed必须通过同机token、逐步DROP／post、Attention检查与终态数据一致性门槛；
Full验证自身同集合数值与无oracle轨迹，不要求Full和Sparse自由生成的隐藏态、token或质量相同。
因此跨Full／Sparse结论仍限于本请求、三层接管与声明的数值门槛，不能宣称完整模型同质量收益。

**Proposed（计费与采样）：**

- 普通计时采用六组三路全排列，共18次独立进程，均在同一GPU串行运行；保存配对phase event／wall和请求wall。
- 分项诊断另做两组正／反序，共六次；选点0、1、2、128、130、256、257。诊断不得替代普通延迟，嵌套窗口不相加。
- 三路各做一次独立显存测量，记录Prefill交接后、Decode及请求峰值；不从复用进程的allocator状态推断差值。
- 请求总账覆盖setup（含predictor及状态准备）、Prefill／初始Packing／Cache交接、全部Decode和终态post／排空。
  首次Graph保留在第一次Decode中，预测器、窗口更新、交接、QKV生产和后端均计入；模型／tokenizer加载另列。
- 首次JIT独立报告；普通计时／诊断／显存轮必须使用各自匹配的本轮proof和已预热缓存，出现新编译即失败。
- Graph执行窗口包括供给、C局部更新及Attention，不命名为纯Attention时间；输出投影等未独立插桩工作仍包含于Decode总账。
  GPU event跨度也可能包含Host提交间隙，不将其直接称为纯kernel执行时间。
- 每个子任务启动前检查GPU无其他计算进程；记录GPU频率、功耗、利用率、显存和进程／Host负载样本。

**Verified（启动前资源）：** algorithm_new GPU1／2／7空闲，沿用§32.6的GPU1，A100 PCIe40GB。
新环境仍为Python3.12.12／Torch2.10.0+cu128／Triton3.6.0／Transformers5.0.0／FA2.8.3.post1。
原入口只允许fixed的validate／check且拒绝诊断recorder；本轮仅补齐测量入口，普通执行类及A+C后端不变。

**Verified（测量接线与本地检查）：** 修改`tools/run_kvzap_single_path.py`与`tests/test_kvzap_single_path.py`，
开放fixed的first_jit／bench／profile／memory，保留匹配proof、独立JIT及禁止测量中新编译的门槛。
仅profile在既有fixed hook外包装计时，分别记录`fixed_frontend_total`、`fixed_state_check`、
`fixed_predictor_mlp`、`fixed_window_update`、`fixed_publish_tail`；generic另有`generic_frontend_total`。
没有复制或改写前端forward执行逻辑，普通bench不安装包装。发布尾部包含cursor推进、Host发布及包装返回，不能称纯commit。
generic predictor包含原score检查及transpose，fixed MLP子窗口只含MLP调用，二者边界差异已写入结果说明。
Prefill总窗口还包含初始选择／Packing，须与Decode分别解释。相关本地测试**14 passed**，包括真实Triton／Graph的258步
有／无oracle和诊断开／关对照，见[local_tests.log](../experiments/co_design_kvzap_fixed_selection_perf_node01_20261130_r1/local_tests.log)。
新增诊断测试最初在故意post-close错误调用后未等待新event就解析，修正测试末尾drain后通过；未增加执行路径逐步同步。

**Verified（已启动）：** 新远端独立目录
`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261130_fixed_selection_perf_node01_r1/`；
窗口为**node01／`kvzap:6 fixed-perf-1130-gpu1`**（pane `%143`），沿用GPU1 UUID `GPU-1e39b4bf-5d45-c1da-67ac-996f3c63d552`。
远端环境及4096-token冻结前缀核对已执行，流水线从远端单元检查开始，随后按上述门槛进入三路实际模型验证和测量。
入口：[run_remote.sh](../experiments/co_design_kvzap_fixed_selection_perf_node01_20261130_r1/run_remote.sh)、
[check_results.py](../experiments/co_design_kvzap_fixed_selection_perf_node01_20261130_r1/check_results.py)。
计划保存36份summary：三路JIT／validate／check各三份、18份普通计时、六份诊断、三份独立显存。
各阶段失败即停止；`run/launch.log`、`run/stages.tsv`记录进度，`run/exit_code`记录终态。
旧源码快照、原始实验结果和环境均保留，不反复轮询任务或自动重启。

**本轮状态：** 2026-11-30远端流水线已结束，完整结果取回并复核，见§32.8。上述合同保留，不以事后观察改变计费或筛除不利分组。

### 32.8 窗口融合与固定Host交接：4K／257步结果复核

更新：2026-11-30。本次只取回已有结果、执行CPU复核和更新记录，没有新GPU实验、评分并行或执行优化。
原始结果：[received/](../experiments/co_design_kvzap_fixed_selection_perf_node01_20261130_r1/received/)；
本地复核：[local_recheck.log](../experiments/co_design_kvzap_fixed_selection_perf_node01_20261130_r1/local_recheck.log)。

**Verified（完成与正确性）：** node01 GPU1的流水线于13:00:14退出0，36份summary和六份terminal均已取回，
包含三路各自first_jit／validate／check、18次普通计时、六次分项诊断和三次独立显存。
远端单元检查27 passed；本地用原检查脚本重验correctness／accounting两个gate，均PASS，未覆盖远端原始gate文件。
三路各有3×257＝771次Attention数值检查，共2313次，均通过既有门槛；每层QKV／输出投影路由检查各257次，
Decode真正使用后端输出，未退回原生Attention。Full和两路Sparse均按原合同释放选定层的原生历史副本。

两种Sparse的逐步token、DROP／post、Attention检查、初始KV及终态K/V／可见集合／分数环／Attention／最终logits一致；
每路无oracle check也与自己的validate生成轨迹和终态逐值一致。每个Sparse请求774次post、每层258次原score及窗口oracle检查，
fixed每层257次融合窗口更新；W128环绕、生效前驱和终态post不提前应用均保持。
两种Sparse与algorithm历史记录的token／post辅助比较一致，但历史文件未改写为node01 proof，时间也没有跨机合并。
本轮不保存全部逐步logits，不将有限数值门槛扩展为全模型质量结论。

**Verified（普通计时主结果）：** 以下只统计六组无分项插桩bench的均值，单位ms。
setup包括predictor加载及状态准备，Prefill包括初始选择／Packing与Cache交接，Decode包括全部前端、生产者、后端及首次Graph。

| 请求阶段 | 同框架Full | 原generic Sparse | 新fixed Sparse |
|---|---:|---:|---:|
| setup／初始化 | 17.271 | 126.961 | 135.096 |
| Prefill及初始整理 | 800.426 | 806.285 | 806.963 |
| 257步Decode，含首次Graph | 8732.918 | 8860.516 | 8866.628 |
| finish／排空与结束处理 | 0.279 | 15.052 | 15.536 |
| **完整请求wall** | **9551.050** | **9808.986** | **9824.390** |
| predictor load，已含于setup | — | 58.030 | 59.384 |
| 三层frontend setup，已含于setup | — | 28.545 | 30.047 |
| 三层首次Graph setup，已含于Decode | 509.928 | 506.618 | 518.066 |

整请求各组保留如下，不剔除长尾，单位ms：

| 组 | Full | 原Sparse | 新Sparse |
|---|---:|---:|---:|
| 0 | 9500.075 | 9727.517 | 9840.819 |
| 1 | 9621.872 | 9803.414 | 9980.867 |
| 2 | 9612.345 | 9644.369 | 9781.964 |
| 3 | 9436.359 | 9957.507 | 9718.884 |
| 4 | 9634.348 | 9878.135 | 9849.085 |
| 5 | 9501.299 | 9842.975 | 9774.722 |

- 新版相对原版：完整请求平均**增加15.404ms（慢0.157%）**，只有**3/6组更快**；Decode平均增加6.113ms，也只有3/6组更快。
  请求中位数原版9823.194ms、新版9811.392ms，与均值方向不同，说明本轮未观察到稳定的净提速。
- 新版相对Full：完整请求平均**增加273.341ms（慢2.862%）**，**0/6组回本**；Decode平均增加133.710ms（慢1.531%），0/6组更快。
  原版相对Full完整请求慢2.701%，同样0/6回本。不能用诊断局部下降覆盖这个普通计时结论。
- 包含首次Graph的平均每个Decode forward约Full33.980ms、原Sparse34.477ms、新Sparse34.500ms；
  这是36层模型的整步费用，不是某一层后端的微秒窗口，也不是排除首步后的稳态token延迟。
- Prefill event均值为800.398／805.418／806.937ms，Decode event为8732.800／8860.398／8866.510ms。
  Decode wall与event仅差约0.118ms，不表示CPU免费：event跨度仍可能包含等待Host提交的GPU空隙。

**Verified（首次Graph与启动费用）：** 普通进程三层Graph warmup窗口均值为495.264／494.652／505.798ms，
实际capture区间合计只有6.308／6.248／6.502ms；其余为快照、恢复、同步及外围Host工作。
约0.5s主要集中于第一个接管层0：Graph total均值506.117／502.037／513.510ms，层17／35各约1.7—2.8ms。
源码`SlotReuseExecution._build_graph`的warmup窗口含三次执行、恢复和stream同步，**不能把0.5s全部命名为实际Graph capture、纯GPU计算或GC**。
本轮`force_cudagraph_gc=false`；具体首次warmup内部的冷启动来源尚未分解，标为Unknown。

只作代数检查，将各自Graph total从Decode中扣除，得到8222.990／8353.898／8348.562ms；
新版仍比Full慢125.572ms、0/6更快。这不是新测得的稳态路径，但说明已记录的差距不只是首次Graph。
因此本轮不支持“只需延长输出摊销首Graph就必然回本”；更长输出下KV读取余量如何变化仍Unknown。

三路独立first_jit缓存条目从0分别增至6／6／8，随后全部27个测量进程条目数保持不变。
first_jit请求wall为2950.351／3109.174／3427.619ms，包含首步Graph等其他工作，只作为冷启动记录，不能命名为纯编译时间。
普通请求没有混入这三次冷编译样本，但每个独立进程自身的首次Graph／warmup费用仍如实计入。
模型／tokenizer加载均值另为6439.463／6255.152／6419.270ms；加请求后为15990.513／16064.138／16243.661ms，新版仍0/6快于Full。
原Sparse有一组模型加载5556.622ms，其他多在6.4s附近，不能把加载波动当成稀疏收益。
`process_model_plus_request`不含全部import／proof准备，不应改称完整进程wall。

**Verified（独立分项诊断）：** 下表取两轮、三层、Decode选点2／128／130／256／257，共30点算术均值，
单位µs，格式为**Host／event**。Prefill和首步不混入这些均值。

| 诊断窗口 | Full | 原generic Sparse | 新fixed Sparse |
|---|---:|---:|---:|
| 完整选择前端 | — | 404.616／410.965 | 259.679／266.718 |
| predictor调用 | — | 102.417／120.422 | 99.792／117.316 |
| 窗口更新 | — | 55.705／70.554 | 31.394／45.090 |
| fixed状态检查 | — | — | 10.889／22.187 |
| 原post_and_commit | 16.866／24.337 | 114.872／125.235 | 不走该入口 |
| fixed发布尾部 | — | — | 4.357／14.848 |
| 后端整个step | 73.596／83.115 | 75.397／78.711 | 74.052／79.087 |
| Graph replay | 10.927／41.916 | 10.863／30.959 | 11.596／32.085 |
| QKV生产 | 436.342／331.844 | 440.108／327.373 | 448.595／345.361 |
| Cache.update | 3.274／10.718 | 3.132／10.957 | 3.313／11.605 |

两轮均观察到前端total和窗口更新Host窗口下降：前端403.798／405.434→260.798／258.560µs，
窗口55.821／55.590→31.492／31.297µs。结合代码可以确认：原窗口两次copy与一次比较已合并为一个kernel，
通用事件／callback／post包装改为固定单路发布；改善方向集中于这两部分，预测器MLP和A+C后端计算没有改变。

必须保留以下解释边界：

- 完整前端诊断Host下降约35.82%、窗口约43.64%，**均含插桩影响**，不是已经测得的无插桩净收益。
  原路径与新路径的子窗口／嵌套次数不同，诊断事件创建与记录也会扰动Host调度。
- generic predictor还包含score extent检查和transpose，fixed子窗口只包MLP调用；本轮没有单独测纯MLP kernel活动。
  两者Host约100µs，不意味着纯MLP计算需要100µs，也不支持预测器已经获得并行收益。
- 原post_and_commit包含通用包装和嵌套诊断；fixed_publish_tail只覆盖cursor推进、inline发布及包装返回，
  不能把114.872−4.357µs作为纯commit节省预算，更不能乘全部步数替代普通计时。
- Graph replay包含供给、C局部更新和Attention，并非纯Attention。新Sparse event32.085µs低于Full41.916µs，
  但没有比原Sparse30.959µs更快，符合本轮后端没有优化的事实。
- 局部简化与整请求不稳定并不矛盾：本轮普通请求覆盖共同模型生产、其余33层和所有固定费用，
  六组波动与插桩影响尚不能分离为精确原因。因此只能确认结构简化和诊断窗口下降，不能确认已经获得普通执行净加速。

Prefill诊断中初始Paged state构建Host约原2.795ms／新2.855ms每层，未见本轮改善。
`initial_selection_readback` Host均值原136.864ms／新134.397ms每层，但event仅0.233／0.246ms；
该源码窗口包含`drop[0].cpu()`等待以及CPU掩码构造，层17／35可能在等待此前Prefill排队工作。
不能把这些同步Host窗口全部归为新增Packing或搬运费用；净成本仍以普通Prefill完整墙钟为准。

**Verified（独立显存，MiB）：**

| 指标 | Full | 原Sparse | 新Sparse |
|---|---:|---:|---:|
| 请求前allocated | 15624.606 | 15624.606 | 15624.606 |
| Prefill交接后allocated | 16212.108 | 16190.094 | 16190.094 |
| Decode结束allocated | 16245.387 | 16223.373 | 16223.373 |
| Decode allocated峰值 | 16253.923 | 16232.530 | 16232.530 |
| 整请求allocated峰值 | 16677.880 | 16655.866 | 16655.866 |
| 整请求reserved峰值 | 17044 | 16948 | 16948 |

两种Sparse全部显存字段一致，本次前端改动没有额外容量收益。Sparse相对Full结束allocated及整请求峰值均少22.014MiB，
Decode峰值少21.393MiB。reserved减少96MiB受allocator保留行为影响，不等同于有效KV载荷减少96MiB。
三层KV池Full51.0117MiB、Sparse15.625MiB，少35.3867MiB；Sparse终态活跃KV载荷11.89795MiB。
整模型allocated只少22.014MiB，是因为还有predictor、元数据等Sparse费用；请求前约15.26GiB的模型等驻留，以及其余33层Full KV仍然存在。
两路均已按合同释放选定层48MiB原生Prefill历史副本，不再把重复保存选定层完整原生Cache作为本轮解释。

**Verified／比较范围与Unknown：**

- 三路同卡、同环境、同4096-token前缀和257步定义，六组顺序全排列；普通、诊断和显存各用独立进程。
  首JIT独立，首次Graph、预测器、窗口、生产者、发布和排空没有移出总账；本轮声明范围内计费自洽。
- 37次启动前检查均无计算进程、可用40310MiB；430个约2秒进程样本最多同时一个GPU PID，共37个PID，对应单元检查及36个子进程。
  采样中未见其他进程争用目标GPU，但不能排除亚秒扰动。927个GPU状态样本中显存时钟恒1215MHz，
  普通计时活动样本SM时钟中位数均1410MHz、温度40—49℃；动态频率未锁定。
  普通阶段Host load1为3.00—32.38，不能排除共享主机扰动，也不能据粗粒度负载直接给单个长尾归因。
- **新旧Sparse是同选择、同生成轨迹的实现对照。Full是同框架Full/backend，未在本轮另测原生Full。**
  Full与Sparse在第3个生成token开始分歧，257个token中246个位置不同；因此跨Full／Sparse是实际自由生成场景的时间参照，
  不是同隐藏态、同质量或全层Sparse的端到端收益证明。
- 当前结论收敛为：限定正确性通过，窗口和Host发布已简化；诊断局部下降，但**本轮普通计时没有证明净改善，Sparse仍未超过Full**。
  无插桩局部收益大小、首次warmup更细归因、更长输出回本与全层质量仍Unknown；本次停止于复核，不自动继续优化。

### 32.9 为什么前端诊断下降，普通计时却未加速

更新：2026-11-30。根据用户要求，只读检查§32.8同轮源码及已有JSON；不修改执行代码、不启动实验。
本节将“结构已简化”“插桩窗口下降”和“普通每步净收益”明确区分，不能将前两者升级为第三者。

**Verified（具体的插桩不对称）：** `AsyncDiagnostics.begin/end`每个选中窗口创建两个CUDA Event并各record一次，
还执行Python字典、列表栈、计时和包装调用。外层Host计时开始后，内部窗口的这些操作都算在外层内。
源码见[`AsyncDiagnostics`](../../tools/run_kvzap_single_path.py#L47)、
[`fixed诊断包装`](../../tools/run_kvzap_single_path.py#L84)与[`LivePair.post`](../../tools/run_kvzap_live_comparison.py#L485)。

每个Decode选点的前端结构为：

```text
generic_frontend_total                 fixed_frontend_total
  setup                                  fixed_state_check
  predictor                              fixed_predictor_mlp
  maturity                               fixed_window_update
  post_and_commit                        fixed_publish_tail
    post
      keep_device_borrow
      cpu_post_commit
```

原路径共8个窗口、16个Event对象及16次record；新路径共5个窗口、10个Event对象及10次record。
原路径多出的三个内部窗口、六个Event标记是**普通bench中没有的工作**。
因此原路径的404.616µs与新路径的259.679µs，并不是把同样的轻量计时器放在两段普通前端两端得到的结果。
这种不对称会把额外诊断工作计入原路径，不能将144.937µs直接当成普通前端实际节省量。

30个稳态诊断点的Host分解如下，单位µs：

| 观察范围 | 原generic | 新fixed | 原−新 |
|---|---:|---:|---:|
| 前端外层总窗口 | 404.616 | 259.679 | 144.937 |
| 不重叠最内层窗口之和 | 172.367 | 146.432 | 25.935 |
| 总窗口减上述最内层窗口 | 232.249 | 113.247 | 119.002 |

约82%的观测差值位于最内层窗口之外，混合了实际检查、通用包装、事件记录和Python诊断工作。
**119.002µs不能命名为纯插桩成本，也不能认为25.935µs是扣除插桩后的真实收益。**
最内层边界仍不完全相同，插桩也可能改变GPU队列供给；这张表只定位观测差值主要出现在哪里。

原`post_and_commit`114.872µs中，内层`post`为67.881µs，再内层`keep_device_borrow`为0.923µs、
`cpu_post_commit`为2.602µs。外层与最内两项之间的111.347µs包含真实边界／设备／别名检查、
单路径组织、producer提交和三层诊断包装，不能全部视作必须的发布成本，也不能全部视作插桩。
新`fixed_publish_tail`4.357µs只覆盖cursor与inline发布尾部，两者不能直接相减得出110.515µs真实收益。
特别是`keep_device_borrow`源码只有Python引用赋值，没有GPU kernel；给它围CUDA Event得到非零event跨度，
本身就不能解释为该动作消耗了同量GPU计算时间。

**Verified（普通数据能说明什么）：** 普通入口只对整个257步Decode调用一次`phase('decode', decode)`，
没有无插桩的逐token延迟数组，见[`decode循环`](../../tools/run_kvzap_single_path.py#L502)。
将普通每组数据中的新−旧差值列出如下，单位ms；负数才表示新版更快。

| 组 | Decode差值 | 首次Graph差值 | 各自Decode扣Graph后的差值 |
|---|---:|---:|---:|
| 0 | +114.909 | −12.414 | +127.323 |
| 1 | +147.122 | +18.296 | +128.825 |
| 2 | +169.391 | +83.066 | +86.324 |
| 3 | −287.290 | −24.795 | −262.495 |
| 4 | −23.473 | +9.458 | −32.931 |
| 5 | −83.983 | −4.922 | −79.060 |
| 均值 | **+6.113** | **+11.448** | **−5.336** |
| 新版更快 | 3/6 | 3/6 | 3/6 |

代数扣Graph后均值少5.336ms，摊到257步约20.76µs／forward，但各组−262.495到+128.825ms的波动远大于这个均值，
仍只有3/6更快。它不是独立测得的稳态路径，不能据此宣布每步已经加速。
相对Full，扣Graph后的新Sparse仍平均慢125.572ms、0/6更快。

**Unknown（不能由现有数据唯一解释的部分）：**

1. 不能先将144.937×3层×257步＝111.746ms认定为真实节省，再寻找“另外约118ms开销抵消”。
   这个乘积把插桩Host选点当成了每步关键路径贡献，前提不成立。
2. CPU提交本来可以与已经排队的GPU工作重叠；同stream保证GPU顺序，并不意味着Host窗口都位于请求关键路径。
   因而即使某段实际Host工作减少，也不必等量缩短Decode。本轮没有CPU／GPU重叠的完整时间线，不能给它分配定量贡献。
3. 普通记录中初始化新−旧为+8.135ms、首次Graph+11.448ms，确有额外的已观测窗口费用；
   但不能把这些六组均值变化直接归因于新实现必须增加的成本，也不足以证明已抵消了111.746ms前端收益。
   共享Host波动、首次调用和较小真实收益各占多少，现有数据未分离。

**本轮可成立的结论：** 代码确实把窗口两copy＋比较合为一个kernel，并取消通用Host发布路径；
窗口子诊断55.705→31.394µs是较强的局部改善线索。
但无插桩局部耗时没有独立测量，普通Decode和整请求也没有稳定改善；**目前尚未证明真实、可重复的每步净加速**。
该结论既不把诊断差值冒充已实现收益，也不将“未证明”升级为“已证明完全无效”。当前停在分析，不继续优化或实验。

### 32.10 对称外层Host计时与连续Decode区间：有界诊断

更新：2026-11-30。用户授权依照§32.9的证据缺口进行诊断实验。本轮只修改测量入口，不改变KVzap选择、
W128窗口融合、固定发布、A+C后端、Cache所有权、GPU环境或现有冻结结果。

**Proposed（要回答的问题）：** 新旧Sparse的完整选择hook，在移除不对称嵌套插桩后，CPU调用时间是否仍然稳定下降；
首次Graph之后的连续Decode是否出现同方向的区间改善；普通完整请求能否确认净收益。
不预设原145µs诊断差值成立，不自动追加轮数直到获得正结果。

**Proposed（测量合同）：**

1. 普通组仍为同框架Full／generic Sparse／fixed Sparse，4K／257步、capacity257、层0／17／35、阈值−4。
   真实当前QKV、同stream生产、生效边界、既有模型／官方predictor／请求输入不变；初始化、首次Graph、评分及排空完整计费。
2. 增加显式`--outer-diagnostics`，仅用于check／bench独立进程，结果通过`outer_diagnostics`字段与普通数据分开。
   两路Sparse对同一个完整选择hook使用相同的两次`perf_counter_ns`，按层预分配Prefill及每步Host数组。
   内部诊断stage callback、recorder和旧profile包装均不启用；generic功能性device callback仍保留，不能借修正计时改变发布流程。
   前端Host计时不创建CUDA Event、不读回GPU数据、不增加同步。Full没有选择前端，不添加虚构评分工作。
3. 三路诊断均使用一对提前准备就绪的CUDA Event，在第2步token选择前和第257步forward后记录，
   末尾沿用原Decode结束同步后解析。没有首步后的额外同步，也没有逐token同步；区间覆盖后续连续256步。
   该指标是**带轻量Host观察的连续stream跨度**，包含可能的Host供给空隙，不是纯kernel时间或无插桩稳态wall。
4. 复用§32.8同卡同环境的各路validate／first_jit证据，不改写proof；将已预热的三路Triton缓存复制到本轮新目录，
   新运行不写旧缓存。先做三路普通check和三路outer check，分别与自己的冻结proof作生成轨迹及终态精确比较；
   两路Sparse之间继续要求一致。测量开关不得改变正确性，Full和Sparse不要求同质量或同自由生成轨迹。
5. 正式采用固定六组三路全排列，每个variant相邻运行普通与outer诊断，组间轮换两种模式的先后顺序，
   共18份普通计时与18份轻量诊断；本轮不重复旧嵌套profile或显存实验。各子任务独立进程，同GPU串行。
   GPU状态／频率／进程与Host负载继续采样；有占用则停止，不抢卡、不自动排队或追加实验。

**Proposed（验收与停止）：** 普通输出必须没有outer记录或旧分项记录；outer的Sparse每层恰有258个Host样本、Full为空，
区间为call2—257；三路都不增加未来KEEP表或来源登记，测量期间禁止新增Triton编译。
结果按六个配对组判断，不能把层×步样本当独立实验重复数。
若仅Host下降而普通Decode不改善，记录局部调用改善尚未转化为净收益；若两者均稳定下降才确认整体改善；
若波动覆盖差值则保留Unknown，不自动开展评分并行、短trace或进一步优化。

**Verified（准备时资源）：** algorithm_new新独立环境版本未变，GPU1空闲，沿用GPU1 A100 PCIe40GB。
本轮独立目录`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261130_outer_diagnostics_node01_r1/`
已从§32.8快照创建并复制三路缓存，原实验目录未改动。

**Verified（实现与本地检查）：** 仅修改`tools/run_kvzap_single_path.py`及`tests/test_kvzap_single_path.py`。
新增`OuterDiagnostics`和显式开关，两Sparse共用相同hook包装，预分配数组；Full数组为空。
两Event在请求前record、复用既有同步准备就绪；只在call2的argmax前与最后一次forward后再次record，
最后复用原phase排空后解析。普通入口不创建outer对象，循环仅保留对称的开关判断，无新增GPU操作。
原producer、选择策略、成熟kernel、发布流程及A+C后端文件未修改。
本地**18 passed**，包括CPU计时器无内部CUDA Event／无额外同步检查、258步实际Triton／Graph有无oracle及outer开关对照，
见[local_tests.log](../experiments/co_design_kvzap_outer_diagnostics_node01_20261130_r1/local_tests.log)。
GPU集成测试的reader仍为数据敏感测试reader；真实Qwen3结果以本轮远端门槛为准。
脚本语法、远端入口帮助及原前端源码未变检查通过；独立只读审查未发现阻塞问题。

**Verified（已启动）：** 在algorithm_new／node01的**`kvzap:7 outer-diag-1130-gpu1`**（pane `%144`）启动，
GPU1 UUID `GPU-1e39b4bf-5d45-c1da-67ac-996f3c63d552`，启动前可用40310MiB、利用率0%。
计划42份summary：六次正确性check、18次普通计时、18次对称轻量诊断。
入口：[run_remote.sh](../experiments/co_design_kvzap_outer_diagnostics_node01_20261130_r1/run_remote.sh)与
[check_results.py](../experiments/co_design_kvzap_outer_diagnostics_node01_20261130_r1/check_results.py)。
`run/launch.log`及`run/stages.tsv`记录阶段，`run/exit_code`记录终态；任一门槛失败即停止。
本轮首次JIT明确复用§32.8记录，未另跑冷编译；新目录使用复制后的独立缓存，不改写冻结缓存或旧proof。
启动回执已确认远端环境与输入预检通过，远端相关单元检查**31 passed**；真实模型门槛及计时仍待完成。

**本轮状态：** 远端已于2026-11-30结束，完整结果已取回复核，见§32.11。上述六组合同及停止条件保留，没有追加实验。

### 32.11 对称外层诊断结果：Host局部改善与普通总账的区别

更新：2026-11-30。本次只取回既有结果、执行CPU复核和更新报告；未继续优化、修改执行代码或启动GPU实验。
原始结果：[received/](../experiments/co_design_kvzap_outer_diagnostics_node01_20261130_r1/received/)；
本地复核：[local_recheck.log](../experiments/co_design_kvzap_outer_diagnostics_node01_20261130_r1/local_recheck.log)。

**Verified（完成与正确性）：** node01 GPU1流水线于13:47:59退出0，42份summary及六份terminal全部取回，
对应六次普通／outer check、18次普通计时、18次轻量诊断。远端单元31 passed。
本地使用原gate脚本重验correctness与accounting，均PASS；只将证据查找位置映射到本地received副本，未改写proof或原始gate。
六次真实Qwen3 check分别与各自§32.8冻结validate的生成token、K/V、可见集合、分数环、Attention及最终logits逐值一致，
两路Sparse之间也一致。本轮复用原数值proof，并未新跑全套带oracle的validate；不能把check计为新的独立数值门槛实验。
全部42份结果都保持自身冻结合同与生成轨迹、当前数据输入及post(t)→U(t+1)边界。

所有普通输出的旧`diagnostics`为空、`outer_diagnostics=null`；outer的Sparse每层258个Host值，Full前端数组为空。
前端没有CUDA Event，三路均只在连续区间的两个边界记录Event，区间统一为call2—257、256个forward。
没有新增逐步同步，没有未来KEEP表或QKV来源登记。Full／generic／fixed编译条目始终为6／6／8，
本轮只复用上轮首次JIT记录和新目录中的缓存副本，未新增编译或写旧缓存。

**Verified（对称外层Host结果）：** 后续call2—257，六组平均，单位µs／层／调用。
两路测量边界均为完整选择hook，不包含旧嵌套诊断；仍是CPU调用窗口，不是纯GPU kernel时间。

| 层 | 原generic Sparse | 新fixed Sparse | 减少 |
|---|---:|---:|---:|
| 0 | 196.011 | 137.537 | 58.474 |
| 17 | 195.800 | 138.867 | 56.933 |
| 35 | 196.152 | 136.810 | 59.342 |
| 三层平均 | **195.988** | **137.738** | **58.250（29.72%）** |

六个独立组的三层平均如下，单位µs；不把4608个层×步样本当成4608个独立实验。

| 组 | 原Sparse | 新Sparse | 新−旧 |
|---|---:|---:|---:|
| 0 | 202.157 | 136.867 | −65.290 |
| 1 | 191.925 | 136.555 | −55.370 |
| 2 | 193.358 | 141.055 | −52.303 |
| 3 | 195.039 | 138.972 | −56.067 |
| 4 | 196.362 | 136.374 | −59.989 |
| 5 | 197.086 | 136.607 | −60.479 |

**6/6组平均下降，六组的每一层也均下降。** 后续步样本中位数191.639→135.235µs。
这比§32.8的嵌套计时更直接地支持：窗口融合＋固定发布确实减少了前端Host调用时间，局部改善并非全部由旧插桩制造。
本轮只测完整前端，不能把58.250µs再精确分成“窗口融合省多少”和“Host发布省多少”。

三层后续256步Host窗口累计150.519→105.783ms，少44.736ms；这是诊断中CPU调用窗口的累计量，
不是请求关键路径必须缩短44.736ms。第一Decode步三层合计11.455→15.959ms，新版多4.504ms，主要出现在层0首次调用；
含首步的总Host窗口161.974→121.742ms，少40.232ms。首次调用的具体冷启动来源尚未分解，不移出账本。
Prefill完整hook三层累计439.704→441.196ms，仅3/6组更快，没有稳定改善；其同步等待和初始Packing仍不能解释为纯CPU工作。
所有长尾保留：原路径最大1.125ms位于g4／layer35／call128，新路径最大3.777ms位于g2／layer17／call210，未作剔除或未经证据的资源归因。

**Verified（对旧插桩收益的校正）：**

| 观察范围 | 原Sparse Host µs | 新Sparse Host µs | 差值µs |
|---|---:|---:|---:|
| §32.8旧嵌套诊断，2轮×3层×5选点 | 404.616 | 259.679 | 144.937 |
| 本轮相同call2／128／130／256／257选点，六轮 | 209.367 | 139.471 | 69.896 |
| 本轮全部call2—257，六轮 | 195.988 | 137.738 | 58.250 |

同选点下本轮仍为6/6组下降，但幅度明显小于旧145µs。结合§32.9已确认的多三个嵌套窗口／六个Event标记，
本轮支持**旧诊断放大了收益幅度，145µs不应再作为普通执行的节省预算**。
不同轮次、样本数、长尾及Host负载仍有差异，不能把跨轮75µs或87µs差额精确定义为“纯插桩成本”。
更正后的结论是：局部Host改善成立，原来的收益量化过大；不能把全部优化价值否定为计时假象。

**Verified（普通计时主结果）：** 下表仅来自18个无outer、无旧profile的普通进程，六组均值，单位ms。

| 请求阶段 | 同框架Full | 原generic Sparse | 新fixed Sparse |
|---|---:|---:|---:|
| setup／初始化 | 16.589 | 129.929 | 137.842 |
| Prefill及初始整理 | 796.674 | 808.761 | 809.056 |
| 257步Decode，含首次Graph | 8766.711 | 8894.772 | 8918.728 |
| finish／排空与结束处理 | 0.317 | 15.398 | 15.166 |
| **完整请求wall** | **9580.456** | **9849.035** | **9880.955** |
| 首次Graph，已包含于Decode | 498.669 | 513.339 | 506.985 |
| predictor load，已包含于setup | — | 60.067 | 60.347 |

| 组 | Full完整请求ms | 原Sparse完整请求ms | 新Sparse完整请求ms |
|---|---:|---:|---:|
| 0 | 9667.647 | 9793.171 | 9841.181 |
| 1 | 9724.115 | 9840.681 | 10094.933 |
| 2 | 9582.169 | 9756.834 | 9812.744 |
| 3 | 9472.702 | 9958.944 | 9621.715 |
| 4 | 9575.585 | 9850.894 | 10027.252 |
| 5 | 9460.517 | 9893.685 | 9887.908 |

- 新版相对原版：完整请求平均**多31.921ms（慢0.324%），仅2/6组更快**；Decode多23.956ms（慢0.269%），同样2/6更快。
- 新版相对Full：完整请求平均**多300.500ms（慢3.137%），0/6回本**；Decode多152.017ms（慢1.734%），0/6更快。
  原Sparse相对Full完整请求慢2.803%，也0/6回本。
- 完整请求中位数依次9578.877／9845.787／9864.544ms，方向与均值一致。本轮普通计时没有确认新版净提速。
- 新版首次Graph反而比原版平均少6.354ms。代数扣除双方Graph后，Decode为8268.042／8381.434／8411.744ms，
  新版仍比原版多30.310ms（3/6更快），比Full多143.702ms（0/6更快）；不能将本轮差距归于新版Graph更贵。
  该扣除仍只是诊断算术，不是直接测得的无首步执行。

三路Graph的warmup均值487.543／501.290／494.538ms，实际capture合计5.511／6.274／6.804ms，
依然不能把约0.5s全部称为真实Graph capture。模型／tokenizer加载另为6454.968／6413.669／6388.557ms，
加请求后为16035.424／16262.704／16269.512ms；未将进程加载波动归为算法收益。
Decode普通wall与event均值差约117／115／116µs，event仍可能含Host供给间隙，不表示CPU开销免费。

**Verified（连续Decode区间的正向信号及边界）：** 下面来自独立outer进程的第2—257步stream event跨度，
覆盖256次forward，不能命名为无插桩逐token wall或纯GPU计算时间。

| 指标 | Full | 原Sparse | 新Sparse |
|---|---:|---:|---:|
| 区间六组均值ms | 8146.445 | 8337.451 | 8222.475 |
| 区间六组中位数ms | 8126.803 | 8323.517 | 8224.720 |
| 区间均摊每forward ms | 31.822 | 32.568 | 32.119 |

新版相对原版区间平均**少114.976ms（1.379%），5/6组更快**；各组新−旧为
−291.229／−16.776／−6.654／+11.716／−119.073／−267.840ms，改善大小并不均匀。
新版相对Full仍平均**多76.030ms（0.933%）**，仅2/6组更快。
因此本轮有后续区间的正向信号，但它与普通Decode方向不一致，不能替代普通总账来宣布真正每步净加速。

为检查模式敏感性，同一路径的outer与相邻普通进程对比如下，单位ms，正值代表outer更慢：

| outer−普通 | Full | 原Sparse | 新Sparse |
|---|---:|---:|---:|
| 完整请求平均差 | −17.467 | +75.032 | −52.755 |
| Decode平均差 | −18.522 | +72.506 | −56.678 |

这些差值既有正也有负，不能当作一个可直接扣除的“计时器成本”。Full没有前端Host计时，
其完整请求配对差仍在−249.001到+254.189ms间；独立进程波动／运行模式扰动未被完全消除。
本轮尚不能唯一确定为何普通与outer连续区间方向不同，也不能把约115ms区间优势全归于约45ms的Host累计缩短。
CPU／GPU重叠和未观察阶段的贡献仍Unknown；本轮没有新增时间线或继续优化来强行闭合解释。

**Verified（资源与比较范围）：** 43次启动前检查均GPU1空闲、40310MiB可用；495个约2秒进程样本最多一个GPU PID，
共43个PID，与42个子任务及单元检查相符，采样中未见争卡。1066个GPU状态样本中，
普通温度41—51℃、outer41—50℃；所有计时进程活动SM时钟中位数均1410MHz，显存时钟恒1215MHz，动态频率未锁。
Host load1普通2.76—3.48、outer2.80—3.57，比上轮平稳；不能据此排除瞬时扰动或将跨轮差异全部归为插桩。
同卡、同输入、模式顺序交替、完整计费及新旧Sparse同选择同轨迹成立；Full沿用自己的冻结自由生成轨迹，
仍不构成跨Full／Sparse同隐藏态或同质量证明。本轮没有重测显存，沿用§32.8冻结记录，不生成新的显存收益结论。

**本轮结论：** 测量修正达到了区分证据的目的：对称Host计时支持新前端有真实局部调用改善，幅度约58µs／层／后续步；
此前约145µs的诊断收益被放大。连续Decode诊断有正向信号，但普通Decode和完整请求尚未确认净改善，Sparse仍未回本。
已完成预定六组，不追加轮数，不继续评分并行、局部优化或新实验。


### 32.12 O/E/H模式拆分与常驻模型配对：有界验证

更新：2026-11-30。用户授权实现测量入口、先验证重置与正确性，再在algorithm_new的tmux kvzap中运行固定六组。
本轮只改测量入口，不修改KVzap选择、生效边界、窗口融合／固定发布、A+C后端、Consumer或依赖环境。
§32.8与§32.11的独立进程基线、proof、终态和缓存保留；新实验以独立目录承载。

**Proposed（问题与模式）：** 将§32.11的“插桩变化”与“独立运行波动”分开，普通执行仍为净收益主判据。
所有模式比较同范围完整257步Decode wall和完整请求wall；第2—257步Event仅为辅助，不能跨范围相减后归因。

| 模式 | 测量内容 | 不承担的功能 |
|---|---|---|
| O | 原请求／阶段计时 | 无前端Host观察、无连续区间Event |
| E | O＋提前创建的一对连续Decode边界Event | 不包装前端hook、不读前端Host钟、无新增逐步同步 |
| H | E＋现有对称完整hook Host计时 | 无旧嵌套profile／内部Event |

E−O估计边界观察的净执行扰动，H−E估计Host观察的净扰动；不是可从账本直接扣除的计时器成本。
另报告`(新H−旧H)−(新O−旧O)`，说明观察模式如何改变新旧收益估计。

**Proposed（固定执行范围）：** 六个独立进程块，每块只加载一次Qwen3模型，但每次重新执行4K／257步完整请求。
仅共享模型权重及CPU输入ID；每次新建press并加载predictor、KV／DynamicCache、producer、分数环、cursor、Graph与hooks。
不复用请求Graph，不提前准备predictor，不传入旧Cache。三层0／17／35、capacity257、阈值−4、W128、seed42不变。

每块先三路各一次O预热，单列模型加载与预热费用；随后12次正式请求：三路O各两次，E／H各一次。
普通新旧Sparse按ABBA／BAAB各三块，Full在普通序列首尾；诊断部分按三路六种排列和E／H先后顺序平衡，
普通部分与诊断部分在块间交换前后。合计**72次正式＋18次预热**，不得看结果追加第七块或删除长尾。
同路径普通重复用于显示正常短期差异，不作为可从时间中扣除的噪声预算。

**Verified（实现与计费设计）：**

- `tools/run_kvzap_single_path.py`保留默认独立进程入口，新增E开关及可选resident模型容器；每步选择／KV执行函数不变。
- `tools/run_kvzap_paired_measurement.py`负责固定调度、请求回收验证与按块分析；不包含稀疏执行实现。
- 请求前后核验模型forward／hook及元数据、native mask、全局Attention注册恢复；请求返回后GC并沿用owner stream排空，
  通过弱引用检查旧Cache、pair、producer、context、Graph、KV backing、predictor、frontend、分数窗口全部释放。
  未释放即停止，不覆盖状态强行继续；allocator保留的空闲池不等同于活请求对象。
- 原请求wall继续含初始化、Prefill、首次Graph、全部Decode和finish；额外绑定恢复与请求间GC／排空费用单列，
  同时给出`request_plus_reset_wall_us`。模型一次加载、预热、序列总wall保留，不将常驻模型结果冒充冷进程收益。
- 普通模式不加新前端观测；E原hook identity不变；H与§32.11一致。没有新增逐步GPU同步或未来KEEP／QKV来源登记。

**Proposed（真实正确性与停止门槛）：** 先在同一模型进程执行12次check：Full／原Sparse／新Sparse的O，各自E／H，
最后反向回到三路O。每次均与自身冻结proof的token、终态K/V、分数环、Attention及logits精确比较，
并核对计时开关、实际Cache所有权、readers、post边界、原生mask禁用及缓存编译条目未改变。
这里复用冻结数值oracle证据，再检查无oracle完整执行一致性；不把check称为重新运行完整数值oracle。
12次check及远端单元全部通过后才进入性能；任一正确性、重置、JIT或资源门槛失败即停止。

六块普通新−旧差值分别报告均值、中位数、改善块数与95%配对t区间（df=5，小样本近似，不能当成95%确定性）。
统计单位是进程块，不能把两次普通重复、层或token当独立块。完整Decode、原请求wall、含回收请求三项
**区间上界均小于零且各至少5/6块更快**，并且资源／正确性／计费门槛通过，才触发原入口复核。
未满足时记录“未检出普通净改善”，正常结束，不解释为证明完全无效。
原入口复核固定六组三路普通、共18请求，直接执行§32.8冻结源码，完整计费并与常驻结果分开。
全轮最多90次正式请求；Full是否回本独立于新旧Sparse改善判断。

**Verified（本地准备）：** 相关CPU测试22 passed、16项GPU测试跳过；覆盖E的零Host包装／无同步、模型绑定残留、
弱引用循环回收、固定72＋18＋12调度计数、拒绝追加块／伪重复及小样本区间。
编排分析以临时合成记录检查正改善触发、无改善及缺资源证明不触发、非有限时间拒绝；未改写历史数据。
脚本语法及入口帮助检查通过。algorithm_new GPU1预检空闲、40310MiB可用；Torch2.10.0+cu128／TF5.0.0／
Triton3.6.0／FA2.8.3.post1与冻结环境一致。实际远端功能／计时结果尚待运行。

本地任务目录：`analysis/experiments/co_design_kvzap_paired_measurement_node01_20261130_r1/`。
远端任务根：`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261130_paired_measurement_node01_r1/`。
运行快照从§32.8的`code/`复制，仅替换上述测量入口与相关测试；三路Triton缓存为独立副本，不写冻结目录。
`run/stages.tsv`、`run/current_stage`、`run/launch.log`与`run/exit_code`记录状态；
`reset_check/`记录12次门槛，`block_0/`—`block_5/`记录六块，`paired_analysis.json`给出复核资格。
**Verified（启动回执）：** 2026-11-30 14:20在algorithm_new／node01的`kvzap:8 paired-1130-gpu1`（pane `%145`）启动，
固定GPU1 UUID `GPU-1e39b4bf-5d45-c1da-67ac-996f3c63d552`。启动时再次通过资源、输入、版本预检；
运行快照的`kvpress/`与冻结§32.8逐文件比较相同，仅测量入口和测试更新。
一次启动日志核对显示`unit_checks_BEGIN`，进程存活、尚无exit_code；后续12次真实check、六块性能依次受门槛控制。
首次JIT使用复制缓存与冻结证明，不将单元测试缓存编译混入正式计时。
完整proof在测量入口和编排序列中均不驻留；编排仅保留五个合同／结果字段及JIT计数，证据准备时间单列。
**Verified（本轮完成）：** 已于2026-11-30 14:38:21退出0，完整结果取回复核，见§32.13。
固定六块完成，普通计时未通过预设改善门槛，未触发原入口18次复核；没有追加轮数或继续优化。


### 32.13 六组O/E/H结果：局部Host改善、普通净收益与运行波动

更新：2026-11-30。本次只取回既有结果、运行CPU证据复核并更新文档；未启动新的模型／GPU实验、修改执行路径或继续优化。
原始结果：[received/](../experiments/co_design_kvzap_paired_measurement_node01_20261130_r1/received/)；
远端分析：[paired_analysis.json](../experiments/co_design_kvzap_paired_measurement_node01_20261130_r1/received/paired_analysis.json)；
本地复核：[local_recheck.log](../experiments/co_design_kvzap_paired_measurement_node01_20261130_r1/local_recheck.log)。

**Verified（完成、正确性与重置）：** algorithm_new／node01 GPU1于14:38:21退出0。共102份请求summary：
12次同进程check、18次预热、72次正式请求；六块各含Full／原generic／新fixed的O两次、E与H各一次。
38项远端单元通过，12份终态已全部取回。本地CPU重新执行冻结分析入口的102项样本门槛，逐字段复算的分析JSON与远端完全一致。
仅映射本地证据路径，原JSON、proof和终态未改写；没有把退出0本身当成正确性证明。

12次check分别与自身冻结数值proof的token、K/V、分数环、Attention与logits逐值一致；新旧Sparse冻结终态也逐值一致。
本轮是复用已存在的数值oracle证明，再验证无oracle完整执行与计时开关；不是新跑一套带oracle的模型实验。
全部102次请求绑定恢复与弱引用释放通过：34次Full每次22个跟踪对象全部释放，68次Sparse每次30个全部释放。
只有7次模型首载，对应reset进程及六个测量进程；后续请求不重载模型，但press／predictor、KV、窗口、producer与Graph仍逐请求新建。
三路JIT条目始终Full6／generic6／fixed8，无新增正式编译；同stream、post(t)→U(t+1)、当前QKV／DROP生产及C布局均保留。
运行快照的执行模块与冻结基线一致，仅测量入口／测试不同；没有为获得结果复用旧请求Graph或未来KEEP表。

**Verified（普通O主结果）：** 六块均值，每块先对该路径的两次普通请求取平均；单位ms。
模型常驻与预热费用单列，以下不是冷进程首请求，也不是整个进程墙钟。

| 费用 | 同框架Full | 原generic Sparse | 新fixed Sparse |
|---|---:|---:|---:|
| setup／请求初始化 | 5.526 | 79.233 | 80.048 |
| Prefill及初始整理 | 411.031 | 428.697 | 422.602 |
| 257步Decode，含首次Graph | **8365.387** | **8549.501** | **8461.171** |
| finish／排空 | 0.194 | 0.691 | 0.668 |
| **完整请求wall** | **8782.233** | **9058.225** | **8964.594** |
| 请求外显式回收与绑定恢复 | 147.964 | 152.993 | 156.419 |
| **请求＋显式回收** | **8930.197** | **9211.218** | **9121.014** |
| predictor load，已含setup | — | 52.941 | 55.056 |
| 首次Graph三层合计，已含Decode | 9.803 | 10.178 | 9.588 |

| 新Sparse−原Sparse | 平均差ms | 相对原版 | 新版更快块数 | 95%配对t区间ms |
|---|---:|---:|---:|---|
| 普通Decode | −88.329 | −1.033% | 4/6 | [−266.494, +89.835] |
| 完整请求 | −93.631 | −1.034% | 3/6 | [−282.762, +95.500] |
| 请求＋显式回收 | −90.204 | −0.979% | 3/6 | [−294.499, +114.091] |

**均值正向，尚未确认可重复的普通净改善。** 三项区间均跨零，更快块数均不足预设5/6。
六块原请求的配对差中位数仅−5.156ms，Decode中位数−16.007ms，含回收中位数−2.947ms；
不能只展示约1%的均值，而省略组间差异。下表保留全部块，不删除g0等大差值样本。

| 块 | 普通Decode新−旧ms | 完整请求新−旧ms | 请求＋显式回收新−旧ms |
|---|---:|---:|---:|
| 0 | −413.945 | −440.233 | −464.980 |
| 1 | −11.830 | −12.844 | +26.129 |
| 2 | +44.008 | +26.803 | +42.962 |
| 3 | +2.675 | +2.532 | +4.450 |
| 4 | −130.701 | −142.427 | −139.443 |
| 5 | −20.184 | +4.382 | −10.344 |

**Verified（与Full及复核门槛）：** 新Sparse普通Decode比Full多95.785ms（慢1.145%，0/6块更快）；
请求多182.361ms（慢2.076%，0/6回本，配对区间[+91.388,+273.334]ms）；
请求＋显式回收多190.817ms（慢2.137%，0/6回本，区间[+82.206,+299.428]ms）。
Decode差值区间[−0.381,+191.950]ms接近跨零边界，不能将0/6观察直接推广为所有未来运行必然更慢。

`eligible_original_confirmation=false`；14:38:20日志明确记录
`ORIGINAL_CONFIRMATION_SKIPPED_NO_CONFIRMED_ORDINARY_GAIN`。
没有`confirm_*`结果或`original_confirmation.json`，因此**原入口复核未触发、未执行**，不是触发后失败或遗漏取回。
六块完成后按既定条件结束，没有追加测到显著，也没有将常驻模型结果替代原冷进程证据。

**Verified（E/H模式效应）：** 三种模式都用同范围完整257步Decode wall比较；单位ms，正值代表前一模式更慢。

| 完整Decode模式差 | Full | 原Sparse | 新Sparse |
|---|---:|---:|---:|
| E−O：边界Event相对普通 | +42.392 | +29.662 | +55.760 |
| H−E：增加Host观察 | −44.689 | −59.771 | −60.060 |
| H−O：完整轻量诊断相对普通 | −2.297 | −30.108 | −4.299 |

以上每个六块配对区间均跨零；完整请求及请求＋显式回收的模式效应也全部跨零。
不能将E的正均值当固定Event费用，再将H的负均值解释为Host插桩带来加速。
Full的E与H在计时执行中都没有选择前端hook，都只记录同一对连续Event；二者仍相差约−44.689ms，
其区间[−106.844,+17.467]ms。这是同样计时工作在不同运行位置仍有波动的直接负对照。

| 新Sparse−原Sparse，ms | O普通 | E边界 | H前端诊断 |
|---|---:|---:|---:|
| 完整Decode | −88.329 | −62.231 | −62.520 |
| 完整请求 | −93.631 | −58.820 | −54.583 |
| 请求＋显式回收 | −90.204 | −68.999 | −60.922 |

这次三种模式均值方向一致，未复现§32.11的“诊断更快、普通更慢”；但各模式的新旧差值区间仍都跨零。
`(新H−旧H)−(新O−旧O)`的Decode交互为+25.809ms，区间[−83.154,+134.772]；
请求交互+39.048ms，区间[−81.352,+159.448]；含回收交互+29.282ms，区间[−84.544,+143.108]。
**未检出H稳定放大新版收益，也没有证明H影响为零。**
连续第2—257步的E／H新−旧分别−63.669／−61.595ms，分别3/6、5/6更快，区间仍跨零；
不能挑H的5/6替代普通O验收，更不能把连续stream跨度命名为纯GPU执行。

**Verified（普通重复与局部Host）：** 同一代码、同一普通O计时方式的第二次−第一次完整请求差异如下。

| 路径 | 六块重复差的最小～最大值ms | 绝对差中位数ms |
|---|---|---:|
| Full | −262.686 ～ +268.488 | 111.533 |
| 原Sparse | −129.168 ～ +500.932 | 62.592 |
| 新Sparse | −136.726 ～ +140.118 | 133.443 |

例如g0原Sparse两次普通请求9098.553／9599.485ms，相差500.932ms；这两个请求没有切换插桩。
因此运行差异确实存在，不能全部归咎于O/E/H开关。两次普通重复的间隔并不完全相同：Full位于首尾，Sparse位于ABBA内部；
这些差异混合了短期波动、时间漂移与执行状态变化，不是统一、可直接扣除的“随机噪声预算”，也不用于删除异常值。

H下后续每层每步Host均值 **201.004→140.586µs**，减少60.418µs（约30.1%），6/6块下降，
配对区间[−71.061,−49.775]µs；三层分别减少58.913／60.491／61.851µs，每层也6/6下降。
后续三层256步的Host调用窗口累计少46.401ms。这个局部效果重复成立，但仍不能等同请求关键路径缩短46.401ms，
也不能用它解释普通请求约93.631ms的全部平均差值。

**Verified（费用口径与资源）：**

1. 普通三路Graph warmup仅3.066／3.272／3.062ms，实际capture合计6.150／6.288／5.934ms，合计Graph约9.6—10.2ms。
   本轮每请求重新创建Graph，首次费用仍完整计入Decode；与此前独立进程约0.5s的差别属于常驻模型／预热等测量条件变化，
   不能把跨轮下降归为Sparse执行优化或省略首次Graph。具体各类进程冷启动贡献未在本轮细分。
2. 显式GC＋stream排空Full／原／新均值147.936／152.961／156.389ms；绑定恢复约27.9／31.3／30.5µs。
   新版比原版回收账多3.427ms，已包含于请求＋显式回收，未因移出原请求计时而隐藏。
   该扩展字段仍不等于整个run/process：proof检查、结果验证／序列化及返回时的部分析构体现在序列总wall，
   不归作算法计算或默认为生产系统必要费用。
3. 六个测量进程各加载一次模型，6.724—7.259s；每块三路预热请求合计27.666—28.120s，证据准备65.487—71.577ms。
   加载、预热、回收与序列总wall均保留，未摊入正式请求均值或跨模式拼接。
4. 9次启动前检查均40310MiB可用；502个约2秒进程样本最多一个GPU PID，8个观测PID与登记任务完全一致，未采样到争卡。
   1089条GPU状态中活动SM时钟中位1410MHz，显存时钟1215MHz恒定，温度38—66℃；没有锁频，不声称完全无扰动。
5. **Host load1范围12.92—37.64，中位23.945**；六块中位28.815／32.8／27.83／24.71／23.13／16.79。
   比§32.11约3的采样值高，且随时间变化。load1本身不能证明CPU饱和或量化其延迟贡献，
   但不能因目标GPU空闲就声称Host也隔离；同进程配对没有消除共享Host环境变化。
6. 新旧Sparse同选择、同生成轨迹成立；Full沿用自己冻结的自由生成轨迹，与Sparse仍246/257个token不同，首次第3token不同。
   因此Full比较是同一输入请求、各自实际生成路径的费用对照，不能扩展为同hidden／同质量证明。
   本轮没有独立显存测量；对象释放验证不等于显存峰值收益。

**本轮验收结论：** 功能、重置、数据完整性和预设测量流程通过；O/E/H与普通重复使“测量模式差”和“运行差异”有了分别观察的依据。
但六块小样本仍未定量识别稳定的插桩净效应，不能倒推§32.11约129ms反转全部来自随机噪声。
局部Host优化再次成立；普通执行均值正向，却尚未达到稳定净改善门槛，且当前请求仍未相对Full回本。
原入口复核按预设条件跳过。本轮到此结束，不继续优化、不追加轮数或实验。

## 33. 当前token评分分支：有界并行实现与功能验收

更新：2026-11-30。本轮在§32.13之后按用户授权实现评分并行验证；保留窗口融合、固定Host发布及旧串行基线。
目的在于检验当前hidden产生后，原MLP评分能否与本层QKV／RoPE／A+C Attention／输出投影重叠，
以及这种重叠能否在支付跨stream交接费用后缩短普通请求关键路径。**本节的代码和功能通过不等于并行加速通过。**

### 33.1 只移动评分，保持选择与生效边界

**Verified（源码实现）：** 在现有`sparse_kv_producer.py`增加`BranchedScoreKVzapFrontend`，继承固定单路前端，
通过Attention pre-hook提前计算当前token的原MLP输出。原`FixedSingleKVzapFrontend`及其post实现保持不变。
现有`run_kvzap_single_path.py`提供三个显式选项：

| `--score-execution` | 评分位置与stream | 对照目的 |
|---|---|---|
| `post`，默认 | Attention输出投影后，在原owner stream评分 | 保留冻结串行路径 |
| `pre_serial` | 同一hidden就绪后，在原owner stream提前评分 | 区分提前调度和真正并行 |
| `pre_aux` | 同一hidden就绪后，在辅助stream评分；原post加入GPU依赖 | 候选评分重叠 |

新模式只允许`Sparse/backend + selection-dispatch=fixed`。Prefill仍走原选择与初始Packing，
Decode只把原MLP调用前移，**没有提前修改分数环、成熟DROP、KV或post版本**。
原post仍等待本步评分，然后执行同一个融合W128 kernel和固定发布：

```text
本层hidden就绪 ─┬─ owner：QKV/RoPE → 消费post(t−1)并更新KV → Attention → o_proj ─┐
               └─ auxiliary：原MLP评分 → score_ready ──────────────────────┤
                                                                           ↓
                     owner：等待score_ready → W128融合更新 → 发布post(t)
                                                                           ↓
                                                   下一步U(t+1)消费post(t)
```

当前评分是新记录的分数；当前post发布的成熟决定仍来自128窗口中移出的旧分数。
两者暂时在原融合更新处汇合，不把本轮扩展为提前成熟判断、跨token流水或多层并发调度。
阈值−4、相等保留、保护窗口、成熟KEEP不撤销、C布局、三个后端kernel和Consumer均未修改。
没有新增未来KEEP表、未来QKV来源登记、原生mask支撑或依赖安装。

### 33.2 输入就绪、输出归属与安全复用

**Verified（源码及本地CUDA检查）：** 每层每步只有一个在途评分。pre-hook检查owner、下一call、上一post、reader状态、
hidden形状／类型／设备；post要求消费同一call、同一个hidden对象的评分，不允许漏pre、重复pre或跨请求消费。

- 主stream记录`input_ready`，辅助stream等待后读取hidden；辅助评分完成记录`score_ready`，原post在GPU上等待。
  普通Decode不为评分插入Host stream同步或GPU标量读回。
- hidden保持强引用并登记`record_stream(aux)`；MLP沿用每次新分配输出，在owner消费前登记`record_stream(owner)`。
  本轮没有固定复用score输出槽，因此无需额外的槽位覆盖协议；原MLP分配费用继续计入。
- 正常finish在关闭前核对`score_launches == score_joins == steps`且无pending；异常finally先排空评分分支，
  再关闭原adapter并恢复绑定。关闭时清空pending本身不作为完整消费证据。
- 初始化创建／准备stream与事件，一次性同步计入setup；finish排空计入收尾。
  report中的functional计数只表示Decode：辅助模式每步两次事件记录和两次stream等待；初始化另有两次事件记录与一次stream等待。

这些机制依据PyTorch的[CUDA stream依赖规则](https://docs.pytorch.org/docs/2.10/notes/cuda.html#cuda-streams)
及[`record_stream`的分配器生命周期规则](https://docs.pytorch.org/docs/2.10/generated/torch.Tensor.record_stream.html)。
事件等待负责数据就绪，`record_stream`负责防止分配器提前复用，二者不能互相代替。

### 33.3 正确性门槛和测量入口

**Verified（入口实现）：** 新模式的`validate`必须指定原fixed串行版本的`--selection-reference`。
仅去除新增`score_execution`字段后合同必须相同；原score、窗口、Attention门槛不放宽，
生成token及最终K/V、可见集合、分数环、Attention输出、logits要求与冻结选择对照逐值一致。
新模式随后使用自己的proof运行无oracle `check`，不以validate里的原MLP二次计算替代普通路径证据。

**Proposed（实现时拟定的性能对照，后续结果见§33.7）：** 同卡同轮比较Full、fixed post、pre_serial、pre_aux。
Full保持不运行预测器；两种提前评分都只与同选择的fixed基线比较，不借由Full／Sparse不同自由生成轨迹证明质量一致。
普通总账保留模型／predictor准备、stream与事件初始化、Prefill／Packing、首次Graph、全部Decode和排空。
原入口的独立首次JIT、匹配proof及禁止正式测量新增编译的门槛保留；不能直接复用旧性能数值作为本轮对照。

独立`--score-diagnostics`只在选定call记录hidden就绪、评分起止、主路径起止、join及post完成事件，
并记录pre／post／join的Host调用窗口；与原嵌套profile及O/E/H观察互斥。普通模式不创建这些诊断事件，
但必须保留功能必需的两个跨stream依赖。
**事件跨度交叠不等于kernel真正同时运行**；join跨度包含提交空隙，也不是纯GPU等待。
首次Graph准备可能排空辅助stream，必须单列，不能用于判断稳态重叠。
只有普通Decode／完整请求改善才支持净收益；诊断仅用于解释。若评分很早完成但普通总账没有改善，
应保留负结果并转向整体提交／交接机制分析，不通过继续增加局部插桩寻找正值。

### 33.4 本地功能结果与真实模型剩余门槛

**Verified（本地功能）：** RTX3060 Laptop、Torch2.11.0+cu130、Triton3.6.0、Transformers5.2.0环境下，
四个相关测试文件**108 passed，3项warning**。命令与结果：

```bash
.venv/bin/python -B -m pytest -q tests/test_kvzap_single_path.py tests/test_kvzap_live_comparison.py tests/test_dms_device_observer.py tests/test_sparse_kv_live.py
```

日志：[local_tests.log](../experiments/co_design_kvzap_score_branch_20261130_r1/local_tests.log)。
覆盖实际小型KVzap MLP、真实Triton更新与Graph，192-token初态＋258步跨越两次环绕；
三种调度均与原选择／窗口／post账本、终态KV及测试reader输出一致。有／无oracle路径分别检查，
无oracle普通步骤禁止CPU读回和Host stream同步；中止后输入与score安全释放、重复close安全。
语法及CLI帮助检查通过。

**Unknown（不能由本地测试替代）：** 上述reader是数据敏感测试实现，输入是合成状态；
不是Qwen3-8B真实模型、FlashAttention或自由生成token证据。本地Transformers5.2不满足既有生产者5.0合同，未修改环境。
实现时尚需补充同机串行proof对照、两个提前评分模式validate、各自无oracle check；现已完成，见§33.5。
实际kernel重叠不能由该本地测试证明；随后4K／257步的正确性、普通计时及独立显存结果见§33.7。

**Verified（资源检查与启动，真实模型验收结果见§33.5）：** 本轮检查algorithm与algorithm_new；
前者GPU6、后者GPU1／2／3／7检查时空闲。选择algorithm_new既有独立5.0环境及GPU1，
复用§32.6的192-token输入、容量257、层0／17／35和4／130步串行fixed proof，启动同机功能验证。
运行根为`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261130_score_branch_node01_r1/`，
启动脚本保存在[run_remote.sh](../experiments/co_design_kvzap_score_branch_20261130_r1/run_remote.sh)。
旧proof只读、新结果另存；不运行性能Benchmark，不用功能任务自带的计时字段声称加速。
窗口：algorithm_new的`kvzap:9 score-branch-1130-gpu1`（window `@146`、pane `%146`）；窗口结束后保留bash。
预设8个功能子任务：pre_serial／pre_aux × 4／130步 × validate／无oracle check；
末尾再执行pre_aux 130步的独立score-diagnostics check，仅验证诊断入口未改变轨迹和终态。
每个子任务开始检查GPU空闲，失败即停；阶段日志在`run/stages.tsv`，最终退出码在`run/exit_code`。
启动时未据此认定通过；现已取回完成结果并独立复核，见下节。

### 33.5 真实Qwen3评分分支功能验证：九项完成并取回复核

**Verified（实际完成）：** algorithm_new GPU1上的任务于2026-11-30北京时间15:38:51开始首个子任务，
15:42:22完成，最终退出码0。预设8个功能子任务和1个独立诊断入口check全部完成，无跳过／重试／性能阶段。
`kvzap:9 score-branch-1130-gpu1`窗口保留，当前为bash，并非失败后窗口消失。
九份summary、九份terminal、运行源码、预检和日志已取回
[`received/`](../experiments/co_design_kvzap_score_branch_20261130_r1/received/)。
源码中的前端、单路入口与测试与本次本地审查版逐字节相同；没有用后续改动解释旧运行结果。

范围仍为Qwen3-8B、官方predictor、192-token真实前缀、容量257、层0／17／35、阈值−4、W128、BF16，
其余33层保持原生Full。环境预检为Torch2.10.0+cu128／Transformers5.0.0／Triton3.6.0／FA2.8.3.post1，未修改依赖。

| 模式 | 4步validate／无oracle check | 130步validate／无oracle check | 与冻结fixed串行版比较 |
|---|---|---|---|
| `pre_serial`，提前同stream评分 | 均通过 | 均通过 | 选择、生成token、终态逐值一致 |
| `pre_aux`，辅助stream评分 | 均通过 | 均通过 | 选择、生成token、终态逐值一致 |
| `pre_aux`独立score诊断入口 | 未安排 | 130步check通过 | 诊断不改变生成轨迹或终态 |

**Verified（本地独立复核）：** 对四份validate重新执行原`check_gate`；全部九份结果的合同仅允许新增
`score_execution`，输入token及环境等其余字段保持一致。逐层Prefill初始KV检查、post版本、成熟位置、
DROP位图与Attention误差记录均与§32.6串行fixed proof一致。

- 四份validate合计804次真实Attention数值检查、804次QKV逐值检查、804次输出投影输入逐值检查通过；
  原MLP分数及128窗口各816次检查通过，816条Prefill＋Decode post记录与冻结版一致。
- 九份终态共144个Tensor与对应串行proof逐值一致，包含K/V、可见集合、分数环、末次Attention输出和最终logits；
  五份无oracle check也与各自validate一致。无oracle执行没有重新调用原score／窗口oracle作为后端输入。
- 无oracle终态的`selected`字段取自proof，但`inspect_reuse_state`另核实际slot身份、位置映射和K/V；
  因此不能只拿该字段的相等作为实现正确性的依据，本次同时复核了上述数据和原运行检查。
- 所有层均满足`launches == joins == steps`、无pending、评分分支已关闭；末态call为4／130，post版本为9／261。
  未来QKV登记、decision tape及未来score表均为0。130步覆盖分数环绕，以及新记录成熟后在下一步被消费；
  最后post未提前改变最后一次Attention的可见集合。
- 诊断入口三层各有call2／128／129／130共四条记录，总计12条，字段完整；输出仍与无诊断版一致。
  本轮只验收事件入口功能，不据此声称kernel并发或净提速。

本地复核日志：[local_recheck.log](../experiments/co_design_kvzap_score_branch_20261130_r1/local_recheck.log)。

**验收结论：限定小规模真实模型功能通过。** 提前提交原MLP并在原post汇合，在本输入和三层接管范围内，
没有改变KVzap选择、生效顺序或生成轨迹。没有保存全部逐步logits，因此不声称全部逐步logits逐位一致；
也不扩展为全层Sparse、长输出或相对Full的质量保证。
在该小规模验收结束时，实际评分重叠、跨stream净开销、4K／257步正确性及普通请求回本仍为**Unknown**；后续测量结果见§33.7。
后续性能测量必须先补目标4K／257步proof，保留Full、原fixed、提前串行、辅助stream四路同轮总账；
本次只取回、CPU复核和更新报告，未修改执行路径、启动新实验或进行性能测量。

### 33.6 评分分支4K／257步四路性能合同与启动准备

更新：2026-11-30。用户授权进入下一步性能实验。复用原4K请求、257次真实Decode forward、容量257、
层0／17／35、W128、阈值−4及同一模型／predictor；不修改KVzap选择、生效边界、A+C后端或环境。
本次只扩展`run_kvzap_paired_measurement.py`的实验编排，原O/E/H默认合同保留；执行前端与单路入口保持冻结。

**Proposed（四路与验收顺序）：**

1. 同框架Full：选定三层用原kvcache Full路径，其他33层原生Full，不执行评分或稀疏选择。
2. fixed post：窗口融合／固定Host交接的原串行Sparse，作为本轮主要Sparse对照。
3. pre_serial：同stream提前评分，用于识别提前调用本身的影响。
4. pre_aux：辅助stream提前评分，并在原post汇合，用于识别加入跨stream调度后的净变化。

每路先在私有空Triton缓存中记录一次first_jit，再进行本轮4K／257步validate及无oracle check。
Full／fixed还需匹配原冻结轨迹与终态；两条提前评分路径必须与本轮fixed的合同、token、DROP／post及终态精确一致。
提前评分的两个诊断入口也先进行257步check。随后用同一常驻模型执行四路正序／逆序共8次check，
确认请求绑定恢复、weakref跟踪对象回收、评分分支排空、无新增JIT，才进入普通测量。

**Proposed（普通计时与完整计费）：** 固定六个独立进程组。每组加载一次模型，先为四路各预热一个完整请求，
然后执行`Full → A → B → C → C → B → A → Full`，A/B/C遍历三条Sparse的六种排列。
共48次正式普通请求、24次完整预热请求；每个路径的两个正式位置均值相同，缓解组内线性时间漂移，
但不能保证消除非线性波动或共享Host干扰。以六个进程组为配对单位，保留每组两次原始结果，不删除异常值、不追加到显著。

每个请求重新创建predictor、Cache、窗口、stream／事件和Graph。保留setup、Prefill／初始Packing／Cache交接、
完整257步Decode、末次post与排空的配对event／wall；首次Graph留在Decode中，不扣除；模型加载、
证据准备、预热、显式GC与进程组总wall单独登记。`request_plus_reset_wall_us`另包含请求绑定恢复与GC／排空，
不能把常驻模型结果与旧独立冷进程结果混为同一种初始化条件。
普通阶段不开启score、嵌套或O/E/H诊断；功能必需的跨stream事件照常执行并计费。

**Proposed（独立观察与限制）：** 普通六组结束后，单独运行两组正反顺序诊断，共8个独立进程；
Full／fixed复用原profile，pre_serial／pre_aux使用相同score-diagnostics选点1／2／128／130／256／257。
两种诊断边界不同，不能比较其顶层Host窗口来代替普通净变化；只有两个提前评分分支的score事件边界一致。
事件跨度交叠不是实际kernel并发证明；主路径与score跨度均可能含提交空隙，首次Graph另行解释。
最后四路各运行一次独立memory入口，分别保留Prefill交接后的驻留、阶段峰值与Decode峰值，避免常驻分配器污染峰值比较。

**Proposed（判断与停止边界）：** 主要比较pre_aux−fixed、pre_aux−pre_serial及各Sparse−Full的普通Decode、
完整请求和请求＋回收；同时展示均值、中位数、逐组差值、更快组数及六组配对区间。
只有普通总账下降才能支持净收益，不能以Host诊断缩短或event跨度交叠替代。
若aux只优于fixed而不优于提前串行，不能将全部收益归因于跨stream并行；相对Full回本也须按完整请求单独判断。
正确性、状态重置、新增正式JIT、计费或采样到的GPU争用检查失败即停止；负性能结果正常保留。
不自动追加组数、独立冷进程复核、优化或后续硬件实验。

**Verified（准备）：** 新增普通四路编排／门槛相关本地CPU检查5项通过，CLI、Python及bash语法检查通过；
原前端和单路执行文件未改。两台机器已检查：algorithm八卡均有任务；algorithm_new GPU1／2／3／7检查时空闲。
选定algorithm_new GPU1，UUID `GPU-1e39b4bf-5d45-c1da-67ac-996f3c63d552`，A100 PCIe 40GB。
实查独立环境为Python3.12.12、Torch2.10.0+cu128、Transformers5.0.0、Triton3.6.0、FA2.8.3.post1。
持续记录GPU进程／显存／利用率／频率／温度／功耗和Host load；没有锁频或宣称Host隔离。

运行根：`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261130_score_perf_node01_r1/`。
本地[启动脚本](../experiments/co_design_kvzap_score_perf_node01_20261130_r1/run_remote.sh)、
[结果门槛](../experiments/co_design_kvzap_score_perf_node01_20261130_r1/check_results.py)及
[编排检查](../experiments/co_design_kvzap_score_perf_node01_20261130_r1/local_measurement_tests.log)保留。
**启动时为Unknown：** 不引用功能测试计时预判目标4K／257步结果；完成后的正确性、普通计时和独立显存结果见§33.7。

**Verified（已启动）；Unknown（结果待完成）：** 启动脚本首次传输遇到SSH中断，远端`bash -n`因脚本尚不存在而拦住启动，
没有开始模型任务；重传成功后才创建窗口。现已在algorithm_new的`kvzap:10 score-perf-1130-gpu1`
（window `@147`、pane `%147`）启动上述完整流水线。任务结束后保留bash；
启动与完成分别看`run/stages.tsv`、`run/exit_code`，不能把窗口创建或进程退出当作性能验收结论。
启动检查确认北京时间16:01:28进入远端单元验证，16:01:56该阶段通过并进入`full_first_jit`；
此时尚未完成目标场景正确性或正式计时，后续不反复轮询。

### 33.7 四路性能结果：辅助stream未带来普通净收益

**Verified（完成、取回与复核）：** algorithm_new GPU1任务于2026-11-30北京时间16:27:26退出0。
预设流程全部完成：4次独立first_jit、4次validate、4次普通check、2次score诊断check、8次常驻请求重置check、
24次预热、48次普通正式请求、8次独立诊断、4次独立显存，共106份summary；18份terminal及源码／日志也已取回。
远端单元54项通过。本地重新执行原正确性与计费门槛、六组统计和资源核对，保留原始结果未改写；
18份终态264个Tensor与各自proof和对应串行路径逐值一致。四份validate有3084次Attention数值、
3084次QKV及3084次投影输入检查，三种Sparse各自原score与窗口核对共2322次，选择／post一致。
请求状态恢复和跟踪对象回收通过，评分launch／join完整，无未来KEEP表或QKV登记。

原始结果：[received/](../experiments/co_design_kvzap_score_perf_node01_20261130_r1/received/)；
本地复核：[local_summary_review.log](../experiments/co_design_kvzap_score_perf_node01_20261130_r1/local_summary_review.log)、
[local_terminal_review.log](../experiments/co_design_kvzap_score_perf_node01_20261130_r1/local_terminal_review.log)。
`kvzap:10 score-perf-1130-gpu1`保留在bash，本轮没有追加实验或改动执行代码。

**Verified（普通总账）：** 六个进程组，每路每组两次；下表为12次普通请求均值，单位ms。
每个请求仍支付初始化、Prefill、全部Decode、首次Graph及收尾；模型加载、预热与显式回收分别列账。

| 费用 | Full | fixed post | pre_serial | pre_aux |
|---|---:|---:|---:|---:|
| setup | 6.477 | 66.857 | 69.128 | 68.786 |
| 其中predictor加载，已含setup | 0 | 45.047 | 47.155 | 46.363 |
| Prefill／初始整理／Cache交接 | 413.569 | 418.236 | 418.884 | 419.717 |
| 完整257步Decode wall | 8063.585 | 8163.893 | 8181.291 | 8228.550 |
| 同区间Decode event | 8063.462 | 8163.771 | 8181.167 | 8228.428 |
| 首次Graph三层合计，已含Decode | 9.215 | 9.415 | 9.588 | 9.979 |
| finish／排空 | 0.170 | 0.579 | 0.570 | 0.588 |
| **完整请求** | **8483.872** | **8649.649** | **8669.962** | **8717.724** |
| 显式GC与stream排空，原请求之外 | 128.328 | 136.801 | 126.973 | 134.667 |
| **请求＋绑定恢复＋显式回收** | **8612.224** | **8786.476** | **8796.955** | **8852.412** |

Decode event包含主stream时间跨度中的提交空隙，不等于纯GPU活动；其接近wall不证明瓶颈全在GPU计算。
每组模型加载5.445—5.975s，四路预热请求合计35.523—35.955s，证据准备88.164—94.038ms，均另存且未混入正式请求均值。
三层Graph实际capture合计5.896／6.185／6.316／6.564ms，warmup约2.7—2.9ms；这是常驻模型／预热条件，
不能把相对旧冷进程约0.5s的下降归为评分并行收益。
独立冷缓存first_jit记录保留，Triton条目由0变为6／8／8／8，正式测量没有新增条目。
其冷首步Decode wall约1.957／2.768／2.728／2.619s，包含首次JIT、首次Graph及执行，不是纯编译时间，也不是整项冷启动总账。

**Verified（配对比较）：** 正值表示前者更慢；更快组数基于六个进程组，不把token当独立样本。

| 比较 | Decode差ms／95%配对区间 | 请求差ms／95%配对区间 | 请求更快组数 |
|---|---|---|---:|
| pre_serial−fixed | +17.397 [−72.803, +107.598] | +20.313 [−65.370, +105.996] | 1/6 |
| pre_aux−fixed | +64.656 [−13.808, +143.121] | +68.075 [−11.491, +147.641] | 1/6 |
| pre_aux−pre_serial | +47.259 [+5.999, +88.519] | +47.762 [+6.685, +88.840] | 1/6 |
| fixed−Full | +100.308 [+20.645, +179.972] | +165.777 [+81.767, +249.787] | 0/6 |
| pre_serial−Full | +117.706 [+59.296, +176.115] | +186.089 [+122.119, +250.060] | 0/6 |
| pre_aux−Full | +164.965 [+107.692, +222.238] | +233.852 [+169.269, +298.434] | 0/6 |

完整请求相对Full分别慢1.954%／2.193%／2.756%，没有一路Sparse回本。
aux相对提前串行在Decode、请求和请求＋回收上均5/6更慢，六组小样本配对区间均为正；
这是本轮跨stream方式增加净费用的证据。aux相对fixed的均值退化，但区间跨零，不应宣称其退化幅度已稳定量化。
加入显式回收后结论不逆转：aux−fixed为+65.936ms [−6.774,+138.647]，
aux−pre_serial为+55.457ms [+9.275,+101.639]，aux−Full为+240.188ms [+179.058,+301.318]。

保留六组完整请求差，不删除唯一改善组：

| 组 | aux−fixed ms | aux−pre_serial ms | aux−Full ms |
|---|---:|---:|---:|
| 0 | +157.472 | +94.046 | +281.496 |
| 1 | +63.835 | +35.019 | +117.094 |
| 2 | +83.784 | +62.780 | +264.374 |
| 3 | +92.365 | −22.230 | +241.411 |
| 4 | +83.159 | +59.443 | +277.325 |
| 5 | −72.167 | +57.516 | +221.410 |

aux相对fixed约68.075ms的请求差主要来自Decode的64.656ms；setup只多1.930ms，Graph只多0.564ms。
因此本轮负结果不能主要归为一次性stream初始化或首次Graph。即使忽略首次Graph，两条路径的Decode差也不会消失。
当前输出段没有显示“只等更长输出摊销初始化就能回本”；更长上下文下Attention节省是否增长，需要另行证据，不能线性保证回本。

**Verified（独立诊断）；Proposed（源码支持的解释，非纯成本归因）：**
两个提前评分模式用相同事件边界；以下排除call1，取两轮、三层、每层五个选点，共30个观察，单位µs。
这些都是插桩窗口，不能累计替代普通请求。

| 观察量 | pre_serial | pre_aux |
|---|---:|---:|
| pre-hook Host窗口 | 141.776 | 177.702 |
| post-hook Host窗口 | 70.880 | 73.739 |
| 其中join提交Host窗口，已含post | 4.993 | 9.266 |
| score设备事件跨度 | 45.227 | 71.100 |
| 主路径设备事件跨度 | 473.293 | 469.948 |
| score与主路径事件跨度交叠 | 0 | 10.820 |
| score完成晚于主路径结束 | 0/30 | 0/30 |
| main-end到join-done跨度 | 6.554 | 11.230 |

aux只有8/30个观察出现事件跨度交叠，均为层0；层17／35的20个观察没有交叠，另外22/30次评分在主路径起点前已完成。
所有观察中评分都在post join之前完成，因此没有看到“post仍在等MLP运算完成”成为这些选点的主要阻塞。
join窗口仍非零，包含提交、事件记录及调度空隙，不能将其当成纯GPU依赖等待。

源码`BranchedScoreKVzapFrontend.forward_pre_hook`仍由一个Host线程依次提交：
先进入辅助stream并调用`self.mlp(hidden)`，返回后才继续本层QKV／Attention；GPU stream不使这两段Python提交同时运行。
短MLP可能在Host提交主路径前已完成，这与大部分诊断选点没有可见交叠一致。
同时aux还承担两次功能事件记录／两次stream等待、stream上下文切换与Tensor生命周期登记；
pre-hook Host窗口比提前串行多35.926µs，join提交多4.272µs，支持“额外调度／交接不能忽略”的解释。
但不能用这些插桩差直接解释普通请求47.762ms差值的全部，也不能把score跨度变长直接称为MLP纯算术变慢。
是否存在真实kernel并发、资源竞争以及普通执行中的精确Host／GPU贡献，本轮仍未用活动trace分离。
Full／fixed采用原嵌套profile，其顶层边界与上述pre/post不同，不拿它们直接相减制造前端收益。

**Verified（独立显存）：** 四路各一个独立进程，单位MiB；请求峰值取Prefill与Decode两段峰值最大值。

| allocated指标 | Full | fixed | pre_serial | pre_aux |
|---|---:|---:|---:|---:|
| Prefill后驻留 | 16212.108 | 16190.094 | 16190.094 | 16190.094 |
| Decode后驻留 | 16245.387 | 16223.373 | 16223.373 | 16247.748 |
| Decode阶段峰值 | 16253.923 | 16232.530 | 16232.530 | 16256.905 |
| 整请求峰值 | 16677.880 | 16655.866 | 16655.866 | 16655.866 |
| 三层KV池 | 51.012 | 15.625 | 15.625 | 15.625 |

三个Sparse的KV布局、容量、live records及写入账本相同。aux在Decode后比其他Sparse多24.375MiB，
使其驻留比Full高2.361MiB、Decode阶段峰值比Full高2.982MiB；不能只展示整请求峰值仍少22.014MiB。
整请求峰值仍由Prefill主导，辅助评分尚未在Prefill运行，故这个最高点未反映新增Decode运行资源。

**Proposed（显存来源推断）：** 24.375MiB恰为3×8.125MiB。
PyTorch2.10的[cuBLAS workspace文档](https://docs.pytorch.org/docs/2.10/notes/cuda.html#cublas-workspaces)
说明workspace按handle与stream组合分配，所列默认大小为8.125MiB；与本轮三个评分stream的额外驻留数值吻合。
这是有源码／官方文档依据的解释，不是本轮allocator快照归因；本轮未逐块标识分配或验证进程继承的workspace配置，不能升级为已直接测得的唯一来源。

**Verified（资源与公平边界）：** 717次约2秒进程采样最多一个目标GPU PID，34个观测PID均为登记子任务；
1553条GPU状态中SM频率中位1410MHz、显存频率1215MHz恒定、温度35—64℃。
全流程Host load1范围5.51—46.13，中位6.88；六个普通组中位约7.50／6.63／6.505／6.61／6.54／6.44。
没有采样到争卡，不代表完全没有Host调度或时钟扰动。普通组内重复请求仍会波动：
Full／fixed／pre_serial／pre_aux的重复绝对差中位约44.520／52.604／5.009／15.689ms，未据此删组或补测。
三种Sparse同选择同轨迹成立；Full与Sparse仍246/257个采样token不同，首次第3个不同。
所以比较是同请求、三层接管、各自真实自由生成的费用对照，不能当作全层同质量或同hidden计算比较。
常驻进程仍可能保留CUDA库和分配器缓存；weakref／绑定门槛证明被跟踪请求对象释放，
不证明进程所有运行库状态都恢复成“只剩模型权重”。这是该常驻、已预热比较的边界，不能外推为独立冷进程结果。

**本轮结论：** 正确性、重置、完整计费、JIT隔离及资源采样门槛通过；当前辅助stream方案没有带来普通净收益，
并且相对提前串行对照增加了可见费用。保留原fixed作为本轮较好的Sparse对照，不以本候选替换它。
这不否定评分的数据依赖允许提前计算，也不证明算法必要成本下界或专用硬件必需；
它限制了“仅把短MLP移到另一stream就能隐藏成本”的当前实现假设。
后续若继续研究执行机制，应把Host提交、支路交接与运行资源放入共同预算，而不只估算MLP或KV搬运的设备耗时。
本次只取回、CPU复核、源码解释和更新本地记录，未启动新实验或继续优化。

### 33.8 评分并行解释澄清与当前暂停边界

更新:2026-11-30.承接§33.7复核后的讨论;本节仅澄清解释和当前状态,没有新增测量.

**Verified(源码与官方接口):** 已实现两个CUDA stream及正确的事件／生命周期交接,
不是尚未写出"并行版MLP".MLP仍调用原PyTorch GPU算子;辅助stream只是给评分和主计算提供交叠机会,
不保证两者实际同时执行.一个Host线程也可以向不同stream异步提交并形成GPU并发,
不能把"Python依次提交"直接等同于"GPU必然串行".
依据:[BranchedScoreKVzapFrontend](../../kvpress/research/sparse_kv_producer.py)的`forward_pre_hook`／`_consume_scores`,
以及[PyTorch 2.10 CUDA streams说明](https://docs.pytorch.org/docs/2.10/notes/cuda.html#cuda-streams).

**Verified(源码);Proposed(与诊断一致的解释):** 当前pre-hook先调用`self.mlp(hidden)`提交评分,
返回后才开始QKV主路径的Host调用;这里没有显式等待MLP的GPU计算结束.
主stream等待`score_ready`发生在Attention后的post消费处,并非QKV之前.
若短评分在后续主路径真正提交／启动前已完成,两路就没有足够重叠时间.
这与§33.7中22/30个诊断选点的score跨度早于main起点结束一致;剩余8/30个跨度交叠均在层0.
这些选点不能给出普通执行的kernel并发比例,也不能把全部请求差归因于Host;额外事件/上下文切换/
生命周期登记及运行资源同样进入账本,纯活动与提交空隙尚未分开.

**Verified(容量观测);Unknown(带宽／算力竞争):** 同轮1553条GPU状态中最小空闲显存22606MiB,
没有容量不足或OOM证据.因此不能把此次无净收益归为"显存装不下/所以不能并行".
aux多出的24.375MiB驻留是实际资源成本;cuBLAS每stream workspace仅为有依据的来源推断(§33.7).
显存容量与HBM带宽是不同问题:是否存在SM/寄存器/cache或带宽竞争,以及真实kernel重叠,
本轮没有活动trace／硬件计数证明,继续标为Unknown.
容量依据为本轮[资源复核记录](../experiments/co_design_kvzap_score_perf_node01_20261130_r1/local_summary_review.log)的`GPU_FIELD memory.free`.

**当前证据收束:**

| 问题 | 状态与结论 |
| --- | --- |
| 是否已经是实时真实模型接管 | **Verified(限定三层)**:当前GPU QKV／评分,无未来表;层0／17／35的后端Attention输出进入后续网络,三层历史由后端持有.其余33层保持原生Full |
| 已消除哪些实现负担 | **Verified(分别见§8/§21/§31/§32)**:128行KV后缀搬移/被接管层原生历史副本/分数窗口的多个小操作及通用单路发布流程已作有界调整;不宣称全部冗余消失 |
| 窗口融合与固定Host交接是否有效 | **Verified(局部Host)**:§32.13的201.004→140.586µs,6/6组方向一致;普通请求只3/6改善/区间跨零,稳定完整收益仍**Unknown** |
| 提前评分／跨stream是否加速 | **Verified(本轮负结果)**:功能通过,但没有普通净收益;aux相对提前串行请求增加47.762ms,5/6更慢,配对区间为正;保留fixed post,不采用aux替换 |
| 还缺什么归因与收益证据 | **Unknown**:普通执行的纯GPU活动／Host空隙精确分解/有效重叠和竞争/当前真实生产者长输出回本/全层质量／接管/多请求动态页管理/实际DRAM流量／能量和专用硬件增量 |

**研究判断(Proposed):** 目标仍是让预测驱动稀疏KV的必要管理与实际减少的工作形成净收益,
而不是必须证明某个GPU优化或专用加速器有效.已有结果支持区分"必要义务"与"当前实现成本",
但不足以给出算法的成本下界.当前负结果限制的是本次短MLP辅助stream方案,
不证明所有评分并行无效,也不证明提高KV搬运速度或直接做硬件就能解决整体差距.
若未来继续,应先选定一个可证伪的问题并重新约定比较和停止条件;本节没有批准任何具体后续实验.

**Verified(用户当前要求):** 暂停后续优化和实验,保留fixed/pre_serial/pre_aux/原始结果及依赖.
新对话先只读AGENTS/README/总览/Phase 1接口范围/本报告§31_33和相应制品／源码,
说明已验证/设计假设和关键Unknown后等待用户决策.旧章节中的"下一步"不自动成为任务.
本次只更新现有本地记录与既有Drive讨论文档;不修改执行代码,不运行测试/模型/性能实验或RTL,
不建立新环境,不新增一套交接报告,不提交或恢复工作树中的用户改动.

**Drive同步（2026-11-30）：** 已在既有[KVZap Phase 2讨论文档](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)
更新首页当前状态并新增第二十四节，涵盖本地§31—33的Cache归属、窗口融合／固定Host交接、评分分支结果、
显存／计费与解释边界及当前暂停要求。回读确认四路结果表和标题正确，原§1—23正文与表格文本保留；
本地记录和原始制品仍是事实主档，Drive讨论不构成自动启动后续工作的授权。
