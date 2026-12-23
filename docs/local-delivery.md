# 本地交付控制器

交付效率审查、分阶段实施方案、收益预估和故障验收见 [交付链路效率与无人值守改进方案](delivery-efficiency-plan.md)。规划中的未验收能力不能当作已上线能力；以下描述当前代码及启用条件。

用户批准后，将 GitHub 从交付关键路径移除。开发→普通 push 到本机 origin→精确 SHA 隔离 CI→串行 CAS 落地主分支→本地不可变镜像构建→迁移/健康门禁→源站与公网边缘发布。GitHub 仅异步 Git 镜像；其配额、可用性、PR 批准不再决定生产进度。

## 权威与隔离

`~/.local/state/aigcnews-local-delivery/authority.git` 为受保护的本地主仓库。共享 checkout 的 `origin` 指向这里，原 GitHub 地址保存为 `github` remote。原有 dev_session.start、origin/main 基线和 post-commit 非强制 push 继续工作；pre-receive 只接受有创建时归属、同名且快进的 session ref，拒绝直接推 main 和删除。仅安装的控制器可在门禁通过后 CAS 更新 main；候选分支不能更换本次运行的门禁脚本。

CI 使用现有独立 LXD 模板、nested Docker 和 6 CPU / 12 GiB 共享池；不挂生产目录、宿主 Docker socket、私有素材、GitHub 凭据。实际 CPU 与内存到达 90% 时不准入。完整基线检查保留。多个提交先进入持久队列。启用 `integration_enabled` 时，由唯一集成调度器从当前 main 构造固定批次，默认最多四个任务（`integration_batch_size` 可配置 1～8），对最终组合 SHA 执行一次完整 CI。落地前再次核对 main 与所有输入分支，CAS 成功后原子记录各任务落地和 validated_main。未启用时保留逐任务验证路径。

`queue.sqlite` 保存每个 branch+SHA 的单独交付，`runs/<id>/ci.json` 是精确 SHA 回执，日志同目录。CI、landing、release、mirror 分别有进程锁。失败、控制器中断、回执缺失均不放行；失败发布不自动无限重试。refs 差异扫描补偿 post-receive 进程故障，不自动收编未提交或未推送的改动。

部署仅选择最新已验证 local main，已开始候选不中断。复用 `deploy_production.py` 的生产主机锁、digest、迁移、探针和所有权回滚，复用固定私有 Godot 制品及前端黑边契约，复用 PR75 的公网边缘制品发布。GitHub 同步失败存为 pending；只能普通快进推送，遇外部远端分叉必须报告，不强推覆盖。

Stop hook 本地模式优先核对 localDeliveryState 的可靠交接回执，终态可读取真实生产状态，不再调用 GitHub API。`release=delivered` 包含源站与边缘发布成功。旧会话在合入新本地 main 后获得新 hook；既有 AO 显式归属继续使用，未知归属不猜测唤醒。

## 切换步骤与恢复

1. 先记录远端、工作树、运行中 job、部署锁、生产状态，创建仓库外备份；保持原流程运行到安全边界。
2. 将确认的最新 GitHub main 初始化为本地主 main。复制受审控制器到 `~/.local/lib/aigcnews-local-delivery/`，安装 hooks、用户级服务和受保护配置，尚不启用。
3. 使用本地隔离 CI 验证主线和本次控制器，保留全部实测结果。确认没有活动 GitHub worker/发布后禁用旧交付 workflows，停用旧调度/反馈与生产 runner；保留 AO 与共享池。
4. 将 origin 改为本机权威，设置 `aigcnews.localDeliveryState`，依次启用 CI/release/mirror/notify 服务，登记最新主线和本任务提交。
5. 以生产 active SHA、edge-state 和公开端点验收；看板读取本地状态，保留 GitHub 历史但不远程轮询。

切回旧体系必须先排空并停用本地控制器，再对齐两个 main（仅快进），恢复 origin 和旧工作流。两种体系不得同时获得合并/部署写权限。切换中断时保留已部署版本，不删锁、不清数据库、不强推。

