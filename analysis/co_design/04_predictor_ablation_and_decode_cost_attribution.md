# Predictor消融与持续Decode成本归因

更新：2026-12-18。承接[系统报告§23—26](03_system_research_convergence_and_timeline_review.md#23-36层full与fixed-sparse的源码级工作账本2026-12-10)，旧报告保留历史证据，本报告承接下一阶段。

## 1. 目的、已有证据与本次授权

Verified：r36的216份真实快照覆盖36层、4K/16K、U1/U130/U257。16K Paged消费确认O相对Full约节省44%—45%，含读取KV、Attention主Kernel和Combine；不是HBM流量比例，也不包含Predictor、Mature、动态更新及模型后继推进。主O、确认O、诊断覆盖缺口与绝对漂移均保留在旧报告§26。此前36层16K普通自由生成Decode仍慢1192.348 ms，来源为r32前五组与r33第六组；它不是本轮固定轨迹对照的分母。

本轮问题：在相同固定token轨迹、相同Sparse选择结果、真实成熟和KV消费合同下，去掉Decode Predictor计算及相关提交，实际能使请求提前完成多少？同时检查预录score供给的扰动。该差值包含资源交互，不是Predictor独立Kernel耗时，也不是可部署优化收益。

依据为Drive[系统研究文档§22](https://docs.google.com/document/d/1V86YGGNZumNaSdBhCiIKNBIppaz1w62b4JV39kpyxWk)和[Phase 2第三十七节](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)及本轮修订讨论。最初授权仅限本地实现与检查；随后用户明确授权远程启动本方案，执行记录见§9。不进入P3/P4，不改变环境。

## 2. 四路与冻结合同

固定Qwen3-8B、36层接管、16K输入、257次Decode forward、capacity=257、BF16、原predictor权重、阈值−4、W128、fixed post、backend-owned Cache、original输出视图、默认FlashAttention及原数值门槛。Full使用既有matched backend，并非原生未接管模型。

| 路径 | Decode Predictor | 进入真实Mature的score | 固定token | 用途 |
| --- | --- | --- | --- | --- |
| P0 | 实时执行 | 实时score | 同一冻结序列 | 固定轨迹实时评分基线 |
| P1 | 实时执行，保留临时输出至原hook返回 | 预录score | 同一冻结序列 | 供给扰动对照 |
| P2 | 跳过，仅Decode分支 | 与P1同一供给 | 同一冻结序列 | 移除Predictor分支的条件净影响 |
| Full | 无Sparse评分前端 | 不适用 | 同一冻结序列 | 同工作负载合同的完整KV参照 |

P1−P0：供给/生命周期/执行组织相对实时score路径的净变化，不称独立供给耗时。

P1−P2：相同供给机制下Predictor在线计算、Host提交和资源交互的净影响。正值表示移除该分支能提前完成。

P2−Full：同固定token合同下剩余系统净差。Full/Sparse的hidden和QKV不要求相同，因为Attention历史不同；不能把Full当作Sparse逐层Tensor参考。

P0−P2同时改变评分执行和供给方式，必须结合P1解释。首轮不报告“Predictor成本占比”；旧自由生成的约1.19秒仅作历史旁证，不与本轮相减或拼接。P0仍是固定轨迹诊断，不能称原自由生成路径完全未变。

四路统一token供给，三条Sparse路径另有实验控制器的共同Host分派和覆盖计数；这些费用留在请求中。P1/P2不增加差异化的逐步Tensor形状检查，形状/数值观测仅在非计时验证进行。P2−Full仍包含真实Sparse管理、预录供给和诊断包装的净影响，不能称为生产路径剩余成本的纯值。

## 3. 公平性与生效边界

所有四路保留原argmax和完整model forward，包括LM Head；argmax结果仍被计算，再由同一个入口选择预载的固定token。token值来自同一经过验证的自然Sparse参考，CPU/GPU准备与供给分别计费。固定token不自动证明hidden、score或KV等价，必须实测验收。

P0/P1/P2保留原Prefill评分、初始裁剪、W128初始化、Predictor对象与权重驻留、原Mature、KV原位更新、长度/位置元数据、post发布、owner和Reader/Writer检查。P2不卸载权重、不跳过Prefill、不减少后端容量。P1的实时score引用保留到原hook结束，不用额外同步延长寿命。

预录score仅在原评分调用位置按layer/call取出；当前score进入真实分数环，仍经过W128生命周期。post(t)由U(t+1)消费，Decode的s1在post129成熟、U130首次消费。全表预载不等于提前使用未来结果；不能用终态KEEP集合替代逐步状态，也不注册未来QKV。

当前真实后端继续没有decision tape；实验前端明确持有future-score表，报告不得冒充无oracle生产路径。check/普通O关闭逐步校验oracle，但P1/P2的预录score oracle仍存在，两者分别命名。

## 4. 预录制品与最小供给

先以原Sparse自然生成运行非计时采集，保存实际输入token和每层每步实际score。随后四路使用冻结token；P0/P1非计时验证还要证明在线score与采集值一致。

更正前次讨论的算术：36×257×8×2＝148032 B＝144.5625 KiB，不是148608 B。每层score表4112 B；另有257个int64 token共2056 B。Prefill初始分数环共73728 B，单独作为验收数据，不混入Decode score表。

P1/P2共用相同供给代码：一次预载GPU score表，准备逐层逐call的[1,8,1]只读别名视图，每步仅索引视图交给原Mature。四路token均为一次预载和预绑定[1,1]视图。计划不新增供给复制Kernel或Graph，不把这称为零成本：文件读、CPU/GPU上传、视图准备、Python索引和Mature读取仍记账。真实CUDA别名和数值正确性尚待远程验证。

score_tape.pt含token、BF16 score、模型/输入/版本/数学设置/设备来源。仅对这份小型oracle制品建立内容身份，防止同路径替换后误用旧proof；不新增全仓哈希清单。加载必须同时要求capture原summary通过，而非仅有tape文件。

audit.pt保存初始分数环/位置映射，以及逐步成熟值、DROP/KEEP、recent槽、长度、写槽、当前QKV和Attention输出。Prefill还实际读取全部有效K/V，核对dtype、shape、字节数与原始字节内容指纹，覆盖后来可能被DROP而不在终态的初始记录；这是跨运行初始KV指纹一致性，不冒称保存了全部源Tensor逐值比较。非计时验证临时读取完整位置侧表，验证只有规定位置被更新；不为每步复制保存完整16K KV池。原独立raw/selected oracle仍验证实际有效KV，完整终态继续逐字段exact比对。

## 5. 验收与异常合同

先验收功能，再接受普通O：

1. capture：257个token、36×257份score和36个Prefill状态完整；原独立QKV、KV和Attention门槛通过后才成为可用源。
2. P0/P1/P2：同token；P0/P1实时score与预录逐值一致；P2供给值与预录一致；初始ring、成熟值、DROP/KEEP、cursor、post版本、长度、位置与物理槽映射一致；当前QKV及Attention输出与参考逐步核对。
3. Full：执行原Full数值/KV验证，建立独立终态参考；不要求Full与Sparse数值一致。
4. 原e_FA≤2e_PT和有限值门槛保留。P0/P1/P2的数值/等价性失败仍立即停止；Full按2026-12-16明确授权记录有限数值差异后继续（§15），不改原阈值、不伪称数值通过。所有路径的身份、结构、固定token、生命周期、资源及执行异常仍保留现场并停止。r39使用统一strict的历史事实保留在§14。
5. P2只有Prefill的原在线score exact检查；不得伪造257次未执行的MLP检查。其Decode供给与状态由独立tape验收覆盖。Mature/window原检查仍完整。
6. check/reset：关闭逐步观测，四路各对自己的验证终态进行完整exact核对；P1/P2验证终态还须与P0相同。四路重复运行，检查Hook/注册表恢复、请求对象GC后释放和stream drain。
7. 每个普通计时请求结束后检查真实终态所有字段与本路径验证参考一致；计时请求只持久化小型logits和核验凭据，不逐请求落盘多GB终态。校验本身计入请求外账本。

来源缺失、重复call、提前读取、错误GPU/版本/数学设置、修改tape、缺失阶段或资源异常都拒绝。失败目录不覆盖，不自动重跑、替换样本或降低阈值。采集与逐步观测属于扰动诊断，其时间不能替代普通O。

## 6. 完整计费和普通O

分别保留source生成/保存、tape读取、模型加载、Setup内GPU上传/视图准备、Prefill、首次JIT、U1 Graph、全部Decode、Finish、终态核验、oracle制品保存、reset/GC/drain及进程总时间。原request wall继续包含Setup、Prefill、全部Decode和Finish；独立准备不能从诊断总账隐藏，也不重复加到嵌套区间。

四路采用相同原阶段计时。为区分U1与U2—257，只在U1后额外记录一个CUDA Event，复用原Decode末尾的同步，不增加逐步同步/Trace/Host采样。得到的是Event跨度而非首步wall；完整Decode wall仍为主指标，额外事件及读出费用披露。原每层graph_setup_host_us仅表示Host构图。既有首Graph/JIT验证和计费不绕过。

P1/P2持续Decode内包含真实供给调用。各自预热、模型常驻方式和请求状态重建一致；每请求保留原Predictor/Graph初始化，不把一次性Setup搬到请求外后声称同合同收益。

## 7. 待运行pilot与解释标准

代码提供capture、逐路validate、逐路first_jit、reset、单block、analyze等显式入口，不自动连续启动实验。首轮仅36层16K257步，不实现4K、P3/P4或新优化候选。

待运行pilot为4个独立进程block；四路采用Williams平衡顺序并在block内反向重复，每路每block两次正式请求。共32次正式O与16次独立预热；每block内模型常驻、请求状态独立。以block内每路均值形成配对差值，257步或同block重复不视为独立样本。

预登记性能实用等效范围为P0完整Decode均值的±1%，用于判定供给扰动和Predictor净影响是否足够小；这是性能解释界，不是数值误差放宽。置信区间完整落在范围内才支持实用等效，跨零但较宽仍为Unknown。4block仅是pilot方差与量级证据，不能因不显著直接断言无影响，不按显著性自动继续或停止采样。

保存逐请求原始阶段数据、运行顺序、所有慢样本、block差值、均值/中位数/离散度和小样本区间。正式样本量需依据pilot方差及预定最小有意义变化另行决定，不自动扩展。P1与P0偏离明显时，先审查供给扰动；不能直接推广P1−P2为生产路径的可消除费用。

若P2明显更快，支持研究降低/隐藏Predictor的条件净费用；若区间足够窄且效果很小，才转向其他工作。P2仍慢于同轨迹Full只说明剩余系统净差存在，不能自动归给Mature或管理。所有残差、资源竞争和消融交互保持Unknown。

## 8. 实现与本地检查状态

实现基于dfb6983。复用FixedSingleKVzapFrontend、run_kvzap_single_path、既有独立KV/Attention验证、完整终态检查、常驻模型重置和资源监视。新增实验控制器与小型阶段驱动，不改Mature、KV更新Kernel、Paged Attention或Graph边界。

状态：IMPLEMENTED_LOCAL_CHECKS_PASSED_CUDA_PENDING。新增控制器[sparse_kv_predictor_ablation.py](../../kvpress/research/sparse_kv_predictor_ablation.py)与显式阶段驱动[run_kvzap_predictor_ablation.py](../../tools/run_kvzap_predictor_ablation.py)。生产接入仅涉及fixed前端的可选诊断score入口和既有single-path驱动的固定token/验收/计费扩展；其他调用默认保持自由生成合同。新增两份CPU合同测试，并在原single-path测试中验证实际Hook的调用顺序、P1输出寿命、P2不调用MLP、旧DROP消费及动态检查先于写入。

再次代码审查修复：二维token摘要与一维tape不匹配；来源仅有PASS但未重验原门槛；首JIT误进入需要完整proof的终态分支；构图计时字典被当作标量；GPU绑定检查过晚；跨路径后验失败缺少明确记录；Decode＋Finish简单求和漏阶段间Host间隙。补充初始有效KV内容指纹，避免仅靠最终保留KV漏掉中途DROP的源记录；计时中P1专有的额外shape检查移至非计时验证。

本地联合检查（CUDA_VISIBLE_DEVICES为空）157 passed、24 skipped：覆盖新控制器、四路驱动、已有single-path及Attention快照采集。24项均为真实CUDA环境相关检查，未执行。新控制器28项、驱动37项，含完整四block/48请求合成制品分析及缺失请求、乱序、监视陈旧、复用同进程等故障拒绝；合成结果不作为性能证据。另7个Python文件AST、CLI帮助与git diff --check通过。独立复审在已审范围未发现剩余实现阻断。

运行入口仅供后续审阅：`tools/run_kvzap_predictor_ablation.py {capture,validate,first_jit,reset,block,analyze} --root ...`；validate/first_jit另需指定variant，block另需指定0—3。执行阶段要求模型/输入路径、实际GPU UUID和原资源监视脚本；不会自行检查远端、启动监视器或串联下一阶段。后续获授权部署仍须使用新的独立结果根与冻结code快照，先验证后测量。

上述本地实现完成时尚未运行真实CUDA、模型或性能测量，也未部署远端。真实源采集、四路等价性、首次JIT、关闭逐步观测后的重置及性能仍须远程验收；CPU检查通过不能替代这些证据。未提交或push、未更新Drive。

## 9. r37启动前置失败（2026-12-11）

用户随后授权启动。15:36:00在algorithm_new/node01的GPU1启动，型号NVIDIA A100-PCIE-40GB，UUID `GPU-1e39b4bf-5d45-c1da-67ac-996f3c63d552`，与r36同卡。启动前无计算进程、利用率0%、可用40310 MiB；磁盘可用约5.01 TB、主机可用内存约699 GiB。另查algorithm仅有SXM，不纳入本次PCIe对照。

远端独立目录：`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261211_predictor_ablation_node01_r37`。本地部署凭据：`analysis/experiments/co_design_kvzap_predictor_ablation_node01_20261211_r37/`。tmux为`kvzap`会话的`predictor-ablation-1211-r37-gpu1`窗口（@195，%195）。冻结当前dfb6983工作树中的254个源文件，包含本轮未提交实现；不替换远端共享代码或独立uv环境。

启动顺序：既有监视器测试→环境/设备/输入预检→181项单元检查（含本地跳过的24项真实CUDA检查，禁止skip）→自然Sparse源采集→P0/P1/P2/Full逐路验证→各路独立空缓存首次JIT→8请求重置检查→4个独立block普通O→原始制品分析。全部前置门槛通过后才进入32次正式请求和16次预热。保留原数值门槛、完整计费及资源监视；首次异常停止并保存现场，不自动重试、替换样本或扩展配置。

启动脚本复用r36的监视、进程所有权与失败收尾。其Bash语法、9段内嵌Python AST、监视器24项故障测试及独立只读复审通过。首次JIT后257步reset若触发新编译同样停止，不视为可直接进入O。

结果：15:36:24以exit_code=1停止于preflight，模型、181项CUDA/CPU检查及计时均未开始。实际Torch返回裸UUID `1e39b4bf-5d45-c1da-67ac-996f3c63d552`，nvidia-smi和监视器返回`GPU-`前缀；新增驱动的字面比较错误拒绝同一设备。原r36预检已允许此前缀差异，新驱动未复用该规则，这是启动验收接口的实现错误，不是模型数值或资源失败。

已保留r37代码快照、preflight traceback、child退出记录、启动凭据及全部监视记录，并取回本地。监视器正常STOPPED，12样本/24查询，0gap、0查询失败、0外来进程，无GPU计算PID。修正仅统一设备身份比较时的可选`GPU-`前缀，原始摘要和监视字段保留，真实不同UUID仍拒绝；后续使用新r38目录，不覆盖r37。

## 10. r38修复启动验收接口后部署（2026-12-11）

`run_kvzap_predictor_ablation.py`的启动设备检查、请求结束核对及资源凭据复核三处使用同一UUID规范化比较；仅忽略可选`GPU-`前缀，不改模型、算法或数值门槛。新增15项回归覆盖前缀组合、真实异卡拒绝和原始字段保留，驱动测试52 passed；再次复审、AST及diff检查通过。远端联合检查相应为196项（172 CPU＋24 CUDA），禁止skip。r38预检直接调用真实驱动的设备检查，避免另一份比较逻辑。

15:39:19在重新确认空闲的同一GPU1启动。新独立远端目录：`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261211_predictor_ablation_node01_r38`；本地部署凭据：`analysis/experiments/co_design_kvzap_predictor_ablation_node01_20261211_r38/`。tmux为`kvzap:predictor-ablation-1211-r38-gpu1`（@196，%196）。当前工作树254个源文件重新冻结，r37原件保持不变。

计划仍为§9的原阶段顺序和4block pilot；这是启动接口修复后的执行，不接受或拼接r37作为实验样本。当前LAUNCHED_VALIDATION_PENDING，尚不能宣称真实模型功能或性能通过。全部前置验收通过才进入O；任何新的数值、执行或资源异常停止并保留。未修改环境，未提交或push，未同步Drive。

一次启动核对（15:40:04）：monitor_unit及preflight已通过，环境实测Torch2.10.0+cu128、Triton3.6.0、Transformers5.0.0、FlashAttention2.8.3.post1；当前进入unit_checks。tmux进程存活，监视器RUNNING，22样本/44查询，0gap、0查询失败、无资源冲突；仅观测到本任务GPU进程。此核对不是单元或模型全阶段通过，不继续轮询。

## 11. r38结束复核：P2验证被外来进程触发资源保护中断（2026-12-11）

**结论：实验未完整完成，尚无普通O或Predictor性能消融结果。** 15:57:35流水线以exit_code=1停止，当前阶段为validate_P2。已完成的源采集、P0和P1保留功能证据；P2没有完整摘要或终态，不能判为通过，也不能将本次中断称为数值失败。

| 阶段 | 实际结果与证据 |
| --- | --- |
| 监视器单元与环境预检 | 完成；原版本、GPU和输入合同通过 |
| CPU/CUDA联合检查 | XML实查196 passed，0 failure/error/skip，含此前24项CUDA检查 |
| capture | 36层、257步完成，score/token/audit/terminal齐全；原数值与资源门槛通过 |
| P0验证 | 原数值、逐步状态及资源门槛通过；终态与capture exact |
| P1验证 | 原数值、逐步状态及资源门槛通过；9252次真实Predictor与预录供给核对，终态与P0/capture exact |
| P2验证 | 运行约135秒后被资源保护SIGTERM，子进程exit143；目录没有完整验收制品 |
| Full、四路first-JIT、8请求reset | 未开始 |
| 4block普通O与配对分析 | 未开始，正式/预热计时样本均为0 |

Verified——独立重新读取三份原始summary，`single.check_gate`、`diagnostic_gate`、`driver_receipts`均通过。每份覆盖9252个Attention数值检查、9252次QKV exact和9252次Projection exact、258个生成有限值检查；36层合计9288次score exact和9288次window exact。初始36层及9252个Decode状态诊断完整，未使用record政策或历史数值例外。P0/P1 token序列与capture一致，绑定同一来源；P1的预录读取次数9252，P0及capture为0，三者在线Decode Predictor均执行9252次。前置UUID规范化在真实环境验收成功。

Verified——另在远端仅用CPU读取保存的原始Tensor，没有运行模型、GPU验证或性能实验。score表形状[36,257,8]、BF16、有效payload148032 B，token表257项；audit包含36个Prefill和9252个Decode状态，逐行score、边界和有限值复核通过。P0和P1各181个终态Tensor分别与capture逐值`torch.equal`一致，补强原驱动保存的cross-path PASS凭据。此处证明的是这两条已完成路径，不外推到P2或关闭逐步观测后的reset/O。

Verified——监视原始JSONL共547个完整样本、1096次成功查询，0gap、0查询失败，采样最大跨度约0.809秒。第546个样本（15:57:31）只有本任务P2进程528566；第547个样本（15:57:33）出现额外PID531977，使用788 MiB显存，未登记于本任务root或已知子进程集合。资源监视写入conflict，launcher的active-child watch随即终止自己的P2进程；监视器正常按冲突状态收尾为STOPPED_WITH_CONFLICT。最后另有两条查询已成功、但收尾信号到达前未提交第548个完整样本，不能把1096次查询误算成548个完整样本。

该触发项是资源独占合同，不是日志中的OOM、数值断言或监视器缺样。capture/P0/P1的历史阶段区间及请求前后凭据均无冲突、无gap，后来的P2冲突不追溯作废这些已完成证据。Unknown：额外PID的具体任务身份，以及P2剩余验证是否能通过；复核时这两个PID都已退出，没有据此猜测其归属或干预其他任务。

当前不能计算P1−P0供给扰动、P1−P2 Predictor条件净影响或P2−Full剩余差额。已有validate墙钟含完整逐步观测和oracle，不能替代普通O，更不能据其耗时判断消融收益。

本地原始摘要、score tape、完整监视/阶段日志/XML已取回`analysis/experiments/co_design_kvzap_predictor_ablation_node01_20261211_r38/received/`；原始audit约331 MB、三份terminal各约868 MB仍保留远端原目录并完成上述CPU离线复核。复核凭据为同一本地根的`local_review.json`、`monitor_review.json`及`offline_tensor_review.json`。本轮只读核对实验和源码、更新本地记录，未修改实验代码、重启任务或启动其他实验。

## 12. r39续跑准备：启动前资源复查拦截，尚未运行（2026-12-11）

用户授权在空闲同型号A100、新目录和tmux kvzap中继续，先完成全部验证、首次JIT和重置，再进行普通O。已原样复用r38冻结254文件代码、launcher及监视器，未修改实验代码或门槛；独立复审确认没有旧GPU或结果路径硬编码。Bash与9段内嵌Python AST检查通过。计划从新capture开始在同卡完成全部阶段，不复用旧proof/tape/cache或拼接跨卡样本。

新独立目录已部署：远端`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261211_predictor_ablation_node01_r39`；本地`analysis/experiments/co_design_kvzap_predictor_ablation_node01_20261211_r39/`。r38原件不变。

初次资源查询仅node01 GPU3空闲（40310 MiB、0%利用率、无计算PID），但启动前再次检查发现PID626920占用16700 MiB，因此在创建tmux窗口前拒绝启动。17:32:33复查node01全部8张A100-PCIE-40GB均有计算进程；GPU3利用率99%，GPU5/6虽瞬时0%仍有各约21 GB驻留进程，GPU7也有进程，均不符合空闲合同。algorithm只有SXM型号，不替代本次PCIe对照。

状态：DEPLOYED_NOT_STARTED_NO_IDLE_MATCHING_GPU。r39无run目录、无实验进程、无任何模型或计时样本；这不是新的数值失败。启动前资源记录见同一本地根`launch_blocked.json`。未停止或移动其他任务，也未设置自动等待/重试；实验尚待匹配资源可用。

## 13. r39资源释放后正式启动（2026-12-11）

用户提示GPU已空闲后，18:11:57重新检查node01，GPU3已无计算进程、利用率0%、可用显存40310 MiB；17:32曾占用的PID626920已不在当前GPU进程列表。启动前再次确认空闲，18:12:36在既有授权下启动r39。§12及`launch_blocked.json`保留为此前检查的历史记录，不代表此次启动状态。

当前为LAUNCHED_VALIDATION_PENDING。使用GPU3，UUID `GPU-6f7880e3-9b75-81cb-3abb-98e950db4989`；tmux会话`kvzap`、窗口`predictor-ablation-1211-r39-gpu3`（@197，%197）。远端结果根仍为`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261211_predictor_ablation_node01_r39`，此前仅部署代码，未曾运行模型或产生实验制品。

冻结代码、启动脚本、监视器与r38逐字节一致；没有修改算法或阈值。r38证据保留。因从GPU1换至GPU3，本轮重新采集来源，并在同卡完成196项检查、P0/P1/P2/Full全部验证、四路独立首次JIT及8请求重置，再进入4block、32正式请求＋16预热的普通O。保留全部计费与资源门槛，异常立即停止；不混用旧proof、score表、编译缓存或计时样本。

18:13:40一次启动核对：监视器测试和环境预检通过，正在unit_checks；tmux进程存活、monitor RUNNING，32样本/64查询、0gap、0查询失败、无资源冲突，仅观测到本任务GPU进程。真实模型验证及完整实验仍待结束后验收，不继续轮询。

## 14. r39结束复核：三条Sparse验证通过，Full数值门槛失败，尚无普通O（2026-12-11）

**结论：r39于18:36:28以exit_code=1停止于validate_full，没有执行独立first-JIT、reset或普通O。** 本轮新增有效证据是P2完整验证通过：在相同固定token和预录score下跳过Decode Predictor，仍保持真实Mature/KV管理及P0等价状态。不能把该功能结果解释为性能收益。

| 阶段 | 实际验收 |
| --- | --- |
| 监视器测试、环境预检、联合检查 | 完成；196项CPU/CUDA检查无failure/error/skip |
| capture、P0、P1、P2 | 全部36层/16K/257步原数值、诊断及资源门槛通过 |
| Full | 实际Attention输出超出原误差包络，阶段exit1；没有完整summary或terminal |
| 四路独立first-JIT计费/检查 | 未开始；不能把验证时产生的编译缓存代替该凭据 |
| 8请求重置检查 | 未开始，关闭逐步观测后的四路等价性尚未验收 |
| 4block普通O及配对分析 | 未开始，正式请求和预热计时请求均为0 |

### 14.1 已完成的功能与资源证据

Verified：独立顺序读取四份原始summary，重新执行原`single.check_gate`、`diagnostic_gate`和历史`driver_receipts`均通过；未使用record政策或历史数值例外。每份覆盖36×257＝9252个Attention、QKV exact及Projection exact检查，258个生成有限值检查，36个初始层状态＋9252个Decode状态；真实Mature/post各9252次。四份token完全相同，P0/P1/P2绑定本轮GPU3源采集，未混用r38的GPU1来源。

P2的Decode Predictor调用为0，预录score读取9252次、payload148032 B；原score exact检查只保留36次Prefill，不伪造未执行的Decode MLP检查；真实window exact仍为9288次，预录score及状态由诊断入口另行完整核对。P0/P1仍各执行9252次Decode Predictor，P1使用同一预录供给，P0使用实时score。

Verified：另在远端仅用CPU读取保存的原始audit/tape/terminal。score表[36,257,8] BF16和257项token完整；audit的36个初始及9252个Decode条目通过逐行score、边界和有限值复核。P0/P1/P2各181个终态Tensor分别与capture逐值`torch.equal`一致，共543项跨运行终态比较。该离线读取不运行模型或GPU实验；它补强逐步验证，不替代尚未执行的reset/O。

Verified：监视器正常STOPPED，716个完整样本、1432次成功查询，0gap、0查询失败、0外来进程，最大样本跨度约1.313秒。8个阶段（包括失败的Full）都有覆盖整个child且结束后取新样本的资源凭据；因此本次停止与r38资源冲突不同。观察仍限于采样，不能扩写为无Host抖动或无任何未采样干扰。

### 14.2 Full失败的准确含义与证据缺口

Verified：`full_validate/driver_failure.json`记录`AttentionValidationError`。输出和参考均有限，物化有效KV与独立raw KV逐值及顺序相同；失败指标是实际Attention输出相对“FP32参考再舍入BF16”的最大误差0.25，超过2×PyTorch基线误差0.09375＝0.1875。平均绝对误差约0.000297847，最大误差位于KV head 5。相对未舍入FP32参考的另一项最大误差0.128181不能替换既定门槛，ULP统计也不是放宽条件。

Full沿用真实GPU生产者、Dense KV、CUDA Graph和默认`flash_attn_with_kvcache`，没有Predictor/Mature/DROP，不是将Full输出与Sparse输出强行比较。源码接口未显式传入`num_splits`；本轮没有捕获内部Kernel活动，不能声称已确认实际split数或Kernel分派。

Inference：报错长度16477结合Full源码的`initial_tokens + self.call`，推得发生在U93（16477−16384），而非落盘的call字段。具体模型层号Unknown。现象与历史BF16/FlashAttention数值敏感性有相似之处，可保留为假说；r27的4K/U251已审样本不能自动覆盖本轮16K/U93。

必须保留的证据缺口：实际Full失败目录只有driver_failure.json和对应阶段日志，未保存失败Q/K/V、Graph输出或参考Tensor，也没有层号。本轮driver没有启用Attention失败捕获，诊断控制器还将该选项列入不支持组合，因此进程退出后不能从已有原件重放这个失败点。已保留所有实际产物，但不能宣称“失败样本已完整捕获”。

此外，Full当前query/key/value槽与本步QKV的exact比较位于`validate_output`之后，本次先触发数值断言，失败步的后续槽检查没有执行。有效KV exact不能全局排除Query供给或Graph输出生命周期等实现问题。Unknown仍包括库数值特性与实现错误的区分；本轮不直接定性为库问题，不套用旧例外或放宽门槛。

### 14.3 性能问题的当前回答

| 请求的归因 | 需要的差值 | r39结论 |
| --- | --- | --- |
| 供给扰动 | P1−P0的Decode及完整请求普通O | Unknown，没有普通O样本 |
| 移除Predictor的条件净影响 | P1−P2的Decode及完整请求普通O | Unknown，P2功能通过不等于收益通过 |
| 剩余系统差额 | P2−Full的Decode及完整请求普通O | Unknown，Full验证失败且计时未开始 |

验证阶段的墙钟包含逐步数值/状态oracle与诊断，不能用其约5分钟的阶段时长替代普通O、比较性能或与旧自由生成结果拼接。

原始四份summary、score tape、Full错误日志、完整阶段/资源记录和XML已取回`analysis/experiments/co_design_kvzap_predictor_ablation_node01_20261211_r39/received/`。原始audit约331 MB、四份terminal各约868 MB仍在远端原目录，已做上述纯CPU逐值复核；本地复核凭据为同根`local_review.json`、`monitor_review.json`、`offline_tensor_review.json`。本轮未修改实验代码、门槛或环境，未启动新模型、GPU或性能实验。


## 15. r40：修正Full数值记录政策，保留Sparse因果与生命周期硬门槛（2026-12-16）

用户明确授权恢复Full“有限数值差异记录后继续”。r39把四路统一设为strict，是未沿用此前Full记录政策的实现问题；r39失败事实与全部原件不改写。该授权不表示已证明r39来自库误差，也不扩大P0/P1/P2的容差。

| 检查对象 | 当前合同 |
| --- | --- |
| Full逐步Attention输出与数值参考 | 原`e_FA <= 2 * e_PT`阈值不变；有限值、有效KV exact成立时，保留失败指标后继续 |
| Full失败现场 | 每层第一个失败保存实际Q/K/V、packed KV、输出、FP32/BF16/PyTorch参考、当前QKV槽、设备长度/位置、层号、call、状态与输入合同；全部失败逐条记录指标，不覆盖首次现场 |
| Full当前QKV槽、有效KV、形状/dtype、输入和固定token | 仍严格；记录Attention差异后继续执行本步槽exact检查，不绕过后续检查 |
| Full无逐步oracle/reset/O的终态浮点差异 | 请求结束后逐字段比较、记录；非有限值、字段/形状/dtype或整数状态变化不豁免；数值有差异时不能标记等价PASS |
| P0/P1/P2与自然Sparse源 | 原逐步score/window/physical-map/生命周期检查及跨路径终态exact全部保留，禁止使用record政策 |
| 首次JIT、资源、执行及重置 | 四路继续严格；Full浮点终态差异不等于对象、hook、buffer或生命周期重置失败可被接受 |

执行完成与原数值通过分开记录：Full发生上述差异时summary为`COMPLETED_WITH_NUMERICAL_DIFFERENCES`、`original_gate_pass=false`；控制器的阶段验收PASS只表示按授权合同完成。配对分析保留Full验证、重置、预热和普通O的数值结果，不筛除带记录差异的请求。P1−P0/P1−P2仍依靠严格Sparse等价；涉及Full的差值须附带该数值边界，不扩写为质量等价或库根因已知。

修改只涉及既有单路径数值记录入口、Predictor诊断参数合同、消融驱动验收及相应测试；没有修改Attention、Predictor、Mature或KV管理Kernel。普通O没有新增逐步验证、失败Tensor复制或Trace；终态检查在请求计时之后，验证/收尾费用另有完整账本。

本地复审对照r39冻结源码，确认Full首次JIT保持strict，数值合同身份在验证/首次JIT/O之间稳定；新实验计划显式登记Full记录政策，不能把旧strict根直接当作新结果续写。本地六组相关测试274 passed、25 CUDA skipped（16.83秒）；AST、diff空白检查及新launcher的bash语法检查通过。覆盖实际Full记录回调后仍检查QKV槽、失败现场首次保存、写入失败/非有限值仍终止、Full浮点差异与固定token/生命周期错误分离、Sparse严格拒绝记录政策。25项实际CUDA检查仍待远端，不把本地通过当作模型验证通过。

新独立根：本地`analysis/experiments/co_design_kvzap_predictor_ablation_record_node01_20261216_r40/`；远端`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261216_predictor_ablation_record_node01_r40/`。复用原监视器及其限值、既有独立环境，重新执行capture、四路完整验证、四路独立首次JIT、8请求reset，然后四个独立进程block（32普通O＋16预热）。r38/r39结果、缓存与失败记录原位保留，不作为本轮验证替代品。

2026-12-16 10:55:55（北京时间）在node01物理GPU3启动：UUID `GPU-6f7880e3-9b75-81cb-3abb-98e950db4989`，与r39同卡；即时检查无compute进程、利用率0%、可用40310MiB。tmux窗口`kvzap:predictor-record-1216-r40-gpu3`（@198/%198）。此前同时检查algorithm与algorithm_new，另台SXM不纳入本次同型号合同。254个源码文件同步与远端AST通过；启动凭据保存于r40根`launch_receipt.json`。此为启动记录，真实CUDA、模型与性能结果仍待阶段验收。

10:56:27一次启动核对：tmux进程存活，monitor_unit阶段完成，当前preflight执行中；监视器RUNNING，16样本/32查询、0gap、0查询失败，尚无资源异常标志。该时点实际CUDA单测及模型验证尚未开始，不能提前判通过。启动与核对凭据已归入r40本地根；不反复轮询或追加实验。


## 16. r40完整复核：Predictor移除有净影响，P2仍未超过Full（2026-12-16）

**Verified：r40在GPU3于11:42:38正常结束，18阶段全部完成；Full按授权记录一次原数值失败后继续，P0/P1/P2保持严格验收。本轮首次获得完整普通O消融结果。** 未启动新实验，未修改运行代码、原数值阈值或环境；r38/r39与r40原始证据全部保留。

### 16.1 完整性、首次JIT、重置与资源

已取回65份请求summary、全部阶段/资源日志、配对结果、score tape、48份普通/预热logits及Full失败现场，合计约757 MB。本地根为`analysis/experiments/co_design_kvzap_predictor_ablation_record_node01_20261216_r40/received/`；大体积capture audit和验证/reset完整terminal保留于远端r40原目录，已只用CPU逐值重读。

验证顺序与计划一致：监视器测试、预检、CPU/CUDA检查、自然Sparse源采集、P0/P1/P2/Full四路完整验证、四路独立首次JIT、8次reset、4个独立进程block、分析。每block四路各一次预热、各两次普通请求；合计16预热＋32普通O，不剔除任何请求。299项检查全部通过，无skip/failure/error，含25项真实CUDA检查；监视器24项测试通过。

冻结代码的capture/validation/first-JIT/reset/ordinary/资源验收器已对实际保存文件重新执行，并以禁止写回原件的方式重新生成统计，和`paired_analysis.json`逐字段一致；另用独立JSON脚本从请求原始计时重算组均值、配对差及95%区间，同样一致。不能以exit0或`PILOT_COMPLETE`替代这些复核。

| 首次JIT路径 | 私有缓存前→后entry数 | 单步冷缓存请求账本（ms） |
| --- | ---: | ---: |
| P0 | 0→8 | 5400.990 |
| P1 | 0→8 | 5426.189 |
| P2 | 0→8 | 5385.069 |
| Full | 0→6 | 5010.808 |

以上为独立单步请求费用，含该请求其他阶段，不能称纯编译耗时。reset及所有O/预热均未新增JIT entry；8个reset请求2468个受跟踪对象、48个O/预热请求14808个对象均回收，hook/绑定恢复和owner/生命周期门槛保持。

监视器最终STOPPED。逐行复核1400个样本、2800次查询全部成功，0gap、0查询失败、0外来或未归属GPU进程；18阶段均有覆盖整个child并在结束后取新样本的资源凭据。最大单样本跨度4.029秒、相邻样本结束间隔5.482秒，均未超过原6秒门槛；不能写成完美连续观测。32个普通请求Decode内完整落入区间的采样SM频率均1410MHz，无采样降频证据；不能据此排除CPU调度或未采样干扰。

### 16.2 Full失败现场完整；严格Sparse等价成立

Full本轮9252项Attention检查中仅1次越过原包络：**Layer34／U93**，8个head长度16477，`e_FA=0.25`，`e_PT=0.09375`，原阈值0.1875；所有数值有限。全部统计字段与r39错误文本逐项一致，本次补齐了层号和原始操作数。r39没有保存Tensor，因此不能把“指标一致”扩写为两轮所有输入已做bitwise对照。

`full_validate/numerical_attention/layer_34_first.pt`为135230345 B（约129 MiB），已取回本地。CPU实读确认15项Tensor齐全：Q、raw K/V、selected、packed K/V、输出、FP32/BF16/PyTorch参考、当前Q/K/V槽、device lengths与position；另含冻结合同、GPU身份、已消费token、call和后端状态。有效KV及其顺序exact、当前QKV槽exact、全部Tensor有限；直接从保存输出/参考复算误差与原记录相同。保存后当前步的QKV槽检查和后续完整请求检查继续执行并通过。Full summary保持`COMPLETED_WITH_NUMERICAL_DIFFERENCES`、`original_gate_pass=false`，不是原数值门槛通过，也未证明根因属于库。

P0/P1/P2各完成36层×257步的原Attention/QKV/Projection及逐步状态检查，三者终态各181个Tensor与自然采集源逐值exact（543项独立重读比较）。P2仍有9252次真实Mature/post及9288次window检查，仅移除9252次Decode Predictor；36次Prefill评分保留。CPU重读源audit又核对36个初始条目和9252个Decode条目的score、W128、成熟DROP、下一步KEEP、槽复用/长度变化，score表148032 B，token257项。

8次无逐步oracle的reset终态均与各自验证参考exact：Sparse六次各181 Tensor，Full两次各109 Tensor，共1304项。全部48次普通/预热请求在计时结束后通过原完整终态检查，数值记录均为空；保存的48份logits已重新读回核对。普通O仅落盘logits而非每次全KV，因此全KV的逐字段一致性证据来自当时严格检查及摘要，不能声称已离线重读未保存的O全KV。Full无oracle重复exact并不抹去其相对数值参考的那一次失败。

### 16.3 普通O：四路时间与配对效应

固定36层／16K／257步，同一token轨迹，每路8次正式请求。主统计单位是4个独立进程block内的请求均值；95%区间采用配对t、df=3，不把257个token当独立样本。普通完整请求包含Setup、Prefill、全部Decode、Finish和首次Graph；模型加载、源数据载入、独立首次JIT、请求后验证与显式reset另列完整账本。不能把验证墙钟或上述额外诊断账本混作普通请求延迟。

| 路径 | Decode（ms） | 完整请求（ms） | 请求＋显式reset（ms） |
| --- | ---: | ---: | ---: |
| Full | 8663.165 | 10646.377 | 11013.683 |
| P0：实时评分、实时供给 | 9797.952 | 12151.316 | 12502.625 |
| P1：仍算Predictor、使用预录score | 9898.655 | 12276.236 | 12622.464 |
| P2：省去Decode Predictor、相同预录score | 8950.450 | 11353.155 | 11712.097 |

| 配对效应 | Decode差值及95%区间（ms） | 完整请求差值及95%区间（ms） | 判断 |
| --- | --- | --- | --- |
| P1−P0：供给扰动 | +100.703 [−159.483, +360.889] | +124.920 [−150.185, +400.025] | 正负区间跨零，也未落入预注册±1%等价界，扰动是否足够小仍Unknown |
| P1−P2：移除Predictor净影响 | +948.204 [+713.825, +1182.584] | +923.081 [+699.185, +1146.977] | 四组全为正；相对P1分别节省9.579%、7.519% |
| P2−Full：剩余差额 | +287.286 [+152.529, +422.042] | +706.779 [+533.793, +879.764] | 四组全为正；P2仍慢3.316%、6.639% |
| P0−Full：原实时评分基线差额 | +1134.787 [+1038.454, +1231.120] | +1504.940 [+1387.355, +1622.524] | 原路径仍慢13.099%、14.136% |

供给扰动的不确定性必须保留：Decode四组P1−P0为344.776／31.494／29.995／−3.454 ms；block0第二次P1为10463.441 ms，第一次为9825.217 ms。该较慢请求保留，不能因不利于结论剔除；未发现资源门槛异常，其Host调度、提交间隙或设备原因仍Unknown。当前区间未证明有确定供给惩罚，也未证明零扰动（预注册Decode等价界±97.980 ms）。

P1−P2四组Decode差为1168.118／861.595／894.576／868.528 ms，均为正，不是仅由单一较慢P1请求决定符号。但948.204 ms只是同一预录score供给条件下，移除实时MLP、相关Host提交及资源交互后的**系统净变化**，不能称独立MLP Kernel耗时、生产实现可实现的加速上限或Predictor占总差额的固定比例。

支持持续Decode影响的辅助证据：对称U1事件边界后的256步连续事件跨度，P1为9754.891 ms、P2为8791.664 ms、Full为8515.352 ms；P1−P2为963.227 ms，P2−Full仍为276.312 ms。该跨度包括同stream排队、Host未及时供给和GPU计算，不能称Kernel忙碌时间。它支持差异不只来自首步Graph，但不是逐token wall time或更长输出外推。

### 16.4 剩余费用的解释范围

P2−Full的完整请求差706.779 ms，可按互不重叠的已计时阶段拆为：Setup +265.235 ms、Prefill +150.014 ms、Decode +287.286 ms、Finish +4.258 ms，阶段间及末端差约−0.013 ms。此处只是**阶段差额**，不是模块因果分配。P2仍保留predictor权重和Prefill评分、预录供给准备、真实Mature、KV写入/复用/发布及安全检查；不能把剩余差额全部算给Mature或Host。

普通请求主指标与诊断账本不能互换。例如Full请求后完整terminal检查/存储的费用明显大于Sparse，加入验证与reset后Full为16185.594 ms、P2为12548.595 ms；这不是P2生产请求反超Full，而是额外正确性工作的负担。原始账本全部保留，论文或讨论应继续明确计时边界。

**Inference：Predictor分支是持续Decode的重要可见成本来源，不能再假设它已经完全被其他工作隐藏；但仅在本诊断中移除它，还不足以使Sparse超过Full。** 此推论不等于找到了可部署的免费评分机制。

**Unknown：** 948 ms中GPU MLP、Host提交、同步及资源竞争各占多少；供给扰动能否稳定低于1%；P2残余Decode差中Mature、管理、交接、Attention及模型调度分别多少；Full偏差的精确库/实现根因；更长输出和自由生成质量。不能将r36快照的44%—45%消费节省直接换算成本轮完整模型的模块时间，也不据本轮自动进入新优化或补测。

复核凭据：本地r40根`local_review.json`（阶段/监视器/独立配对复算）、`offline_tensor_review.jsonl`（冻结验收器重审、源audit/terminal/失败现场CPU重读）；原始`received/paired_analysis.json`与请求级summary供复算。本轮只有制品取回、只读CPU分析和本文/总览更新，无新模型、GPU、Trace或性能实验。


## 17. P3/P4成熟分支消融：实现合同与r41（2026-12-16）

用户明确授权：在36层／16K／257步上实现P3/P4，保留P2与Full，对照通过正确性、独立首次JIT和重置后进行普通O；复用r40数值政策、监视器与完整计费。目的是测量移除成熟计算分支的条件净效应，并判断Predictor与成熟计算同时缺省后是否仍存在持续Decode净差；不是新的在线算法或并行优化。

| 本轮路径 | Decode Predictor | W128更新／成熟读取／DROP判定 | 实际供给后端的DROP |
| --- | --- | --- | --- |
| P2 | 跳过 | 实时计算 | 实时结果 |
| P3 | 跳过 | 仍实时计算 | 原post时点复制预录决定 |
| P4 | 跳过 | 跳过 | 与P3相同的预录供给 |
| Full | 无 | 无 | 无Sparse决策 |

P3−P2衡量替换DROP供给的扰动；P3−P4衡量相同DROP供给下移除成熟分支及其score读取的净影响；P4−Full衡量剩余系统差额。P2−Full保留作本轮基线。优先分别判断持续Decode与完整请求，不把不同实验轮次时间相减，也不把差额视为独立Kernel耗时。供给实用等价界仍为同轮基线Decode的±1%，本轮基线是P2；四个独立进程block、每路每block两次普通O和一次预热，合计32普通O＋16预热，全部慢样本保留。

### 17.1 Graph固定地址与实际供给成本

Verified（源码）：`_FixedProducerConsumer._device_step`的Graph读取固定`producer.drop`地址，不随每步Python的`pending_drop_cuda`引用改变。直接把该引用换为预录视图不能替代真正Graph输入。为保留Graph边界、实际供给Kernel和Reader/Writer安全，P3/P4均在当前Attention读取结束的同stream顺序之后、原post发布之前，执行`frontend.drop.copy_(recorded_view)`；不替换原DROP对象或地址。

预录DROP是[36,257,8] bool，共74016 B，每层每post复制8 B，共9252次D2D复制提交。P3与P4采用同一入口；普通计时包含其Host提交与设备复制。底层究竟分派Memcpy还是Kernel未做Trace，不把API提交次数伪称实测Kernel次数。原`供应copy=0`字段仅指score别名供给，新decision复制的次数/字节另行显式登记。

P2/P3仍预载148032 B score表；P4不预载或读取Decode score表。P3/P4预载相同DROP表和只读视图，GPU上传与视图准备计入Setup，文件读取单列。所有路径保留Predictor权重、原Prefill评分/裁剪、真实KV写入与槽复用、post版本和位置计算、owner和Reader/Writer检查；P4只移除对应计算，原发布逻辑及其管理费用保留。

决定只在对应层/call的原post入口读取，post(t)仍由U(t+1)消费，终态post不提前应用；没有未来QKV或终态KEEP回放。前端明确使用future-DROP oracle，后端仍不接收decision tape。两类来源与费用不得混称在线预测已经免费。

### 17.2 参考、验收与生命周期

在新GPU/目录重新进行自然Sparse P0采集，保存score、实际成熟DROP、token及原audit；P0仅作参考采集，不纳入本轮普通计时。制品schema升级为2，小型tape身份同时绑定score和DROP；不复用r40 proof/缓存，也不新增全仓哈希。

P2严格比较采集源；P3严格比较P2，额外要求实时Mature输出与预录DROP逐步exact，随后复制到原固定地址。P4每步核对实际发布DROP、下一步KEEP、长度、位置/物理槽、QKV、Attention与P2/采集源一致；完整KV仍由既有独立oracle检查。原动态检查先于任何DROP覆盖。

P4实际分数环保持Prefill内容，不再进行Decode环更新；仅推进原调用/cursor等生命周期标量。非计时验证逐步确认这个不变性，不能伪造9252次Mature或9288次window校验。P4只有36次Prefill score/window检查，Decode Mature计数必须0；真实决定发布9252次、复制9252次。跨路径终态比较仅排除明确移除的score_ring演化，KV、selected、Attention、logits全部exact；P4与自身验证参考的reset/O比较仍包括其真实静态环，任何差异仍停止。逐步audit的score/mature/ring动态字段在P4标记不适用，实际消费者状态不豁免。

新GPU供给表加入跨请求weakref释放检查；原请求对象、Hook恢复、reader drain、异常清理保持。Full沿用r40：有限绝对数值/浮点终态差异记录并保存现场，原阈值不变；P2/P3/P4保持严格。所有路径非有限值、固定token、实际KV、生命周期、执行或资源异常均中止，保存证据、不自动重试。

### 17.3 实现与本地复审

复用`FixedSingleKVzapFrontend`和既有`sparse_kv_predictor_ablation.py`、`run_kvzap_predictor_ablation.py`及single-path驱动；新增`--study mature`选择P2/P3/P4/Full，原Predictor四路研究入口保留。没有修改KV更新、Paged Attention、Graph边界或原安全检查。

已对照r40冻结源码复审：P3/P4只新增原地址供给，P4不调用Decode MLP或融合成熟Kernel；消费使用前一步决定；原终态post、Prefill以及首次Graph计费完整。验收器区分真实Mature次数、score读取、决定发布、复制提交与内存。补充实际CUDA Graph读取固定DROP地址的130步槽复用测试，以及CPU异常路径、P3/P4同供给、未更新环、跨路径终态范围与配对分析器测试。真实CUDA单测与完整模型结果尚待远端，不提前宣称通过。

新独立根：本地`analysis/experiments/co_design_kvzap_mature_ablation_node01_20261216_r41/`；远端`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261216_mature_ablation_node01_r41/`。复用原监视器、6秒缺口门槛和既有独立环境；依次执行325项CPU/CUDA检查、capture、四路完整验证、四路独立首次JIT、8次重置，再运行四组普通O并分析。r40及此前全部成功/失败证据保留原位。

本地最终检查：298 passed、27项真实CUDA skipped（325项总数），24项监视器故障注入通过；Python AST、`git diff --check`、启动脚本`bash -n`通过。CPU及静态审查不代替实际CUDA/模型验收，远端需325项无skip后继续。

### 17.5 远端启动

2026-12-16 13:25:11（Asia/Shanghai）已启动`algorithm_new/node01` GPU3，UUID `GPU-6f7880e3-9b75-81cb-3abb-98e950db4989`，与r40同卡。启动前再次核对无compute进程、40310 MiB空闲、0%利用率；两台服务器均已查询，node01 Host可用约708 GiB、共享盘可用约3.8 TiB。窗口为`kvzap:mature-ablation-1216-r41-gpu3`（@199/%199），远端根见上文。254个源码/配置文件在独立`code/`解包并AST核查，未更换依赖。

一次启动命令生成因字符串替换错误在远端Python解析阶段失败，当时尚未创建tmux窗口、`run/`或启动实验；现场保存在本地`prelaunch_error.json`，修正命令构造并再次检查资源后才启动上述唯一运行。当前仍待完整GPU及模型验收，不能称P3/P4已通过或已有性能结论。

单次启动检查（13:25:41）：monitor_unit与preflight已完成，实际GPU UUID、模型配置及Torch2.10+cu128／Transformers5.0／Triton3.6／FA2.8.3.post1均匹配；当前为unit_checks，tmux存活。监视器RUNNING、15完整样本／30查询、0gap／query failure／冲突，尚无exit_code。未等待完整模型运行，不将启动正常等同于最终验收通过。


## 18. r41完成复核：Mature移除有净改善，DROP供给有代价，P4仍慢于Full（2026-12-16）

本轮只读复核远端完成制品，未修改生产代码、数值阈值、计时合同或环境，未启动新模型／性能实验。统计仅使用r41同卡、同固定token轨迹四路；不把r40或自由生成历史时间混入差分。

### 18.1 完整性、执行源码与资源监视（Verified）

GPU3于14:08:21正常退出0。18个子阶段（监视器测试、预检、CPU/CUDA单测、capture、四路validate、四路first-JIT、reset、四个O block、analyze）均完成；实际阶段顺序、子进程起止区间与资源gate逐一对应。共有65份请求摘要：1次capture、4次完整validate、4次独立first-JIT、8次重置、32次普通O及16次预热。远端325项检查无skip/失败/错误，其中27项实际CUDA；监视器24项检查通过。

实际执行`code/`的254个文件与冻结`code.tar.gz`逐字节相同，取回归档与本地部署归档相同。使用冻结分析器重新验收保存制品并在内存重算`paired_analysis.json`，结果完全一致；另用独立CPU脚本从普通请求原件复算均值、四组配对差及区间，全部吻合。没有运行新Attention、模型或Trace。

监视器最终STOPPED，1295完整样本、2590成功查询，0gap、0query failure、0采样外来进程，未出现resource_conflict/watch_failure。最大采样跨度1.165秒，最大相邻完成间隔2.617秒，小于原6秒门槛。18个子阶段及各请求前后gate完整。普通Decode内部采样到的SM频率均1410 MHz；2秒采样不证明不存在未采样干扰或Host抖动。

四路独立首次JIT均从0缓存条目开始：P2/P3分别产生8条，P4/Full各6条；首次JIT、各自数值合同及后续缓存不增长门槛通过。这里是编译缓存条目数，不是GPU Kernel活动数，也不是257步普通请求时间。8次重置的实际终态逐值一致，2484个跟踪对象全部释放；48次普通/预热请求14904个跟踪对象全部释放。

### 18.2 逐步KV选择、生效时点与数值策略（Verified）

| 检查 | P2 | P3 | P4 |
| --- | ---: | ---: | ---: |
| Prefill独立KV及状态验收 | 36 | 36 | 36 |
| Decode Attention／QKV／Projection检查（各项） | 9252 | 9252 | 9252 |
| Decode Predictor调用 | 0 | 0 | 0 |
| 实际融合Mature调用 | 9252 | 9252 | 0 |
| 原post决定发布 | 9252 | 9252 | 9252 |
| 预录DROP复制提交 | 0 | 9252 | 9252 |
| 决定复制逻辑字节 | 0 | 74016 B | 74016 B |
| 严格消费者状态等价性 | PASS | PASS | PASS |

对保存的JSON逐层逐步复核：P2/P3/P4的258个post记录（含Prefill）及257次数值检查均与自然P0采集相同，包括DROP bit、位置、post版本、各head长度及Attention误差统计。独立用前一步DROP重算每步KEEP和长度，三路全部一致：U1保留新KV，U(t)读取post(t−1)，成熟位置为16384+t−129，最后post257已发布但没有U258，未提前改变终态KV。QKV/Projection实际验收各9252次，Graph Replay各层257次，后端没有未来QKV登记或decision tape。

冻结运行代码在每个验证post还对物理槽、recent、初始KV身份、当前QKV与Attention输出执行exact对照；P3另外核对实时Mature的DROP与预录值相同，之后才复制。离线重新读取采集audit及score/DROP tape，独立重算9252次环、DROP、KEEP、长度与recent转移，全部通过。P2/P3各181个实际终态Tensor与采集源exact。P4有145个消费者/模型终态Tensor与源exact，另外36个真实score_ring与各层Prefill环exact；它们没有被替换成参考终态环。运行时也逐步检查P4环不变，因此没有把删除的环更新伪称等价执行。

8次reset实际终态全部与各自完整验证参考exact，包含P4自身的全部181项真实终态；Full为109项。48份普通/预热logits有限并与各自参考exact，终态全字段验收均通过，未出现新的重置或普通请求数值差异。普通O没有逐步KV/Attention验证插桩，但诊断所需的预录token/score/DROP供给仍存在，不能称为无oracle在线算法。

**Full仍有原数值失败，未改判通过。** Layer34/U93最大误差0.25超过原门槛0.1875，完整误差统计与r40（及r39已保存指标）相同。本轮按已授权r40策略记录后继续，状态为COMPLETED_WITH_NUMERICAL_DIFFERENCES。15项失败Tensor、输入轨迹、设备/合同/后端上下文及发生记录完整保存；CPU重新读取确认有限、有效KV及当前QKV槽exact、误差包络确实失败。其他硬性检查通过；这不证明库是根因，也不建立Full与Sparse自由生成质量等价性。

### 18.3 普通O配对结果（Verified）

36层／16384输入／257步，四个独立进程block，每路每组2次普通O及1次预热。下表是每路8次普通请求均值，单位ms；所有样本保留。模型常驻、预热后的请求合同一致，Setup、Prefill、首次Graph所在U1、全部Decode和Finish计入请求；模型加载、预热、首次JIT、tape文件读取及显式回收另有账本，不与嵌套event/Host时间相加。

| 路径 | Setup | Prefill | Decode | Finish | 完整请求 | Decode相对Full | 请求相对Full |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Full | 12.697 | 1992.157 | 8522.201 | 1.132 | 10528.312 | — | — |
| P2：预录score＋真实Mature | 288.298 | 2114.045 | 8842.328 | 5.661 | 11250.462 | +3.756% | +6.859% |
| P3：真实Mature＋预录DROP | 310.679 | 2110.124 | 8965.325 | 5.405 | 11391.649 | +5.200% | +8.200% |
| P4：跳过Mature＋预录DROP | 284.572 | 2123.922 | 8678.230 | 6.029 | 11092.904 | +1.831% | +5.363% |

| 对照 | Decode差ms［名义95%配对区间］ | 完整请求差ms［名义95%配对区间］ | 本轮含义 |
| --- | --- | --- | --- |
| P3−P2 | +122.997［56.906,189.087］ | +141.187［57.468,224.906］ | 预录DROP供给路径有正向费用 |
| P3−P4 | +287.094［256.848,317.341］ | +298.745［264.004,333.485］ | 同供给下跳过成熟计算分支有净改善 |
| P2−Full | +320.127［277.771,362.484］ | +722.149［655.196,789.103］ | 本轮移除Predictor后的基线剩余差额 |
| P4−Full | +156.029［114.578,197.481］ | +564.592［510.215,618.969］ | P4仍未获得Decode或请求净加速 |

四项对照的Decode及请求差均4/4组为正。P2/P3/P4相对Full均0/4组回本。区间按四个独立block差值、Student-t(df=3)计算；每组两次请求不伪作八个独立统计样本。这仍是探索性pilot，不证明所有工作负载上的普遍效应。

P3−P2的±1%实用等价界为88.423 ms，区间未落入该界，不能认为DROP供给无扰动；其区间同时跨过+88.423 ms，因此原分类UNKNOWN_PRECISION表示“是否超过1%界仍不够精确”，**不表示正向耗时差未被观察到**。P3−P4的区间全部高于该界，移除分支的影响明显大于该实用界。

原对称U1边界event的补充结果：剩余U2—U257区间P4仍比Full多146.059 ms，四组为正、区间[99.379,192.738]。除以256仅是该区间平均差约0.571 ms/步，不是逐步独立测量，也不是纯GPU活动或Kernel耗时；不能据此断言每一步都慢相同幅度。它支持差额不只存在于首次Graph和Setup。

完整请求P4−Full的564.592 ms中，非重叠阶段差分别为Setup271.875、Prefill131.764、Decode156.029、Finish4.897 ms，阶段间计时残差0.026 ms原样保留；不将其强行归属。显式回收计入后的请求差为643.479 ms，区间[477.086,809.872]，仍4/4组更慢。

### 18.4 研究解释与证据边界

**Verified：** 在保持选择和真实KV消费相同的这组实现中，移除成熟计算分支确实减少了普通Decode与请求费用；P4实际比P2快164.098 ms Decode，但仍比Full慢156.029 ms。P3−P4包含融合W128/Mature/DROP计算、相关score供给/Host分派和状态计数分支的条件净效应，不能直接命名为“单个Mature Kernel耗时287 ms”。P3/P4仍保留真实KV更新、状态发布、call/phase/owner/Reader安全及其他模型工作；P4不是删除全部DROP/KV管理。

**Inference：** 总复制数据仅74016 B，却有9252次提交，新增费用可能与大量小操作的Host/驱动提交、设备执行顺序有关，而不主要由这点数据的带宽决定。但本轮没有Trace或API级隔离，不能在CPU提交、复制Kernel/引擎和排队之间精确分账。

**Unknown：** P4剩余156.029 ms中，预录供给、真实KV管理、Hook/Graph交接、资源效率及其他状态处理各占多少仍未知。P3−P2只测得“有真实Mature时”的供给扰动，不能直接把122.997 ms从P4扣掉，当作已经验证的零供给结果；交互作用和关键路径可能改变。也不能将本轮差额与r40 Predictor净影响机械相加或将残差全部归Mature/管理。

本轮可支持的结论是：Predictor之外，成熟计算分支也有可观的系统净费用；移除它在当前带预录供给的实现上缩小了差距，但尚未回本。剩余问题仍包含供给机制与真实KV/执行管理，尚不足以指定唯一热点或认定不可优化。没有启动任何后续实验。

### 18.5 原件位置与复核方式

远端原件保留于`algorithm_new:/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261216_mature_ablation_node01_r41/`。除源码展开和编译缓存外，205份制品共17123231375 B；其中13份较大`terminal.pt`保留远端，已用CPU实际重读、逐Tensor比较。其余192份共1084531495 B已取回本地`analysis/experiments/co_design_kvzap_mature_ablation_node01_20261216_r41/received/`，包括全部摘要、普通logits、采集audit/tape、Full失败现场和监视日志。未删除或覆盖r40/r41证据。

本地复核入口：`review_saved_summaries.py`及`local_summary_review.log`／`local_review.json`；重用冻结代码在远端纯CPU重读Tensor的脚本为`review_saved_tensors.py`，输出`offline_tensor_review.jsonl`，stderr为空。复核仅分析已保存制品，不执行模型或GPU实验。实现前启动命令生成错误与其修正记录仍保留，和本次已完成实验区分。


## 19. Drive同步与归档范围（2026-12-16）

已将r40/r41结果、原数值失败与记录继续策略、P3/P4最终定义、完整计费和当前阻碍同步至[系统研究文档第23节](https://docs.google.com/document/d/1V86YGGNZumNaSdBhCiIKNBIppaz1w62b4JV39kpyxWk)及[Phase 2第三十八节](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)。两份文档均追加历史之后，使用版本约束写入并回读：全部新增段落、三个原生结果表及标题层级正确，原文档前缀逐项保持。

讨论中特别区分：r36的16K快照Attention约70—74 μs降至39—43 μs/层，包含KV读取、主Kernel及Combine，但不包含动态KV更新、决定供给及完整模型推进，不能直接当作r41的模型关键路径收益。共同QKV/FFN等工作会稀释加速比例，却不能单独解释Sparse额外变慢；Full也有Graph、KV写入与安全检查，不能把它们全部计为Sparse新增费用。P4剩余156.029 ms仍不能唯一归为CPU、KV管理或分页寻址，低成本决定供给及真实KV/交接是待讨论问题，不构成新实验授权。

Drive原方案中的Score payload算术笔误在新节明确校正为148032 B（144.5625 KiB）；r41 P3明确为跳过Predictor、保留真实Mature，与早期草案区分。r37—r39失败和r40/r41 Full超阈值均保留，不改判或覆盖。

用户授权提交并push本地变动。归档包含P0—P4消融实现、Full有限数值差异记录与失败现场补全、相应测试、报告和r40/r41小型复核/启动/计划摘要；不纳入大型Tensor、完整请求摘要、源码压缩包、编译缓存或大日志。当前8个代码/测试文件与r41冻结执行快照逐字节一致，沿用已完成的325项远端检查和298项本地通过／27项CUDA跳过凭据，本轮没有重复模型或GPU实验。原始结果继续按§18.5的位置保留，Git提交不等于这些大型制品的备份。

## 20. P4决定供给组织的单项验证：P4／P4_graph／Full（2026-12-16）

### 20.1 问题、最小改动和边界

用户授权先证实或否定这一项供给组织是否值得改。本轮不继续用Trace追求完整归因，只验证：保持逐步选择和真实KV消费不变，将P4每层每步Graph外的8 B DROP复制并入已有输入填充Kernel，是否改变普通O的Decode和完整请求时间。r41的9252次外部提交及74,016 B逻辑复制已由源码和计数核实；其123 ms条件差分不能直接当成本候选的预期收益。

新增诊断路径名为P4_graph。P4、P4_graph都保留真实Prefill Predictor/选择、Prefill score环及Predictor权重，Decode不执行Predictor/Mature；共同保留KV写入、槽复用、Attention、o_proj、后续模型、原Hook、call/phase/owner/Reader/Writer检查。Full只共享固定token供给，不读取DROP表。

P4_graph在同一个fill_current中，先把原DROP出口的D(t−1)读入KEEP，再将预录D(t)写入同一个DROP出口；后续Graph仅使用已锁存KEEP更新KV。D(t)的**物理准备**提前，但**逻辑发布**仍在本次Attention/o_proj之后的原post，直到U(t+1)才消费。U1不读占位DROP；最后D257发布但不产生U258。原DROP指针不替换，Graph节点边界、Attention/o_proj组织不改变，也不新增供给Kernel节点。

这是有未来DROP表的离线诊断，不能称为无oracle在线算法。原P4的表仅归诊断前端持有；P4_graph后端明确登记借用同一表的每层2056 B视图（全层74016 B，共享存储，不双算分配）。没有未来QKV。这个候选同时改变Host提交、设备供给和执行位置，差分不能命名为纯CPU等待时间，也不证明在线算法已经能提前获得D(t)。

### 20.2 生命周期与验收合同

Graph以前只读取DROP，候选会写DROP，因此在原Graph的三次预热、捕获后的四次恢复中加入原DROP缓冲区，新增每层8 B快照及4×8 B恢复，均随Setup/首Graph计费。源表只读，由consumer强持有到Graph排空；绑定只允许新建的单Sparse reader、同设备同owner，拒绝状态/出口别名。动态消费和post检查原样保留。

先进行CPU门槛/调度/失败路径检查和真实CUDA小验证，覆盖U1、U128/129/130、U257、原出口地址不变、先读旧决定再写新决定、Graph预热恢复、源表不变、跨stream拒绝、重复绑定拒绝、遗漏post时拒绝下一次消费。然后在同一张A100 PCIe 40GB上重新采集自然P0 source，依次验证P4、P4_graph和Full；P4按原合同与capture比较消费者终态，P4_graph与P4比较**全部**终态（包括其真实冻结环）。逐层逐步9252次KV选择/生效点/物理槽/QKV/Attention检查仍严格；独立首次JIT及三路两轮重置通过后才进入普通O。

沿用r40策略：Full有限浮点偏差保留原阈值、失败现场及记录后继续；非有限、结构、固定token、Sparse等价性、生命周期、执行和资源异常均停止。P4_graph不得用例外或缺失字段绕过验证。普通O无逐步KV oracle读回、无Trace，但保留预录token/DROP供给及终态验证，不能将此称为无oracle推理。

### 20.3 冻结测量和决定规则

保持Qwen3-8B、36层、16K输入、257步、BF16、阈值−4、W128、原output views与同固定token轨迹。仅三条性能路径：P4、P4_graph、Full。六个独立进程block覆盖三路径全部六种排列，每组各路径预热一次，随后正序和反序各一次普通O：共36次O、18次预热，每路12次O。每组先取同路径两次请求均值，再计算六个配对差；不将12次视为12个独立block。

主对照为P4_graph−P4的Decode wall。实用界预先定为本轮P4 Decode均值的±1%；名义95% Student-t区间(df=5)全部低于−1%才判明显改善，全部落在±1%内判实用等价，全部高于+1%判明显变差，其余保留INCONCLUSIVE。六组固定，不因结果不理想追加样本。r41供给对照的block标准差约41.535 ms仅作为规划参考，对应六组区间半宽约43.588 ms；候选实际方差仍Unknown。

同时保留候选−Full、P4−Full，以及Setup、Prefill、Decode、Finish、连续Decode至Finish、请求及请求加回收。首次Graph仍在U1/Decode内，单列嵌套Graph setup Host账不相加；沿用对称U1 event切分辅助观察U2—U257，不能将其当作Kernel busy或逐tokenwall。模型加载、独立首次JIT、预热、文件读取、验收和显式回收另有账本；供给GPU分配/上传/视图准备在请求Setup，候选绑定在Prefill，完整计费。

若只改善Decode而没有请求回本，分别报告；若仅U1变化，不声称持续Decode改善。实用等价或变差只否定**这项候选在本合同下值得继续投入**，不证明CPU永远不在关键路径。改善支持研究供给组织，不直接证明CPU是唯一瓶颈。精度不足则如实保留未知，不靠Trace补造归因。

### 20.4 实现和本地复审

复用现有`sparse_kv_predictor_ablation.py`和`run_kvzap_predictor_ablation.py`，增加drop_supply study，原predictor/mature路径、四block调度及统计含义保持。后端仅在显式P4_graph绑定时编译新增表读/出口写分支；生产路径默认无表，Full保持无Sparse决定供给。补充原单路径验收对该诊断的显式表字节和捕获供给/恢复计数检查，不把它冒充生产路径。

本地六个相关测试文件：307 passed，29 CUDA用例因本地检查禁用GPU而skip（含新增两种真实Graph测试）；不是CUDA或Qwen3功能已经通过。源码复审已检查DROP读写顺序、Position索引、warmup恢复、post边界、源表和Graph生命周期、真实终态比较、首次JIT覆盖、六组调度及原研究兼容性。真实CUDA/Qwen3及性能结果仍Pending，未预判改善。

### 20.5 r42启动记录（当时Pending；完成结果见§21）

15:44:12在algorithm_new/node01 GPU3启动，UUID为`GPU-6f7880e3-9b75-81cb-3abb-98e950db4989`，与r40/r41同卡。启动前同时查询algorithm（SXM型号）与algorithm_new；GPU3为A100-PCIE-40GB、40310 MiB空闲、利用率0、无计算进程，随后启动器再次检查空闲。tmux为`kvzap:drop-supply-1216-r42-gpu3`（@200/%200）。

新独立远端根：`/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261216_drop_supply_node01_r42/`；本地凭据：`analysis/experiments/co_design_kvzap_drop_supply_node01_20261216_r42/`。执行254文件源码快照来自94edf23基础上的本轮工作树，未改动历史code或结果；没有提交/push。监视器与r41逐字节相同，原6秒gap门槛、进程归属及活动子任务保护保留。

同步时rsync返回23，原因仅为共享文件系统不允许保留本地group；随后实际回读远端全部5个部署文件（含完整源码归档）并与本地逐字节相同，记录于transfer_review.json。未修改服务器权限或依赖。后续传输应使用`--no-owner --no-group`。

一次启动检查确认monitor_unit、preflight完成；Torch2.10.0+cu128／Triton3.6／Transformers5／FA2.8.3.post1及模型配置匹配，当前unit_checks进行中，tmux存活，无exit_code。监视器RUNNING，15完整样本／30查询、0gap／query failure／采样冲突。完整CUDA/Qwen3验证、首次JIT、reset及O均不能据此宣布通过，收益仍Unknown。流水线只在全部前置门槛通过后运行六个配对block，不追加其他实验。

## 21. r42完成复核：供给改动改善Decode，但未证明超过1%或完整请求回本（2026-12-17）

### 21.1 完整性、数值与生命周期（Verified）

r42于2026-12-16 16:29:30正常结束，exit=0。18个阶段顺序、子进程退出及资源gate逐项相符。336项检查全部通过、无skip（包含29项实际CUDA），资源监视器24项检查通过。重新采集source、三路完整验证、三路独立首次JIT、6次跨请求reset、36次普通O及18次预热均完成，共67份请求摘要。模型、GPU3 UUID、环境和冻结合同相符。

监视器最终STOPPED：1359完整样本、2718查询，0gap、0query failure、0采样外来进程；最大样本跨度1.131秒、最大相邻结束间隔2.595秒，原6秒门槛通过，未出现resource_watch_failure或resource_conflict。采样并不排除Host抖动和未采样资源变化。

本轮只读核对远端原件，取回主要制品；没有修改执行代码、运行新模型/Trace/性能实验。远端254文件code与归档、归档与本地快照及当前代码逐字节一致。使用冻结分析器对保存制品重新验收并在内存重算paired_analysis，结果完全一致；独立脚本从普通请求原件复算组均值、差值和Student-t区间，全部吻合。没有只凭exit或PASS标签验收。

P4和P4_graph各9252次Attention/QKV/Projection及状态检查通过；保存的逐步post、DROP bits、长度和Attention误差统计与自然P0 source一致。独立重算前驱KEEP和长度，确认post(t)只在U(t+1)消费，末post257不再产生U258。CPU重读实际Tensor：P4的145项消费者终态与source exact，36项真实score环与Prefill exact；P4_graph全部181项终态（含冻结环）与P4 exact。source audit/tape的9252个score、Mature、DROP、KEEP和recent转移重新核对通过。

6次reset全字段exact：Sparse各181项、Full各109项；1896个跟踪对象全部释放。54次普通/预热请求终态检查通过，保存logits实际重读，与各自完整验证参考exact，17064个对象全部释放，无新增数值差异。普通O没有逐步观察，但预录token/DROP供给仍然存在。首次JIT缓存从0开始，P4/P4_graph/Full分别生成6/8/6条，后续缓存不增长；这是编译条目数，不是Kernel数量。

**Full仍保留原数值失败。** Layer34/U93，0.25 > 0.1875，完整stats与r39/r40记录一致。15项失败Tensor共135230409 B实际重读：有限、当前QKV槽及有效KV exact，误差包络确实失败，发生位置、固定token前缀与合同一致。按r40授权记录继续，状态COMPLETED_WITH_NUMERICAL_DIFFERENCES；未改判原门槛通过，未归因为已经证实的库错误。

### 21.2 改动是否实际执行（Verified）

| 请求内Decode工作 | P4 | P4_graph |
| --- | ---: | ---: |
| Predictor / Mature调用 | 0 / 0 | 0 / 0 |
| 原post决定发布 | 9252 | 9252 |
| 预录DROP逻辑读取 | 9252 | 9252 |
| Graph外DROP复制提交 | 9252 | 0 |
| Graph外复制逻辑字节 | 74016 B | 0 |
| 现有fill内当前DROP写入 | 0 | 9252次／74016 B |
| 后端借用DROP表视图 | 0 | 每层2056 B，全层74016 B共享源表 |
| 新增供给Kernel节点 | 0 | 0（融合进原fill） |

计数来自冻结源码、实际Graph/调用账本和逐步正确性检查，不是本轮通过Trace观测到的GPU activity数量。候选每层新增8 B快照和4×8 B恢复已计入原Graph Setup；三次预热和一次捕获中的额外DROP写入另有账本。原DROP地址、逻辑post、真实KV更新和全部动态安全条件保留；候选不等于删去所有决定和管理工作。

### 21.3 普通O计时与预注册结论（Verified）

六个独立进程block，每路每组2次O（每路12次）；所有样本保留，按六个block差值计算名义95% Student-t区间(df=5)。同36层／16K／257步和固定token轨迹，常驻模型预热后；Setup、Prefill、首次Graph所在Decode、Finish全部计入请求。单位ms。

| 路径 | Setup | Prefill | Decode | Finish | 完整请求 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Full | 20.382 | 1994.789 | 8722.422 | 1.333 | 10739.068 |
| P4 | 326.738 | 2875.337 | 8813.151 | 6.142 | 12021.524 |
| P4_graph | 321.734 | 2561.469 | 8703.572 | 6.084 | 11593.007 |

| 配对差 | Decode差［95%区间］ | 完整请求差［95%区间］ |
| --- | --- | --- |
| P4_graph−P4 | −109.580［−199.116,−20.043］ | −428.517［−1235.764,+378.729］ |
| P4_graph−Full | −18.850［−58.948,+21.248］ | +853.938［+463.279,+1244.598］ |
| P4−Full | +90.729［−6.880,+188.339］ | +1282.456［+737.488,+1827.423］ |

候选Decode相对P4六组全快，均值减少1.243%。六组改善幅度分别38.796、140.521、64.440、11.579、169.089、233.051 ms；配对区间不跨零，支持本轮供给改动具有正向净效果。**这与自动分类INCONCLUSIVE不矛盾：预注册要求区间全部超过1%的实用改善界88.132 ms，而20.043—199.116 ms跨过该界。** 因此方向性改善有证据，“稳定至少1%”尚未证明；也不能判实用等价或判该方向无用。实际block标准差85.318 ms高于规划参考41.535 ms，保留原六组和判定，不追加样本凑结论。

相对Full，候选Decode只有4/6组更快、均值快0.216%、区间跨零，不能宣布超过Full；本轮原P4−Full的区间也跨零，不能机械套用r41的156 ms剩余差额。完整请求候选相对Full仍慢7.952%、0/6组回本；计入回收后仍慢849.133 ms［424.466,1273.801］。

沿用的对称U1切分显示：U2—U257跨度候选−P4为−121.440 ms［−211.114,−31.767］，6/6组更快；U1为+11.861 ms［−6.807,30.529］。故改善不只是首次Graph造成。除以256约0.474 ms/步只是该区间平均差，不是每步独立wall或Kernel busy时间。连续Decode到Finish的差为−109.639 ms［−198.975,−20.304］，未被Finish抵消。Graph setup Host嵌套账均值增12.492 ms、区间跨零，不与Decode相加。

### 21.4 Prefill波动和因果边界

普通O的P4 Prefill范围为2101.871—3565.353 ms，P4_graph为2125.847—3508.456 ms，Full为1971.392—2012.342 ms。候选−P4完整请求均值下降428.517 ms中，按互不重叠阶段算术，313.868 ms来自Prefill均值差、109.580 ms来自Decode、5.004 ms来自Setup；不能把前者归功于Decode供给融合，也不删除这些慢样本。候选相对P4的请求区间跨零，只4/6组更快，尚无稳定完整请求改善证据。

候选相对Full的853.938 ms请求差由Setup +301.352、Prefill +566.680、Decode −18.850、Finish +4.751及阶段间残差+0.00544 ms组成。这个阶段账本有效，但不等于已经知道每项系统根因。Prefill仍保留真实Predictor、选择和后端准备，不能以“Decode删除Predictor/Mature”认为请求其他阶段没有这类费用。

逐普通请求资源样本复核：Decode内部观测到的SM频率全为1410 MHz；Prefill样本出现765—1395 MHz、不同利用率和功耗，Full也在约1080—1125 MHz，不能把频率低于Decode直接定性为异常降频。每阶段只有0—2个完整采样区间，不能得出阶段平均频率、GPU是否在等CPU或波动根因。Prefill的CUDA event跨度随wall变化，也可能包含Host提交空隙，不能当作纯GPU忙碌时间。内存分配、CPU调度、设备频率及其交互的精确归因仍Unknown。

**研究判断：** 在P4预录DROP诊断路径中，减少Graph外小提交并改变设备供给位置，出现了普通Decode的方向性改善。但没有通过“至少1%改善”的预注册门槛，没有证明超过Full或完整请求回本，更没有把效应唯一归为CPU等待。“供给组织有改善证据”仅限这条预录供给路径；真实Predictor/Mature本来没有被移除的预录DROP复制，不能将约110 ms直接外推为在线收益。候选依赖未来DROP表，不能替换生产基线。未启动新实验或追加测量。

### 21.5 原件与复核入口

远端根保持`algorithm_new:/home/myserver/san/zsy/zsy_2/kvpress/analysis/experiments/phase2/20261216_drop_supply_node01_r42/`。203份非大终态制品共956492705 B已取回本地r42的`received/`，包括实际summary、采集audit/tape、测量logits、Full失败Tensor及全部监视记录；10份大terminal.pt仍在远端，已用CPU实际重读。没有删除或覆盖原件。

本地`review_saved_summaries.py`／`local_summary_review.log`／`local_review.json`独立核对完整性、监视器和统计；`review_saved_tensors.py`通过远端CPU只读执行，14项结果见`offline_tensor_review.jsonl`，stderr为空；`source_review.json`记录实际源码匹配。`ordinary_detail_review.json`和`prefill_resource_review.json`保留全部36个O的阶段范围、残差及Prefill采样边界。这些复核没有执行新GPU计算，未修改代码或数值策略。

### 21.6 与真实Predictor＋Mature路径的关系（2026-12-18讨论补充）

**Verified：这次没有证明真实路径会受益。** 原P4每层每步的`publish_drop()`把预录决定`copy_`到固定出口；P4_graph把这项供给合并到已有fill。真实`FixedSingleKVzapFrontend`则令`self.drop = self.producer.drop`，融合`_mature`直接写这个出口，不经过P4的预录复制。因此9252次外部复制及其移除效果属于消融供给实现，不是算法原本必须承担、现在已经消除的工作。约110 ms也不是纯CPU等待或新增并行的测量。

真实`_mature`先读W128当前槽的旧score，按阈值产生本次DROP，再把本步Predictor的新score写回同一槽。当前DROP在数学上依赖旧score，不依赖本步新score；但当前融合调用同时承担新score环更新，仍须满足读旧值后覆盖、原owner/Reader/Writer约束及post(t)→U(t+1)。不能把“本次DROP可以由旧状态算出”直接等同于“整个Mature可以免费搬入前面的Graph”。源码依据：`kvpress/research/sparse_kv_producer.py`的`FixedSingleKVzapFrontend.forward_hook`、`sparse_kv_producer_triton.py`的`_mature`和`sparse_kv_predictor_ablation.py`的`publish_drop`。

**Inference：** 本轮的主要研究价值是校正消融解释：原P4剩余差额包含预录供给成本，不能全归因于真实KV管理；即使移除Predictor/Mature仍慢，也不能据此断言Attention节省一定被真实后端抵消。

**Proposed／Unknown：** 可讨论基于真实旧环状态的提前决定准备或更紧凑的提交组织，但保留新score计算与写回后，能否实际减少提交、消费者等待或关键路径费用尚未验证。如果只是拆开原本融合的成熟与环更新，还可能增加工作。本轮未实现或授权该在线候选，不替换真实fixed基线，也不追加Trace、模型或性能实验；等待用户与GPT讨论后的决定。

### 21.7 Drive同步与本地归档（2026-12-18）

已将r42完成情况、普通O结果、1%实用界、Full保留数值失败、Prefill波动及真实路径适用边界追加至[系统研究文档第24节](https://docs.google.com/document/d/1V86YGGNZumNaSdBhCiIKNBIppaz1w62b4JV39kpyxWk)和[Phase 2第三十九节](https://docs.google.com/document/d/1RIJrf7Euy8BEAFgSytnM5bE251IRq9Iariz_tFBJiEQ)。两份文档采用版本约束更新并回读，新增段落、标题和原生结果表匹配，原内容保留。

本次归档范围为r42供给诊断代码、相应测试、报告及小型计划/启动/复核摘要；不纳入源码压缩包、大型Tensor、完整请求摘要、编译缓存及大日志。10个待提交的代码/测试文件已与r42执行归档逐字节核对一致，沿用本轮已完成的336项远端检查（含29 CUDA）和既有本地检查凭据；这次同步没有重跑模型、性能实验或测试，也没有修改执行逻辑。大型原件继续按§21.5的位置保留，Git不是完整结果备份。
