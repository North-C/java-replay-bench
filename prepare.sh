#!/usr/bin/env bash
# Run as a regular user in a new checkout. No build commands run in this step.
set -euo pipefail
cd "$(dirname "$0")"
[[ $# == 0 || ( $# == 1 && $1 == --offline ) ]] || { echo 'Usage: bash prepare.sh [--offline]' >&2; exit 2; }
[[ $(uname) == Linux ]] || { echo 'Use Linux' >&2; exit 2; }
case "$(uname -m)" in
  aarch64) platform=aarch64 ;;
  x86_64)  platform=x64 ;;
  *) echo 'Supported: Linux aarch64 or x86_64' >&2; exit 2 ;;
esac
[[ ! -e inputs && ! -L inputs ]] || { echo 'inputs already exists; use a fresh checkout' >&2; exit 2; }
work=$(mktemp -d ./.inputs.XXXXXXXX)
cid=''
cleanup() {
  if [[ -n $cid ]]; then docker rm -v "$cid" >/dev/null; fi
  rm -r -- "$work"
}
trap cleanup EXIT
mkdir "$work/inputs"
if [[ $# == 0 ]]; then
  command -v docker >/dev/null || { echo "Docker is required for online preparation" >&2; exit 2; }
  for k in mssql refine; do
    if [[ $k == mssql ]]; then project=mssql-jdbc; else project=OpenRefine; fi
    image=$(awk -v a="$(uname -m)" -v k="$k" '$1==a && $2==k {print $3}' images.lock)
    [[ "$image" =~ @sha256:[0-9a-f]{64}$ ]] || exit 2
    docker pull "$image"
    cid=$(docker create --network none "$image" /bin/true)
    dst="$work/inputs/$k"
    mkdir -p "$dst/usr/share" "$dst/opt/java"
    docker cp "$cid:/$project" "$dst/"
    docker cp "$cid:/root/.m2" "$dst/seed-m2"
    docker cp "$cid:/usr/share/maven" "$dst/usr/share/"
    docker cp "$cid:/opt/java/openjdk" "$dst/opt/java/"
    if [[ $k == mssql ]]; then
      docker cp "$cid:/opt/bisheng-jdk-21" "$dst/opt/"
    fi
    docker rm -v "$cid" >/dev/null
    cid=''
  done
else
  for file in inputs-common.tar.zst "bisheng-jdk-17.0.19-b13-linux-$platform.tar.gz" "bisheng-jdk-21.0.11-b13-linux-$platform.tar.gz"; do
    [[ -f downloads/$file ]] || { echo "Missing downloads/$file" >&2; exit 2; }
    awk -v f="$file" '$2==f {print}' SHA256SUMS | (cd downloads && sha256sum --check -)
  done
  tar --zstd --no-same-owner -xf downloads/inputs-common.tar.zst -C "$work/inputs"
  for spec in '17.0.19 mssql/opt/java/openjdk' '21.0.11 refine/opt/java/openjdk'; do
    read -r v dest <<< "$spec"
    mkdir -p "$work/inputs/$dest"
    tar -xzf "downloads/bisheng-jdk-$v-b13-linux-$platform.tar.gz" --no-same-owner --strip-components=1 -C "$work/inputs/$dest"
  done
  ln -s ../../refine/opt/java/openjdk "$work/inputs/mssql/opt/bisheng-jdk-21"
fi
# Stabilize git diff's abbreviated blob IDs for the shallow offline checkouts.
git -C "$work/inputs/mssql/mssql-jdbc" config --local core.abbrev 8
git -C "$work/inputs/refine/OpenRefine" config --local core.abbrev 9
grep -Fx 'JAVA_RUNTIME_VERSION="17.0.19+13"' "$work/inputs/mssql/opt/java/openjdk/release"
for j in mssql/opt/bisheng-jdk-21 refine/opt/java/openjdk; do
  grep -Fx 'JAVA_RUNTIME_VERSION="21.0.11+13"' "$work/inputs/$j/release"
done
test -x "$work/inputs/mssql/opt/bisheng-jdk-21/bin/java"
lock="$PWD/trees.sha256"
(
 cd "$work/inputs"
 for d in mssql/mssql-jdbc refine/OpenRefine mssql/seed-m2 refine/seed-m2 mssql/usr/share/maven refine/usr/share/maven; do
   (
    cd "$d"
    actual=$(find . -type f ! -path './.git/*' -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | cut -d' ' -f1)
    target=$(awk -v d="$d" '$2==d {print $1}' "$lock")
    [[ $target == "$actual" ]] || { echo "Tree mismatch: $d" >&2; exit 1; }
   )
 done
)
chmod -R a+rX "$work/inputs"
mv "$work/inputs" inputs
echo 'Prepared inputs/'