配置必须是仓库外可信 JSON，包含 bare/repository/state/production/runtime/github_url、私有制品固定 ID/hash、AO 注册表位置和 local_ci 所需共享池/模板参数。不把生产配置或私有制品提交进仓库。

## 开发任务的停止边界

本地影响面验证通过后，Agent 自动提交并推送。精确 SHA 入队、创建时归属一致、通知控制器在最近 120 秒核实唤醒通道后，Stop hook 允许结束；不等待 CI、合并或发布完成，不把已交接表述为已上线。任务成功定向唤醒原归属任务，仅用一句中文确认上线后结束，不运行工具或重复交付，失败才唤醒，修复提交再次交接。推送失败、归属未知、通道未就绪或已有待修复失败均不能冒充交接成功。已上线的生产证据仍可作为终态放行依据。基础设施修复的显式全链路验收要求保持。

通知服务通过 `notifier_python` 指定包含 `websockets==15.0.1` 的独立 Python 环境。可信配置中的 `handoff_enabled=true` 启用只读通道检查，`desktop_wakeup=true` 允许没有 AO handoff 的任务使用创建时精确 Codex thread ID；存在 AO 绑定时绝不跨通道回退。新 AO 任务在 dev_session.start 时核对 provider thread ID 并自动激活自己的绑定。旧任务不能靠标题猜测绑定。发送超时保存 unconfirmed，不盲目重发；成功等待原任务空闲后通过 turn/start 启动一次确认回合。发布失败只通知精确 release SHA 对应的承接任务。

Claude Code 任务同样经 `dev_session.py start` 创建会话：没有 `CODEX_THREAD_ID` 时使用 `CLAUDE_CODE_SESSION_ID`，归属记为 `claude:<uuid>`，凭据 schema 为 `aigcnews.delivery-owner.v2` 并带 `provider=claude`；Codex 凭据仍是 v1，格式不变。两个变量同时存在（互相从父进程继承）时拒绝创建，不猜测归属；Claude 归属不能绑定 AO。Claude 任务与 Codex 任务同样经 pre-receive、精确 SHA CI、CAS 落地和发布，但目前没有唤醒通道：通道检查记 `no_wakeup_route`，失败与成功都不向任何 Codex thread 发送，只在看板可见，由 Claude 任务自行核对队列状态。v2 凭据保留 `thread_id` 字段，未升级的控制器仍能入队，其只认 v1 的唤醒与成功通知路径按无归属跳过。

## UI 素材入库后自动发布

发布器除已验证的 main SHA 外，也比较生产素材 `catalog.json` 的 SHA-256 与当前已上线内容。每日刷新器通过原有许可、渲染和目录校验并原子写入后，发布器在下一轮（通常约 10 秒）自动受理；无需等待代码提交。构建与源站/边缘同步仍需时间。同一内容不重复发布；旧回执缺少目录摘要时从不可变前端镜像读取并缓存基线，不把磁盘待发布目录当作线上版本。

构建在刷新器共用的 `build-release.lock` 内固定目录版本，镜像复用身份包含目录摘要；生产回执和 `.release.env` 保存同一摘要。同一代码 SHA 下可以发布新的素材镜像，仍保留迁移、健康、回滚和全部边缘校验。后端的 Compose 标签随目录摘要变化，确保复用后端镜像时也重新打开原子替换的目录文件挂载。边缘重试继续完成已切换版本，再处理期间到达的新素材；失败不无限重放。

## 下载恢复与预验证复用

长检查通过 LXD recorded-output task API 启动一次，控制器用短请求读取同一个 operation 的退出码和日志。
状态或日志读取遇到暂时断连时，每次读取最多尝试三次，仍受原检查总时限限制；不重放测试、迁移或无法确认是否成功提交的执行请求。
operation、实例、日志归属或退出码缺失时拒绝通过，并按原 run ID 清理隔离容器。

执行器对依赖安装、Go tidy/build/vet、前端镜像构建中的明确网络暂态错误（EOF、连接重置、DNS 暂态、502/503/504、网络超时）最多执行三次，总计仍受原 job deadline 限制。断言失败、编译错误、校验和错误、测试、迁移不自动重放。Go 使用 `https://proxy.golang.org|https://goproxy.cn|direct`，竖线允许网络错误切换源，保留校验和验证。

