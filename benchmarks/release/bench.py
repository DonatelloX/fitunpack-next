"""Compare installed releases on one synthetic archive. Usage: bench.py WORK RESULT.json LABEL=PYTHON ..."""
import hashlib,json,os,platform,resource,shutil,subprocess,sys,time
from pathlib import Path
R=Path(sys.argv.pop(1)).resolve(); NT=Path('/mnt/d/.fitunpack-bench')
ARC=R/'repack/fg-01.bin'; EXPECT=hashlib.file_digest(open(R/'raw.bin','rb'),'sha256').hexdigest()
def drop(p):
    fd=os.open(p,os.O_RDONLY); os.posix_fadvise(fd,0,0,os.POSIX_FADV_DONTNEED); os.close(fd)
def du(*ds): return sum((p.lstat().st_blocks*512/ (p.lstat().st_nlink if p.is_file() else 1)) for d in ds if d.exists() for p in d.rglob('*') if p.exists())
def run(py,out,args):
    shutil.rmtree(out,ignore_errors=True); shutil.rmtree(R/'bw',ignore_errors=True); os.sync(); drop(ARC)
    log=open(R/'bench.log','a'); t=time.perf_counter(); peak=0
    p=subprocess.Popen([py,'-m','fitunpack',str(R/'repack'),'--skip-verify','--no-progress','-o',str(out),*args],cwd='/',stdout=log,stderr=log,env={**os.environ,'FITUNPACK_INNOEXTRACT':'/bin/true'})
    while True:
        pid,status,use=os.wait4(p.pid,os.WNOHANG)
        if pid: break
        try: peak=max(peak,du(out,R/'bw'))
        except OSError: pass
        time.sleep(.5)
    wall=time.perf_counter()-t; os.sync(); synced=time.perf_counter()-t
    ok=hashlib.file_digest(open(out/'data.bin','rb'),'sha256').hexdigest()==EXPECT
    r=dict(exit=status>>8,identical=ok,wall_s=round(wall,1),synced_s=round(synced,1),user_s=round(use.ru_utime,1),sys_s=round(use.ru_stime,1),max_rss_mib=use.ru_maxrss>>10,read_mib=use.ru_inblock*512>>20,written_mib=use.ru_oublock*512>>20,disk_peak_mib=int(peak)>>20)
    shutil.rmtree(out); shutil.rmtree(R/'bw',ignore_errors=True); return r
res=dict(kernel=platform.release(),cpus=os.cpu_count(),ram_mib=os.sysconf('SC_PHYS_PAGES')*4096>>20,archive_bytes=ARC.stat().st_size,output_bytes=1<<30,runs=[])
NT.mkdir()
try:
    for rep in range(2):
        for spec in sys.argv[2:]:
            label,py=spec.split('=',1)
            for mode in ('--farc','--native'):
                cases=[('ext4',R/'bo',[]),('ntfs',NT/'o',[])]
                if label.startswith('new'): cases.append(('ext4 work, ntfs output',NT/'o',['--work-dir',str(R/'bw')]))
                for name,out,extra in cases:
                    r=dict(version=label,mode=mode,fs=name,rep=rep,**run(py,out,[mode,*extra])); res['runs'].append(r); print(json.dumps(r),flush=True)
finally: shutil.rmtree(NT,ignore_errors=True)
Path(sys.argv[1]).write_text(json.dumps(res,indent=1))
