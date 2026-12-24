"""Optional SDK comparison. Run from the project root after run.sh."""
import csv, hashlib, json, os, sys, time, urllib.request
from pathlib import Path
from cubesandbox import Sandbox, Config

base=Path(__file__).resolve().parent
out=base/'sandbox-results'
if not (base/'results').is_dir(): raise SystemExit('Run the native benchmark first')
api=os.environ.get('CUBE_API_URL', 'http://127.0.0.1:3000').rstrip('/')
def get(path):
    with urllib.request.urlopen(path,timeout=10) as f:
        return json.load(f)
def cpu():
    return list(map(int,Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
def live():
    return {x['sandboxID'] for x in get(api+'/sandboxes')}
def ensure_released(own):
    for _ in range(30):
        current=live()
        if own not in current:
            return len(current)
        time.sleep(1)
    raise RuntimeError('Sandbox cleanup incomplete')
node,=get('http://127.0.0.1:3010/internal/v1/nodes')
cfg=Config(api_url=api,proxy_node_ip=node['IP'],timeout=900)
cases=[('mssql','microsoft__mssql-jdbc-1838',56,[34],[35,38,39,40,44]),
       ('refine','openrefine__openrefine-6161',49,[41,42],[43,44])]
with (base/'results/runs.csv').open() as f:
    refs=list(csv.DictReader(f))
    if len(refs)!=12: raise SystemExit('A full native run is required')
    reference={r['case']:r for r in refs}
with (base/'results/steps.csv').open() as f:
    codes={(r['case'],int(r['step'])):(int(r['exit_code']),r['pipeline_codes']) for r in csv.DictReader(f)}
def trial(key,name,n,maven,java,template,rep):
    trace=(base/'traces'/(name+'.replay.json')).read_bytes()
    ref=reference[key]
    expected=json.loads((base/'expected.json').read_text())[key]
    if hashlib.sha256(trace).hexdigest()!=ref['trace_sha256'] or ref['trace_sha256']!=expected['actions_sha256']:
        raise RuntimeError('Trace digest mismatch')
    steps=json.loads(trace)['trajectory']
    assert len(steps)==n+1 and steps[-1]['action'].strip()=='submit'
    cmds=[]
    for i,s in enumerate(steps[:-1],1):
        cmd=s['action']
        if i in maven+java:
            cmd+='\nrc=$? stages="${PIPESTATUS[*]}"; echo "STAGES=$stages" >&2; exit "$rc"'
        cmds.append(cmd)
    others=live()
    if others: raise RuntimeError('Host is busy. No existing sandbox will be deleted.')
    t=time.perf_counter()
    sb=Sandbox.create(template=template,config=cfg,allow_internet_access=False,timeout=900)
    create=time.perf_counter()-t
    rows=[]
    log=[]
    try:
        print('start',key,rep,sb.sandbox_id,flush=True)
        own=sb.sandbox_id
        if own not in live():
            raise RuntimeError('Sandbox not listed')
        prep=sb.commands.run("sha256sum /root/.m2/settings.xml && python3 --version",user="root",timeout=30)
        if prep.exit_code or prep.stdout.split()[0]!=hashlib.sha256((base/'settings.xml').read_bytes()).hexdigest():
            raise RuntimeError('settings check failed: '+prep.stderr)
        print('settings OK',key,rep,prep.stdout.splitlines()[-1],flush=True)
        before=cpu()
        load=os.getloadavg()[0]
        start=time.perf_counter()
        for i,cmd in enumerate(cmds,1):
            t=time.perf_counter()
            r=sb.commands.run(cmd,user='root',cwd='/testbed',timeout=300)
            dt=time.perf_counter()-t
            err=r.stderr or ''
            std=r.stdout or ''
            stages=err.split('STAGES=')[-1].strip() if 'STAGES=' in err else ''
            kind='Maven' if i in maven else 'Java' if i in java else 'other'
            log.append(f'\n### {i} rc={r.exit_code} {dt:.4f}\n'+std+err)
            rows.append([key,rep,i,kind,round(dt,7),r.exit_code,stages,len(std.encode()),len(err.encode())])
        wall=time.perf_counter()-start
        delta=[a-b for a,b in zip(cpu(),before)]
        busy=100*(1-sum(delta[3:5])/sum(delta))
        freq=Path('/sys/devices/system/cpu/cpu32/cpufreq/scaling_cur_freq').read_text().strip()
        result=sb.commands.run('sha256sum /testbed/patch.txt',user='root',cwd='/testbed',timeout=30)
        patch=result.stdout.split()[0] if result.exit_code==0 else ''
        if rep==0:
            check=sb.commands.run('uname -m; nproc; grep MemTotal /proc/meminfo; java -version 2>&1; mvn -version; readlink -f /testbed; git rev-parse HEAD; find ~/.m2/repository -name "*.jar" | wc -l',user='root',cwd='/testbed',timeout=30)
            print(key,check.stdout,check.stderr,flush=True)
    finally:
        t=time.perf_counter()
        sb.kill()
        destroy=time.perf_counter()-t
        (out/f'{key}-{rep}.log').write_text(''.join(log))
    left=ensure_released(own)
    diffs=[(r[2],r[5],r[6]) for r in rows if (r[5],r[6])!=codes[key,r[2]]]
    if diffs or patch!=ref['patch_sha256']:
        raise RuntimeError(f'{key} {rep} step mismatches {diffs} patch={patch}')
    total=sum(r[4] for r in rows)
    with (out/'steps.csv').open('a') as f: csv.writer(f).writerows(rows)
    with (out/'runs.csv').open('a') as f:
        csv.writer(f).writerow([key,rep,n,round(total,6),round(wall,6),ref['excluded_delay_s'],patch,ref['trace_sha256'],load,round(busy,3),freq,round(create,6),round(destroy,6),len(others),left])
    print('complete',key,rep,round(total,3),'create',round(create,3),'kill',round(destroy,3),flush=True)

ids=sys.argv[1:]
if len(ids)!=2 or len(set(ids))!=2: raise SystemExit('Usage: python3 sandbox.py JDBC_TEMPLATE REFINE_TEMPLATE')
for tid in ids:
    tmpl=get(api+'/templates/'+tid)
    assert tmpl['status']=='READY'
    res=tmpl['createRequest']['containers'][0]['resources']
    assert res['cpu']=='2000m' and res['mem']=='4096Mi'
out.mkdir(mode=0o700)
(out/'steps.csv').open('x').write('case,run,step,kind,seconds,exit_code,pipeline_codes,stdout_bytes,stderr_bytes\n')
(out/'runs.csv').open('x').write('case,run,steps,command_s,wall_s,excluded_delay_s,patch_sha256,trace_sha256,load1,host_busy_pct,cpu32_khz,create_s,kill_s,other_before,other_after\n')
for rep in range(6):
    for case,tid in zip(cases,ids):
        trial(*case,tid,rep)
print('DONE')
