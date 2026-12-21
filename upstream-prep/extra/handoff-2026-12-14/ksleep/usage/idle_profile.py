"""Aggregate CPU and interrupt activity. Collect no argv or private app data."""
from pathlib import Path
from collections import defaultdict
import time,os
def snap():
    tasks={}
    irqs={}
    states={}
    for p in Path('/proc').glob('[0-9]*/task/[0-9]*/schedstat'):
        try:
            a,b,c=map(int,p.read_text().split())
            tasks[p.parent.name]=(a,c, (p.parent/'comm').read_text().strip()[:15])
        except OSError:
            pass
    for line in Path('/proc/interrupts').read_text().splitlines()[1:]:
        s=line.split()
        if len(s)>=10 and all(v.isdigit() for v in s[1:9]):
            irqs[s[0]+s[-1]]=sum(map(int,s[1:9]))
    for p in sorted(Path("/sys/devices/system/cpu/cpufreq").glob("policy*")):
        text=(p/'stats/time_in_state').read_text()
        states[p.name]=dict(tuple(map(int,row.split())) for row in text.splitlines())
    return tasks,irqs,states
def profile(seconds=15):
    t,i,s=snap()
    time.sleep(seconds)
    t1,i1,s1=snap()
    busy=defaultdict(float)
    wakes=defaultdict(int)
    for pid,(n,c,name) in t1.items():
        if pid in t and t[pid][2]==name and pid!=str(os.getpid()):
            busy[name]+=(n-t[pid][0])/1000000/seconds
            wakes[name]+=(c-t[pid][1])/seconds
    def top(a,n):
        print(' '.join(f'{k}={v:.1f}' for k,v in sorted(a.items(),key=lambda e:-e[1])[:n]))
    print("cpu ms/s")
    top(busy,18)
    print("schedules/s")
    top(wakes,18)
    print("interrupts/s")
    top({irq:(n-i[irq])/seconds for irq,n in i1.items() if irq in i},15)
    for cpu,opp in s1.items():
        d={f:n-s[cpu][f] for f,n in opp.items()}
        print(cpu,"average kHz",int(sum(f*n for f,n in d.items())/max(1,sum(d.values()))))
        top(d,4)
if __name__=="__main__":
    profile()
