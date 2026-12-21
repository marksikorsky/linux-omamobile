"""Summarize device load without collecting command lines, windows or input data."""
from collections import Counter
from pathlib import Path
import os

def snapshot():
    tasks={}
    for d in Path("/proc").glob("[0-9]*"):
        try:
            line=(d/"stat").read_text()
            stat=line.rsplit(")",1)[1].split()
            comm=line.partition("(")[2].rsplit(")",1)[0]
            group=next((s for s in ("kworker","irq/","rcu_","migration/","ksoftirqd/","kcompactd","khugepaged",
                         "kthread","systemd","dbus","NetworkManager","iwd","pipewire","bluetoothd","wireplumber",
                         "ModemManager","quickshell","omamobile","omarchy","Hyprland","hypr","sddm","sshd",
                         "python","bash","com.google.","aoc","cpif","mif","watchdog","jbd2","kblockd","f2fs",
                         "ksoftirq","wpa_supplicant","feed") if comm.startswith(s)), "other")
            tasks[d.name,stat[19]]=(group,int(stat[11])+int(stat[12]))
        except (OSError,ValueError,IndexError): continue
    cpu={}
    for d in Path("/sys/devices/system/cpu/cpufreq").glob("policy*/stats"):
        cpu[d.parent.name]={int(k):int(v) for k,v in (l.split() for l in (d/"time_in_state").read_text().splitlines())}
    irq={}
    for row in Path("/proc/interrupts").read_text().splitlines()[1:]:
        vec,_,line=row.partition(":")
        numbers=line.split()[:8]
        if len(numbers)==8 and all(n.isdigit() for n in numbers):
            irq[vec.strip()]=sum(map(int,numbers))
    return tasks,cpu,irq

def delta(start,end,seconds):
    summary=Counter()
    for task,(group,ticks) in end[0].items():
        if task in start[0]:
            summary[group]+=ticks-start[0][task][1]
    busy={k:round(100*v/os.sysconf("SC_CLK_TCK")/seconds,2)
          for k,v in summary.most_common(12) if v>0}
    frequencies={}
    for k,states in end[1].items():
        d={freq:count-start[1][k][freq] for freq,count in states.items()}
        count=sum(d.values())
        if count:
            frequencies[k]=[round(sum(f*n for f,n in d.items())/count/1000),round(d[max(d)]*100/count,1)]
    irq=Counter({i:n-start[2][i] for i,n in end[2].items() if i in start[2]})
    return dict(cpu_by_group=busy,mhz_and_max_pct=frequencies,
                irqs_per_s={i:round(n/seconds,1) for i,n in irq.most_common(12) if n>0})
