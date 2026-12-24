#!/usr/bin/env bash
# Same cgroup v1 layout as the measured openEuler hosts.
set -euo pipefail
cd "$(dirname "$0")"
[[ $EUID == 0 ]] || { echo 'Use sudo bash run.sh' >&2; exit 2; }
[[ $# == 0 || ( $# == 1 && $1 == --smoke ) ]] || { echo 'Usage: sudo bash run.sh [--smoke]' >&2; exit 2; }
[[ "$PWD" =~ ^/[a-zA-Z0-9_./-]+$ && "$PWD" != *'/tmp'* && "$PWD" != *'/testbed'* ]] || { echo 'Use a simple absolute path under /opt or /var/bench without tmp or testbed' >&2; exit 2; }
[[ ! -e results && ! -L results ]] || { echo 'Move previous results or use a fresh checkout' >&2; exit 2; }
[[ -f /sys/fs/cgroup/memory/memory.limit_in_bytes ]] || { echo 'A mounted cgroup v1 memory controller is required' >&2; exit 2; }
if getent passwd 50762 >/dev/null || pgrep -u 50762 >/dev/null; then
  echo 'UID 50762 must be unused' >&2; exit 2
fi
for tool in unshare setpriv taskset git python3; do command -v "$tool" >/dev/null; done
[[ $(cat /sys/devices/system/cpu/cpu32/topology/core_id) != "$(cat /sys/devices/system/cpu/cpu34/topology/core_id)" ]]
[[ $(cat /sys/devices/system/cpu/cpu32/topology/physical_package_id) == "$(cat /sys/devices/system/cpu/cpu34/topology/physical_package_id)" ]]
[[ $(cat /sys/devices/system/cpu/cpu32/cache/index3/shared_cpu_list) == "$(cat /sys/devices/system/cpu/cpu34/cache/index3/shared_cpu_list)" ]] || { echo 'CPUs 32 and 34 should share an L3 cache' >&2; exit 2; }
as_test=(setpriv --reuid=50762 --regid=50762 --clear-groups --no-new-privs env -i PATH=/usr/bin:/bin)
"${as_test[@]}" test -r "$PWD/inputs/mssql/seed-m2/settings.xml" || { echo 'Check prepare.sh and directory traversal for UID 50762' >&2; exit 2; }
sha256sum -c workload.sha256
cg=$(mktemp -d /sys/fs/cgroup/memory/java-replay.XXXXXXXX)
trap 'rmdir "$cg"' EXIT
echo 4294967296 > "$cg/memory.limit_in_bytes"
mkdir -m 700 results
chown 50762:50762 results
(
 echo "$BASHPID" > "$cg/cgroup.procs"
 exec unshare --net taskset -c 32,34 "${as_test[@]}" python3 -uB replay.py "$@"
)
if [[ -n ${SUDO_UID:-} && -n ${SUDO_GID:-} ]]; then
    chown --no-dereference "$SUDO_UID:$SUDO_GID" results results/*.csv results/*.log
fi