可信执行器支持 `--jobs mcp-go frontend-build` 预验证指定完整检查。预验证回执不是完整交付门禁；正式 CI 仍必须产生五项成功且清理完成的精确 SHA 回执。成功检查可按输入指纹复用，保留原 SHA/run ID，最长一小时且复用不续期。后端和 PostgreSQL 检查仍绑定完整 Git tree；Go、Compose 和前端检查仅排除 `backend/app/` 与顶层 `backend/tests/test_*.py`，共享 parity 语料、fixtures、依赖、配置和其他路径全部保留。工作流/控制覆盖、执行器或可信环境变化一律失效。失败或未完成清理不缓存。

复用默认关闭，管理员必须在可信配置中设置 `verification_environment_digest`（64 位十六进制），指向已验证固定的 runner 模板/工具链环境；环境升级必须更换该值。普通宿主上的任意 pytest/npm 输出、Agent 自述测试通过均不能作为跳过 CI 的凭据。本地零散快速测试尚不等同于该隔离预验证入口。

本地发布在三个镜像构建并校验 digest 后保存 `verified-images.json`。同一源码 SHA、私有制品配置及发布脚本一致的再次执行，会先确认三个不可变镜像仍存在，再直接进入原有部署/健康门禁；不重复构建，也不重新运行 CI。该检查点不代表已部署，不绕过发布锁、生产状态、迁移或健康检查。

后端镜像默认通过中科大 PyPI 镜像下载依赖，使用固定版本的 uv，串行下载 1 个包，HTTP 读取超时 30 秒、重试 3 次。构建从 `backend/requirements.lock` 的固定版本和索引摘要生成临时哈希清单，并以 `--require-hashes` 安装，保留 TLS 与包完整性校验；安装后移除 uv 和临时清单。下载工具使用独立的 `aigcnews-uv-bootstrap` 缓存和构建层，避免长时间占用旧后端构建的 pip 缓存锁。

`aigcnews-wheels` 缓存可导入 CI 依赖模板的 `/opt/aigcnews-dependencies/wheels` 文件，安装时只读挂载。先筛选版本及平台匹配的 wheel，保留原始哈希清单，离线校验安装；随后按完整清单安装剩余依赖。缓存版本过旧、平台不匹配或只有源码包时回到索引安装，缓存内容损坏则失败，不替换期望摘要。缓存由 BuildKit 持久保存。受控网络可通过 `--build-arg PIP_INDEX_URL=https://.../simple` 指定单一索引。

