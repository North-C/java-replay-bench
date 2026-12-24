"""Run via run.sh only. Never pass arbitrary code or untrusted trajectories."""
import sys
import csv, hashlib, json, os, shutil, subprocess, time
from pathlib import Path

base = Path(__file__).resolve().parent
checks = json.loads((base/'expected.json').read_text())
out = base / 'results'
if os.geteuid() == 0 or set(os.sched_getaffinity(0)) != {32,34}:
    raise SystemExit("Use an unprivileged account and the specified CPU affinity")
cases = [('mssql', 'microsoft__mssql-jdbc-1838', 'mssql-jdbc', 56, [34], [35,38,39,40,44]),
         ('refine', 'openrefine__openrefine-6161', 'OpenRefine', 49, [41,42], [43,44])]
def sha(b):
    return hashlib.sha256(b).hexdigest()
def cpu():
    return [int(v) for v in Path('/proc/stat').read_text().splitlines()[0].split()[1:9]]
def run(key, name, project, count, mvn, java, rep):
    src=base/'inputs'/key
    raw=(base/'traces'/(name+'.replay.json')).read_bytes()
    expected=checks[key]
    if sha(raw)!=expected['actions_sha256']:
        raise RuntimeError('Unexpected trace digest')
    if (src/'seed-m2/settings.xml').read_bytes() != (base/'settings.xml').read_bytes():
        raise RuntimeError('Maven settings mismatch')
    trace=json.loads(raw)['trajectory']
    assert len(trace)==count+1 and trace[-1]['action'].strip()=='submit'
    root=out/'work'
    root.mkdir()
    tmp=root/'scratch'
    home=root/'home'
    tmp.mkdir()
    home.mkdir()
    for a,b in [(src/project,root/project),(src/'seed-m2',home/'.m2')]:
        subprocess.run(['cp','-RP','--preserve=mode,timestamps',a,b],check=True)
    bed=root/'testbed'
    bed.symlink_to(root/project)
    jdk=src/'opt/java/openjdk'
    mvnjdk=src/'opt/bisheng-jdk-21' if key=='mssql' else jdk
    (home/'.mavenrc').write_text(f'export JAVA_HOME={mvnjdk}\n')
    env=dict(PATH=f'{jdk}/bin:{src}/usr/share/maven/bin:/usr/bin:/bin', HOME=str(home),
             TMPDIR=str(tmp),JAVA_HOME=str(jdk),LANG='C.UTF-8',
             MAVEN_OPTS=f'-Duser.home={home} -Djava.io.tmpdir={tmp}', GIT_CONFIG_NOSYSTEM='1')
    log=out/f'{key}-{rep}.log'
    rows=[]
    cmds=[]
    for i,step in enumerate(trace[:-1],1):
        s=step['action'].replace('/tmp',str(tmp)).replace('/testbed',str(bed))
        if i==1:
            s=s.replace('ln -sfn /'+project+' ',f'ln -sfn {root/project} ')
        if i in mvn+java:
            s+='\nrc=$? stages="${PIPESTATUS[*]}"; echo "STAGES=$stages" >&2; exit "$rc"'
        cmds.append(s)
    before=cpu()
    load=os.getloadavg()[0]
    start=time.perf_counter()
    logs=[]
    for i,s in enumerate(cmds,1):
        t=time.perf_counter()
        r=subprocess.run(['/bin/bash','-l','-c',s],cwd=bed,env=env,stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=300)
        elapsed=time.perf_counter()-t
        stderr=r.stderr.decode(errors='replace')
        stages=stderr.split('STAGES=')[-1].strip() if 'STAGES=' in stderr else ''
        kind='Maven' if i in mvn else 'Java' if i in java else 'other'
        logs.append(f'\n### {i} rc={r.returncode} {elapsed:.4f}\n'+r.stdout.decode(errors='replace')+stderr)
        rows.append([key,rep,i,kind,round(elapsed,7),r.returncode,stages,len(r.stdout),len(r.stderr)])
    wall=time.perf_counter()-start
    delta=[a-b for a,b in zip(cpu(),before)]
    busy=100*(1-sum(delta[3:5])/sum(delta))
    log.write_text(''.join(logs))
    patch=(bed/'patch.txt').read_bytes()
    classes=list(bed.rglob('target/classes/**/*.class'))
    if ({str(x[2]):x[5] for x in rows if x[5]}!=expected['nonzero'] or
        {str(x[2]):x[6] for x in rows if x[6]}!=expected['pipelines'] or
        sha(patch)!=expected['patch_sha256'] or not classes):
        raise RuntimeError(f'check {log}: patch={len(patch)} classes={len(classes)}')
    total=sum(r[4] for r in rows)
    print(key,rep,round(total,3),'s',len(classes),'classes',len(patch),'bytes',
          [(r[2],r[5],r[6]) for r in rows if r[5] or r[6]], flush=True)
    with (out/'steps.csv').open('a') as f:
        csv.writer(f).writerows(rows)
    with (out/'runs.csv').open('a') as f:
        csv.writer(f).writerow([key,rep,count,round(total,6),round(wall,6),
            round(sum(s['delay_time'] for s in trace[:-1]),5),len(classes),sha(patch),sha(raw),
            load,round(busy,3),Path('/sys/devices/system/cpu/cpu32/cpufreq/scaling_cur_freq').read_text().strip()])
    shutil.rmtree(root)

(out/'steps.csv').open('x').write('case,run,step,kind,seconds,exit_code,pipeline_codes,stdout_bytes,stderr_bytes\n')
(out/'runs.csv').open('x').write('case,run,steps,command_s,wall_s,excluded_delay_s,class_files,patch_sha256,trace_sha256,load1,host_busy_pct,cpu32_khz\n')
for rep in range(1 if sys.argv[1:]==['--smoke'] else 6):
    for case in cases:
        run(*case,rep)
print('PASS: exit codes, Maven pipelines and patches verified')
