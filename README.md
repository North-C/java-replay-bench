# Java 单实例轨迹回放

用 SQL Server JDBC #1838 和 OpenRefine #6161 的编码任务，测量同一台 Linux 服务器上裸机执行和 CubeSandbox 命令调用耗时。轨迹包含检索源码、修改、编译和生成补丁，共 56 和 49 个计时步骤。没有常驻服务，也无需连接模型。

仓库只保存运行器、轨迹、依赖配置与校验值。应用源码、JDK、Maven 和本地依赖仓库由 `prepare.sh` 根据 [images.lock](images.lock) 中的架构和镜像摘要下载，不进入 Git。准备阶段需要网络，正式回放禁止访问外网。

**完整操作步骤见[复现操作指南](docs/reproduction-guide.zh-CN.md)**（[PDF](docs/reproduction-guide.zh-CN.pdf)），包括主机检查、依赖准备、裸机与单沙箱回放、验收和排错。实测结果见[鲲鹏 950 与 EPYC 9654 对比报告](https://github.com/North-C/materials/blob/main/ai_sandbox/cubesandbox/perf/reports/java-replay-offline-kunpeng950-epyc9654-20261224/README.md)。

## 先核对环境

使用隔离的 Linux 测试机。实测环境为 openEuler 24.03 LTS SP3、Python 3.11.6、Bash 5.2、Git 2.43、glibc 2.38，架构支持 x86_64 和 aarch64。需要可写的 **cgroup v1 memory** 控制器、独立网络命名空间、GNU coreutils、procps、util-linux。默认 CPU 32、34 必须在线，位于同一插槽和 NUMA 节点、不同物理核，共享 L3。UID 50762 必须空闲。纯 cgroup v2 系统不能直接使用本入口。

```bash
uname -m
lscpu -e=CPU,CORE,SOCKET,NODE,ONLINE | awk 'NR==1 || $1==32 || $1==34'
for n in 32 34; do
  cat /sys/devices/system/cpu/cpu$n/topology/thread_siblings_list
  cat /sys/devices/system/cpu/cpu$n/cache/index3/shared_cpu_list
  cat /sys/devices/system/cpu/cpu$n/cpufreq/{scaling_governor,scaling_cur_freq}
done
cat /sys/devices/system/cpu/cpufreq/boost
cat /sys/kernel/mm/transparent_hugepage/enabled
grep -E 'MemTotal|SwapTotal|HugePages_Total' /proc/meminfo
test -f /sys/fs/cgroup/memory/memory.limit_in_bytes
uptime
```

保存以上输出和文件系统、内核版本、CPU 调速、睿频及其他负载情况。同机对照要保持配置一致。使用独立空闲节点，不要在共享机器上全局修改频率、清缓存或停用其他服务。只运行审阅过的代码。轨迹会执行 Shell 和构建工具，请勿直接用 root 执行轨迹中的命令。

## 裸机运行

在普通用户可写且其他用户只能读和遍历的独立目录中准备。路径只用字母、数字、短横线、下划线及点号。Docker 只用于从指定平台的镜像复制文件，准备脚本不会启动容器。先检查脚本，再用 sudo 执行资源隔离入口。

```bash
set -eu
work=/opt/java-replay-bench
test ! -e "$work" && test ! -L "$work" || exit 1
sudo install -d -m 755 -o "$(id -u)" -g "$(id -g)" "$work"
git clone https://github.com/North-C/java-replay-bench.git "$work"
cd "$work"
sha256sum -c workload.sha256
bash prepare.sh
sudo bash run.sh --smoke
saved=$(mktemp -d ./smoke.XXXXXXXX)
mv results "$saved/"
sudo bash run.sh
wc -l results/{runs,steps}.csv
```

默认入口固定 2 个逻辑 CPU、4 GiB 上限和单实例执行。通过 `setpriv` 降权后进入回放，使用每次新建的源码和依赖副本，不清空宿主文件页缓存。已有 `inputs/` 或 `results/` 时先检查并归档，脚本拒绝覆盖。预热每个项目 1 次，随后交替正式执行 5 次。正式运行成功时两个 CSV 含表头分别为 13 和 631 行。首次冒烟只检查两个项目各 1 次。

如已单独取得原始离线包，使用其中的 `downloads/`，以 `bash prepare.sh --offline` 代替在线准备，需要 GNU tar 和 zstd。离线包内容由 [SHA256SUMS](SHA256SUMS) 固定，仓库不托管这些文件。不要把来源不明的二进制包放入工作区。

## 一致性和读数

- [settings.xml](settings.xml) 在准备好依赖后启用 Maven 离线解析。此开关不会下载缺失依赖。两种方式均检查项目文件、Maven 3.9.16 和缓存内容。JDBC 使用毕昇 JDK 17.0.19+13，Maven 使用 21.0.11+13。OpenRefine 使用 21.0.11+13。JAR 数量分别为 215、433。
- [expected.json](expected.json) 锁定轨迹、逐步非零退出、管道退出状态和补丁。保留原始尝试中的失败，Maven 管道必须为 `0 0`。JDBC 的 25、28、31、54 步必须成功。OpenRefine 第 43 步失败，第 44 步修正后成功。为保持浅克隆和完整仓库的补丁标识一致，准备脚本分别将两个副本的 Git 对象缩写长度设为 8 和 9。
- 只取 `run=1…5`，按项目计算 `command_s` 的中位数和样本标准差。计入 Shell 启动、命令执行、输出收集，不计模拟等待、环境恢复与沙箱生命周期。Maven 耗时按每次回放中 `kind=Maven` 的 `seconds` 求和后再取中位数。
- 复现以工作量和校验结果为准。后台负载、CPU 调度、不同 Shell 和系统库都会影响时间，不能把时间差直接解释为虚拟化开销。

## 可选的单沙箱对照

需在同机完成正式裸机运行。安装 CubeSandbox Python SDK 0.7.3、httpx 0.28.1 和 requests 2.34.2。使用单节点平台，本机 CubeAPI 端口 3000、节点查询端口 3010，模板规格固定为 2 vCPU、4 GiB，工作目录 /testbed。依据 images.lock 分别创建模板，核实两个项目的模板 ID，不要使用镜像标签代替模板 ID。建议在独立虚拟环境中执行。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install cubesandbox==0.7.3 httpx==0.28.1 requests==2.34.2
.venv/bin/python -uB sandbox.py "${JDBC_TEMPLATE:?}" "${REFINE_TEMPLATE:?}"
```

使用当前机器的两个已就绪模板。脚本在创建前检查已有实例，仅销毁自己创建的沙箱。SDK 计时包含命令请求和输出返回。输出为 `sandbox-results/`，其中 `create_s` 和 `kill_s` 单列。若出现并发干扰、管道状态差异、超时或补丁变化，应先核查原因。

## 来源

执行步骤来自 SWE-rebench 配对轨迹中 Microsoft JDBC Driver for SQL Server [7ffc2f0](https://github.com/microsoft/mssql-jdbc/tree/7ffc2f0b5c7b88269c7603f5e3faeb1470fd44ea) 与 OpenRefine [307d8bf](https://github.com/OpenRefine/OpenRefine/tree/307d8bf9147c1fb41b8013efb5fe14d9cb490277) 对应用例。公开 JSON 只保留命令与延迟字段，原始文件与公开文件的 SHA-256 分开记录。各上游软件及数据适用各自许可。不要向仓库提交凭据、依赖缓存、构建输出或完整运行日志。