本机存在 TUN，清除 HTTP 代理并不能保证直连。专用 Mihomo 实例允许 `mirrors.ustc.edu.cn` 及其缓存未命中时重定向的 `mirrors.tuna.tsinghua.edu.cn`，通过 direct 节点的 `interface-name: enp3s0` 绑定实测物理网卡；其他目的地拒绝。配置见 `deploy/dependency-egress/config.yaml`，用户服务见 `deploy/systemd/aigcnews-dependency-egress.service`。仅监听 Docker bridge 的 `172.17.0.1:17901`，不改应用出站代理。节点参数依据 [Mihomo direct 文档](https://wiki.metacubex.one/en/config/proxies/direct/)，缓存未命中行为见 [USTC PyPI 帮助](https://mirrors.ustc.edu.cn/help/pypi.html)。

安装前核对主机网卡及 bridge 地址，并备份已有可信配置。将上述文件分别复制到 `~/.config/aigcnews-dependency-egress/config.yaml` 和 `~/.config/systemd/user/`，运行 `mihomo -t -d ~/.config/aigcnews-dependency-egress` 后执行 `systemctl --user daemon-reload` 与 `systemctl --user enable --now aigcnews-dependency-egress.service`。发布角色的仓库外可信 JSON 固定：

```json
{
  "backend_pip_index_url": "https://mirrors.ustc.edu.cn/pypi/simple",
  "backend_build_proxy": "http://172.17.0.1:17901"
}
```

控制器只向后端镜像传入这些构建参数，代理不进入镜像环境。默认单并发避免镜像 429；保留 uv、pip 和 wheel 缓存。新控制器按不可变 bundle 流程安装，等当前发布排空后切换发布服务。验收须从 Docker bridge 经该端口完整下载固定 wheel 并核对 SHA-256，再完成带哈希校验的后端镜像构建；同时验证其他目的地被拒绝、镜像不包含代理环境。回退时恢复备份的发布配置和服务 bundle，再停用专用代理，不能修改活动 bundle 或绕过发布门禁。

2026-10-30 起 Docker bridge 转发流量访问外网 TLS 全部超时，而 BuildKit 缓存清理后 mcp-go 的 `go mod download`、前端 `npm ci` 与 Alpine `apk add` 层需要重新下载。专用实例因此追加：`goproxy.cn`、`registry.npmjs.org` 走同一 enp3s0 直连节点；`dl-cdn.alpinelinux.org` 走宿主 SSH SOCKS（`127.0.0.1:11081`，与 CI 协调出口同一上游）；`proxy.golang.org` 仍被拒绝，使 `GOPROXY` 立即回落到 goproxy.cn。控制器仍只向后端镜像传入代理参数；mcp/前端镜像的依赖层由运维经该端口预热 BuildKit 缓存（代理构建参数不进入缓存键），正式发布命中缓存。回退：恢复 `~/.config/aigcnews-dependency-egress/config.yaml.before-release-deps-20261030` 并重启 `aigcnews-dependency-egress.service`。

### 提交前快速验证

暂存本次工作后运行安装后的 `local_preflight.py --repository "$PWD" --jobs frontend-build`（也支持 `backend-tests`、`mcp-go`）。入口对暂存 tree 创建不移动分支的验证对象，随后调用可信隔离执行器。前端单测/lint/typecheck、后端 lint、Go vet/test 可按步骤复用；准备依赖、生成测试夹具及生产构建仍执行。代码、测试、依赖或控制配置变化全部失效，partial preflight 永远不能作为完整 CI 回执。零散 pytest 文件子集尚不覆盖完整后端套件，不能据此跳过该套件。

可信配置可使用 `template_snapshot` 固定停止状态的 LXD 模板快照；执行器读取该快照的实时元数据生成环境指纹，克隆同一快照。快照替换会使回执失效。预验证和正式 CI 必须共用这份配置。

发布保存 build/deploy/edge 阶段回执，最多三次尝试；build/edge 的明确暂时性网络失败按 30/60 秒退避重试当前固定候选。控制器重启只恢复无未完成生产切换的安全阶段；deploy 阶段中断、迁移和健康检查失败不盲目重放。旧版部署前 worktree 环境错误的有证据恢复仍保留。每次保留先前回执和日志。

设置 `git config aigcnews.preflightReuse true` 后，前端提交钩子自动改用安装后的隔离预验证入口，替代宿主快速类型检查/related 测试；正式 CI 执行未覆盖步骤，并明确记录 `reused_from`。后端文件子集测试不冒充全量覆盖。

## 成功通知

执行归属仍绑定创建 worktree 的 Agent。成功通知接收者沿平台 `threadSource=subagent` 的 `parentThreadId` 逐级解析到主任务；不使用任务标题、普通 fork 或 sessionId 猜测。父关系缺失、循环或接收者拒绝直接输入时不发送，主任务忙时等待空闲。回执保留执行 owner、recipient、完整 owner_chain 与 turn ID。

发送异常记录异常类型和阶段；`unconfirmed` / 遗留 `dispatching` 可通过原接收者持久历史中的精确交付标识和回合 ID 核对为 accepted。没有正面证据绝不自动重发，也不把历史静默 assistant 消息当作 Agent 已被唤醒。旧版发往不可接收输入的子 Agent 的记录应保留审计，再对经核验的主任务单次补发。

### 启动锁准入重试

尚未获得启动锁的检查在原 `queue_timeout` 总预算内最多尝试三次，
间隔退避并记录 `admission_attempt`、`admission_history`、`retry_at`。
只重试该检查的准入，不重新执行同一候选已经完成的其他检查。
一旦进入容器启动路径，超时不在此自动重放；必须保留清理和失败回执。
总预算耗尽仍会失败并通知原任务，不能保证资源不足时永不超时。

可信配置 `success_notifications=true` 和 `success_notifications_since`（UTC ISO 时间）开启启用时间之后的成功消息。通知仅接受控制器已标记 `delivered` 的任务，并核对创建时归属记录；使用 `turn/start` 向原任务 Agent 发送成功回调，不新建任务；原任务忙时等待空闲。Agent 仅用一句中文确认上线，不运行工具或重复交付。每个交付 ID + SHA 仅一次，发送前持久化意图，超时标记 unconfirmed，禁止盲目重发。回执存于 `success_notifications` 表和 `success-notification:<id>` 元数据。不为启用前所有历史任务批量补发。回执记录真实 turn ID；accepted 仅表示确认回合已启动，不表示 Agent 已完成回复。旧版已发送的静默通知不自动批量重放。

### 临时执行器启动延迟

启动锁仅覆盖资源准入、容器创建配置、启动和 cgroup 归属检查。
容器内工具链检查、隔离清理与 Docker 就绪等待在释放启动锁后进行；
这些动作不访问其他工作树或执行器。资源池的 6 CPU / 12 GiB 上限、
90% 准入门槛以及启动中容器预算仍然生效。容器配置使用一次批量调用。

创建 Python 虚拟环境前，执行器等待容器的 `systemd-tmpfiles-setup.service`
完成，避免启动清理删除 ensurepip 正在读取的 `/tmp` 安装包。该等待仍在原有
命令超时内；清理失败或超时会阻止环境就绪，保留失败回执，不重放测试。

检查回执中的 `admission_acquired_at`、`launched_at`、`initialized_at`
分别定位排队、启动和初始化耗时，避免将全部等待误算为测试耗时。

## 固定候选、批量集成与缓存

- 发布器空闲时选择最新已验证 main；一旦选定 A，即使 B、C 合入也继续完成 A。A 完成后立即检查下一轮，选择包含 A/B/C 的最新已验证主线。不设置人为攒批窗口；空闲轮询仍有最多约 10 秒调度延迟。
- 集成期间到达的新任务属于下一批。批内失败先拆成单任务定位，不让同一失败组合无限重跑；冲突回归原任务，成功检查绝不转移给未经验证的组合。
- `integrations/<id>/ci.json` 证明的是组合 SHA，任务快照另含 `verification_sha` 与 `integration_batch`。看板必须同时核对原任务是组合提交的祖先，不能伪造原 SHA 的 CI 回执。Git 已 CAS、数据库未落账的中断，只在精确完整 CI 回执可核验时恢复记账。
- 源站已经是固定候选时，重试只进入 edge。每个已成功边缘站点仍需核对远端当前版本、制品摘要及 smoke，确认后才能跳过；源站与全部配置站点回执一致才标记 delivered。
- `prepare_dependency_seed.py` 在隔离克隆中预热已合入主线的锁文件依赖，产出停止状态模板快照；正式任务各自克隆并写私有缓存，不共享候选可写依赖目录。模板更新须验证后切换配置，不能修改运行中的 runner。
- Go/npm/pip 下载缓存落在 `/opt/aigcnews-dependencies`；生产 Docker 使用各自持久 BuildKit cache mount，生产前端宿主安装使用 state 下 npm 缓存。锁文件或平台变化仍需下载新增内容；缓存不是取消安装、编译、校验或测试。
- `install_controller_version.py` 按文件摘要建立版本目录，并拒绝复用被修改的目录。运行控制器不能在原目录覆盖升级：先备份可信配置与队列，等待旧执行收尾，再修改 runtime、systemd ExecStart 并重启；回退同样需先确认没有旧执行者和未完成生产切换。
- 小改动默认复用输入未变的生产镜像。指纹覆盖实际暂存的组件源码、私有素材字节和权限、共享构建/部署文件、可信配置及 Docker/Buildx 版本；只接受本机仍存在的不可变 digest，缓存最长七天且命中不续期。Go 根构建上下文必须保持仅包含 `mcp-go/`，扩大上下文时自动停用其复用。前端命中时复用已通过的私有前端验证，避免重复 npm 安装和构建；新发布另加当前 SHA 标签，维持回滚保留规则。
- 后端更新携带相同前端 digest 时，公网发布逐站复核远端 release ID、制品清单和健康检查，通过后只更新当前源码归属，不重复上传；不一致时正常发布。首次冷缓存、共享输入变化或证据缺失仍执行相应完整步骤。权限测试、迁移、源站健康检查及失败回滚不变。

现阶段没有宣称完成组件级测试复用、CI 生产制品统一晋升、逐服务镜像检查点、所有中断的自动恢复或永久无人干预。保留失败可见和定向归属唤醒，不用自动重试掩盖真实代码错误。

## 发布故障恢复路径

源站已为精确候选、仅边缘传输失败时，回退到“发布故障修复”，
保留 CI、合并和源站成功证据。失败仍通知原任务，但不要求制造空提交。
控制器只读执行原配置的非制品 smoke 检查，连续两次（间隔至少60秒）通过后，
将同一候选交回边缘发布。实际发布仍校验完整制品、持有发布锁并执行回滚保护。
探测失败每5分钟再检查，最多24次；同一 SHA 最多恢复发布两次。
预算耗尽标记“需要修复”，不无限重复唤醒和发布。更新 main、源站切换、
未完成切换或不可重试的错误都不能进入这条恢复路径。
需要修改代码或受版本管理的配置时才回到开发验证流程。

For an exhausted, pre-deploy MCP Go dependency-fetch failure, the installed versioned controller provides an explicit operator-only recovery: drain and stop only the idle release controller, then invoke its trusted `local_delivery.py retry-mcp-build --sha <full validated main SHA>` and resume the release controller. It accepts exactly one additional attempt per SHA, requires the full five-gate CI receipt for current main and a failed build-stage receipt, rejects checksum/security failures and any origin switch, and independently reruns the exact locked Go dependency check offline in the default builder before atomically queuing a retry. It never deploys directly or changes the retry budget for other failures; a newer validated main supersedes an unstarted recovery. If the probe fails, do not retry production or edit the queue. For a corresponding exhausted frontend npm dependency build, use the installed controller command `retry-frontend-build --sha <full validated main SHA>`. It independently runs the pinned Node image and exact package-lock with npm ci offline, preserving package integrity and lifecycle scripts. The single additional recovery attempt budget is shared by both components; it never recovers a compile failure or integrity error.


## GitHub 代码与 PR 留档（不运行 Actions）

mirror 控制器仅在 `release=delivered`，且生产 active SHA、frontend digest 与所有公网边缘回执一致后写入 GitHub。仓库级 Actions 必须关闭；每次 Git push 和创建 PR 前再次检查，配置被重新开启时同步失败并保留 pending，不影响本地 CI/发布。不依赖提交消息中的 skip-ci，不调用 Actions 或 GitHub 合并 API。

每个已上线任务的精确源码 SHA 使用不可变 `archive/task-<id>-<sha>` 分支创建 PR，随后普通快进推送已上线版本到目标基线，让 GitHub 识别为已合并。尚未上线的主分支或任务分支不再被镜像。已同步过的历史任务无法再针对 main 创建有差异的 PR，改用 `archive/base-<id>-<sha>` 独立留档基线；PR 正文明确注明历史补档，不回退 main，也不制造空提交。

队列保存任务 PR 编号，metadata 的 `github_archive:<id>` 保存 URL、源码/上线 SHA 和合并回执。请求超时后先按确定的 head/base 查询恢复，不能重复建 PR；每轮最多补档五项，失败保留 pending。GitHub main 分叉或领先当前上线版本时拒绝写入，不强推。

可信配置 `github_archive_token_file` 指向控制器用户拥有、无组/其他用户权限的纯 token 文件。凭据需要本仓库 Contents、Pull requests 写权限及 Actions 设置读取权限；仓库级 Actions 的关闭通过管理员配置完成。凭据不进入仓库、命令行或日志。镜像角色可单独切换到经验证的不可变控制器版本，不重启 CI 和生产发布角色。
